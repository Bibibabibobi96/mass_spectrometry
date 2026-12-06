"""Private SIMION IP collision wire codecs and exact current observation formats."""
from __future__ import annotations

from collections.abc import Iterable, Iterator
from decimal import Decimal, InvalidOperation
from itertools import islice
import math
from pathlib import Path

import pyarrow as pa

from msplatform.io.manifest_records import guarded_input_records, validate_file_record
from msplatform.io.scientific_csv import iter_csv_rows, parse_positive_int64
from msplatform.io.scientific_parquet import iter_rows, publish_rows


RNG_NAME = "collision_rng_seeds.parquet"
RNG_FORMAT = "ip_collision_rng_parquet_v1"
RNG_COLUMNS = ("particle_id", "global_particle_id", "seed")
RNG_WIRE = "collision_rng_seeds.csv"
_RNG_SCHEMA = pa.schema(
    [pa.field(key, pa.int64(), nullable=False) for key in RNG_COLUMNS],
    metadata={b"msplatform": RNG_FORMAT.encode(), b"row_order": b"native_callback"},
)
_HS1_VALUES = ("gas_mass_amu", "temperature_k", "pressure_pa", "sigma_m2", "mean_free_path_mm")
_HS1_INTEGERS = ("steps_per_mfp", "random_seed", "mark_collisions", "trace_level")
HS1_COLUMNS = ("phase", *_HS1_VALUES, *_HS1_INTEGERS)
HS1_WIRE = "hs1_bound_parameters.csv"
_HS1_ROLE = "ip_hs1_bound_parameters"
_HS1_PHASES = ("before_init", "after_init")
_MAX_INT64 = 2**63 - 1


def _exact_record(value: dict, *, name: str, label: str) -> dict:
    record = validate_file_record(value, label)
    path = Path(record["path"])
    if path.name != name or not path.is_absolute() or path.resolve(strict=True) != path:
        raise ValueError(f"{label} path is not its exact declared file")
    return record


def _owned_wire(record: dict, *, name: str, columns: tuple[str, ...]) -> Iterator[dict]:
    bound = _exact_record(record, name=name, label="owned IP collision wire")
    with guarded_input_records([bound]):
        yield from iter_csv_rows(Path(bound["path"]), columns, exact_header=columns, expected_record=bound)


def _rng_rows(rows: Iterable[dict]) -> Iterator[dict]:
    seen_local, seen_global = set(), set()
    for row in rows:
        if (set(row) != set(RNG_COLUMNS)
                or any(type(row[key]) is not int or not 1 <= row[key] <= _MAX_INT64 for key in RNG_COLUMNS)
                or row["particle_id"] in seen_local or row["global_particle_id"] in seen_global):
            raise ValueError("invalid or duplicate IP RNG observation")
        seen_local.add(row["particle_id"])
        seen_global.add(row["global_particle_id"])
        yield row
    if not seen_local:
        raise ValueError("IP RNG observations are empty")


def decode_owned_rng_wire(record: dict) -> Iterator[dict]:
    """Decode measured local/global IDs and seeds after the owner proves Stop."""
    rows = ({key: parse_positive_int64(row[key], error_message=f"invalid IP RNG {key}")
             for key in RNG_COLUMNS}
            for row in _owned_wire(record, name=RNG_WIRE, columns=RNG_COLUMNS))
    yield from _rng_rows(rows)


def publish_rng_observations(path: Path, rows: Iterable[dict]) -> None:
    """Store observed rows as received; no seed inference, sorting or rebasing."""
    path = Path(path)
    if path.name != RNG_NAME:
        raise ValueError("IP RNG observation name differs from its declared role")
    publish_rows(path, _RNG_SCHEMA, _rng_rows(rows))


def read_rng_observations(record: dict) -> Iterator[dict]:
    """Read the exact bound current typed source; never try a wire."""
    typed = _exact_record(record, name=RNG_NAME, label="IP RNG observation")
    if typed.get("format") != RNG_FORMAT:
        raise ValueError("IP RNG observation format differs")
    with guarded_input_records([typed]):
        yield from _rng_rows(iter_rows(Path(typed["path"]), _RNG_SCHEMA))


def _hs1_wire_integer(value: str) -> int:
    try:
        number = Decimal(value)
        if not number.is_finite() or not 0 <= number <= _MAX_INT64 or number != number.to_integral_value():
            raise ValueError
        return int(number)
    except (InvalidOperation, ValueError) as error:
        raise ValueError("invalid IP HS1 wire integer") from error


def read_hs1_observation(document: dict) -> list[dict]:
    """Validate bounded measured controls from an owner-admitted checkpoint object."""
    if (not isinstance(document, dict) or set(document) != {"schema_version", "role", "rows"}
            or type(document["schema_version"]) is not int or document["schema_version"] != 1
            or document["role"] != _HS1_ROLE or not isinstance(document["rows"], list)
            or len(document["rows"]) != len(_HS1_PHASES)):
        raise ValueError("IP HS1 observation receipt differs")
    rows = []
    for phase, row in zip(_HS1_PHASES, document["rows"], strict=True):
        if (not isinstance(row, dict) or set(row) != set(HS1_COLUMNS) or row["phase"] != phase
                or any(type(row[key]) is not float or not math.isfinite(row[key]) for key in _HS1_VALUES)
                or any(type(row[key]) is not int or not 0 <= row[key] <= _MAX_INT64 for key in _HS1_INTEGERS)):
            raise ValueError("IP HS1 observation phase, fields or measured types differ")
        rows.append(dict(row))
    return rows


def decode_owned_hs1_wire(record: dict) -> dict:
    """Decode the two actual binding snapshots, without comparing to expectations."""
    rows = [{"phase": row["phase"], **{key: float(row[key]) for key in _HS1_VALUES},
             **{key: _hs1_wire_integer(row[key]) for key in _HS1_INTEGERS}}
            for row in islice(_owned_wire(record, name=HS1_WIRE, columns=HS1_COLUMNS), 3)]
    result = {"schema_version": 1, "role": _HS1_ROLE, "rows": rows}
    return {**result, "rows": read_hs1_observation(result)}
