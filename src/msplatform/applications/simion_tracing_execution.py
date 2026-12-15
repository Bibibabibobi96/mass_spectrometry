"""Protect tracing inputs, run admitted units, and publish one trajectory product.

SIMION syntax and raw projection remain in the technical adapter. The existing
RunSession owns observed children, immutable guards, dispatch, and publication.
"""
from __future__ import annotations
from msplatform.applications.assembly_fields import admit_split_field_facts
from msplatform.assembly.models.oa_tof.split_geometry import split_geometry_facts_if_selected

import copy
import json
from pathlib import Path
from typing import Callable, Mapping, Sequence

from msplatform.execution.executable_identity import windows_binary_version
from msplatform.adapters.simion.prepared_model import require_prepared_model, model_geometry
from msplatform.applications import simion_tracing_plan
from msplatform.applications.simion_tracing_plan import _require_admission
from msplatform.adapters.simion.tracing_execution import (
    prepare_tracing_unit,
    tracing_prepare_arguments, tracing_fly_arguments, tracing_control_guard_paths,
    require_tracing_workbench_completion, _render_tracing_controls,
    _collect_unit_field_observation,
)

def collect_rf_tracing_logs(log_paths, *, source_rows, source_provenance, flight, batches, cohort_scope='complete'):
    """Compose the RF-family census from the adapter's verified protocol facts."""
    from msplatform.adapters.simion.rf_tracing_collection import read_rf_tracing_facts

    facts = read_rf_tracing_facts(log_paths, source_rows=source_rows, source_provenance=source_provenance,
                                 flight=flight, batches=batches, cohort_scope=cohort_scope)
    return _finish_rf_tracing_collection(source_provenance, flight, cohort_scope, **facts)


def _finish_rf_tracing_collection(source_provenance, flight, cohort_scope, *,
                                  ordered, births, terminals, focus_stops, cuts, ends, deadlines,
                                  strict_birth_and_observations, contacts, observation, dynamics, events, shared,
                                  assembly_raw, assembly_metadata, logs, incomplete, diagnostic_shared,
                                  diagnostic_planes, ip_mr, policy, mirror_turn, stripe_phase):
    from msplatform.adapters.simion.rf_tracing_collection import _collect_assembly_observations
    from msplatform.results.terminal_facts import classify_tracing_terminals

    outcomes = classify_tracing_terminals(ordered, births=births, terminals=terminals,
        focus_stops=focus_stops, cuts=cuts, ends=ends, deadlines=deadlines,
        strict_birth_and_observations=strict_birth_and_observations, contacts=contacts,
        observation=observation)
    result=dict(native_complete=True,native_dynamics=dynamics,canonical_events=events,native_terminals=[terminals[pid] for pid in ordered],
        native_shared_states=shared,native_pulse_states=[],
        census=dict(role='rf_full_mother_census',execution_particle_ids=ordered,mother_particle_ids=copy.deepcopy(source_provenance['mother_particle_ids']),
            terminal_taxonomy=dict(role='rf_raw_terminal_taxonomy',particle_outcomes=outcomes,
                classification_is_mutually_exclusive_and_exhaustive=True),unknown_is_loss=False),
        original_mother={key:copy.deepcopy(source_provenance[key]) for key in
            ('mother_particle_ids','mother_records','mother_fates','clock_authority_sha256','clock_records')})
    if strict_birth_and_observations and cohort_scope=='partition':
        result['native_complete']=False
        result['evidence_scope']='ordinal_partition_of_original_mother'
    if flight.get('tracing_kind')=='independent_oa':
        result.update(component_kind='orthogonal_accelerator',native_state_wire_format='legacy_shared_RF_NATIVE_STATE_V1',native_pulse_state_recording='not_requested')
        result['census']['role']='oa_full_mother_census'
        result['census']['terminal_taxonomy']['role']='oa_raw_terminal_taxonomy'
    if flight.get('tracing_kind')=='rf_ip':
        result.update(tracing_kind='rf_ip',native_state_wire_format='legacy_shared_RF_NATIVE_STATE_V1')
        result['census']['role']='rf_ip_full_mother_census'
        result['census']['terminal_taxonomy']['role']='rf_ip_raw_terminal_taxonomy'
    if flight.get('tracing_kind')=='assembly_pulse':
        result.update(tracing_kind='assembly_pulse',native_state_wire_format='legacy_shared_RF_NATIVE_STATE_V1',
                      propagation_scope='original_birth_to_native_terminal')
        result['assembly_observations'] = _collect_assembly_observations(assembly_raw, assembly_metadata, births, terminals)
        result['assembly_observations']['raw_logs'] = [str(path) for path in logs]
        if mirror_turn is not None:
            result['mr_phase_origin'] = mirror_turn
        if stripe_phase:
            result['mr_stripe_phase'] = stripe_phase
        result['census']['role']='assembly_full_mother_census'
        result['census']['terminal_taxonomy']['role']='assembly_raw_terminal_taxonomy'
        for row in outcomes:
            if row['particle_id'] in contacts:
                row['native_preaction_contact'] = contacts[row['particle_id']]
    if strict_birth_and_observations:
        result.update(observation_complete=not incomplete and (observation is None or observation['status']=='complete'),observation_incomplete=incomplete,uncommitted_observations=dict(shared=diagnostic_shared,planes=diagnostic_planes))
    if ip_mr:
        result.update(tracing_kind='ip_mr',native_state_wire_format='legacy_shared_RF_NATIVE_STATE_V1',
                      propagation_scope='original_birth_to_native_terminal',
                      mr_observations=dict(status='not_recorded',events=[]))
        result['census']['role']='ip_mr_full_mother_census'
        result['census']['terminal_taxonomy']['role']='ip_mr_raw_terminal_taxonomy'
        for row in result['census']['terminal_taxonomy']['particle_outcomes']:
            row['terminal_splat']=None
            row['terminal_splat_availability']='not_read'
            row['native_preaction_contact']=contacts.get(row['particle_id'])
    if observation is not None:result['plane_observations']=observation
    if policy is not None:result.update(propagation_stop=policy,propagation_scope='segmented_upstream',observation_complete=observation['status']=='complete')
    return result


_RF_FACT_TRACING_KINDS = frozenset({
    'independent_rf', 'independent_oa', 'rf_ip', 'ip_mr', 'static_world', 'neutral_sampled', 'assembly_pulse',
})


def collect_tracing_observations(log_paths, *, source_rows, source_provenance, flight, batches, cohort_scope='complete'):
    """Verify one native log family and materialize its complete observation census."""
    if flight.get('tracing_kind') in _RF_FACT_TRACING_KINDS:
        return collect_rf_tracing_logs(log_paths, source_rows=source_rows, source_provenance=source_provenance,
                                       flight=flight, batches=batches, cohort_scope=cohort_scope)
    from msplatform.adapters.simion.tracing_collection import read_single_flight_tracing_facts

    facts = read_single_flight_tracing_facts(log_paths, source_rows=source_rows,
        source_provenance=source_provenance, flight=flight, batches=batches)
    return _finish_single_flight_collection(source_rows, source_provenance, flight, **facts)


def _finish_single_flight_collection(source, provenance, flight, *, evidence, stop_policy, terminals,
                                     locations, log, cut_observation_windows, pulse_states, shared_states,
                                     observation_incomplete, uncommitted, plane_observation):
    import math
    from msplatform.results.flight_census import canonical_census, _validate_states

    census = canonical_census(evidence, list(source), pulse_time_us=flight['pulse'].get('time_us'))
    if stop_policy is not None:
        census['analysis_scope'] = 'segmented_upstream_complete_mother_and_declared_cut'
        census['terminal_taxonomy']['role'] = 'segmented_upstream_terminal_taxonomy'
    rows = evidence['rows']
    _validate_states(rows, source, terminals, locations, log,
                     cut_observation_windows=cut_observation_windows)
    _validate_states(pulse_states, source, terminals, locations, log)
    _validate_states(shared_states, source, terminals, locations, log)
    if any(not math.isfinite(value) for row in census['terminal_taxonomy']['particle_outcomes']
           for value in row.values() if isinstance(value, (int, float))):
        raise ValueError('nonfinite terminal classification')
    for row in census['terminal_taxonomy']['particle_outcomes']:
        if row['instance_id'] != terminals[row['particle_id']]['instance']:
            raise ValueError(f"particle {row['particle_id']}: terminal classification/native instance differ")
    result = dict(census=census, canonical_events=rows, native_pulse_states=pulse_states,
                  native_shared_states=shared_states, native_terminals=[terminals[pid] for pid in source],
                  native_complete=True)
    if observation_incomplete:
        result['observation_complete']=False
        result['observation_incomplete']=observation_incomplete
        result['uncommitted_observations']=uncommitted
    if plane_observation is not None:
        result['plane_observations'] = plane_observation
    if stop_policy is not None:
        result.update(propagation_stop=stop_policy, propagation_scope='segmented_upstream',
                      handoff_stop_basis='interpolated crossing separate from actual accepted endpoint',
                      observation_complete=plane_observation['status']=='complete')
    if provenance.get('schema_version') == 2:
        result['original_mother'] = {key: provenance[key] for key in
            ('mother_particle_ids', 'mother_records', 'mother_fates', 'clock_authority_sha256', 'clock_records')}
    return result


def attach_terminal_evidence(result: dict, log_paths: Sequence[str | Path],
                             batches: Sequence[Mapping]) -> dict:
    """Bind raw callbacks to collected terminal states without changing taxonomy.

    Old frozen logs explicitly lack this wire. A current producer declares v1
    and must supply it completely; absence cannot fall back to legacy evidence.
    """
    from msplatform.adapters.simion.terminal_recording import collect_terminal_evidence
    from msplatform.contracts.particle_events import UNITS
    from msplatform.results.terminal_facts import attach_terminal_facts

    declarations = [batch.get('build_metadata', {}).get('terminal_evidence') for batch in batches]
    if all(item is None for item in declarations):
        result['terminal_evidence'] = dict(schema_version=1, status='legacy_absent', units=dict(UNITS))
        return result
    if any(not isinstance(item, dict) or set(item) != {'schema_version', 'native_run'}
           or type(item['schema_version']) is not int or item['schema_version'] != 1 for item in declarations):
        raise ValueError('terminal evidence producer declarations differ')
    bindings = [dict(native_run=item['native_run'], expected_particle_ids=batch['expected_particle_ids'])
                for item, batch in zip(declarations, batches, strict=True)]
    recorded = collect_terminal_evidence(log_paths, bindings, require_v1=True)
    return attach_terminal_facts(result, recorded)


def collect_tracing_logs(log_paths, *, source_rows: dict, source_provenance: dict,
                          flight: dict, batches, cohort_scope='complete') -> dict:
    """Collect scientific observations and independent raw terminal evidence."""
    result = collect_tracing_observations(log_paths, source_rows=source_rows,
        source_provenance=source_provenance, flight=flight, batches=batches,cohort_scope=cohort_scope)
    return attach_terminal_evidence(result, log_paths, batches)


def _unique_inputs(records):
    result = {}
    for row in records:
        path = str(Path(row['path']).resolve())
        identity = row['bytes'],str(row['sha256']).upper()
        if path in result and (result[path]['bytes'],str(result[path]['sha256']).upper()) != identity:
            raise ValueError('immutable tracing inputs contain conflicting file identities')
        result[path] = dict(row,path=path)
    return list(result.values())


def _lower_typed_scalar_runtime(session, plan, *, small):
    """Lower once for fresh units; keep the authenticated plan and cache identity intact."""
    basis = plan.get('scalar_field_basis')
    if not basis or basis.get('schema_version') != 2:
        return None, []
    role = basis.get('role')
    if role not in ('split_off_on_scalar_binding', 'generic_linear_scalar_admission', 'ip_mr_scalar_basis_binding'):
        return None, []
    if not any(unit['action'] != 'reuse' for unit in plan['units']):
        return None, []

    from msplatform.adapters.simion import scalar_pa_payload
    from msplatform.io import cartesian_scalar_grid
    from msplatform.io.manifest_records import file_record, verify_record

    guards = []
    for module in (scalar_pa_payload, cartesian_scalar_grid):
        original = file_record(Path(module.__file__).resolve(), 'required_evidence')
        copied = small('scalar_lowering_' + Path(original['path']).stem,
            session.input_dir / 'native_sources' / Path(original['path']).name, source_path=original['path'])
        verify_record('scalar lowering source after freezing', original)
        if any(copied[key] != original[key] for key in ('bytes', 'sha256')):
            raise ValueError('frozen private scalar lowering source differs')
        guards.extend((original, copied))

    runtime = copy.deepcopy(basis)
    split = role == 'split_off_on_scalar_binding'
    private = session.native_work_directory() / ('split_scalar_fields' if split else 'sampled_scalar_fields')
    private.mkdir()
    items = ((name, runtime['bases'][name]) for name in ('off', 'on')) if split else (
        (str(index), item) for index, item in enumerate(runtime['bases'].values())
    )
    for name, item in items:
        for position, level in enumerate((item, *item.get('refinement_windows', []))):
            if (level.get('scalar_grid_format') != cartesian_scalar_grid.CARTESIAN_SCALAR_GRID_FORMAT
                    or {'field_v', 'field_valid'} & level['records'].keys()):
                raise ValueError('scalar lowering requires an admitted typed grid without a PA alias')
            directory = private / f'{name}_{position}'
            directory.mkdir()
            pair = scalar_pa_payload.lower_scalar_grid_to_private_pa(
                level['records']['scalar_grid'], grid=level['grid'], sample_role=level['scalar_grid_role'],
                mask_sha256=level['mask_sha256'], directory=directory)
            level['records'].update(pair)
    # The outer RunSession finalizer retains this scratch on unconfirmed exit.
    return runtime, guards


def _initial_fly_dispatch(plan, applicability_sha256, profiles):
    from msplatform.execution.simion_dispatch import plan_simion_dispatch

    request = dict(solver='SIMION', field_kind='rf' if 'rf_steps_per_period' in plan['numerics'] else 'electrostatic',
        particle_count=len(plan['rows']), independent_particles=True, case_input_sha256=applicability_sha256,
        trajectory_quality=plan['numerics']['trajectory_quality'], rf_steps_per_period=plan['numerics'].get('rf_steps_per_period'))
    return plan_simion_dispatch(request, list(profiles))


def initial_fly_partition(plan, applicability_sha256, profiles):
    """Plan a known population or reserve only the real measurement batch."""
    count = len(plan['rows'])
    if count < 2:
        return (), None
    dispatch = _initial_fly_dispatch(plan, applicability_sha256, profiles)
    wave = dispatch['waves'][0]
    if wave['coverage'] == 'complete_population':
        counts = tuple(batch['count'] for batch in wave['batches'])
        return (counts if len(counts) > 1 else ()), None
    first = wave['batches'][0]['count']
    return ((first, count - first), dispatch) if first < count else ((), None)


def adaptive_fly_prefix(plan, dispatch):
    ids = plan['expected_operation_ids']
    if dispatch is not None:
        ids = plan['units'][0]['operation_ids']
    return tuple(ids), {name: parents for name, parents in plan['operation_dependencies'].items() if name in ids}


def observe_first_fly(session, plan, dispatch, spec, immutable_inputs):
    from msplatform.adapters.simion.tracing_units import partition_tracing_units
    from msplatform.execution.simion_dispatch import plan_adaptive_followup

    first = plan['units'][0]
    name = spec['operation_id']
    receipt = session.run_process_group([spec], dispatch_plan=dispatch, group_id='tracing_initial_fly',
        role='SIMION', stage='flight', observed_operation_id=name, observation_only=True,
        immutable_input_records=immutable_inputs)
    sample = receipt.get('initial_observation')
    if not sample or sample['operation_id'] != name or receipt['observations'][name]['exit_code'] != 0:
        raise ValueError('SIMION first batch did not produce successful resource observations')
    measured = plan_adaptive_followup(dispatch, sample['observed_peak_process_tree_managed_memory_bytes'],
        observed_cpu_percent=sample['observed_process_cpu_percent'],
        background_cpu_percent=sample['observed_background_cpu_percent'],
        available_memory_bytes=sample['available_memory_bytes'],
        total_physical_memory_bytes=sample['total_physical_memory_bytes'], first_batch_completed=True)
    batches = measured['waves'][0]['batches']
    final = partition_tracing_units(plan, batch_counts=tuple(batch['count'] for batch in batches))
    if final['units'][0] != first or any(unit['scheduler_batch'] != batch
            for unit, batch in zip(final['units'], batches, strict=True)):
        raise ValueError('SIMION adaptive plan changed the completed batch or original particle ordinals')
    tail = final['expected_operation_ids'][len(first['operation_ids']):]
    dependencies = {key: value for key, value in final['operation_dependencies'].items() if key in tail}
    for unit in final['units'][1:]:
        dependencies[unit['operation_ids'][0]] = [name]
    session.append_adaptive_operations(tail, dependencies)
    plan.update(final, operation_dependencies=dict(session.operation_dependencies))
    return measured


