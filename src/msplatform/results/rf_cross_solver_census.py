"""Typed cross-solver handoff census, independent of native event CSV wires."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object

KIND = "rf_cross_solver_handoff_census"
FILENAME = "cross_solver_handoff_census.parquet"
MODES = {"transport_no_collision", "transport_interface_readiness"}
UNITS = {"position_residual_mm": "mm", "velocity_residual_m_s": "m/s",
         "tof_residual_us": "us", "energy_residual_eV": "eV", "rf_phase_residual_rad": "rad"}
FIELDS = ("particle_id", "pair_status", "comsol_event", "simion_event", *UNITS)
_SCHEMA = pa.schema([pa.field("particle_id", pa.int64(), nullable=False),
    pa.field("pair_status", pa.string(), nullable=False), pa.field("comsol_event", pa.uint8(), nullable=False),
    pa.field("simion_event", pa.uint8(), nullable=False),
    *(pa.field(name, pa.float64(), nullable=True) for name in UNITS)])


def write_cross_solver_census(directory: Path, rows: Sequence[Mapping[str, Any]], *, mode: str) -> dict[str, Any]:
    """Store the existing handoff-only comparison without altering source events."""
    if mode not in MODES or not rows:
        raise ValueError("invalid cross-solver census mode or rows")
    selected = []
    previous = None
    for row in rows:
        if set(row) != {"particle_id", "pair_status", "left_event", "right_event", *UNITS}:
            raise ValueError("cross-solver census fields differ")
        identity = row["particle_id"]
        if type(identity) is not int or (previous is not None and identity <= previous):
            raise ValueError("cross-solver census particle IDs differ")
        previous = identity
        left, right = row["left_event"], row["right_event"]
        if type(left) is not int or type(right) is not int or left not in (0, 1) or right not in (0, 1):
            raise ValueError("cross-solver census event flags differ")
        status = {(1, 1): "paired", (1, 0): "left_only", (0, 1): "right_only", (0, 0): "neither"}[(left, right)]
        if row["pair_status"] != status:
            raise ValueError("cross-solver census pair status differs")
        item = {"particle_id": identity, "pair_status": status.replace("left_only", "comsol_only").replace("right_only", "simion_only"),
                "comsol_event": left, "simion_event": right}
        for name in UNITS:
            value = row[name]
            item[name] = None if value == "" else float(value)
        if (status == "paired" and any(item[name] is None for name in UNITS)) or (
                status != "paired" and any(item[name] is not None for name in UNITS)):
            raise ValueError("cross-solver census residual availability differs")
        selected.append(item)
    metadata = {"schema_version": 1, "kind": KIND, "event": "handoff", "mode": mode, "residual_units": UNITS}
    schema = _SCHEMA.with_metadata({b"msplatform": json.dumps(metadata, sort_keys=True).encode("utf-8")})
    table = pa.Table.from_pylist(selected, schema=schema)
    path = directory / FILENAME
    pq.write_table(table, path)
    return dict(file_record(path, recorded_path=Path(FILENAME)), schema_version=1,
                kind=KIND, status="complete", mode=mode, rows=table.num_rows)


def read_cross_solver_census(directory: Path, reference: Mapping[str, Any], *, columns: Sequence[str] | None = None) -> pa.Table:
    """Verify the bound table and optionally project columns."""
    mode = reference.get("mode")
    if (type(reference.get("schema_version")) is not int or reference["schema_version"] != 1
            or type(reference.get("rows")) is not int or reference.get("kind") != KIND or
            reference.get("status") != "complete" or reference.get("path") != FILENAME or mode not in MODES):
        raise ValueError("invalid cross-solver census reference")
    path = Path(directory) / FILENAME
    with guarded_input_records((dict(reference, path=str(path)),)):
        parquet_file = pq.ParquetFile(path)
        schema = parquet_file.schema_arrow
        try:
            metadata = json.loads((schema.metadata or {}).get(b"msplatform", b"{}"))
        except (ValueError, UnicodeDecodeError) as error:
            raise ValueError("invalid cross-solver census metadata") from error
        expected = {"schema_version": 1, "kind": KIND, "event": "handoff", "mode": mode, "residual_units": UNITS}
        if not schema.equals(_SCHEMA, check_metadata=False) or metadata != expected:
            raise ValueError("invalid cross-solver census schema or units")
        table = parquet_file.read(columns=columns)
        if table.num_rows != reference.get("rows"):
            raise ValueError("cross-solver census row count differs")
    return table


def read_report_handoff_census(path: Path, result_dir: Path) -> pa.Table:
    report = load_json_object(path)
    product = report.get("census_product")
    if (path.name != "summary.json" or not isinstance(product, dict) or report.get("role") not in {
        "rf_quadrupole_no_collision_cross_solver_summary", "rf_quadrupole_interface_readiness_cross_solver_summary",
    }):
        raise ValueError("Expected published cross-solver RF summary with its census product")
    return read_cross_solver_census(result_dir, product)
