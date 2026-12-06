"""Read exact run-frozen IP runtime metadata; never select a current author."""
from __future__ import annotations

from pathlib import Path

from msplatform.io.strict_json import parse_json_object


RUNTIME_PROFILE_PATH = "inputs/runtime_profiles.json"


def read_frozen_runtime_profile(run: Path) -> dict:
    """Read the run's current private budget; never select a retired name."""
    path = run / RUNTIME_PROFILE_PATH
    legacy = run / "inputs/execution_profiles.json"
    if path.is_file() and legacy.is_file():
        raise ValueError("ambiguous frozen runtime profile contracts")
    registry = parse_json_object(path.read_bytes(), source=str(path))
    if (type(registry.get("schema_version")) is not int or registry["schema_version"] != 1
            or registry.get("role") != "ion_processor_runtime_profiles"
            or registry.get("project_id") != "ion_processor"):
        raise ValueError("frozen runtime profile identity differs")
    matches = [item for item in registry["profiles"] if item["profile_id"] == "native_functional"]
    if len(matches) != 1:
        raise ValueError("exactly one frozen native_functional runtime profile is required")
    return matches[0]
