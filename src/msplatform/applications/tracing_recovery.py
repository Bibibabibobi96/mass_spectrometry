"""Admit exact tracing recovery and compose the sole whole-unit replay planner."""
from __future__ import annotations
import copy
import hashlib
import json
from pathlib import Path
from msplatform.io.manifest_records import verify_record
from msplatform.execution.recovery import WholeUnitReplayUnit, build_whole_unit_replay_plan, _whole_unit_artifact_hashes
from msplatform.results.simion_tracing_units import _tracing_unit_index_record, _read_tracing_unit_index
from msplatform.adapters.simion.tracing_units import _validate_completed_unit


def tracing_runtime_sources(plan):
    """Select SIMION resources once for private execution and replay identity."""
    from msplatform.adapters.simion.resources import native_resource_path
    from msplatform.execution.resources import resource_path
    names = ('build_tracing_iob.lua','iob_core.lua','oatof_analyzer_component.lua',
             'pulse_timing_hook.lua','rf_oatof_frontend_hook.lua','rf_drive.lua','voltage_waveforms.lua')
    if plan['flight'].get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'}:
        names=('build_tracing_iob.lua','iob_core.lua','model_drive.lua','rf_drive.lua','rf_tracing.lua')
        if plan['flight']['tracing_kind'] in {'independent_oa','neutral_sampled'}:names+=('pulse_timing_hook.lua','voltage_waveforms.lua')
        if plan['flight']['tracing_kind'] in {'rf_ip','ip_mr'}:
            names+=('pulse_timing_hook.lua','voltage_waveforms.lua','native_drive.lua',
                    'collision_hs1_gas.lua','rf_ip_gas_selection.lua','rf_ip_tracing_hs1.lua')
    if plan['flight'].get('has_ip_schedule'): names += ('native_drive.lua',)
    if plan['flight'].get('has_hs1'): names += ('collision_hs1_gas.lua','rf_ip_gas_selection.lua','rf_ip_tracing_hs1.lua')
    composer = None
    if plan.get('scalar_field_basis') is not None:
        composer = ('split_scalar_field.lua' if plan['scalar_field_basis'].get('role') == 'split_off_on_scalar_binding'
                    else 'generic_scalar_field.lua' if plan['flight'].get('tracing_kind') in {'ip_mr', 'neutral_sampled'} else 'carrier_rf_pulse_scalar_field.lua')
        names += ('scalar_field_adapter.lua', composer)
    if plan['flight'].get('oa_focus_runtime') is not None: names += ('oa_focus_observer.lua',)
    names += ('native_terminal_recording.lua',)
    resources = {name:native_resource_path(name) for name in names}
    return resources, resource_path('native_run_path.lua'), composer


def _tracing_native_source_paths(plan):
    resources, native_path, _ = tracing_runtime_sources(plan)
    package = Path(__file__).resolve().parents[1]
    sources = package / 'adapters' / 'simion'
    resources['terminal_facts.py'] = package / 'results' / 'terminal_facts.py'
    resources['particle_events.py'] = package / 'contracts' / 'particle_events.py'
    for name in ('terminal_recording.py', 'tracing_program.py', 'trajectory_quality.py', 'tracing_execution.py'):
        resources[name] = sources / name
    resources['native_run_path.lua'] = native_path
    resources['adapters/simion/tracing_units.py'] = sources / 'tracing_units.py'
    if plan['flight'].get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'}:
        resources['rf_tracing_collection.py'] = sources / 'rf_tracing_collection.py'
        resources['rf_tracing_program.py'] = sources / 'rf_tracing_program.py'
        resources['adapters/simion/tracing_workbench.py'] = sources / 'tracing_workbench.py'
    if plan['flight'].get('tracing_kind') == 'ip_mr':
        resources['adapters/simion/ip_mr_field_transport.py'] = sources / 'ip_mr_field_transport.py'
    resources['tracing_collection.py'] = sources / 'tracing_collection.py'
    if plan['flight'].get('tracing_kind') not in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'}:
        resources['results/flight_census.py'] = package / 'results/flight_census.py'
        resources['applications/prepared_model_admission.py'] = package / 'applications/prepared_model_admission.py'
        resources['adapters/simion/prepared_model.py'] = sources / 'prepared_model.py'
    resources['adapters/simion/tracing_observations.py'] = sources / 'tracing_observations.py'
    if plan['observations'].get('native_field_observation') is not None:
        resources['adapters/simion/tracing_field_observation.py'] = sources / 'tracing_field_observation.py'
    return resources