def assembly_fly_applicability(plan, physical_sha):
    from msplatform.io.file_identity import canonical_json_sha256

    return canonical_json_sha256(dict(physical_sha256=physical_sha, source_provenance=plan['source_provenance'],
                                      flight=plan['flight']))


def _fixed_fly_dispatch(plan, applicability_sha256, profiles, prepared):
    from msplatform.execution.simion_dispatch import prepare_fixed_partition_dispatch

    profiles = list(profiles)
    fixed = dict(role='simion_single_wave_particle_batch_plan', coverage='complete_population',
        particle_count=len(plan['rows']), batches=[unit['scheduler_batch'] for unit in plan['units']])
    dispatch = prepare_fixed_partition_dispatch(_initial_fly_dispatch(plan, applicability_sha256, profiles), fixed,
        [unit['index'] for unit in prepared], profiles=profiles)
    observed = dispatch['estimation']
    observed_id = next((unit['operation_ids'][2] for unit in prepared
        if unit['index'] == observed.get('observed_missing_batch_index')), None) if observed['kind'] == 'initial_observation' else None
    return dispatch, observed_id


def _execute_tracing_units(session, *, applicability_sha256, model, plan, design, stored_bank, frontend, downstream, source,
                            compiled, field_workbench, borrowed, frozen, native_path, sources,
                            resource_names, small, records, limits, allow_asynchronous_io,
                            recovery, dispatch_profiles, executable_identity, ip_mr_admission=None, neutral_admission=None,
                            discovery_resolver: Callable[..., dict] | None = None, dispatch_identity=None, initial_dispatch=None,
                            tracing_identity: Callable[..., str] | None = None, hs1_gas=None):
    """Prepare whole units, dispatch actual Fly operations, then collect once."""
    from msplatform.io.manifest_records import file_record,verify_record
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.adapters.simion.lua_serialization import bind_native_wire_paths
    from msplatform.adapters.simion.surface_wire import write_private_surface_wire
    from msplatform.adapters.simion.tracing_units import slice_tracing_plan, tracing_index_rows, record_tracing_unit_exit

    from msplatform.applications.prepared_model_admission import rebuild_split_tracing_model
    from msplatform.applications.simion_operations import admit_published_neutral_layout
    runtime_scalar_basis, scalar_code_guards = _lower_typed_scalar_runtime(session, plan, small=small)
    borrowed = [*borrowed, *scalar_code_guards]
    canonical_layout = admit_published_neutral_layout(compiled)
    source_geometry = model_geometry(model).frontend_geometry
    split_facts = split_geometry_facts_if_selected(dict(composition_plan=source_geometry.get("composition_plan", {}),
        components_resolved=require_prepared_model(model)["components_resolved"]))
    field_facts = (admit_split_field_facts(model, rf_reference_voltage_v=design.get("rf_reference_voltage_v"))
                   if split_facts is not None else None)
    index_path = session.declare_file(session.log_dir/'tracing_units.json','required_evidence')
    prefix_units = plan['units'][:1] if initial_dispatch is not None else plan['units']
    index = dict(schema_version=2,role='simion_tracing_units',applicability_sha256=applicability_sha256,
        native_executable_identity=executable_identity,immutable_inputs=list(records.values()),
        units=tracing_index_rows(prefix_units))
    write_json_atomic(index_path,index)
    batches, stdout_keys, fly_specs, prepared = [],[],[],[]
    native_calls = 0
    projected_surfaces = {}
    reused = {row['key']:row for row in recovery['index']['units'] if row['complete']} if recovery else {}
    def prepare_unit(unit, row):
        nonlocal native_calls
        key = unit['key']
        stdout_key = 'native_stdout' if plan['unit_size'] is None else 'native_stdout__'+key
        stdout_keys.append(stdout_key)
        if unit['action']=='reuse':
            previous = reused[key]
            row.update(complete=True,build_metadata=copy.deepcopy(previous['build_metadata']),
                stdout_record=small(stdout_key,session.input_dir/'reused'/key/'stdout.log',source_path=previous['stdout_record']['path']),
                process_record=small('reused_process__'+key,session.input_dir/'reused'/key/'process.json',source_path=previous['process_record']['path']))
            batches.append(dict(source_row_range=unit['source_row_range'],expected_particle_ids=unit['expected_particle_ids'],
                                build_metadata=row['build_metadata']))
            return
        subset = slice_tracing_plan(plan,unit)
        if runtime_scalar_basis is not None:
            subset['scalar_field_basis'] = runtime_scalar_basis
        if subset['flight'].get('oa_focus_runtime') is not None:
            subset['flight']['oa_focus_runtime']['testplane_path'] = str(session.input_dir/'native_sources/testplanelib.lua')
        root = session.run_dir if plan['unit_size'] is None else session.run_dir/'units'/key
        controls,native_plan = prepare_tracing_unit(model,subset,
            field_design=design,stored_bank=stored_bank,frontend_records=frontend,downstream_assets=downstream,
            downstream_receipt=None if plan['flight'].get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'} else source.data_record('downstream_audit', recheck=True),
            native_sources=sources,discovery_resolver=discovery_resolver,split_facts=split_facts,field_facts=field_facts,
            terminal_recorder_source=Path(frozen['native_terminal_recording.lua']['path']).read_text(encoding='utf-8'),
            native_run=key,compiled=compiled,field_workbench_record=field_workbench,
            run_directory=root,native_path_resource=session.input_dir/'native_sources/native_run_path.lua',
            ip_mr_admission=ip_mr_admission,neutral_admission=neutral_admission,
            world_projection=plan.get('scalar_field_basis', {}).get('world_projection'),
            canonical_run_directory=session.canonical_path(root), canonical_neutral_layout=canonical_layout, hs1_gas=hs1_gas,
            rebuild_split_model=rebuild_split_tracing_model)
        row['build_metadata'] = controls['build_metadata']
        batches.append(dict(source_row_range=unit['source_row_range'],expected_particle_ids=unit['expected_particle_ids'],
                            build_metadata=row['build_metadata']))
        surface_wires = {}
        admission_inputs = [
            record for admission in (ip_mr_admission, neutral_admission) if admission is not None
            for record in admission.get('immutable_input_records', ())
        ]
        for record in _unique_inputs([*borrowed, *controls['immutable_input_records'], *admission_inputs]):
            path = record['path']
            if not Path(path).name.endswith('_surface.parquet'):
                continue
            if path not in projected_surfaces:
                wire = write_private_surface_wire(session, record, name=f'trace_surface_{len(projected_surfaces)+1}.csv')
                projected_surfaces[path] = (wire, file_record(wire, 'required_evidence'))
            surface_wires[path] = projected_surfaces[path][0]
        control_records = {}
        for number,(path,text) in enumerate(native_plan.materializations.items(),1):
            name = 'tracing_control_'+str(number) if plan['unit_size'] is None else 'tracing_control__'+key+'_'+str(number)
            control_records[path] = small(name,Path(path),text=bind_native_wire_paths(text, surface_wires, field='surface_witnesses'))
        seed_records=[]
        for number,copy_row in enumerate(native_plan.input_copies,1):
            verify_record('tracing structural container',copy_row['source_record'])
            seed_records.append(small('tracing_seed__'+key+'_'+str(number),Path(copy_row['destination']),
                source_path=copy_row['source_record']['path'],retention_role=copy_row['source_record'].get('retention_role','required_evidence')))
        iob = session.declare_file(native_plan.declared_outputs[0],'solver_native_binary')
        for generated in native_plan.declared_outputs[1:]:
            session.declare_file(generated,'solver_native_binary')
        control_guards = [control_records[str(path)] for path in tracing_control_guard_paths(plan,root)]
        immutable = _unique_inputs([*borrowed,*controls['immutable_input_records'],*seed_records,*frozen.values(),native_path,*control_guards,
                                     *(projected_surfaces[path][1] for path in surface_wires)])
        for operation,name in zip(native_plan.operations,unit['operation_ids'][:2],strict=True):
            argv = tracing_prepare_arguments(operation,native_source_directory=session.input_dir/'native_sources',
                resource_names=resource_names,executable=session.context.tools['simion'],allow_asynchronous_io=allow_asynchronous_io)
            session.run_process(name,executable=session.context.tools['simion'],arguments=argv[1:],role='SIMION',stage='prepare',
                limits=limits,immutable_input_records=immutable)
            native_calls += 1
            ordinal = session.expected_operation_ids.index(name)+1
            stdout = session.log_dir/f'operation_{ordinal:04d}.stdout.log'
            require_tracing_workbench_completion(stdout.read_bytes(),operation)
            for record in control_records.values(): verify_record('unchanged tracing control',record)
            if name==unit['operation_ids'][0]:
                iob_record = file_record(session.canonical_path(iob),'solver_native_binary')
                records['tracing_workbench__'+key] = iob_record
                immutable = _unique_inputs([*immutable,*control_records.values(),iob_record])
        name = unit['operation_ids'][2]
        ordinal = session.expected_operation_ids.index(name)+1
        row['stdout_record'] = dict(path=str(session.canonical_path(session.log_dir/f'operation_{ordinal:04d}.stdout.log')))
        row['process_record'] = dict(path=str(session.canonical_path(session.log_dir/f'operation_{ordinal:04d}.process.json')))
        prepared.append((unit,row,control_records,immutable,stdout_key))
        # declare_file returns the canonical manifest path. The saved IOB's
        # relative PA references were built/reopened at the execution alias.
        fly_argv = tracing_fly_arguments(session.context.tools['simion'],native_plan.declared_outputs[0],
            allow_asynchronous_io=allow_asynchronous_io)
        fly_specs.append(dict(operation_id=name,executable=session.context.tools['simion'],
            arguments=fly_argv[1:],scheduler_batch=unit['scheduler_batch']))
        write_json_atomic(index_path,index)
    measured = None
    primary = None
    try:
        for unit, row in zip(prefix_units, index['units'], strict=True):
            prepare_unit(unit, row)
        if initial_dispatch is not None:
            measured = observe_first_fly(session, plan, initial_dispatch, fly_specs[0], prepared[0][3])
            tail = plan['units'][1:]
            tail_rows = tracing_index_rows(tail)
            index['units'].extend(tail_rows)
            index['applicability_sha256'] = _require_admission(tracing_identity, 'tracing source identity')(plan)
            write_json_atomic(index_path, index)
            for unit, row in zip(tail, tail_rows, strict=True):
                prepare_unit(unit, row)
            native_calls += 1
        small('native_controls', session.input_dir/'native_controls.json',
            value=dict(flight=plan['flight'], batches=batches, stdout_data_keys=stdout_keys))
        if fly_specs:
            if plan['unit_size'] is None:
                spec = fly_specs[0]
                session.run_process(spec['operation_id'],executable=spec['executable'],arguments=spec['arguments'],
                    role='SIMION',stage='flight',limits=limits,immutable_input_records=prepared[0][3])
                native_calls += 1
            else:
                if measured is None:
                    dispatch, observed_id = _fixed_fly_dispatch(
                        plan, dispatch_identity or applicability_sha256, dispatch_profiles, [unit for unit, *_ in prepared])
                else:
                    dispatch, observed_id = measured, None
                dispatch_record = small('tracing_dispatch',session.input_dir/'tracing_dispatch.json',value=dispatch)
                pending = fly_specs[1:] if measured is not None else fly_specs
                receipt = session.run_process_group(pending,dispatch_plan=dispatch,group_id='tracing_fly',role='SIMION',stage='flight',
                    observed_operation_id=observed_id,immutable_input_records=_unique_inputs(
                        [dispatch_record, *(record for _,_,_,inputs,_ in prepared for record in inputs)]))
                native_calls += len(receipt.get('attempts',receipt['observations']))
    except BaseException as failure:
        primary = failure
        raise
    finally:
        try:
            for unit,row,control_records,_,stdout_key in prepared:
                try:
                    for record in control_records.values():verify_record('unchanged flown tracing control',record)
                    if record_tracing_unit_exit(row, plan, unit, collect=collect_tracing_logs):
                        records[stdout_key] = row['stdout_record']
                except BaseException as secondary:
                    if primary is None:raise
                    primary.add_note(f"Completed sibling evidence rejected: {secondary!r}")
            index['immutable_inputs'] = [record for key,record in records.items()
                if key!='tracing_units' and not key.startswith(('tracing_workbench','native_stdout'))]
            write_json_atomic(index_path,index)
            records['tracing_units'] = file_record(session.canonical_path(index_path),'required_evidence')
        except BaseException as secondary:
            if primary is None:raise
            primary.add_note(f"Tracing unit completion preservation failed: {secondary!r}")
    if not all(row['complete'] for row in index['units']):
        raise ValueError('tracing units lack verified natural native completion')
    collection = collect_tracing_logs([Path(records[key]['path']) for key in stdout_keys],
        source_rows={row['particle_id']:row for row in plan['rows']},source_provenance=plan['source_provenance'],
        flight=plan['flight'],batches=batches)
    observation=plan['observations'].get('native_field_observation')
    if observation is not None:
        def render_unit(unit):
            subset=slice_tracing_plan(plan,unit)
            return _render_tracing_controls(model,subset,field_design=design,stored_bank=stored_bank,
                frontend_records=frontend,downstream_assets=downstream,downstream_receipt=None if plan['flight'].get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'} else source.data_record('downstream_audit', recheck=True),
                native_sources=sources, discovery_resolver=discovery_resolver,split_facts=split_facts,field_facts=field_facts, hs1_gas=hs1_gas,
                rebuild_split_model=rebuild_split_tracing_model)['build_metadata'].get('native_field_observation')
        observed=_collect_unit_field_observation(plan,batches,[Path(records[key]['path']) for key in stdout_keys],render_unit)
        collection['native_field_observation']=observed
        collection['native_field_observation_status']=observed['status']
        collection['native_field_observation_scope']=observed['claim']
    return collection,native_calls


