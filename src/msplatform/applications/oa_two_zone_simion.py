"""Managed two-zone OA SIMION evaluation from explicit prepared input evidence."""
from __future__ import annotations

from contextlib import ExitStack
from dataclasses import dataclass
from functools import partial
from datetime import datetime
from uuid import uuid4
from importlib.resources import files
import json
from pathlib import Path
from typing import Callable

from msplatform.applications.pa_family_store import (select_store_pa_producer_transaction,
    hold_private_pa_builders, publish_private_pa_builders, snapshot_stopped_pa_builder)
from msplatform.adapters.simion.oa_component_pa import compile_component_pa_plan
from msplatform.results.artifacts import open_artifact
from msplatform.execution.pa_producer_handoffs import freeze_pa_producer_handoffs, plan_stopped_pa_producer_handoffs
from msplatform.adapters.simion.detector_census import analyze_simion_log
from msplatform.components.single_reflection_oa_tof.functional_acceptance import assess_functional_transport
from msplatform.components.single_reflection_oa_tof.particle_source import validate_particle_source
from msplatform.execution.inputs import enumerate_python_sources, freeze_python_package
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.completion import append_native_stage_completion, no_particle_batch_completion_api
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.execution.native_source_guard import guard_native_source, guard_stopped_store_evidence, store_manifest_asset
from msplatform.execution.native_artifact_controls import protect_native_controls
from msplatform.contracts.native_process_receipt import validate_writer_completion
from msplatform.execution.owner import (
    current_managed_native_store, run_managed_stage, standalone_native_store,
)
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.retention import declare_science_files
from msplatform.execution.run_paths import project_native_run_path
from msplatform.io.file_identity import canonical_json_sha256, guarded_file_identity
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.results.simion_layout_registration import OA_LAYOUT_KIND, layout_bundle_names, read_layout_registration




@dataclass(frozen=True)
class TwoZoneNativeInputs:
    run_root: Path
    run_id: str
    context_sha256: str
    contract: Path
    baseline: Path
    text_directory: Path
    template_iob: Path
    source_ion: Path
    particle_seed: int
    component_plan: Path
    capacity_session: Path
    source_root: Path
    python_executable: Path
    simion_executable: Path
    producer_handoff: Path | None = None
    private_builder_descriptor: Path | None = None


def _fly_n100(inputs: TwoZoneNativeInputs, runtime_receipt: Path, run: Callable) -> Path:
    """Compile the original exact N100/Q8 argv and invoke its managed Stage launcher."""
    root = inputs.run_root
    iob = root/'simion/oatof_ideal_grounded.iob'
    ion = root/'simion/oatof_comsol_524amu_gaussian_N100.ion'
    logs = root/'logs'
    for path in (inputs.simion_executable, iob, ion, runtime_receipt):
        if not path.is_file():
            raise RuntimeError(f'Required SIMION transport input is missing: {path}')
    for path in (logs/'simion_n100.log', logs/'simion_n100.stderr.log',
                 logs/'simion_flight_completion.json', root/'results/simion_particles.parquet',
                 root/'results/simion_transport_diagnostics.json', root/'results/simion_transport_summary.json',
                 logs/'two_zone_flight_request.json'):
        if path.exists():
            raise RuntimeError(f'Refusing to overwrite SIMION transport output: {path}')
        path.parent.mkdir(parents=True, exist_ok=True)
    native = lambda path: project_native_run_path(str(path.resolve()))
    request_path = logs/'two_zone_flight_request.json'
    completion = logs/'simion_flight_completion.json'
    write_json_atomic(request_path, dict(
        schema_version=2, role='oatof_managed_flight_request',
        executable=str(inputs.simion_executable.resolve()),
        argv=['--default-num-particles', '100', '--nogui', 'fly', '--trajectory-quality', '8',
              '--retain-trajectories', '0', '--particles', native(ion), '--adjustable',
              'trajectory_quality=8', '--adjustable', 'trajectory_log_enable=1', native(iob)],
        cwd=native(iob.parent), stdout=native(logs/'simion_n100.log'),
        stderr=native(logs/'simion_n100.stderr.log'), result_receipt=native(completion),
        warning_seconds=1800, context_sha256=inputs.context_sha256, run_id=inputs.run_id,
        case_id='two_zone_oa', mode='native'))
    run('simion_flight', inputs.source_root/'src/msplatform/applications/resources/run_oa_flight.ps1',
        ['-ExecutionRequestPath', str(request_path), '-RuntimeReceiptPath', str(runtime_receipt),
         '-StoreCapacitySessionPath', str(inputs.capacity_session), '-PythonExe', str(inputs.python_executable),
         '-RepositoryRoot', str(inputs.source_root)], completion, 'oatof_managed_flight_process_result')
    return logs/'simion_n100.log'


