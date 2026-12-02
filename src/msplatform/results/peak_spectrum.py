"""One typed nominal-mass spectrum-grid product; scalar estimates stay in JSON."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, verify_record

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
