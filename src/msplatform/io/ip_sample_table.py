"""Private SIMION sample wire and canonical IP sampled-trajectory tables."""
from __future__ import annotations

from collections.abc import Iterable, Iterator
import math
from pathlib import Path

import pyarrow as pa

from msplatform.io.manifest_records import guarded_input_records, validate_file_record, verify_record
from msplatform.io.scientific_csv import iter_csv_rows, parse_positive_int64
from msplatform.io.scientific_parquet import iter_rows, publish_rows


FORMAT = "ip_sampled_trajectory_parquet_v1"
NAME = "sampled_trajectory.parquet"
VALUES = ("t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
COLUMNS = ("particle_id", *VALUES)
SCHEMA = pa.schema(
    [pa.field("particle_id", pa.int64(), nullable=False)]
    + [pa.field(key, pa.float64(), nullable=False) for key in VALUES],
    metadata={b"msplatform": FORMAT.encode(), b"row_order": b"native_callback",
              b"time": b"instrument_absolute_us", b"position": b"mm", b"velocity": b"mm/us"},
)


def _require_sample(row: dict) -> dict:
    if (set(row) != set(COLUMNS)
            or type(row["particle_id"]) is not int or not 1 <= row["particle_id"] <= 2**63 - 1
            or any(type(row[key]) is not float or not math.isfinite(row[key]) for key in VALUES)):
        raise ValueError("invalid IP sampled-trajectory row")
    return row


def native_sample_rows(
    path: Path, *, offset: int = 0, count: int | None = None, original_ids: Iterable[int] | None = None,
) -> Iterator[dict]:
    """Rebase a worker-local cohort or preserve an independently admitted ID list."""
    expected = None if original_ids is None else tuple(original_ids)
    if (type(offset) is not int or offset < 0
            or (count is not None and (type(count) is not int or count < 1))
            or (offset and count is None)):
        raise ValueError("invalid IP trajectory batch bounds")
    if expected is not None and (
        offset != 0 or count is not None or not expected
        or any(type(i) is not int or not 1 <= i <= 2**63 - 1 for i in expected)
        or len(set(expected)) != len(expected)
    ):
        raise ValueError("invalid IP trajectory declared original population")
    allowed = None if expected is None else set(expected)
    for raw in iter_csv_rows(path, COLUMNS, exact_header=COLUMNS):
        identity = parse_positive_int64(raw["particle_id"], error_message="invalid IP trajectory particle ID")
        if (count is not None and identity > count) or (allowed is not None and identity not in allowed):
            raise ValueError("IP trajectory particle ID is outside frozen batch")
        yield _require_sample({"particle_id": identity + offset,
                               **{key: float(raw[key]) for key in VALUES}})


def publish_samples(target: Path, rows: Iterable[dict]) -> None:
    """Write all sampled rows in caller order, including repeated times."""
    publish_rows(target, SCHEMA, (_require_sample(row) for row in rows))


def require_sample_record(run: Path, record: dict) -> dict:
    """Bind the one current aggregate to the given run, never an adjacent file."""
    typed = validate_file_record(record, "IP sampled-trajectory result")
    if typed.get("format") != FORMAT:
        raise ValueError("declared IP sampled-trajectory format differs")
    root = run.resolve(strict=True)
    expected = root / "results" / NAME
    supplied = Path(typed["path"])
    if not supplied.is_absolute():
        supplied = root / supplied
    if supplied != expected or supplied.resolve() != expected:
        raise ValueError("IP sampled trajectory must be its own run's canonical result")
    owned = {**typed, "path": str(expected)}
    verify_record("IP sampled trajectory", owned)
    return owned


def read_samples(record: dict) -> Iterator[dict]:
    """Read an authenticated current table; never select a legacy wire."""
    if record.get("format") != FORMAT:
        raise ValueError("declared IP sampled-trajectory format differs")
    with guarded_input_records([record]):
        for row in iter_rows(Path(record["path"]), SCHEMA):
            yield _require_sample(row)


def read_recorded_samples_csv(record: dict) -> Iterator[dict]:
    """Decode certified historical observations only, never a current fallback."""
    with guarded_input_records([record]):
        yield from native_sample_rows(Path(record["path"]))
