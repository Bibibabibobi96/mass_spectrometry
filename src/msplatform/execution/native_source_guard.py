"""Protect a published native owner product during cross-stage consumption."""
from __future__ import annotations
from msplatform.contracts.stage_wire import stage_wire_version

from msplatform.contracts.field_solution import validate_field_solution_metadata

from collections.abc import Iterable, Iterator, Mapping
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path, PurePosixPath
from typing import Any

from msplatform.execution.file_lock import shared_process_file_lock
from msplatform.execution.terminal_publication import TERMINAL_LOCK_NAME
from msplatform.io.strict_json import load_json_object
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import record_path, validate_file_record
from msplatform.results.artifacts import OpenedArtifact, open_artifact
from msplatform.results.historical_run import HistoricalRun


@contextmanager
def guard_historical_run(manifest_record: Mapping[str, Any], *, expected_project: str, expected_mode: str,
                         stopped_receipt_record: Mapping[str, Any] | None = None):
    """Open a successful run or a receipt-bound stopped checkpoint without its old owner."""
    from msplatform.io.manifest_records import require_completed_terminal_publication
    record = validate_file_record(manifest_record, "historical run manifest")
    path = record_path(record)
    if not path.is_absolute() or path.name != "run_manifest.json":
        raise ValueError("historical run manifest identity differs")
    root = path.parent.resolve(strict=True)
    with ExitStack() as stack:
        stack.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
        require_completed_terminal_publication(path)
        manifest = json.loads(path.read_text(encoding="utf-8-sig"))
        status = manifest.get("status") if isinstance(manifest, dict) else None
        if (not isinstance(manifest, dict) or manifest.get("schema_version") not in (1, 2)
                or manifest.get("role") != "simulation_run_manifest"
                or (status != "success" and stopped_receipt_record is None)
                or (status != "checkpoint" and stopped_receipt_record is not None)
                or manifest.get("project") != expected_project or manifest.get("mode") != expected_mode
                or manifest.get("run_id") != root.name):
            raise ValueError("historical run terminal identity differs")
        config_record = manifest.get("run_config")
        if stopped_receipt_record is not None:
            stopped_record = validate_file_record(stopped_receipt_record, "historical stopped receipt")
            stopped_path = record_path(stopped_record)
            stack.enter_context(guarded_file_identity(stopped_path, expected_bytes=stopped_record["bytes"],
                                                       expected_sha256=stopped_record["sha256"]))
            stopped = json.loads(stopped_path.read_text(encoding="utf-8-sig"))
            owner = stopped.get("ledger_entry", {})
            if (stopped.get("schema_version") != 1 or stopped.get("role") != "run_capacity_lifecycle_receipt"
                    or stopped.get("action") != "seal_stopped_payload" or stopped.get("status") != "ready"
                    or stopped.get("run_status") != "checkpoint"
                    or Path(stopped.get("run_directory", "")).resolve() != root
                    or stopped.get("continuation") != "new_run_required"
                    or owner.get("status") != "ready" or owner.get("class") != "rebuildable_payload"
                    or owner.get("pin") is not True):
                raise ValueError("checkpoint source stopped payload receipt differs")
            config_record = stopped.get("run_config")
        config_record = validate_file_record(config_record, "historical run config")
        config_path = record_path(config_record, base_dir=root)
        if config_path != root / "run_config.json":
            raise ValueError("historical run configuration path differs")
        stack.enter_context(guarded_file_identity(config_path, expected_bytes=config_record["bytes"],
                                                   expected_sha256=config_record["sha256"]))
        config = json.loads(config_path.read_text(encoding="utf-8-sig"))
        if (config.get("run_id") != root.name or config.get("project") != expected_project
                or config.get("mode") != expected_mode):
            raise ValueError("historical run configuration identity differs")
        yield HistoricalRun(root, manifest, config, stack)


@contextmanager
def guard_formal_v1(manifest_record: Mapping[str, Any], *, project_id: str,
                    artifact_project_root: Path, include_all: bool = False,
                    asset_roles: tuple[str, ...] | None = None):
    """Hold the exact frozen v1 SIMION bundle without a legacy owner or writes.

    Callers supply the manifest's own bytes/SHA record and must keep this
    context open through copying and verification. A missing or changed file
    fails closed; all OS handles exclude writes and deletion on Windows.
    """
    if (not isinstance(project_id, str) or not project_id or type(include_all) is not bool
            or (asset_roles is not None and (include_all or not isinstance(asset_roles, tuple)
                or not asset_roles or any(not isinstance(role, str) or not role for role in asset_roles)
                or len(set(asset_roles)) != len(asset_roles)))):
        raise ValueError("historical project identity and selection are required")
    project_root = Path(artifact_project_root)
    if not project_root.is_absolute():
        raise ValueError("historical project root must be absolute")
    formal_root = (project_root / "formal").resolve(strict=True)
    manifest_record = validate_file_record(manifest_record, "historical asset manifest")
    manifest_path = record_path(manifest_record)
    if manifest_path != formal_root / "asset_manifest.json":
        raise ValueError("historical asset manifest path differs")
    with ExitStack() as stack:
        stack.enter_context(guarded_file_identity(manifest_path, expected_bytes=manifest_record["bytes"],
                                                   expected_sha256=manifest_record["sha256"]))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        if (not isinstance(manifest, dict) or manifest.get("schema_version") != 1
                or manifest.get("role") != "formal_asset_manifest" or manifest.get("project") != project_id
                or not isinstance(manifest.get("assets"), dict)):
            raise ValueError("historical asset manifest identity differs")
        if asset_roles is not None and not set(asset_roles) <= set(manifest["assets"]):
            raise ValueError("selected historical asset role is unavailable")
        paths, guarded = {}, {}
        for role, record in manifest["assets"].items():
            if not isinstance(role, str) or not role or not isinstance(record, dict):
                raise ValueError("historical asset record differs")
            name = record.get("path")
            if not isinstance(name, str):
                raise ValueError("historical asset path is unavailable")
            if asset_roles is not None and role not in asset_roles:
                continue
            if asset_roles is None and not include_all and not name.startswith("simion/"):
                continue
            relative = PurePosixPath(name)
            if (relative.is_absolute() or ".." in relative.parts or "\\" in name or ":" in name
                    or len(relative.parts) < 2 or relative.parts[0] not in {"simion", "comsol", "cad", "results"}):
                raise ValueError("unsafe historical asset path")
            actual = (formal_root / Path(*relative.parts)).resolve(strict=True)
            if not actual.is_relative_to(formal_root / relative.parts[0]):
                raise ValueError("historical asset escapes its source root")
            expected = (record.get("bytes"), str(record.get("sha256", "")).upper())
            if actual in guarded:
                if guarded[actual] != expected:
                    raise ValueError("historical source has conflicting records")
            else:
                stack.enter_context(guarded_file_identity(actual, expected_bytes=expected[0], expected_sha256=expected[1]))
                guarded[actual] = expected
            paths[role] = actual
        if not paths:
            raise ValueError("historical manifest has no selected assets")
        yield manifest, paths


