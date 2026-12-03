"""Sole typed axis/trajectory sample products for OA exported-data comparisons."""
from __future__ import annotations
from contextlib import contextmanager
import json
import re
from pathlib import Path
from collections.abc import Mapping
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record
from msplatform.io.strict_json import load_json_object

AXIS_KIND = 'oa_axis_field_comparison'
TRAJECTORY_KIND = 'oa_trajectory_comparison_samples'
_PRODUCTS = {
    AXIS_KIND: ('axis_field_comparison.parquet', 'axis_field_metrics.json', 'oa_axis_field_comparison'),
    TRAJECTORY_KIND: ('trajectory_comparison_samples.parquet', 'trajectory_metrics.json', 'oa_trajectory_comparison'),
}
_AXIS_REQUIRED = {'region', 'sample_index', 'x_mm', 'y_mm', 'z_mm', 'COMSOL_Ez_V_per_m',
    'SIMION_Ez_V_per_m', 'SIMION_minus_COMSOL_Ez_V_per_m', 'relative_difference_pct',
    'x_mm_SIMION', 'y_mm_SIMION', 'z_mm_SIMION'}
_TRAJECTORY_COLUMNS = ['particle_id', 'time_us', 'x_mm', 'y_mm', 'z_mm', 'vx_mm_us', 'vy_mm_us',
    'vz_mm_us', 'instance', 'event', 'zmax_mm', 'COMSOL_x_mm', 'delta_x_mm', 'COMSOL_y_mm',
    'delta_y_mm', 'COMSOL_z_mm', 'delta_z_mm', 'same_time_position_error_mm', 'phase']
_NULLABLE = {'relative_difference_pct', 'vx_mm_us', 'vy_mm_us', 'vz_mm_us', 'zmax_mm'}
_INTEGERS = {'sample_index', 'particle_id', 'instance'}
_STRINGS = {'region', 'event', 'phase'}
_TIME = {'kind': 'recorded_sample_time', 'unit': 'us', 'clock_qualification': 'unspecified'}
_COORDINATES = 'recorded_export_coordinates_unspecified_frame_qualification'


def _unit(name):
    if name in _STRINGS or name in _INTEGERS:return '1'
    if name == 'relative_difference_pct':return '%'
    if name.endswith('_mm_us'):return 'mm/us'
    if name.endswith('_us'):return 'us'
    if '_V_per_m' in name:return 'V/m'
    if name.startswith('potential_V'):return 'V'
    if '_mm' in name:return 'mm'
    return 'unspecified_export_column'


def _validate_schema(schema, kind):
    if kind not in _PRODUCTS or len(set(schema.names)) != len(schema.names):
        raise ValueError('unsupported OA comparison table kind or duplicate fields')
    if kind == AXIS_KIND and not _AXIS_REQUIRED <= set(schema.names):
        raise ValueError('axis comparison table fields differ')
    if kind == TRAJECTORY_KIND and schema.names != _TRAJECTORY_COLUMNS:
        raise ValueError('trajectory comparison table fields differ')
    for field in schema:
        if field.name in _STRINGS:
            valid = field.type == pa.string()
        elif field.name in _INTEGERS:
            valid = field.type == pa.int64()
        elif kind == TRAJECTORY_KIND:
            valid = field.type == pa.float64()
        elif field.name in _AXIS_REQUIRED:
            valid = field.type in (pa.float64(), pa.int64())
        else:
            valid = field.type in (pa.float64(), pa.int64(), pa.string(), pa.bool_())
        known = kind == TRAJECTORY_KIND or field.name in _AXIS_REQUIRED or field.name in _STRINGS | _INTEGERS
        if not valid or known and field.nullable != (field.name in _NULLABLE):
            raise ValueError('OA comparison field type or nullability differs: '+field.name)


def _validate_identities(identities):
    if not isinstance(identities, Mapping) or not identities:
        raise ValueError('comparison source identities are absent')
    for name, value in identities.items():
        if (not isinstance(name, str) or not name or not isinstance(value, Mapping)
                or set(value) != {'bytes', 'sha256'} or type(value['bytes']) is not int or value['bytes'] < 0
                or not re.fullmatch(r'[0-9a-fA-F]{64}', str(value['sha256']))):
            raise ValueError('comparison source byte identity differs')


def _validate_batch(batch, kind):
    if not batch.num_rows:raise ValueError('OA comparison samples must be nonempty')
    for name, column in zip(batch.schema.names, batch.columns, strict=True):
        if not batch.schema.field(name).nullable and column.null_count:
            raise ValueError('OA comparison required sample is absent: '+name)
        if pa.types.is_floating(column.type) and not np.isfinite(column.drop_null().to_numpy()).all():
            raise ValueError('OA comparison observations must be finite or explicitly unavailable')
    if kind == TRAJECTORY_KIND and (batch.column(batch.schema.get_field_index('particle_id')).to_numpy() <= 0).any():
        raise ValueError('trajectory particle IDs must be positive int64')


