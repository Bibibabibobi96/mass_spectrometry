"""Load, validate, and bind the deployment artifact-capacity policy."""

from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any

from msplatform.execution.resources import resource_path
from msplatform.io.manifest_records import file_record, verify_record

POLICY_PATH = resource_path("artifact_capacity_policy.json")


def _load_object(path: Path) -> dict[str, Any] | None:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return value if isinstance(value, dict) else None


def validate_capacity_policy(policy: dict[str, Any] | None) -> dict[str, Any]:
    """Validate the complete version-2 deployment policy without side effects."""
    expected = {
        "schema_version", "role", "description", "target_gib", "minimum_free_gib",
        "light_evidence_budget_bytes", "startup_gate_target_seconds",
        "startup_gate_deadline_seconds", "eviction_order",
    }
    if policy is None or set(policy) != expected:
        raise RuntimeError("artifact capacity policy fields differ")
    if policy.get("schema_version") != 2 or policy.get("role") != "artifact_capacity_policy":
        raise RuntimeError("artifact capacity policy identity differs")
    for field, positive in (
        ("target_gib", True), ("minimum_free_gib", False),
        ("light_evidence_budget_bytes", False),
        ("startup_gate_target_seconds", True), ("startup_gate_deadline_seconds", True),
    ):
        value = policy.get(field)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
            raise RuntimeError(f"artifact capacity policy {field} is invalid")
        if value < 0 or (positive and value <= 0):
            raise RuntimeError(f"artifact capacity policy {field} is invalid")
    if policy["startup_gate_deadline_seconds"] < policy["startup_gate_target_seconds"]:
        raise RuntimeError("artifact capacity policy timing thresholds are inverted")
    if policy.get("eviction_order") != [
        "rebuildable_payload", "published_cache",
    ]:
        raise RuntimeError("artifact capacity policy eviction_order differs")
    return policy


def load_capacity_policy(path: Path | None = None) -> dict[str, Any]:
    """Load and validate the selected policy, defaulting to the package resource."""
    selected = POLICY_PATH if path is None else path
    return validate_capacity_policy(_load_object(selected))


def capture_capacity_policy(path: Path | None = None) -> dict[str, Any]:
    """Return the validated snapshot, source file identity, and canonical digest."""
    selected = POLICY_PATH if path is None else path
    source = file_record(selected, "required_evidence")
    policy = load_capacity_policy(selected)
    verify_record("selected capacity policy", source)
    return dict(
        source_record=source,
        snapshot=policy,
        snapshot_sha256=hashlib.sha256(json.dumps(
            policy, sort_keys=True, separators=(",", ":"),
        ).encode("utf-8")).hexdigest(),
    )
