"""Compare admitted RF records under the shared Run/Store owner."""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
import inspect
from importlib.resources import files
import math
from pathlib import Path

from msplatform.adapters.simion.native_completion import retention_api
from msplatform.adapters.simion.rf_ion11_source import read_ion11_source_states
from msplatform.analysis.particle_state_comparison import load_event_table
from msplatform.components.rf_multipole.event_table import (
    canonical_rf_source_expectations_from_rows, validate_rf_event_rows,
)
from msplatform.components.rf_multipole.transport_comparison import (
    evaluate_cross_solver, no_collision_identity, paired_binding_evidence, resolved_drive,
)
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.inputs import resolve_python_module_sources
from msplatform.io.manifest_records import freeze_file
from msplatform.io.rf_transport_observations import uses_canonical_transport_tables
from msplatform.execution.manifest_verification import verify_run_manifest
from msplatform.execution.native_source_guard import guard_store_manifests
from msplatform.execution.owner import current_managed_native_store, run_managed_stage, validate_recorded_writer_completions
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.retention import classify_file
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import file_sha256, guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path, validate_file_record, verify_record
from msplatform.io.release_state_table import RELEASE_STATE_TABLE_FORMAT, read_release_state_table, release_state_identity
from msplatform.results.rf_cross_solver import (
    config_input_path, load_json_object, read_comparison_source, validate_recorded_event_columns,
)
from msplatform.results.rf_cross_solver_census import write_cross_solver_census


def _sources(records, mode):
    verifier = partial(verify_run_manifest, retention_api=retention_api)
    return {solver: read_comparison_source(Path(record['path']), verify_manifest=verifier, solver=solver, mode=mode)
            for solver, record in zip(('COMSOL', 'SIMION'), records)}


def _selected_inputs(sources, mode):
    paths = {}
    for solver, source in sources.items():
        names = (('multipole_resolved_design', 'particle_source')
            if mode == 'transport_no_collision' else
            ('particle_table', 'consumed_particle_table', 'source_ion11', 'source_canonical10',
             'particle_bundle_metadata', 'particle_source_family', 'particle_source_distribution', 'resolved_design'))
        if mode == 'transport_no_collision' and solver == 'COMSOL':
            names = (*names, 'particle_source_metadata')
        paths[solver] = {name: config_input_path(source['config'], name, run=source['run']) for name in names}
    return paths



def _paired_canonical_path(source, selected, binding):
    """Check the typed bundle member is the exact held input of the selected run."""
    if (type(binding.get('schema_version')) is not int or binding['schema_version'] != 2
            or binding.get('canonical_table_format') != RELEASE_STATE_TABLE_FORMAT):
        raise ValueError('RF comparison requires a current typed paired birth table.')
    path = selected['source_canonical10']
    record = validate_file_record(source['manifest']['inputs'].get('source_canonical10'), 'canonical paired source')
    if (Path(binding['canonical10_path']).resolve() != path
            or record_path(record, base_dir=source['run']).resolve() != path
            or record['sha256'].upper() != binding['canonical10_sha256'].upper()):
        raise ValueError('RF comparison canonical paired source differs from its manifest binding.')
    verify_record('RF comparison canonical paired source', record, base_dir=source['run'])
    return path


def _paired_simion_expectations(path, binding):
    rows = read_release_state_table(path)
    identity = release_state_identity(rows)
    if len(rows) != binding['particle_count'] or any(binding.get(key) != value for key, value in identity.items()):
        raise ValueError('RF comparison paired birth states differ from their bound population or ordered IDs.')
    return canonical_rf_source_expectations_from_rows(rows)


