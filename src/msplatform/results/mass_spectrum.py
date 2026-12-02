"""Typed tables for recorded mass-spectrum analysis, separate from small metrics.

These are historical diagnostic views in the recorded us/mm/Th units, not SI
particle terminal products. Optional absent observations remain Arrow nulls.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Sequence

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, verify_record

TABLE_NAMES = {
    "particles": "mass_spectrum_particles.parquet",
    "species": "mass_spectrum_summary.parquet",
    "peak_shape_comparisons": "mass_peak_shape_comparison.parquet",
}
_INTEGER = {"particle_id", "charge_state", "emitted", "detected",
            "comsol_particles", "simion_particles"}
_STRING = {"solver", "species_id", "event"}


def _column_type(name: str) -> pa.DataType:
    if name in _INTEGER:
        return pa.int64()
    if name in _STRING:
        return pa.string()
    return pa.bool_() if name == "hit" else pa.float64()


def _column_unit(name: str) -> str:
    for suffix, unit in (("_us", "us"), ("_ns", "ns"), ("_mm", "mm"),
                         ("_eV", "eV"), ("_amu", "amu"), ("_ppm", "ppm")):
        if name.endswith(suffix):
            return unit
    return "Th" if name == "mz" or name.endswith("_mz") else "1"


def write_mass_spectrum_tables(directory: Path, *, tables: dict[str, pd.DataFrame],
                               provenance: dict[str, Any]) -> dict[str, Any]:
    """Write each distinct table once using Arrow's supported Parquet writer.

    Exact integer IDs never pass through floating point; scientific columns use
    binary64. The managed caller owns publication and immutability.
    """
    if set(tables) != set(TABLE_NAMES):
        raise ValueError("mass-spectrum table set differs")
    references = {}
    for kind, name in TABLE_NAMES.items():
        frame = tables[kind]
        metadata = {"schema_version": 1, "kind": kind, "provenance": provenance,
                    "units": {column: _column_unit(column) for column in frame.columns},
                    "frame": "recorded_detector_local",
                    "clock": "caller_supplied_tof_unspecified_qualification",
                    "population": "detected_rows_with_declared_emitted_denominator"}
        schema = pa.schema([(column, _column_type(column)) for column in frame.columns],
                           metadata={b"msplatform": json.dumps(metadata, allow_nan=False).encode()})
        table = pa.Table.from_pandas(frame, schema=schema, preserve_index=False, safe=True)
        path = directory / name
        pq.write_table(table, path)
        references[kind] = dict(file_record(path, recorded_path=Path(name)),
                                rows=len(frame), format="parquet", schema_version=1)
    return references


def read_mass_spectrum_table(directory: Path, reference: dict[str, Any], *,
                             columns: Sequence[str] | None = None) -> pa.Table:
    """Verify a current table reference and project columns without CSV fallback."""
    name = reference.get("path")
    if name not in TABLE_NAMES.values() or reference.get("format") != "parquet":
        raise ValueError("invalid mass-spectrum table reference")
    path = directory / name
    verify_record("mass-spectrum table", dict(reference, path=str(path)))
    schema = pq.read_schema(path)
    metadata = json.loads((schema.metadata or {}).get(b"msplatform", b"{}"))
    kind = next(kind for kind, filename in TABLE_NAMES.items() if filename == name)
    if metadata.get("schema_version") != 1 or metadata.get("kind") != kind:
        raise ValueError("invalid mass-spectrum table metadata")
    if any(field.type != _column_type(field.name) for field in schema):
        raise ValueError("invalid mass-spectrum column types")
    table = pq.read_table(path, columns=columns)
    if table.num_rows != reference.get("rows"):
        raise ValueError("mass-spectrum row count differs")
    return table
