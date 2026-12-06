"""Typed trajectory samples from the private SIMION RF native wire."""
from __future__ import annotations

from collections.abc import Iterator
from pathlib import Path
import math

import pyarrow as pa

from msplatform.io.scientific_csv import iter_csv_rows, parse_positive_int64
from msplatform.io.scientific_parquet import iter_rows, publish_rows


_VALUES = ("time_us", "axial_z_mm", "transverse_x_mm", "transverse_y_mm", "r_mm")
_COLUMNS = ("particle_id", *_VALUES)
SCHEMA = pa.schema(
    [pa.field("particle_id", pa.int64(), nullable=False)]
    + [pa.field(name, pa.float64(), nullable=False) for name in _VALUES],
    metadata={b"msplatform": b"rf_simion_trajectory_v1", b"row_order": b"native"},
)


def _require_sample(row: dict) -> dict:
    if (set(row) != set(_COLUMNS)
            or type(row["particle_id"]) is not int or not 1 <= row["particle_id"] <= 2**63 - 1
            or any(type(row[name]) is not float or not math.isfinite(row[name]) for name in _VALUES)):
        raise ValueError("invalid RF SIMION trajectory sample")
    return row


def publish_trajectory_wire(wire: Path, target: Path) -> None:
    def rows():
        for raw in iter_csv_rows(wire, _COLUMNS, exact_header=_COLUMNS):
            yield _require_sample({
                "particle_id": parse_positive_int64(raw["particle_id"], error_message="invalid trajectory particle ID"),
                **{name: float(raw[name]) for name in _VALUES},
            })

    publish_rows(target, SCHEMA, rows())


def read_trajectory(path: Path) -> Iterator[dict]:
    for row in iter_rows(path, SCHEMA):
        yield _require_sample(row)


def merge_batches(role: str, batches: list[tuple[Path, int, int]], target: Path) -> None:
    """Combine authenticated batch tables with their original planned ID offsets."""
    from msplatform.io.rf_transport_observations import STATE_SCHEMA, read_states

    if role == "trajectory":
        schema, reader = SCHEMA, read_trajectory
    elif role in {"state", "mechanical"}:
        schema, reader = STATE_SCHEMA, read_states
    else:
        raise ValueError(f"unknown SIMION RF observation role: {role}")
    if not batches:
        raise ValueError("at least one SIMION observation batch is required")
    upper = 0
    for _, offset, count in batches:
        if type(offset) is not int or type(count) is not int or offset < upper or count <= 0 or offset + count >= 2**63:
            raise ValueError("SIMION observation batch bounds are invalid or overlap")
        upper = offset + count

    def rows():
        for path, offset, count in batches:
            for row in reader(path):
                identity = row["particle_id"]
                if not 1 <= identity <= count:
                    raise ValueError(f"SIMION observation ID is outside its batch: {path.name}")
                if role != "trajectory" and (row["acceptance_status"] is not None
                                               or not all(math.isfinite(x) for x in row.values() if isinstance(x, float))):
                    raise ValueError("non-SIMION observations cannot be used in a SIMION batch")
                yield {**row, "particle_id": identity + offset}

    publish_rows(target, schema, rows())


def main() -> None:
    import argparse
    from msplatform.io.rf_transport_observations import publish_state_wire

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("role", choices=("state", "trajectory", "mechanical"))
    parser.add_argument("--output", required=True, type=Path)
    source = parser.add_mutually_exclusive_group(required=True)
    source.add_argument("--wire", type=Path)
    source.add_argument("--batch", action="append", nargs=3, metavar=("PATH", "ID_OFFSET", "COUNT"))
    args = parser.parse_args()
    if args.batch:
        merge_batches(args.role, [(Path(path), int(offset), int(count)) for path, offset, count in args.batch], args.output)
    elif args.role == "trajectory":
        publish_trajectory_wire(args.wire, args.output)
    else:
        publish_state_wire(args.wire, args.output, solver="SIMION")


if __name__ == "__main__":
    main()