_MATERIALS = ('resolved_contract', 'baseline', 'source_ion', 'source_validation')


def _admit(request, template):
    if type(request.particle_seed) is not int:
        raise ValueError('two-zone SIMION requires an explicit request and integer source seed')
    if bool(request.pa_producer_handoffs) != (request.handoff_artifact_root is not None):
        raise ValueError('PA producer handoffs require their explicit artifact root')
    records = {name: dict(getattr(request, name)) for name in _MATERIALS}
    for name, record in records.items():
        verify_record('two-zone SIMION ' + name, record)
    load = lambda name: json.loads(Path(records[name]['path']).read_text(encoding='utf-8-sig'))
    contract = load('resolved_contract')
    if str(contract.get('inputs', {}).get('baseline_sha256', '')).upper() != records['baseline']['sha256'].upper():
        raise ValueError('two-zone SIMION resolved contract baseline identity differs')
    records.update({f'template_{key}': file_record(template.data_path(key), 'required_evidence')
                    for key in layout_bundle_names(OA_LAYOUT_KIND)})
    records['template_registration'] = file_record(template.manifest_location, 'required_evidence')
    source, target = contract['particle_source'], contract['validation_target']
    actual = validate_particle_source(source_path=Path(records['source_ion']['path']), particle_count=100,
        mass_amu=target['mass_amu'], charge=1, energy_mean_ev=target['initial_energy_mean_ev'],
        energy_std_ev=target['initial_energy_sigma_ev'],
        half_width_xyz_mm=tuple(source['size_'+axis+'_mm']/2 for axis in 'xyz'),
        center_xyz_mm=tuple(source['center_'+axis+'_mm'] for axis in 'xyz'), seed=request.particle_seed)
    validation = load('source_validation')
    for name in ('schema_version', 'role', 'status', 'source_sha256', 'generator_sha256',
                 'particle_count', 'mass_amu', 'charge', 'energy_mean_ev', 'energy_std_ev',
                 'half_width_xyz_mm', 'center_xyz_mm', 'seed', 'serialization'):
        if validation.get(name) != actual[name]:
            raise ValueError('two-zone SIMION frozen source validation differs: ' + name)
    return records


