"""Exact private SIMION force wire and current typed raw IP force observations."""

from collections.abc import Iterable, Iterator
import math
from pathlib import Path

import pyarrow as pa

from msplatform.contracts.ip_force_protocol import IMPULSE_COLUMNS, STEP_COLUMNS
from msplatform.io.manifest_records import guarded_input_records, validate_file_record
from msplatform.io.scientific_csv import iter_csv_rows, parse_positive_int64
from msplatform.io.scientific_parquet import iter_rows, publish_rows


TABLES = {
    "steps": ("extraction_steps", STEP_COLUMNS, frozenset(("particle_id", "step_index"))),
    "impulses": ("extraction_impulses", IMPULSE_COLUMNS,
                 frozenset(("particle_id", "step_index", "electrode_id"))),
}


def format_id(table: str) -> str:
    name, _, _ = TABLES[table]
    return f"ip_raw_{name}_parquet_v1"


def _schema(table: str) -> pa.Schema:
    _, fields, integers = TABLES[table]
    return pa.schema(
        [pa.field(field, pa.int64() if field in integers else pa.float64(), nullable=False)
         for field in fields],
        metadata={b"msplatform": format_id(table).encode(), b"row_order": b"native_callback"},
    )


def _validate(table: str, row: dict) -> dict:
    _, fields, integers = TABLES[table]
    if set(row) != set(fields):
        raise ValueError(f"IP raw force {table} has unexpected columns")
    for field in fields:
        value = row[field]
        if field in integers:
            maximum = 15 if field == "electrode_id" else 2**63 - 1
            if type(value) is not int or not 1 <= value <= maximum:
                raise ValueError(f"IP raw force {table} invalid {field}")
        elif type(value) is not float or not math.isfinite(value):
            raise ValueError(f"IP raw force {table} invalid {field}")
    if row["end_t_us"] < row["start_t_us"]:
        raise ValueError(f"IP raw force {table} clock runs backward")
    nonnegative = "pressure_pa" if table == "steps" else "max_reconstruction_error_v_per_mm"
    if row[nonnegative] < 0:
        raise ValueError(f"IP raw force {table} invalid {nonnegative}")
    return row


def decode_owned_native_wire(table: str, record: dict) -> Iterator[dict]:
    """Decode one bound raw wire after its owner proves the native writer stopped."""
    stem, fields, integers = TABLES[table]
    record = validate_file_record(record, "owned native IP force wire")
    path = Path(record["path"])
    if path.name != stem + ".csv":
        raise ValueError("IP force wire name differs from its declared role")
    with guarded_input_records([record]):
        for raw in iter_csv_rows(path, fields, exact_header=fields, expected_record=record):
            yield _validate(table, {
                field: (parse_positive_int64(raw[field], error_message=f"invalid IP force {field}")
                        if field in integers else float(raw[field]))
                for field in fields
            })


def decode_owned_force_batch(table: str, record: dict, *, local_ids: Iterable[int],
                             offset: int) -> Iterator[dict]:
    """Translate only the declared worker cohort; force order and other values are unchanged."""
    ids = tuple(local_ids)
    admitted = set(ids)
    if (type(offset) is not int or offset < 0 or not ids or len(ids) != len(admitted)
            or any(type(value) is not int or not 1 <= value <= (2**63 - 1) - offset for value in ids)):
        raise ValueError("IP force batch has an invalid frozen cohort")
    for row in decode_owned_native_wire(table, record):
        if row["particle_id"] not in admitted:
            raise ValueError("IP force observation is outside its frozen batch")
        yield {**row, "particle_id": row["particle_id"] + offset}


def publish_force_observations(table: str, path: Path, rows: Iterable[dict]) -> None:
    stem, _, _ = TABLES[table]
    if Path(path).name != stem + ".parquet":
        raise ValueError("IP force observation name differs from its declared role")
    publish_rows(path, _schema(table), (_validate(table, row) for row in rows))


def require_force_observation_record(run: Path, table: str, record: dict) -> dict:
    """Bind the explicit canonical observation to the run, never an adjacent path."""
    stem, _, _ = TABLES[table]
    record = validate_file_record(record, f"IP raw force {table}")
    expected = run.resolve(strict=True) / "results" / (stem + ".parquet")
    supplied = Path(record["path"])
    if not supplied.is_absolute():
        supplied = run.resolve(strict=True) / supplied
    if (record.get("format") != format_id(table) or supplied != expected
            or supplied.resolve() != expected):
        raise ValueError("IP force observation must be its own run's declared typed result")
    return {**record, "path": str(expected)}


def read_bound_force_observations(table: str, record: dict) -> Iterator[dict]:
    """Decode a typed record whose particular owner and role the caller admitted."""
    bound = validate_file_record(record, f"IP raw force {table}")
    if bound.get("format") != format_id(table):
        raise ValueError(f"IP raw force {table} has the wrong typed format")
    with guarded_input_records([bound]):
        for row in iter_rows(Path(bound["path"]), _schema(table)):
            yield _validate(table, row)


def read_force_observations(run: Path, table: str, record: dict) -> Iterator[dict]:
    """Stream exact typed observations in callback order; there is no CSV fallback."""
    yield from read_bound_force_observations(table, require_force_observation_record(run, table, record))