def registered_native_manifest_record(store, value):
    """Resolve one explicit handoff path against its registered immutable seal.

    This is not a filesystem discovery or freshly hashed replacement identity.
    The caller must immediately enter the existing ready Store evidence guard.
    """
    if not isinstance(value, str) or not value or not Path(value).is_absolute():
        raise ValueError('Resume handoff requires an explicit absolute native manifest path')
    path = Path(value).resolve(strict=True)
    registered = store.native_run_status(path.parent.name)
    if (path.name != 'run_manifest.json' or registered is None
            or registered['state'] != 'ready'
            or registered['path'] / 'runs' / path.parent.name / path.name != path
            or not path.is_relative_to(store.root / 'assets' / 'native_stage')):
        raise ValueError('Resume handoff is not a registered ready same-Store native manifest')
    with store._db() as db:
        row = db.execute('SELECT path,state,work,records FROM assets WHERE id=?',
                         (registered['asset_id'],)).fetchone()
    if (row is None or row[1] != 'ready' or not row[2].startswith('inplace:')
            or (store.root / row[0]).resolve(strict=True) != registered['path']):
        raise ValueError('Resume handoff catalogue seal differs from its registered native identity')
    records = json.loads(row[3])
    selected = records.get(path.relative_to(registered['path']).as_posix())
    if not isinstance(selected, Mapping):
        raise ValueError('Resume handoff manifest is absent from its immutable catalogue seal')
    return dict(validate_file_record(dict(selected, path=str(path), exists=True),
                                    'sealed resume handoff manifest'),
                retention_role='required_evidence')


def registered_store_stage(store, manifest_record):
    """Resolve an exact manifest to its same-Store registered writer seal."""
    record = validate_file_record(manifest_record, 'Store source manifest')
    path = record_path(record).resolve(strict=True)
    try:
        parts = path.relative_to(store.root.resolve()).parts
    except ValueError as error:
        raise ValueError('Store source must belong to the selected Store') from error
    if (len(parts) != 7 or parts[:2] != ('assets', 'native_stage') or parts[4] != 'runs'
            or parts[6] != 'run_manifest.json'):
        raise ValueError('Store source requires its exact registered Store stage manifest')
    identity = store_manifest_asset(store, path)
    with store._db() as db:
        row = db.execute('SELECT path,state,work,records,failure FROM assets WHERE id=?', (identity,)).fetchone()
        registered = db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?', (parts[5],)).fetchone()
    if (row is None or registered != (identity,) or row[0] != Path(*parts[:4]).as_posix()
            or not row[2].startswith('inplace:')):
        raise ValueError('Store source stage has no exact registered writer identity')
    return path, identity, row



def read_canonical_stage_configuration(manifest, run: Path, *, config_stack=None):
    """Read the canonical run configuration and locate the sealed execution request."""
    from msplatform.io.manifest_records import absolute_stage_record, guarded_input_records

    config_record = absolute_stage_record(manifest.get('run_config'), run)
    if Path(config_record['path']) != run / 'run_config.json':
        raise ValueError('Resume source configuration escapes its own run')
    # Normal READY evidence already holds this record; stopped non-adaptive MR
    # evidence has historically required a separate active configuration guard.
    if config_stack is not None:
        config_stack.enter_context(guarded_input_records([config_record]))
    config = load_json_object(Path(config_record['path']))
    if any(config.get(name) != manifest.get(name) for name in ('run_id', 'project', 'mode')):
        raise ValueError('Resume source configuration identity differs')
    request_record = absolute_stage_record(manifest.get('inputs', {}).get('execution_request'), run)
    if Path(request_record['path']) != run / 'inputs/execution_request.json':
        raise ValueError('Resume source execution request escapes its own run')
    return config, request_record


def _group_binding_operations(db, bound, proof, *, expected_operation_ids=None):
    """Validate the entire bound group and return only the final observed attempts."""
    from msplatform.storage.native_control_evidence import validate_native_group_completion
    members = db.execute(
        'SELECT operation_id,worker_pid,worker_started FROM native_group_workers WHERE binding_id=?',
        (bound[8],)).fetchall()
    attempts = db.execute(
        'SELECT operation_id,attempt,worker_pid,worker_started FROM native_group_attempts WHERE binding_id=?',
        (bound[8],)).fetchall()
    if expected_operation_ids is not None and not {item[0] for item in members} <= set(expected_operation_ids):
        raise ValueError('native Store group contains an undeclared stage operation')
    validate_native_group_completion(host_token=bound[5], host_state_path=bound[6],
        host_file_id=json.loads(bound[7]), members=members, attempts=attempts, completion=proof)
    by_name = {}
    for item in proof['operations']:
        name = item['operation_id']
        if name not in by_name or item['attempt'] > by_name[name]['attempt']:
            by_name[name] = item
    return by_name.values()


def _validate_bound_stage_operations(operations, releases, proven):
    if {item['operation_id'] for item in operations} != set(proven):
        raise ValueError('failed stage native binding proof differs: writer='
                         + repr({item['operation_id'] for item in operations}) + ' bindings=' + repr(set(proven)))
    for operation in operations:
        proof_operation, proof = proven[operation['operation_id']]
        if proof_operation.get('observation') != operation['observation']:
            raise ValueError('failed stage native worker proof differs')
        release = next(item for item in releases if item['release_id'] == operation['resource_release_id'])
        proof_releases = [item for item in proof.get('resource_releases', [])
                          if item.get('release_id') == proof_operation.get('resource_release_id')]
        if (len(proof_releases) != 1 or proof_releases[0].get('completion_receipt', {}).get('host_release')
                != release.get('completion_receipt', {}).get('host_release')):
            raise ValueError('failed stage host release proof differs')


