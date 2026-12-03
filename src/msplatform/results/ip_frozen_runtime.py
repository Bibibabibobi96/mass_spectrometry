"""Read exact run-frozen IP runtime metadata; never select a current author."""
from __future__ import annotations

from pathlib import Path

from msplatform.io.strict_json import parse_json_object


def read_frozen_runtime_profile(run: Path, *, allow_legacy: bool = False) -> dict:
    """Select one private budget; legacy names are read only for historical replay."""
    path = run / "inputs/runtime_profiles.json"
    legacy = run / "inputs/execution_profiles.json"
    if path.is_file() and legacy.is_file():
        raise ValueError("ambiguous frozen runtime profile contracts")
    role = "ion_processor_runtime_profiles"
    if not path.is_file() and allow_legacy:
        path, role = legacy, "ion_processor_execution_profiles"
    registry = parse_json_object(path.read_bytes(), source=str(path))
    if (registry.get("schema_version") != 1 or registry.get("role") != role
            or registry.get("project_id") != "ion_processor"):
        raise ValueError("frozen runtime profile identity differs")
    matches = [item for item in registry["profiles"] if item["profile_id"] == "native_functional"]
    if len(matches) != 1:
        raise ValueError("exactly one frozen native_functional runtime profile is required")
    return matches[0]


def archive_merged_worker_csv_enabled(run: Path) -> bool:
    enabled = read_frozen_runtime_profile(run)["archive_merged_worker_csv"]
    if not isinstance(enabled, bool):
        raise ValueError("archive_merged_worker_csv must be boolean")
    return enabled