def execute_tracing(session, *, fields_reference, particles, propagation, observations, numerics,
                     limits, allow_asynchronous_io=None, unit_size=None, batch_counts=(), dispatch_identity=None, initial_dispatch=None,
                     recovery_reference=None, dispatch_profiles=(), birth_source_authority=None, hs1_request=None, expected_tracing_applicability=None,
                     scalar_field_basis=None, expected_scalar_basis=None, focus_testplane_record=None,
                     birth_authority_validator: Callable[..., dict] | None = None,
                     discovery_resolver: Callable[..., dict] | None = None,
                     downstream_reuse_validator: Callable[..., tuple] | None = None,
                     scalar_basis_admission: Callable[..., dict] | None = None,
                     neutral_source_resolver: Callable[..., dict] | None = None,
                     neutral_field_admission: Callable[..., dict] | None = None,
                     source_records_protector: Callable[..., None] | None = None,
                     ip_mr_field_admission: Callable[..., dict] | None = None,
                     ip_mr_field_protection: Callable[..., None] | None = None,
                     rf_ip_hs1_admission: Callable[..., dict] | None = None,
                     ip_mr_hs1_admission: Callable[..., dict] | None = None,
                     neutral_ip_hs1_admission: Callable[..., dict] | None = None,
                     rf_field_binding: Callable[..., dict] | None = None,
                     neutral_field_binding: Callable[..., dict] | None = None,
                     ip_mr_field_binding: Callable[..., dict] | None = None,
                     tracing_identity: Callable[..., str] | None = None,
                     recovery_preparer: Callable[..., tuple] | None = None,
                     focus_authority_validator: Callable[..., dict] | None = None) -> dict:
    """Execute one explicit fixed-field cohort through the existing run owner.

    No Refine/GEM2PA/cache transaction occurs. The public observed-process owner
    owns per-operation immutable input guards and confirmed-handle draining.
    """
    import inspect
    import json
    from msplatform.results.artifacts import OpenedArtifact,open_artifact
    from msplatform.adapters.simion.model_types import CompiledPreparedModel
    from msplatform.adapters.simion.field_identity import working_point_member_id
    from msplatform.applications.simion_model_execution import _protected_source
    from msplatform.adapters.simion.model_execution import validate_model_clock

    if 'immutable_input_records' not in inspect.signature(session.run_process).parameters:
        raise ValueError('tracing requires the installed immutable-input observed-process boundary')
    source = fields_reference if isinstance(fields_reference,OpenedArtifact) else open_artifact(fields_reference,expected_kind='field_bundle')
    meta = source.metadata
    if (source.kind!='field_bundle' or meta.get('backend')!='simion' or meta.get('field_status')!='available'
            or meta.get('source_status')!='not_requested'):
        raise ValueError('tracing requires a complete published source-independent SIMION FieldBundle')
    model = CompiledPreparedModel(source.data_path('compiled_model').read_text(encoding='utf-8-sig'))
    document = require_prepared_model(model)
    if meta.get('model_identity_sha256')!=document['model_identity_sha256'] or meta.get('clock')!=document['drive']['clock']:
        raise ValueError('FieldBundle model/clock identity differs')
    geometry_role = model_geometry(model).frontend_geometry.get('role')
    if (geometry_role in {'simion_neutral_world_collision_geometry', 'simion_neutral_multi_domain_collision_geometry'}
            and meta.get('field_representation') not in {'producer_owned_static_world_standalone_operating_pa', 'neutral_sampled_basis_with_collision_geometry', 'neutral_multi_sampled_basis_with_collision_geometry'}):
        raise ValueError('static world tracing requires its published standalone operating field')
    if meta.get('field_representation') in {'neutral_sampled_basis_with_collision_geometry', 'neutral_multi_sampled_basis_with_collision_geometry'}:
        if scalar_field_basis is not None or expected_scalar_basis is not None:
            raise ValueError('neutral sampled field already owns its scalar basis')
        binding_callback = _require_admission(neutral_field_binding, 'neutral field binding')
        bound = binding_callback(session, source=source, model=model, document=document, neutral_field_admission=neutral_field_admission, source_records_protector=source_records_protector)
        return _execute_tracing_bound_source(session, **bound, field_binding_source=binding_callback, tracing_identity=tracing_identity, recovery_preparer=recovery_preparer, particles=particles, propagation=propagation, observations=observations, numerics=numerics, limits=limits, allow_asynchronous_io=allow_asynchronous_io, unit_size=unit_size, batch_counts=batch_counts, dispatch_identity=dispatch_identity, initial_dispatch=initial_dispatch, recovery_reference=recovery_reference, dispatch_profiles=dispatch_profiles, birth_source_authority=birth_source_authority, hs1_request=hs1_request, rf_ip_hs1_admission=rf_ip_hs1_admission, ip_mr_hs1_admission=ip_mr_hs1_admission, neutral_ip_hs1_admission=neutral_ip_hs1_admission, expected_tracing_applicability=expected_tracing_applicability, birth_authority_validator=birth_authority_validator, discovery_resolver=discovery_resolver, neutral_source_resolver=neutral_source_resolver)
    sampled_ip_mr = meta.get('field_representation') == 'assembly_sampled_basis_with_collision_geometry'
    if sampled_ip_mr:
        if geometry_role != 'simion_ip_mr_complete_geometry':
            raise ValueError('sampled IP鈥揗R field requires matching complete geometry')
        if scalar_field_basis is not None or expected_scalar_basis is not None:
            raise ValueError('sampled IP鈥揗R field already owns its scalar basis')
        binding_callback = _require_admission(ip_mr_field_binding, 'IP-MR field binding')
        bound = binding_callback(session, source=source, model=model, document=document, ip_mr_field_admission=ip_mr_field_admission)
        return _execute_tracing_bound_source(session, **bound, field_binding_source=binding_callback, tracing_identity=tracing_identity, recovery_preparer=recovery_preparer,particles=particles,
            propagation=propagation,observations=observations,numerics=numerics,limits=limits,
            allow_asynchronous_io=allow_asynchronous_io,unit_size=unit_size,batch_counts=batch_counts,dispatch_identity=dispatch_identity,initial_dispatch=initial_dispatch,
            recovery_reference=recovery_reference,dispatch_profiles=dispatch_profiles,birth_source_authority=birth_source_authority,
            hs1_request=hs1_request, rf_ip_hs1_admission=rf_ip_hs1_admission, ip_mr_hs1_admission=ip_mr_hs1_admission, neutral_ip_hs1_admission=neutral_ip_hs1_admission, expected_tracing_applicability=expected_tracing_applicability, birth_authority_validator=birth_authority_validator, discovery_resolver=discovery_resolver, ip_mr_field_admission=ip_mr_field_admission, ip_mr_field_protection=ip_mr_field_protection)
    if geometry_role == 'simion_ip_mr_complete_geometry':
        raise ValueError('IP鈥揗R tracing requires its published sampled FieldBundle')
    if geometry_role in {'simion_independent_rf_geometry','simion_independent_oa_geometry','simion_rf_ip_geometry','simion_neutral_world_collision_geometry'}:
        if scalar_field_basis is not None:
            raise ValueError('scalar basis requires the assembly tracing model')
        binding_callback = _require_admission(rf_field_binding, 'RF field binding')
        bound = binding_callback(session, source=source, model=model, document=document)
        return _execute_tracing_bound_source(session, **bound, field_binding_source=binding_callback, tracing_identity=tracing_identity, recovery_preparer=recovery_preparer,particles=particles,
            propagation=propagation,observations=observations,numerics=numerics,limits=limits,
            allow_asynchronous_io=allow_asynchronous_io,unit_size=unit_size,batch_counts=batch_counts,dispatch_identity=dispatch_identity,initial_dispatch=initial_dispatch,
            recovery_reference=recovery_reference,dispatch_profiles=dispatch_profiles,birth_source_authority=birth_source_authority,hs1_request=hs1_request, rf_ip_hs1_admission=rf_ip_hs1_admission, ip_mr_hs1_admission=ip_mr_hs1_admission, neutral_ip_hs1_admission=neutral_ip_hs1_admission, expected_tracing_applicability=expected_tracing_applicability,focus_testplane_record=focus_testplane_record, focus_authority_validator=focus_authority_validator,
            birth_authority_validator=birth_authority_validator, discovery_resolver=discovery_resolver)
    compiled = model_geometry(model,downstream_drive=True)
    geometry = compiled.frontend_geometry
    _,downstream = _require_admission(downstream_reuse_validator, 'downstream field')(source,meta['downstream_identity'])
    if meta.get('ground_representation') != 'analytic_zero_on_native_geometry':
        raise ValueError('OA鈥揟OF tracing requires a derived analytic ground FieldBundle; published PA families cannot be reopened')
    design = json.loads(source.data_path('field_design').read_text(encoding='utf-8-sig'))
    stored_bank = json.loads(source.data_path('field_bank').read_text(encoding='utf-8-sig'))
    expected = {row['domain_id'] for row in design['domains']}
    bindings = meta.get('frontend_members')
    members = {working_point_member_id(row) for row in design['working_points']}
    if not isinstance(bindings,dict) or set(bindings)!=expected or any(set(rows)!=members for rows in bindings.values()):
        raise ValueError('FieldBundle owned frontend member bindings are incomplete')
    frontend = {domain:{member:source.data_record(row['data_key'], recheck=True) for member,row in rows.items()}
                for domain,rows in bindings.items()}
    # Reject accidental old author-path consumption under a relocated resolver.
    for role,asset in downstream.items():
        keys = meta['native_assets'][role]
        for key,record in [(keys['carrier'],asset['carrier_record']),
                           *zip(keys['family'],asset['family_records'],strict=True)]:
            actual = source.data_record(key, recheck=True)
            if Path(actual['path']).resolve()!=Path(record['path']).resolve():
                raise ValueError('native FieldBundle relocation is not qualified by this adapter')
    original_clock = dict(contract=source.data_record('clock_authority', recheck=True),authority=source.data_record('instrument_epoch', recheck=True))
    original_clock['data_root'] = str(Path(original_clock['contract']['path']).parent)
    relative_epoch = validate_model_clock(document,original_clock)
    borrowed = [record for rows in frontend.values() for record in rows.values()]
    borrowed.extend(record for asset in downstream.values() for record in (asset['family_records'] or [asset['carrier_record']]))
    field_workbench = source.data_record('workbench', recheck=True)
    zero_control = source.data_record('zero_particle_format_control', recheck=True)
    stem = Path(field_workbench['path']).with_suffix('')
    if Path(zero_control['path']).resolve() != Path(str(stem)+'.fly2').resolve():
        raise ValueError('field workbench zero-particle companion differs from its owned record')
    for suffix in ('.lua','.wgem','.ion','.con','.rec'):
        if Path(str(stem)+suffix).exists():
            raise ValueError('field workbench has an undeclared automatic source/Program companion')
    borrowed.extend((field_workbench,zero_control))
    if meta.get('field_representation') == 'split_scalar_world_with_collision_geometry':
        if scalar_field_basis is None:
            raise ValueError('split scalar world tracing requires its explicit OFF/ON scalar selection')
        _protected_source(session, meta['collision_source_reference']['manifest'],
                          required_paths=[row['path'] for row in borrowed if row not in (field_workbench, zero_control)])
        borrowed.extend((source.data_record('background', recheck=True), source.data_record('world_binding', recheck=True)))
    _protected_source(session,source.reference['manifest'],required_paths=[row['path'] for row in borrowed])
    return _execute_tracing_bound_source(session,source=source,model=model,document=document,compiled=compiled,
        geometry=geometry,design=design,stored_bank=stored_bank,frontend=frontend,downstream=downstream,
        field_workbench=field_workbench,borrowed=borrowed,original_clock=original_clock,relative_epoch=relative_epoch,
        particles=particles,propagation=propagation,observations=observations,numerics=numerics,limits=limits,
        allow_asynchronous_io=allow_asynchronous_io,unit_size=unit_size,batch_counts=batch_counts,dispatch_identity=dispatch_identity,initial_dispatch=initial_dispatch,
        recovery_reference=recovery_reference,dispatch_profiles=dispatch_profiles,birth_source_authority=birth_source_authority,hs1_request=hs1_request, rf_ip_hs1_admission=rf_ip_hs1_admission, ip_mr_hs1_admission=ip_mr_hs1_admission, neutral_ip_hs1_admission=neutral_ip_hs1_admission, expected_tracing_applicability=expected_tracing_applicability,
        tracing_identity=tracing_identity, recovery_preparer=recovery_preparer, scalar_field_basis=scalar_field_basis,expected_scalar_basis=expected_scalar_basis, scalar_basis_admission=scalar_basis_admission, neutral_source_resolver=neutral_source_resolver, neutral_field_admission=neutral_field_admission, source_records_protector=source_records_protector, birth_authority_validator=birth_authority_validator, discovery_resolver=discovery_resolver, ip_mr_field_admission=ip_mr_field_admission, ip_mr_field_protection=ip_mr_field_protection)


def build_simion_trace_result(source_rows, collection, *, backend_version, observation_bindings,
                              observation_times_us, constants, detector_instance, contact_attribution=None, contact_detector=None):
    """Materialize the neutral result from explicitly verified SIMION rows."""
    from msplatform.adapters.simion.particle_data import native_result_rows
    from msplatform.results.model import _trace_result_from_recorded_si

    rows = native_result_rows(source_rows, collection, backend_version=backend_version,
        observation_bindings=observation_bindings, observation_times_us=observation_times_us,
        constants=constants, detector_instance=detector_instance, contact_attribution=contact_attribution,
        contact_detector=contact_detector)
    return _trace_result_from_recorded_si(**rows)


def _particle_observation_bindings(plan, geometry):
    definitions = plan['observations'].get('plane_observations', [])
    focus = plan['flight'].get('oa_focus_runtime') is not None
    if plan['flight'].get('tracing_kind') != 'assembly_pulse':
        return {row['observation_id']: dict(component_id=row['source_instance_id'],
                    surface_id=row['observation_id'] if focus else row['surface_id'], electrode_id=None,
                    kind='observation' if focus else 'detector') for row in definitions}

    bindings = {}
    face = geometry.get('detector_active_face', {})
    for row in definitions:
        observation_id = row['observation_id']
        instance = row['source_instance_id']
        if observation_id in bindings:
            raise ValueError('duplicate Assembly particle observation identity')
        if type(row.get('schema_version')) is int and row['schema_version'] == 1 and 'port_id' in row:
            # collection.json retains the actual port in the original definition.
            kind, surface = 'observation', observation_id
        elif (type(row.get('schema_version')) is int and row['schema_version'] == 2 and face
              and (instance, row.get('surface_id')) == (face['instance_id'], face['surface_id'])):
            kind, surface = 'detector', face['surface_id']
        elif (type(row.get('schema_version')) is int and row['schema_version'] == 3
              and isinstance(row.get('surface_id'), str) and row['surface_id']):
            from msplatform.adapters.simion.tracing_program import resolved_passive_plane
            surface = row['surface_id']
            resolved_passive_plane(geometry, instance, surface)
            kind = 'observation'
        else:
            raise ValueError('Assembly particle observation does not bind a provider port, detector face or resolved plane')
        bindings[observation_id] = dict(component_id=instance, surface_id=surface, electrode_id=None, kind=kind)
    return bindings


def _publish_split_particle_data(session, plan, collection, geometry, document, executable_identity, records, *,
                                 recovery=None, contact_attribution=None, contact_detector=None):
    from msplatform.io.manifest_records import file_record
    from msplatform.contracts.particle_physics import CONSTANTS
    from msplatform.results.particle_data import read_particle_data, write_particle_data
    if plan['expected_operation_ids']:
        version = windows_binary_version(session.context.tools.get('simion'))
        binary = file_record(Path(session.context.tools['simion']), 'solver_native_binary')
        if executable_identity != {key: binary[key] for key in ('bytes', 'sha256')}:
            raise ValueError('SIMION version evidence does not match the traced native binary')
    else:
        # Whole-unit recovery authenticates the predecessor manifest and index.
        # An interrupted predecessor may have no completed product/version.
        product = recovery.get('manifest', {}).get('products', {}).get('trajectory', {}) if recovery else {}
        candidate = product.get('metadata', {}).get('backend_version') if product.get('status') == 'complete' else None
        previous = recovery.get('index', {}).get('native_executable_identity') if recovery else None
        if (previous is None or previous != executable_identity or not isinstance(candidate, str)
                or not candidate.strip() or candidate.strip().lower() == 'unavailable'):
            raise ValueError('complete tracing reuse requires authenticated predecessor SIMION version and binary identity')
        version = candidate
    bindings = _particle_observation_bindings(plan, geometry)
    result = build_simion_trace_result({row['particle_id']: row for row in plan['rows']}, collection,
        backend_version=version, observation_bindings=bindings,
        observation_times_us=plan['observations'].get('observation_times_us', []), constants=CONSTANTS,
        detector_instance=plan['flight'].get('detector_instance'), contact_attribution=contact_attribution,
        contact_detector=contact_detector)
    directory = session.result_dir/'particle_data'
    directory.mkdir(parents=True, exist_ok=True)
    names = ('initial_states.parquet', 'terminal_states.parquet', 'events.parquet', 'trajectories.h5', 'execution.json')
    declared = {name: session.declare_file(directory/name, 'required_evidence') for name in names}
    drive_clock = document['drive']['clock']
    scientific_clock = dict(basis='experiment_relative', unit='s', clock_epoch_id=drive_clock['clock_epoch_id'],
                            authority_sha256=drive_clock['authority_sha256'])
    write_particle_data(directory, result, metadata=dict(schema_version=2, initial_state_basis='native_birth_verified',
                        frame_id=geometry['native_frame_id'], clock=scientific_clock, species=plan['species']))
    read_particle_data(directory)
    for name, path in declared.items():
        records['particle_data_'+name.replace('.', '_')] = file_record(session.canonical_path(path), 'required_evidence')
    return result, version


def _publish_tracing_collection(session, publication, records, *, execution_ids=(), rf=False):
    """Publish the collection and its exact, closed native table under one Store owner."""
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.manifest_records import file_record

    metadata = {}
    if execution_ids:
        if rf:
            from msplatform.results.simion_trajectory import (
                RF_NATIVE_FACTS_FORMAT as table_format, RF_NATIVE_FACTS_ROLE as role,
                write_rf_collection_facts as write_facts,
            )
        else:
            from msplatform.io.simion_single_flight_facts import (
                FORMAT as table_format, ROLE as role, write_single_flight_facts as write_facts,
            )
        facts = session.declare_file(session.result_dir/(role+'.parquet'), 'required_evidence')
        publication, records[role] = write_facts(
            facts, publication, execution_ids, recorded_path=session.canonical_path(facts),
        )
        metadata[role+'_format'] = table_format
    output = session.declare_file(session.result_dir/'collection.json', 'required_evidence')
    write_json_atomic(output, publication, allow_nan=False, replace=False)
    records['collection'] = file_record(session.canonical_path(output), 'required_evidence')
    return metadata