def select_stage_terminal_record(outputs, run: Path, name: str):
    """Select the owning stage's terminal member, not a local child's same-named member."""
    relative = {'summary.json': 'summary.json',
                'execution_completion.json': 'results/execution_completion.json'}[name]
    expected = run / relative
    matches = [record for record in outputs if record_path(record, base_dir=run) == expected]
    if len(matches) != 1:
        raise ValueError('stage lacks its unique canonical ' + name)
    return matches[0]


@contextmanager
def _guard_store_stage_evidence(store, manifest_record: Mapping[str, Any], *, ready: bool,
                                scientific: bool = False, registered_stage=None,
                                deferred_inputs: tuple[str, ...] = (), claim_id_sink=None):
    """Hold a proved terminal Store stage and selected manifest-bound records.

    Failed assets are not eligible for Store GC. This guard never promotes them
    to ready or treats its output as a successful result. The yielded selector
    accepts only exact manifest-bound inputs/outputs and holds them until exit.
    """
    from msplatform.contracts.native_process_receipt import validate_writer_completion
    from msplatform.execution.owner import native_stage_failure_reason
    from msplatform.storage.native_control_evidence import validate_native_completion
    from msplatform.storage.store import NATIVE_STAGE_WRITER_PREDICATE
    manifest_record = validate_file_record(manifest_record, 'failed stage manifest')
    path = record_path(manifest_record).resolve(strict=True)
    if not path.is_relative_to(store.root / 'assets' / 'native_stage') or path.name != 'run_manifest.json':
        raise ValueError('failed evidence is not a Store native stage')
    parts = path.relative_to(store.root).parts
    if len(parts) < 6:
        raise ValueError('failed Store stage path differs')
    identity = store_manifest_asset(store, path)
    if registered_stage is None:
        with store._db() as db:
            row = db.execute('SELECT path,state,records,work,failure FROM assets WHERE id=?', (identity,)).fetchone()
    else:
        registered_path, asset_id, registered_row = registered_stage
        if registered_path != path or asset_id != identity:
            raise ValueError('registered stage proof differs from selected manifest')
        # Registration has work before records; the guard's native row uses the reverse.
        row = (registered_row[0], registered_row[1], registered_row[3], registered_row[2], registered_row[4])
    expected_state = 'ready' if ready else 'failed'
    if row is None or row[1] != expected_state or not row[3].startswith('inplace:') or (not ready and not row[4]):
        raise ValueError('Store stage is not sealed evidence of the required state')
    asset = store.root / row[0]
    if asset != store.root.joinpath(*parts[:4]):
        raise ValueError('failed Store stage identity differs')
    sealed = json.loads(row[2])
    if deferred_inputs and (not ready or scientific
            or len(set(deferred_inputs)) != len(deferred_inputs)
            or not all(isinstance(name, str) and name for name in deferred_inputs)):
        raise ValueError('deferred stage inputs require a ready native producer and unique keys')
    if claim_id_sink is not None and not ready:
        raise ValueError('only ready Store producers expose a claim for a native consumer')
    with ExitStack() as stack:
        claim_id = None
        if ready:
            if deferred_inputs or claim_id_sink is not None:
                claim_id, claimed, claim_records = stack.enter_context(
                    store.claim_token_with_records(identity, verify=not deferred_inputs))
                if claimed != asset or claim_records != sealed:
                    raise ValueError('ready Store stage claim identity differs')
            elif stack.enter_context(store.claim_verified(identity)) != asset:
                raise ValueError('ready Store stage claim identity differs')
        held = set()
        def hold(record, *, read_content=True):
            value = validate_file_record(record, 'failed stage evidence')
            item = record_path(value).resolve(strict=True)
            if not item.is_relative_to(asset):
                raise ValueError('failed evidence escapes its Store stage')
            known = sealed.get(item.relative_to(asset).as_posix())
            if (not known or known['bytes'] != value['bytes']
                    or known['sha256'].upper() != value['sha256'].upper()):
                raise ValueError('failed evidence differs from its sealed identity')
            if read_content and item not in held:
                stack.enter_context(guarded_file_identity(item, expected_bytes=value['bytes'], expected_sha256=value['sha256']))
                held.add(item)
            return item
        hold(manifest_record)
        manifest = load_json_object(path)
        status = manifest.get('status')
        if status not in ({'success'} if ready else {'failed', 'interrupted'}):
            raise ValueError('Store stage terminal status differs from its sealed state')
        outputs = manifest['outputs']
        inputs = manifest.get('inputs', {})
        if not isinstance(outputs, list) or not isinstance(inputs, dict):
            raise ValueError('stopped stage manifest records differ')
        def hold_records(records, *, outputs_only=False, declared_outputs=False):
            if not isinstance(records, (list, tuple)) or not records:
                raise ValueError('explicit stopped-stage records are required')
            candidates = outputs if outputs_only else [*outputs, *inputs.values()]
            for record in records:
                if declared_outputs:
                    item = record_path(record).resolve(strict=True)
                    if (ready or not item.is_relative_to(path.parent)
                            or completion['file_roles'].get(str(item)) != record.get('retention_role')):
                        raise ValueError('selected output is not declared by the stopped writer')
                elif candidates.count(record) != 1:
                    raise ValueError('selected record is not uniquely bound by the stopped manifest')
                hold(record)
        if not set(deferred_inputs) <= set(inputs) or set(deferred_inputs) & {'execution_request', 'run_config'}:
            raise ValueError('deferred inputs are not explicit producer payloads')
        for key, record in inputs.items():
            owned = (isinstance(record, dict) and isinstance(record.get('path'), str)
                     and record_path(record).is_absolute() and record_path(record).resolve().is_relative_to(asset))
            if key in deferred_inputs and not owned:
                raise ValueError('deferred stage input is not owned by its producer')
            if owned:
                hold(record, read_content=key not in deferred_inputs)
        def output(name):
            if ready or scientific or manifest.get('schema_version') == 2:
                return load_json_object(hold(select_stage_terminal_record(outputs, path.parent, name)))
            matches = [record for record in outputs if Path(record['path']).name == name]
            if len(matches) != 1:
                raise ValueError('failed stage lacks unique ' + name)
            return load_json_object(hold(matches[0]))
        completion = output('execution_completion.json')
        version = stage_wire_version(completion, 'completion')
        summary = output('summary.json')
        if (completion.get('status') != status or completion.get('run_id') != manifest.get('run_id')
                or summary.get('run_id') != manifest.get('run_id') or summary.get('writers_stopped') is not True):
            raise ValueError('stage writer completion differs')
        if not ready:
            reason = native_stage_failure_reason(completion)
            historical_reason = str(completion.get('exception') or status)
            if row[4] != reason and (version != 1 or row[4] != historical_reason):
                raise ValueError('stage writer completion differs')
        adaptive = ("adaptive_operation_plan" in completion
                    or (path.parent / "inputs/adaptive_operations.json").exists())
        if ready or scientific or adaptive:
            from msplatform.contracts.stage_wire import request_stage_action
            request_record = inputs.get('execution_request')
            request = load_json_object(hold(request_record))
            stage, _ = request_stage_action(request)
            if stage_wire_version(request, 'request') != 2 or stage_wire_version(completion, 'completion') != 2:
                raise ValueError('current Store stage requires version 2 evidence')
            def same_identity(left, right):
                return isinstance(left, dict) and isinstance(right, dict) and all(
                    left.get(key) == right.get(key) for key in ('path', 'exists', 'bytes', 'sha256'))
            if (stage.get('run_id') != manifest.get('run_id') or stage.get('project') != manifest.get('project')
                    or stage.get('mode') != manifest.get('mode') or completion.get('project') != manifest.get('project')
                    or not same_identity(completion.get('execution_request'), request_record)
                    or not same_identity(completion.get('run_config'), manifest.get('run_config'))):
                raise ValueError('current Store stage request or completion identity differs')
            hold(manifest['run_config'])
        writer = completion['writer_completion']
        operations = writer['operations']
        if ready and not scientific and not operations:
            raise ValueError('stage lacks an observed native operation')
        if scientific:
            from msplatform.io.manifest_records import require_completed_terminal_publication
            require_completed_terminal_publication(path)
            config = load_json_object(hold(manifest['run_config']))
            if (type(manifest.get('schema_version')) is not int or manifest['schema_version'] != 2
                    or manifest.get('role') != 'simulation_run_manifest'
                    or manifest.get('run_id') != path.parent.name
                    or record_path(request_record) != path.parent / 'inputs/execution_request.json'
                    or record_path(manifest['run_config']) != path.parent / 'run_config.json'
                    or request.get('paths', {}).get('artifact_root') != str(store.root)
                    or request.get('expected_operation_ids') != [] or operations != []
                    or writer.get('resource_releases') != [] or summary.get('status') != status
                    or any(config.get(name) != manifest.get(name) for name in ('run_id', 'project', 'mode'))):
                raise ValueError('scientific stage request, configuration or writer proof differs')
        if ready or adaptive:
            from msplatform.execution.run_session import effective_stage_operation_ids

            def held_plan(record):
                matches = [item for item in manifest['outputs'] if same_identity(item, record)]
                if len(matches) != 1:
                    raise ValueError('Adaptive operation plan is not an exact sealed manifest output')
                return hold(record)

            expected_ids = effective_stage_operation_ids(path.parent, request, completion, read_record=held_plan)
        else:
            expected_ids = tuple(item['operation_id'] for item in operations)
        if ready and (len(expected_ids) != len(set(expected_ids))
                or set(expected_ids) != {item['operation_id'] for item in operations}
                or any(item['observation'].get('returncode') != 0 for item in operations)):
            raise ValueError('successful stage does not prove every expected operation')
        validate_writer_completion(writers_stopped=summary['writers_stopped'],
            expected_operation_ids=expected_ids,
            operations=operations, resource_releases=writer['resource_releases'])
        with store._db() as db:
            bindings = db.execute(f'''SELECT b.operation_id,b.state,b.worker_pid,b.worker_started,b.completion,
                b.host_token,b.host_state_path,b.host_file_id,b.id FROM native_bindings b
                JOIN native_binding_controls c ON c.binding_id=b.id
                WHERE c.control_id=? AND (b.state='active' OR {NATIVE_STAGE_WRITER_PREDICATE})''',
                (row[3][8:],)).fetchall()
        if scientific and bindings:
            raise ValueError('scientific stage claims a native binding')
        if not operations and bindings:
            raise ValueError('stopped stage has native bindings without observed operations')
        if any(item[1] != 'complete' or not item[4] for item in bindings):
            raise ValueError('failed stage native binding proof differs')
        proven = {}
        for bound in bindings:
            proof = json.loads(bound[4])
            if bound[0] == 'group':
                with store._db() as db:
                    selected = _group_binding_operations(db, bound, proof)
            else:
                validate_native_completion({'operation_id': bound[0], 'worker_pid': bound[2], 'worker_started': bound[3],
                    'host_token': bound[5], 'host_state_path': bound[6], 'host_file_id': json.loads(bound[7])}, proof)
                selected = proof['operations']
            for item in selected:
                name = item['operation_id']
                if name in proven:
                    raise ValueError('failed stage native operation has multiple bindings')
                proven[name] = (item, proof)
        _validate_bound_stage_operations(operations, writer['resource_releases'], proven)
        if claim_id_sink is not None:
            claim_id_sink(claim_id)
        yield manifest, hold_records
        if scientific:
            require_completed_terminal_publication(path)


