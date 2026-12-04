"""Read exact sealed OA field diagnostic layouts without selecting a native source."""
from __future__ import annotations

import json
from pathlib import Path

from msplatform.contracts.field_intervention import resolve_field_selector, IDEAL_MATRIX_CASES, IDEAL_MATRIX_DISTRIBUTIONS

def _current_case_logs(source, ids):
    """Explicit v2 operation binding; old frozen log layouts remain unchanged."""
    ordinals = source.config.get('case_log_ordinals')
    if (not isinstance(ordinals, dict) or set(ordinals) != set(ids)
            or any(type(value) is not int or value < 1 for value in ordinals.values())
            or len(set(ordinals.values())) != len(ids)):
        raise ValueError('recorded field diagnostic case operation map differs')
    request = source.input('execution_request')
    execution = json.loads(Path(request['path']).read_text(encoding='utf-8-sig'))
    operations = execution.get('expected_operation_ids', [])
    if any(ordinal > len(operations) or operations[ordinal-1] != 'fly_'+name for name, ordinal in ordinals.items()):
        raise ValueError('recorded field diagnostic case operation identity differs')
    return {f'logs/{name}.log':source.output(f'logs/operation_{ordinals[name]:04d}.stdout.log') for name in ids}


def select_sweep_history(source, manifest):
    count = source.config.get('particle_count')
    seed = source.config.get('seed')
    if type(count) is not int or count < 1 or type(seed) is not int:
        raise ValueError('historical diagnostic count or seed differs')
    config_record = source.input('case_config')
    config = json.loads(Path(config_record['path']).read_text(encoding='utf-8-sig'))
    cases = config.get('cases')
    if not isinstance(cases, list) or not cases:
        raise ValueError('historical diagnostic cases are missing')
    ids = []
    for case in cases:
        if not isinstance(case, dict):
            raise ValueError('historical diagnostic case is malformed')
        name = case.get('id')
        if (not isinstance(name, str) or not name.isascii()
                or not name.replace('_', '').isalnum() or name in ids):
            raise ValueError('historical diagnostic case identity differs')
        resolve_field_selector(case.get('selector'))
        ids.append(name)
    records = {'case_config.json': config_record,
               'source_run_manifest.json': manifest,
               'source_run_config.json': dict(source.manifest['run_config'],
                                              path=str(source.root/'run_config.json')),
               'source.ion': source.output(f'simion/oatof_N{count}.ion')}
    layout = source.config.get('case_log_layout')
    if 'case_log_layout' not in source.config:
        records.update({f'logs/{name}.log': source.output(f'logs/{name}.log') for name in ids})
    elif layout == 'run_session_operations_v1':
        records.update({f'logs/{name}.log': source.output(f'logs/operation_{ordinal:04d}.stdout.log')
                        for ordinal, name in enumerate(ids, start=1)})
    elif layout == 'run_session_operations_v2':
        records.update(_current_case_logs(source, ids))
    else:
        raise ValueError('historical field sweep case log layout differs')
    return count, seed, cases, records


def select_matrix_history(source, manifest):
    count, seed = source.config.get('particles'), source.config.get('seed')
    if type(count) is not int or count < 1 or type(seed) is not int:
        raise ValueError('historical ideal-field matrix count or seed differs')
    records = {'source_run_manifest.json': manifest,
               'source_run_config.json': dict(source.manifest['run_config'],
                                              path=str(source.root/'run_config.json'))}
    for distribution, *_ in IDEAL_MATRIX_DISTRIBUTIONS:
        records[f'ions_{distribution}.ion'] = source.output(f'simion/ions_{distribution}_N{count}.ion')
    ids = [f'{distribution}__{mode}' for distribution, mode, _ in IDEAL_MATRIX_CASES]
    if 'case_log_layout' not in source.config:
        records.update({f'logs/{name}.log':source.output(f'logs/{name}.log') for name in ids})
    elif source.config['case_log_layout'] == 'run_session_operations_v2':
        records.update(_current_case_logs(source, ids))
    else:
        raise ValueError('historical ideal-field matrix case log layout differs')
    return count, seed, records