def _world_collision_resources():
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.execution.resources import resource_path

    names = ('build_frontend_geometry.lua', 'gem2pa_geometry.lua', 'raw_collision_pa.lua')
    return {**{name: native_resource_path(name) for name in names},
            'native_run_path.lua': resource_path('native_run_path.lua')}


def _world_collision_identity(inputs, executable):
    from msplatform.io.file_identity import canonical_json_sha256
    from msplatform.io.manifest_records import file_record

    required = {'gem', 'grid', 'physical_samples', 'x_mirror', 'labels'}
    if (not required <= set(inputs) or set(inputs) - required - {'placement_mm'}
            or not isinstance(inputs['gem'], str) or not inputs['gem']
            or type(inputs['x_mirror']) is not bool or not inputs['labels']):
        raise ValueError('world collision requires explicit geometry, probes and physical labels')
    paths = dict(_world_collision_resources(), binary=executable)
    resources = {name: {k: row[k] for k in ('bytes', 'sha256')}
                 for name, path in paths.items()
                 for row in (file_record(path, 'solver_native_binary' if name == 'binary' else 'required_evidence'),)}
    return dict(schema_version=1, role='simion_world_collision_carrier',
                geometry_sha256=canonical_json_sha256(inputs), implementations=resources)


def hold_world_collision_carrier(context, store, held, *, inputs, stage, policy, budget,
                                 required_manifest_sha256=None):
    """Hold the exact stopped collision producer and return records plus its reference."""
    from datetime import datetime
    from functools import partial
    from math import prod
    from uuid import uuid4

    from msplatform.applications.native_tracing import _native_reference
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.owner import current_managed_native_store, run_managed_stage
    from msplatform.io.manifest_records import file_record
    from msplatform.io.strict_json import load_json_object
    from msplatform.results.artifacts import open_artifact

    inputs = copy.deepcopy(dict(inputs))
    identity = _world_collision_identity(inputs, context.tools['simion'])
    from msplatform.io.file_identity import canonical_json_sha256

    key = 'world-collision:' + canonical_json_sha256(identity)
    limits = stage['limits']
    parent = current_managed_native_store()
    if parent is None or parent['store'] is not store:
        raise ValueError('world collision requires the existing parent Store')

    def produce():
        nodes = prod(inputs['grid'][name] for name in ('nx', 'ny', 'nz'))
        if (type(budget) is not int or budget < limits['transient_run_directory_bytes']
                or limits['transient_run_directory_bytes'] < 16 * nodes
                or limits['process_tree_working_set_bytes'] < 20 * nodes):
            raise ValueError('world collision capacity is below its declared limits or native payload floor')
        action = file_record(Path(__file__), 'required_evidence')
        ids = ('raster_world_collision', 'build_world_collision')
        result = run_managed_stage(context,
            descriptor=dict(project='instrument_assembly', mode='simion_world_collision_carrier', software=['SIMION']),
            run_id=datetime.now().strftime('%Y%m%d_%H%M%S') + '__sim__simion__collision-' + uuid4().hex[:12],
            payload={'identity': identity}, committed_new_bytes=limits['transient_run_directory_bytes'],
            commitment_inputs=[policy], retention=stage['artifact_retention'], expected_operation_ids=ids,
            operation_dependencies={ids[1]: [ids[0]]},
            action=partial(_execute_world_collision_carrier, inputs=inputs, identity=identity, limits=limits,
                           allow_asynchronous_io=stage.get('runtime', {}).get('simion_allow_asynchronous_io', False)),
            action_record=action, use_short_execution_path=True, completion_api=no_particle_batch_completion_api)
        if result['status'] != 'success' or result['writers_confirmed'] is not True:
            raise ValueError('world collision producer did not finish and stop')
        return open_artifact({'manifest': result['manifest'], 'product_id': 'world_collision_carrier'},
                             expected_kind='geometry_artifact')

    artifact, _ = _native_reference(store, held, key, produce, kind='geometry_artifact',
        required_manifest_sha256=required_manifest_sha256,
        raw_root=context.workspace / 'artifacts', claims=[], calls=[], account=parent['account'])
    if artifact.metadata.get('identity') != identity or artifact.metadata.get('labels') != inputs['labels']:
        raise ValueError('stopped world collision producer differs from the requested geometry and labels')
    records = {name: dict(record, path=str(artifact.data_path(name)))
               for name, record in artifact.data_records.items()}
    closure = load_json_object(Path(records['state_record']['path']))
    mode = closure.get('mode')
    required = {'source_record', 'witness_record', 'state_record', 'definition_record'}
    surfaces = {'surface_record', 'definition_surface_record'}
    if mode not in {'empty', 'present'} or set(records) != (required | surfaces if mode == 'present' else required):
        raise ValueError('world collision publication lacks its physical carrier, definition or paired surfaces')
    for base, companion in (('source_record', 'surface_record'),
                            ('definition_record', 'definition_surface_record')):
        if companion in records and Path(records[base]['path']).with_suffix('.pa-surf') != Path(records[companion]['path']):
            raise ValueError('world collision surface companion is detached from its native role')
    return records, artifact.reference


def _execute_world_collision_carrier(session, *, inputs, identity, limits, allow_asynchronous_io):
    from msplatform.adapters.simion.surface_wire import close_surface_capture
    from msplatform.adapters.simion.tracing_workbench import plan_world_collision_carrier
    from msplatform.io.manifest_records import file_record, freeze_file

    executable = session.context.tools['simion']
    if _world_collision_identity(inputs, executable) != identity:
        raise ValueError('world collision producer inputs changed before execution')
    native = session.input_dir / 'native_sources'
    scratch = session.native_work_directory()

    def owned(path, role='required_evidence'):
        out = session.declare_file(Path(path), role)
        out.parent.mkdir(parents=True, exist_ok=True)
        return out

    frozen = []
    for name, source in _world_collision_resources().items():
        target = owned(native / name)
        row = freeze_file(source, target, retention_role='required_evidence')
        if any(row[key] != identity['implementations'][name][key] for key in ('bytes', 'sha256')):
            raise ValueError('world collision native resource changed while being frozen')
        frozen.append(row)
        session.add_input(name, row)
    plan = plan_world_collision_carrier(gem=inputs['gem'], grid=inputs['grid'],
        physical_samples=inputs['physical_samples'], x_mirror=inputs['x_mirror'],
        run_directory=session.run_dir, native_work_directory=scratch,
        native_path_resource=native / 'native_run_path.lua', retain_definition=True)
    raster, translate = plan.operations
    binary = file_record(executable, 'solver_native_binary')
    if any(binary[key] != identity['implementations']['binary'][key] for key in ('bytes', 'sha256')):
        raise ValueError('world collision SIMION binary changed before launch')
    session.add_input('simion_binary', binary)
    controls = []
    for path, content in plan.materializations.items():
        target = owned(path)
        with target.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(content)
        controls.append(file_record(target))

    carrier, witness, state = map(Path, plan.declared_outputs)
    owned(carrier, 'solver_native_binary')
    owned(witness)
    owned(state)
    raw, wire = map(Path, raster['outputs'][:2])
    raw_surface = Path(raster['optional_surface'])
    surface = owned(translate['optional_surface'], 'solver_native_binary')
    definition = owned(raw, 'solver_native_binary')
    definition_surface = owned(raw_surface, 'solver_native_binary')
    for index, operation in enumerate(plan.operations, 1):
        extra = controls if index == 1 else [file_record(definition, 'solver_native_binary'), file_record(state, 'required_evidence'),
            *([file_record(definition_surface, 'solver_native_binary')] if definition_surface.is_file() else [])]
        argv = tracing_prepare_arguments(operation, native_source_directory=native,
            resource_names=tuple(_world_collision_resources()), executable=executable,
            allow_asynchronous_io=allow_asynchronous_io)
        session.run_process(operation['operation_id'], executable=executable, arguments=argv[1:],
            role=operation['role'], stage=operation['stage'], limits=limits, run_in_native_work=True,
            immutable_input_records=_unique_inputs([binary, *frozen, *extra]))
        require_tracing_workbench_completion((session.log_dir / f'operation_{index:04d}.stdout.log').read_bytes(),
                                              operation)
        if index == 1:
            close_surface_capture(wire, witness)
    from msplatform.io.strict_json import load_json_object
    mode = load_json_object(state).get('mode')
    if mode not in {'empty', 'present'} or any(path.is_file() != (mode == 'present')
                                              for path in (definition_surface, surface)):
        raise ValueError('world collision native surface closure differs')
    files = dict(source_record=carrier, witness_record=witness, state_record=state, definition_record=definition)
    if mode == 'present':
        files.update(surface_record=surface, definition_surface_record=definition_surface)
    records = {name: file_record(session.canonical_path(path),
        'solver_native_binary' if name not in {'witness_record', 'state_record'} else 'required_evidence')
        for name, path in files.items()}
    return dict(status='success', summary={'refine_calls': 0}, output_paths=list(map(str, files.values())),
        required_output_paths=list(map(str, files.values())), retention_preserve_paths=[],
        manifest_extra_fields={'products': {'world_collision_carrier': dict(schema_version=1,
            kind='geometry_artifact', status='complete', metadata=dict(identity=identity, labels=inputs['labels']),
            data=records)}})


def assembly_collision_carrier_identity(compiled, workpoints, *, executable):
    """Identity of the detached native collision files, not a flight or a voltage waveform."""
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.io.manifest_records import file_record

    def content(record):
        return {key: record[key] for key in ('sha256', 'bytes')}

    roles = ('background', 'oa', 'tof')
    if set(compiled) != set(roles) or set(workpoints) != set(roles):
        raise ValueError('collision carriers require the three bound Assembly domains')
    sources = {}
    for role in roles:
        item = workpoints[role]
        off = item['points']['off']
        sources[role] = dict(geometry=content(item['compiled_record']),
            off=content(off['record']), surface=content(off['native_surface_record'])
            if 'native_surface_record' in off else None,
            witness=content(item['witness']), surface_state=content(item['surface_state']),
            definition=content(item['raw_definition']))
    return dict(schema_version=1, role='simion_assembly_collision_carriers', sources=sources,
        projection_mask=content(workpoints['background']['projection_mask']),
        executable=content(file_record(executable, 'solver_native_binary')),
        exporter=content(file_record(native_resource_path('export_detached_standalone_pa.lua'), 'required_evidence')))


def execute_assembly_collision_carriers(session, *, compiled, workpoints, identity, limits, allow_asynchronous_io):
    """Export the three detached carriers once, in their own managed native stage."""
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.adapters.simion.tracing_workbench import plan_assembly_pulse_collision_carriers
    from msplatform.io.manifest_records import file_record, freeze_file, verify_record
    from msplatform.io.simion_projected_nodes import read_projected_nodes, write_projected_nodes_wire

    roles = ('background', 'oa', 'tof')
    executable = session.context.tools['simion']
    if assembly_collision_carrier_identity(compiled, workpoints, executable=executable) != identity:
        raise ValueError('collision carrier identity changed before export')
    off = {role: row['points']['off']['record'] for role, row in workpoints.items()}
    plan = plan_assembly_pulse_collision_carriers(background_geometry=compiled['background'],
        source_records=off, source_report_binding=off,
        source_report_records={role: row['report'] for role, row in workpoints.items()},
        projection_mask_record=workpoints['background']['projection_mask'], run_directory=session.run_dir)
    native_dir = session.input_dir/'native_sources'
    exporter = 'export_detached_standalone_pa.lua'
    script = session.declare_file(native_dir/exporter, 'required_evidence')
    script.parent.mkdir(parents=True, exist_ok=True)
    frozen_script = freeze_file(native_resource_path(exporter), script, retention_role='required_evidence')
    script_record = file_record(session.canonical_path(script), 'required_evidence')
    if frozen_script['sha256'] != identity['exporter']['sha256']:
        raise ValueError('collision exporter changed while being frozen')
    session.add_input('collision_exporter', script_record)
    materials = []
    for path, content in plan.materializations.items():
        target = session.declare_file(Path(path), 'required_evidence')
        with target.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(content)
        record = file_record(session.canonical_path(target), 'required_evidence')
        session.add_input('collision_projection_control', record)
        materials.append(record)
    records, outputs = {}, []
    for role, operation in zip(roles, plan.operations, strict=True):
        output = session.declare_file(Path(operation['outputs'][0]), 'solver_native_binary')
        surface = session.declare_file(Path(operation['optional_surface']), 'solver_native_binary')
        output.parent.mkdir(parents=True, exist_ok=True)
        source = workpoints[role]['points']['off']
        inputs = [*operation['immutable_input_records'], script_record, *materials]
        if 'native_surface_record' in source:
            inputs.append(source['native_surface_record'])
        if role == 'background':
            mask = workpoints[role]['projection_mask']
            wire = session.native_work_directory() / 'background_projection_mask.csv'
            verify_record('background collision projection mask', mask)
            write_projected_nodes_wire(wire, read_projected_nodes(Path(mask['path'])))
            verify_record('background collision projection mask', mask)
            operation = dict(operation, arguments=list(operation['arguments']))
            operation['arguments'][operation['projection_mask_argument_index']] = str(wire)
            inputs.append(file_record(wire, 'required_evidence'))
        name = operation['operation_id']
        argv = tracing_prepare_arguments(operation, native_source_directory=native_dir,
            resource_names=(exporter,), executable=executable, allow_asynchronous_io=allow_asynchronous_io)
        session.run_process(name, executable=executable, arguments=argv[1:], role='SIMION',
            stage=operation['stage'], limits=limits, immutable_input_records=_unique_inputs(inputs),
            **({'run_in_native_work': True} if role == 'background' else {}))
        ordinal = session.expected_operation_ids.index(name) + 1
        require_tracing_workbench_completion((session.log_dir/f'operation_{ordinal:04d}.stdout.log').read_bytes(), operation)
        if surface.exists() != ('native_surface_record' in source):
            raise ValueError(f'{role} detached collision surface closure differs')
        records[role] = file_record(session.canonical_path(output), 'solver_native_binary')
        outputs.append(str(output))
        if surface.exists():
            records[role + '_surface'] = file_record(session.canonical_path(surface), 'solver_native_binary')
            outputs.append(str(surface))
    metadata = dict(identity=identity, first_projected_extra=plan.operations[0]['first_projected_extra'])
    return dict(status='success', summary=dict(collision_carriers=list(roles), refine_calls=0),
        output_paths=outputs, required_output_paths=outputs, retention_preserve_paths=[],
        manifest_extra_fields=dict(products=dict(collision_carriers=dict(schema_version=1,
            kind='geometry_artifact', status='complete', metadata=metadata, data=records))))


