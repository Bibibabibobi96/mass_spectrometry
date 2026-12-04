"""Read exact manifest-bound current and sealed historical SIMION unit indices."""
from __future__ import annotations
import json
from pathlib import Path


_TRACING_UNIT_INDEX_FORMATS = {
    'tracing_units.json': (2, 'simion_tracing_units'),
    'tracking_units.json': (1, 'simion_tracking_units'),
}


def _tracing_unit_index_record(manifest):
    records = [*manifest.get('inputs', {}).values(), *manifest.get('outputs', [])]
    indices = [row for row in records if isinstance(row, dict) and isinstance(row.get('path'), str)
               and Path(row['path']).name in _TRACING_UNIT_INDEX_FORMATS
               and Path(row['path']).parent.name == 'logs']
    if len(indices) != 1:
        raise ValueError('predecessor requires exactly one manifest-bound current or legacy tracing units output')
    return indices[0]


def _read_tracing_unit_index(index_record):
    version, role = _TRACING_UNIT_INDEX_FORMATS[Path(index_record['path']).name]
    index = json.loads(Path(index_record['path']).read_text(encoding='utf-8-sig'))
    if (not isinstance(index, dict) or type(index.get('schema_version')) is not int
            or index['schema_version'] != version or index.get('role') != role
            or not isinstance(index.get('units'), list)):
        raise ValueError(f'tracing unit index must match its exact SIMION v{version} filename, role and schema')
    return index


def select_tracing_recovery_records(manifest, *, hold_records=None):
    """Hold before parsing a current v2 or exact legacy v1 SIMION unit index."""
    index_record = _tracing_unit_index_record(manifest)
    if hold_records is not None:
        hold_records([index_record])
    index = _read_tracing_unit_index(index_record)
    immutable = index.get('immutable_inputs')
    if not isinstance(immutable, list) or not immutable:
        raise ValueError('stopped predecessor lacks its explicit unit input closure')
    needed = list(immutable)
    for row in index['units']:
        if not isinstance(row, dict) or type(row.get('complete')) is not bool:
            raise ValueError('stopped predecessor has invalid unit completion facts')
        if row['complete']:
            needed.extend([row['stdout_record'], row['process_record']])
    if hold_records is not None:
        hold_records(needed)
    return [index_record, *needed]