@contextmanager
def guard_stopped_store_evidence(store, manifest_record: Mapping[str, Any]):
    """Hold exact failed/interrupted evidence after its original writer stopped."""
    with _guard_store_stage_evidence(store, manifest_record, ready=False) as evidence:
        yield evidence


@contextmanager
def guard_ready_store_evidence(store, manifest_record: Mapping[str, Any], *,
                               deferred_inputs: tuple[str, ...] = (), claim_id_sink=None):
    """Hold ready producer evidence; deferred inputs are catalog-bound, not opened.

    A consumer that defers the named payloads must verify their contents on a
    held handle before use, while this Store claim remains active.
    """
    with _guard_store_stage_evidence(store, manifest_record, ready=True,
                                     deferred_inputs=deferred_inputs, claim_id_sink=claim_id_sink) as evidence:
        yield evidence


@contextmanager
def guard_scientific_store_evidence(store, manifest_record: Mapping[str, Any], *, allow_failed=False):
    """Hold a current zero-operation publication using the common Store proof.

    This admission cannot authorize native work or historical wire formats.
    """
    record = validate_file_record(manifest_record, 'scientific stage manifest')
    registered = registered_store_stage(store, record)
    path, _, row = registered
    from msplatform.io.manifest_records import require_completed_terminal_publication
    require_completed_terminal_publication(path)
    if row[1] not in ({'ready', 'failed'} if allow_failed else {'ready'}):
        raise ValueError('scientific source is not sealed in the required terminal state')
    with _guard_store_stage_evidence(store, record, ready=row[1] == 'ready', scientific=True, registered_stage=registered) as evidence:
        yield evidence


