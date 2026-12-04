"""Typed comparison tables for recorded OA peak analyses."""
from __future__ import annotations

import json
from contextlib import contextmanager
from pathlib import Path
from typing import Mapping

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, guarded_input_records

_PRODUCTS = {
    'spectra': ('comparison_spectra.parquet', 'oa_peak_comparison_spectra'),
    'landing': ('detector_landing_particles.parquet', 'oa_peak_detector_landing'),
    'fits': ('source_mapping_fits.parquet', 'oa_peak_source_mapping_fits'),
}


def _columns(product, left, right, paired):
    if not isinstance(left, str) or not isinstance(right, str) or not left or not right or left == right:
        raise ValueError('comparison labels must be distinct nonempty strings')
    if product == 'spectra':
        names = ['standardized_grid', f'{left}_density', f'{right}_density',
                 f'{left}_intensity_normalized', f'{right}_intensity_normalized']
    elif product == 'fits':
        names = ['initial_z_mm', f'{left}_quadratic_fit_tof_us', f'{right}_quadratic_fit_tof_us',
                 f'{right}_minus_{left}_fit_tof_ns']
    elif product == 'landing' and paired is True:
        names = ['particle_id', f'{left}_detector_x_mm', f'{left}_detector_y_mm',
                 f'{right}_detector_x_mm', f'{right}_detector_y_mm', 'paired_landing_distance_mm']
    elif product == 'landing' and paired is False:
        names = ['particle_id', 'detector_x_mm', 'detector_y_mm', 'solver']
    else:
        raise ValueError('invalid comparison table selection')
    if len(set(names)) != len(names):
        raise ValueError('comparison labels produce duplicate columns')
    return names


def _units(product, left, right, paired):
    units = {}
    for name in _columns(product, left, right, paired):
        units[name] = ('1' if name in {'particle_id', 'solver', 'standardized_grid'} or 'intensity_normalized' in name or name.endswith('_density')
                       else 'mm' if name.endswith('_mm') else 'us' if name.endswith('_us') else 'ns')
    return units


def _schema(product, left, right, paired):
    return pa.schema([pa.field(name, pa.int64() if name == 'particle_id' else
                               pa.string() if name == 'solver' else pa.float64(), nullable=False)
                      for name in _columns(product, left, right, paired)])


def write_comparison_table(directory, product, frame, *, left_label, right_label, paired=None):
    """Publish the actual calculated columns once, preserving order and NaN."""
    schema = _schema(product, left_label, right_label, paired)
    if list(frame.columns) != schema.names or frame.empty:
        raise ValueError('comparison table columns or rows differ')
    arrays = []
    for field in schema:
        values = frame[field.name].to_numpy()
        if field.name == 'particle_id':
            if values.dtype.kind not in 'iu' or (values <= 0).any():
                raise ValueError('comparison particle IDs must be positive integers')
        elif field.name == 'solver':
            if not set(values).issubset({left_label, right_label}):
                raise ValueError('comparison solver labels differ')
        elif values.dtype.kind not in 'iuf' or np.isinf(values).any():
            raise ValueError('comparison values must be numeric and not infinite')
        arrays.append(pa.array(values, type=field.type, from_pandas=False, safe=True))
    filename, kind = _PRODUCTS[product]
    metadata = {'schema_version': 1, 'kind': kind, 'product': product,
                'left_label': left_label, 'right_label': right_label, 'paired': paired,
                'nan_policy': 'preserve_nan', 'units': _units(product, left_label, right_label, paired)}
    schema = schema.with_metadata({b'msplatform': json.dumps(metadata, sort_keys=True).encode()})
    table = pa.Table.from_arrays(arrays, schema=schema)
    path = directory / filename
    pq.write_table(table, path)
    return dict(file_record(path, recorded_path=Path(filename)), schema_version=1,
                kind=kind, status='complete', rows=table.num_rows,
                left_label=left_label, right_label=right_label, paired=paired)