def tracing_applicability(plan):
    """Freeze scientific meanings and exact renderer bytes, not owner paths.

    Clock record locations are transportation; their full remaining identities
    are retained. Every other selected source/policy field is included exactly.
    """
    if 'assembly_recovery_identity' in plan:
        from msplatform.io.file_identity import canonical_json_sha256
        return canonical_json_sha256(dict(
            assembly=plan['assembly_recovery_identity'], flight=plan['flight'],
            observations=plan['observations'], rows=plan['rows'],
            ranges=[unit['source_row_range'] for unit in plan['units']],
        ))

    resources = {key:hashlib.sha256(path.read_bytes()).hexdigest()
                 for key,path in _tracing_native_source_paths(plan).items()}
    package = Path(__file__).resolve().parents[1]
    for relative in ('applications/tracing_recovery.py', 'applications/simion_tracing_execution.py',
                     'applications/simion_tracing_plan.py', 'results/simion_tracing_units.py'):
        resources[relative] = hashlib.sha256((package / relative).read_bytes()).hexdigest()
    if plan.get('scalar_field_basis') is not None:
        package = Path(__file__).resolve().parents[1]
        role = plan['scalar_field_basis'].get('role')
        kind = plan['flight'].get('tracing_kind')
        if role == 'split_off_on_scalar_binding':
            scalar_sources = (
                package / 'applications/split_scalar_fields.py',
                package / 'applications/scalar_tracing_admission.py',
                package / 'adapters/simion/split_scalar_workbench.py',
                package / 'assembly/models/oa_tof/split_fields.py',
                package / 'adapters/simion/native_plans.py',
                package / 'adapters/simion/iob_placement.py',
            )
        elif kind == 'neutral_sampled':
            scalar_sources = (
                package / 'applications/neutral_sampled_fields.py',
                package / 'adapters/simion/neutral_sampled_fields.py',
                package / 'assembly/scalar_domain_coverage.py',
                package / 'applications/collision_sources.py',
                package / 'adapters/simion/collision_conversion.py',
                package / 'applications/linear_scalar_fields.py',
            )
        elif kind == 'ip_mr':
            scalar_sources = (
                package / 'applications/ip_mr_tracing_admission.py',
                package / 'applications/ip_mr_collision.py',
                package / 'assembly/factory.py',
                package / 'assembly/resolve_assembly.py',
                package / 'assembly/ip_mr_collision_priority.py',
                package / 'adapters/simion/ip_mr_collision.py',
                package / 'adapters/simion/iob_placement.py',
                package / 'applications/collision_sources.py',
                package / 'adapters/simion/collision_conversion.py',
                package / 'applications/ip_mr_scalar_sources.py',
                package / 'assembly/models/oa_mr.py',
                package / 'applications/prepared_model_admission.py',
                package / 'adapters/simion/prepared_model.py',
                package / 'assembly/ip_mr_scalar_basis.py',
                package / 'adapters/comsol/assembly_geometry.py',
                package / 'applications/comsol_tracing.py',
                package / 'adapters/comsol/assembly_electrostatic_model.py',
            )
        else:
            scalar_sources = (
                package / 'applications/pulsed_scalar_fields.py',
            )
        scalar_sources += (
            package / 'applications/scalar_samples.py',
            package / 'assembly/scalar_representation.py',
            package / 'results/scalar_sample_lineage.py',
            package / 'adapters/simion/scalar_samples.py',
        )
        if plan['scalar_field_basis'].get('schema_version') == 2 and role in {
            'split_off_on_scalar_binding', 'generic_linear_scalar_admission', 'ip_mr_scalar_basis_binding',
        }:
            scalar_sources += (package / 'adapters/simion/scalar_pa_payload.py',
                               package / 'io/cartesian_scalar_grid.py')
        for path in scalar_sources:
            resources[path.relative_to(package).as_posix()] = hashlib.sha256(path.read_bytes()).hexdigest()
    if plan['flight'].get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'}:
        binding_path = package / 'applications/tracing_field_binding.py'
        resources['applications/tracing_field_binding.py'] = hashlib.sha256(binding_path.read_bytes()).hexdigest()
    fields = ('source_realization','field_manifest_identity','model_identity_sha256','rows','native_source_rows','source_provenance',
              'absolute_deadlines_us_by_particle_id','flight','propagation','observations','numerics')
    value = {key:copy.deepcopy(plan[key]) for key in fields}
    if 'focus_testplane_identity' in plan:
        value['focus_testplane_identity'] = copy.deepcopy(plan['focus_testplane_identity'])
        package = Path(__file__).resolve().parents[1]
        for relative in (
            'applications/oa_focus_model.py',
            'components/orthogonal_accelerator/focus_design.py',
            'adapters/simion/oa_focus_model_projection.py',
            'adapters/simion/oa_focus_plan.py',
            'adapters/simion/two_zone_electrodes.py',
        ):
            resources[relative] = hashlib.sha256((package / relative).read_bytes()).hexdigest()
        for name in ('campaign','component_contract'):
            value['observations']['oa_focus_authority'][name].pop('path',None)
    if plan['observations'].get('pulse_discovery') is not None:
        selector = Path(__file__).resolve().parents[1] / 'analysis' / 'pulse_selection.py'
        resources['pulse_selection.py'] = hashlib.sha256(selector.read_bytes()).hexdigest()
        if 'discovery_field_product_id' in plan:
            value['discovery_field_product_id'] = plan['discovery_field_product_id']
    if plan['flight'].get('tracing_kind') in {'rf_ip','ip_mr'} or plan['flight'].get('has_hs1'):
        value['hs1_identity'] = copy.deepcopy(plan['hs1_identity'])
        package = Path(__file__).resolve().parents[1]
        for relative in (
            'applications/ip_hs1_admission.py',
            'adapters/simion/gas_runtime.py',
            'adapters/simion/collision_hs1.py',
            'components/ion_processor/gas_regions.py',
            'gas/field.py',
        ):
            resources[relative] = hashlib.sha256((package / relative).read_bytes()).hexdigest()
    if plan['flight'].get('tracing_kind') == 'ip_mr':
        value['collision_priority'] = copy.deepcopy(plan['collision_priority'])
    if plan.get('scalar_field_basis') is not None:
        value['scalar_field_basis'] = copy.deepcopy(plan['scalar_field_basis'])
    if plan['flight'].get('tracing_kind') == 'neutral_sampled':
        value['neutral_source_identity'] = copy.deepcopy(plan['neutral_source_identity'])
    clocks = value['source_provenance']['clock_records']
    for key in ('clock_authority','instrument_epoch'):
        clocks[key].pop('path',None)
    # Provenance2 data_root resolves only the two explicitly bound clock files.
    clocks.pop('data_root',None)
    value['units'] = [{key:unit[key] for key in ('key','source_row_range','expected_particle_ids')}
                      for unit in plan['units']]
    value['renderer_resources'] = resources
    return hashlib.sha256(json.dumps(value,sort_keys=True,ensure_ascii=False,allow_nan=False,separators=(',',':')).encode()).hexdigest()


