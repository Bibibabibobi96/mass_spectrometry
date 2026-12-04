"""SIMION ordinal packet transport, executable identity and native unit facts."""
from __future__ import annotations
import copy
import json
from pathlib import Path
from msplatform.io.manifest_records import file_record, verify_record


def partition_tracing_units(plan, *, unit_size=None, reused_unit_keys=()):
    """Slice insertion-order source ordinals, preserving every scientific ID."""
    count = len(plan['rows'])
    if unit_size is not None and (type(unit_size) is not int or unit_size <= 0):
        raise ValueError('tracing unit_size must be a positive integer')
    size = unit_size if unit_size is not None else max(count, 1)
    units = []
    for index, start in enumerate(range(0, count, size), 1):
        high = min(start+size, count)
        key = f'unit_{index:04d}'
        names = (['build_tracing_iob','verify_tracing_iob','tracing_fly'] if unit_size is None
                 else [f'{name}__{key}' for name in ('build_tracing_iob','verify_tracing_iob','tracing_fly')])
        units.append(dict(key=key,index=index,source_row_range=[start+1,high],
            expected_particle_ids=[row['particle_id'] for row in plan['rows'][start:high]],
            operation_ids=names,scheduler_batch=dict(index=index,count=high-start,
                particle_id_min=start+1,particle_id_max=high,simion_particle_id_offset=start)))
    reused = set(reused_unit_keys)
    if len(reused) != len(tuple(reused_unit_keys)) or not reused <= {unit['key'] for unit in units}:
        raise ValueError('tracing reused unit keys differ from the frozen ordinal partition')
    operations, dependencies = [], {}
    for unit in units:
        unit['action'] = 'reuse' if unit['key'] in reused else 'replay'
        if unit['action'] == 'replay':
            build, verify, fly = unit['operation_ids']
            operations.extend((build,verify,fly))
            dependencies.update({verify:[build],fly:[verify]})
    return dict(units=units,unit_size=unit_size,expected_operation_ids=operations,operation_dependencies=dependencies)


def slice_tracing_plan(plan, unit):
    """Only native execution rows/events are sliced; provenance mother stays full."""
    result = copy.deepcopy(plan)
    low, high = unit['source_row_range']
    result['rows'] = result['rows'][low-1:high]
    result['native_source_rows'] = result['native_source_rows'][low-1:high]
    ids = set(unit['expected_particle_ids'])
    result['propagation']['consumed_plane_events'] = [event for event in result['propagation']['consumed_plane_events']
                                                    if event['particle_id'] in ids]
    return result


def require_tracing_executable_identity(plan, recovery, executable):
    """Bind native replay to the actual binary; pure reuse needs no tool.

    Paths are deployment details. A partial replay may combine completed units
    only when their recorded binary bytes match the newly selected executable.
    Historical missing identity stays unknown on read-only/complete reuse.
    """
    previous = recovery['index'].get('native_executable_identity') if recovery else None
    if not plan['expected_operation_ids']:
        return copy.deepcopy(previous)
    if executable is None or not Path(executable).is_file():
        raise ValueError('tracing executable identity requires the selected native executable')
    record = file_record(Path(executable),'solver_native_binary')
    selected = {key:record[key] for key in ('bytes','sha256')}
    if recovery and recovery['reused_unit_keys']:
        if previous is None:
            raise ValueError('tracing predecessor executable identity is missing for partial replay')
        if previous != selected:
            raise ValueError('tracing predecessor executable identity differs for partial replay')
    return selected


