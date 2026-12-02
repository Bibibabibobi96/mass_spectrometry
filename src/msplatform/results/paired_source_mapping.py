"""One typed product of explicitly paired recorded source/TOF observations."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, verify_record

KIND = "paired_source_tof_observations"
FILENAME = "source_mapping_particles.parquet"
_TIME = {"kind": "caller_supplied_tof", "unit": "us", "clock_qualification": "unspecified"}
_COORDINATES = {"kind": "recorded_initial_coordinates", "unit": "mm", "frame_qualification": "unspecified"}
_POPULATION_BASIS = "identical_ordered_original_detected_ids_not_complete_mother"


def _units(left: str, right: str) -> dict[str, str]:
    if not isinstance(left, str) or not isinstance(right, str) or not left or not right or left == right:
        raise ValueError("paired observation labels must be distinct nonempty strings")
    return {"particle_id": "1", "initial_x_mm": "mm", "initial_y_mm": "mm", "initial_z_mm": "mm",
            "initial_energy_eV": "eV", f"{left}_tof_us": "us", f"{right}_tof_us": "us",
            f"{right}_minus_{left}_tof_ns": "ns"}


def _schema(left: str, right: str) -> pa.Schema:
    return pa.schema([pa.field(name, pa.int64() if name == "particle_id" else pa.float64(), nullable=False)
                      for name in _units(left, right)])


def write_paired_source_mapping(directory: Path, frame: pd.DataFrame, *, left_label: str,
                                 right_label: str, provenance: Mapping[str, Any]) -> dict[str, Any]:
    """Store the existing paired rows once; never infer IDs, clock or missing observations.

    Caller science must establish identical ordered original detected IDs. This
    selected comparison product is not a full mother cohort or a birth product.
    """
    schema = _schema(left_label, right_label)
    if list(frame.columns) != schema.names or provenance.get("sample_relationship") != "paired_fixed_particles":
        raise ValueError("explicit paired observation columns and selection are required")
    ids = frame["particle_id"]
    if (ids.dtype.kind not in "iu" or ids.empty or ids.duplicated().any()
            or (ids <= 0).any() or (ids > np.iinfo(np.int64).max).any()):
        raise ValueError("paired observation IDs must be unique positive int64 values")
    if any(not np.isfinite(frame[name].to_numpy()).all() for name in schema.names[1:]):
        raise ValueError("paired observations must be finite")
    metadata = {"schema_version": 1, "kind": KIND, "left_label": left_label, "right_label": right_label,
                "units": _units(left_label, right_label), "provenance": dict(provenance),
                "population_basis": _POPULATION_BASIS,
                "time_reference": _TIME, "source_coordinates": _COORDINATES}
    schema = schema.with_metadata({b"msplatform": json.dumps(metadata, allow_nan=False, sort_keys=True).encode()})
    table = pa.Table.from_pandas(frame, schema=schema, preserve_index=False, safe=True)
    path = directory / FILENAME
    pq.write_table(table, path)
    return dict(file_record(path, recorded_path=Path(FILENAME)), schema_version=1, kind=KIND,
                status="complete", rows=table.num_rows, left_label=left_label, right_label=right_label)


def read_paired_source_mapping(directory: Path, reference: Mapping[str, Any], *,
                                expected_labels: tuple[str, str] | None = None,
                                columns: Sequence[str] | None = None) -> pa.Table:
    """Verify one current reference, its bytes, labels and units before column projection."""
    if (not isinstance(reference, Mapping) or type(reference.get("schema_version")) is not int
            or reference["schema_version"] != 1 or reference.get("kind") != KIND
            or reference.get("status") != "complete" or reference.get("path") != FILENAME
            or type(reference.get("rows")) is not int or reference["rows"] <= 0):
        raise ValueError("invalid paired observation reference")
    labels = (reference.get("left_label"), reference.get("right_label"))
    schema = _schema(*labels)
    if expected_labels is not None and labels != expected_labels:
        raise ValueError("paired observation labels differ from the selected comparison")
    path = directory / FILENAME
    verify_record("paired observations", dict(reference, path=str(path)))
    actual = pq.read_schema(path)
    metadata = json.loads((actual.metadata or {}).get(b"msplatform", b"{}"))
    if (not actual.equals(schema, check_metadata=False) or not isinstance(metadata, dict)
            or type(metadata.get("schema_version")) is not int or metadata["schema_version"] != 1
            or metadata.get("kind") != KIND or metadata.get("left_label") != labels[0]
            or metadata.get("right_label") != labels[1] or metadata.get("units") != _units(*labels)
            or metadata.get("population_basis") != _POPULATION_BASIS
            or metadata.get("time_reference") != _TIME or metadata.get("source_coordinates") != _COORDINATES
            or not isinstance(metadata.get("provenance"), dict)
            or metadata.get("provenance", {}).get("sample_relationship") != "paired_fixed_particles"):
        raise ValueError("invalid paired observation schema or semantics")
    table = pq.read_table(path, columns=columns)
    if table.num_rows != reference.get("rows"):
        raise ValueError("paired observation row count differs")
    return table
