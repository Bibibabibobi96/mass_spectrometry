"""Construct fixed version-1 historical capacity-protection leases for tests."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Iterable

from msplatform.execution.capacity_protection import PROTECTION_LEASE_DIRECTORY
from msplatform.execution.recorded_file_removal import write_json_atomic


def _relative_path(root: Path, value: Path) -> str:
    candidate = value if value.is_absolute() else root / value
    return candidate.resolve(strict=False).relative_to(root).as_posix()


def write_lease(
    artifact_root: Path, *, lease_id: str, owner: str,
    protected_cache_keys: Iterable[str] = (), protected_paths: Iterable[Path] = (),
    created_at_utc: str = "2026-01-01T00:00:00Z",
    expires_at_utc: str = "2027-01-01T00:00:00Z",
    closure_deadline_at_utc: str | None = "2027-01-01T00:00:00Z",
    committed_new_bytes: int | None = 0,
) -> dict[str, Any]:
    """Write one fixed historical lease without production admission or renewal."""
    root = artifact_root.resolve(strict=True)
    document: dict[str, Any] = {
        "schema_version": 1,
        "role": "artifact_capacity_protection_lease",
        "lease_id": lease_id,
        "owner": owner,
        "created_at_utc": created_at_utc,
        "expires_at_utc": expires_at_utc,
        "protected_cache_keys": sorted({key.lower() for key in protected_cache_keys}),
        "protected_paths": sorted({_relative_path(root, Path(path)) for path in protected_paths}),
    }
    if closure_deadline_at_utc is not None:
        document["closure_deadline_at_utc"] = closure_deadline_at_utc
    if committed_new_bytes is not None:
        document["committed_new_bytes"] = committed_new_bytes
    path = root / PROTECTION_LEASE_DIRECTORY / f"{lease_id}.json"
    write_json_atomic(path, document)
    return {**document, "path": str(path)}


def remove_lease(artifact_root: Path, *, lease_id: str) -> dict[str, Any]:
    """Remove one fixture lease and return its historical deletion receipt shape."""
    root = artifact_root.resolve(strict=True)
    path = root / PROTECTION_LEASE_DIRECTORY / f"{lease_id}.json"
    try:
        path.unlink()
        deleted = True
    except FileNotFoundError:
        deleted = False
    return {
        "schema_version": 1,
        "role": "artifact_capacity_protection_lease_deletion",
        "lease_id": lease_id,
        "path": str(path),
        "deleted": deleted,
    }
