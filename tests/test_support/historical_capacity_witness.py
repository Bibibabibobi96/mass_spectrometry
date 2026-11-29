"""Construct fixed historical capacity witnesses for tests only."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Iterable

from msplatform.execution.capacity_ledger import (
    PA_CACHE_MANAGER, PA_CACHE_RELATIVE_PREFIXES, capacity_object_path,
    load_capacity_ledger, resolve_ledger_path,
)
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.manifest_records import file_record


def _entry(root: Path, run_config: Path) -> tuple[dict[str, Any], dict[str, Any], Path, Path]:
    root = root.resolve(strict=True)
    run = run_config.resolve(strict=True).parent
    ledger = load_capacity_ledger(root)
    if ledger is None or run.parent.name != "runs":
        raise ValueError("historical capacity witness requires an initialized ledger and owned run")
    relative = run.relative_to(root).as_posix()
    entry = next((item for item in ledger["objects"] if item.get("path") == relative), None)
    if entry is None:
        entry = {"path": relative}
        ledger["objects"].append(entry)
    return ledger, entry, root, run


def _write(root: Path, ledger: dict[str, Any]) -> None:
    write_json_atomic(resolve_ledger_path(root), ledger)


def record_historical_object(
    artifact_root: Path, *, path: Path | str, object_class: str, bytes_count: int,
    status: str = "ready", identity: str | None = None, pin: bool = False,
    pin_reason: str | None = None, owner: str | None = None,
    retention_reason: str | None = None, review_deadline: str | None = None,
    retirement_route: str | None = None, recovery_reason: str | None = None,
    recovery_task: str | None = None,
    recovery_evidence_paths: Iterable[Path | str] = (),
    consumers: Iterable[Path | str] = (), ledger_path: Path | None = None,
) -> dict[str, Any]:
    """Insert one explicit v3 fixture entry without invoking a production writer."""
    root = artifact_root.resolve(strict=True)
    destination = resolve_ledger_path(root, ledger_path)
    ledger = load_capacity_ledger(root, destination)
    if ledger is None:
        raise ValueError("historical capacity witness requires an initialized ledger")
    _, relative = capacity_object_path(root, path)
    canonical_consumers = sorted({capacity_object_path(root, value)[1] for value in consumers})
    canonical_recovery = sorted({capacity_object_path(root, value)[1] for value in recovery_evidence_paths})
    entry = {"path": relative, "class": object_class, "bytes": bytes_count,
             "status": status, "pin": bool(pin), "owner": str(owner).strip()}
    if identity is not None:
        entry["identity"] = str(identity)
    if object_class == "published_cache" and relative.startswith(PA_CACHE_RELATIVE_PREFIXES):
        entry["manager"] = PA_CACHE_MANAGER
    if pin:
        entry["pin_reason"] = str(pin_reason).strip()
    if status == "writing":
        entry["review_deadline"] = str(review_deadline)
        entry["recovery_reason"] = str(recovery_reason).strip()
        if recovery_task is not None:
            entry["recovery_task"] = recovery_task.strip()
        if canonical_recovery:
            entry["recovery_evidence_paths"] = canonical_recovery
        if canonical_consumers:
            entry["consumers"] = canonical_consumers
    objects = ledger["objects"]
    existing = next((item for item in objects if item.get("path") == relative), None)
    previous = int(existing.get("bytes", 0)) if existing and existing.get("status") != "retired" else 0
    if existing is None:
        objects.append(entry)
    else:
        existing.clear()
        existing.update(entry)
    ledger["resident_bytes"] += bytes_count - previous
    write_json_atomic(destination, ledger)
    if load_capacity_ledger(root, destination) is None:
        raise ValueError("historical capacity witness is not a valid v3 ledger")
    return entry


def register_writing(artifact_root: Path, run_config: Path) -> dict[str, Any]:
    """Create the fixed writing-range witness formerly produced by the old writer."""
    ledger, entry, root, run = _entry(artifact_root, run_config)
    files = [path for path in run.rglob("*") if path.is_file()]
    previous = int(entry.get("bytes", 0))
    entry.clear()
    entry.update(path=run.relative_to(root).as_posix(), **{"class": "rebuildable_payload"},
        bytes=sum(path.stat().st_size for path in files), status="writing", pin=False,
        owner=run.parent.parent.name, retention_reason="active run awaiting terminal retention",
        review_deadline="2027-01-01", retirement_route="owner_managed_disposition",
        recovery_reason="run_manifest_not_terminal")
    ledger["resident_bytes"] += entry["bytes"] - previous
    _write(root, ledger)
    return {"schema_version": 1, "role": "run_capacity_lifecycle_receipt", "action": "register_writing",
        "status": "writing", "run_directory": str(run), "bytes": entry["bytes"],
        "file_count": len(files), "ledger_entry": entry}


def seal_checkpoint(artifact_root: Path, run_config: Path, *, owner: str,
        writing_stopped: bool = False, retain_payload: bool = False,
        retention_reason: str | None = None, **_ignored: Any) -> dict[str, Any]:
    """Create an exact ready pinned stopped-payload witness without production writers."""
    if not writing_stopped or not retain_payload or not isinstance(retention_reason, str) or not retention_reason.strip():
        raise ValueError("historical witness requires stopped writing and explicit payload retention")
    ledger, entry, root, run = _entry(artifact_root, run_config)
    if owner != run.parent.parent.name:
        raise ValueError("historical witness owner differs")
    manifest = json.loads((run/"run_manifest.json").read_text(encoding="utf-8-sig"))
    files = [path for path in run.rglob("*") if path.is_file()]
    total = sum(path.stat().st_size for path in files)
    previous = int(entry.get("bytes", 0))
    entry.clear()
    entry.update(path=run.relative_to(root).as_posix(), **{"class": "rebuildable_payload"},
        bytes=total, status="ready", pin=True, pin_reason=retention_reason.strip(), owner=owner,
        retention_reason="owner sealed stopped payload; " + retention_reason.strip(),
        review_deadline="2027-01-01", retirement_route="owner_managed_disposition")
    ledger["resident_bytes"] += total - previous
    _write(root, ledger)
    return {"schema_version": 1, "role": "run_capacity_lifecycle_receipt",
        "action": "seal_stopped_payload", "status": "ready", "run_status": manifest["status"],
        "run_directory": str(run), "bytes": total, "file_count": len(files),
        "continuation": "new_run_required", "ledger_entry": entry,
        "run_config": file_record(run_config, "required_evidence")}