def execute_assembly_pulse(session, *, plan, compiled, geometry, workpoints, carriers, drive, physical_sha,
                           limits, allow_asynchronous_io, dispatch_profiles=(), initial_dispatch=None, recovery=None):
    """Cold-open each workbench against the same protected physical carriers."""
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.adapters.simion.tracing_units import tracing_index_rows, record_tracing_unit_exit
    from msplatform.applications.tracing_recovery import tracing_applicability
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.adapters.simion.rf_tracing_program import render_assembly_pulse_controls
    from msplatform.adapters.simion.tracing_workbench import plan_assembly_pulse_tracing_workbench
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.resources import resource_path
    from msplatform.io.manifest_records import file_record, verify_record

    from msplatform.adapters.simion.lua_serialization import bind_native_wire_paths
    from msplatform.adapters.simion.surface_wire import write_private_surface_wire

    roles = ('background', 'oa', 'tof')
    executable = session.context.tools['simion']
    binary = file_record(executable, 'solver_native_binary')
    records = {}
    def freeze(name, path, *, source=None, text=None, role='required_evidence'):
        path = session.declare_file(path, role)
        path.parent.mkdir(parents=True, exist_ok=True)
        if source is not None:
            record = freeze_file(source, path, retention_role=role)
            record.pop('source_path', None)
        else:
            with path.open('x', encoding='utf-8', newline='\n') as stream:
                stream.write(text)
            record = file_record(session.canonical_path(path), role)
        session.add_input(name, record)
        records[name] = record
        return record

    resource_names = ('build_tracing_iob.lua', 'iob_core.lua',
        'rf_tracing.lua', 'pulse_timing_hook.lua', 'voltage_waveforms.lua', 'scalar_field_adapter.lua',
        'split_scalar_field.lua', 'native_terminal_recording.lua')
    native_dir = session.input_dir/'native_sources'
    frozen = {name: freeze('resource_' + name, native_dir/name, source=native_resource_path(name)) for name in resource_names}
    plan_source = Path(simion_tracing_plan.__file__).resolve(strict=True)
    frozen_plan_source = freeze('tracing_plan_source', native_dir / plan_source.name, source=plan_source)
    native_path = native_dir/'native_run_path.lua'
    freeze('resource_native_run_path.lua', native_path, source=resource_path(native_path.name))
    solved_records = [record for row in workpoints.values() for point in row['points'].values() for record in point.values()]
    borrowed = [row[key] for row in workpoints.values() for key in ('witness', 'surface_state', 'compiled_record')]
    original_plan_source = file_record(plan_source, 'required_evidence')
    if any(original_plan_source[key] != frozen_plan_source[key] for key in ('bytes', 'sha256')):
        raise ValueError('Assembly pulse tracing plan source copy differs')
    borrowed.extend((original_plan_source, *plan['source_provenance']['clock_records'].values()))
    def materialize(stage, prefix, *, surface_wires=None):
        return {Path(path): freeze(prefix + str(index), Path(path),
                                  text=bind_native_wire_paths(text, surface_wires) if surface_wires else text)
                for index, (path, text) in enumerate(stage.materializations.items(), 1)}

    def dispatch(operation, inputs, *, restored_controls=()):
        name = operation['operation_id']
        argv = tracing_prepare_arguments(operation, native_source_directory=native_dir,
            resource_names=resource_names, executable=executable, allow_asynchronous_io=allow_asynchronous_io)
        restored_paths = {record['path'] for record in restored_controls}
        immutable = _unique_inputs([record for record in (*inputs, *records.values())
                                    if record['path'] not in restored_paths])
        for record in restored_controls:
            verify_record('tracing companion before IOB save', record)
        failure = None
        try:
            session.run_process(name, executable=executable, arguments=argv[1:], role='SIMION', stage=operation['stage'],
                                limits=limits, immutable_input_records=immutable)
        except BaseException as error:
            failure = error
        for record in restored_controls:
            try:
                verify_record('tracing companion restored after IOB save', record)
            except (AssertionError, OSError) as error:
                if failure is None:
                    raise
                failure.add_note(str(error))
        if failure is not None:
            raise failure
        ordinal = session.expected_operation_ids.index(name) + 1
        path = session.log_dir/f'operation_{ordinal:04d}.stdout.log'
        require_tracing_workbench_completion(path.read_bytes(), operation)
        return file_record(session.canonical_path(path), 'required_evidence')

    instances, probe_specs, bindings = [], [], []
    for slot, role in enumerate(roles, 1):
        rendered = compiled[role]['rendered']
        origin, pitch, dimensions = rendered['domain']['minimum_mm'], rendered['pitch_mm'], rendered['dimensions']
        bounds = rendered.get('active_window', rendered['domain'])
        box = [list(pair) for pair in zip(bounds['minimum_mm'], bounds['maximum_mm'], strict=True)]
        grid = dict(zip(('nx', 'ny', 'nz', 'dx_mm', 'dy_mm', 'dz_mm'), [*dimensions, *pitch], strict=True))
        placement = dict(zip(('x_mm', 'y_mm', 'z_mm'), origin, strict=True), az_deg=0, el_deg=0, rt_deg=0, scale=1)
        spec = workpoints[role]
        if role == 'background':
            cleared = carriers.metadata['first_projected_extra']
            node = [cleared[axis + '_gu'] for axis in 'xyz']
            samples = [dict(gu=node, metal=False, potential_v=spec['off_voltages'][cleared['actual_native_id']])]
            # find_at selects the open PA interior. The outer-face condition is
            # validated on the solved field separately from occupancy.
            probes = [([a + offset*d for a, d in zip(origin, pitch, strict=True)], False)
                      for offset in (0.5, 1)]
        else:
            samples = [dict(gu=[(a + b)//2 for a, b in zip(sheet['gu_start'], sheet['gu_end'], strict=True)],
                            metal=True, potential_v=spec['off_voltages'][sheet['native_id']])
                       for sheet in rendered['ideal_surface_projection']]
            point = [a + step*i for a, step, i in zip(origin, pitch, samples[0]['gu'], strict=True)]
            # The sheet is an electrode node with a prescribed voltage. A
            # zero-thickness sheet does not occupy a continuous collision cell.
            before_sheet = [*point[:2], point[2] - 0.5*pitch[2]]
            probes = [(point, False), (before_sheet, False)]
        instances.append(dict(role=role, grid=grid, placement=placement, active_box_mm=box,
            witness_record=spec['witness'], state_record=spec['surface_state'], physical_samples=samples))
        for scope, (point, metal) in zip(('raw_domain', 'disjoint_interior'), probes, strict=True):
            probe_specs.append(dict(label=role + '_' + scope, scope=scope, point_mm=point,
                                    expected_instance=slot, expected_electrode=metal))
        outer = {'outer_boundary': 'native_zero_neumann'} if role == 'background' else {}
        bindings.append(dict(name=role, instance_index=slot, active_box_mm=box,
            **{name: dict(mode='native_static_pa', scalar_pa=point['record']['path'], symmetry='none',
                          origin_mm=origin, pitch_mm=pitch, dimensions=dimensions, **outer)
               for name, point in spec['points'].items()}))

    binding = dict(physical_source_sha256=physical_sha, clock_epoch_id=drive['clock']['clock_epoch_id'], roles=bindings)
    native_sources = {name: Path(frozen[name]['path']).read_text(encoding='utf-8-sig') for name in resource_names}
    from msplatform.adapters.simion.terminal_recording import append_terminal_recorder

    def render(subset):
        program, metadata = render_assembly_pulse_controls(subset, binding=binding, drive=drive,
            geometry=geometry, native_sources=native_sources)
        metadata['field_selection_pulse'] = subset['flight']['pulse']
        metadata['terminal_evidence'] = dict(schema_version=1, native_run=session.run_id)
        return append_terminal_recorder(program, recorder_source=native_sources['native_terminal_recording.lua'],
                                        native_run=session.run_id), metadata

    program, build_metadata = render(plan)
    records.update(bind_assembly_pulse_evidence(session, plan, build_metadata))
    if plan['observations'].get('assembly_pulse_pilot') is not None:
        from msplatform.analysis import pulse_selection
        from msplatform.execution.recorded_file_removal import write_json_atomic
        selector_source = Path(pulse_selection.__file__).resolve(strict=True)
        freeze('pulse_selection_source', native_dir / selector_source.name, source=selector_source)
        pilot = session.declare_file(session.input_dir / 'pulse_pilot.json', 'required_evidence')
        write_json_atomic(pilot, dict(observations=plan['observations'], effective_pulse=plan['flight']['pulse'],
                                     original_pulse=drive['pulse'], capture=geometry['pulse_capture'],
                                     physical_identity=plan['pulse_physical_identity']))
        records['pulse_pilot'] = file_record(session.canonical_path(pilot), 'required_evidence')
        session.add_input('pulse_pilot', records['pulse_pilot'])
    if 'pulse_selection_use' in plan:
        from msplatform.execution.recorded_file_removal import write_json_atomic
        decision = session.declare_file(session.input_dir / 'pulse_selection_use.json', 'required_evidence')
        write_json_atomic(decision, plan['pulse_selection_use'])
        records['pulse_selection_use'] = file_record(session.canonical_path(decision), 'required_evidence')
        session.add_input('pulse_selection_use', records['pulse_selection_use'])
    for row in instances:
        role = row['role']
        row['source_record'] = carriers.data_record(role)
        borrowed.append(row['source_record'])
        if role + '_surface' in carriers.data_records:
            row['surface_record'] = carriers.data_record(role + '_surface')
            borrowed.append(row['surface_record'])
    surface_wires = {
        row['witness']['path']: write_private_surface_wire(session, row['witness'], name=role + '_surface.csv')
        for role, row in workpoints.items()
    }
    borrowed.extend(file_record(path, 'required_evidence') for path in surface_wires.values())

    def prepare(root, unit_program, source_rows, operation_ids, suffix=''):
        workbench = plan_assembly_pulse_tracing_workbench(instances=instances,
            geometry_identity=workpoints['background']['compiled_record'], source_identity=records['source_provenance'],
            cold_probes=probe_specs, run_directory=root, program=unit_program,
            native_source_rows=source_rows, native_path_resource=native_path,
            native_carrier_paths=native_carrier_paths)
        controls = materialize(workbench, 'tracing_control_' + suffix, surface_wires=surface_wires)
        iob = Path(workbench.declared_outputs[0])
        restored_by_save = [controls[iob.with_suffix(ext)] for ext in ('.lua', '.fly2')]
        for index, copy_row in enumerate(workbench.input_copies, 1):
            original = copy_row['source_record']
            verify_record('assembly tracing structural seed', original)
            copied = freeze('seed_' + suffix + str(index), Path(copy_row['destination']), source=Path(original['path']))
            if any(copied[key] != original[key] for key in ('bytes', 'sha256')):
                raise ValueError('assembly tracing structural seed changed during freezing')
        for path in workbench.declared_outputs:
            session.declare_file(Path(path), 'solver_native_binary')
        for index, (name, operation) in enumerate(zip(operation_ids, workbench.operations, strict=True)):
            records[name] = dispatch(dict(operation, operation_id=name), borrowed,
                restored_controls=restored_by_save if index == 0 else ())
            if index == 0:
                iob_record = file_record(session.canonical_path(iob), 'solver_native_binary')
                verify_record('saved Assembly tracing IOB', iob_record)
                borrowed.append(iob_record)
        return iob

    # SIMION serializes same-volume PA paths relative to its IOB. Give the
    # already-owned producer one sibling execution view so cold loading never
    # has to traverse the long persistent Store layout.
    from msplatform.execution.run_paths import create_execution_alias, remove_execution_alias

    carrier_files = [Path(row[field]['path']) for row in instances
                     for field in ('source_record', 'surface_record') if field in row]
    carrier_parent = carrier_files[0].parent
    if any(path.parent != carrier_parent for path in carrier_files):
        raise ValueError('SIMION collision carriers must share their managed producer directory')
    if session.run_dir.parent != session.context.execution_root:
        raise ValueError('SIMION collision workbench requires a managed short execution view')
    carrier_alias = Path(create_execution_alias(session.context, carrier_parent,
        expected_relative_paths=tuple(path.name for path in carrier_files))['execution_alias'])
    native_carrier_paths = {row['role']: carrier_alias / Path(row['source_record']['path']).name
                            for row in instances}
    error = None
    partition, indexed = [], {}
    unit_index = None
    if plan['unit_size'] is not None and 'assembly_recovery_identity' in plan:
        unit_index = session.declare_file(session.log_dir / 'tracing_units.json', 'required_evidence')
        initial_units = plan['units'][:1] if initial_dispatch is not None else plan['units']
        indexed.update((row['key'], row) for row in tracing_index_rows(initial_units))
    previous_units = {row['key']: row for row in recovery['index']['units'] if row['complete']} if recovery else {}

    def write_batch_index():
        if unit_index is None:
            return
        # These originals were declared as inputs. Per-batch process/stdout
        # records have their own role in the same manifest, not this closure.
        closure = [records[key] for key in ('tracing_protocol', 'source_provenance')]
        write_json_atomic(unit_index, dict(schema_version=2, role='simion_tracing_units',
            applicability_sha256=tracing_applicability(plan),
            native_executable_identity={key: binary[key] for key in ('bytes', 'sha256')},
            immutable_inputs=closure, units=list(indexed.values())))

    def record_batch_exits(failure=None):
        if unit_index is None:
            return
        for unit, _, _ in partition:
            row = indexed[unit['key']]
            if row['complete'] or 'process_record' not in row:
                continue
            try:
                if record_tracing_unit_exit(row, plan, unit, collect=collect_tracing_logs):
                    records['native_stdout__' + unit['key']] = row['stdout_record']
            except BaseException as exc:
                if failure is None:
                    raise
                failure.add_note(f'Completed Assembly batch evidence rejected: {exc!r}')
        if failure is None and not all(row['complete'] for row in indexed.values()):
            raise ValueError('Assembly tracing lacks verified completion for every original batch')
        write_batch_index()
        records['tracing_units'] = file_record(session.canonical_path(unit_index), 'required_evidence')

    try:
        # SIMION Fly does not use Refine-only fractional surface offsets.
        contacts = {slot: (row, workpoints[row['role']]['raw_definition'], compiled[row['role']]['rendered'])
                    for slot, row in enumerate(instances, 1)}
        for slot, (_, definition, _) in contacts.items():
            session.add_input(f'collision_definition_{slot}', definition)
            borrowed.append(definition)
        measured = None
        write_batch_index()
        if plan['unit_size'] is None:
            iob = prepare(session.run_dir, program, plan['native_source_rows'], plan['expected_operation_ids'][:2])
        else:
            iob = None
            def prepare_unit(unit):
                key = unit['key']
                if unit['action'] == 'reuse':
                    saved = previous_units[key]
                    row = indexed[key]
                    stdout = freeze('native_stdout__' + key, session.input_dir/'reused'/key/'stdout.log',
                                    source=Path(saved['stdout_record']['path']))
                    process = freeze('resource_reused_process__' + key, session.input_dir/'reused'/key/'process.json',
                                     source=Path(saved['process_record']['path']))
                    row.update(complete=True, build_metadata=saved['build_metadata'], stdout_record=stdout, process_record=process)
                    return unit, None, saved['build_metadata']
                low, high = unit['source_row_range']
                subset = dict(plan, rows=plan['rows'][low-1:high], native_source_rows=plan['native_source_rows'][low-1:high])
                unit_program, metadata = render(subset)
                unit_iob = prepare(session.run_dir / key, unit_program, subset['native_source_rows'],
                                   unit['operation_ids'][:2], suffix=key+'_')
                if key in indexed:
                    ordinal = session.expected_operation_ids.index(unit['operation_ids'][2]) + 1
                    paths = {kind + '_record': dict(path=str(session.canonical_path(session.log_dir / f'operation_{ordinal:04d}.{suffix}')))
                             for kind, suffix in (('stdout', 'stdout.log'), ('process', 'process.json'))}
                    indexed[key].update(build_metadata=metadata, **paths)
                return unit, unit_iob, metadata

            if initial_dispatch is not None:
                first_partition = prepare_unit(plan['units'][0])
                first, first_iob, _ = first_partition
                args = tracing_fly_arguments(session.context.tools['simion'], first_iob,
                    allow_asynchronous_io=allow_asynchronous_io)
                spec = dict(operation_id=first['operation_ids'][2], executable=session.context.tools['simion'],
                    arguments=args[1:], scheduler_batch=first['scheduler_batch'])
                partition.append(first_partition)
                measured = observe_first_fly(session, plan, initial_dispatch, spec,
                    _unique_inputs([*borrowed, *solved_records, *records.values()]))
                if unit_index is not None:
                    indexed.update((row['key'], row) for row in tracing_index_rows(plan['units'][1:]))
                    write_batch_index()
            partition.extend(prepare_unit(unit) for unit in plan['units'][len(partition):])
        return fly_assembly_pulse(session, plan=plan, geometry=geometry, drive=drive, physical_sha=physical_sha,
            iob=iob, binary=binary, build_metadata=build_metadata, records=records,
            immutable_inputs=(*borrowed, *solved_records), limits=limits, allow_asynchronous_io=allow_asynchronous_io,
            collision_sources=contacts, field_workpoints=workpoints, partition=partition,
            dispatch_profiles=dispatch_profiles, measured_dispatch=measured,
            record_batch_exits=record_batch_exits)
    except BaseException as failure:
        error = failure
        if session.writers_stopped:
            try:
                record_batch_exits(failure)
            except Exception as exc:
                failure.add_note(f'Assembly batch recovery index could not be sealed: {exc!r}')
        raise
    finally:
        if session.writers_stopped:
            try:
                remove_execution_alias(session.context, carrier_alias, carrier_parent)
            except Exception as cleanup_failure:
                if error is None:
                    raise
                error.add_note(f'SIMION carrier execution alias cleanup failed: {cleanup_failure!r}')


def bind_assembly_pulse_evidence(session, plan, build_metadata):
    """Bind the actual birth projection and recorder protocol before the workbench runs."""
    from msplatform.io.manifest_records import file_record

    records = {}
    for name, value in (('tracing_protocol', build_metadata), ('source_provenance', plan['source_provenance'])):
        path = session.declare_file(session.input_dir / (name + '.json'), 'required_evidence')
        with path.open('x', encoding='utf-8', newline='\n') as stream:
            stream.write(json.dumps(value, indent=2, allow_nan=False) + '\n')
        records[name] = file_record(session.canonical_path(path), 'required_evidence')
    session.add_inputs(records.items())
    return records


def fly_assembly_pulse(session, *, plan, geometry, drive, physical_sha, iob, binary, build_metadata,
                       records, immutable_inputs, limits, allow_asynchronous_io, collision_sources=None, contact_detector=None,
                       field_workpoints=None, partition=(), dispatch_profiles=(), measured_dispatch=None, record_batch_exits=None):
    """Fly the cold-verified workbench and publish the existing typed trace product."""
    from contextlib import ExitStack
    from msplatform.adapters.simion.collision_pa import contact_member
    from msplatform.io.manifest_records import guarded_input_records
    from msplatform.io.manifest_records import file_record

    executable = session.context.tools['simion']
    rows = {row['particle_id']: row for row in plan['rows']}
    immutable = _unique_inputs([*immutable_inputs, *records.values()])
    native_calls = len(session.expected_operation_ids)
    native_fast_adjust = build_metadata.get('native_fast_adjust') is True
    if partition:
        from msplatform.execution.recorded_file_removal import write_json_atomic

        specs, batches = [], []
        for unit, unit_iob, metadata in partition:
            if unit_iob is not None:
                args = tracing_fly_arguments(executable, unit_iob, allow_asynchronous_io=allow_asynchronous_io,
                                             native_fast_adjust=native_fast_adjust)
                specs.append(dict(operation_id=unit['operation_ids'][2], executable=executable,
                                  arguments=args[1:], scheduler_batch=unit['scheduler_batch']))
            batches.append(dict(expected_particle_ids=unit['expected_particle_ids'],
                                source_row_range=unit['source_row_range'], build_metadata=metadata))
        pending = specs[1:] if measured_dispatch is not None else specs
        if pending:
            if measured_dispatch is None:
                identity = assembly_fly_applicability(plan, physical_sha)
                dispatch, observed_id = _fixed_fly_dispatch(plan, identity, dispatch_profiles,
                    [unit for unit, unit_iob, _ in partition if unit_iob is not None])
            else:
                dispatch, observed_id = measured_dispatch, None
            index = session.declare_file(session.input_dir/'tracing_dispatch.json', 'required_evidence')
            write_json_atomic(index, dict(dispatch=dispatch, batches=batches), replace=False)
            records['tracing_dispatch'] = file_record(session.canonical_path(index), 'required_evidence')
            session.add_input('tracing_dispatch', records['tracing_dispatch'])
            receipt = session.run_process_group(pending, dispatch_plan=dispatch, group_id='tracing_fly', role='SIMION',
                stage='flight', observed_operation_id=observed_id, immutable_input_records=[*immutable, records['tracing_dispatch']])
            observations = receipt['observations']
            native_calls += len(receipt.get('attempts', observations)) - len(pending)
            release = receipt.get('host_release') or {}
            if (set(observations) != {spec['operation_id'] for spec in pending}
                    or receipt.get('not_started') or release.get('inherited') is not False or not release.get('token')
                    or release.get('error') is not None or release.get('result') != dict(status='released', token=release['token'])
                    or any(row.get('exit_code') != 0 or row.get('resource_budget_exceeded') is True
                        or any(type(row.get(key)) is not int or row[key] <= 0
                               for key in ('root_process_id', 'root_process_started_at_utc_ticks'))
                        for row in observations.values())):
                raise ValueError('Assembly tracing units lack successful native completion and owner release')
        if record_batch_exits is not None:
            record_batch_exits()
        log_roles = [(unit['operation_ids'][2], 'native_stdout__' + unit['key']) for unit, _, _ in partition]
    else:
        args = tracing_fly_arguments(executable, iob, allow_asynchronous_io=allow_asynchronous_io,
                                     native_fast_adjust=native_fast_adjust)
        session.run_process('fly', executable=executable, arguments=args[1:], role='SIMION', stage='fly', limits=limits,
                            immutable_input_records=immutable)
        log_roles = [('fly', 'native_stdout')]
        batches = [dict(expected_particle_ids=list(rows), source_row_range=[1, len(rows)], build_metadata=build_metadata)]
    logs = []
    for operation, role in log_roles:
        if role not in records:
            ordinal = session.expected_operation_ids.index(operation) + 1
            stdout = session.log_dir/f'operation_{ordinal:04d}.stdout.log'
            records[role] = file_record(session.canonical_path(stdout), 'required_evidence')
        logs.append(Path(records[role]['path']))
    collection = collect_tracing_logs(logs, source_rows=rows, source_provenance=plan['source_provenance'],
        flight=plan['flight'], batches=batches)
    if partition:
        from collections import Counter

        # The native cap applies per process; never accept extra evidence solely
        # because the same cohort was sliced into more than one Fly.
        counts = Counter(row['observation_id'] for row in [
            *(collection.get('plane_observations') or {}).get('rows', []),
            *collection['uncommitted_observations']['planes']])
        if any(counts[spec['observation_id']] > spec['max_records']
               for spec in plan['observations']['plane_observations']):
            raise ValueError('Assembly tracing exceeds the original cohort plane observation cap')
    executable_identity = {key: binary[key] for key in ('bytes', 'sha256')}
    sources = collision_sources or {}
    verified_slots = set()
    with ExitStack() as guards:
        def attribute_contact(final):
            slot = final['instance']
            if slot not in sources:
                return None
            if slot not in verified_slots:
                instance, definition, _ = sources[slot]
                guards.enter_context(guarded_input_records((instance['source_record'], definition)))
                verified_slots.add(slot)
            return contact_member(sources, final)

        result, version = _publish_split_particle_data(session, plan, collection, geometry, {'drive': drive},
            executable_identity, records, contact_attribution=attribute_contact, contact_detector=contact_detector)
    field_selection = {}
    if field_workpoints is not None:
        slot_roles = build_metadata['native_instance_observations']['slot_roles']
        transitions = collection['assembly_observations'].pop('field_selection_witness')
        field_selection['assembly_field_selection'] = dict(
            status='observed' if transitions else 'not_observed',
            frame_id=geometry['native_frame_id'], clock=drive['clock'], pulse=build_metadata['field_selection_pulse'],
            slots=[dict(instance=index, role=role, workpoints={phase: row['record']
                for phase, row in field_workpoints[role]['points'].items()})
                for index, role in enumerate(slot_roles, 1)], transitions=transitions)
    collection.pop('mr_stripe_phase', None)
    collection.pop('mr_phase_origin', None)  # The canonical event is in events.parquet; the native bracket is in stdout.
    collection_metadata = _publish_tracing_collection(session, collection, records, execution_ids=list(rows), rf=True)
    if plan['observations'].get('assembly_pulse_pilot') is not None:
        from msplatform.execution.recorded_file_removal import write_json_atomic
        from msplatform.results.simion_trajectory import RF_NATIVE_FACTS_ROLE
        decision = _select_assembly_pulse_pilot(plan, geometry, collection, records)
        decision['native_facts'] = records[RF_NATIVE_FACTS_ROLE]
        decision['selector_source'] = records['pulse_selection_source']
        output = session.declare_file(session.result_dir / 'pulse_selection.json', 'required_evidence')
        write_json_atomic(output, decision)
        records['pulse_selection'] = file_record(session.canonical_path(output), 'required_evidence')
    data = {key: record for key, record in records.items() if not key.startswith(('resource_', 'tracing_control_', 'seed_'))}
    paths = [record['path'] for record in data.values()]
    metadata = dict(particle_tracer='simion', tracing_kind='assembly_pulse', execution_count=len(rows),
        frame_id=geometry['native_frame_id'], clock=drive['clock'], physical_source_sha256=physical_sha,
        native_calls=native_calls, refine_calls=0, field_recomputed=False,
        particle_data_schema_version=2, particle_data_integrity=result.data_integrity,
        backend_version=version, backend_version_evidence='producer_verified', scientific_qualification='not_granted',
        **collection_metadata, **field_selection)
    return dict(status='success', summary=metadata, output_paths=paths, required_output_paths=paths,
        retention_preserve_paths=[], manifest_extra_fields={'products': {'trajectory': dict(schema_version=2,
            kind='trajectory_result', status='complete', metadata=metadata, data=data)}})


def _select_assembly_pulse_pilot(plan, geometry, collection, records):
    from msplatform.analysis.pulse_selection import select_discovery_pulse
    from msplatform.contracts.rigid_transform import FramedPosition, FramedVector, RigidTransform
    from msplatform.contracts.particle_state import binary64_serialization_close

    if (plan['flight']['pulse'] != {'mode': 'held_off'} or not collection.get('native_complete')
            or not collection.get('observation_complete')):
        raise ValueError('Assembly pulse selection requires a complete held-OFF original-cohort Fly')
    capture = geometry['pulse_capture']
    inverse = RigidTransform.from_contract(capture['local_to_assembly']).inverse()
    bounds = {}
    for axis in 'xyz':
        low, high = (capture['bounds'][axis + suffix] for suffix in ('_min', '_max'))
        if not low < high:
            raise ValueError('OA first-gap capture bounds are not ordered')
        bounds[axis] = dict(minimum_mm=low, maximum_mm=high, center_mm=(low+high)/2, full_width_mm=high-low)
    snapshots = []
    for row in collection['native_shared_states']:
        local = inverse.transform_position(FramedPosition(geometry['native_frame_id'],
                                                         tuple(row[a+'_mm'] for a in 'xyz')))
        candidates = [t for t in plan['observations']['observation_times_us']
                      if binary64_serialization_close(row['instrument_time_us'], t)]
        if row['reason'] not in {'accepted_native_endpoint', 'actual_birth'} or len(candidates) != 1:
            raise ValueError('held-OFF pulse scoring cannot consume interpolation or an undeclared endpoint')
        velocity = inverse.transform_vector(FramedVector(geometry['native_frame_id'],
                                                          tuple(row['v'+a+'_mm_per_us'] for a in 'xyz')))
        snapshots.append(dict(row, candidate_time_us=candidates[0],
                              **dict(zip((a+'_mm' for a in 'xyz'), local.coordinates_mm, strict=True)),
                              **dict(zip(('v'+a+'_mm_per_us' for a in 'xyz'), velocity.components, strict=True))))
    return select_discovery_pulse(
        births_us={row['particle_id']: row['instrument_time_us'] for row in collection['canonical_events']
                   if row['event'] == 'source_release'},
        terminal_times_us={row['particle_id']: row['instrument_time_us'] for row in collection['native_terminals']},
        snapshots=snapshots, candidate_times_us=plan['observations']['observation_times_us'],
        pulse_width_us=plan['observations']['assembly_pulse_pilot']['width_us'], capture_bounds=bounds, frame_id=inverse.to_frame_id,
        input_records=dict(collection=records['collection'], request=records['pulse_pilot'], frontend_geometry=records['pulse_pilot']))


def resolve_assembly_pulse_selection(pilot, *, plan, geometry):
    """Read the sealed typed pilot and rederive the exact previously published decision."""
    from msplatform.analysis import pulse_selection
    from msplatform.contracts.pulse import field_reference_drive, validate_pulse_timing
    from msplatform.io.manifest_records import file_record
    from msplatform.io.strict_json import load_json_object
    from msplatform.results.simion_trajectory import RF_NATIVE_FACTS_ROLE, read_rf_collection_facts

    producer = pilot.producer
    expected = plan['pulse_physical_identity']
    if (pilot.reference['product_id'] != 'trajectory' or pilot.product_schema_version != 2
            or producer.get('project') != 'instrument_assembly' or producer.get('mode') != 'assembly_pulse_tracing'
            or producer.get('status') != 'success' or pilot.metadata.get('tracing_kind') != 'assembly_pulse'
            or pilot.metadata.get('particle_tracer') != 'simion'
            or pilot.metadata.get('physical_source_sha256') != expected['physical_sha256']):
        raise ValueError('pulse selection requires the same physical Assembly pilot')
    wire = load_json_object(pilot.data_path('pulse_pilot'))
    if (wire.get('effective_pulse') != {'mode': 'held_off'} or wire.get('physical_identity') != expected
            or wire.get('capture') != geometry['pulse_capture']):
        raise ValueError('held-OFF pilot mother, clock, field manifests or capture geometry differs')
    observations = wire['observations']
    control = observations['assembly_pulse_pilot']
    field_reference_drive({'pulse': dict(mode='discover', **control)})
    if observations['plane_observations'] != [] or observations['observation_times_us'] != control['candidate_times_us']:
        raise ValueError('held-OFF pilot candidate observation contract differs')
    records = pilot.data_records
    selector = file_record(Path(pulse_selection.__file__).resolve(strict=True), 'required_evidence')
    if selector['sha256'] != records['pulse_selection_source']['sha256']:
        raise ValueError('held-OFF pilot selector differs from its current implementation')
    collection = read_rf_collection_facts(pilot, load_json_object(pilot.data_path('collection')),
                                          [row['particle_id'] for row in plan['rows']])
    decision = _select_assembly_pulse_pilot(dict(flight={'pulse': {'mode': 'held_off'}}, observations=observations),
                                            geometry, collection, records)
    decision.update(native_facts=records[RF_NATIVE_FACTS_ROLE], selector_source=records['pulse_selection_source'])
    if decision != load_json_object(pilot.data_path('pulse_selection')) or decision['status'] != 'success':
        raise ValueError('held-OFF pilot has no authenticated supported pulse selection')
    timing = dict(mode='timed', time_us=decision['actual_pulse_time_us'], width_us=decision['pulse_width_us'])
    validate_pulse_timing(timing)
    return dict(pilot=pilot.reference, decision=records['pulse_selection'], effective_pulse=timing)


def _source_realization_evidence(particles):
    """Keep author-frame facts independent of transformed execution Parquet."""
    mother = particles['mother']
    rows = particles['rows']
    records = mother['records']
    # JSON object keys normalize int IDs to their exact decimal representation.
    # Compare row serialization, not Python equality (-0.0 == 0.0, 1 == 1.0).
    def encoded(row):
        return json.dumps(row, ensure_ascii=False, allow_nan=False, separators=(',', ':'))

    exact_duplicate = (
        list(map(str, records)) == [str(row['particle_id']) for row in rows]
        and tuple(mother) == ('records', 'fates')
        and all(encoded(original) == encoded(dict(row,
                    source_component_entry_time_us=row['particle_birth_time_us']))
                for original, row in zip(records.values(), rows, strict=True))
    )
    packet = dict(particles)
    if exact_duplicate:
        packet['mother'] = {'fates': mother['fates']}
    return dict(schema_version=1, role='simion_source_realization_evidence',
                mother_record_encoding='source_rows_at_birth' if exact_duplicate else 'as_authored',
                source_packet=packet)


def _execute_tracing_bound_source(session,*,source,model,document,compiled,geometry,design,stored_bank,
        frontend,downstream,field_workbench,borrowed,original_clock,relative_epoch,particles,propagation,observations,
        numerics,limits,allow_asynchronous_io,unit_size,recovery_reference,dispatch_profiles,batch_counts=(),dispatch_identity=None,initial_dispatch=None,birth_source_authority=None,hs1_request=None,expected_tracing_applicability=None,
        scalar_field_basis=None,expected_scalar_basis=None,ip_mr_admission=None,neutral_admission=None,focus_testplane_record=None,
        birth_authority_validator: Callable[..., dict] | None = None,
        discovery_resolver: Callable[..., dict] | None = None,
        scalar_basis_admission: Callable[..., dict] | None = None,
                     neutral_source_resolver: Callable[..., dict] | None = None,
                     neutral_field_admission: Callable[..., dict] | None = None,
                     source_records_protector: Callable[..., None] | None = None,
                     ip_mr_field_admission: Callable[..., dict] | None = None,
                     ip_mr_field_protection: Callable[..., None] | None = None,
                     rf_ip_hs1_admission: Callable[..., dict] | None = None,
                     ip_mr_hs1_admission: Callable[..., dict] | None = None,
                     neutral_ip_hs1_admission: Callable[..., dict] | None = None,
                     field_binding_source: Callable[..., dict] | None = None,
                     tracing_identity: Callable[..., str] | None = None,
                     recovery_preparer: Callable[..., tuple] | None = None,
                     focus_authority_validator: Callable[..., dict] | None = None):
    """The same unit runner and result publisher for verified TOF/RF source bindings."""
    import json
    from msplatform.io.manifest_records import freeze_file
    from msplatform.io.manifest_records import file_record
    from msplatform.applications.simion_model_execution import _protected_source
    from msplatform.adapters.simion.model_execution import validate_model_clock
    from msplatform.applications.tracing_recovery import tracing_runtime_sources
    records = {}

    def small(name, target, *, value=None, source_path=None, text=None, content=None, retention_role='required_evidence'):
        target = session.declare_file(target,retention_role)
        target.parent.mkdir(parents=True,exist_ok=True)
        if source_path is not None:
            record = freeze_file(Path(source_path),target,retention_role=retention_role)
        elif content is not None:
            with target.open('xb') as stream:
                stream.write(content)
            record = file_record(session.canonical_path(target),retention_role)
        else:
            payload = text if text is not None else json.dumps(value,ensure_ascii=False,allow_nan=False,indent=2)+'\n'
            with target.open('x',encoding='utf-8',newline='\n') as stream: stream.write(payload)
            record = file_record(session.canonical_path(target),retention_role)
        record.pop('source_path', None)
        session.add_input(name,record)
        records[name] = record
        return record

    from msplatform.adapters.simion import terminal_recording
    from msplatform.results import terminal_facts
    from msplatform.io.manifest_records import verify_record
    for module in (terminal_recording, terminal_facts):
        path = Path(module.__file__).resolve(strict=True)
        original = file_record(path, 'required_evidence')
        copied = small('native_terminal_' + path.stem,
            session.input_dir / 'native_sources' / path.name, source_path=path)
        verify_record('terminal source after freezing', original)
        if any(original[key] != copied[key] for key in ('bytes', 'sha256')):
            raise ValueError('terminal source copy differs: ' + path.stem)
        borrowed = [*borrowed, original, copied]

    from msplatform.adapters.simion import tracing_units, tracing_observations, tracing_collection
    from msplatform.results import simion_tracing_units
    unit_code = (tracing_units, simion_tracing_units, tracing_observations, tracing_collection, simion_tracing_plan)
    if compiled.frontend_geometry.get('role') == 'simion_split_oa_tof_geometry':
        from msplatform.adapters.simion import prepared_model
        from msplatform.applications import prepared_model_admission
        unit_code += (prepared_model, prepared_model_admission)
    for module in unit_code:
        path = Path(module.__file__).resolve(strict=True)
        original = file_record(path, 'required_evidence')
        copied = small('tracing_unit_code_' + path.stem,
            session.input_dir / 'native_sources' / path.name, source_path=path)
        verify_record('tracing unit source after freezing', original)
        if any(original[key] != copied[key] for key in ('bytes', 'sha256')):
            raise ValueError('tracing unit source copy differs: ' + path.stem)
        borrowed = [*borrowed, original, copied]

    original = file_record(Path(__file__).resolve(strict=True), 'required_evidence')
    copied = small('tracing_application_code', session.input_dir/'native_sources'/'simion_tracing_execution.py',
                   source_path=original['path'])
    verify_record('tracing application source after freezing', original)
    if any(original[key] != copied[key] for key in ('bytes', 'sha256')):
        raise ValueError('tracing application source copy differs')
    borrowed = [*borrowed, original, copied]

    neutral_code_guards = []
    admission_sources = [('tracing_identity', _require_admission(tracing_identity, 'tracing source identity'))]
    if recovery_reference is not None:
        admission_sources.append(('tracing_recovery', _require_admission(recovery_preparer, 'tracing recovery')))
    if field_binding_source is not None:
        admission_sources.append(('field_binding', _require_admission(field_binding_source, 'field binding')))
    if hs1_request is not None:
        if ip_mr_admission is not None:
            callback, label = ip_mr_hs1_admission, 'IP-MR HS1'
        elif neutral_admission is not None:
            callback, label = neutral_ip_hs1_admission, 'neutral IP HS1'
        else:
            callback, label = rf_ip_hs1_admission, 'RF-IP HS1'
        admission_sources.append(('ip_hs1', _require_admission(callback, label)))
        package = Path(__file__).resolve().parents[1]
        for relative in ('adapters/simion/gas_runtime.py', 'adapters/simion/collision_hs1.py',
                         'components/ion_processor/gas_regions.py', 'gas/field.py'):
            path = package / relative
            original = file_record(path, 'required_evidence')
            copied = small('hs1_source_' + path.stem,
                session.input_dir / 'native_sources' / ('hs1_' + path.stem + '.py'), source_path=path)
            verify_record('HS1 source after freezing', original)
            if any(original[key] != copied[key] for key in ('bytes', 'sha256')):
                raise ValueError('HS1 source copy differs: ' + relative)
            borrowed = [*borrowed, original, copied]
    if ip_mr_admission is not None:
        admission_sources.extend((
            ('ip_mr_field', _require_admission(ip_mr_field_admission, 'IP-MR field')),
            ('ip_mr_protection', _require_admission(ip_mr_field_protection, 'IP-MR field protection'))))
    if observations.get('oa_focus_authority') is not None:
        admission_sources.append(('oa_focus_authority', _require_admission(focus_authority_validator, 'OA focus authority')))
    if birth_source_authority is not None:
        admission_sources.append(('birth_authority', _require_admission(birth_authority_validator, 'recorded birth')))
    if observations.get('pulse_discovery', {}).get('phase') == 'selected':
        admission_sources.append(('discovery', _require_admission(discovery_resolver, 'discovery pilot')))
    if scalar_field_basis is not None:
        admission_sources.append(('scalar_basis', _require_admission(scalar_basis_admission, 'scalar basis')))
        if source_records_protector is not None:
            admission_sources.append(('source_records', source_records_protector))
    if neutral_admission is not None:
        admission_sources.extend((
            ('neutral_field', _require_admission(neutral_field_admission, 'neutral field')),
            ('neutral_sources', _require_admission(neutral_source_resolver, 'neutral source closure')),
            ('source_records', _require_admission(source_records_protector, 'source record protection'))))
    if admission_sources:
        import inspect
        from msplatform.io.manifest_records import verify_record
        admission_paths = set()
        for name, callback in admission_sources:
            path = inspect.getsourcefile(inspect.unwrap(callback))
            if path is None:
                raise ValueError('tracing admission requires its actual source file: ' + name)
            path = Path(path).resolve(strict=True)
            if path in admission_paths:
                continue
            admission_paths.add(path)
            original = file_record(path, 'required_evidence')
            copied = small('tracing_admission_code_' + name,
                session.input_dir / 'native_sources' / ('tracing_admission_' + name + '.py'), source_path=original['path'])
            verify_record('tracing application admission after freezing', original)
            if any(original[key] != copied[key] for key in ('bytes', 'sha256')):
                raise ValueError('tracing admission source copy differs: ' + name)
            borrowed = [*borrowed, original, copied]
    if neutral_admission is not None:
        from msplatform.adapters.simion import tracing_collection
        from msplatform.adapters.simion import rf_tracing_collection
        from msplatform.adapters.simion import tracing_units
        from msplatform.results import simion_tracing_units
        from msplatform.adapters.simion import rf_tracing_program, tracing_workbench
        from msplatform.io.manifest_records import verify_record
        modules = _require_admission(neutral_source_resolver, 'neutral source closure')(model)
        modules.update({module.__name__: Path(module.__file__).resolve(strict=True) for module in
            (tracing_workbench, rf_tracing_program, rf_tracing_collection, tracing_units, simion_tracing_units, tracing_collection)})
        for module_name, path in modules.items():
            original = file_record(path, 'required_evidence')
            if module_name in neutral_admission['code_records'] and any(
                    original[key] != neutral_admission['code_records'][module_name][key] for key in ('bytes', 'sha256')):
                raise ValueError('neutral tracing source changed since admission: '+module_name)
            name = module_name.replace('.', '_')
            copied = small('neutral_tracing_code_'+name,
                session.input_dir/'native_sources'/(name+'.py'), source_path=path)
            verify_record('neutral tracing original source after freezing', original)
            if any(original[k] != copied[k] for k in ('bytes', 'sha256')):
                raise ValueError('neutral tracing source copy differs: '+name)
            neutral_code_guards.extend((original, copied))
        borrowed = [*borrowed, *neutral_code_guards]
    clocks = dict(clock_authority=small('clock_authority',session.input_dir/'clock/clock_authority.json',source_path=original_clock['contract']['path']),
        instrument_epoch=small('instrument_epoch',session.input_dir/'clock'/relative_epoch,source_path=original_clock['authority']['path']))
    validate_model_clock(document,dict(contract=clocks['clock_authority'],authority=clocks['instrument_epoch'],data_root=str(session.input_dir/'clock')))
    if observations.get('oa_focus_authority') is not None:
        from msplatform.io.manifest_records import verify_record
        executable = Path(session.context.tools['simion']).resolve(strict=True)
        expected_library = (executable.parent/'examples/test_plane/testplanelib.lua').resolve(strict=True)
        if not isinstance(focus_testplane_record, Mapping) or Path(focus_testplane_record['path']).resolve(strict=True) != expected_library:
            raise ValueError('OA focus TestPlane must come from the selected SIMION installation')
        verify_record('OA focus TestPlane',dict(focus_testplane_record))
        for name,record in [('testplanelib',focus_testplane_record),
                            ('focus_campaign',observations['oa_focus_authority']['campaign']),
                            ('focus_component_contract',observations['oa_focus_authority']['component_contract'])]:
            copied=small('focus_'+name,session.input_dir/'native_sources'/(name+('.lua' if name=='testplanelib' else '.json')),source_path=record['path'])
            if any(copied[k]!=record[k] for k in ('bytes','sha256')):
                raise ValueError('OA focus frozen authority differs: '+name)
            verify_record('OA focus source after freezing',dict(record))
            borrowed.extend([dict(record),copied])
        package = Path(__file__).resolve().parents[1]
        sources = (
            'adapters/simion/oa_focus_model_projection.py',
            'adapters/simion/oa_focus_plan.py',
            'adapters/simion/two_zone_electrodes.py',
            'components/orthogonal_accelerator/focus_design.py',
        )
        for relative in sources:
            path = (package / relative).resolve(strict=True)
            name = path.name
            original=file_record(path,'required_evidence')
            copied=small('focus_code_'+name,session.input_dir/'native_sources'/name,source_path=original['path'])
            if any(original[k]!=copied[k] for k in ('bytes','sha256')):
                raise ValueError('OA focus validation code changed while freezing')
            verify_record('OA focus validation code',original)
            borrowed.extend([original,copied])
    plan = simion_tracing_plan.plan_tracing_execution(model,particles=particles,clock_records=clocks,propagation=propagation,observations=observations,
        numerics=numerics,unit_size=unit_size,batch_counts=batch_counts,field_manifest_record=source.reference['manifest'],
        field_product_id=source.reference['product_id'],
        birth_source_authority=birth_source_authority,hs1_request=hs1_request, rf_ip_hs1_admission=rf_ip_hs1_admission, ip_mr_hs1_admission=ip_mr_hs1_admission, neutral_ip_hs1_admission=neutral_ip_hs1_admission, focus_testplane_record=focus_testplane_record,
        focus_authority_validator=focus_authority_validator,
        **({'ip_mr_field_reference':source.reference} if ip_mr_admission is not None else {}),
        **({'neutral_sampled_field_reference':source.reference} if neutral_admission is not None else {}), neutral_field_admission=neutral_field_admission, birth_authority_validator=birth_authority_validator, discovery_resolver=discovery_resolver, ip_mr_field_admission=ip_mr_field_admission)
    if plan['flight'].get('tracing_kind') not in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'}:
        from msplatform.results import flight_census
        from msplatform.io.manifest_records import verify_record
        path = Path(flight_census.__file__).resolve(strict=True)
        original = file_record(path, 'required_evidence')
        copied = small('flight_census_code', session.input_dir/'native_sources'/path.name, source_path=path)
        verify_record('flight census source after freezing', original)
        if any(original[key] != copied[key] for key in ('bytes', 'sha256')):
            raise ValueError('flight census source copy differs')
        borrowed = [*borrowed, original, copied]
    if plan['observations'].get('native_field_observation') is not None:
        from msplatform.adapters.simion import tracing_field_observation
        from msplatform.io.manifest_records import verify_record
        path = Path(tracing_field_observation.__file__).resolve(strict=True)
        original = file_record(path, 'required_evidence')
        copied = small('native_field_observation_code',
            session.input_dir / 'native_sources' / path.name, source_path=path)
        verify_record('native field observation source after freezing', original)
        if any(original[key] != copied[key] for key in ('bytes', 'sha256')):
            raise ValueError('native field observation source copy differs')
        borrowed = [*borrowed, original, copied]
    if plan['observations'].get('pulse_discovery') is not None:
        from msplatform.io.manifest_records import verify_record
        from msplatform.analysis import pulse_selection
        selector_path = Path(pulse_selection.__file__).resolve(strict=True)
        selector_original = file_record(selector_path, 'required_evidence')
        selector_copy = small('discovery_selector', session.input_dir/'native_sources'/'pulse_selection.py',
                              source_path=selector_path)
        verify_record('discovery selector source after freezing', selector_original)
        if any(selector_original[k] != selector_copy[k] for k in ('bytes', 'sha256')):
            raise ValueError('discovery selector source changed while freezing')
        borrowed = [*borrowed, selector_original, selector_copy]
    if plan.get('discovery_resolution') is not None:
        from msplatform.results.artifacts import open_artifact
        pilot = open_artifact(plan['observations']['pulse_discovery']['pilot'], expected_kind='trajectory_result')
        _protected_source(session, pilot.reference['manifest'], required_paths=[
            str(pilot.data_path(key)) for key in ('collection', 'observations', 'compiled_model', 'source_provenance',
                                                 'single_flight_facts')])
        checked = _require_admission(discovery_resolver, 'discovery pilot')(plan['observations']['pulse_discovery'], model,
            field_manifest_record=source.reference['manifest'], field_product_id=source.reference['product_id'],
            provenance=plan['source_provenance'])
        if checked != plan['discovery_resolution']:
            raise ValueError('discovery pilot changed during tracing admission')
    if neutral_admission is not None and plan['scalar_field_basis'] != neutral_admission['basis']:
        raise ValueError('neutral sampled field admission changed after planning')
    if ip_mr_admission is not None:
        if plan['scalar_field_basis'] != ip_mr_admission['basis'] or plan['collision_priority'] != ip_mr_admission['priority']:
            raise ValueError('sampled IP鈥揗R admission changed after planning')
        _require_admission(ip_mr_field_protection, 'IP-MR field protection')(session,ip_mr_admission)
    if scalar_field_basis is not None:
        from msplatform.io.manifest_records import verify_record
        admitted = _require_admission(scalar_basis_admission, 'scalar basis')(source, model, plan, scalar_field_basis)
        if admitted != expected_scalar_basis:
            raise ValueError('selected scalar basis changed after planning')
        plan['scalar_field_basis'] = admitted
        references = [admitted['geometry_reference']]
        protected = [admitted['geometry_execution_request']]
        for item in admitted['bases'].values():
            for level in [item, *item.get('refinement_windows', [])]:
                references.extend((level['reference'], level['field_solution_reference']))
                if level.get('original_samples_reference') is not None:
                    references.append(level['original_samples_reference'])
                protected.extend(level['records'].values())
        from msplatform.execution.owner import current_managed_native_store
        if current_managed_native_store() is None:
            _protected_source(session, admitted['geometry_reference']['manifest'],
                              required_paths=[admitted['geometry_execution_request']['path']])
            for item in admitted['bases'].values():
                for level in [item, *item.get('refinement_windows', [])]:
                    _protected_source(session, level['reference']['manifest'],
                                      required_paths=[record['path'] for record in level['records'].values()])
                    _protected_source(session, level['field_solution_reference']['manifest'])
        else:
            _require_admission(source_records_protector, 'source record protection')(session, references, protected)
        for name, item in admitted['bases'].items():
            for index, level in enumerate([item, *item.get('refinement_windows', [])]):
                for key, record in level['records'].items():
                    verify_record('selected scalar ' + name + ' ' + key, record)
                    session.add_input('scalar_' + name + ('_window_' + str(index) if index else '') + '_' + key, record)
        small('scalar_field_basis', session.input_dir/'scalar_field_basis.json', value=admitted)
    if birth_source_authority is not None:
        authority = _require_admission(birth_authority_validator, 'recorded birth')(birth_source_authority, particles)
        _protected_source(session, authority['manifest'], required_paths=[record['path'] for record in authority['records'].values()])
        frozen_manifest = small('birth_authority_manifest', session.input_dir/'birth_authority/manifest.json', source_path=authority['manifest']['path'])
        if (frozen_manifest['bytes'] != authority['manifest']['bytes']
                or frozen_manifest['sha256'].upper() != authority['manifest']['sha256'].upper()):
            raise ValueError('frozen birth authority manifest differs from selected input')
        for index, record in enumerate(authority['records'].values(), 1):
            if record['path'] == particles['recorded_source']['record']['path']:
                continue  # The existing recorded-source freeze below owns this copy.
            frozen = small(f'birth_authority_{index:04d}', session.input_dir/f'birth_authority/input_{index:04d}', source_path=record['path'])
            if frozen['bytes'] != record['bytes'] or frozen['sha256'].upper() != record['sha256'].upper():
                raise ValueError('frozen birth authority differs from selected input')
    if isinstance(particles, Mapping) and particles.get('role') == 'canonical_recorded_birth_realization':
        from msplatform.io.manifest_records import verify_record
        selected = particles['recorded_source']['record']
        frozen_source = small('recorded_birth_source', session.input_dir/'recorded_birth_source.parquet',
                              source_path=selected['path'])
        verify_record('recorded birth source after freezing', selected)
        if (frozen_source['bytes'] != selected['bytes']
                or frozen_source['sha256'].upper() != selected['sha256'].upper()):
            raise ValueError('frozen recorded birth source differs from selected source')
    hs1_frozen = {}
    hs1_gas = None
    if plan['flight'].get('tracing_kind') in {'rf_ip','ip_mr'} or plan['flight'].get('has_hs1'):
        from msplatform.io.manifest_records import verify_record
        if plan['flight']['tracing_kind'] == 'ip_mr':
            if ip_mr_admission is None:
                raise ValueError('verified sampled IP鈥揗R admission required')
            selected_hs1 = _require_admission(ip_mr_hs1_admission, 'IP-MR HS1')(model, hs1_request, common_world_domain=ip_mr_admission['world_domain'],
                common_world_frame_id=ip_mr_admission['world_frame_id'])
        elif plan['flight'].get('has_hs1'):
            selected_hs1 = _require_admission(neutral_ip_hs1_admission, 'neutral IP HS1')(model, hs1_request, basis=neutral_admission['basis'])
        else:
            selected_hs1 = _require_admission(rf_ip_hs1_admission, 'RF-IP HS1')(model, hs1_request)
        if selected_hs1['identity'] != plan['hs1_identity']:
            raise ValueError('RF-IP HS1 inputs changed after planning')
        environment_bytes = selected_hs1['environment_bytes']
        if not isinstance(environment_bytes, bytes):
            raise ValueError('HS1 gas environment must preserve its author bytes')
        import hashlib
        environment_sha = hashlib.sha256(environment_bytes).hexdigest()
        if environment_sha.lower() != plan['hs1_identity']['environment_author_sha256'].lower():
            raise ValueError('HS1 gas environment bytes differ from planned identity')
        frozen_environment = small('hs1_gas_environment', session.input_dir/'hs1/gas_environment.json',
                                   content=environment_bytes)
        if frozen_environment['sha256'].lower() != environment_sha.lower():
            raise ValueError('frozen HS1 gas environment differs from its author bytes')
        hs1_frozen['gas_environment'] = frozen_environment
        vendor = selected_hs1['vendor_record']
        verify_record('selected original HS1 before freeze', vendor)
        original = small('hs1_vendor_original', session.input_dir/'hs1/original.lua', source_path=vendor['path'])
        verify_record('selected original HS1 after freeze', vendor)
        if (original['bytes'], original['sha256'].upper()) != (vendor['bytes'], vendor['sha256'].upper()):
            raise ValueError('frozen original HS1 differs from selected input')
        hs1_frozen['hs1_original'] = original
        for name, value in (('vendor', selected_hs1['vendor_adapted']),
                            ('bath', selected_hs1['bath_runtime']), ('outer', selected_hs1['outer_runtime'])):
            hs1_frozen[name] = small('hs1_'+name, session.input_dir/('hs1/'+name+'.lua'), text=value)
        plan['hs1'] = dict(vendor_path=str(session.input_dir/'hs1/vendor.lua'), bath_path=str(session.input_dir/'hs1/bath.lua'),
                           outer_path=str(session.input_dir/'hs1/outer.lua'), query_frame_id=selected_hs1['query_frame_id'],
                           numerics=selected_hs1['identity']['numerics'])
        expected = {'vendor': 'vendor_adapted_sha256', 'bath': 'bath_runtime_sha256', 'outer': 'outer_runtime_sha256'}
        for name, identity_key in expected.items():
            if hs1_frozen[name]['sha256'].lower() != plan['hs1_identity'][identity_key].lower():
                raise ValueError('frozen RF-IP HS1 runtime differs from its planned identity')
        from msplatform.applications.ip_hs1_admission import admit_ip_hs1_render_gas
        hs1_gas = admit_ip_hs1_render_gas(model, plan)
        hs1_frozen['identity'] = small('hs1_identity', session.input_dir/'hs1/identity.json', value=plan['hs1_identity'])
    recovery = None
    if recovery_reference is not None:
        from msplatform.adapters.simion.tracing_units import partition_tracing_units
        recovery,replay = _require_admission(recovery_preparer, 'tracing recovery')(
            session, plan, recovery_reference, output_dir=session.result_dir/'recovery')
        replay_path = session.declare_file(session.result_dir/'recovery/simion_whole_unit_replay_plan.json','required_evidence')
        records['recovery_plan'] = file_record(session.canonical_path(replay_path),'required_evidence')
        session.add_input('recovery_plan',records['recovery_plan'])
        plan.update(partition_tracing_units(plan, unit_size=unit_size, batch_counts=batch_counts,
                                            reused_unit_keys=recovery['reused_unit_keys']))
    applicability = _require_admission(tracing_identity, 'tracing source identity')(plan)
    if expected_tracing_applicability is not None:
        if applicability != expected_tracing_applicability:
            raise ValueError('RF-IP tracing scientific inputs or renderer resources changed after planning')
    if adaptive_fly_prefix(plan, initial_dispatch) != (session.expected_operation_ids, dict(session.operation_dependencies)):
        raise ValueError('tracing graph differs from the admitted owner operations')
    from msplatform.adapters.simion.tracing_units import require_tracing_executable_identity
    executable_identity = require_tracing_executable_identity(plan,recovery,session.context.tools.get('simion'))
    small('field_reference',session.input_dir/'field_reference.json',value=source.reference)
    small('compiled_model',session.input_dir/'compiled_model.json',source_path=source.data_path('compiled_model'))
    small('source_realization',session.input_dir/'source_realization.json',value=_source_realization_evidence(particles))
    from msplatform.io.component_particle_state_table import FILENAME as source_state_filename, FORMAT as source_state_format
    from msplatform.io.component_particle_state_table import write_component_particle_states

    state_table = session.declare_file(session.input_dir / source_state_filename, 'required_evidence')
    write_component_particle_states(state_table, plan['rows'])
    state_record = file_record(session.canonical_path(state_table), 'required_evidence')
    session.add_input('canonical_source_states', state_record)
    records['canonical_source_states'] = state_record
    small('source_provenance',session.input_dir/'source_provenance.json',value=plan['source_provenance'])
    small('propagation',session.input_dir/'propagation.json',value=plan['propagation'])
    small('observations',session.input_dir/'observations.json',value=plan['observations'])
    small('tracing_numerics',session.input_dir/'tracing_numerics.json',value=plan['numerics'])
    if plan['flight'].get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'}:
        import inspect
        from msplatform.adapters.simion import rf_tracing_collection
        from msplatform.adapters.simion import rf_tracing_program, tracing_workbench
        for module in (tracing_workbench,rf_tracing_program,rf_tracing_collection):
            small('rf_source_'+module.__name__.rsplit('.',1)[-1],session.input_dir/'native_sources'/Path(module.__file__).name,
                source_path=Path(inspect.getsourcefile(module)))
    if not plan['rows']:
        collection = dict(schema_version=1,role='simion_tracing_collection',native_complete=None,
            execution_status='not_requested_empty_birth_cohort',native_calls=0,canonical_events=[],native_terminals=[],
            original_mother={key:plan['source_provenance'][key] for key in
                ('mother_particle_ids','mother_records','mother_fates','clock_authority_sha256','clock_records')})
    else:
        runtime_sources, native_path_source, scalar_composer = tracing_runtime_sources(plan)
        resource_names = tuple(runtime_sources)
        frozen = {name: small('resource_'+name,session.input_dir/'native_sources'/name,source_path=path)
                  for name, path in runtime_sources.items()}
        frozen.update(hs1_frozen)
        native_path = small('resource_native_run_path.lua',session.input_dir/'native_sources/native_run_path.lua',
                            source_path=native_path_source)
        if plan['flight'].get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'}:
            sources={name:Path(frozen[name]['path']).read_text(encoding='utf-8-sig') for name in resource_names if name not in {'build_tracing_iob.lua','iob_core.lua'}}
        else:
            names = dict(analyzer_component_source='oatof_analyzer_component.lua',pulse_hook_source='pulse_timing_hook.lua',
                frontend_hook_source='rf_oatof_frontend_hook.lua',rf_drive_kernel_source='rf_drive.lua',voltage_waveforms_source='voltage_waveforms.lua')
            sources = {key:Path(frozen[value]['path']).read_text(encoding='utf-8-sig') for key,value in names.items()}
        if plan.get('scalar_field_basis') is not None and plan['flight'].get('tracing_kind') not in {'ip_mr', 'neutral_sampled'}:
            sources['scalar_adapter_source'] = Path(frozen['scalar_field_adapter.lua']['path']).read_text(encoding='utf-8-sig')
            sources['scalar_composer_source'] = Path(frozen[scalar_composer]['path']).read_text(encoding='utf-8-sig')
        sources['native_path_source'] = Path(native_path['path']).read_text(encoding='utf-8-sig')
        collection,native_calls = _execute_tracing_units(session,applicability_sha256=applicability,model=model,plan=plan,design=design,
            stored_bank=stored_bank,frontend=frontend,downstream=downstream,source=source,
            compiled=compiled,field_workbench=field_workbench,borrowed=borrowed,frozen=frozen,
            native_path=native_path,sources=sources,resource_names=resource_names,small=small,
            records=records,limits=limits,allow_asynchronous_io=allow_asynchronous_io,
            recovery=recovery,dispatch_profiles=dispatch_profiles,executable_identity=executable_identity,ip_mr_admission=ip_mr_admission,neutral_admission=neutral_admission, discovery_resolver=discovery_resolver, dispatch_identity=dispatch_identity, initial_dispatch=initial_dispatch,
            tracing_identity=tracing_identity, hs1_gas=hs1_gas)
    if neutral_code_guards:
        from msplatform.io.manifest_records import verify_record
        for record in neutral_code_guards:
            verify_record('neutral tracing source before publication', record)
    collection.update(clock_epoch_id=document['drive']['clock']['clock_epoch_id'],
        field_reference=source.reference,model_identity_sha256=document['model_identity_sha256'],
        source_provenance_record=records['source_provenance'],propagation=plan['propagation'],
        execution_profile=plan['execution_profile'],native_calls=native_calls if plan['rows'] else 0,
        requested_allow_asynchronous_io_for_iob=allow_asynchronous_io,
        # Existing scheduled headless policy, not sim_trajectory_image_control=0.
        fly_trajectory_retention=dict(requested=False,mechanism='native_cli_--retain-trajectories_0'),
        fly_io_mode_override=dict(requested=allow_asynchronous_io,
            mechanism='not_requested' if allow_asynchronous_io is None else 'pre_command_lua',
            verification='actual_native_stdout_readback_only_not_inferred_from_request',
            phase='before_fly_command_not_after_iob_load',
            stdout_data_keys=[key for key in records if key=='native_stdout' or key.startswith('native_stdout__')]))
    if plan['observations'].get('pulse_discovery') is not None:
        collection['pulse_discovery'] = copy.deepcopy(plan['observations']['pulse_discovery'])
        collection['effective_flight'] = copy.deepcopy(plan['flight'])
        if plan.get('discovery_resolution') is not None:
            collection['discovery_resolution'] = copy.deepcopy(plan['discovery_resolution'])
    publish_original_birth = (plan['flight'].get('tracing_kind') in {'rf_ip', 'ip_mr'}
                              and plan['flight'].get('original_birth_si') is True)
    publish_focus = plan['flight'].get('oa_focus_runtime') is not None
    publish_particle_data = (plan['flight'].get('tracing_kind') in {'split_oa_tof', 'neutral_sampled'}
                             or publish_original_birth or publish_focus)
    if publish_particle_data:
        if plan['flight']['tracing_kind'] == 'neutral_sampled' or publish_original_birth or publish_focus:
            if not publish_focus and plan['observations'].get('plane_observations'):
                raise ValueError('this SI publication currently requires no plane observations')
            provenance = plan['source_provenance']
            ids = [row['particle_id'] for row in plan['rows']]
            if (provenance.get('state_kind') != 'source_birth'
                    or provenance.get('mother_particle_ids') != ids
                    or provenance.get('execution_particle_ids') != ids
                    or [row.get('particle_id') for row in provenance.get('mother_records', [])] != ids):
                raise ValueError('SI publication requires the complete original birth cohort')
        result, version = _publish_split_particle_data(session, plan, collection, geometry, document, executable_identity, records, recovery=recovery)
    from msplatform.results.simion_trajectory import canonical_simion_collection
    publication = canonical_simion_collection(collection, plan['source_provenance'])
    from msplatform.results.terminal_facts import compact_terminal_report
    publication = compact_terminal_report(publication, records)
    collection_metadata = _publish_tracing_collection(
        session, publication, records, execution_ids=[row['particle_id'] for row in plan['rows']],
        rf=plan['flight'].get('tracing_kind') in _RF_FACT_TRACING_KINDS,
    )
    # PA/IOB execution dependencies are deliberately not mandatory analysis data.
    data = {key:record for key,record in records.items() if not key.startswith('tracing_workbench') and not key.startswith('resource_')}
    paths = [Path(record['path']) for record in records.values()]
    metadata = dict(particle_tracer='simion',canonical_source_states_format=source_state_format,
        model_identity_sha256=document['model_identity_sha256'],clock=document['drive']['clock'],
        execution_profile=plan['execution_profile'],execution_count=len(plan['rows']),mother_count=len(plan['source_provenance']['mother_records']),
        native_calls=collection['native_calls'],refine_calls=0,field_recomputed=False,scientific_qualification='not_granted',
        shared_dispatcher_migration='installed',unit_count=len(plan['units']),unit_size=plan['unit_size'],
        reused_unit_count=len(recovery['reused_unit_keys']) if recovery else 0, **collection_metadata)
    if publish_particle_data:
        metadata.update(particle_data_schema_version=2, particle_data_integrity=result.data_integrity,
                        backend_version=version, backend_version_evidence='producer_verified',
                        frame_id=geometry['native_frame_id'])
    if plan['flight'].get('tracing_kind') == 'neutral_sampled':
        metadata.update(tracing_kind='neutral_sampled', field_domain_coupling='external_sampled_field')
    if plan['flight'].get('tracing_kind')=='independent_oa':
        metadata.update(component_kind='orthogonal_accelerator',tracing_kind='independent_oa',field_domain_coupling='independent_component_domains',native_state_wire_format='legacy_shared_RF_NATIVE_STATE_V1')
    if plan['flight'].get('tracing_kind')=='rf_ip':
        metadata.update(tracing_kind='rf_ip',collision_model='hs1',field_domain_coupling='monolithic_joint_solve',native_state_wire_format='legacy_shared_RF_NATIVE_STATE_V1')
    return dict(status='success',summary=metadata,output_paths=paths,required_output_paths=paths,retention_preserve_paths=[],
        manifest_extra_fields={'products':{'trajectory':dict(schema_version=2,kind='trajectory_result',status='complete',metadata=metadata,data=data)}})