def evaluate_two_zone_simion(request, *, context,
                             artifact_store=None) -> dict:
    """Submit the sole build/flight implementation to the existing managed owner."""
    scope = current_managed_native_store()
    store = artifact_store if artifact_store is not None else (scope['store'] if scope else None)
    if store is None:
        raise ValueError('two-zone SIMION requires the current layout from its ArtifactStore')
    template = read_layout_registration(request.layout_reference, expected_layout_kind=OA_LAYOUT_KIND)
    if store_manifest_asset(store, template.manifest_location) is None:
        raise ValueError('two-zone SIMION layout must be published in the selected ArtifactStore')
    records = _admit(request, template)
    stage, authority = read_stage_policy(context, 'evaluate_oa_two_zone_simion',
        required_roles=('solver_native_binary', 'required_evidence'))
    if stage.get('runtime'):
        raise ValueError('two-zone SIMION has no extra execution mode')
    run_id = datetime.now().strftime('%Y%m%d_%H%M%S')+'__sim__simion__oa-two-zone-'+uuid4().hex[:12]
    with ExitStack() as guards:
        source_assets = set()
        guards.enter_context(guard_native_source(request.layout_reference, expected_kind='simion_layout_template',
            expected_artifact_root=store.root, artifact_store=store, asset_ids=source_assets))
        for record in records.values():
            guards.enter_context(guarded_file_identity(Path(record['path']), expected_bytes=record['bytes'],
                                                       expected_sha256=record['sha256']))
        _admit(request, template)
        executable = file_record(context.tools['simion'], 'required_evidence')
        package = Path(str(files('msplatform'))).resolve()
        def installed_source(relative):
            if not relative.startswith('src/msplatform/') or '..' in Path(relative).parts:
                raise ValueError('component source is not an installed package member')
            path = (package/relative.removeprefix('src/msplatform/')).resolve(strict=True)
            if not path.is_relative_to(package):
                raise ValueError('component source escapes installed package')
            return path
        contract = json.loads(Path(records['resolved_contract']['path']).read_text(encoding='utf-8-sig'))
        component_plan = compile_component_pa_plan(contract, repository_root=package,
            simion_exe=Path(executable['path']), source_path=installed_source)
        if component_plan['committed_new_bytes'] > stage['limits']['transient_run_directory_bytes']:
            raise ValueError('two-zone SIMION component construction exceeds the explicit stage commitment')
        handoff = None
        if request.pa_producer_handoffs:
            if request.handoff_artifact_root.resolve(strict=True) != store.root:
                raise ValueError('PA handoffs must name the active ArtifactStore')
            handoff = plan_stopped_pa_producer_handoffs(store, list(request.pa_producer_handoffs),
                expected_cache_keys={row['cache_key'] for row in component_plan['components'] if row['cacheable']},
                select_transaction=partial(select_store_pa_producer_transaction, store))
            for source in handoff['sources']:
                previous = source['previous']
                _, hold = guards.enter_context(guard_stopped_store_evidence(store, previous['manifest']))
                hold([previous['snapshot']])
                result_record = next(record for record in handoff['source_records']
                    if Path(record['path']).resolve() == Path(source['owner_result_path']).resolve())
                guards.enter_context(guarded_file_identity(Path(result_record['path']),
                    expected_bytes=result_record['bytes'], expected_sha256=result_record['sha256']))

        stage_scope = scope
        if stage_scope is None:
            stage_scope = guards.enter_context(standalone_native_store(store, task_key='oa-two-zone:' + run_id,
                budget=stage['limits']['transient_run_directory_bytes'], required_assets=tuple(sorted(source_assets))))
        result = run_managed_stage(context,
            descriptor=dict(project='single_reflection_oa_tof_mass_analyzer', mode='simion_two_zone_evaluation',
                            software=['SIMION 2020']), run_id=run_id,
            payload=dict(particle_count=100, trajectory_quality=8, particle_seed=request.particle_seed,
                         materials=records, layout_reference=request.layout_reference,
                         pa_producer_handoffs=handoff['sources'] if handoff else []),
            committed_new_bytes=stage['limits']['transient_run_directory_bytes'], commitment_inputs=[*records.values(), executable, authority, *(handoff['source_records'] if handoff else [])],
            protected_paths=[Path(path) for path in handoff['protected_paths']] if handoff else (),
            retention=stage['artifact_retention'],
            expected_operation_ids=['simion_prepare', 'simion_build', 'simion_flight', 'simion_analysis'],
            operation_dependencies={'simion_build': ['simion_prepare'], 'simion_flight': ['simion_build'], 'simion_analysis': ['simion_flight']},
            action=partial(_action, records=records, particle_seed=request.particle_seed, executable=executable, limits=stage['limits'], component_plan=component_plan, handoff=handoff, artifact_store=store),
            action_record=file_record(Path(__file__), 'required_evidence'), artifact_store=store,
            use_short_execution_path=True, completion_api=no_particle_batch_completion_api,
            source_references=(request.layout_reference,))
        if scope is None:
            stage_scope['reported_status'] = result['status']
        return open_artifact({'manifest': result['manifest'], 'product_id': 'evaluation'},
                             expected_kind='oa_two_zone_simion_evaluation')


