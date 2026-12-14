"""Normal installed run owner composed from the existing lifecycle mechanisms.

Scientific materialization is an explicit callable. This module owns no provider,
solver formula, cache, secondary ledger, or alternative recovery state machine.
"""
from __future__ import annotations

from functools import partial
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
import copy
import inspect
import json
from pathlib import Path
import re
import sys
from typing import Any, Callable, Mapping, Sequence

from msplatform.contracts.stage_wire import request_stage_action, completion_runtime, stage_wire_version
from msplatform.execution import artifact_retention as retention_policy
from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.contracts import native_process_receipt
from msplatform.execution.capacity_policy import capture_capacity_policy
from msplatform.execution.context import ExecutionContext
from msplatform.execution.manifest_publication import build_run_manifest
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.run_paths import create_execution_alias, path_capacity, remove_execution_alias
from msplatform.execution.run_session import RunSession, effective_stage_operation_ids
from msplatform.io.manifest_records import TERMINAL_JOURNAL_NAME
from msplatform.execution.terminal_publication import TERMINAL_LOCK_NAME
from msplatform.execution.stage_publication import publish_stage_terminal
from msplatform.storage.store import NATIVE_STAGE_WRITER_PREDICATE


_STORE_STAGE = ContextVar("managed_native_store_stage", default=None)
_TERMINAL_METADATA = ("retention_actions.json", TERMINAL_LOCK_NAME, TERMINAL_JOURNAL_NAME)


def native_stage_failure_reason(completion: Mapping[str, Any]) -> str:
    return json.dumps(completion.get("exception") or {"status": completion["status"]}, sort_keys=True)


@contextmanager
def managed_native_store(store, *, task_key: str, lifetime, account):
    """Select Store ownership for native stages produced within one task.

    The lifetime ExitStack must outlive every dependent consumer of the stage.
    The surrounding native control scope supplies the parent writer and budget.
    """
    if not isinstance(task_key, str) or not task_key or not callable(account):
        raise ValueError("native Store stage requires its actual task key and accounting callback")
    token = _STORE_STAGE.set(dict(store=store, task_key=task_key, lifetime=lifetime, account=account,
                                  produced=[], sealed_stopped_failures=set(), retain_source_assets=False,
                                  required_source_assets=set()))
    try:
        yield
    finally:
        _STORE_STAGE.reset(token)


def current_managed_native_store():
    return _STORE_STAGE.get()


def store_growth_accountant(store, reservation: str, budget: int, work: Path):
    """Account observed growth of this run only against its existing reservation."""
    if type(budget) is not int or budget < 0:
        raise ValueError("Store budget must be a nonnegative integer")
    seen = {path.resolve(strict=True): path.stat().st_size for path in Path(work).rglob('*') if path.is_file()}
    written = 0

    def account(directory):
        nonlocal written
        for path in Path(directory).rglob('*'):
            if path.is_file():
                size = path.stat().st_size
                identity = path.resolve(strict=True)
                previous = seen.get(identity, 0)
                written += max(0, size - previous)
                seen[identity] = max(previous, size)
        if written > budget:
            raise ValueError("observed native Store growth exceeds reserved budget")
        store.reservation_written(reservation, budget - written)
    def register_existing(directory, *, exclude=()):
        """Record already-owned source bytes before a resumed writer starts."""
        excluded = {Path(path).resolve(strict=True) for path in exclude}
        for path in Path(directory).rglob('*'):
            if path.is_file():
                identity = path.resolve(strict=True)
                if identity in excluded:
                    continue
                seen[identity] = max(seen.get(identity, 0), path.stat().st_size)
    account.register_existing = register_existing
    return account


def publish_recorded_analysis(store, *, budget_bytes: int, request: Mapping[str, Any],
                              build: Callable[[Path], Any]) -> tuple[Any, str, Path]:
    """Publish one guarded, budgeted analysis without native process ownership.

    The application supplies its explicit input/code records and domain request
    identity. Its callback writes only this run's outputs and returns domain
    results; the existing Store remains the sole writer/publication authority.
    """
    from msplatform.io.manifest_records import guarded_input_records
    from msplatform.storage import ArtifactStore

    if not isinstance(store, ArtifactStore):
        raise TypeError('recorded analysis requires an explicit ArtifactStore')
    if type(budget_bytes) is not int or not 0 < budget_bytes <= 2**63 - 1:
        raise ValueError('budget_bytes must be a positive integer')
    document = copy.deepcopy(dict(request))
    document['code'] = [*document['code'], file_record(Path(__file__).resolve(strict=True), 'required_evidence')]
    @contextmanager
    def prepare():
        with guarded_input_records([*document['inputs'].values(), *document['code']]) as verify:
            def materialize(work, reservation, _run_id):
                account = store_growth_accountant(store, reservation, budget_bytes, work)
                (work/'request.json').write_text(json.dumps(document, allow_nan=False, indent=2)+'\n', encoding='utf-8')
                verify()
                account(work)
                result = build(work)
                verify()
                account(work)
                return result
            yield materialize, ()
    return _publish_analysis_payload(store, budget_bytes, prepare())


def publish_guarded_analysis(store, *, reserve_bytes: int, prepare, enforce_budget: bool = False) -> tuple[Any, str, Path]:
    """Publish an existing analysis layout while its source context is active.

    The context admits sources and yields its renderer and exact required
    assets. With a strict growth budget the renderer receives both the private
    work directory and the eventual canonical run path.
    """
    from msplatform.storage import ArtifactStore

    if not isinstance(store, ArtifactStore):
        raise TypeError('guarded analysis requires an explicit ArtifactStore')
    if type(reserve_bytes) is not int or reserve_bytes <= 0:
        raise ValueError('reserve_bytes must be a positive integer')

    if not enforce_budget:
        with prepare as (build, required_assets):
            result, run_id, _ = _publish_analysis_payload(store, reserve_bytes,
                nullcontext((lambda work, _reservation, _run_id: build(work), required_assets)))
            return result, run_id, store.inspect_run(run_id)

    @contextmanager
    def prepared():
        with prepare as (build, required_assets):
            def materialize(work, reservation, run_id):
                account = store_growth_accountant(store, reservation, reserve_bytes, work)
                final_path = store.root / str(store.run_status(run_id)["run_path"])
                result = build(work, final_path)
                account(work)
                return result
            yield materialize, required_assets

    return _publish_analysis_payload(store, reserve_bytes, prepared())


