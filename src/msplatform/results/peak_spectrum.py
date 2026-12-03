"""One typed nominal-mass spectrum-grid product; scalar estimates stay in JSON."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, verify_record, guarded_input_records
from msplatform.io.strict_json import load_json_object

KIND = "nominal_mass_peak_spectrum"
FILENAME = "spectra.parquet"
_COLUMNS = {
    "tof_grid_us": ("time_grid_us", "us"),
    "tof_density": ("time_density", "1/us"),
    "tof_intensity_normalized": ("time_density_normalized", "1"),
    "mass_grid_Da": ("mass_grid_Da", "Da"),
    "mass_density": ("mass_density", "1/Da"),
    "mass_intensity_normalized": ("mass_density_normalized", "1"),
}


def write_peak_spectrum(directory: Path, spectra: Mapping[str, Any], *,
                        analysis_metadata: Mapping[str, Any],
                        time_reference: Mapping[str, Any] | None = None) -> dict[str, Any]:
    """Store the existing six grid arrays exactly as binary64, without a CSV mirror.

    The version-1 product reference is additive to existing scalar protocols.
    Callers own publication, provenance protection and unavailable observations;
    an unavailable spectrum has no table and a null reference in their report.
    """
    metadata = {"schema_version": 1, "kind": KIND,
                "units": {name: unit for name, (_, unit) in _COLUMNS.items()},
                "analysis_metadata": dict(analysis_metadata),
                "time_reference": dict(time_reference or analysis_metadata["time_reference"])}
    schema = pa.schema([pa.field(name, pa.float64(), nullable=False) for name in _COLUMNS],
                       metadata={b"msplatform": json.dumps(metadata, allow_nan=False, sort_keys=True).encode()})
    arrays = []
    for source, _ in _COLUMNS.values():
        values = np.asarray(spectra[source])
        if values.ndim != 1 or not values.size or values.dtype.kind not in "iuf" or not np.isfinite(values).all():
            raise ValueError("spectrum grids must be nonempty finite real one-dimensional arrays")
        arrays.append(pa.array(values, type=pa.float64(), safe=True))
    table = pa.Table.from_arrays(arrays, schema=schema)
    path = directory / FILENAME
    pq.write_table(table, path)
    return dict(file_record(path, recorded_path=Path(FILENAME)), schema_version=1,
                kind=KIND, status="complete", rows=table.num_rows)


def read_peak_spectrum(directory: Path, reference: Mapping[str, Any], *,
                       columns: Sequence[str] | None = None) -> pa.Table:
    """Verify a version-1 current product and project columns, without old-CSV fallback."""
    if (reference.get("schema_version") != 1 or reference.get("kind") != KIND
            or reference.get("status") != "complete" or reference.get("path") != FILENAME):
        raise ValueError("invalid peak-spectrum product reference")
    path = directory / FILENAME
    verify_record("peak spectrum", dict(reference, path=str(path)))
    schema = pq.read_schema(path)
    metadata = json.loads((schema.metadata or {}).get(b"msplatform", b"{}"))
    expected = pa.schema([pa.field(name, pa.float64(), nullable=False) for name in _COLUMNS])
    if (not schema.equals(expected, check_metadata=False) or metadata.get("schema_version") != 1
            or metadata.get("kind") != KIND
            or metadata.get("units") != {name: unit for name, (_, unit) in _COLUMNS.items()}):
        raise ValueError("invalid peak-spectrum table schema or units")
    table = pq.read_table(path, columns=columns)
    if table.num_rows != reference.get("rows"):
        raise ValueError("peak-spectrum row count differs")
    return table


_BIN_KIND = "source_mapping_bins"
_BIN_FILENAME = "source_mapping_bins.parquet"
_BIN_COLUMNS = {
    "initial_z_bin_center_mm": ("z_bin_center_mm", "mm"),
    "particle_count": ("z_bin_particle_count", "1"),
    "mean_tof_us": ("z_bin_mean_tof_us", "us"),
    "std_tof_ns": ("z_bin_std_tof_ns", "ns"),
}
_BIN_SEMANTICS = {"empty_bin_mean": "NaN", "count_below_two_std": "NaN", "sample_std_ddof": 1}


def _bin_schema():
    return pa.schema([pa.field(name, pa.int64() if name == "particle_count" else pa.float64(),
                               nullable=False) for name in _BIN_COLUMNS])


def _validate_bins(table: pa.Table) -> None:
    if table.num_rows <= 0 or any(table[name].null_count for name in _BIN_COLUMNS):
        raise ValueError("source bins require nonempty non-null columns")
    centers, counts, means, std = [table[name].to_numpy() for name in _BIN_COLUMNS]
    if (not np.isfinite(centers).all() or (counts < 0).any()
            or not np.isfinite(means[counts > 0]).all() or not np.isnan(means[counts == 0]).all()
            or not np.isfinite(std[counts > 1]).all() or (std[counts > 1] < 0).any()
            or not np.isnan(std[counts < 2]).all()):
        raise ValueError("source bins violate recorded count/mean/sample-standard-deviation semantics")


def write_source_mapping_bins(directory: Path, source_arrays: Mapping[str, Any]) -> dict[str, Any]:
    """Store the existing four scientific arrays once, with explicit NaN semantics."""
    arrays = []
    for name, (source, _) in _BIN_COLUMNS.items():
        values = np.asarray(source_arrays[source])
        if values.ndim != 1 or not values.size or values.dtype.kind not in "iuf":
            raise ValueError("source bins require nonempty real one-dimensional arrays")
        if name == "particle_count" and values.dtype.kind not in "iu":
            raise ValueError("source bin particle counts must be integers")
        arrays.append(pa.array(values, type=pa.int64() if name == "particle_count" else pa.float64(), safe=True))
    metadata = {"schema_version": 1, "kind": _BIN_KIND,
                "units": {name: unit for name, (_, unit) in _BIN_COLUMNS.items()},
                "semantics": _BIN_SEMANTICS}
    schema = _bin_schema().with_metadata({b"msplatform": json.dumps(metadata, allow_nan=False, sort_keys=True).encode()})
    table = pa.Table.from_arrays(arrays, schema=schema)
    _validate_bins(table)
    path = directory / _BIN_FILENAME
    pq.write_table(table, path)
    return dict(file_record(path, recorded_path=Path(_BIN_FILENAME)), schema_version=1,
                kind=_BIN_KIND, status="complete", rows=table.num_rows)


def read_source_mapping_bins(directory: Path, reference: Mapping[str, Any]) -> pa.Table:
    """Verify the current typed bins and their physical units; no CSV fallback."""
    if (not isinstance(reference, Mapping) or type(reference.get("schema_version")) is not int
            or reference["schema_version"] != 1 or reference.get("kind") != _BIN_KIND
            or reference.get("status") != "complete" or reference.get("path") != _BIN_FILENAME
            or type(reference.get("rows")) is not int or reference["rows"] <= 0):
        raise ValueError("invalid source-bin product reference")
    record = dict(reference, path=str(directory / _BIN_FILENAME))
    with guarded_input_records((record,)) as verify_inputs:
        table = pq.read_table(directory / _BIN_FILENAME)
        verify_inputs()
        metadata = json.loads((table.schema.metadata or {}).get(b"msplatform", b"{}"))
        if (not table.schema.equals(_bin_schema(), check_metadata=False)
                or not isinstance(metadata, dict) or type(metadata.get("schema_version")) is not int
                or not isinstance(metadata.get("semantics"), dict)
                or type(metadata["semantics"].get("sample_std_ddof")) is not int
                or metadata != {"schema_version": 1, "kind": _BIN_KIND,
                    "units": {name: unit for name, (_, unit) in _BIN_COLUMNS.items()},
                    "semantics": _BIN_SEMANTICS}):
            raise ValueError("invalid source-bin schema, units or semantics")
        if table.num_rows != reference["rows"]:
            raise ValueError("source-bin row count differs")
        _validate_bins(table)
        return table


def read_report_source_mapping_bins(path: Path) -> pa.Table:
    report = load_json_object(path)
    product = report.get("source_mapping_bin_product")
    if path.name != "metrics.json" or not isinstance(product, dict):
        raise ValueError("Expected published metrics.json with its source_mapping_bin_product")
    return read_source_mapping_bins(path.parent, product)
