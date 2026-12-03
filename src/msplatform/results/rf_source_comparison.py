"""Read and authenticate recorded RF source-comparison arms."""
from __future__ import annotations

import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any

from msplatform.contracts.transport_interface import transport_observations
from msplatform.io.manifest_records import record_path, verify_record


def _load_json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def _canonical_sha256(value: Any) -> str:
    return hashlib.sha256(
        json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    ).hexdigest().upper()


def _verify_success_manifest(path: Path) -> dict[str, Any]:
    """Verify every frozen record before reading a source-model run."""

    path = path.resolve()
    manifest = _load_json(path)
    if manifest.get("status") != "success":
        raise ValueError(f"source-model arm is not a success manifest: {path}")
    manifest_copy_dir = path.parent
    verify_record("run_config", manifest["run_config"], base_dir=manifest_copy_dir)
    # Campaign analysis freezes a copy of each source manifest.  The copied
    # record still deliberately points at the original, hash-verified source
    # run, which is the authority for its input/output records.
    config_path = record_path(manifest["run_config"], base_dir=manifest_copy_dir)
    run_dir = config_path.parent
    for name, record in manifest.get("inputs", {}).items():
        verify_record(f"input {name}", record, base_dir=run_dir)
    for index, record in enumerate(manifest.get("outputs", []), start=1):
        verify_record(f"output {index}", record, base_dir=run_dir)
    return manifest


def _terminal_fingerprint(manifest: dict[str, Any], run_dir: Path) -> str:
    try:
        resolved_path = record_path(
            manifest["inputs"]["multipole_resolved_design"], base_dir=run_dir
        )
        resolved = _load_json(resolved_path)
    except (KeyError, OSError, TypeError, ValueError) as error:
        raise ValueError("source-model arm lacks a readable resolved terminal") from error
    terminal = {
        "observations": transport_observations(resolved),
        "enclosure": resolved["geometry_mm"]["enclosure"],
        "static_electrodes_V": resolved.get("static_electrodes_V"),
    }
    return _canonical_sha256(terminal)


def _source_authority(data: dict[str, Any]) -> str:
    authority = data["config"].get("provenance", {}).get("particle_source_authority_sha256")
    if isinstance(authority, str) and len(authority) == 64:
        return authority.upper()
    # A volume snapshot intentionally bypasses planar phase derivation, so it
    # has no derivation provenance.  Its frozen manifest input is the direct,
    # hash-verified source authority instead.
    record = data["manifest"].get("inputs", {}).get("particle_source")
    source_sha = record.get("sha256") if isinstance(record, dict) else None
    if not isinstance(source_sha, str) or len(source_sha) != 64:
        raise ValueError("source-model arm lacks particle-source authority")
    return source_sha.upper()

def read_source_rows(manifest: dict[str, Any], run_dir: Path) -> list[dict[str, str]]:
    try:
        source_path = record_path(manifest["inputs"]["particle_source"], base_dir=run_dir)
        with source_path.open(encoding="utf-8-sig", newline="") as handle:
            return list(csv.DictReader(handle))
    except (KeyError, OSError, TypeError, ValueError) as error:
        raise ValueError("source-model arm lacks a readable canonical particle source") from error


def read_state_rows(state_path: Path) -> list[dict[str, str]]:
    with state_path.open(encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _resource_metrics(manifest: dict[str, Any], run_dir: Path) -> dict[str, float] | None:
    records = [
        record for record in manifest.get("outputs", [])
        if record_path(record, base_dir=run_dir).name == "resource_usage.json"
    ]
    if len(records) != 1:
        return None
    value = _load_json(record_path(records[0], base_dir=run_dir))
    fields = (
        "wall_clock_seconds",
        "peak_process_tree_working_set_bytes",
        "peak_run_directory_bytes",
        "final_retained_bytes",
    )
    try:
        metrics = {field: float(value[field]) for field in fields}
    except (KeyError, TypeError, ValueError):
        return None
    return metrics if all(math.isfinite(item) for item in metrics.values()) else None