def _publish_analysis_payload(store, reserve_bytes, prepared):
    primary = None
    try:
        with prepared as (materialize, required_assets):
            run_id, work = store.begin_run()
            with store.run_writer(run_id):
                try:
                    with store.reserve(reserve_bytes) as reservation:
                        store.mark_running(run_id)
                        result = materialize(work, reservation, run_id)
                        _, published = store.publish_run(work, run_id=run_id, required_assets=required_assets)
                    return result, run_id, published
                except BaseException as failure:
                    primary = failure
                    try:
                        state = store.run_status(run_id)
                        status = state['execution_status']
                        if status == 'running' and state['publication_status'] != 'publishing':
                            store.finish_run(run_id, 'cancelled' if isinstance(failure, KeyboardInterrupt) else 'failed', reason=str(failure))
                        elif status == 'queued':
                            store.set_queued_reason(run_id, str(failure))
                    except BaseException as secondary:
                        failure.add_note(f'Store failure status preservation failed: {secondary!r}')
                    failure.add_note('Store run_id: '+run_id)
                    raise
    except BaseException as failure:
        if primary is not None and failure is not primary:
            primary.add_note(f'Store control release failed: {failure!r}')
            raise primary
        raise


@contextmanager
def standalone_native_store(store, *, task_key: str, budget: int, required_assets: tuple[str, ...] = ()):
    """Own one independent native task using the existing Store and host controls.

    Callers hold authenticated source guards outside this context through its
    exit. Explicit required assets protect sources needed to reread the result.
    """
    from contextlib import ExitStack
    from msplatform.execution.native_artifact_controls import protect_native_controls
    parent_id, work = store.begin_run()
    primary = None
    try:
        with store.run_writer(parent_id), ExitStack() as stack:
            try:
                reservation = stack.enter_context(store.reserve(budget))
            except OSError as failure:
                primary = failure
                try:
                    store.set_queued_reason(parent_id, str(failure))
                except BaseException as secondary:
                    failure.add_note(f'Store queued status preservation failed: {secondary!r}')
                failure.add_note('Store run_id: ' + parent_id)
                raise
            store.mark_running(parent_id)
            account = store_growth_accountant(store, reservation, budget, work)
            try:
                with protect_native_controls(store, run_id=parent_id, claim_ids=(),
                        reservation_ids=(reservation,), work_directory=work):
                    with managed_native_store(store, task_key=task_key, lifetime=stack, account=account):
                        scope = _STORE_STAGE.get()
                        scope.update(parent_run_id=parent_id, published_path=None, reported_status='success',
                                     retain_source_assets=True)
                        yield scope
                        account(work)
                        status = scope['reported_status']
                        if status == 'success':
                            # Retain exact stopped failures for diagnosis, not as ready
                            # dependencies. Pending/unknown stages still block publication.
                            produced = (asset for asset in scope['produced'] if asset not in scope['sealed_stopped_failures'])
                            _, published = store.publish_run(work,
                                required_assets=tuple(dict.fromkeys((*required_assets, *produced,
                                    *sorted(scope['required_source_assets'])))), run_id=parent_id)
                            scope['published_path'] = published
                        elif status in {'failed', 'cancelled', 'interrupted'}:
                            store.finish_run(parent_id, 'failed' if status == 'interrupted' else status,
                                             reason='native stage reported ' + status)
                        else:
                            raise ValueError('unsupported native stage terminal status')
            except BaseException as failure:
                primary = failure
                try:
                    with store._db() as db:
                        active = db.execute("SELECT 1 FROM native_bindings WHERE run_id=? AND state='active'", (parent_id,)).fetchone()
                    if not active and store.run_status(parent_id)['execution_status'] == 'running':
                        store.finish_run(parent_id, 'failed', reason=str(failure))
                except BaseException as secondary:
                    failure.add_note(f'Store failure status preservation failed: {secondary!r}')
                failure.add_note('Store run_id: ' + parent_id)
                raise
    except BaseException as failure:
        if primary is not None and failure is not primary:
            primary.add_note(f'Store control release failed: {failure!r}')
            raise primary
        raise