@contextmanager
def guard_failed_store_evidence(store, manifest_record: Mapping[str, Any], selected_output: Mapping[str, Any],
                                *, declared_output=False):
    """Hold one sealed failed stage and its selected manifest-bound output."""
    with guard_stopped_store_evidence(store, manifest_record) as (manifest, hold_records):
        if manifest['status'] != 'failed' or (not declared_output and manifest['outputs'].count(selected_output) != 1):
            raise ValueError('selected output is not bound by the failed manifest')
        hold_records([selected_output], outputs_only=not declared_output, declared_outputs=declared_output)
        yield manifest


@contextmanager
def guard_tracing_recovery(store, manifest_record: Mapping[str, Any], *, raw_root: Path,
                            asset_ids: set[str] | None = None, source_guard=None, recovery_reader=None):
    """Hold a complete trajectory or exact stopped-unit inputs for recovery."""
    manifest = json.loads(Path(manifest_record['path']).read_text(encoding='utf-8-sig'))
    with ExitStack() as stack:
        if manifest.get('status') in {'failed', 'interrupted'}:
            sealed, hold_records = stack.enter_context(guard_stopped_store_evidence(store, manifest_record))
        else:
            selected_guard = guard_native_source if source_guard is None else source_guard
            stack.enter_context(selected_guard({'manifest': manifest_record, 'product_id': 'trajectory'},
                expected_kind='trajectory_result', expected_artifact_root=raw_root,
                artifact_store=store, asset_ids=asset_ids))
            sealed = json.loads(Path(manifest_record['path']).read_text(encoding='utf-8-sig'))
            run_root = Path(manifest_record['path']).resolve(strict=True).parent
            bound = [*sealed.get('inputs', {}).values(), *sealed.get('outputs', [])]
            held = set()
            def hold_records(records):
                if not isinstance(records, (list, tuple)) or not records:
                    raise ValueError('explicit tracing records are required')
                for record in records:
                    input_count = sum(row == record for row in sealed.get('inputs', {}).values())
                    output_count = sum(row == record for row in sealed.get('outputs', []))
                    if (input_count, output_count) not in {(1, 0), (0, 1), (1, 1)}:
                        raise ValueError('tracing record must be bound once or shared by one input and one output')
                    value = validate_file_record(record, 'tracing predecessor evidence')
                    path = record_path(value, base_dir=run_root).resolve(strict=True)
                    if not path.is_relative_to(run_root):
                        raise ValueError('tracing predecessor external input requires its own source guard')
                    identity = (value['bytes'], value['sha256'].upper(), value.get('retention_role'))
                    for candidate in bound:
                        if not isinstance(candidate, Mapping) or not isinstance(candidate.get('path'), str):
                            continue
                        if record_path({'path': candidate['path']}, base_dir=run_root) != path:
                            continue
                        candidate = validate_file_record(candidate, 'tracing predecessor evidence')
                        candidate_identity = (candidate['bytes'], candidate['sha256'].upper(),
                                              candidate.get('retention_role'))
                        if candidate_identity != identity:
                            raise ValueError('tracing record path has conflicting file identity')
                    if path not in held:
                        stack.enter_context(guarded_file_identity(path, expected_bytes=value['bytes'],
                                                                   expected_sha256=value['sha256']))
                        held.add(path)
        if recovery_reader is None:
            raise ValueError('tracing recovery requires an explicit backend reader')
        recovery_reader(sealed, hold_records=hold_records)
        yield