@contextmanager
def _open_comparison_table(directory: Path, reference: Mapping, *, product: str, batch_size: int):
    if type(batch_size) is not int or batch_size < 1:
        raise ValueError('batch_size must be a positive integer')
    if product not in _PRODUCTS or not isinstance(reference, Mapping):
        raise ValueError('invalid comparison product')
    filename, kind = _PRODUCTS[product]
    if (type(reference.get('schema_version')) is not int or reference['schema_version'] != 1
            or reference.get('kind') != kind or reference.get('status') != 'complete'
            or reference.get('path') != filename or type(reference.get('rows')) is not int
            or reference['rows'] <= 0):
        raise ValueError('invalid comparison product reference')
    left, right, paired = reference.get('left_label'), reference.get('right_label'), reference.get('paired')
    if product != 'landing' and paired is not None:
        raise ValueError('invalid comparison product pairing')
    schema = _schema(product, left, right, paired)
    path = directory / filename
    with guarded_input_records((dict(reference, path=str(path)),)) as verify:
        parquet = pq.ParquetFile(path)
        try:
            actual_schema = parquet.schema_arrow
            metadata = json.loads((actual_schema.metadata or {}).get(b'msplatform', b'{}'))
            expected = {'schema_version': 1, 'kind': kind, 'product': product,
                        'left_label': left, 'right_label': right, 'paired': paired,
                        'nan_policy': 'preserve_nan', 'units': _units(product, left, right, paired)}
            if (not actual_schema.equals(schema, check_metadata=False) or metadata != expected
                    or parquet.metadata.num_rows != reference['rows']):
                raise ValueError('comparison product schema, metadata or rows differ')
            def validated_batches():
                count = 0
                for batch in parquet.iter_batches(batch_size=batch_size):
                    for field, column in zip(schema, batch.columns, strict=True):
                        if column.null_count:
                            raise ValueError('comparison product contains nulls')
                        if field.name == 'particle_id':
                            if (column.to_numpy() <= 0).any():
                                raise ValueError('comparison particle IDs must be positive integers')
                        elif field.name == 'solver':
                            if not set(column.to_pylist()).issubset({left, right}):
                                raise ValueError('comparison solver labels differ')
                        elif np.isinf(column.to_numpy()).any():
                            raise ValueError('comparison values must not be infinite')
                    count += batch.num_rows
                    yield batch
                if count != reference['rows']:
                    raise ValueError('comparison product row count differs')
                verify()
            batches = validated_batches()
            yield actual_schema, batches
            # A partial reader cannot bypass full validation of the saved product.
            for _ in batches:
                pass
            verify()
        finally:
            parquet.close()


def read_comparison_table(directory: Path, reference: Mapping, *, product: str):
    """Materialize the verified typed product for direct cold queries."""
    with _open_comparison_table(directory, reference, product=product, batch_size=65536) as (schema, batches):
        return pa.Table.from_batches(list(batches), schema=schema)


_REPORT_FIELDS = {'spectra': 'comparison_spectra_product', 'landing': 'detector_landing_product',
                  'fits': 'source_mapping_fits_product'}


@contextmanager
def open_report_comparison_table(report_path: Path, *, product: str, batch_size: int):
    """Hold report and full-record table identity while iterating validated batches."""
    if report_path.name != 'comparison_metrics.json' or product not in _REPORT_FIELDS:
        raise ValueError('expected a comparison report and known product')
    report_record = file_record(report_path, 'required_evidence')
    with guarded_input_records((report_record,)) as verify:
        report = json.loads(report_path.read_text(encoding='utf-8'))
        verify()
        reference = report.get(_REPORT_FIELDS[product]) if isinstance(report, dict) else None
        if not isinstance(reference, dict):
            raise ValueError('selected comparison table is unavailable')
        with _open_comparison_table(report_path.parent, reference, product=product, batch_size=batch_size) as opened:
            yield opened
        verify()


def read_report_comparison_table(report_path: Path, *, product: str):
    """Materialize a protected comparison report product for direct cold queries."""
    with open_report_comparison_table(report_path, product=product, batch_size=65536) as (schema, batches):
        return pa.Table.from_batches(list(batches), schema=schema)
