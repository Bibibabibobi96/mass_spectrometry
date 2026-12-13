"""Validate and preserve raw saved-particle trajectory observations."""
from decimal import Decimal, InvalidOperation
from pathlib import Path
import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, validate_file_record

COLUMNS = ['particle_id', 'time_us', 'x_mm', 'y_mm', 'z_mm']
KIND = 'oa_saved_particle_trajectory'
SCHEMA = pa.schema(
    [pa.field('particle_id', pa.int64(), nullable=False),
     *[pa.field(name, pa.float64(), nullable=False) for name in COLUMNS[1:]]],
    metadata={b'kind': KIND.encode('ascii'), b'time_unit': b'us', b'coordinate_unit': b'mm'},
)


def _parse_particle_id(text):
    # MATLAB exports a decimal representation; admit it only before any float conversion.
    try:
        value = Decimal(text)
    except InvalidOperation as error:
        raise ValueError('saved trajectory particle ID is not an exact integer') from error
    if not value.is_finite() or not 1 <= value <= 2**53 or value != value.to_integral_value():
        raise ValueError('saved trajectory particle ID is not an exact integer in range')
    return int(value)


def _validate_rows(frame, particle_ids):
    if list(frame.columns) != COLUMNS or frame.empty:
        raise ValueError('saved trajectory columns or population differ')
    try:
        values = frame[COLUMNS[1:]].to_numpy(dtype=np.float64)
    except (ValueError, TypeError) as error:
        raise ValueError('saved trajectory observations must be numeric') from error
    ids = frame['particle_id']
    if (not pd.api.types.is_integer_dtype(ids.dtype) or ids.isna().any() or not np.isfinite(values).all()
            or (ids < 1).any() or (ids > 2**53).any() or set(ids) != set(particle_ids)):
        raise ValueError('saved trajectory IDs or observations differ')
    for _, group in frame.groupby('particle_id', sort=False):
        if (group['time_us'] < 0).any() or (np.diff(group['time_us'].to_numpy()) <= 0).any():
            raise ValueError('saved trajectory times must be nonnegative and strictly increasing')


def write_saved_trajectory(csv_path: Path, destination: Path, *, particle_ids: tuple[int, ...]):
    frame = pd.read_csv(csv_path, float_precision='round_trip', converters={'particle_id': _parse_particle_id})
    _validate_rows(frame, particle_ids)
    arrays = [pa.array(frame.particle_id, type=pa.int64())] + [pa.array(frame[k], type=pa.float64()) for k in COLUMNS[1:]]
    pq.write_table(pa.Table.from_arrays(arrays, schema=SCHEMA), destination)
    return file_record(destination, 'required_evidence')


def read_saved_trajectory(reference):
    """Cold-read the one canonical unmodified table from a completed capture."""
    from msplatform.results.artifacts import open_artifact

    product = open_artifact(reference, expected_kind=KIND)
    metadata = product.metadata
    if (metadata.get('dataset') != 'pdset1' or metadata.get('parent_model_saved') is not False
            or any(type(metadata.get(key)) is not int or metadata[key] != 0
                   for key in ('native_particle_solve_count', 'native_field_solve_count'))):
        raise ValueError('saved trajectory read-only source contract differs')
    particle_ids = metadata.get('particle_ids')
    if (not isinstance(particle_ids, list) or not particle_ids
            or any(type(i) is not int or not 1 <= i <= 2**53 for i in particle_ids)
            or len(set(particle_ids)) != len(particle_ids)):
        raise ValueError('saved trajectory particle membership differs')
    for role in ('source_model', 'source_manifest', 'formal_manifest'):
        validate_file_record(metadata.get(role), f'saved trajectory {role}')
    location = product.data_locations['trajectory']
    record = product.data_records['trajectory']
    with guarded_file_identity(location, expected_bytes=record['bytes'], expected_sha256=record['sha256']):
        table = pq.read_table(location)
    if not table.schema.equals(SCHEMA, check_metadata=True):
        raise ValueError('saved trajectory table schema differs')
    _validate_rows(table.to_pandas(), particle_ids)
    return table