@contextmanager
def guard_native_source(reference: Mapping[str, Any], *, expected_kind: str,
                        expected_artifact_root: Path, artifact_store=None,
                        asset_ids: set[str] | None = None, require_registered_stage: bool = False,
                        _retain: bool = True,
                        _family_guard=None) -> Iterator[OpenedArtifact]:
    """Verify and hold precisely the declared product files until consumption ends.

    Store products retain a verified claim. Historical sources are opened
    read-only using their frozen manifest and exact file handles, without a
    legacy ledger. A current-only caller requests a registered stage in the
    selected Store. Keep this context alive through downstream admission and
    reads; native children must hold their own immutable input guards.
    """
    if not isinstance(reference, Mapping) or set(reference) != {"manifest", "product_id"}:
        raise ValueError("native source requires an explicit manifest reference and product_id")
    if asset_ids is not None and not isinstance(asset_ids, set):
        raise ValueError('native source asset collector must be a set')
    from msplatform.execution.owner import current_managed_native_store
    scope = current_managed_native_store()
    retain = bool(_retain and scope and scope["retain_source_assets"])
    collected = set() if asset_ids is not None or retain else None
    store = artifact_store if artifact_store is not None else (scope["store"] if scope else None)
    if retain and store is not scope['store']:
        raise ValueError('native source must use the retaining parent Store')
    manifest_record = validate_file_record(reference["manifest"], "native source manifest")
    candidate = record_path(manifest_record)
    if require_registered_stage:
        if store is None or not candidate.is_absolute():
            raise ValueError("native source requires the selected Store and its exact stage manifest")
        candidate, _, _ = registered_store_stage(store, manifest_record)
    if store is not None and candidate.is_absolute() and candidate.resolve().is_relative_to(store.root / "assets"):
        resolved = candidate.resolve(strict=True)
        parts = resolved.relative_to(store.root).parts
        if len(parts) < 6 or parts[:2] != ("assets", "native_stage") or resolved.name != "run_manifest.json":
            raise ValueError("native Store source path differs")
        identity = store_manifest_asset(store, resolved)
        with ExitStack() as stack:
            asset_root = stack.enter_context(store.claim_verified(identity))
            if asset_root != store.root.joinpath(*parts[:4]) or not resolved.is_relative_to(asset_root):
                raise ValueError("native Store source identity differs")
            if collected is not None:
                collected.add(identity)
            # Ready Store assets can already be sealed without a publisher lock.
            # A reader must not add files to that inventory. Preserve the shared
            # publisher lock when present, and always hold the verified manifest.
            publication_lock = resolved.parent / TERMINAL_LOCK_NAME
            if publication_lock.is_file():
                stack.enter_context(shared_process_file_lock(publication_lock, create=False))
            manifest_identity = (manifest_record["bytes"], str(manifest_record["sha256"]).upper())
            stack.enter_context(guarded_file_identity(resolved, expected_bytes=manifest_identity[0],
                                                       expected_sha256=manifest_identity[1]))
            manifest = json.loads(resolved.read_text(encoding="utf-8-sig"))
            product = manifest.get("products", {}).get(reference["product_id"], {})
            origin_reference = product.get("metadata", {}).get("ground_source_reference")
            geometry_reference = product.get("metadata", {}).get("geometry_source_reference")
            stationary_source = product.get('metadata', {}).get('stationary_source')
            failed_source = product.get('metadata', {}).get('failed_source')
            scalar_original = product.get('metadata', {}).get('original_samples_reference')
            family_reference = product.get('metadata', {}).get('family_producer_reference')
            operating_reference = product.get('metadata', {}).get('operating_producer_reference')
            collision_reference = product.get('metadata', {}).get('collision_producer_reference')
            if (expected_kind == 'scalar_field_samples'
                    and product.get('metadata', {}).get('derivation') == 'offline_from_published_raw_samples'
                    and scalar_original is None):
                raise ValueError('derived scalar samples lack original source reference')
            if (expected_kind == 'prepared_model' and product.get('metadata', {}).get('backend') == 'comsol'
                    and product.get('metadata', {}).get('scope') == 'assembly_electrostatic_unsolved'
                    and geometry_reference is None):
                raise ValueError('COMSOL Store model lacks its geometry source reference')
            if (expected_kind == 'field_solution' and validate_field_solution_metadata(product.get('schema_version'), product.get('metadata', {}), require_solver=False) == 'comsol'
                    and product.get('metadata', {}).get('scope') == 'single_stationary_workpoint'
                    and stationary_source is None):
                raise ValueError('COMSOL Store field lacks its source reference')
            borrowed = {}
            if family_reference is not None:
                if _family_guard is None:
                    raise ValueError('family producer requires its backend-specific source guard')
                family_records = stack.enter_context(_family_guard(reference=family_reference,
                    product=product, expected_kind=expected_kind, expected_artifact_root=expected_artifact_root,
                    store=store, collected=collected))
                borrowed.update(family_records)
            if operating_reference is not None:
                producer = stack.enter_context(guard_native_source(operating_reference, expected_kind='field_bundle',
                    expected_artifact_root=expected_artifact_root, artifact_store=store, asset_ids=collected, _retain=False, _family_guard=_family_guard))
                borrowed.update({Path(producer.data_locations[name]).resolve(): (record['bytes'], str(record['sha256']).upper())
                                 for name, record in producer.data_records.items()})
            if collision_reference is not None:
                if expected_kind != 'field_bundle':
                    raise ValueError('collision producer is only valid for a field bundle')
                producer = stack.enter_context(guard_native_source(collision_reference, expected_kind='field_bundle',
                    expected_artifact_root=expected_artifact_root, artifact_store=store, asset_ids=collected, _retain=False, _family_guard=_family_guard))
                borrowed.update({Path(producer.data_locations[name]).resolve(): (record['bytes'], str(record['sha256']).upper())
                                 for name, record in producer.data_records.items()})
            if origin_reference is not None:
                origin = stack.enter_context(guard_native_source(origin_reference, expected_kind="field_bundle",
                    expected_artifact_root=expected_artifact_root, artifact_store=store, asset_ids=collected, _retain=False, _family_guard=_family_guard))
                borrowed = {Path(origin.data_locations[name]).resolve(): (record["bytes"], str(record["sha256"]).upper())
                            for name, record in origin.data_records.items()}
            if geometry_reference is not None:
                if expected_kind != 'prepared_model':
                    raise ValueError('geometry source is only valid for a prepared model')
                geometry = stack.enter_context(guard_native_source(geometry_reference, expected_kind='geometry_artifact',
                    expected_artifact_root=expected_artifact_root, artifact_store=store, asset_ids=collected, _retain=False, _family_guard=_family_guard))
                geometry_manifest = geometry.reference['manifest']
                borrowed[geometry.manifest_location.resolve()] = (geometry_manifest['bytes'], str(geometry_manifest['sha256']).upper())
            if scalar_original is not None:
                if (expected_kind != 'scalar_field_samples'
                        or product.get('metadata', {}).get('derivation') != 'offline_from_published_raw_samples'):
                    raise ValueError('original scalar samples identity differs')
                original = stack.enter_context(guard_native_source(scalar_original, expected_kind='scalar_field_samples',
                    expected_artifact_root=expected_artifact_root, artifact_store=store, asset_ids=collected, _retain=False, _family_guard=_family_guard))
                borrowed.update({Path(original.data_locations[name]).resolve(): (record['bytes'], str(record['sha256']).upper())
                                 for name, record in original.data_records.items()})
            elif (expected_kind == 'scalar_field_samples' and product.get('metadata', {}).get('backend') == 'comsol'
                    and product.get('metadata', {}).get('scope') == 'assembly_world_scalar_samples'):
                field_record = product.get('data', {}).get('field_solution_manifest')
                product_id = product.get('metadata', {}).get('field_solution_product_id')
                if product_id is None:
                    product_id = 'solution'
                field = stack.enter_context(guard_native_source({'manifest': field_record, 'product_id': product_id},
                    expected_kind='field_solution', expected_artifact_root=expected_artifact_root,
                    artifact_store=store, asset_ids=collected, _retain=False, _family_guard=_family_guard))
                field_manifest_record = field.reference['manifest']
                borrowed[field.manifest_location.resolve()] = (field_manifest_record['bytes'], str(field_manifest_record['sha256']).upper())
            stationary_origin = None
            if stationary_source is not None:
                if (expected_kind != 'field_solution' or not isinstance(stationary_source, dict)
                        or set(stationary_source) != {'reference', 'kind'}
                        or stationary_source['kind'] not in {'prepared_model', 'field_solution'}):
                    raise ValueError('stationary source identity differs')
                stationary_origin = stack.enter_context(guard_native_source(stationary_source['reference'],
                    expected_kind=stationary_source['kind'], expected_artifact_root=expected_artifact_root,
                    artifact_store=store, asset_ids=collected, _retain=False, _family_guard=_family_guard))
                stationary_manifest = stationary_origin.reference['manifest']
                borrowed[stationary_origin.manifest_location.resolve()] = (stationary_manifest['bytes'], str(stationary_manifest['sha256']).upper())
            if failed_source is not None:
                if (expected_kind != 'field_solution' or not isinstance(failed_source, dict)
                        or set(failed_source) != {'manifest', 'selected_output'}):
                    raise ValueError('failed source identity differs')
                meta = product['metadata']
                declared_output = (meta.get('scope') == 'co_resident_stationary_workpoint'
                                   and meta.get('identity_basis') == 'identity_captured_after_failed_python_validation')
                stopped = stack.enter_context(guard_failed_store_evidence(
                    store, failed_source['manifest'], failed_source['selected_output'], declared_output=declared_output))
                if declared_output and (stopped.get('project'), stopped.get('mode')) != ('instrument_assembly', 'pulse_basis'):
                    raise ValueError('recovered pulse field has an unrelated failed source')
                selected = validate_file_record(failed_source['selected_output'], 'failed source output')
                borrowed[record_path(selected).resolve(strict=True)] = (selected['bytes'], str(selected['sha256']).upper())
            artifact = open_artifact(reference, expected_kind=expected_kind)
            if scalar_original is not None:
                from msplatform.results.scalar_sample_lineage import validate_original_sample_source
                validate_original_sample_source(artifact, original)
            if geometry_reference is not None:
                original = validate_file_record(geometry_reference['manifest'], 'geometry source manifest')
                local = validate_file_record(artifact.data_records.get('geometry_manifest'), 'frozen geometry manifest')
                if any(original[key] != local[key] for key in ('bytes', 'sha256')):
                    raise ValueError('frozen geometry manifest identity differs from its source')
            if stationary_origin is not None:
                prepared = (stationary_origin.reference['manifest'] if stationary_origin.kind == 'prepared_model'
                            else stationary_origin.data_records['prepared_manifest'])
                local = validate_file_record(artifact.data_records.get('prepared_manifest'), 'frozen prepared manifest')
                if any(prepared[key] != local[key] for key in ('bytes', 'sha256')):
                    raise ValueError('frozen prepared manifest identity differs from its source')
                if stationary_origin.kind == 'field_solution':
                    local_parent = validate_file_record(artifact.data_records.get('parent_field_manifest'), 'frozen parent field manifest')
                    if any(stationary_origin.reference['manifest'][key] != local_parent[key] for key in ('bytes', 'sha256')):
                        raise ValueError('frozen field manifest identity differs from its source')
            if failed_source is not None and artifact.data_records.get('model') != failed_source['selected_output']:
                raise ValueError('recovered field does not use the selected failed output')
            config_record = validate_file_record(manifest["run_config"], "native source run config")
            config_path = record_path(config_record, base_dir=resolved.parent)
            files = [(config_path, config_record)]
            files.extend((artifact.data_locations[name], record) for name, record in artifact.data_records.items())
            guarded = {resolved: manifest_identity}
            for path, record in files:
                actual = Path(path).resolve(strict=True)
                identity_record = (record["bytes"], str(record["sha256"]).upper())
                if not actual.is_relative_to(asset_root):
                    if borrowed.get(actual) != identity_record:
                        raise ValueError("native Store product contains an unprotected external payload: " + str(actual))
                    continue  # Exact origin guard already holds this file.
                if actual in guarded:
                    if guarded[actual] != identity_record:
                        raise ValueError("native source contains conflicting file identities")
                    continue
                stack.enter_context(guarded_file_identity(actual, expected_bytes=identity_record[0],
                                                           expected_sha256=identity_record[1]))
                guarded[actual] = identity_record
            if asset_ids is not None:
                asset_ids.update(collected)
            if retain:
                scope["required_source_assets"].update(collected)
            yield artifact
        return
    raw_root = Path(expected_artifact_root)
    if not raw_root.is_absolute():
        raise ValueError("native owner artifact root must be absolute")
    raw_root = raw_root.resolve(strict=True)
    manifest_path = record_path(manifest_record)
    if not manifest_path.is_absolute() or manifest_path.name != "run_manifest.json":
        raise ValueError("native source requires an absolute owner run manifest")
    manifest_path = manifest_path.resolve(strict=True)
    if not manifest_path.is_relative_to(raw_root):
        raise ValueError("native source manifest is outside the expected owner root")
    with ExitStack() as stack:
        # Freeze the manifest before resolving any paths. A concurrent legacy
        # deletion either loses this OS handle race or leaves a missing member;
        # neither case requires invoking the legacy ledger or creating a lock.
        stack.enter_context(guarded_file_identity(manifest_path, expected_bytes=manifest_record["bytes"],
                                                   expected_sha256=manifest_record["sha256"]))
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        config_record = validate_file_record(manifest.get("run_config"), "native source run config")
        product = manifest.get("products", {}).get(reference["product_id"])
        if not isinstance(product, dict) or not isinstance(product.get("data"), dict):
            raise ValueError("native source product records are unavailable")
        files = [(record_path(config_record, base_dir=manifest_path.parent), config_record)]
        files.extend((record_path(validate_file_record(record, "native source data"), base_dir=manifest_path.parent), record)
                     for record in product["data"].values())
        guarded: dict[Path, tuple[int, str]] = {manifest_path: (manifest_record["bytes"], str(manifest_record["sha256"]).upper())}
        for path, record in files:
            actual = Path(path).resolve(strict=True)
            if not actual.is_relative_to(raw_root):
                raise ValueError("native source data is outside the expected owner root")
            identity = (record["bytes"], str(record["sha256"]).upper())
            if actual in guarded:
                if guarded[actual] != identity:
                    raise ValueError("native source contains conflicting file identities")
                continue
            stack.enter_context(guarded_file_identity(actual, expected_bytes=identity[0], expected_sha256=identity[1]))
            guarded[actual] = identity
        # Validate publication and manifest/product membership only after every
        # actual file is held; this opens no legacy owner or mutable ledger.
        artifact = open_artifact(reference, expected_kind=expected_kind)
        if (expected_kind == 'scalar_field_samples'
                and artifact.metadata.get('derivation') == 'offline_from_published_raw_samples'
                and artifact.metadata.get('original_samples_reference') is None):
            raise ValueError('derived scalar samples lack original source reference')
        if expected_kind == 'scalar_field_samples' and artifact.metadata.get('original_samples_reference') is not None:
            from msplatform.results.scalar_sample_lineage import validate_original_sample_source
            if artifact.metadata.get('derivation') != 'offline_from_published_raw_samples':
                raise ValueError('original scalar samples identity differs')
            original = stack.enter_context(guard_native_source(artifact.metadata['original_samples_reference'],
                expected_kind='scalar_field_samples', expected_artifact_root=raw_root, artifact_store=store, asset_ids=collected, _retain=False, _family_guard=_family_guard))
            validate_original_sample_source(artifact, original)
        if (validate_field_solution_metadata(artifact.product_schema_version, artifact.metadata, require_solver=False)
                if expected_kind == 'field_solution' else artifact.metadata.get('backend')) == 'comsol':
            scope_name = artifact.metadata.get('scope')
            if expected_kind == 'prepared_model' and scope_name == 'assembly_electrostatic_unsolved':
                linked = artifact.metadata.get('geometry_source_reference') or {
                    'manifest': artifact.data_records.get('geometry_manifest'), 'product_id': 'geometry'}
                stack.enter_context(guard_native_source(linked, expected_kind='geometry_artifact',
                    expected_artifact_root=raw_root, artifact_store=store, asset_ids=collected, _retain=False, _family_guard=_family_guard))
            elif (expected_kind == 'field_solution' and scope_name == 'single_stationary_workpoint'
                    and artifact.data_records.get('prepared_manifest') is not None):
                linked = {'manifest': artifact.data_records['prepared_manifest'], 'product_id': 'model'}
                stack.enter_context(guard_native_source(linked, expected_kind='prepared_model',
                    expected_artifact_root=raw_root, artifact_store=store, asset_ids=collected, _retain=False, _family_guard=_family_guard))
        if asset_ids is not None:
            asset_ids.update(collected)
        if retain:
            scope["required_source_assets"].update(collected)
        yield artifact


