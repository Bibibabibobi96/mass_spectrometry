"""Lossless physical representation of the current component state rows."""
from __future__ import annotations

from pathlib import Path
from typing import Iterable, Mapping

import pyarrow as pa

from msplatform.contracts.particle_state import (
    INTEGER_FIELDS, NUMBER_FIELDS, csv_columns, validate_component_particle_state_rows,
)
from msplatform.io.scientific_parquet import iter_rows, publish_rows


FORMAT = "component_particle_state_parquet_v1"
FILENAME = "canonical_source_states.parquet"
_NULLABLE = {"parent_particle_id", "phase_reference_id", "phase_rad"}


def _schema() -> pa.Schema:
    return pa.schema([
        pa.field(name, pa.int64() if name in INTEGER_FIELDS else
                 pa.float64() if name in NUMBER_FIELDS else pa.string(),
                 nullable=name in _NULLABLE)
        for name in csv_columns()
    ], metadata={b"msplatform.table": FORMAT.encode("ascii")})


def write_component_particle_states(path: Path, rows: Iterable[Mapping]) -> None:
    rows = list(rows)
    if rows:
        rows = validate_component_particle_state_rows(rows).rows
    for row in rows:
        for name in NUMBER_FIELDS:
            value = row[name]
            if type(value) is int and float(value) != value:
                raise ValueError(f"{name} cannot be represented losslessly as binary64")
    publish_rows(path, _schema(), rows)


def read_component_particle_states(path: Path) -> list[dict]:
    rows = list(iter_rows(path, _schema()))
    return validate_component_particle_state_rows(rows).rows if rows else []
