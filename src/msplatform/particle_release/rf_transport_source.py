"""Decode an explicitly authenticated RF release, without a solver or results dependency."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from msplatform.io.file_identity import file_sha256
from msplatform.io.scientific_csv import iter_csv_rows
from msplatform.particle_release.state_table import RELEASE_STATE_TABLE_FORMAT, read_release_state_table


def read_bound_rf_transport_source(path: Path, metadata: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Read the exact preflight-authenticated source, not a solver's private wire."""
    expected = metadata.get("source_sha256")
    if not isinstance(expected, str) or file_sha256(path).upper() != expected.upper():
        raise ValueError("RF transport source differs from the preflight identity")
    fmt = metadata.get("source_storage_format")
    if fmt == RELEASE_STATE_TABLE_FORMAT:
        rows = read_release_state_table(path)
    elif path.suffix == ".csv" and (
        fmt == "csv" or (fmt is None and metadata.get("schema_version") == 1
                         and metadata.get("role") == "multipole_canonical_particle_source_metadata")
    ):
        # Existing explicitly authored or already sealed CSV source, never a new release writer.
        rows = list(iter_csv_rows(path, ()))
        if not rows:
            raise ValueError(f"CSV is empty: {path}")
    else:
        raise ValueError("RF transport source has no recognized storage format")
    if file_sha256(path).upper() != expected.upper():
        raise ValueError("RF transport source changed during metrics decoding")
    return rows
