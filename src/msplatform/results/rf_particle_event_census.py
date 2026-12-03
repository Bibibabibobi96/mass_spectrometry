"""Typed RF same-solver particle-event census and validated report reference."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object

KIND = "rf_same_solver_particle_event_census"
FILENAME = "particle_event_census.parquet"
EVENTS = ("source", "rod_exit", "handoff", "terminal")
FLAGS = tuple(f"{side}_{event}" for event in EVENTS for side in ("baseline", "refined"))
RESIDUAL_UNITS = {"position_residual_mm": "mm", "velocity_residual_m_s": "m/s",
                  "tof_residual_us": "us", "energy_residual_eV": "eV", "rf_phase_residual_rad": "rad"}
FIELDS = ("particle_id", *FLAGS, "handoff_pair_status", *RESIDUAL_UNITS)
STATUSES = {"paired", "baseline_only", "refined_only", "neither"}
_METADATA = {"schema_version": 1, "kind": KIND, "residual_units": RESIDUAL_UNITS}
_SCHEMA = pa.schema([pa.field("particle_id", pa.int64(), nullable=False),
    *(pa.field(name, pa.uint8(), nullable=False) for name in FLAGS),
    pa.field("handoff_pair_status", pa.string(), nullable=False),
    *(pa.field(name, pa.float64(), nullable=True) for name in RESIDUAL_UNITS)])


def write_particle_event_census(directory: Path, fields: Sequence[str], rows: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Publish the original per-particle facts as typed rows; absent residuals are null."""
    if tuple(fields) != FIELDS or not rows:
        raise ValueError("RF particle-event census fields or rows differ")
    normalized = []
    for ordinal, row in enumerate(rows, 1):
        if set(row) != set(FIELDS) or type(row["particle_id"]) is not int or row["particle_id"] != ordinal:
            raise ValueError("RF particle-event census particle IDs or fields differ")
        if any(type(row[name]) is not int or row[name] not in (0, 1) for name in FLAGS):
            raise ValueError("RF particle-event census flags must be zero or one")
        status = row["handoff_pair_status"]
        if status not in STATUSES:
            raise ValueError("RF particle-event census pair status differs")
        item = dict(row)
        for name in RESIDUAL_UNITS:
            value = row[name]
            if value == "":
                item[name] = None
            elif isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
                raise ValueError("RF particle-event census residual must be finite or absent")
            else:
                item[name] = float(value)
        if (status == "paired") != all(item[name] is not None for name in RESIDUAL_UNITS):
            raise ValueError("RF particle-event census residual availability differs from pair status")
        if status != "paired" and any(item[name] is not None for name in RESIDUAL_UNITS):
            raise ValueError("RF particle-event census incomplete pair has residuals")
        normalized.append(item)
    schema = _SCHEMA.with_metadata({b"msplatform": json.dumps(_METADATA, sort_keys=True).encode("utf-8")})
    table = pa.Table.from_pylist(normalized, schema=schema)
    path = directory / FILENAME
    pq.write_table(table, path)
    return dict(file_record(path, recorded_path=Path(FILENAME)), schema_version=1,
                kind=KIND, status="complete", rows=table.num_rows)


def read_particle_event_census(directory: Path, reference: Mapping[str, Any], *, columns: Sequence[str] | None = None) -> pa.Table:
    """Verify the selected current product and optionally project columns."""
    if (type(reference.get("schema_version")) is not int or reference["schema_version"] != 1
            or type(reference.get("rows")) is not int or reference.get("kind") != KIND
            or reference.get("status") != "complete" or reference.get("path") != FILENAME):
        raise ValueError("invalid RF particle-event census reference")
    path = directory / FILENAME
    with guarded_input_records((dict(reference, path=str(path)),)):
        parquet_file = pq.ParquetFile(path)
        schema = parquet_file.schema_arrow
        try:
            metadata = json.loads((schema.metadata or {}).get(b"msplatform", b"{}"))
        except (ValueError, UnicodeDecodeError) as error:
            raise ValueError("invalid RF particle-event census metadata") from error
        if not schema.equals(_SCHEMA, check_metadata=False) or metadata != _METADATA:
            raise ValueError("invalid RF particle-event census schema or units")
        table = parquet_file.read(columns=columns)
        if table.num_rows != reference.get("rows"):
            raise ValueError("RF particle-event census row count differs")
    return table


def read_report_event_census(path: Path, result_dir: Path) -> pa.Table:
    report = load_json_object(path)
    product = report.get("census_product")
    if (path.name != "summary.json" or not isinstance(product, dict)
            or report.get("role") != "rf_quadrupole_same_solver_numerical_convergence_summary"):
        raise ValueError("Expected published same-solver RF summary with its census product")
    return read_particle_event_census(result_dir, product)