def _freeze_implementation(session):
    package = Path(str(files('msplatform'))).resolve()
    relative = enumerate_python_sources(package.parent, package_roots=('msplatform',), resource_suffixes=('.json',))
    for owner in ('adapters/simion/resources', 'execution/resources'):
        for path in (package/owner).rglob('*'):
            if path.is_file() and path.suffix.lower() in {'.lua', '.gem', '.ps1', '.fly2', '.md'}:
                relative.append(path.relative_to(package.parent).as_posix())
    # These are the two operations' frozen entrypoints and the builder's app-local helper.
    relative.extend(
        f'msplatform/applications/resources/{name}'
        for name in ('build_oatof_simion_runtime.ps1', 'pa_family_source_lease.ps1', 'run_oa_flight.ps1')
    )
    code = session.input_dir/'code'
    inventory = freeze_python_package(package.parent, code/'src', relative_paths=sorted(set(relative)))
    inventory['code_root'] = str(session.canonical_path(inventory['code_root']))
    inventory['package_roots'] = [str(session.canonical_path(path)) for path in inventory['package_roots']]
    for row in inventory['files']:
        row['path'] = str(session.canonical_path(row['path']))
    write_json_atomic(session.input_dir/'simion_implementation.json', inventory)
    records = []
    for index, row in enumerate(inventory['files']):
        record = file_record(session.declare_file(Path(row['path']), 'required_evidence'), 'required_evidence')
        records.append(record)
    session.add_inputs((('simion_code_' + str(index), record) for index, record in enumerate(records)))
    return code, records


def _action(session, *, records, particle_seed, executable, limits, component_plan, handoff, artifact_store=None):
    try:
        return _evaluate_action(session, records=records, particle_seed=particle_seed, executable=executable, limits=limits, expected_component_plan=component_plan, handoff=handoff, artifact_store=artifact_store)
    finally:
        declare_science_files(session)