def recover_managed_native_store_stage(store, asset_id: str, *, context: ExecutionContext) -> bool:
    """Replay only an already terminal, fully proved Store stage after writer loss."""
    from contextlib import ExitStack
    from msplatform.execution.native_source_guard import _group_binding_operations, _validate_bound_stage_operations
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.manifest_records import owned_portable_file, require_completed_terminal_publication, record_path

    pending_terminal = None

    def verify(stage_directory):
        nonlocal pending_terminal
        runs = stage_directory / "runs"
        candidates = list(runs.iterdir()) if runs.is_dir() else []
        if len(candidates) != 1 or not candidates[0].is_dir():
            raise ValueError("native Store stage run identity is unavailable")
        root = candidates[0]
        if (not stage_directory.is_relative_to(store.root / "assets" / "native_stage")
                or store.asset_id_at_path(stage_directory.relative_to(store.root)) != asset_id
                or root.resolve(strict=True) != root):
            raise ValueError("native Store stage recovery root differs")
        manifest_path = root / "run_manifest.json"
        journal = root / TERMINAL_JOURNAL_NAME
        pending = journal.exists() or journal.is_symlink()
        if pending:
            owned_portable_file(root, TERMINAL_JOURNAL_NAME, label="terminal publication journal")
            owned_portable_file(root, TERMINAL_LOCK_NAME, label="terminal publication lock")
        else:
            require_completed_terminal_publication(manifest_path)
        manifest = _json(manifest_path)
        completion_path, request_path = root / "results/execution_completion.json", root / "inputs/execution_request.json"
        completion, request = _json(completion_path), _json(request_path)
        request_version = stage_wire_version(request, "request")
        if stage_wire_version(completion, "completion") != request_version:
            raise ValueError("native Store stage wire versions differ")
        descriptor, action = request_stage_action(request)
        terminal_status = completion.get("status")
        if (terminal_status not in {"success", "failed", "interrupted", "cancelled"}
                or manifest.get("status") != terminal_status
                or manifest.get("run_id") != root.name or completion.get("run_id") != root.name
                or descriptor.get("run_id") != root.name
                or request.get("paths", {}).get("artifact_root") != str(store.root)):
            raise ValueError("native Store stage terminal identity differs")
        for name in ("execution_request", "run_config"):
            verify_record("native stage recovery " + name, completion[name])
        writer = completion.get("writer_completion", {})
        operations = writer.get("operations", [])
        adaptive = completion.get("adaptive_operation_plan")
        if adaptive is not None and manifest["outputs"].count(adaptive) != 1:
            raise ValueError("Adaptive operation plan is not an exact sealed manifest output")
        expected = effective_stage_operation_ids(root, request, completion)
        native_process_receipt.validate_writer_completion(writers_stopped=True, expected_operation_ids=expected,
            operations=operations, resource_releases=writer.get("resource_releases", []))
        operation_ids = {item["operation_id"] for item in operations}
        if terminal_status == "success" and operation_ids != set(expected):
            raise ValueError("successful native stage does not prove every operation")
        with store._db() as db:
            row = db.execute("SELECT work FROM assets WHERE id=?", (asset_id,)).fetchone()
            token = row[0][len("inplace:"):]
            bindings = db.execute(f"""SELECT b.operation_id,b.state,b.worker_pid,b.worker_started,b.completion,
                b.host_token,b.host_state_path,b.host_file_id,b.id FROM native_bindings b
                JOIN native_binding_controls c ON c.binding_id=b.id
                WHERE c.control_id=? AND {NATIVE_STAGE_WRITER_PREDICATE}""", (token,)).fetchall()
            if any(bound[1] != "complete" for bound in bindings):
                raise ValueError("native Store stage binding completion is unavailable")
            bound_operations = set()
            grouped = {}
            for bound in bindings:
                if bound[0] != "group":
                    bound_operations.add(bound[0])
                    continue
                proof = json.loads(bound[4]) if bound[4] else {}
                for item in _group_binding_operations(db, bound, proof, expected_operation_ids=expected):
                    name = item["operation_id"]
                    if name in grouped:
                        raise ValueError("native Store stage group operation has multiple bindings")
                    grouped[name] = (item, proof)
        if bound_operations & grouped.keys():
            raise ValueError("native Store stage group operation has multiple bindings")
        group_writer = [item for item in operations if item["operation_id"] in grouped]
        _validate_bound_stage_operations(group_writer, writer.get("resource_releases", []), grouped)
        if terminal_status == "success" and any(item["observation"]["returncode"] != 0 for item in group_writer):
            raise ValueError("successful native stage has a failed group operation")
        bound_operations.update(grouped)
        if (not operation_ids <= bound_operations
                or (terminal_status == "success" and bound_operations != set(expected))):
            raise ValueError("native Store stage binding completion is unavailable")
        records = [*manifest.get("inputs", {}).values(), *manifest.get("outputs", [])]
        if pending:
            if (request_version != 2 or action.get("owner_kind") != "managed_action"
                    or record_path(completion["execution_request"], base_dir=root) != request_path
                    or record_path(completion["run_config"], base_dir=root) != root / "run_config.json"):
                raise ValueError("terminal journal lacks the current managed stage authority")
            records += [manifest["run_config"], file_record(manifest_path, document=manifest)]
        with ExitStack() as guards:
            seen = {}
            for record in records:
                path = record_path(record, base_dir=root)
                identity = (record["bytes"], str(record["sha256"]).upper())
                if path in seen:
                    if seen[path] != identity:
                        raise ValueError("native stage recovery contains conflicting file records")
                    continue
                seen[path] = identity
                guards.enter_context(guarded_file_identity(path, expected_bytes=identity[0], expected_sha256=identity[1]))
            alias = completion_runtime(completion).get("execution_alias")
            if pending:
                if not {completion_path, request_path, root / "run_config.json", root / "summary.json",
                        root / "retention_actions.json", root / "logs/file_roles.json"} <= seen.keys():
                    raise ValueError("terminal journal lacks recorded stage evidence")
                pending_terminal = root, completion, alias
                terminal_guards.enter_context(guards.pop_all())
            elif alias and Path(alias).exists():
                remove_execution_alias(context, Path(alias), root)
        if terminal_status == "success":
            return "ready", None
        return "failed", native_stage_failure_reason(completion)

    def acknowledge(stage_directory, records):
        if pending_terminal is None:
            return None
        root, completion, alias = pending_terminal
        journal = (root / TERMINAL_JOURNAL_NAME).relative_to(stage_directory).as_posix()
        _complete_published_stage(root, completion, records[journal])
        if alias and Path(alias).exists():
            remove_execution_alias(context, Path(alias), root)
        return journal

    with ExitStack() as terminal_guards:
        return store._recover_inplace_asset(asset_id, verify=verify, after_inventory=acknowledge)


def _native_stage_bindings(store: Any, asset_id: str) -> list[dict[str, str]]:
    with store._db() as db:
        rows = db.execute(f"""SELECT b.run_id,b.operation_id,b.state FROM assets a
            JOIN native_binding_controls c ON c.control_id=substr(a.work,9)
            JOIN native_bindings b ON b.id=c.binding_id
            WHERE a.id=? AND a.work LIKE 'inplace:%' AND {NATIVE_STAGE_WRITER_PREDICATE}""", (asset_id,)).fetchall()
    return [dict(run_id=row[0], operation_id=row[1], state=row[2]) for row in rows]


