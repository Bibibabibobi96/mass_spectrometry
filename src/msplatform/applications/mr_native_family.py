"""Produce one immutable MR Fast Adjust family in its own existing Store stage."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from functools import partial
from importlib.resources import files
import json
from pathlib import Path
import stat

from msplatform.applications.pa_family_store import hold_store_pa_family_generation
from msplatform.adapters.simion.standalone_pa_response_set import validate_standalone_pa_response_set
from msplatform.execution import powershell_action
from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.owner import current_managed_native_store, run_managed_stage, standalone_native_store
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.manifest_records import file_record, guarded_input_records, record_path, validate_file_record
from msplatform.io.strict_json import load_json_object
from msplatform.results.oa_mr_runtime import native_bank_identity


_NAMES = tuple(f'mrtof_analyzer_corridor.pa{i}' for i in range(9))
_RESOURCES = ('native_corridor_runtime_support.ps1',
    'native_fast_adjust_runtime_support.ps1', 'short_pa_path_support.ps1',
    'oa_mr_transport.ps1', 'assemble_native_fast_adjust_family.lua')


def _source_plan(directory, manifest, *, committed_new_bytes, limits):
    if manifest.get('schema_version') != 3:
        raise ValueError('Native family requires a current Store generation')
    responses = validate_standalone_pa_response_set(directory, manifest,
        'mrtof_analyzer_corridor.standalone_responses.json', expected_response_ids=tuple(range(1, 9)),
        inventory_is_verified=True)
    raw = [row for row in manifest['files'] if row['name'] == 'mrtof_analyzer_corridor.pa#']
    if len(raw) != 1:
        raise ValueError('Native family requires exactly one sealed raw array')
    sizes = [raw[0]['bytes'], *(row.bytes for row in responses)]
    if any(type(size) is not int or size <= 0 for size in sizes):
        raise ValueError('Native family source member sizes must be positive')
    # The producer retains nine native arrays and temporarily copies a source.
    # PA0 footer/log overhead is deliberately NOT guessed: the caller reserves
    # explicit headroom and the existing Store accountant enforces actual growth.
    minimum = sum(sizes) + max(sizes)
    if type(committed_new_bytes) is not int or committed_new_bytes <= minimum:
        raise ValueError('Native family requires explicit capacity above its source-derived lower bound')
    required = {'wall_clock_seconds', 'transient_run_directory_bytes', 'process_tree_working_set_bytes',
        'minimum_system_available_memory_bytes', 'compact_final_retained_bytes', 'automatic_retry_count'}
    if (set(limits) != required or any(type(limits[name]) is not int or limits[name] <= 0
            for name in required - {'automatic_retry_count'}) or limits['automatic_retry_count'] != 0
            or limits['transient_run_directory_bytes'] < committed_new_bytes
            or limits['compact_final_retained_bytes'] < sum(sizes)):
        raise ValueError('Native family requires explicit matching native limits and zero retries')
    return minimum


def _action(session, *, script, arguments, limits, records, cache_key, generation_sha256):
    value = powershell_action.action(session, operation_id='native_family_build', script=script,
        arguments=arguments, limits=limits, source_records=records, stage='pa_refine', include_all=True)
    if value['status'] != 'success':
        return value
    _read_owned_family(session.artifact_run_dir.resolve(), session.run_id,
        cache_key=cache_key, generation_sha256=generation_sha256)
    return value


def _read_owned_family(root, run_id, *, cache_key, generation_sha256):
    receipt_path = root/'results/native_family.json'
    receipt = load_json_object(receipt_path)
    runtime = receipt.get('runtime_receipt', {})
    identity = native_bank_identity(runtime)
    directory = root/'runtime/native_corridor_family'
    members = receipt.get('members', [])
    if (receipt.get('schema_version') != 1 or receipt.get('role') != 'mrtof_native_runtime_family'
            or receipt.get('status') != 'prepared' or receipt.get('run_id') != run_id
            or identity != dict(cache_key=cache_key.upper(), generation_sha256=generation_sha256.upper())
            or Path(runtime.get('controller_path', '')).resolve() != directory/_NAMES[0]
            or [row.get('name') for row in members] != list(_NAMES)
            or {p.name for p in directory.iterdir()} != set(_NAMES)):
        raise ValueError('Native family publication identity, phase or inventory differs')
    for row in members:
        if set(row) != {'name', 'bytes'} or type(row['bytes']) is not int or row['bytes'] <= 0:
            raise ValueError('Native family member metadata differs')
        source = directory/row['name']
        path = source.resolve(strict=True)
        facts = source.lstat()
        if (path != source or source.is_symlink() or getattr(facts, 'st_file_attributes', 0)
                & getattr(stat, 'FILE_ATTRIBUTE_REPARSE_POINT', 0) or not path.is_file()
                or facts.st_size != row['bytes'] or facts.st_mode & stat.S_IWRITE):
            raise ValueError('Native family member ownership, bytes or read-only seal differs')
    return receipt, directory


def produce_native_family(context, *, artifact_store, run_id, bank_generation_directory,
                          cache_key, generation_sha256, committed_new_bytes, limits, policy,
                          bank_records=()):
    """Build from one explicit current bank; no workpoint, resume or field selection.

    Return the normal managed-stage receipt. Its manifest and
    ``results/native_family.json`` are the only consumer handoff. The caller
    must keep the existing parent Store reservation large enough for actual
    native growth, and later claim this ready stage instead of copying arrays.
    """
    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('Native family producer requires its active parent Store')
    package = Path(str(files('msplatform'))).resolve(strict=True)
    resources = package/'adapters/simion/resources'
    script = package/'applications/resources/build_mr_native_family.ps1'
    with ExitStack() as held:
        generation_asset, directory, manifest = held.enter_context(hold_store_pa_family_generation(
            artifact_store, cache_key, generation_sha256, verify_payload=False))
        if Path(bank_generation_directory).resolve(strict=True) != directory.resolve(strict=True):
            raise ValueError('Native family explicit generation differs from its Store owner')
        _source_plan(directory, manifest, committed_new_bytes=committed_new_bytes, limits=limits)
        records = [*bank_records, file_record(script, 'required_evidence'), *(file_record(resources/name, 'required_evidence') for name in _RESOURCES),
                   file_record(package/'applications/resources/pa_family_source_lease.ps1', 'required_evidence')]
        records.extend(file_record(directory/name, 'required_evidence') for name in
            ('cache_manifest.json', 'mrtof_analyzer_corridor.standalone_responses.json'))
        held.enter_context(guarded_input_records(records))
        host = {name: str(getattr(context, name)) for name in
            ('workspace', 'python_executable', 'powershell_executable', 'host_state_path', 'policy_path', 'execution_root')}
        host['tools'] = {name: str(path) for name, path in context.tools.items()}
        arguments = dict(BankGenerationDirectory=str(directory), CacheKey=cache_key,
            GenerationSha256=generation_sha256, PythonExe=str(context.python_executable),
            HostContextJson=json.dumps(host))
        if scope['retain_source_assets']:
            scope['lifetime'].enter_context(artifact_store.claim(generation_asset))
            scope['required_source_assets'].add(generation_asset)
        return run_managed_stage(context, artifact_store=artifact_store,
            descriptor=dict(project='multi_reflection_tof', mode='native_runtime_family', software=['SIMION 2020', 'Python 3.11']),
            run_id=run_id, payload=dict(store_managed=True, bank_generation_sha256=generation_sha256),
            committed_new_bytes=committed_new_bytes, commitment_inputs=[policy, *records],
            retention=dict(policy_version=1, **{'class': 'solver_review'},
                reason='Read-only native Fast Adjust arrays required by downstream MR workpoints and flights.'),
            expected_operation_ids=['native_family_build'], operation_dependencies={},
            action=partial(_action, script=script, arguments=arguments, limits=limits, records=records,
                cache_key=cache_key, generation_sha256=generation_sha256),
            action_record=file_record(Path(__file__), 'required_evidence'),
            use_short_execution_path=True, completion_api=no_particle_batch_completion_api)


@contextmanager
def hold_native_response_bank(artifact_store, manifest_record):
    """Admit the current response-bank publication through its Store owner."""
    from msplatform.execution.native_source_guard import guard_ready_store_evidence, registered_store_stage

    manifest_record = validate_file_record(manifest_record, 'MR response bank manifest')
    manifest_path, bank_asset, _ = registered_store_stage(artifact_store, manifest_record)
    with guard_ready_store_evidence(artifact_store, manifest_record) as (manifest, hold):
        if (manifest.get('project'), manifest.get('mode'), manifest.get('run_id')) != (
                'multi_reflection_tof', 'native_corridor_detached_response_bank', manifest_path.parent.name):
            raise ValueError('MR native family requires its exact current response bank')
        publication = manifest_path.parent/'results/pa_family_cache_publication.json'
        selected = [record for record in manifest['outputs']
                    if record_path(record, base_dir=manifest_path.parent).resolve() == publication]
        if len(selected) != 1:
            raise ValueError('MR response bank lacks its exact cache publication')
        hold(selected, outputs_only=True)
        yield bank_asset, (manifest_record, *selected), load_json_object(publication)


def prepare_native_family(request, *, context, artifact_store, run_id, committed_new_bytes):
    """Publish the approved bank as a source with its own Store run lifecycle."""
    from msplatform.inputs.mr_operations import MrNativeFamilyRequest

    if type(request) is not MrNativeFamilyRequest:
        raise TypeError('expected MrNativeFamilyRequest')
    if current_managed_native_store() is not None:
        raise ValueError('Prepare an MR native family independently before submitting a consumer')
    validate_run_id(run_id)
    stage, policy = read_stage_policy(context, 'prepare_mr_native_family', required_roles=('solver_native_binary',))
    if stage['artifact_retention']['class'] != 'solver_review':
        raise ValueError('MR native family requires explicit solver_review retention')
    limits = stage['limits']
    if type(committed_new_bytes) is not int or not 0 < committed_new_bytes <= limits['transient_run_directory_bytes']:
        raise ValueError('MR native family requires an explicit reservation within its stage limits')
    with hold_native_response_bank(artifact_store, request.response_bank_manifest) as (bank_asset, records, bank):
        with standalone_native_store(artifact_store, task_key='mr-native-family:'+run_id,
                                     budget=committed_new_bytes, required_assets=(bank_asset,)) as scope:
            result = produce_native_family(context, artifact_store=artifact_store, run_id=run_id,
                bank_generation_directory=bank['generation_directory'], cache_key=bank['cache_key'],
                generation_sha256=bank['generation_sha256'], committed_new_bytes=committed_new_bytes,
                limits=limits, policy=policy, bank_records=records)
            scope['reported_status'] = result['status']
    return dict(result, store_run_id=scope['parent_run_id'],
                store_run_path=str(scope['published_path']) if scope['published_path'] else None)


@contextmanager
def hold_native_family(artifact_store, producer_manifest, *, cache_key, generation_sha256):
    """Claim one published family and deny writes through the borrowing scope.

    This uses the existing ready-stage guard without a faster custody shortcut:
    it verifies the complete Store asset once and the nine selected arrays once
    more while acquiring their live deny-write handles. No extra PA hash is
    computed here. Callers must retain this context during use and freeze the
    returned small owner binding; the native arrays must never be copied or
    opened by a writer.
    """
    from msplatform.execution.native_source_guard import guard_ready_store_evidence, registered_store_stage

    scope = current_managed_native_store()
    if scope is not None and scope['store'] is not artifact_store:
        raise ValueError('Native family consumer requires the same active Store')
    path, asset_id, _ = registered_store_stage(artifact_store, producer_manifest)
    root = path.parent
    with guard_ready_store_evidence(artifact_store, producer_manifest) as (manifest, hold):
        if (manifest.get('project') != 'multi_reflection_tof'
                or manifest.get('mode') != 'native_runtime_family' or manifest.get('run_id') != root.name):
            raise ValueError('Native family requires its exact current producer')
        receipt_path = root/'results/native_family.json'
        receipts = [row for row in manifest['outputs'] if Path(row['path']).resolve() == receipt_path]
        if len(receipts) != 1:
            raise ValueError('Native family producer lacks its unique current receipt')
        hold(receipts, outputs_only=True)
        receipt, directory = _read_owned_family(root, root.name,
            cache_key=cache_key, generation_sha256=generation_sha256)
        members = []
        for member in receipt['members']:
            selected = [row for row in manifest['outputs']
                if Path(row['path']).resolve() == directory/member['name']]
            if (len(selected) != 1 or selected[0].get('retention_role') != 'solver_native_binary'
                    or selected[0]['bytes'] != member['bytes']):
                raise ValueError('Native family array lacks its unique canonical FileRecord')
            members.append(selected[0])
        hold(members, outputs_only=True)
        if scope is not None and scope['retain_source_assets']:
            scope['required_source_assets'].add(asset_id)
        yield dict(producer_manifest=dict(producer_manifest), family_receipt=receipts[0],
            directory=str(directory), controller_path=str(directory/_NAMES[0]), members=members,
            cache_key=cache_key, generation_sha256=generation_sha256)
