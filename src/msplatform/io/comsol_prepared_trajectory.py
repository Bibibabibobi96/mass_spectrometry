"""Typed sampled trajectory of an already stopped deterministic COMSOL run."""
from __future__ import annotations

import argparse
import math
from pathlib import Path
from tempfile import TemporaryDirectory

import pyarrow as pa

from msplatform.io.file_identity import publish_new_file
from msplatform.io.scientific_csv import iter_csv_rows, parse_positive_int64
from msplatform.io.scientific_parquet import publish_rows


COLUMNS = ("particle_id", "time_us", "axial_z_mm", "transverse_x_mm", "transverse_y_mm", "r_mm")
SCHEMA = pa.schema([pa.field("particle_id", pa.int64(), nullable=False)]
                   + [pa.field(name, pa.float64(), nullable=False) for name in COLUMNS[1:]],
                   metadata={b"msplatform": b"comsol_rf_prepared_trajectory_v1", b"row_order": b"native"})


def publish(wire: Path, target: Path, count: int) -> None:
    if count <= 0 or wire.resolve().parent.is_relative_to(target.resolve().parent.parent):
        raise ValueError("COMSOL prepared trajectory requires the admitted cohort and private wire")

    def rows():
        for raw in iter_csv_rows(wire, COLUMNS, exact_header=COLUMNS):
            identity = parse_positive_int64(raw["particle_id"], error_message="invalid COMSOL trajectory ID")
            values = {name: float(raw[name]) for name in COLUMNS[1:]}
            if identity > count or any(not math.isfinite(value) for value in values.values()):
                raise ValueError("COMSOL trajectory sample differs from frozen cohort or contains nonfinite values")
            yield {"particle_id": identity, **values}

    with TemporaryDirectory(prefix=".prepared-trajectory-", dir=wire.resolve().parent) as temporary:
        stage = Path(temporary) / "trajectory.parquet"
        publish_rows(stage, SCHEMA, rows())
        publish_new_file(stage, target)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--wire", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--prepared-count", required=True, type=int)
    args = parser.parse_args()
    publish(args.wire, args.output, args.prepared_count)


if __name__ == "__main__":
    main()