def inspect_tracing_recovery(plan, recovery_reference, *, restore_partition=False):
    """Read only a directly bound terminal manifest; never search ancestors."""
    from msplatform.applications.simion_tracing_execution import collect_tracing_logs

    verify_record('tracing predecessor manifest',recovery_reference)
    manifest_path = Path(recovery_reference['path']).resolve()
    if manifest_path.name != 'run_manifest.json':
        raise ValueError('tracing recovery requires the canonical run_manifest.json record')
    hashes, manifest = _whole_unit_artifact_hashes(manifest_path.parent)
    index_record = _tracing_unit_index_record(manifest)
    path = Path(index_record['path']).resolve()
    if restore_partition and (manifest.get('status') not in {'success', 'failed', 'interrupted'}
            or path.parent != manifest_path.parent / 'logs'):
        raise ValueError('restoring a partition requires the direct stopped predecessor and its own tracing index')
    if hashlib.sha256(path.read_bytes()).hexdigest().upper() != hashes.get(path):
        raise ValueError('tracing unit index hash differs')
    index = _read_tracing_unit_index(index_record)
    batch_counts = ()
    if restore_partition:
        from msplatform.adapters.simion.tracing_units import partition_tracing_units

        count = len(plan['rows'])
        ranges = []
        next_row = 1
        for row in index['units']:
            span = row.get('source_row_range') if isinstance(row, dict) else None
            if (not isinstance(span, list) or len(span) != 2
                    or any(type(value) is not int for value in span)
                    or span[0] != next_row or not span[0] <= span[1] <= count):
                raise ValueError('tracing predecessor partition must cover contiguous original ordinals exactly')
            ranges.append(span[1] - span[0] + 1)
            next_row = span[1] + 1
        if next_row != count + 1:
            raise ValueError('tracing predecessor partition does not cover the complete original cohort')
        batch_counts = tuple(ranges) if len(ranges) > 1 else ()
        plan = dict(plan, **partition_tracing_units(plan, batch_counts=batch_counts))
    if (index.get('applicability_sha256') != tracing_applicability(plan)
            or [row['key'] for row in index['units']] != [unit['key'] for unit in plan['units']]):
        raise ValueError('tracing predecessor scientific applicability or partition differs')
    immutable = index.get('immutable_inputs')
    if not isinstance(immutable,list) or not immutable:
        raise ValueError('tracing predecessor lacks its frozen execution input closure')
    for record in immutable:
        if hashes.get(Path(record['path']).resolve()) != record['sha256'].upper():
            raise ValueError('tracing predecessor immutable input is not manifest-bound')
        verify_record('tracing predecessor immutable input',record)
    for row, unit in zip(index['units'], plan['units'], strict=True):
        identifiers = row.get('expected_particle_ids')
        if (row.get('source_row_range') != unit['source_row_range']
                or identifiers != unit['expected_particle_ids'] or any(type(pid) is not int for pid in identifiers)
                or type(row.get('complete')) is not bool):
            raise ValueError('tracing predecessor ordinal/ID/completion facts differ')
    reused = []
    for row, unit in zip(index['units'], plan['units'], strict=True):
        if not row['complete']:
            continue  # Do not read or reinterpret partial native output.
        for name in ('stdout_record','process_record'):
            record = row[name]; target = Path(record['path']).resolve()
            if hashes.get(target) != record['sha256'].upper():
                raise ValueError('completed tracing unit record is not direct-parent manifest-bound')
        _validate_completed_unit(row,plan,unit,collect=collect_tracing_logs)
        reused.append(unit['key'])
    return dict(reused_unit_keys=reused,index=index,index_path=str(path),manifest=manifest,
                predecessor_run_dir=str(manifest_path.parent), batch_counts=batch_counts)


