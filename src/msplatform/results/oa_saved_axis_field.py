"""Canonical observations from a cold-read OA axis field."""

from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import validate_file_record


KIND = 'oa_saved_axis_field'
REGIONS = frozenset({'accelerator_source', 'accelerator_full', 'reflectron'})
COLUMNS = ('region', 'sample_index', 'x_mm', 'y_mm', 'z_mm', 'Ez_V_per_m', 'potential_V')
SCHEMA = pa.schema(
    [pa.field('region', pa.string(), nullable=False), pa.field('sample_index', pa.int64(), nullable=False),
     *[pa.field(name, pa.float64(), nullable=False) for name in COLUMNS[2:-1]],
     pa.field('potential_V', pa.float64())],
    metadata={b'kind': KIND.encode('ascii'), b'coordinate_unit': b'mm', b'field_unit': b'V/m', b'potential_unit': b'V'},
)


def _validate_samples(frame, backend):
    if (frame.empty or frame.region.isna().any() or set(frame.region) != REGIONS
            or frame.duplicated(['region', 'sample_index']).any()):
        raise ValueError('saved OA axis sample coverage differs')
    numeric = frame[list(COLUMNS[1:-1])].to_numpy(dtype=np.float64)
    if not np.isfinite(numeric).all() or (frame.y_mm != 0).any():
        raise ValueError('saved OA axis coordinates or field observations differ')
    if backend == 'comsol' and not np.isfinite(frame.potential_V.to_numpy(dtype=np.float64)).all():
        raise ValueError('COMSOL saved OA axis potential is missing or non-finite')
    if backend == 'simion' and not frame.potential_V.isna().all():
        raise ValueError('SIMION saved OA axis field wire has no potential observations')
    for _, group in frame.groupby('region', sort=False):
        if (not np.array_equal(group.sample_index, np.arange(1, len(group) + 1))
                or not (np.diff(group.z_mm) > 0).all() or group.x_mm.nunique() != 1):
            raise ValueError('saved OA axis sample keys or order differ')


def write_saved_axis_field(native_csv: Path, destination: Path, *, backend: str):
    frame = pd.read_csv(native_csv, float_precision='round_trip')
    expected = (*COLUMNS[:-2], 'potential_V', 'Ez_V_per_m') if backend == 'comsol' else COLUMNS[:-1]
    if tuple(frame.columns) != expected:
        raise ValueError('saved OA axis native wire columns differ')
    if backend == 'simion':
        frame['potential_V'] = None
    _validate_samples(frame, backend)
    table = pa.Table.from_pandas(frame[list(COLUMNS)], schema=SCHEMA, preserve_index=False)
    pq.write_table(table.replace_schema_metadata(SCHEMA.metadata), destination)


def read_saved_axis_field(reference):
    from msplatform.results.artifacts import open_artifact

    product = open_artifact(reference, expected_kind=KIND)
    meta = product.metadata
    backend = meta.get('backend')
    if (backend not in {'comsol', 'simion'} or meta.get('parent_model_saved') is not False
            or any(type(meta.get(name)) is not int or meta[name] != 0
                   for name in ('native_field_solve_count', 'native_particle_solve_count'))):
        raise ValueError('saved OA axis read-only source contract differs')
    roles = ('source_formal_manifest', 'geometry')
    if backend == 'comsol':
        if meta.get('dataset') != 'dset1':
            raise ValueError('saved OA axis dataset differs')
        roles += ('source_flight_manifest', 'source_diagnostic_manifest', 'model')
    elif meta.get('no_historical_iob_or_program') is not True:
        raise ValueError('saved OA axis workbench source differs')
    for name in roles:
        validate_file_record(meta.get(name), f'saved OA axis {name}')
    location = product.data_locations['samples']
    record = product.data_records['samples']
    with guarded_file_identity(location, expected_bytes=record['bytes'], expected_sha256=record['sha256']):
        table = pq.read_table(location)
    if not table.schema.equals(SCHEMA, check_metadata=True):
        raise ValueError('saved OA axis typed table schema differs')
    _validate_samples(table.to_pandas(), backend)
    return table