def _validate_completed_unit(row, plan, unit):
    from msplatform.adapters.simion.tracing_collection import collect_tracing_logs
    from msplatform.adapters.simion.native_completion import require_one_fly_completion
    for key in ('stdout_record','process_record'):
        verify_record('completed tracing unit '+key,row[key])
    receipt = json.loads(Path(row['process_record']['path']).read_text(encoding='utf-8-sig'))
    observed, release = receipt.get('observation'),receipt.get('host_release')
    if (not isinstance(observed,dict) or observed.get('exit_code') != 0
            or observed.get('resource_budget_exceeded') is True
            or any(type(observed.get(key)) is not int or observed[key] <= 0
                   for key in ('root_process_id','root_process_started_at_utc_ticks'))
            or not isinstance(release,dict) or release.get('error') is not None
            or release.get('inherited') is not False or not release.get('token')
            or release.get('result') != dict(status='released',token=release['token'])):
        raise ValueError('tracing unit lacks natural successful exit and released actual owner')
    stdout = Path(row['stdout_record']['path'])
    with stdout.open(encoding='utf-8-sig') as stream:
        require_one_fly_completion(stream)
    subset = slice_tracing_plan(plan,unit)
    batch = dict(source_row_range=[1,len(subset['rows'])],expected_particle_ids=unit['expected_particle_ids'],
                 build_metadata=row['build_metadata'])
    strict = (plan['flight'].get('tracing_kind') in {'ip_mr','neutral_sampled'}
              or plan['flight'].get('oa_focus_runtime') is not None
              or (plan['flight'].get('tracing_kind') == 'rf_ip' and plan['flight'].get('original_birth_si') is True))
    return collect_tracing_logs([stdout],source_rows={item['particle_id']:item for item in subset['rows']},
        source_provenance=plan['source_provenance'],flight=plan['flight'],batches=[batch],
        cohort_scope='partition' if strict else 'complete')


def tracing_native_source_paths(plan):
    """Select only actual SIMION renderer/resource roles for this native plan."""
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
    if plan['flight'].get('oa_focus_runtime') is not None: names += ('oa_focus_observer.lua',)
    if plan['flight'].get('has_hs1'): names += ('collision_hs1_gas.lua','rf_ip_gas_selection.lua','rf_ip_tracing_hs1.lua')
    if plan.get('scalar_field_basis') is not None:
        composer = ('split_scalar_field.lua' if plan['scalar_field_basis'].get('role') == 'split_off_on_scalar_binding'
                    else 'generic_scalar_field.lua' if plan['flight'].get('tracing_kind') in {'ip_mr', 'neutral_sampled'} else 'carrier_rf_pulse_scalar_field.lua')
        names += ('scalar_field_adapter.lua', composer)
    names += ('native_terminal_recording.lua',)
    resources = {name:native_resource_path(name) for name in names}
    sources = Path(__file__).parent
    resources['terminal_facts.py'] = sources.parent.parent / 'results' / 'terminal_facts.py'
    for name in ('terminal_recording.py', 'tracing_program.py', 'trajectory_quality.py', 'tracing_execution.py'):
        resources[name] = sources / name
    resources['native_run_path.lua'] = resource_path('native_run_path.lua')
    resources['adapters/simion/tracing_units.py'] = Path(__file__)
    if plan['flight'].get('tracing_kind') in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'}:
        resources['rf_tracing_collection.py'] = sources / 'rf_tracing_collection.py'
        resources['rf_tracing_program.py'] = sources / 'rf_tracing_program.py'
        resources['adapters/simion/tracing_workbench.py'] = sources / 'tracing_workbench.py'
    resources['tracing_collection.py'] = Path(__file__).with_name('tracing_collection.py')
    if plan['flight'].get('tracing_kind') not in {'independent_rf','independent_oa','rf_ip','ip_mr','static_world','neutral_sampled'}:
        resources['results/flight_census.py'] = Path(__file__).resolve().parents[2] / 'results/flight_census.py'
    resources['adapters/simion/tracing_observations.py'] = Path(__file__).with_name('tracing_observations.py')
    if plan['observations'].get('native_field_observation') is not None:
        resources['adapters/simion/tracing_field_observation.py'] = Path(__file__).with_name('tracing_field_observation.py')
    return resources
