"""Decode authenticated RF source tables and native recorded rows."""
from __future__ import annotations

import csv
from pathlib import Path
from typing import Any, Mapping

from msplatform.io.file_identity import file_sha256
from msplatform.particle_release.state_table import RELEASE_STATE_TABLE_FORMAT, read_release_state_table


def read_rf_transport_rows(path: Path) -> list[dict[str, str]]:
    """Decode current canonical CSV rows without coercing lexical particle IDs.

    The caller selects/authenticates the record; reading does not certify native
    loss, source closure, acceptance or scientific qualification.
    """
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        raise ValueError(f"CSV is empty: {path}")
    return rows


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
        rows = read_rf_transport_rows(path)
    else:
        raise ValueError("RF transport source has no recognized storage format")
    if file_sha256(path).upper() != expected.upper():
        raise ValueError("RF transport source changed during metrics decoding")
    return rows
