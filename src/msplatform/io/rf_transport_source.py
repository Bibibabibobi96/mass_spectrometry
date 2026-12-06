"""Decode an explicitly authenticated RF release, without a solver or results dependency."""
from __future__ import annotations

import hashlib
from pathlib import Path
from typing import Any, Mapping

from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import record_path, verify_record
from msplatform.io.strict_json import (load_json_object, parse_json_object, require_dict,
    require_exact_keys, require_positive_integer)
from msplatform.io.scientific_csv import iter_csv_rows
from msplatform.io.release_state_table import RELEASE_STATE_TABLE_FORMAT, read_release_state_table, release_state_identity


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

def _recorded_sha256(value: Any) -> str:
    if not isinstance(value, str) or len(value) != 64 or any(c not in "0123456789ABCDEF" for c in value):
        raise ValueError("recorded RF source requires an explicit uppercase SHA-256")
    return value


def _recorded_basename(value: Any, suffix: str) -> None:
    if (not isinstance(value, str) or not value.endswith(suffix)
            or any(c in value for c in ("/", "\\", ":", "\0")) or value == suffix):
        raise ValueError("recorded RF source requires a canonical member basename")


def read_recorded_rf_source(path: Path, receipt_path: Path, *, expected_receipt_sha256: str
                            ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    """Bind an exact recorded RF population without reading or recomputing its old CSV."""
    payload = receipt_path.read_bytes()
    if hashlib.sha256(payload).hexdigest().upper() != _recorded_sha256(expected_receipt_sha256):
        raise ValueError("recorded RF source receipt SHA-256 differs from its authority")
    receipt = parse_json_object(payload, source="recorded RF source receipt")
    require_exact_keys(receipt, {"schema_version", "role", "mode", "particle_source", "recorded_origin"},
                       "recorded RF source receipt")
    if (type(receipt["schema_version"]) is not int or receipt["schema_version"] != 1
            or receipt["role"] != "rf_recorded_particle_source" or receipt["mode"] not in ("planar", "volume")):
        raise ValueError("recorded RF source receipt identity differs")
    source = require_dict(receipt["particle_source"], "recorded RF source member")
    origin = require_dict(receipt["recorded_origin"], "recorded RF source origin")
    semantic_keys = {"canonical_states_sha256", "ordered_particle_ids_sha256"}
    require_exact_keys(source, {"path", "bytes", "sha256", "canonical_table_format", "particle_count"}
                       | semantic_keys, "recorded RF source member")
    origin_keys = {"source_path", "source_sha256"}
    if receipt["mode"] == "volume":
        origin_keys.add("volume_snapshot_receipt")
    require_exact_keys(origin, origin_keys, "recorded RF source origin")
    _recorded_basename(source["path"], ".parquet")
    _recorded_basename(origin["source_path"], ".csv")
    if Path(source["path"]).stem != Path(origin["source_path"]).stem:
        raise ValueError("recorded RF source and origin basenames differ")
    _recorded_sha256(origin["source_sha256"])
    if receipt["mode"] == "volume":
        old = require_dict(origin["volume_snapshot_receipt"], "recorded RF physical volume receipt")
        require_exact_keys(old, {"path", "sha256"}, "recorded RF physical volume receipt")
        _recorded_basename(old["path"], ".receipt.json")
        _recorded_sha256(old["sha256"])
    if source["canonical_table_format"] != RELEASE_STATE_TABLE_FORMAT:
        raise ValueError("recorded RF source requires the current Parquet format")
    size = require_positive_integer(source["bytes"], "recorded RF source bytes")
    n = require_positive_integer(source["particle_count"], "recorded RF source particle count")
    sha = _recorded_sha256(source["sha256"])
    semantic = {field: _recorded_sha256(source[field]) for field in semantic_keys}
    if path.stat().st_size != size:
        raise ValueError("recorded RF source size differs from its receipt")
    rows = read_bound_rf_transport_source(path, dict(source_sha256=sha, source_storage_format=RELEASE_STATE_TABLE_FORMAT))
    if len(rows) != n or release_state_identity(rows) != semantic:
        raise ValueError("recorded RF source count or canonical state identity differs")
    return receipt, rows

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