def _verify_recovery_stage(store: Any, asset_id: str, *, project: str,
                           modes: set[str]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    stage = store.asset_status(asset_id)
    guard = store.claim_verified(asset_id) if stage["state"] == "ready" else nullcontext(Path(stage["path"]))
    with guard as directory:
        runs = directory / "runs"
        candidates = list(runs.iterdir()) if runs.is_dir() else []
        if len(candidates) != 1 or not candidates[0].is_dir():
            raise ValueError("Store recovery requires one terminal run")
        root = candidates[0]
        manifest = None
        manifest_path = root / "run_manifest.json"
        if manifest_path.is_file():
            manifest = _json(manifest_path)
            if (manifest.get("role") != "simulation_run_manifest" or manifest.get("project") != project
                    or manifest.get("mode") not in modes or manifest.get("run_id") != root.name):
                raise ValueError("recovery stage differs from the requested operation")
        elif stage["state"] != "failed":
            raise ValueError("Store recovery requires terminal manifest evidence")
        else:
            with store._db() as db:
                row = db.execute("SELECT records FROM assets WHERE id=?", (asset_id,)).fetchone()
            records = json.loads(row[0]) if row and row[0] else {}
            if any(Path(name).name == "run_manifest.json" for name in records):
                raise ValueError("failed Store stage is missing its sealed terminal manifest")
        bindings = _native_stage_bindings(store, asset_id)
        if not bindings:
            request_path = root / "inputs/execution_request.json"
            completion_path = root / "results/execution_completion.json"
            if not request_path.is_file() or not completion_path.is_file():
                raise ValueError("Store recovery cannot prove the native stage run binding")
            request = _json(request_path)
            completion = _json(completion_path)
            writer = completion.get("writer_completion", {})
            request_version = stage_wire_version(request, "request")
            if stage_wire_version(completion, "completion") != request_version:
                raise ValueError("Store recovery stage wire versions differ")
            descriptor, action = request_stage_action(request)
            if (descriptor.get("run_id") != root.name
                    or request.get("paths", {}).get("artifact_root") != str(store.root)
                    or completion.get("run_id") != root.name
                    or completion.get("status") not in {"success", "failed", "interrupted"}
                    or (manifest is not None and manifest.get("status") != completion.get("status"))
                    or writer.get("operations") != [] or writer.get("resource_releases") != []):
                raise ValueError("Store recovery cannot prove the native stage run binding")
            if request.get("expected_operation_ids") != []:
                from msplatform.io.manifest_records import record_path, require_completed_terminal_publication

                # The managed session declares an operation's files before dispatch.
                # A nonempty plan is not evidence that one of those writers started.
                registered = store.native_run_status(root.name)
                file_roles = completion.get("file_roles")
                if (request_version != 2 or action.get("owner_kind") != "managed_action"
                        or completion.get("status") != "failed" or manifest is None
                        or registered is None or registered["asset_id"] != asset_id
                        or registered["path"] != directory
                        or not isinstance(request.get("expected_operation_ids"), list)
                        or not isinstance(file_roles, dict) or not file_roles
                        or any(Path(path).name.startswith("operation_") for path in file_roles)):
                    raise ValueError("Store recovery cannot prove the native stage run binding")
                require_completed_terminal_publication(manifest_path)
                completion_records = [row for row in manifest.get("outputs", [])
                                      if record_path(row, base_dir=root) == completion_path]
                if (len(completion_records) != 1
                        or record_path(completion["execution_request"], base_dir=root) != request_path):
                    raise ValueError("Store recovery cannot prove the native stage run binding")
                verify_record("pre-launch recovery completion", completion_records[0], base_dir=root)
                verify_record("pre-launch recovery request", completion["execution_request"], base_dir=root)
                verify_record("pre-launch recovery run config", completion["run_config"], base_dir=root)
        with store._db() as db:
            active = db.execute("""SELECT 1 FROM assets a
                JOIN native_binding_controls c ON c.control_id=substr(a.work,9)
                JOIN native_bindings b ON b.id=c.binding_id
                WHERE a.id=? AND a.work LIKE 'inplace:%' AND b.state='active'""", (asset_id,)).fetchone()
        if active:
            raise ValueError("active native binding prevents Store recovery")
    return stage, bindings


def _recovery_publication(store, run_id: str, status: Mapping[str, Any]) -> tuple[Path, dict[str, Any]]:
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.strict_json import load_json_object

    location = store.root / status["run_path"]
    if status["publication_status"] == "publishing":
        work = store.root / status["work_path"]
        if work.exists():
            if location.exists():
                raise ValueError("ambiguous interrupted publication")
            location = work
    with store._db() as db:
        row = db.execute("SELECT records FROM runs WHERE id=?", (run_id,)).fetchone()
    recorded = json.loads(row[0]).get("run_manifest.json") if row else None
    if not isinstance(recorded, dict):
        raise ValueError("Store publication recovery record identity differs")
    try:
        path = location / "run_manifest.json"
        with guarded_file_identity(path, expected_bytes=recorded["bytes"], expected_sha256=recorded["sha256"]):
            manifest = load_json_object(path)
    except (OSError, ValueError) as error:
        raise ValueError("Store publication manifest is missing or modified") from error
    return location, manifest


def _published_stage_receipts(store, location: Path, publication: Mapping[str, Any],
                              required_stages: Mapping[Path, str]) -> set[str]:
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.strict_json import load_json_object

    produced = set()
    for name, record in publication["files"].items():
        path = Path(name)
        if len(path.parts) != 1 or not name.startswith("native-result-") or path.suffix != ".json":
            continue
        receipt_path = location / path
        with guarded_file_identity(receipt_path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]):
            receipt = load_json_object(receipt_path)
        stage_wire_version(receipt, "result")
        stage_run = Path(receipt.get("run_directory", ""))
        asset_id = required_stages.get(stage_run.parent.parent)
        reference = receipt.get("manifest", {})
        if (receipt.get("stage") != "complete" or receipt.get("status") != "success"
                or asset_id is None or asset_id in produced or stage_run.parent.name != "runs"
                or path.name != f"native-result-{stage_run.name}.json"
                or reference.get("path") != str(stage_run / "run_manifest.json")):
            raise ValueError("Store stage receipt does not bind a produced stage to this publication")
        verify_record("Store stage receipt manifest", reference, base_dir=store.root)
        produced.add(asset_id)
    return produced


def recover_store_stage(context: ExecutionContext | None, *, artifact_store: Any,
                        stage_asset_id: str | None = None, store_run_id: str | None = None,
                        project: str, modes: set[str]) -> dict[str, Any]:
    """Verify exact Store attribution before replaying terminal writes."""
    if not stage_asset_id and not store_run_id:
        raise ValueError("Store recovery requires an exact stage asset or Store run ID")
    if stage_asset_id is not None and (not isinstance(stage_asset_id, str) or not stage_asset_id.strip()):
        raise ValueError("Store recovery requires an exact stage asset ID")
    if store_run_id is not None and (not isinstance(store_run_id, str) or not store_run_id.strip()):
        raise ValueError("Store recovery requires an exact Store run ID")

    bindings = (_native_stage_bindings(artifact_store, stage_asset_id)
                if stage_asset_id is not None and store_run_id is not None else [])
    status = artifact_store.run_status(store_run_id) if store_run_id is not None else None
    publication = None
    published_ids = set()
    child_ids = set()
    if status is not None and status["publication_status"] in {"ready", "publishing"}:
        location, publication = _recovery_publication(artifact_store, store_run_id, status)
        required = publication.get("required_assets")
        if (publication.get("schema_version") != 1 or publication.get("run_id") != store_run_id
                or not isinstance(publication.get("files"), dict)
                or not isinstance(required, list) or not all(isinstance(item, str) for item in required)):
            raise ValueError("Store publication recovery record identity differs")
        if stage_asset_id is not None and stage_asset_id not in required:
            raise ValueError("Store stage and parent publication do not match")
        published_ids = set(required)

    if status is not None:
        bound_parent_ids = {row["run_id"] for row in bindings}
        with artifact_store._db() as db:
            rows = db.execute(f"""SELECT DISTINCT a.id FROM native_bindings b
                JOIN native_binding_controls c ON c.binding_id=b.id
                JOIN assets a ON a.work='inplace:'||c.control_id
                WHERE b.run_id=? AND {NATIVE_STAGE_WRITER_PREDICATE}""",
                (store_run_id,)).fetchall()
        child_ids = {row[0] for row in rows}
        if publication is not None:
            native_root = artifact_store.root / "assets" / "native_stage"
            required_stages = {}
            for candidate in published_ids:
                try:
                    candidate_path = Path(artifact_store.asset_status(candidate)["path"])
                except KeyError:
                    continue
                if candidate_path.is_relative_to(native_root):
                    required_stages[candidate_path] = candidate
            child_ids.update(_published_stage_receipts(artifact_store, location, publication, required_stages))
            if not child_ids:
                # Old pure software publications without parent receipts or bindings.
                child_ids.update(required_stages.values())
            for borrowed in set(required_stages.values()) - child_ids:
                with artifact_store.claim_verified(borrowed):
                    pass
        if not bindings and stage_asset_id in child_ids:
            bound_parent_ids.add(store_run_id)
        if stage_asset_id is not None and (store_run_id not in bound_parent_ids or stage_asset_id not in child_ids):
            raise ValueError("Store stage is not bound to the requested parent run")
        if not child_ids:
            raise ValueError("Store run does not prove ownership of a native workflow stage")
        if publication is not None and not child_ids <= published_ids:
            raise ValueError("Store parent binding is absent from its publication record")
        if stage_asset_id is None:
            for candidate in child_ids:
                _verify_recovery_stage(artifact_store, candidate, project=project, modes=modes)
        if (status["publication_status"] not in {"ready", "publishing"}
                and not (status["execution_status"] == "failed"
                         and status["publication_status"] == "unpublished")):
            raise ValueError("Store run is not eligible for publication recovery")

    stage_recovered = False
    if stage_asset_id is not None:
        _verify_recovery_stage(artifact_store, stage_asset_id, project=project, modes=modes)
        stage_recovered = recover_managed_native_store_stage(artifact_store, stage_asset_id, context=context)
    if status is None:
        run_recovered = False
    elif status["publication_status"] in {"ready", "publishing"}:
        run_recovered = artifact_store.recover_run_publication(store_run_id)
    else:
        run_recovered = False
    return dict(stage_recovered=stage_recovered, run_recovered=run_recovered,
        stage=artifact_store.asset_status(stage_asset_id) if stage_asset_id is not None else None,
        run=artifact_store.run_status(store_run_id) if store_run_id is not None else None)