def _cross_solver_action(session, *, mode, records, source_assets, mode_path, policy_path,
                         interface_contract, particle_table, frequency_hz, phase_rad, ion11_reader):
    # The existing Store parent retains these exact immutable source assets.
    current_managed_native_store()['required_source_assets'].update(source_assets)
    validate_recorded_writer_completions([Path(record['path']) for record in records])
    sources = _sources(records, mode)
    configs = {solver: source['config'] for solver, source in sources.items()}
    selected = _selected_inputs(sources, mode)
    from msplatform.components.rf_multipole.particle_source_binding import resolve_binding
    from msplatform.components.rf_multipole.paired_particle_source_bundle import validate_bundle
    implementations = tuple(dict.fromkeys(Path(inspect.getsourcefile(function)).resolve() for function in (
        evaluate_cross_solver, load_event_table, read_comparison_source,
        validate_rf_event_rows, resolve_binding, validate_bundle, ion11_reader, write_cross_solver_census)))
    readers = resolve_python_module_sources((
        'msplatform.analysis.numerical_observables', 'msplatform.io.rf_transport_observations',
        'msplatform.io.scientific_parquet', 'msplatform.io.manifest_records',
        'msplatform.contracts.particle_events',
    ))
    implementations = tuple(dict.fromkeys((*implementations, *readers.values())))
    if mode == 'transport_interface_readiness':
        dependencies = resolve_python_module_sources((
            'msplatform.contracts.particle_physics',
            'msplatform.contracts.particle_count', 'msplatform.contracts.particle_count_policy',
            'msplatform.components.rf_multipole.source_validation', 'msplatform.particle_release.numpy_ion11_box',
            'msplatform.io.release_state_table'))
        implementations = tuple(dict.fromkeys((*implementations, *dependencies.values())))
    authority_paths = [Path(__file__).resolve(), *implementations, mode_path, policy_path, *[path for paths in selected.values() for path in paths.values()],
        *[source['state'] for source in sources.values()]]
    if mode == 'transport_interface_readiness':
        authority_paths.append(interface_contract)
    if particle_table is not None:
        authority_paths.append(particle_table)
    with ExitStack() as held:
        for path in dict.fromkeys(authority_paths):
            identity = file_record(path, 'required_evidence')
            held.enter_context(guarded_file_identity(path, expected_bytes=identity['bytes'], expected_sha256=identity['sha256']))
        for index, path in enumerate(implementations):
            target = session.declare_file(session.input_dir/f'implementation_{index:03d}.py', 'required_evidence')
            frozen = freeze_file(path, target, retention_role='required_evidence')
            session.add_input(f'executed_implementation_{index:03d}', frozen)
        tables = {solver: load_event_table(source['state']) for solver, source in sources.items()}
        resolved = policy = None
        if mode == 'transport_no_collision':
            count = no_collision_identity(configs, selected,
                load_json_object(selected['COMSOL']['particle_source_metadata'])['particle_count'])
            particles = selected['COMSOL']['particle_source']
            resolved = load_json_object(selected['COMSOL']['multipole_resolved_design'])
            policy = load_json_object(policy_path)
        else:
            bindings = paired_binding_evidence(configs, selected, policy_path=policy_path, explicit_ion11=particle_table)
            designs = {solver: load_json_object(paths['resolved_design']) for solver, paths in selected.items()}
            drive = resolved_drive(designs, {solver: file_sha256(paths['resolved_design']) for solver, paths in selected.items()})
            if frequency_hz is not None and frequency_hz != drive:
                raise ValueError('Explicit frequency differs from the frozen resolved design.')
            contract = load_json_object(interface_contract)
            for solver in ('COMSOL', 'SIMION'):
                binding = bindings[solver]
                canonical = _paired_canonical_path(sources[solver], selected[solver], binding)
                expected = (ion11_reader(Path(binding['ion11_path']), 0.0) if solver == 'COMSOL' else
                    _paired_simion_expectations(canonical, binding))
                try:
                    validate_recorded_event_columns(tables[solver], contract['particle_state_columns'],
                        typed=uses_canonical_transport_tables(configs[solver]))
                    validate_rf_event_rows(list(tables[solver].values()), expected, drive, phase_rad,
                        float(contract['planes']['rod_exit']['z_mm']), float(contract['planes']['handoff']['z_mm']),
                        contract['particle_state_columns'], contract['enums'])
                except (AssertionError, ValueError) as error:
                    raise ValueError(f'{solver} particle-state contract failed.') from error
                target = session.declare_file(session.input_dir/f'{solver.lower()}_particle_source_binding.json', 'required_evidence')
                write_json_atomic(target, binding)
                session.add_input(solver.lower()+'_particle_source_binding', file_record(target, 'required_evidence'))
            count = int(bindings['COMSOL']['particle_count'])
            particles = Path(bindings['COMSOL']['ion11_path'])
        inputs = dict(comsol_particle_state_sha256=file_sha256(sources['COMSOL']['state']),
            simion_particle_state_sha256=file_sha256(sources['SIMION']['state']),
            mode_contract_sha256=file_sha256(mode_path), particle_source_sha256=file_sha256(particles))
        if mode == 'transport_no_collision':
            inputs.update(resolved_physical_authority_sha256=file_sha256(selected['COMSOL']['multipole_resolved_design']),
                          particle_count_policy_sha256=file_sha256(policy_path))
        result, census = evaluate_cross_solver(tables['COMSOL'], tables['SIMION'], load_json_object(mode_path), count,
            resolved=resolved, policy=policy, inputs=inputs)
        for solver, source in sources.items():
            session.add_input(solver.lower()+'_manifest', records[0 if solver == 'COMSOL' else 1])
            session.add_input(solver.lower()+'_particle_state', file_record(source['state'], 'required_evidence'))
        contract_paths = [mode_path, policy_path, *([interface_contract] if mode == 'transport_interface_readiness' else [])]
        for index, path in enumerate(dict.fromkeys(contract_paths)):
            target = session.declare_file(session.input_dir/f'contract_{index:03d}.json', 'required_evidence')
            frozen = freeze_file(path, target, retention_role='required_evidence')
            session.add_input(f'comparison_contract_{index:03d}', frozen)
        role = 'rf_quadrupole_'+('no_collision' if mode == 'transport_no_collision' else 'interface_readiness')+'_cross_solver'
        config = load_json_object(session.run_config)
        config.update(schema_version=2, role=role+'_run_config', parameters=dict(
            comsol_source_run_id=configs['COMSOL']['run_id'], simion_source_run_id=configs['SIMION']['run_id'], particle_count=count))
        write_json_atomic(session.run_config, config)
        comparison = session.result_dir/('no_collision_cross_solver.json' if mode == 'transport_no_collision' else 'interface_readiness_cross_solver.json')
        census_path = session.result_dir/'cross_solver_handoff_census.parquet'
        write_json_atomic(comparison, result)
        census_product = write_cross_solver_census(session.result_dir, census, mode=mode)
        for output in (comparison, census_path):
            session.declare_file(output, classify_file(output))
    status = 'success' if result['status'] == 'PASS' else 'failed'
    summary = dict(schema_version=2, role=role+'_summary', status=status,
        execution_status='success', decision_status=result['status'],
        comparison=str(comparison.relative_to(session.artifact_run_dir)), census=str(census_path.relative_to(session.artifact_run_dir)),
        census_product=census_product)
    return dict(status=status, summary=summary, output_paths=[comparison, census_path],
        required_output_paths=[comparison, census_path], retention_preserve_paths=[], manifest_extra_fields={})