def _evaluate_action(session, *, records, particle_seed, executable, limits, expected_component_plan, handoff, artifact_store=None):
    root = session.artifact_run_dir
    local = {}
    names = dict(resolved_contract='resolved_contract.json', baseline='baseline.json', source_ion='source_N100.ion',
                 source_validation='source_validation.json', template_registration='template/registration_manifest.json',
                 **{f'template_{key}': 'template/' + template_name
                    for key, template_name in layout_bundle_names(OA_LAYOUT_KIND).items()})
    for name, record in records.items():
        path = session.declare_file(session.input_dir/names[name], 'required_evidence')
        path.parent.mkdir(parents=True, exist_ok=True)
        frozen = freeze_file(Path(record['path']), path, retention_role='required_evidence')
        if any(frozen[key] != record[key] for key in ('bytes', 'sha256')):
            raise ValueError('two-zone SIMION material changed while freezing: ' + name)
        session.add_input('simion_' + name, frozen)
        local[name] = path
    code, implementation = _freeze_implementation(session)
    component_plan = session.input_dir/'component_pa_plan.json'
    prepared_directory = session.input_dir/'prepared'
    bootstrap = """
import json,sys
from pathlib import Path
from typing import Callable
root=Path(sys.argv[1]).resolve(); sys.path[:0]=[str(root/'src'),str(root)]
from msplatform.applications.oa_simion_inputs import prepare_simion_inputs
from msplatform.inputs.oa_simion_inputs import SimionInputsRequest
from msplatform.adapters.simion.oa_component_pa import compile_component_pa_plan
from msplatform.execution.recorded_file_removal import write_json_atomic
contract=json.loads(Path(sys.argv[2]).read_text(encoding='utf-8-sig'))
prepare_simion_inputs(SimionInputsRequest(contract,Path(sys.argv[3]),int(sys.argv[4])))
write_json_atomic(Path(sys.argv[5]),compile_component_pa_plan(contract,repository_root=root,simion_exe=Path(sys.argv[6])))
for name,module in tuple(sys.modules.items()):
    if (name=='msplatform' or name.startswith('msplatform.')) and getattr(module,'__file__',None):
        if not Path(module.__file__).resolve().is_relative_to(root):
            raise ValueError('SIMION preparation escaped the frozen source root')
"""
    session.run_process('simion_prepare', executable=session.context.python_executable,
        arguments=['-I', '-B', '-c', bootstrap, str(code), str(local['resolved_contract']),
                   str(prepared_directory), str(particle_seed), str(component_plan), executable['path']],
        role='GATE', stage='prepare', limits=limits,
        immutable_input_records=[*implementation, *records.values(), executable])
    prepared = {name: prepared_directory/'simion'/filename for name, filename in (
        ('resolved_lua','oatof_resolved.lua'), ('program','oatof_ideal_grounded.lua'),
        ('fly2','oatof_ideal_grounded.fly2'))}
    actual_plan = json.loads(component_plan.read_text(encoding='utf8'))
    if actual_plan != expected_component_plan:
        raise ValueError('component PA plan differs from its admitted installed source identities')
    handoff_path = None
    frozen_handoff_records = ()
    if handoff:
        bound = freeze_pa_producer_handoffs(root, handoff,
            expected_cache_keys={row['cache_key'] for row in actual_plan['components'] if row['cacheable']},
            store_capacity=json.loads((root/'logs/capacity_session.json').read_text(encoding='utf8')),
            select_transaction=partial(select_store_pa_producer_transaction, artifact_store))
        handoff_path = Path(bound['path'])
        frozen_handoff_records = bound['frozen_input_records']
        config = json.loads(session.run_config.read_text(encoding='utf8'))
        config['pa_producer_handoffs'] = {key: bound[key] for key in ('path','exists','bytes','sha256')}
        write_json_atomic(session.run_config, config)
        for index, record in enumerate(bound['frozen_input_records']):
            session.add_input('pa_producer_handoff_'+str(index), record)
    context_hash = canonical_json_sha256(dict(materials=records, particle_seed=particle_seed, executable=executable))
    scope, private_builders, private_descriptor = hold_private_pa_builders(session, artifact_store, actual_plan,
        handoff=handoff, frozen_records=frozen_handoff_records)
    inputs = TwoZoneNativeInputs(root, session.run_id, context_hash, local['resolved_contract'], local['baseline'],
        prepared['program'].parent, local['template_iob'], local['source_ion'], particle_seed, component_plan,
        root/'logs/capacity_session.json', code, session.context.python_executable, Path(executable['path']),
        handoff_path, private_descriptor)
    writer = dict(operations=[], resource_releases=[])
    flight_receipt_records = []
    def run(operation, script, arguments, completion, role):
        failure = None
        try:
            session.run_process(operation, executable=session.context.powershell_executable,
                arguments=['-NoProfile', '-ExecutionPolicy', 'Bypass', '-File', project_native_run_path(str(script)),
                           *[project_native_run_path(value) for value in arguments]],
                role='SIMION', stage='prepare' if operation == 'simion_build' else 'flight', limits=limits,
                environment={'PYTHONPATH': str(code/'src'), 'PYTHONDONTWRITEBYTECODE': '1'},
                immutable_input_records=[*map(lambda path: file_record(path, 'required_evidence'), local.values()),
                                         file_record(component_plan, 'required_evidence'),
                                         *([file_record(private_descriptor, 'required_evidence')] if operation == 'simion_build' else []),
                                         *(flight_receipt_records if operation == 'simion_flight' else []),
                                         *[file_record(path, 'required_evidence') for path in prepared.values()],
                                         *implementation, executable])
        except BaseException as error:
            failure = error
        try:
            append_native_stage_completion(writer, completion, role=role, run_id=session.run_id,
                                            context_sha256=context_hash, original_failure=failure)
        except BaseException as primary:
            try:
                write_json_atomic(session.result_dir/'simion_writer_completion.json',
                    dict(schema_version=1,role='oa_two_zone_simion_writer_facts',**writer))
            except BaseException as secondary:
                primary.add_note('Native writer fact publication also failed: '+str(secondary))
            raise
        write_json_atomic(session.result_dir/'simion_writer_completion.json',
            dict(schema_version=1,role='oa_two_zone_simion_writer_facts',**writer))
        validate_writer_completion(writers_stopped=True,
            expected_operation_ids=tuple(row['operation_id'] for row in writer['operations']),
            operations=writer['operations'], resource_releases=writer['resource_releases'],
            powershell_owner=True, require_process_identity=False)
    try:
        with protect_native_controls(artifact_store, run_id=scope['run_id'],
                claim_ids=(*scope['claim_ids'], *(item['claim_id'] for item in private_builders)),
                reservation_ids=scope['reservation_ids'], work_directory=scope['work_directory']):
            pending_receipt = build_runtime(inputs, run)
        for item in private_builders:
            current_managed_native_store()['account'](item['directory'])
        receipt = publish_private_pa_builders(session, artifact_store, private_builders,
                                               pending_receipt, context_sha256=context_hash)
        for item in private_builders:
            current_managed_native_store()['account'](item['directory'])
    except BaseException as failure:
        failure_outputs = list(getattr(failure, 'failure_output_paths', ()))
        for item in private_builders:
            try:
                current_managed_native_store()['account'](item['directory'])
            except BaseException as secondary:
                failure.add_note('PA private growth accounting failed: ' + str(secondary))
            try:
                component = item['component']
                failure_outputs.append(str(snapshot_stopped_pa_builder(artifact_store,
                    asset_id=item['asset_id'], claim_id=item['claim_id'], directory=item['directory'],
                    identity=component['identity'], filenames=component['expected_files'],
                    session=session, operation_id='simion_build')))
            except BaseException as secondary:
                failure.add_note('PA stopped snapshot was not captured: ' + str(secondary))
        if failure_outputs:
            failure.failure_output_paths = failure_outputs
        raise
    flight_receipt_records.extend(file_record(path, 'required_evidence') for path in (pending_receipt, receipt))
    summary = json.loads((root/'simion/stage_summary.json').read_text(encoding='utf8'))
    report = root/'simion/build_logs/canonical_iob_verification.txt'
    if summary.get('status') != 'success' or 'STATUS=PASS' not in report.read_text(encoding='utf8'):
        raise ValueError('two-zone SIMION runtime construction did not pass')
    log = _fly_n100(inputs, receipt, run)
    ion = root/'simion/oatof_comsol_524amu_gaussian_N100.ion'
    particles = session.result_dir/'simion_particles.parquet'
    diagnostics = session.result_dir/'simion_transport_diagnostics.json'
    transport = session.result_dir/'simion_transport_summary.json'
    analysis = """
import sys
from pathlib import Path
from typing import Callable
root=Path(sys.argv[1]).resolve(); sys.path[:0]=[str(root/'src'),str(root)]
from msplatform.applications.oa_two_zone_simion import analyze_transport
analyze_transport(*(Path(value) for value in sys.argv[2:]))
for name,module in tuple(sys.modules.items()):
    if (name=='msplatform' or name.startswith('msplatform.')) and getattr(module,'__file__',None):
        if not Path(module.__file__).resolve().is_relative_to(root):
            raise ValueError('SIMION analysis escaped the frozen source root')
"""
    session.run_process('simion_analysis', executable=session.context.python_executable,
        arguments=['-I','-B','-c',analysis,str(code),str(log),str(ion),str(local['resolved_contract']),
                   str(particles),str(diagnostics),str(transport),str(root/'simion/oatof_ideal_grounded.iob')],
        role='GATE',stage='postprocess',limits=limits,
        immutable_input_records=[*implementation,file_record(log,'required_evidence'),
                                 file_record(ion,'required_evidence'),file_record(local['resolved_contract'],'required_evidence')])
    paths = dict(source=local['source_ion'], source_validation=local['source_validation'],
        resolved_contract=local['resolved_contract'], baseline=local['baseline'],
        template_iob=local['template_iob'],template_con=local['template_con'],template_registration=local['template_registration'],
        component_pa_plan=component_plan,implementation=session.input_dir/'simion_implementation.json',
        native_iob=root/'simion/oatof_ideal_grounded.iob',native_runtime_receipt=receipt,runtime_structure_report=report,
        build_summary=root/'simion/stage_summary.json',build_completion=root/'logs/simion_build_completion.json',
        flight_completion=root/'logs/simion_flight_completion.json',particles=particles,diagnostics=diagnostics,transport_summary=transport)
    return _evaluation_publication(session, paths, build_runtime_receipt=pending_receipt)