def store_manifest_asset(store: Any, manifest_path: Path) -> str | None:
    """Return the native-stage identity for a Store run manifest, if present."""
    try:
        parts = manifest_path.resolve().relative_to(store.root).parts
    except ValueError:
        return None
    if len(parts) != 7 or parts[:2] != ("assets", "native_stage") or parts[4] != "runs" or parts[6] != "run_manifest.json":
        raise ValueError("Store source identity differs")
    identity = store.asset_id_at_path(Path(*parts[:4]))
    if identity is None:
        raise ValueError("Store source identity differs: asset directory is not registered")
    return identity


@contextmanager
def guard_supplied_native_stage_manifests(store: Any, records: Iterable[Mapping[str, Any]]):
    """Hold sources in the supplied Store without opening a Store inferred from input."""
    owned = []
    for record in records:
        manifest = record_path(record).resolve(strict=True)
        if manifest.is_relative_to(store.root) and manifest.relative_to(store.root).parts[:2] == (
            "assets", "native_stage",
        ):
            owned.append(record)
            continue
        for ancestor in manifest.parents:
            if manifest.relative_to(ancestor).parts[:2] != ("assets", "native_stage"):
                continue
            # A missing ownership marker cannot turn an incomplete Store into an archive.
            for control in (".msplatform-store", "catalog.sqlite"):
                try:
                    (ancestor / control).lstat()
                except FileNotFoundError:
                    continue
                raise ValueError("native-stage input belongs to a different ArtifactStore")
    with guard_store_manifests(store, owned):
        yield


