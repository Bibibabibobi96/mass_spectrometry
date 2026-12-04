"""Typed COMSOL finite-pulse evidence and its explicit private wire decoder."""
from __future__ import annotations

import csv
from decimal import Decimal, InvalidOperation
import json
import math
from pathlib import Path
import struct

from msplatform.contracts.particle_state import binary64_serialization_close

FIELDS = ('x_mm', 'y_mm', 'z_mm', 'vx_m_per_s', 'vy_m_per_s', 'vz_m_per_s')
COLUMNS = ('particle_id', 'native_particle_index', 'instrument_time_us', *FIELDS,
           'state_present', 'solver_raw_status', 'solver_stop_time_us')
FILENAME = 'paired_pulse_observations.parquet'


def _wire_rows(path: Path, columns: tuple[str, ...]):
    with path.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != columns:
            raise ValueError('COMSOL pulse wire columns differ')
        for row in reader:
            if None in row or any(value is None for value in row.values()):
                raise ValueError('COMSOL pulse wire row width differs')
            yield row


def _native_rows(path: Path) -> list[dict]:
    rows = []
    for wire in _wire_rows(path, COLUMNS):
        try:
            pid = Decimal(wire['particle_id'])
        except InvalidOperation as error:
            raise ValueError('COMSOL pulse particle ID differs') from error
        if (not pid.is_finite() or pid != pid.to_integral_value() or not 0 < pid <= 2**53
                or wire['state_present'] not in ('0', '1')):
            raise ValueError('COMSOL pulse identity or presence differs')
        rows.append({column: int(pid) if column == 'particle_id' else wire[column] == '1'
                     if column == 'state_present' else float(wire[column]) for column in COLUMNS})
    return rows


def _schema(frame: str):
    import pyarrow as pa

    if not isinstance(frame, str) or not frame:
        raise ValueError('COMSOL pulse observation frame is required')
    units = dict(instrument_time_us='us', solver_stop_time_us='us',
                 **dict.fromkeys(FIELDS[:3], 'mm'), **dict.fromkeys(FIELDS[3:], 'm/s'))
    meta = dict(schema_version=1, role='paired_pulse_comsol_observations',
                particle_tracer='comsol', coordinate_frame=frame, clock_basis='instrument', units=units)
    types = {'particle_id': pa.int64(), 'state_present': pa.bool_()}
    return pa.schema([pa.field(name, types.get(name, pa.float64()), nullable=False) for name in COLUMNS],
                     metadata={b'msplatform': json.dumps(meta, sort_keys=True).encode('utf-8')})


def _validate(rows: list[dict], plan: dict, *, base_dir: Path, historical: bool = False) -> list[dict]:
    from msplatform.io.paired_pulse_source_table import read_source_table

    if historical:
        from msplatform.io.manifest_records import record_path, verify_record
        if plan.get('schema_version') != 2 or 'source_table' in plan:
            raise ValueError('historical pulse source identity differs')
        verify_record('historical pulse source', plan['source_csv'], base_dir=base_dir)
        source_fields = ('particle_id', 'mass_amu', 'charge_state', *FIELDS, 'kinetic_energy_eV')
        source_rows = list(_wire_rows(record_path(plan['source_csv'], base_dir=base_dir), source_fields))
    else:
        if plan.get('schema_version') != 3 or 'source_csv' in plan:
            raise ValueError('current pulse source identity differs')
        source_rows = read_source_table(plan['source_table'], frame_id=plan['frame_id'],
            clock_epoch_id=plan['clock_epoch_id'], source_time_us=plan['source_time_us'],
            expected_particle_ids=plan['selected_particle_ids'], base_dir=base_dir)
    source = {int(row['particle_id']): row for row in source_rows}
    times = plan['observation_times_us']
    selected = plan['selected_particle_ids']
    if (len(source) != len(source_rows) or len(selected) != len(source) or set(selected) != set(source)
            or not times or times[0] != plan['source_time_us'] or len(rows) != len(source) * len(times)):
        raise ValueError('COMSOL pulse trajectory and original cohort differ')
    grouped = {pid: [] for pid in selected}
    for row in rows:
        if row['particle_id'] not in grouped:
            raise ValueError('COMSOL pulse has a foreign particle')
        grouped[row['particle_id']].append(row)
    indices, initial = set(), []
    for pid, cohort in grouped.items():
        if len(cohort) != len(times) or any(not binary64_serialization_close(row['instrument_time_us'], t)
                                           for row,t in zip(cohort,times,strict=True)):
            raise ValueError('COMSOL pulse trajectory clock or coverage differs')
        first = cohort[0]
        index = first['native_particle_index']
        if (not index.is_integer() or index <= 0 or index in indices
                or any(math.isfinite(row['native_particle_index']) and row['native_particle_index'] != index for row in cohort)
                or not first['state_present']
                or any(not binary64_serialization_close(first[key], float(source[pid][key])) for key in FIELDS)):
            raise ValueError('COMSOL pulse initial observation differs from original source')
        indices.add(index)
        initial.append(first)
    return initial


def _same_observation(left: dict, right: dict) -> bool:
    return all((left[key] == right[key]) if key in ('particle_id','state_present') else
               (math.isnan(left[key]) and math.isnan(right[key])) or struct.pack('d', left[key]) == struct.pack('d', right[key])
               for key in COLUMNS)


def write_from_wire(wire: Path, target: Path, plan: dict, *, base_dir: Path,
                    historical_initial: Path | None = None) -> None:
    """Decode one native wire; any explicitly supplied legacy initial table must match."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    rows = _native_rows(wire)
    initial = _validate(rows, plan, base_dir=base_dir, historical=historical_initial is not None and plan.get('schema_version') == 2)
    if historical_initial is not None:
        old = _native_rows(historical_initial)
        old_by_id = {row['particle_id']: row for row in old}
        if (len(old) != len(initial) or len(old_by_id) != len(old)
                or any(row['particle_id'] not in old_by_id or
                       not _same_observation(row, old_by_id[row['particle_id']]) for row in initial)):
            raise ValueError('historical COMSOL pulse initial table differs from native first frames')
    schema = _schema(plan['frame_id'])
    with target.open('xb') as stream:
        pq.write_table(pa.Table.from_pylist(rows, schema=schema), stream, compression='zstd')


def read_observations(path: Path, plan: dict, *, base_dir: Path) -> list[dict]:
    """Read the exact typed observation format and validate the frozen initial cohort."""
    import pyarrow.parquet as pq

    with path.open('rb') as stream:
        parquet = pq.ParquetFile(stream)
        if not parquet.schema_arrow.equals(_schema(plan['frame_id']), check_metadata=True):
            raise ValueError('COMSOL pulse typed observation schema/frame differs')
        table = parquet.read()
    if not table.num_rows or any(column.null_count for column in table.columns):
        raise ValueError('COMSOL pulse typed observation cells cannot be null')
    rows = table.to_pylist()
    _validate(rows, plan, base_dir=base_dir)
    return rows


def comparison_rows(path: Path, plan: dict, *, base_dir: Path):
    """Project typed data to the unchanged analysis row convention."""
    for row in read_observations(path, plan, base_dir=base_dir):
        yield {key: str(int(value)) if key == 'state_present' else str(value) if key == 'particle_id'
               else 'NaN' if math.isnan(value) else format(value, '.17g') for key, value in row.items()}