def write_comparison_samples(directory: Path, frame: pd.DataFrame, *, kind: str, source_records: Mapping) -> dict:
    """Preserve actual row/column order, exact identifiers and binary64 samples."""
    if kind not in _PRODUCTS:raise ValueError('unsupported OA comparison product kind')
    if not source_records:raise ValueError('comparison samples require explicit input identities')
    for name, record in source_records.items():validate_file_record(record, name)
    arrays=[];fields=[]
    for name in frame.columns:
        values=frame[name]
        if name in _INTEGERS:
            if any(isinstance(value, (bool, np.bool_)) or isinstance(value, (float, np.floating)) and abs(value) >= 2**53
                   or int(value) != value or not -(2**63) <= int(value) < 2**63 for value in values):
                raise ValueError('comparison identifiers require exact int64 values')
            array=pa.array(values, type=pa.int64(), safe=True)
        elif name in _STRINGS:
            array=pa.array(values, type=pa.string(), safe=True)
        else:
            array=pa.array(values, from_pandas=True)
            if pa.types.is_null(array.type):array=pa.array(values, type=pa.float64(), from_pandas=True)
        known = kind == TRAJECTORY_KIND or name in _AXIS_REQUIRED or name in _STRINGS | _INTEGERS
        arrays.append(array);fields.append(pa.field(name,array.type,
            nullable=name in _NULLABLE if known else array.null_count > 0))
    schema=pa.schema(fields);_validate_schema(schema,kind)
    identity={name:{'bytes':record['bytes'],'sha256':record['sha256'].lower()} for name,record in source_records.items()}
    metadata=dict(schema_version=1,kind=kind,units={name:_unit(name) for name in schema.names},
        source_identities=identity,time_reference=dict(_TIME) if kind == TRAJECTORY_KIND else None,
        coordinate_reference=_COORDINATES,claim_scope='recorded_sample_comparison_no_new_physical_qualification')
    table=pa.Table.from_arrays(arrays,schema=schema.with_metadata({b'msplatform':json.dumps(metadata,sort_keys=True).encode()}))
    for batch in table.to_batches(max_chunksize=65536):_validate_batch(batch,kind)
    if table.num_rows == 0:raise ValueError('comparison samples must be nonempty')
    path=directory/_PRODUCTS[kind][0]
    with path.open('xb') as stream:pq.write_table(table,stream)
    return dict(file_record(path,recorded_path=Path(path.name)),schema_version=1,kind=kind,status='complete',rows=table.num_rows)


@contextmanager
def open_comparison_batches(directory: Path, reference: Mapping, *, expected_kind: str):
    """Hash/hold the complete table, then decode bounded Arrow batches for export."""
    if (expected_kind not in _PRODUCTS or not isinstance(reference,Mapping)
            or type(reference.get('schema_version')) is not int or reference['schema_version'] != 1
            or reference.get('kind') != expected_kind or reference.get('path') != _PRODUCTS[expected_kind][0]
            or reference.get('status') != 'complete' or type(reference.get('rows')) is not int or reference['rows'] <= 0):
        raise ValueError('OA comparison reference kind, schema or identity differs')
    validate_file_record(reference,'OA comparison samples')
    record=dict(reference,path=str(directory/reference['path']))
    with guarded_input_records((record,)) as verify:
        parquet=pq.ParquetFile(record['path'])
        try:
            schema=parquet.schema_arrow
            _validate_schema(schema,expected_kind)
            metadata=json.loads((schema.metadata or {}).get(b'msplatform',b'{}'))
            if (set(metadata) != {'schema_version','kind','units','source_identities','claim_scope','time_reference','coordinate_reference'}
                    or type(metadata.get('schema_version')) is not int or metadata['schema_version'] != 1
                    or metadata.get('kind') != expected_kind
                    or metadata.get('time_reference') != (_TIME if expected_kind == TRAJECTORY_KIND else None)
                    or metadata.get('coordinate_reference') != _COORDINATES or metadata.get('units') != {name:_unit(name) for name in schema.names}
                    or metadata.get('claim_scope') != 'recorded_sample_comparison_no_new_physical_qualification'
                    or not isinstance(metadata.get('source_identities'),dict) or not metadata['source_identities']
                    or parquet.metadata.num_rows != reference['rows']):
                raise ValueError('OA comparison metadata, units or row count differs')
            _validate_identities(metadata['source_identities'])
            def batches():
                rows=0
                for batch in parquet.iter_batches(batch_size=65536):
                    _validate_batch(batch,expected_kind);rows+=batch.num_rows;yield batch
                if rows != reference['rows']:raise ValueError('OA comparison row census differs')
                verify()
            yield schema,batches()
            verify()
        finally:
            parquet.close()


@contextmanager
def open_report_comparison_batches(report_path: Path, *, expected_kind: str):
    """Select a distinct current report/table pair, never a CSV or vintage alias."""
    record=file_record(report_path,'required_evidence')
    with guarded_input_records((record,)) as verify:
        report=load_json_object(report_path)
        if (expected_kind not in _PRODUCTS or report_path.name != _PRODUCTS[expected_kind][1]
                or type(report.get('schema_version')) is not int or report['schema_version'] != 2
                or report.get('role') != _PRODUCTS[expected_kind][2] or report.get('status') != 'PASS'):
            raise ValueError('OA comparison report role, kind or schema differs')
        with open_comparison_batches(report_path.parent,report['comparison_product'],expected_kind=expected_kind) as result:
            schema, _ = result
            metadata=json.loads(schema.metadata[b'msplatform'])
            inputs=report.get('source_inputs')
            if not isinstance(inputs,dict) or report.get('source_input_base') != 'publication_root':
                raise ValueError('comparison report source references differ')
            for name, item in inputs.items():validate_file_record(item,name)
            identities={name:{'bytes':value['bytes'],'sha256':value['sha256'].lower()} for name,value in inputs.items()}
            _validate_identities(identities)
            if identities != metadata['source_identities']:
                raise ValueError('comparison report and table source identities differ')
            verify();yield result;verify()


def read_report_comparison_table(report_path: Path, *, expected_kind: str) -> pa.Table:
    """Materialize explicitly requested scientific reads; CSV uses bounded batches."""
    with open_report_comparison_batches(report_path,expected_kind=expected_kind) as (schema,batches):
        return pa.Table.from_batches(list(batches),schema=schema)
