"""Canonical sampled transverse-field envelope and its report binding."""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.analysis.oa_accelerator_field import METRICS
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object


CURVE_FILENAME = "transverse_field_uniformity_curve.parquet"
REPORT_FILENAME = "transverse_field_uniformity_metrics.json"
_KIND = "oa_accelerator_transverse_field_curve"
_FLAGS = tuple(f"{metric}_pass" for metric in METRICS)
_METADATA = {"schema_version": 1, "kind": _KIND,
             "units": {"abs_y_mm": "mm", **dict.fromkeys(METRICS, "1")}}
_SCHEMA = pa.schema([
    *(pa.field(name, pa.float64(), nullable=False) for name in ("abs_y_mm", *METRICS)),
    *(pa.field(name, pa.bool_(), nullable=False) for name in (*_FLAGS, "all_metrics_pass")),
], metadata={b"msplatform": json.dumps(_METADATA, sort_keys=True).encode("utf-8")})


def _validate_curve(table: pa.Table) -> None:
    if (not table.schema.equals(_SCHEMA, check_metadata=True) or not table.num_rows
            or any(column.null_count for column in table.columns)):
        raise ValueError("Transverse-field curve schema, units or rows differ")
    offset = table["abs_y_mm"].to_numpy()
    if np.any(np.diff(offset) <= 0.0):
        raise ValueError("Transverse-field curve offsets must be strictly increasing")
    for name in ("abs_y_mm", *METRICS):
        values = table[name].to_numpy()
        if not (np.isfinite(values) & (values >= 0.0)).all():
            raise ValueError("Transverse-field curve values must be finite and nonnegative")
    combined = np.logical_and.reduce([table[name].to_numpy() for name in _FLAGS])
    if not np.array_equal(table["all_metrics_pass"].to_numpy(), combined):
        raise ValueError("Transverse-field curve combined criterion differs from its metrics")


def write_transverse_curve(directory: Path, envelope) -> dict:
    if list(envelope.columns) != _SCHEMA.names:
        raise ValueError("Transverse-field curve columns differ")
    table = pa.Table.from_pandas(envelope, schema=_SCHEMA, preserve_index=False)
    table = table.replace_schema_metadata(_SCHEMA.metadata)
    _validate_curve(table)
    path = directory / CURVE_FILENAME
    pq.write_table(table, path)
    return dict(file_record(path, recorded_path=Path(CURVE_FILENAME)),
                kind=_KIND, schema_version=1, status="complete", rows=table.num_rows)


def read_report_transverse_curve(path: Path) -> pa.Table:
    report = load_json_object(path)
    reference = report.get("curve_product")
    if (path.name != REPORT_FILENAME or type(report.get("schema_version")) is not int
            or report["schema_version"] != 2 or report.get("status") != "PASS"
            or report.get("role") != "oatof_accelerator_transverse_field_uniformity_reference"
            or not isinstance(reference, dict) or type(reference.get("schema_version")) is not int
            or reference["schema_version"] != 1 or reference.get("kind") != _KIND
            or reference.get("status") != "complete" or reference.get("path") != CURVE_FILENAME
            or type(reference.get("rows")) is not int):
        raise ValueError("Expected published transverse-field metrics with its typed curve")
    product = path.parent / CURVE_FILENAME
    with guarded_input_records((dict(reference, path=str(product)),)):
        table = pq.read_table(product)
        _validate_curve(table)
        if table.num_rows != reference["rows"]:
            raise ValueError("Transverse-field curve row count differs")
    return table