def publish_historical_release_evidence(store, *, manifest_record: Mapping[str, Any], project_id: str,
                                        artifact_project_root: Path, asset_roles: tuple[str, ...],
                                        reserve_bytes: int) -> dict[str, Any]:
    """Publish neutral references to a guarded historical v1 release, not its grade."""
    import hashlib
    from contextlib import ExitStack
    from msplatform.execution.native_source_guard import guard_formal_v1
    from msplatform.results.release_evidence import decode_historical_release
    if type(reserve_bytes) is not int or reserve_bytes <= 0:
        raise ValueError("an explicit positive Store reservation is required")
    with guard_formal_v1(manifest_record, project_id=project_id,
                         artifact_project_root=artifact_project_root, asset_roles=asset_roles) as (manifest, paths):
        evidence = decode_historical_release(manifest, manifest_record, paths)
        payload = (json.dumps(evidence, sort_keys=True, ensure_ascii=False, allow_nan=False, indent=2) + "\n").encode("utf-8")
        key = "historical-release:" + hashlib.sha256(payload).hexdigest()
        run_id, work = store.begin_run()
        with store.run_writer(run_id):
            try:
                with store.reserve(reserve_bytes) as reservation, ExitStack() as claims:
                    store.mark_running(run_id)
                    cached = claims.enter_context(store.claim_key(key))
                    required_bytes = len(payload) * (2 if cached is None else 1)
                    if required_bytes > reserve_bytes:
                        raise ValueError("historical evidence exceeds its Store reservation")
                    written = 0
                    if cached is None:
                        cache_work = store.new_work()
                        (cache_work / "reference.json").write_bytes(payload)
                        written += len(payload)
                        asset_id, _ = claims.enter_context(store.put_asset_claimed(
                            "historical_evidence", key, cache_work, retention="cache"))
                        reused = False
                    else:
                        asset_id, asset_path = cached
                        if (asset_path / "reference.json").read_bytes() != payload:
                            raise ValueError("historical release reference differs")
                        reused = True
                    (work / "evidence.json").write_bytes(payload)
                    written += len(payload)
                    if written > reserve_bytes:
                        raise ValueError("historical evidence exceeds its Store reservation")
                    store.reservation_written(reservation, reserve_bytes - written)
                    _, published = store.publish_run(work, run_id=run_id, provenance_assets=(asset_id,))
            except BaseException as error:
                status = store.run_status(run_id)["execution_status"]
                if status == "queued":
                    store.set_queued_reason(run_id, str(error))
                elif status == "running":
                    store.finish_run(run_id, "cancelled" if isinstance(error, KeyboardInterrupt) else "failed", reason=str(error))
                raise
    return {"run_id": run_id, "run_path": str(published), "reference_asset": asset_id,
            "reference_reused": reused, "source_scope": "historical_evidence_only"}


@contextmanager
def read_historical_release_evidence(store, run_id: str):
    """Hold the exact external source identities throughout caller consumption."""
    from msplatform.execution.native_source_guard import guard_formal_v1
    from msplatform.results.release_evidence import decode_historical_release
    evidence = _json(store.inspect_run(run_id) / "evidence.json")
    record = evidence["source_manifest"]
    project_root = Path(record["path"]).resolve().parent.parent
    with guard_formal_v1(record, project_id=evidence["project_id"],
                         artifact_project_root=project_root, asset_roles=tuple(evidence["selected_roles"])) as (manifest, paths):
        if decode_historical_release(manifest, record, paths) != evidence:
            raise ValueError("historical release evidence no longer matches its source")
        yield evidence


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"Owner record is not an object: {path}")
    return value


def _retention_api(classifier, completion_api: Callable[[], Any] | None):
    return (classifier,
        partial(retention_policy.load_failed_recovery_exemptions, classifier=classifier, completion_api=completion_api),
        partial(retention_policy.validate_retained_files, classifier=classifier),
        retention_policy.validate_retention)


def _terminal_outputs(root, file_roles, adaptive):
    return [*(Path(name) for name in file_roles if Path(name).parent == root / "logs" and Path(name).is_file()),
            *([Path(adaptive["path"])] if adaptive is not None else [])]


def _complete_published_stage(root: Path, completion: Mapping[str, Any], journal_record: Mapping[str, Any]) -> None:
    """Acknowledge only the final unlink gap, with sealed evidence still write-guarded."""
    roles = dict(completion["file_roles"])
    for name in _TERMINAL_METADATA:
        if roles.setdefault(str(root / name), "required_evidence") != "required_evidence":
            raise ValueError("terminal metadata retention role differs")
    if _json(root / "logs/file_roles.json") != dict(schema_version=1, role="run_session_file_roles",
            run_id=completion["run_id"], file_roles=roles):
        raise ValueError("terminal file-role evidence differs from completion")

    def classify(path, **_):
        name = str(path.resolve())
        if name not in roles:
            raise ValueError(f"Run contains an undeclared file: {name}")
        return roles[name]

    completion_path = root / "results/execution_completion.json"
    if _json(root / "retention_actions.json").get("status") != "complete":
        raise ValueError("terminal retention has not completed")
    # The guarded, already complete receipt takes the read-only resume path.
    retention_policy.apply_retention(root / "run_config.json", classifier=classify, resume=True,
        recovery_inputs=(root / "inputs/execution_request.json", completion_path),
        preserve_paths=map(Path, completion["retention_preserve_paths"]), failed_run=completion["status"] != "success")
    publish_stage_terminal(completion_path, root / "logs/capacity_session.json", None,
        retention_api=lambda: _retention_api(classify, None),
        additional_output_paths=_terminal_outputs(root, roles, completion.get("adaptive_operation_plan")),
        published_journal_record=journal_record)


