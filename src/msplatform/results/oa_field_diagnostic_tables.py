"""Canonical recorded OA field-diagnostic tables and cold reads."""
from contextlib import contextmanager
import json
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.analysis.detector_census import PARTICLE_COLUMNS
from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record
from msplatform.io.strict_json import load_json_object

_PARTICLE_FIELDS = (*PARTICLE_COLUMNS, 'ObservationStatus')
_STRINGS = {'Mode', 'Distribution', 'ObservationStatus'}
_INTS = {'Ion'}
_OPTIONAL = {'TofUs', 'InstrumentTimeUs', 'XMm', 'YMm', 'RadiusMm', 'ZmaxMm'}
_METRIC_STRINGS = ('DiagnosticMethod', 'TofTimeReference', 'PeakStatus', 'Mode', 'Distribution', 'Log', 'analysis_metadata')
_METRIC_COUNTS = ('Emitted', 'Crossed', 'Unobserved', 'Hit')
_METRIC_FLOATS = ('EfficiencyPct', 'MeanTofUs', 'StdTofNs', 'GaussianProxyFwhmTofNs',
    'GaussianProxyTimeEquivalentResolution', 'AllCrossingStdTofNs', 'MaxHitRadiusMm', 'MaxCrossingRadiusMm',
    'MeanZmaxMm', 'CorrTofX0', 'CorrTofY0', 'CorrTofZ0', 'CorrTofEnergy', 'CorrRadiusX0',
    'CorrRadiusY0', 'CorrRadiusZ0', 'CorrRadiusEnergy', 'HitMeanZ0Mm', 'MissMeanZ0Mm',
    'HitMeanEnergyEv', 'MissMeanEnergyEv')


def _schema(kind):
    if kind == 'particles':
        fields = [pa.field(name, pa.string() if name in _STRINGS else pa.bool_() if name == 'Hit'
                  else pa.int64() if name in _INTS else pa.float64(), nullable=name in _OPTIONAL)
                  for name in _PARTICLE_FIELDS]
    elif kind == 'matrix':
        fields = ([pa.field(name, pa.string(), nullable=False) for name in _METRIC_STRINGS]
                  + [pa.field('ResolutionClaim', pa.bool_(), nullable=False)]
                  + [pa.field(name, pa.int64(), nullable=False) for name in _METRIC_COUNTS]
                  + [pa.field(name, pa.float64(), nullable=True) for name in _METRIC_FLOATS])
    else:
        raise ValueError('unknown OA field diagnostic table')
    return pa.schema(fields, metadata={b'msplatform': json.dumps({
        'schema_version': 1, 'kind': 'oa_field_diagnostic_' + kind,
        'units': {'position': 'mm', 'time': 'us', 'time_width': 'ns', 'energy': 'eV',
                  'mass': 'u', 'particle_id': '1'},
        'time_reference': 'particle_birth'}, sort_keys=True).encode()})


def _validate(table, kind):
    import math
    if not table.schema.equals(_schema(kind), check_metadata=True):
        raise ValueError('OA field diagnostic table schema differs')
    for batch in table.to_batches(max_chunksize=4096):
        for row in batch.to_pylist():
            if any(row[field.name] is None for field in batch.schema if not field.nullable):
                raise ValueError('OA field diagnostic has missing required data')
            if any(not math.isfinite(value) for value in row.values() if isinstance(value, float)):
                raise ValueError('OA field diagnostic has nonfinite values')
            if kind == 'particles' and (row['Ion'] <= 0 or row['ObservationStatus'] not in ('recorded_crossing', 'not_observed')
                    or row['ObservationStatus'] == 'not_observed' and row['Hit']):
                raise ValueError('OA field particle observation differs')


def write_particle_table(path, frame):
    if tuple(frame.columns) != _PARTICLE_FIELDS:
        raise ValueError('OA field particle columns differ')
    table = pa.Table.from_pandas(frame, schema=_schema('particles'), preserve_index=False)
    table = table.replace_schema_metadata(_schema('particles').metadata)
    _validate(table, 'particles')
    ids = table['Ion'].to_pylist()
    if ids != sorted(set(ids)):
        raise ValueError('OA field particle IDs must be unique and ordered')
    with Path(path).open('xb') as stream:
        pq.write_table(table, stream)
    return dict(file_record(Path(path)), kind='particles', rows=table.num_rows)


def write_matrix_table(path, rows):
    values = [{**{name: (json.dumps(row[name], sort_keys=True, allow_nan=False) if name == 'analysis_metadata' else row[name])
                  for name in _METRIC_STRINGS}, 'ResolutionClaim': row['ResolutionClaim'],
               **{name: row[name] for name in (*_METRIC_COUNTS, *_METRIC_FLOATS)}} for row in rows]
    table = pa.Table.from_pylist(values, schema=_schema('matrix'))
    _validate(table, 'matrix')
    with Path(path).open('xb') as stream:
        pq.write_table(table, stream)
    return dict(file_record(Path(path)), kind='matrix', rows=table.num_rows)


@contextmanager
def open_report_table(summary_record, table_name, *, batch_size=4096):
    """Authenticate a published summary and its selected exact table."""
    validate_file_record(summary_record, 'OA field diagnostic summary')
    with guarded_input_records((summary_record,)):
        path = Path(summary_record['path']).resolve(strict=True)
        summary = load_json_object(path)
        if (path.name != 'summary.json' or type(summary.get('schema_version')) is not int
                or summary['schema_version'] != 2 or summary.get('status') != 'success'
                or summary.get('role') not in ('oa_tof_field_sweep_summary', 'oa_tof_ideal_field_matrix_summary')):
            raise ValueError('unsupported OA field diagnostic summary')
        tables = summary.get('tables')
        if not isinstance(tables, dict) or table_name not in tables:
            raise ValueError('unknown OA field diagnostic table')
        record = dict(tables[table_name]); validate_file_record(record, 'OA field diagnostic table')
        relative = Path(record['path'])
        if relative.is_absolute() or len(relative.parts) != 2 or relative.parts[0] != 'results' or '..' in relative.parts:
            raise ValueError('OA field table path differs')
        expected = 'ideal_field_matrix_summary.parquet' if table_name == 'matrix' else (
            table_name.removeprefix('particles:') + '_particles.parquet')
        if (table_name != 'matrix' and not table_name.startswith('particles:')) or relative.name != expected:
            raise ValueError('OA field table selection differs')
        target = (path.parent / relative).resolve(strict=True)
        if target.parent != (path.parent / 'results').resolve():
            raise ValueError('OA field table escapes publication')
        record['path'] = str(target)
        kind = 'matrix' if table_name == 'matrix' else 'particles'
        if record.get('kind') != kind or type(record.get('rows')) is not int or record['rows'] < 1:
            raise ValueError('OA field table declaration differs')
        with guarded_input_records((record,)), pq.ParquetFile(target) as parquet:
            if parquet.metadata.num_rows != record['rows'] or not parquet.schema_arrow.equals(_schema(kind), check_metadata=True):
                raise ValueError('OA field table schema or rows differ')
            last_id = 0
            for batch in parquet.iter_batches(batch_size=batch_size):
                _validate(pa.Table.from_batches([batch], schema=parquet.schema_arrow), kind)
                if kind == 'particles':
                    ids = batch.column('Ion').to_pylist()
                    if ids and (ids[0] <= last_id or ids != sorted(set(ids))):
                        raise ValueError('OA field particle IDs must be unique and ordered')
                    if ids:
                        last_id = ids[-1]
            yield parquet.schema_arrow, parquet.iter_batches(batch_size=batch_size)
