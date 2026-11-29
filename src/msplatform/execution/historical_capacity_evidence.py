"""Read version-1 historical capacity ownership evidence without lifecycle writes."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

from msplatform.execution import capacity_ledger
from msplatform.execution.resources.workspace_paths import resolve_run_artifact_root
from msplatform.io.manifest_records import (
    record_path,
    require_completed_terminal_publication,
    verify_record,
)


HISTORICAL_CAPACITY_EVIDENCE_VERSION = 1
_TERMINAL_STATUSES = {"success", "failed", "interrupted"}
_SEALED_PAYLOAD_REASON_PREFIX = "owner sealed stopped payload; "


def _load_json(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError(f"{label} is missing or invalid: {path}") from exc
    if not isinstance(value, dict):
        raise ValueError(f"{label} must be one JSON object: {path}")
    return value


def _owned_run_context(artifact_root: Path, config_path: Path) -> tuple[Path, dict[str, Any]]:
    root = artifact_root.resolve(strict=True)
    config_path = config_path.resolve(strict=True)
    run_dir = config_path.parent
    if config_path.name != "run_config.json" or run_dir.parent.name != "runs":
        raise ValueError("capacity-ledger run_config must be a direct runs/<run-id>/run_config.json")
    capacity_ledger.capacity_object_path(root, run_dir)
    config = _load_json(config_path, "source run config")
    project, run_id = config.get("project"), config.get("run_id")
    if isinstance(project, str) and isinstance(run_id, str):
        owner_kind = "assembly" if project == "instrument_assembly" else "component"
        current = resolve_run_artifact_root(root, owner_kind=owner_kind, owner_id=project) / "runs" / run_id
        legacy = root / "projects" / project / "runs" / run_id
        if run_dir not in {current, legacy}:
            raise ValueError("run config identity differs from its owner run directory")
    lifecycle = config.get("capacity_ledger_lifecycle")
    if not isinstance(lifecycle, dict) or lifecycle.get("schema_version") != 1 or lifecycle.get("enabled") is not True:
        raise ValueError("run config has not opted into capacity-ledger lifecycle")
    if Path(str(lifecycle.get("artifact_root", ""))).resolve(strict=True) != root:
        raise ValueError("run capacity-ledger artifact_root differs from the invoked root")
    budget = lifecycle.get("light_evidence_budget_bytes")
    if isinstance(budget, bool) or not isinstance(budget, int) or budget <= 0:
        raise ValueError("run light-evidence budget must be a positive integer")
    return run_dir, config


def read_historical_capacity_owner(manifest_record: dict[str, Any], *,
        consumer_artifact_root: Path | None = None,
        stopped_receipt_record: dict[str, Any] | None = None) -> dict[str, str]:
    """Validate a terminal run's frozen owner evidence without reading its payload."""
    manifest_path = record_path(manifest_record)
    if manifest_path.name != "run_manifest.json":
        raise ValueError("source protection requires an explicit run manifest record")
    require_completed_terminal_publication(manifest_path)
    verify_record("source protection manifest", manifest_record)
    manifest = _load_json(manifest_path, "source manifest")
    if (manifest.get("schema_version") not in (1, 2) or manifest.get("role") != "simulation_run_manifest"
            or manifest.get("status") not in _TERMINAL_STATUSES | {"superseded", "checkpoint"}
            or manifest.get("lifecycle_state") == "provisional"):
        raise ValueError("source protection requires a completed terminal run")
    stopped = None
    config_record = manifest.get("run_config")
    if manifest["status"] == "checkpoint":
        if stopped_receipt_record is None:
            raise ValueError("checkpoint source requires its explicit stopped payload receipt")
        verify_record("source stopped payload receipt", stopped_receipt_record)
        stopped = _load_json(record_path(stopped_receipt_record), "source stopped payload receipt")
        role = stopped.get("role")
        if role in {"capacity_only_administrative_closure", "capacity_only_stopped_diagnostic"}:
            valid_version = ((role == "capacity_only_administrative_closure" and "schema_version" not in stopped)
                             or (role == "capacity_only_stopped_diagnostic" and type(stopped.get("schema_version")) is int
                                 and stopped["schema_version"] == 1))
            if (not valid_version or stopped.get("status") != "capacity_sealed"
                    or Path(stopped.get("run_directory", "")).resolve() != manifest_path.parent
                    or not isinstance(stopped.get("seal"), dict)):
                raise ValueError("source administrative stopped payload envelope differs")
            stopped = stopped["seal"]
        if (stopped.get("schema_version") != 1 or stopped.get("role") != "run_capacity_lifecycle_receipt"
                or stopped.get("action") != "seal_stopped_payload" or stopped.get("status") != "ready"
                or stopped.get("run_status") != "checkpoint"
                or Path(stopped.get("run_directory", "")).resolve() != manifest_path.parent
                or stopped.get("continuation") != "new_run_required"):
            raise ValueError("checkpoint source stopped payload receipt differs")
        config_record = stopped.get("run_config")
    if not isinstance(config_record, dict):
        raise ValueError("source manifest must bind its run config")
    config_path = record_path(config_record, base_dir=manifest_path.parent)
    if config_path != manifest_path.parent / "run_config.json":
        raise ValueError("source manifest run config is outside its owning run")
    verify_record("source protection run config", config_record, base_dir=manifest_path.parent)
    config = _load_json(config_path, "source run config")
    lifecycle = config.get("capacity_ledger_lifecycle")
    if isinstance(lifecycle, dict) and lifecycle.get("artifact_root"):
        run_dir, config = _owned_run_context(Path(lifecycle["artifact_root"]), config_path)
        root = Path(lifecycle["artifact_root"]).resolve(strict=True)
    else:
        if consumer_artifact_root is None:
            raise ValueError("source has no frozen capacity owner; provide sufficient source evidence")
        root = consumer_artifact_root.resolve(strict=True)
        run_dir = config_path.parent
        project, run_id = config.get("project"), config.get("run_id")
        expected = root / "projects" / str(project or "") / "runs" / str(run_id or "")
        candidates = {expected.resolve()}
        if isinstance(project, str) and isinstance(run_id, str):
            owner_kind = "assembly" if project == "instrument_assembly" else "component"
            candidates.add(resolve_run_artifact_root(root, owner_kind=owner_kind, owner_id=project) / "runs" / run_id)
        if run_dir not in candidates or run_dir.parent.name != "runs":
            raise ValueError("cross-root source has no frozen capacity owner; provide sufficient source evidence")
        capacity_ledger.capacity_object_path(root, run_dir)
    for name in ("run_id", "project", "mode"):
        if not isinstance(config.get(name), str) or manifest.get(name) != config[name]:
            raise ValueError(f"source manifest and run config {name} differ")
    if config["run_id"] != run_dir.name:
        raise ValueError("source run identity differs from its owning directory")
    if "paths" in config and Path(config["paths"]["artifact_root"]).resolve(strict=True) != root:
        raise ValueError("source frozen path context and capacity owner differ")
    if stopped is not None:
        ledger = capacity_ledger.load_capacity_ledger(root)
        relative = run_dir.relative_to(root).as_posix()
        entries = [] if ledger is None else [item for item in ledger["objects"] if item.get("path") == relative]
        if (len(entries) != 1 or entries[0] != stopped.get("ledger_entry")
                or entries[0].get("status") != "ready" or entries[0].get("class") != "rebuildable_payload"
                or entries[0].get("pin") is not True
                or not str(entries[0].get("retention_reason", "")).startswith(_SEALED_PAYLOAD_REASON_PREFIX)):
            raise ValueError("checkpoint source lacks its actual ready pinned owner range")
    return {"artifact_root": str(root), "run_directory": str(run_dir)}