def execute_cross_solver(mode, comsol_manifest: Path, simion_manifest: Path, *, context, artifact_store,
                         run_id, particle_table=None, frequency_hz=None, phase_rad=0.0):
    if mode not in {'transport_no_collision', 'transport_interface_readiness'}:
        raise ValueError('unsupported RF cross-solver comparison mode')
    if (frequency_hz is not None and (not math.isfinite(frequency_hz) or frequency_hz <= 0)) or not math.isfinite(phase_rad):
        raise ValueError('cross-solver frequency and phase must be explicit finite physical values')
    if not all(isinstance(path, Path) for path in (comsol_manifest, simion_manifest)):
        raise TypeError('RF comparison requires explicit source manifest Paths')
    package = Path(str(files('msplatform'))).resolve()
    contracts = package/'components/rf_multipole'
    mode_path = contracts/f'config/modes/quadrupole_{mode}.json'
    policy_path = package/'contracts/particle_count_policy.json'
    interface_contract = contracts/'variants/quadrupole/config/interface_contract.json'
    stage, policy = read_stage_policy(context, 'rf_cross_solver_analysis')
    records = [file_record(path, 'required_evidence') for path in (comsol_manifest, simion_manifest)]
    with guard_store_manifests(artifact_store, records) as source_assets:
        return run_managed_stage(context, artifact_store=artifact_store,
            descriptor=dict(project='rf_multipole_ion_optics', mode=mode+'_cross_solver_comparison', software=['Python 3.11']),
            run_id=run_id, payload=dict(calculation='rf_cross_solver_analysis', scientific_mode=mode, source_manifests=records),
            committed_new_bytes=stage['limits']['transient_run_directory_bytes'], commitment_inputs=[policy],
            retention=stage['artifact_retention'], expected_operation_ids=(), operation_dependencies={},
            action=partial(_cross_solver_action, mode=mode, records=records, source_assets=source_assets,
                mode_path=mode_path, policy_path=policy_path, interface_contract=interface_contract,
                particle_table=particle_table, frequency_hz=frequency_hz, phase_rad=phase_rad, ion11_reader=read_ion11_source_states),
            action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
            expected_relative_paths=(), completion_api=no_particle_batch_completion_api)
