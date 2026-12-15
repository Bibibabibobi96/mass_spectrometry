"""Compose existing native PA stages under one explicit ArtifactStore lifecycle."""
from __future__ import annotations
from contextlib import ExitStack
from functools import partial
import json
from pathlib import Path
from typing import Any, Mapping, Sequence
from msplatform.io.manifest_records import file_record
from msplatform.adapters.simion import pa_family_records as _records
from msplatform.adapters.simion import coarse_raw_pa as _coarse_raw
from msplatform.adapters.simion.pa_identity import PAFamilyCacheError, require_regional_field_match
from msplatform.applications import pa_family_store as _store
from msplatform.applications import mr_geometry_admission


def _pa_operation_source_records():
    """Freeze the exact current owners separated from the former single worker file."""
    return [file_record(path.resolve(), 'required_evidence') for path in (
        Path(_records.__file__), Path(_store.__file__),
        Path(__file__).with_name('pa_family_worker.py'),
    )]


def _store_coarse_action(session, *, script: Path, action_arguments: Sequence[str],
                         source_records: Sequence[Mapping[str, Any]], prepared_identity: Mapping[str, Any],
                         prepared_gem: str) -> dict[str, Any]:
    """Bind the mandatory, already derived coarse identity and GEM to this run."""
    identity = session.input_dir / 'coarse_raw_identity.json'
    gem = session.input_dir / 'mrtof_analyzer.gem'
    prepared_records = {}
    for name, path, content, newline in (
        ('coarse_raw_identity', identity, json.dumps(prepared_identity, indent=2, sort_keys=True) + '\n', None),
        ('coarse_raw_gem', gem, prepared_gem, '\n'),
    ):
        target = session.declare_file(path, 'required_evidence')
        with target.open('x', encoding='utf-8', newline=newline) as stream:
            stream.write(content)
        prepared_records[name] = file_record(target, 'required_evidence')
    session.add_inputs(prepared_records.items())
    return _store_pa_action(session, script=script,
        action_arguments=[*action_arguments, '-PreparedIdentityPath', str(identity), '-PreparedGemPath', str(gem)],
        source_records=[*prepared_records.values(), *source_records])