def build_runtime(inputs: TwoZoneNativeInputs, run: Callable) -> Path:
    """Use the sole PA builder; source copy, cache/recovery and guards stay there."""
    root = inputs.run_root
    completion = root/'logs/simion_build_completion.json'
    arguments = [
        '-OutputDir', str(root/'simion'), '-ArtifactProjectRoot', str(root.parent.parent),
        '-RunId', inputs.run_id, '-ContractPath', str(inputs.contract),
        '-BaselinePath', str(inputs.baseline), '-GeneratedTextDir', str(inputs.text_directory),
        '-SimionExe', str(inputs.simion_executable), '-DeferRunFinalization',
        '-TemplateIob', str(inputs.template_iob), '-ParticleSeed', str(inputs.particle_seed),
        '-SourceIonPath', str(inputs.source_ion), '-StoreCapacitySessionPath', str(inputs.capacity_session),
        '-ComponentPlanPath', str(inputs.component_plan), '-CompletionPath', str(completion),
        '-ContextSha256', inputs.context_sha256, '-ParticleCount', '100',
    ]
    if inputs.producer_handoff is not None:
        arguments.extend(['-ProducerHandoffPath', str(inputs.producer_handoff)])
    if inputs.private_builder_descriptor is not None:
        arguments.extend(['-PrivateBuilderDescriptorPath', str(inputs.private_builder_descriptor)])
    run('simion_build', inputs.source_root/'src/msplatform/applications/resources/build_oatof_simion_runtime.ps1',
        arguments, completion, 'oatof_component_build_completion')
    return root/'simion/simion_runtime_receipt.json'


