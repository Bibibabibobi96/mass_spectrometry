"""Typed analytic RF transport events and validated report reference."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object

KIND = "rf_analytic_transport_events"
FILENAME = "particle_events.parquet"
UNITS = {"birth_time_s": "s", "terminal_time_s": "s", "x_m": "m", "y_m": "m",
         "vx_m_s": "m/s", "vy_m_s": "m/s", "vz_m_s": "m/s", "terminal_x_m": "m",
         "terminal_y_m": "m", "terminal_vx_m_s": "m/s", "terminal_vy_m_s": "m/s", "maximum_radius_m": "m"}
FIELDS = ("case_id", "particle_id", "status", "terminal_reason", *UNITS)
_SCHEMA = pa.schema([pa.field("case_id", pa.string(), nullable=False),
    pa.field("particle_id", pa.int64(), nullable=False), pa.field("status", pa.string(), nullable=False),
    pa.field("terminal_reason", pa.string(), nullable=False),
    *(pa.field(name, pa.float64(), nullable=False) for name in UNITS)])


def write_results(metrics: dict[str, Any], rows: list[dict[str, Any]], result_dir: Path,
                  metrics_filename: str = "ideal_transport_metrics.json") -> dict[str, Any]:
    """Store the existing summary and per-case rows, preserving their order and SI units."""
    level = metrics.get("model_level")
    if level not in {"L1", "L2"} or not rows:
        raise ValueError("analytic RF event model level or rows differ")
    seen = set()
    selected = []
    for row in rows:
        if any(name not in row for name in FIELDS):
            raise ValueError("analytic RF event fields are incomplete")
        identity = (row["case_id"], row["particle_id"])
        if (not isinstance(identity[0], str) or not identity[0] or type(identity[1]) is not int
                or identity in seen or not isinstance(row["status"], str)
                or not isinstance(row["terminal_reason"], str)):
            raise ValueError("analytic RF event identity or classification differs")
        seen.add(identity)
        selected.append({name: row[name] for name in FIELDS})
    metadata = {"schema_version": 1, "kind": KIND, "model_level": level, "units": UNITS}
    schema = _SCHEMA.with_metadata({b"msplatform": json.dumps(metadata, sort_keys=True).encode("utf-8")})
    table = pa.Table.from_pylist(selected, schema=schema)
    result_dir.mkdir(parents=True, exist_ok=True)
    (result_dir / metrics_filename).write_text(json.dumps(metrics, indent=2) + "\n", encoding="utf-8")
    path = result_dir / FILENAME
    pq.write_table(table, path)
    return dict(file_record(path, recorded_path=Path(FILENAME)), schema_version=1,
                kind=KIND, status="complete", model_level=level, rows=table.num_rows)


def read_events(result_dir: Path, reference: Mapping[str, Any], *, columns: Sequence[str] | None = None) -> pa.Table:
    """Verify the bound analytic event product before returning selected columns."""
    level = reference.get("model_level")
    if (type(reference.get("schema_version")) is not int or reference["schema_version"] != 1
            or type(reference.get("rows")) is not int or reference.get("kind") != KIND
            or reference.get("status") != "complete" or reference.get("path") != FILENAME
            or level not in {"L1", "L2"}):
        raise ValueError("invalid analytic RF event reference")
    path = Path(result_dir) / FILENAME
    with guarded_input_records((dict(reference, path=str(path)),)):
        parquet_file = pq.ParquetFile(path)
        schema = parquet_file.schema_arrow
        try:
            metadata = json.loads((schema.metadata or {}).get(b"msplatform", b"{}"))
        except (ValueError, UnicodeDecodeError) as error:
            raise ValueError("invalid analytic RF event metadata") from error
        if not schema.equals(_SCHEMA, check_metadata=False) or metadata != {
            "schema_version": 1, "kind": KIND, "model_level": level, "units": UNITS,
        }:
            raise ValueError("invalid analytic RF event schema or units")
        table = parquet_file.read(columns=columns)
        if table.num_rows != reference.get("rows"):
            raise ValueError("analytic RF event row count differs")
    return table


def read_report_analytic_events(path: Path, result_dir: Path) -> pa.Table:
    report = load_json_object(path)
    product = report.get("particle_events_product")
    if path.name != "summary.json" or not isinstance(product, dict):
        raise ValueError("Expected published analytic RF summary with its particle events product")
    return read_events(result_dir, product)