def validate_recorded_writer_completions(manifest_paths: Sequence[Path]) -> None:
    """Check retained writer exit and release facts from the selected runs."""
    for manifest in manifest_paths:
        if manifest.name != "run_manifest.json":
            continue
        completion_path = manifest.parent / "results/execution_completion.json"
        if not completion_path.is_file():
            continue
        writer = _json(completion_path).get("writer_completion", {})
        operations = writer.get("operations", [])
        native_process_receipt.validate_writer_completion(writers_stopped=True,
            expected_operation_ids=tuple(row.get("operation_id") for row in operations),
            operations=operations, resource_releases=writer.get("resource_releases", []), powershell_owner=True)


def _writer_completion(session: RunSession) -> dict[str, Any]:
    return native_process_receipt.validate_writer_completion(writers_stopped=session.writers_stopped,
        expected_operation_ids=session.expected_operation_ids, operations=session.operations,
        resource_releases=session.resource_releases)

def _result(session: RunSession, **fields: Any) -> dict[str, Any]:
    value = dict(schema_version=2, role="managed_stage_result",
        run_directory=str(session.artifact_run_dir), execution_request=str(session.execution_request),
        **fields)
    write_json_atomic(session.result_path, value)
    return value


def _publish(session: RunSession, request: Mapping[str, Any], completion: Mapping[str, Any],
             completion_api: Callable[[], Any] | None) -> dict[str, Any]:
    root = session.artifact_run_dir
    completion_path = root / "results/execution_completion.json"
    verify_record("completion request", completion["execution_request"])
    verify_record("completion run config", completion["run_config"])
    _writer_completion(session)
    if effective_stage_operation_ids(root, request, completion) != session.expected_operation_ids:
        raise ValueError("Finalization operation plan differs from its managed session")
    _, action = request_stage_action(request)
    for index, authority in enumerate([action["entrypoint"], *request["capacity"]["commitment_inputs"]]):
        verify_record(f"owner authority {index}", authority)
    if completion["status"] not in {"success", "failed", "interrupted"}:
        raise ValueError("Workflow completion status differs")
    for name in _TERMINAL_METADATA:
        session.declare_file(root / name, "required_evidence")
    retention_path = root / "retention_actions.json"
    if not retention_path.exists() or _json(retention_path).get("status") != "complete":
        retention_policy.apply_retention(session.run_config,
            classifier=session.classify_file, completion_api=completion_api,
            preserve_paths=map(Path, completion["retention_preserve_paths"]),
            failed_run=completion["status"] != "success",
            recovery_inputs=(session.execution_request, completion_path),
            resume=retention_path.exists())
    outputs = _terminal_outputs(root, session.file_roles, completion.get("adaptive_operation_plan"))
    return publish_stage_terminal(completion_path, root / "logs/capacity_session.json", None,
        retention_api=lambda: _retention_api(session.classify_file, completion_api),
        additional_output_paths=[*outputs, *getattr(session, "_additional_failed_evidence", ())])


def _finalize(session: RunSession, request: dict[str, Any], completion: dict[str, Any], *,
              completion_api: Callable[[], Any] | None) -> dict[str, Any]:
    _writer_completion(session)
    session.discard_native_work()
    session.close_immutable_inputs(run_owned_only=True)
    _publish(session, request, completion, completion_api)
    session._store_account(session._store_stage_directory)
    alias = session.package.get("execution_alias")
    if alias:
        remove_execution_alias(session.context, Path(alias), session.artifact_run_dir)
    result = _result(session, status=completion["status"], stage="complete", writers_confirmed=True,
        resume_action=None, capacity_session=session.capacity_session,
        manifest=file_record(session.artifact_run_dir / "run_manifest.json", "required_evidence"),
        exception=completion["exception"])
    reason = None if completion["status"] == "success" else native_stage_failure_reason(completion)
    session._store_seal(failure_reason=reason)
    return result


