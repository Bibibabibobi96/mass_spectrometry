"""Decode an explicitly authenticated RF release, without a solver or results dependency."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import record_path, verify_record
from msplatform.io.strict_json import load_json_object
from msplatform.io.scientific_csv import iter_csv_rows
from msplatform.io.release_state_table import RELEASE_STATE_TABLE_FORMAT, read_release_state_table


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


def read_manifest_rf_transport_source(
    manifest: Mapping[str, Any], *, base_dir: Path, historical: bool = False,
) -> list[dict[str, Any]]:
    """Read the recorded release; metadata is mandatory for current products."""
    references = manifest.get("inputs", {})
    source = references.get("particle_source")
    if not isinstance(source, dict):
        raise ValueError("manifest lacks RF particle source identity")
    source_path = record_path(source, base_dir=base_dir)
    metadata_record = references.get("particle_source_metadata")
    if metadata_record is None and historical and source_path.suffix.lower() == ".csv":
        verify_record("recorded RF source", source, base_dir=base_dir)
        rows = list(iter_csv_rows(source_path, ()))
        verify_record("recorded RF source", source, base_dir=base_dir)
        if not rows:
            raise ValueError(f"CSV is empty: {source_path}")
        return rows
    if not isinstance(metadata_record, dict):
        raise ValueError("manifest lacks RF normalization source identity")
    verify_record("RF normalization source metadata", metadata_record, base_dir=base_dir)
    metadata = load_json_object(record_path(metadata_record, base_dir=base_dir))
    if (str(source.get("sha256", "")).upper() != str(metadata.get("source_sha256", "")).upper()
            or not source_path.is_file() or source_path.stat().st_size != source.get("bytes")):
        raise ValueError("RF normalization source manifest and metadata differ")
    return read_bound_rf_transport_source(source_path, metadata)