def prepare_tracing_recovery(plan, recovery_reference, *, output_dir):
    """Revalidate actual completion, then invoke the sole whole-unit planner."""
    inspected = inspect_tracing_recovery(plan,recovery_reference)
    reused = set(inspected['reused_unit_keys'])
    units = [WholeUnitReplayUnit(row['key'],
        (Path(inspected['index_path']),Path(row['stdout_record']['path']),Path(row['process_record']['path']))
        if row['key'] in reused else (Path('not-read-incomplete-'+row['key']),),row['key'] in reused)
        for row in inspected['index']['units']]
    replay = build_whole_unit_replay_plan(predecessor_run_dir=Path(inspected['predecessor_run_dir']),
        output_dir=Path(output_dir),units=units)
    return inspected,replay


def prepare_tracing_recovery_for_session(session, plan, recovery_reference, *, output_dir):
    """Hold the predecessor through the existing session/Store lifetime before replay."""
    from msplatform.execution.owner import current_managed_native_store
    from msplatform.results.simion_tracing_units import select_tracing_recovery_records
    scope = current_managed_native_store()
    if scope is not None:
        from msplatform.execution.native_source_guard import guard_tracing_recovery
        from msplatform.applications.simion_source_admission import guard_simion_native_source
        scope['lifetime'].enter_context(guard_tracing_recovery(scope['store'], recovery_reference,
            raw_root=session.context.workspace/'artifacts', source_guard=guard_simion_native_source,
            recovery_reader=select_tracing_recovery_records))
    recovery, replay = prepare_tracing_recovery(plan, recovery_reference, output_dir=output_dir)
    if scope is None:
        from msplatform.applications.simion_model_execution import _protected_source
        _protected_source(session,recovery_reference,required_paths=[recovery['index_path'],
            *[row[name]['path'] for row in recovery['index']['units'] if row['complete'] for name in ('stdout_record','process_record')]])
    return recovery, replay
