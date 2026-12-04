"""Typed, identity-bound trajectory samples for completed OA–MR batches."""

from __future__ import annotations

import math
import os
from pathlib import Path
import tempfile

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.file_identity import publish_new_file
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.scientific_csv import iter_csv_rows, parse_positive_int64

FORMAT = "mr_batch_trajectory_parquet_v1"
COLUMNS = ("ion", "phase", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
SCHEMA = pa.schema(
    [pa.field("ion", pa.int64(), nullable=False), pa.field("phase", pa.string(), nullable=False)]
    + [pa.field(name, pa.float64(), nullable=False) for name in COLUMNS[2:]],
    metadata={b"msplatform": FORMAT.encode(), b"particle_id": b"original", b"row_order": b"native_callback"},
)


def _validate(row):
    if (set(row) != set(COLUMNS) or type(row["ion"]) is not int
            or not 1 <= row["ion"] <= 2**63 - 1 or row["phase"] not in {"birth", "step", "terminal"}
            or any(type(row[key]) is not float or not math.isfinite(row[key]) for key in COLUMNS[2:])):
        raise ValueError("invalid typed batch trajectory row")
    return row


def native_trajectory_rows(path: Path, *, offset: int, count: int):
    for sample in iter_csv_rows(path, COLUMNS, exact_header=COLUMNS):
        local = parse_positive_int64(sample["ion"], error_message="invalid native trajectory particle ID")
        if not 1 <= local <= count:
            raise ValueError("trajectory ID is outside frozen batch")
        yield {"ion": local + offset, "phase": sample["phase"],
               **{key: float(sample[key]) for key in COLUMNS[2:]}}


def write_trajectory(path: Path, rows, *, expected_ids):
    """Stream a new member atomically; an existing member must have exact rows."""
    from itertools import zip_longest

    path = Path(path).resolve()
    expected = set(expected_ids)
    seen = set()

    def checked_rows():
        for row in rows:
            _validate(row)
            if row["ion"] not in expected:
                raise ValueError("trajectory ID is outside frozen batch")
            seen.add(row["ion"])
            yield row
        if not expected or seen != expected:
            raise ValueError("trajectory does not cover frozen cohort")

    if path.is_file():
        record = dict(file_record(path, "dense_trajectory"), format=FORMAT)
        missing = object()
        for existing, new in zip_longest(read_trajectory(record), checked_rows(), fillvalue=missing):
            if existing != new:
                raise ValueError("existing batch trajectory differs")
        return record
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".mr-trajectory-", suffix=".partial", dir=path.parent)
    os.close(fd)
    try:
        with pq.ParquetWriter(temporary, SCHEMA) as writer:
            block = []
            for row in checked_rows():
                block.append(row)
                if len(block) == 32768:
                    writer.write_table(pa.Table.from_pylist(block, schema=SCHEMA))
                    block.clear()
            if block:
                writer.write_table(pa.Table.from_pylist(block, schema=SCHEMA))
        publish_new_file(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return dict(file_record(path, "dense_trajectory"), format=FORMAT)


def read_trajectory(record):
    if record.get("format") != FORMAT:
        raise ValueError("batch trajectory format differs")
    with guarded_input_records([record]):
        table = pq.ParquetFile(record["path"])
        if not table.schema_arrow.equals(SCHEMA, check_metadata=True):
            raise ValueError("batch trajectory schema differs")
        if not table.metadata.num_rows:
            raise ValueError("batch trajectory is empty")
        for block in table.iter_batches(batch_size=32768):
            for row in block.to_pylist():
                yield _validate(row)


def declared_trajectory(declaration):
    record = declaration.get("trajectory_record")
    if (not isinstance(record, dict) or not declaration.get("trajectory_path") or not record.get("path")
            or Path(declaration["trajectory_path"]).resolve() != Path(record["path"]).resolve()):
        raise ValueError("batch trajectory path differs from its bound file record")
    return record
