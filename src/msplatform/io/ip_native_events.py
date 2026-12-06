"""Lossless current storage for observed SIMION IP event rows.

A run's physics kernel decides what these facts mean. This codec does not
infer a terminal state, sort equal-time observations, or fall back to CSV.
"""
from __future__ import annotations

from collections.abc import Iterable, Iterator
import math
from pathlib import Path

import pyarrow as pa

from msplatform.io.manifest_records import guarded_input_records
from msplatform.io.scientific_csv import iter_csv_rows, parse_positive_int64
from msplatform.io.scientific_parquet import iter_rows, publish_rows


FORMAT = "ip_native_events_parquet_v1"
VALUES = ("t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
COLUMNS = ("event", "particle_id", "reason", *VALUES)
SCHEMA = pa.schema(
    [pa.field("event", pa.string(), nullable=False), pa.field("particle_id", pa.int64(), nullable=False),
     pa.field("reason", pa.string(), nullable=False)]
    + [pa.field(key, pa.float64(), nullable=False) for key in VALUES],
    metadata={b"msplatform": FORMAT.encode(), b"row_order": b"native_callback",
              b"time": b"instrument_absolute_us", b"frame": b"project_xyz",
              b"position": b"mm", b"velocity": b"mm/us"},
)
_MAX_ID = 2**63 - 1


def _validate(row: dict) -> dict:
    if (set(row) != set(COLUMNS)
            or any(not isinstance(row[key], str) or not row[key] for key in ("event", "reason"))
            or type(row["particle_id"]) is not int or not 1 <= row["particle_id"] <= _MAX_ID
            or any(type(row[key]) is not float or not math.isfinite(row[key]) for key in VALUES)):
        raise ValueError("invalid measured IP native event")
    return row


def decode_private_event_wire(
    path: Path, *, count: int, offset: int = 0, original_ids: Iterable[int] | None = None,
) -> Iterator[dict]:
    """Decode a stopped vendor wire, preserving source identity and row order."""
    if (type(count) is not int or count < 0 or type(offset) is not int
            or offset < 0 or count + offset > _MAX_ID):
        raise ValueError("invalid IP event batch bounds")
    originals = None if original_ids is None else tuple(original_ids)
    if originals is not None and (offset or len(originals) != count
            or any(type(value) is not int or not 1 <= value <= _MAX_ID for value in originals)
            or len(set(originals)) != count):
        raise ValueError("invalid original IP event particle cohort")
    accepted = None if originals is None else set(originals)
    for raw in iter_csv_rows(path, COLUMNS, exact_header=COLUMNS):
        identity = parse_positive_int64(raw["particle_id"], error_message="invalid IP event particle ID")
        if (accepted is None and identity > count) or (accepted is not None and identity not in accepted):
            raise ValueError("IP event particle ID is outside its frozen batch")
        yield _validate({"event": raw["event"], "particle_id": identity + offset, "reason": raw["reason"],
                         **{key: float(raw[key]) for key in VALUES}})


def publish_native_events(target: Path, rows: Iterable[dict]) -> None:
    """Atomically materialize ordered, measured facts in the selected typed table."""
    publish_rows(target, SCHEMA, (_validate(row) for row in rows))


def read_native_events(record: dict) -> Iterator[dict]:
    """Consume only an explicitly admitted typed observation table."""
    if record.get("format") != FORMAT:
        raise ValueError("declared IP native event format differs")
    with guarded_input_records([record]):
        for row in iter_rows(Path(record["path"]), SCHEMA):
            yield _validate(row)
