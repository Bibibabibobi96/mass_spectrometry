"""SIMION ordinal packet transport, executable identity and native unit facts."""
from __future__ import annotations
import copy
import json
from pathlib import Path
from msplatform.io.manifest_records import file_record, verify_record


def partition_tracing_units(plan, *, unit_size=None, batch_counts=(), reused_unit_keys=()):
    """Slice insertion-order source ordinals, preserving every scientific ID."""
    count = len(plan['rows'])
    if unit_size is not None and (type(unit_size) is not int or unit_size <= 0):
        raise ValueError('tracing unit_size must be a positive integer')
    if batch_counts:
        if (unit_size is not None or any(type(size) is not int or size <= 0 for size in batch_counts)
                or sum(batch_counts) != count):
            raise ValueError('tracing batch counts must cover the original cohort exactly')
        unit_size = max(batch_counts)
    else:
        size = unit_size if unit_size is not None else max(count, 1)
        batch_counts = (min(size, count-start) for start in range(0, count, size))
    units = []
    start = 0
    for index, size in enumerate(batch_counts, 1):
        high = start+size
        key = f'unit_{index:04d}'
        names = (['build_tracing_iob','verify_tracing_iob','tracing_fly'] if unit_size is None
                 else [f'{name}__{key}' for name in ('build_tracing_iob','verify_tracing_iob','tracing_fly')])
        units.append(dict(key=key,index=index,source_row_range=[start+1,high],
            expected_particle_ids=[row['particle_id'] for row in plan['rows'][start:high]],
            operation_ids=names,scheduler_batch=dict(index=index,count=high-start,
                particle_id_min=start+1,particle_id_max=high,simion_particle_id_offset=start)))
        start = high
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


def tracing_index_rows(units):
    return [dict(key=unit['key'], source_row_range=unit['source_row_range'],
                 expected_particle_ids=unit['expected_particle_ids'], complete=False) for unit in units]


def record_tracing_unit_exit(row, plan, unit, *, collect):
    """Seal a completed unit only from its own Fly and release receipts."""
    process = Path(row['process_record']['path'])
    if not process.is_file():
        return False
    receipt = json.loads(process.read_text(encoding='utf-8-sig'))
    if receipt.get('observation', {}).get('exit_code') != 0:
        return False
    candidate = dict(row, stdout_record=file_record(Path(row['stdout_record']['path']), 'required_evidence'),
                     process_record=file_record(process, 'required_evidence'), complete=True)
    _validate_completed_unit(candidate, plan, unit, collect=collect)
    row.update(candidate)
    return True


def _validate_completed_unit(row, plan, unit, *, collect):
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
    strict = (plan['flight'].get('tracing_kind') in {'ip_mr','neutral_sampled','assembly_pulse'}
              or plan['flight'].get('oa_focus_runtime') is not None
              or (plan['flight'].get('tracing_kind') == 'rf_ip' and plan['flight'].get('original_birth_si') is True))
    return collect([stdout],source_rows={item['particle_id']:item for item in subset['rows']},
        source_provenance=plan['source_provenance'],flight=plan['flight'],batches=[batch],
        cohort_scope='partition' if strict else 'complete')