def run_managed_stage(context: ExecutionContext, *, descriptor: Mapping[str, Any], run_id: str,
        payload: Mapping[str, Any], committed_new_bytes: int,
        commitment_inputs: Sequence[Mapping[str, Any]], retention: Mapping[str, Any],
        expected_operation_ids: Sequence[str], operation_dependencies: Mapping[str, Sequence[str]],
        action: Callable[[RunSession], Mapping[str, Any]], action_record: Mapping[str, Any],
        protected_paths: Sequence[Path] = (), protected_cache_keys: Sequence[str] = (),
        source_references: Sequence[Mapping[str, Any]] = (),
        expected_relative_paths: Sequence[str] = (), use_short_execution_path: bool = False,
        completion_api: Callable[[], Any] | None = None, artifact_store=None,
        adaptive_operations: bool = False) -> dict[str, Any]:
    """Create one package, run one bound action, then finalize with the sole journal.

    The action returns status, summary, output_paths, required_output_paths,
    retention_preserve_paths, and manifest_extra_fields. A failure is re-raised
    after safe finalization; its secondary errors never replace that first error.
    An action exception may carry explicit failure_output_paths. Only actual,
    declared files inside this run are published after writer closure is proven.
    """
    validate_run_id(run_id)
    if artifact_store is None and _STORE_STAGE.get() is None:
        raise ValueError('managed stage requires an explicit ArtifactStore or managed native Store scope')
    if artifact_store is not None:
        scope = _STORE_STAGE.get()
        if scope is not None:
            if scope['store'] is not artifact_store:
                raise ValueError('nested native stage must use the parent Store')
        else:
            if protected_paths or protected_cache_keys or source_references:
                raise ValueError('standalone Store stage requires an explicit protected source scope')
            arguments = dict(locals())
            arguments.pop('context')
            arguments.pop('scope')
            arguments.pop('artifact_store')
            with standalone_native_store(artifact_store, task_key='standalone:' + run_id,
                                         budget=committed_new_bytes) as active_scope:
                result = run_managed_stage(context, **arguments)
                active_scope['reported_status'] = result['status']
            published = active_scope['published_path']
            return dict(result, store_run_id=active_scope['parent_run_id'],
                        store_run_path=str(published) if published is not None else None)
    environment = context.environment
    if environment is not None:
        if "execution_environment" in payload:
            raise ValueError("Execution environment provenance is owned by the managed stage")
        payload = dict(payload, execution_environment=environment)
    if (set(descriptor) != {"project", "mode", "software"}
            or not isinstance(descriptor["project"], str)
            or re.fullmatch(r"[a-z][a-z0-9_]*", descriptor["project"]) is None
            or not isinstance(descriptor["mode"], str) or not descriptor["mode"]
            or not isinstance(descriptor["software"], (list, tuple))):
        raise ValueError("Explicit workflow descriptor differs")
    retention_policy.validate_retention(dict(retention))
    if type(committed_new_bytes) is not int or committed_new_bytes < 0:
        raise ValueError("Workflow capacity requires a nonnegative integer commitment")
    if not commitment_inputs:
        raise ValueError("Workflow capacity requires its frozen budget authority")
    if environment is not None and environment["source"] is not None:
        commitment_inputs = [*commitment_inputs, environment["source"]]
    for index, record in enumerate([action_record, *commitment_inputs]):
        verify_record(f"owner authority {index}", dict(record))
    source_callable = action.func if isinstance(action, partial) else action
    source_path = inspect.getsourcefile(inspect.unwrap(source_callable))
    if source_path is None or Path(source_path).resolve() != Path(action_record["path"]).resolve():
        raise ValueError("Prepared callable source differs from its bound action record")
    ids = tuple(expected_operation_ids)
    if type(adaptive_operations) is not bool or (adaptive_operations and not ids):
        raise ValueError("Adaptive stage requires a boolean opt-in and an initial operation prefix")
    if (any(not isinstance(name, str) or not name for name in ids) or len(set(ids)) != len(ids)
            or any(name not in ids or any(parent not in ids or parent == name for parent in parents)
                   for name, parents in operation_dependencies.items())):
        raise ValueError("Declared operation identities or dependencies differ")
    store_scope = _STORE_STAGE.get()
    from msplatform.execution.native_artifact_controls import current_native_artifact_scope
    parent_scope = current_native_artifact_scope()
    if parent_scope is None or parent_scope["store"] is not store_scope["store"]:
        raise ValueError("Store native stage requires the existing protected parent scope")
    store = store_scope["store"]
    project = descriptor["project"]
    parent_path = Path(str(store.run_status(parent_scope["run_id"])["run_path"]))
    scope = (parent_path.parts[1] if project == "instrument_assembly" and len(parent_path.parts) == 4
             and parent_path.name.startswith("run-") else project)
    _asset, stage_directory, stage_claim, stage_seal = store_scope["lifetime"].enter_context(
        store.inplace_asset("native_stage", store_scope["task_key"] + ":" + run_id, run_id=run_id, scope=scope))
    store_scope['produced'].append(_asset)
    run_root = stage_directory / "runs" / run_id
    root = store.root
    result_path = parent_scope["work_directory"] / ("native-result-" + run_id + ".json")
    policy_selection = capture_capacity_policy(context.capacity_policy_path)
    policy_snapshot = policy_selection["snapshot"]
    capacity = dict(schema_version=1, role="store_native_stage_capacity", status="active",
                    owner="store-native:" + run_id, artifact_root=str(root),
                    lease_id=parent_scope["reservation_ids"][0], source_protection_leases=[],
                    capacity_policy=policy_selection)
    package = dict(artifact_run_dir=str(run_root), run_dir=str(run_root), execution_alias=None)
    session = RunSession(context, root, run_id, project, descriptor["mode"], package, capacity,
        run_root / "inputs/execution_request.json", result_path, ids, dict(operation_dependencies))
    session._store_seal = stage_seal
    session._store_account = store_scope["account"]
    session._native_work_store = store
    session._store_stage_directory = stage_directory
    session._store_managed = True
    primary = None
    finalized = False
    try:
        run_root.mkdir(parents=True, exist_ok=True)
        if not use_short_execution_path:
            report = path_capacity(context, run_root, expected_relative_paths=expected_relative_paths)
            use_short_execution_path = bool(expected_relative_paths and not report["legacy_windows_compatible"])
        if use_short_execution_path:
            alias = create_execution_alias(context, run_root, expected_relative_paths=expected_relative_paths)
            package.update(run_dir=alias["execution_alias"], execution_alias=alias["execution_alias"])
        for directory in ("inputs", "results", "logs"):
            (run_root / directory).mkdir()
        paths = dict(artifact_root=str(root), execution_root=str(context.execution_root),
                     host_resource_state_path=str(context.host_state_path))
        config = dict(schema_version=2, run_id=run_id, project=project, mode=descriptor["mode"],
            project_root=str(context.workspace), inputs={"execution_request": str(session.execution_request)},
            parameters=dict(payload), paths=paths, artifact_retention=dict(retention))
        request = dict(schema_version=2, role="managed_stage_request", stage=dict(descriptor, run_id=run_id),
            payload=dict(payload), capacity=dict(committed_new_bytes=committed_new_bytes,
                commitment_inputs=list(commitment_inputs), protected_paths=list(map(str, protected_paths)),
                protected_cache_keys=list(protected_cache_keys), source_references=list(source_references)),
            action=dict(owner_kind="managed_action", entrypoint=dict(action_record)), retention=dict(retention), paths=paths,
            expected_operation_ids=list(ids), operation_dependencies=dict(operation_dependencies),
            **({"adaptive_operations": True} if adaptive_operations else {}))
        for target in (session.run_config, session.execution_request, run_root / "run_manifest.json", run_root / "summary.json",
                       run_root / "logs/capacity_session.json", run_root / "results/execution_completion.json"):
            session.declare_file(target, "required_evidence")
        frozen_policy = session.declare_file(run_root / "inputs/capacity_policy.json", "required_evidence")
        write_json_atomic(frozen_policy, policy_snapshot)
        capacity["capacity_policy"]["frozen_record"] = file_record(frozen_policy, "required_evidence")
        request["capacity"]["policy"] = copy.deepcopy(capacity["capacity_policy"])
        write_json_atomic(session.execution_request, request)
        write_json_atomic(session.run_config, config)
        session.add_inputs([("capacity_policy", capacity["capacity_policy"]["frozen_record"]),
            *((f"owner_authority_{index}", dict(authority, retention_role="required_evidence"))
              for index, authority in enumerate(commitment_inputs, start=1))])
        write_json_atomic(run_root / "summary.json", dict(schema_version=1, status="checkpoint",
            role="run_package_initialization_summary", reason="Run package initialized; action has not executed"))
        write_json_atomic(run_root / "logs/capacity_session.json", capacity)
        checkpoint = build_run_manifest(session.run_config, "checkpoint",
            retention_api=lambda: _retention_api(session.classify_file, completion_api), software=list(descriptor["software"]),
            output_paths=[run_root / "summary.json"])
        write_json_atomic(run_root / "run_manifest.json", checkpoint)
        _result(session, status="pending", stage="prepared", resume_action="inspect_writer_completion")
        try:
            from msplatform.io.manifest_records import freeze_file
            source_action_path = Path(action_record["path"]).resolve()
            frozen_action = session.declare_file(run_root / "inputs" / "owner" / ("action" + source_action_path.suffix), "required_evidence")
            frozen_action.parent.mkdir(parents=True, exist_ok=True)
            frozen_action_record = freeze_file(source_action_path, frozen_action, retention_role="required_evidence")
            frozen_action_record.pop("source_path", None)
            if any(frozen_action_record[key] != action_record[key] for key in ("bytes", "sha256")):
                raise ValueError("Frozen action source differs from callable authority")
            verify_record("original action source after freeze", dict(action_record))
            verify_record("frozen action source after freeze", frozen_action_record)
            updated_request = copy.deepcopy(request)
            updated_request["action"]["source_entrypoint"] = dict(action_record)
            updated_request["action"]["entrypoint"] = frozen_action_record
            write_json_atomic(session.execution_request, updated_request)
            request = updated_request
            request_guard = nullcontext()
            if adaptive_operations:
                from msplatform.io.file_identity import guarded_file_identity
                frozen_request = file_record(session.execution_request, "required_evidence")
                session._adaptive_request_record = frozen_request
                request_guard = guarded_file_identity(session.execution_request,
                    expected_bytes=frozen_request["bytes"], expected_sha256=frozen_request["sha256"])
            session.add_input("owner_authority_0", frozen_action_record)
            from msplatform.execution.native_artifact_controls import protect_native_controls, protect_native_stage_writer
            with request_guard, protect_native_controls(store, run_id=parent_scope["run_id"],
                    claim_ids=(*parent_scope["claim_ids"], stage_claim),
                    reservation_ids=parent_scope["reservation_ids"], work_directory=parent_scope["work_directory"]), \
                 protect_native_stage_writer(store, parent_run_id=parent_scope["run_id"],
                                             stage_run_id=run_id, claim_id=stage_claim):
                result = dict(action(session))
        except BaseException as failure:
            primary = failure
            try:
                inputs = _json(session.run_config)["inputs"]
                if "owner_authority_0" not in inputs:
                    request = _json(session.execution_request)
                    current_authority = dict(request["action"]["entrypoint"], retention_role="required_evidence")
                    verify_record("fallback action authority", current_authority)
                    session.add_input("owner_authority_0", current_authority)
            except BaseException as secondary:
                failure.add_note(f"Action authority preservation failed: {secondary!r}")
                raise
            result = dict(status="failed", summary=dict(failure_reason=str(failure)),
                          output_paths=[], required_output_paths=[], retention_preserve_paths=[], manifest_extra_fields={})
        if set(result) != {"status", "summary", "output_paths", "required_output_paths",
                           "retention_preserve_paths", "manifest_extra_fields"}:
            raise ValueError("Prepared action completion fields differ")
        if result["status"] == "success" and (set(session._completed) != set(session.expected_operation_ids)
                or any(code != 0 for code in session._completed.values())):
            raise ValueError("Successful action did not complete all declared operations")
        _writer_completion(session)
        try:
            verify_record("original action source after action", dict(action_record))
        except (AssertionError, OSError, ValueError) as source_failure:
            if primary is not None:
                primary.add_note(f"Original action source changed after action: {source_failure!r}")
            else:
                primary = source_failure
                result = dict(status="failed", summary=dict(failure_reason=str(source_failure)),
                              output_paths=[], required_output_paths=[], retention_preserve_paths=[], manifest_extra_fields={})
        verify_record("current action authority after action", request["action"]["entrypoint"])
        if primary is not None:
            failure_outputs = getattr(primary, "failure_output_paths", ())
            if not isinstance(failure_outputs, (list, tuple)):
                raise ValueError("Action failure_output_paths must be explicit file paths")
            result["output_paths"] = list(failure_outputs)
        for value in [*result["output_paths"], *result["required_output_paths"], *result["retention_preserve_paths"]]:
            path = session.canonical_path(value)
            if not path.is_relative_to(run_root) or not path.is_file():
                raise ValueError("Workflow output must be an actual file inside its run")
            session.classify_file(path)
        if set(result["manifest_extra_fields"]) & set(checkpoint):
            raise ValueError("Manifest extra fields cannot overwrite reserved fields")
        result["summary"] = dict(result["summary"], status=result["status"], run_id=run_id)
        completion = dict(schema_version=2, role="managed_stage_completion", run_id=run_id, project=project,
            execution_request=file_record(session.execution_request, "required_evidence"),
            run_config=file_record(session.run_config, "required_evidence"), writer_completion=_writer_completion(session),
            exception=None if primary is None else dict(type=type(primary).__name__, message=str(primary),
                                                       notes=getattr(primary, "__notes__", [])), **result)
        for name in ("output_paths", "required_output_paths", "retention_preserve_paths"):
            completion[name] = [str(session.canonical_path(path)) for path in completion[name]]
        if session._adaptive_plan_record is not None:
            completion["adaptive_operation_plan"] = session._adaptive_plan_record
        if (adaptive_operations and session._adaptive_request_record is not None
                and completion["execution_request"] != session._adaptive_request_record):
            raise ValueError("Original adaptive execution request changed during its action")
        if effective_stage_operation_ids(run_root, request, completion) != session.expected_operation_ids:
            raise ValueError("Completion operation plan differs from its managed session")
        completion["file_roles"] = session.file_roles
        completion["runtime"] = package
        write_json_atomic(run_root / "results/execution_completion.json", completion)
        _result(session, status="pending", stage="completion", writers_confirmed=True,
                resume_action="resume_finalization")
        outcome = _finalize(session, request, completion, completion_api=completion_api)
        finalized = True
        if completion["status"] != "success":
            store_scope["sealed_stopped_failures"].add(_asset)
        if primary is not None:
            raise primary
        return outcome
    except BaseException as failure:
        if finalized and primary is failure:
            raise
        if primary is not None and primary is not failure:
            primary.add_note(f"Workflow finalization failed: {failure!r}")
            failure = primary
        try:
            _result(session, status="failed", stage="finalization" if session.writers_stopped else "writer_completion",
                writers_confirmed=session.writers_stopped, resume_action="resume_finalization" if
                    (run_root / "results/execution_completion.json").is_file() else "inspect_writer_completion",
                exception=dict(type=type(failure).__name__, message=str(failure), notes=getattr(failure, "__notes__", [])),
                capacity_session=capacity)
        except BaseException as secondary:
            failure.add_note(f"Workflow Result preservation failed: {secondary!r}")
        raise failure
    finally:
        try:
            session.close_immutable_inputs()
        except BaseException as release_failure:
            active_failure = primary if primary is not None else sys.exception()
            if active_failure is not None:
                active_failure.add_note(f"Immutable input session release failed: {release_failure!r}")
            else:
                raise