def _store_pa_action(session, *, script: Path, action_arguments: Sequence[str],
                     source_records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Run the owner's reviewed PowerShell argument vector inside its Store stage."""
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.execution.stage_sources import declare_stage_payload

    package = session.declare_file(session.input_dir / 'native_action_package.json', 'required_evidence')
    write_json_atomic(package, {'run_dir': str(session.run_dir), 'artifact_run_dir': str(session.artifact_run_dir), 'input_dir': str(session.input_dir), 'result_dir': str(session.result_dir), 'log_dir': str(session.log_dir), 'run_config': str(session.run_config), 'summary': str(session.artifact_run_dir / 'summary.json')})
    package_record = file_record(package, 'required_evidence')
    session.add_input('native_action_package', package_record)
    immutable_records = [package_record, file_record(script, 'required_evidence'), *source_records]
    immutable_records = list({str(Path(record['path']).resolve()): record for record in immutable_records}.values())

    try:
        session.run_process('native_action', executable=session.context.powershell_executable, arguments=['-NoProfile', '-NonInteractive', '-File', str(script), '-PackagePath', str(package), *action_arguments], role='GATE', stage='native_analyzer_coarse_raw', limits=None, environment={'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN': '', 'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID': '', 'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE': ''}, immutable_input_records=immutable_records)
    except BaseException as failure:
        failure.failure_output_paths = declare_stage_payload(session)
        raise
    outputs = declare_stage_payload(session)
    summary = json.loads((session.artifact_run_dir / 'summary.json').read_text(encoding='utf-8-sig'))
    return {'status': 'success' if summary.get('status') == 'success' else 'failed', 'summary': summary, 'output_paths': outputs, 'required_output_paths': [session.artifact_run_dir / 'summary.json'], 'retention_preserve_paths': [], 'manifest_extra_fields': {}}

def run_store_coarse_raw(*, store, workspace: Path, python_executable: Path, powershell_executable: Path, host_state_path: Path, policy_path: Path, execution_root: Path, accelerator_contract: Path, accelerator_profile_id: str, run_id: str, simion: Path, store_root: Path, artifact_root: Path, contract: Path) -> dict[str, Any]:
    """Own the coarse-raw native vertical with the existing managed-stage protocol."""
    from msplatform.applications.mr_geometry_admission import read_accelerator_geometry_authority
    from msplatform.inputs.mr_physical_model import read_current_physical_model
    from msplatform.io.manifest_records import verify_record
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.artifact_retention import load_policy
    if Path(store_root).resolve() != store.root:
        raise ValueError('coarse PA stage must use its explicit operation Store')
    context = ExecutionContext(workspace=workspace, python_executable=python_executable, powershell_executable=powershell_executable, tools={'simion': simion}, host_state_path=host_state_path, policy_path=policy_path, execution_root=execution_root)
    policy = load_policy()
    package_root = Path(__file__).resolve().parents[1]
    script = package_root / 'applications/resources/run_native_analyzer_coarse_raw.ps1'
    native_resources = package_root / 'adapters/simion/resources'
    records = [file_record(path, 'required_evidence') for path in (
        accelerator_contract, contract, Path(_coarse_raw.__file__),
        script, native_resources / 'run_gem2pa.ps1', native_resources / 'short_pa_path_support.ps1',
        native_resources / 'verify_native_analyzer_coarse_raw.lua',
        Path(__file__), Path(__file__).resolve().parents[1]/'inputs/mr_physical_model.py',
        Path(_coarse_raw.build_analyzer_gem.__code__.co_filename),
        *mr_geometry_admission.mr_geometry_source_paths(),
    )] + _pa_operation_source_records()
    admitted = read_current_physical_model(contract)
    if any(admitted.source_record[key] != records[1][key] for key in ('bytes', 'sha256')):
        raise ValueError('coarse-raw physical model differs from the captured source')
    authority = read_accelerator_geometry_authority(admitted.document,
        component_contract_path=accelerator_contract, geometry_profile_id=accelerator_profile_id)
    geometry = mr_geometry_admission.resolve_mr_geometry(admitted.document, accelerator_geometry_authority=authority)
    identity, gem = _coarse_raw.derive(admitted.document, simion, 'SIMION 2020', resolved_geometry=geometry,
                                      geometry_sources_sha256=mr_geometry_admission.mr_geometry_sources_sha256())
    for record in records:
        verify_record('coarse-raw preparation source', record)
    estimated = 8
    for dimension in identity['geometry']['grid_shape']:
        estimated *= int(dimension)

    action_arguments = ['-AcceleratorComponentContractPath', str(accelerator_contract), '-AcceleratorGeometryProfileId', accelerator_profile_id, '-WorkspaceRoot', str(workspace), '-ArtifactRoot', str(artifact_root), '-StoreRoot', str(store_root), '-PythonExe', str(python_executable), '-RunId', run_id, '-SimionExe', str(simion), '-ContractPath', str(contract)]
    action = partial(_store_coarse_action, script=script, action_arguments=action_arguments, source_records=records,
                     prepared_identity=identity, prepared_gem=gem)
    return run_managed_stage(context, descriptor={'project': 'multi_reflection_tof', 'mode': 'native_analyzer_symmetric_coarse_raw', 'software': ['SIMION 2020', 'Python 3.11']}, run_id=run_id, payload={'store_root': str(store_root)}, committed_new_bytes=2 * estimated + 1048576, commitment_inputs=records, retention={'policy_version': policy['schema_version'], 'class': policy['default_class'], 'reason': None}, expected_operation_ids=('native_action',), operation_dependencies={}, action=action, action_record=file_record(Path(__file__).resolve(), 'required_evidence'), use_short_execution_path=True, completion_api=no_particle_batch_completion_api, artifact_store=store)

def run_store_corridor_action(*, store, kind: str, request_path: Path, workspace: Path, python_executable: Path, powershell_executable: Path, host_state_path: Path, policy_path: Path, execution_root: Path) -> dict[str, Any]:
    """Run one reviewed corridor PowerShell action with its original argument vector."""
    from msplatform.adapters.simion import mr_corridor_geometry, mr_corridor_identity, native_corridor_plan
    from msplatform.applications import mr_corridor_preparation
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.artifact_retention import load_policy
    from msplatform.inputs import mr_physical_model
    from msplatform.results import mr_corridor_inputs
    from msplatform.contracts.mr_corridor_freeze import FROZEN_NAMES, MANIFEST_NAME
    request = json.loads(request_path.read_text(encoding='utf-8-sig'))
    parameters = request['parameters']
    if request.get('kind') != kind or not isinstance(parameters, dict):
        raise ValueError('corridor action request differs')
    run_id = parameters['RunId']
    store_root = Path(parameters['StoreRoot'])
    if store_root.resolve() != store.root:
        raise ValueError('corridor PA stage must use its explicit operation Store')
    artifact_root = Path(parameters['ArtifactRoot'])
    package_root = Path(__file__).resolve().parents[1]
    qualification = kind == 'native_corridor_pa_family_qualification'
    qualification_script = package_root / 'applications/resources/run_native_corridor_qualification.ps1'
    script = qualification_script if qualification else (
        package_root / 'applications/resources/run_native_corridor_response_bank.ps1'
    )
    paths = {
        script, request_path, Path(mr_corridor_preparation.__file__),
        Path(mr_corridor_geometry.__file__), Path(mr_corridor_identity.__file__),
        Path(native_corridor_plan.__file__), Path(mr_physical_model.__file__),
        Path(mr_corridor_inputs.__file__), *mr_geometry_admission.mr_geometry_source_paths(),
        package_root / 'components/multi_reflection_tof/physical_model.py',
    }
    for value in parameters.values():
        if isinstance(value, str) and value and Path(value).is_file():
            paths.add(Path(value))
    author_path = (
        Path(parameters['ContractPath']) if qualification
        else package_root / 'components/multi_reflection_tof/config/mr_physical_model_v2.json'
    )
    author = mr_physical_model.read_current_physical_model(author_path)
    frozen = parameters.get('FrozenInputDirectory', '')
    explicit_coarse = None
    if frozen:
        frozen_root = Path(frozen).resolve(strict=True)
        paths.update(frozen_root / name for name in FROZEN_NAMES)
        mr_corridor_preparation.require_frozen_physical_model(
            author, frozen_root / MANIFEST_NAME
        )
        frozen_identity, plan, recipe, _ = mr_corridor_inputs.read_frozen_corridor_inputs(frozen_root)
        generation_identity = recipe['coarse_raw_generation_identity']
        committed = 4 * int(plan['family_bytes']) + 1048576
    else:
        if qualification:
            raise ValueError('corridor qualification requires a current frozen input directory')
        explicit_coarse = Path(parameters['CoarseRawGenerationManifest']).resolve(strict=True)
        generation_identity = json.loads(explicit_coarse.read_text(encoding='utf-8-sig'))
    operation = 'run-corridor-qualification' if qualification else 'run-response-bank'
    native_resources = package_root / 'adapters/simion/resources'
    paths.add(native_resources / 'run_gem2pa.ps1')
    if qualification or frozen:
        paths.update(native_resources / name for name in (
            'build_dirichlet_patch_basis.lua', 'assemble_native_fast_adjust_family.lua',
            'verify_native_corridor_family.lua',
        ))
    if not qualification:
        paths.update(native_resources / name for name in (
            'build_component_basis.lua', 'verify_coarse_basis_bank.lua',
            'export_standalone_pa.lua', 'verify_native_corridor_response_bank.lua',
        ))
        paths.update((
            qualification_script,
            package_root / 'applications/mr_response_bank_worker.py',
            package_root / 'applications/mr_coarse_basis_identity.py',
            package_root / 'adapters/simion/mr_response_bank.py',
        ))
    arguments = []
    for name, value in parameters.items():
        option = '-' + name
        if isinstance(value, list):
            if value:
                arguments.append(option)
                arguments.extend((str(item) for item in value))
        elif value is not None and value != '':
            arguments.extend([option, str(value)])
    paths.discard(author_path)
    context = ExecutionContext(workspace=workspace, python_executable=python_executable, powershell_executable=powershell_executable, tools={'simion': Path(parameters['SimionExe'])}, host_state_path=host_state_path, policy_path=policy_path, execution_root=execution_root)
    policy = load_policy()
    with ExitStack() as held:
        try:
            _, coarse_directory, coarse = held.enter_context(_store.hold_store_pa_family_generation(
                store, generation_identity['cache_key'].upper(),
                generation_identity['generation_sha256'].upper(), verify_payload=False,
            ))
        except PAFamilyCacheError:
            if not qualification:
                raise
            # A complete qualification cache can be reopened after its coarse
            # source is collected. Hold the exact published family through reuse.
            reuse_key = _records.pa_family_store_key(
                frozen_identity, mr_corridor_identity.native_corridor_family_filenames(),
            )
            if held.enter_context(store.claim_key(reuse_key)) is None:
                raise
        else:
            manifest_path = coarse_directory / _records.MANIFEST_NAME
            if explicit_coarse is not None:
                if explicit_coarse != manifest_path.resolve():
                    raise ValueError('coarse PA input must be its exact ready Store generation manifest')
                committed = 128 * sum(int(row['bytes']) for row in coarse['files']) + 1048576
            paths.add(manifest_path)
        records = [
            dict(author.source_record, exists=True, retention_role='required_evidence'),
            *(file_record(path.resolve(), 'required_evidence') for path in sorted(paths)),
            *_pa_operation_source_records(),
        ]
        action = partial(_store_pa_action, script=script, action_arguments=arguments, source_records=records)
        return run_managed_stage(
            context, descriptor={'project': 'multi_reflection_tof', 'mode': kind,
                                 'software': ['SIMION 2020', 'Python 3.11']}, run_id=run_id,
            payload={'store_root': str(store_root), 'artifact_root': str(artifact_root), 'operation': operation},
            committed_new_bytes=committed, commitment_inputs=records,
            retention={'policy_version': policy['schema_version'], 'class': policy['default_class'], 'reason': None},
            expected_operation_ids=('native_action',), operation_dependencies={}, action=action,
            action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
            use_short_execution_path=True, completion_api=no_particle_batch_completion_api, artifact_store=store,
        )


def _resume_regional_fast_adjust_family(held, context, *, store, stopped_source, identity,
                                        names, roles, regions, baseline_manifest, vectors, axes,
                                        admit, stage, policy, verifier, scalar, binary, code,
                                        required_generation):
    """Verify one explicit stopped regional inventory without rebuilding it."""
    from datetime import datetime
    from uuid import uuid4
    from msplatform.adapters.simion.lua_serialization import lua_value
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.native_artifact_controls import protect_native_source_claims
    from msplatform.execution.native_source_guard import guard_stopped_store_evidence
    from msplatform.execution.owner import run_managed_stage, standalone_native_store
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.file_identity import canonical_json_sha256, guarded_file_identity

    fields = {'manifest', 'snapshot', 'transaction_path', 'inventory_sha256',
              'endpoints', 'original_builder_identity', 'current_builder_identity'}
    if not isinstance(stopped_source, Mapping) or set(stopped_source) != fields:
        raise PAFamilyCacheError('Regional continuation requires the explicit stopped source and code identities')
    current_code = {Path(record['path']).name: record['sha256'] for record in code}
    if stopped_source['current_builder_identity'] != current_code:
        raise PAFamilyCacheError('Regional continuation current builder code differs from its approval')

    previous = {key: stopped_source[key] for key in ('manifest', 'snapshot', 'transaction_path')}
    origin, verify = held.enter_context(guard_stopped_store_evidence(store, previous['manifest']))
    verify([previous['snapshot']], outputs_only=True)
    snapshot = json.loads(Path(previous['snapshot']['path']).read_text(encoding='utf-8-sig'))
    producer = snapshot.get('producer')
    recorded_config = origin.get('run_config', {})
    if (not isinstance(producer, Mapping) or producer.get('run_config_path') != recorded_config.get('path')
            or producer.get('run_config_sha256') != recorded_config.get('sha256')
            or snapshot.get('status') != 'building' or not snapshot.get('files')
            or snapshot.get('inventory_sha256') != stopped_source['inventory_sha256']
            or canonical_json_sha256(snapshot['files']) != stopped_source['inventory_sha256']
            or snapshot.get('filenames') != list(_records._family_names(names))):
        raise PAFamilyCacheError('Stopped regional producer or its frozen inventory differs')

    old_identity = snapshot.get('identity')
    if (not isinstance(old_identity, Mapping) or not isinstance(old_identity.get('builder_identity'), Mapping)
            or stopped_source['original_builder_identity'] != old_identity['builder_identity']):
        raise PAFamilyCacheError('Stopped regional family lacks its original builder identity')
    require_regional_field_match(old_identity, identity, verifier_sha256=verifier['sha256'])
    old_code = {}
    for record in origin.get('inputs', {}).values():
        if not isinstance(record, Mapping) or not isinstance(record.get('path'), str):
            continue
        name = Path(record['path']).name
        if name in old_identity['builder_identity']:
            if name in old_code or record.get('sha256') != old_identity['builder_identity'][name]:
                raise PAFamilyCacheError('Stopped regional builder source identity differs')
            old_code[name] = record
    if set(old_code) != set(current_code):
        raise PAFamilyCacheError('Stopped regional builder source closure is incomplete')
    for record in old_code.values():
        held.enter_context(guarded_file_identity(record['path'], expected_bytes=record['bytes'],
                                                 expected_sha256=record['sha256']))

    endpoints = tuple(admit(record, rows) for record, rows in stopped_source['endpoints'])
    sources = [(baseline_manifest, regions), *endpoints]
    manifests = [record for record, _ in sources]
    if len(endpoints) != len(axes) or len({record['sha256'] for record in manifests}) != len(manifests):
        raise PAFamilyCacheError('Regional continuation requires the original distinct endpoint producers')
    expected_sources = dict(manifests=manifests,
        scalar_records=[[row['scalar_pa'] for row in rows] for _, rows in sources])

    def require_sources(path):
        if json.loads(Path(path).read_text(encoding='utf-8-sig')) != expected_sources:
            raise PAFamilyCacheError('Stopped regional field producers differ from the frozen source records')

    key = _records.canonical_pa_family_cache_key(old_identity)
    if key != snapshot.get('cache_key'):
        raise PAFamilyCacheError('Stopped regional cache identity differs')

    def require_published(selected):
        manifest = _records.validate_store_pa_family_cache(selected.generation_directory, identity=old_identity,
                                                            expected_filenames=names, verify_payload=False)
        if (selected.generation_directory.parent != Path(previous['transaction_path']).resolve().parent
                or store.asset_id_at_path(selected.generation_directory.parent.relative_to(store.root)) != snapshot.get('owner')
                or manifest['files'] != snapshot['files']
                or manifest['verification']['inventory_sha256'] != stopped_source['inventory_sha256']
                or manifest['verification']['verifier_sha256'] != verifier['sha256']
                or (required_generation is not None and manifest['generation_sha256'] != required_generation)):
            raise PAFamilyCacheError('Published regional family differs from its explicit stopped source')
        source_record, = (row for row in manifest['files'] if row['name'] == 'basis_sources.json')
        source_path = selected.generation_directory / source_record['name']
        with guarded_file_identity(source_path, expected_bytes=source_record['bytes'],
                                   expected_sha256=source_record['sha256']):
            require_sources(source_path)
        return manifest['generation_sha256']

    selected = _store.probe_store_pa_family_cache(store, old_identity, names)
    if selected.disposition is _records.CacheDisposition.HIT:
        return key, require_published(selected)
    if selected.disposition is not _records.CacheDisposition.MISS or required_generation is not None:
        raise PAFamilyCacheError('Stopped regional family is corrupt or its published generation is unavailable')

    budget = 16 * 1024**2
    limits = stage['limits']
    if budget > min(limits['transient_run_directory_bytes'], limits['compact_final_retained_bytes']):
        raise PAFamilyCacheError('Regional verification exceeds the native stage budget')
    done = {}

    def action(session):
        with _store.hold_stopped_regional_pa_verification(store, previous=previous, identity=old_identity,
                filenames=names, inventory_sha256=stopped_source['inventory_sha256'], session=session,
                roles=roles) as source:
            records = source['records']
            require_sources(records['basis_sources.json']['path'])
            specs = [dict(label=row['label'], stem=str(source['directory'] / 'payload' / row['label']),
                **{name: row['grid'][name] for name in ('dimensions', 'pitch_mm', 'origin_mm')},
                sources=[rows[index]['scalar_pa']['path'] for _, rows in sources])
                for index, row in enumerate(regions)]
            control = session.declare_file(session.input_dir / 'verify_regional_family.lua', 'required_evidence')
            control.write_text('return ' + lua_value(dict(levels=specs, scalar_adapter=str(scalar),
                response_count=len(vectors), inventory_sha256=stopped_source['inventory_sha256'])), encoding='ascii')
            immutable = [binary, *code, verifier, *old_code.values(), *records.values(), file_record(control, 'required_evidence'),
                         *(row[name] for _, rows in sources for row in rows
                           for name in ('scalar_pa', 'surface', 'geometry_authority') if row[name] is not None)]
            immutable = list({record['path']: record for record in immutable}.values())
            with protect_native_source_claims(store, (source['claim_id'],)):
                session.native_work_directory()
                session.run_process('verify_regional_family', executable=context.tools['simion'], role='SIMION',
                    stage='prepare', arguments=['--nogui', '--noprompt', 'lua', verifier['path'], '--regional-reopen',
                    str(control)], limits=limits, immutable_input_records=immutable, run_in_native_work=True)
        owner['required_source_assets'].add(source['asset_id'])
        selected = _store.probe_store_pa_family_cache(store, old_identity, names)
        if selected.disposition is not _records.CacheDisposition.HIT:
            raise PAFamilyCacheError('Verified regional family was not published')
        done['digest'] = require_published(selected)
        output = session.declare_file(session.result_dir / 'regional_fast_adjust.json', 'required_evidence')
        write_json_atomic(output, dict(cache_key=key, generation_sha256=done['digest']))
        return dict(status='success', summary={}, output_paths=[str(output)],
                    required_output_paths=[str(output)], retention_preserve_paths=[], manifest_extra_fields={})

    with standalone_native_store(store, task_key='regional-fast-adjust-verification', budget=budget) as owner:
        result = run_managed_stage(context, artifact_store=store,
            descriptor=dict(project='platform', mode='regional_fast_adjust_verification', software=['SIMION']),
            run_id=datetime.now().strftime('%Y%m%d_%H%M%S') + '__sim__simion__regional-verify-' + uuid4().hex[:8],
            payload=dict(identity=old_identity, inventory_sha256=stopped_source['inventory_sha256'],
                         previous=previous, current_builder_identity=current_code),
            committed_new_bytes=budget, commitment_inputs=[policy, *code, verifier, *old_code.values()],
            source_references=[dict(manifest_record=record) for record in manifests],
            retention=stage['artifact_retention'], expected_operation_ids=('verify_regional_family',),
            operation_dependencies={}, action=action, action_record=code[2],
            completion_api=no_particle_batch_completion_api, use_short_execution_path=True)
        owner['reported_status'] = result['status']
        if result['status'] != 'success':
            raise PAFamilyCacheError('Regional verification did not finish')
    return key, done['digest']


def hold_regional_fast_adjust_family(held, context, *, artifact_store, geometry_identity,
                                     boundary_policy, phase, axis_ids, voltages, baseline,
                                     load_endpoints, stage, policy, required_generation=None,
                                     stopped_source=None, reuse_family=None):
    """Build or claim candidate-independent regional fields using the shared owner."""
    from datetime import datetime
    from uuid import uuid4
    import re
    from msplatform.adapters.simion.lua_serialization import lua_value
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.adapters.simion.standalone_pa_response_set import affine_native_voltages
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.native_artifact_controls import protect_native_source_claims
    from msplatform.execution.native_source_guard import guard_ready_store_evidence
    from msplatform.execution.owner import run_managed_stage, standalone_native_store
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.file_identity import canonical_json_sha256
    from msplatform.io.immutable_inventory import copy_verified_file

    store = artifact_store
    axes, vectors = tuple(axis_ids), tuple(voltages)
    if (phase != 'steady' or len(vectors) != len(axes) + 1 or not axes
            or len(set(axes)) != len(axes)):
        raise PAFamilyCacheError('Regional PA requires a steady ordered voltage basis')
    affine_native_voltages(vectors[0], vectors[1:], vectors[0])
    if any(axis not in vectors[0] or endpoint[axis] == vectors[0][axis]
           for axis, endpoint in zip(axes, vectors[1:], strict=True)):
        raise PAFamilyCacheError('Regional PA endpoint changes a different authored axis')
    baseline_manifest, regions = baseline
    regions = tuple(regions)
    labels = tuple(row['label'] for row in regions)
    if not labels or len(set(labels)) != len(labels) or any(
            re.fullmatch(r'[A-Za-z][A-Za-z0-9_-]*', label) is None for label in labels):
        raise PAFamilyCacheError('Regional PA requires distinct ordered grid labels')

    def signature(rows):
        return [(r['label'], r['grid'], r.get('active_box_mm')) for r in rows]

    def surface(record):
        return (record['bytes'], record['sha256'].upper()) if record is not None else None

    def admit(record, rows):
        rows = tuple(rows)
        if (signature(rows) != signature(regions) or
                [surface(r['surface']) for r in rows] != [surface(r['surface']) for r in regions]
                or [surface(r['geometry_authority']) for r in rows] !=
                [surface(r['geometry_authority']) for r in regions]):
            raise PAFamilyCacheError('Regional PA endpoint grid or surface differs')
        _, verify = held.enter_context(guard_ready_store_evidence(store, record))
        inputs = [r[k] for r in rows for k in ('scalar_pa', 'surface') if r[k] is not None]
        if any(r.get('retention_role') != 'solver_native_binary' for r in inputs):
            raise PAFamilyCacheError('Regional PA source records require a declared native role')
        verify(inputs, outputs_only=True)
        verify(list({r['geometry_authority']['path']: r['geometry_authority'] for r in rows}.values()))
        return record, rows

    admit(baseline_manifest, regions)
    assembler = native_resource_path('assemble_native_fast_adjust_family.lua')
    verifier = file_record(native_resource_path('verify_regional_fast_adjust_family.lua'), 'required_evidence')
    scalar = native_resource_path('scalar_field_adapter.lua')
    binary = file_record(context.tools['simion'], 'solver_native_binary')
    code = [file_record(path, 'required_evidence')
            for path in (assembler, scalar, Path(__file__), Path(_store.__file__))]
    identity = dict(
        geometry=dict(authority=geometry_identity, baseline_sha256=baseline_manifest['sha256'],
                      regional_authorities=[surface(r['geometry_authority']) for r in regions]),
        gem={r['label']: canonical_json_sha256(r['seed_gem']) for r in regions},
        basis_namespace=dict(phase=phase, axes=list(axes), voltages=list(vectors)),
        mesh=signature(regions), grid_phase=list(labels), surface=[surface(r['surface']) for r in regions],
        simion_identity=dict(release='SIMION 2020', executable_sha256=binary['sha256']),
        refine_policy=dict(boundary=boundary_policy, normalization_v=10000.),
        builder_identity={Path(r['path']).name: r['sha256'] for r in code})
    identity = json.loads(json.dumps(identity, allow_nan=False))
    roles = {'basis_sources.json': 'required_evidence'}
    for row in regions:
        label = row['label']
        roles.update({f'{label}.pa{i}': 'solver_native_binary' for i in range(len(vectors) + 1)})
        if row['surface'] is not None:
            roles[label + '.pa-surf'] = 'solver_native_binary'
    names = tuple(roles)
    if reuse_family is not None:
        # A pinned published generation carries its own immutable build evidence.
        # Never route a failed pin through the build cache or endpoint producer.
        if (stopped_source is not None or not isinstance(reuse_family, Mapping)
                or set(reuse_family) != {'cache_key', 'generation_sha256'}
                or any(not isinstance(v, str) or not re.fullmatch('[0-9A-F]{64}', v)
                       for v in reuse_family.values())):
            raise PAFamilyCacheError('Regional PA reuse requires one exact sealed generation')
        key, digest = reuse_family['cache_key'], reuse_family['generation_sha256']
        if required_generation is not None and required_generation != digest:
            raise PAFamilyCacheError('Regional PA replay needs its original generation')

    def consume(key, digest):
        asset, directory, generation = held.enter_context(_store.hold_store_pa_family_generation(
            store, key, digest, verify_payload=False))
        if reuse_family is not None:
            require_regional_field_match(generation['identity'], identity,
                verifier_sha256=generation['verification'].get('verifier_sha256'))
            if sorted(generation['filenames']) != sorted(names):
                raise PAFamilyCacheError('Regional PA member set differs')
        records = _store.pa_family_file_records(directory, generation['files'], roles)
        return dict(asset_id=asset, cache_key=key, generation_sha256=digest, regions=tuple(dict(
            label=row['label'], scalar_pa=records[row['label'] + '.pa0'],
            surface=records.get(row['label'] + '.pa-surf'), boundary=row['scalar_pa'],
            members=tuple(records[row['label'] + f'.pa{i}'] for i in range(1, len(vectors) + 1)))
            for row in regions))

    if reuse_family is not None:
        return consume(key, digest)
    if stopped_source is not None:
        key, digest = _resume_regional_fast_adjust_family(
            held, context, store=store, stopped_source=stopped_source, identity=identity,
            names=names, roles=roles, regions=regions, baseline_manifest=baseline_manifest,
            vectors=vectors, axes=axes, admit=admit, stage=stage, policy=policy,
            verifier=verifier, scalar=scalar, binary=binary, code=code,
            required_generation=required_generation)
        return consume(key, digest)
    probe = _store.probe_store_pa_family_cache(store, identity, names)
    key = probe.cache_key
    def ready_digest(selected):
        if selected.disposition is not _records.CacheDisposition.HIT or selected.cache_key != key:
            raise PAFamilyCacheError('Concurrent regional PA generation did not publish intact ready evidence')
        manifest = _records.validate_store_pa_family_cache(selected.generation_directory, identity=identity,
            expected_filenames=names, verify_payload=False)
        digest = manifest['generation_sha256']
        if required_generation is not None and digest != required_generation:
            raise PAFamilyCacheError('Regional PA replay needs its original generation')
        return digest

    if probe.disposition is _records.CacheDisposition.HIT:
        digest = ready_digest(probe)
    else:
        if probe.disposition is _records.CacheDisposition.CORRUPT or required_generation is not None:
            raise PAFamilyCacheError('Regional PA generation is missing or corrupt')
        limit = stage['limits']
        budget = sum((len(vectors) + 1) * r['scalar_pa']['bytes'] +
                     (r['surface']['bytes'] if r['surface'] else 0) for r in regions) + 16 * 1024**2
        if budget > min(limit['transient_run_directory_bytes'], limit['compact_final_retained_bytes']):
            raise PAFamilyCacheError('Regional PA exceeds the existing native stage budget')
        _store.require_no_pending_pa_family_builder(store, identity, names)
        endpoints = tuple(admit(record, rows) for record, rows in load_endpoints())
        sources = [(baseline_manifest, regions), *endpoints]
        manifests = [record for record, _ in sources]
        if len(endpoints) != len(axes) or len({r['sha256'] for r in manifests}) != len(manifests):
            raise PAFamilyCacheError('Regional PA requires one distinct stopped producer per endpoint')
        done = {}

        class ConcurrentReady(Exception):
            """The current managed stage lost builder admission before any native launch."""

        def action(session):
            _, builders, descriptor = _store.hold_private_pa_builders(session, store, {'components': [
                dict(cacheable=True, cache_key=key, role='regional_fast_adjust',
                     identity=identity, expected_files=names)]})
            if not builders:
                raise ConcurrentReady('Another owner published this regional PA generation before build')
            builder, = builders
            asset, directory, claim, seal = (builder[k] for k in ('asset_id', 'directory', 'claim_id', 'seal'))
            scratch, payload = session.native_work_directory(), directory / 'payload'
            specs, seed_records = [], []
            for i, row in enumerate(regions):
                label = row['label']
                seed = scratch / (label + '.gem')
                seed.write_text(row['seed_gem'], encoding='ascii', newline='\n')
                seed_records.append(file_record(seed, 'required_evidence'))
                specs.append(dict(label=label, seed_gem=str(seed), stem=str(payload / label),
                    **{k: row['grid'][k] for k in ('dimensions', 'pitch_mm', 'origin_mm')},
                    sources=[rr[i]['scalar_pa']['path'] for _, rr in sources]))
            immutable = [binary, *code, file_record(descriptor, 'required_evidence'), *seed_records,
                         *(row[k] for _, rr in sources for row in rr for k in ('scalar_pa', 'surface') if row[k])]
            immutable = list({record['path']: record for record in immutable}.values())

            def native(operation, program, mode, extra=(), **options):
                control = session.declare_file(session.input_dir / (operation + '.lua'), 'required_evidence')
                control.write_text('return ' + lua_value(dict(levels=specs, scalar_adapter=str(scalar),
                      response_count=len(vectors), **options)), encoding='ascii')
                with protect_native_source_claims(store, (claim,)):
                    try:
                        session.run_process(operation, executable=context.tools['simion'], role='SIMION', stage='prepare',
                            arguments=['--nogui', '--noprompt', 'lua', str(program), mode, str(control)], limits=limit,
                            immutable_input_records=[*immutable, *extra, file_record(control, 'required_evidence')],
                            run_in_native_work=True)
                    except BaseException as error:
                        try:
                            snapshot = _store.snapshot_stopped_pa_builder(store, asset_id=asset, claim_id=claim,
                                directory=directory, identity=identity, filenames=names,
                                session=session, operation_id=operation)
                            error.failure_output_paths = [str(snapshot)]
                        except Exception as refused:
                            error.add_note('Regional PA stopped snapshot refused: ' + str(refused))
                        raise

            native('build_regional_family', assembler, '--regional-build')
            for row in regions:
                record = row['surface']
                if record is not None:
                    copied = copy_verified_file(Path(record['path']), payload / (row['label'] + '.pa-surf'))
                    if surface(copied) != surface(record):
                        raise PAFamilyCacheError('Regional PA surface bytes changed')
            write_json_atomic(payload / 'basis_sources.json', dict(manifests=manifests,
                scalar_records=[[row['scalar_pa'] for row in rr] for _, rr in sources]))
            owner['account'](directory)
            pending = _store.advance_private_pa_family(directory, asset, identity, names)
            if pending.action_required != 'verify' or not pending.inventory_sha256:
                raise PAFamilyCacheError('Regional PA builder did not freeze its complete inventory')
            with _store.hold_private_pa_verification_payload(store, asset_id=asset, claim_id=claim,
                    directory=directory, identity=identity, filenames=names, session=session,
                    inventory_sha256=pending.inventory_sha256, build_operation_id='build_regional_family',
                    roles=roles) as records:
                native('verify_regional_family', verifier['path'], '--regional-reopen', [verifier, *records.values()],
                       inventory_sha256=pending.inventory_sha256)
            result = _store.seal_held_regional_pa_family(store, asset_id=asset, claim_id=claim,
                directory=directory, seal=seal, identity=identity, filenames=names, session=session,
                inventory_sha256=pending.inventory_sha256, verifier=verifier['path'])
            owner['required_source_assets'].add(asset)
            done['digest'] = result.generation_sha256
            output = session.declare_file(session.result_dir / 'regional_fast_adjust.json', 'required_evidence')
            write_json_atomic(output, dict(cache_key=key, generation_sha256=result.generation_sha256))
            return dict(status='success', summary={}, output_paths=[str(output)],
                        required_output_paths=[str(output)], retention_preserve_paths=[], manifest_extra_fields={})

        try:
            with standalone_native_store(store, task_key='regional-fast-adjust', budget=budget) as owner:
                result = run_managed_stage(context, artifact_store=store,
                    descriptor=dict(project='platform', mode='regional_fast_adjust', software=['SIMION']),
                    run_id=datetime.now().strftime('%Y%m%d_%H%M%S') + '__sim__simion__regional-pa-' + uuid4().hex[:8],
                    payload=dict(identity=identity), committed_new_bytes=budget, commitment_inputs=[policy, *code, verifier],
                    source_references=[dict(manifest_record=record) for record in manifests],
                    retention=stage['artifact_retention'], expected_operation_ids=('build_regional_family', 'verify_regional_family'),
                    operation_dependencies={'verify_regional_family': ['build_regional_family']},
                    action=action, action_record=code[2], completion_api=no_particle_batch_completion_api,
                    use_short_execution_path=True)
                owner['reported_status'] = result['status']
                if result['status'] != 'success':
                    raise PAFamilyCacheError('Regional PA producer did not finish')
        except ConcurrentReady:
            # The zero-launch attempt is closed by RunSession; it cannot
            # publish as if its declared build and verification had run.
            digest = ready_digest(_store.probe_store_pa_family_cache(store, identity, names))
        else:
            digest = done['digest']
    return consume(key, digest)