def _evaluation_publication(session, paths, *, build_runtime_receipt=None):
    """Bind each selected canonical file and its semantic role before publication."""
    data = {}
    for name, path in paths.items():
        role = 'solver_native_binary' if name == 'native_iob' else 'required_evidence'
        canonical = session.declare_file(session.canonical_path(path), role)
        data[name] = file_record(canonical, role)
    metadata = dict(particle_tracer='simion',accelerator_variant='two_zone',particle_count=100,trajectory_quality=8,
                    scientific_qualification='not_granted',execution_scope='functional_transport')
    outputs = [Path(record['path']) for record in data.values()]
    if build_runtime_receipt is not None:
        outputs.append(session.declare_file(session.canonical_path(build_runtime_receipt), 'required_evidence'))
    return dict(status='success', summary=dict(role='oa_two_zone_simion_evaluation', **metadata),
        output_paths=outputs, required_output_paths=outputs, retention_preserve_paths=[],
        manifest_extra_fields={'products':{'evaluation':dict(schema_version=1,kind='oa_two_zone_simion_evaluation',
            status='complete',metadata=metadata,data=data)}})



def analyze_transport(log: Path, ion: Path, contract: Path, particles: Path, diagnostics: Path,
                      transport: Path, iob: Path) -> None:
    """Use the shared detector census and unchanged finite N100/Q8 evidence rule."""
    contract_data = json.loads(contract.read_text(encoding='utf-8-sig'))
    radius = contract_data['simion_detector_marker']['active_radius_mm']
    particle_rows, census = analyze_simion_log(log, ion, mode='functional_transport_n100',
        distribution='fixedN100', detector_radius_mm=radius, allow_incomplete_census=False)
    particles.parent.mkdir(parents=True,exist_ok=True)
    complete = all(census.get(key) == 100 for key in ('Emitted', 'Crossed', 'Hit'))
    published_census = {key: value for key, value in census.items() if key not in {
        'SourceParticleIds', 'CrossingParticleIds', 'HitParticleIds', 'UnobservedParticleIds'}}
    write_json_atomic(diagnostics, published_census if complete else census)
    if not complete:
        raise RuntimeError('SIMION N=100 transport census failed')
    from msplatform.results.oa_two_zone_products import write_transport_particles
    particle_record = write_transport_particles(particles, particle_rows)
    record = lambda path: file_record(path.resolve(), 'required_evidence')
    write_json_atomic(transport, dict(schema_version=2, role='oa_tof_simion_n100_transport_summary', status='success',
        expected_particle_count=100, trajectory_quality=8, detector_radius_mm=radius,
        emitted=census['Emitted'], crossed=census['Crossed'], hit=census['Hit'],
        iob=record(iob), ion=record(ion), resolved_contract=record(contract),
        particle_table=particle_record, diagnostics=record(diagnostics)))
    assess_functional_transport(json.loads(transport.read_text(encoding='utf8')),
        particle_count=sum(1 for line in ion.read_text(encoding='utf8').splitlines() if line.strip()),
        expected_particle_count=100,expected_trajectory_quality=8,
        source_sha256=record(ion)['sha256'],particle_sha256=record(particles)['sha256'])