@contextmanager
def guard_store_manifests(store: Any, records: Iterable[Mapping[str, Any]]):
    """Hold selected Store or historical parents through outer publication."""
    from msplatform.io.manifest_records import require_completed_terminal_publication

    unique = {Path(record["path"]).resolve(): validate_file_record(record, "Store source manifest")
              for record in records}
    required = set()
    with ExitStack() as guards:
        for record in unique.values():
            manifest_path = record_path(record).resolve(strict=True)
            asset_id = store_manifest_asset(store, manifest_path)
            if asset_id is None:
                if manifest_path.name != "run_manifest.json":
                    raise ValueError("external source requires a run manifest")
                run_root = manifest_path.parent
                require_completed_terminal_publication(manifest_path)
                guards.enter_context(guarded_file_identity(manifest_path,
                    expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
                manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                held = {manifest_path}
                local_records = [manifest.get("run_config"), *manifest.get("inputs", {}).values(),
                                 *manifest.get("outputs", [])]
                for item in local_records:
                    if not isinstance(item, Mapping) or not isinstance(item.get("path"), str):
                        continue
                    value = validate_file_record(item, "historical source file")
                    path = record_path(value, base_dir=run_root).resolve(strict=True)
                    if not path.is_relative_to(run_root) or path in held:
                        continue
                    guards.enter_context(guarded_file_identity(path,
                        expected_bytes=value["bytes"], expected_sha256=value["sha256"]))
                    held.add(path)
                continue
            state = store.asset_status(asset_id)["state"]
            if state == "ready":
                asset_root = guards.enter_context(store.claim_verified(asset_id))
                if asset_root != store.root.joinpath(*manifest_path.relative_to(store.root).parts[:4]):
                    raise ValueError("Store source owner differs")
                required.add(asset_id)
            elif state == "failed":
                manifest, hold_records = guards.enter_context(guard_stopped_store_evidence(store, record))
                hold_records(manifest["outputs"])
            else:
                raise ValueError("Store source stage is not terminal")
        yield tuple(sorted(required))
