"""Read historical TTL source protection and provide the capacity decision lock."""
from __future__ import annotations
import json
import re
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable
from msplatform.execution.file_lock import process_file_lock

CACHE_KEY = re.compile(r"\b[a-f0-9]{64}\b", re.IGNORECASE)


LEASE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,127}")


PROTECTION_LEASE_DIRECTORY = Path("platform") / "capacity_protection_leases"


CAPACITY_DECISION_LOCK_NAME = ".capacity_decision.lock"


class CapacityProtectionLeaseError(RuntimeError):
    """A protection lease is unreadable or cannot be trusted safely."""

    def __init__(self, path: Path, reason: str) -> None:
        self.audit = {
            "schema_version": 1,
            "role": "artifact_capacity_protection_lease_audit",
            "status": "invalid",
            "path": str(path),
            "reason": reason,
        }
        super().__init__(f"invalid artifact-capacity protection lease {path}: {reason}")


@contextmanager
def capacity_decision_lock(root: Path, *, timeout_seconds: float = 30.0):
    """Serialize capacity decisions and historical lease snapshot reads."""
    root = root.absolute()
    if not root.is_dir():
        raise ValueError("artifact root must exist")
    with process_file_lock(root / PROTECTION_LEASE_DIRECTORY / CAPACITY_DECISION_LOCK_NAME,
                           timeout_seconds=timeout_seconds):
        yield


def parse_utc_timestamp(value: object) -> tuple[float, str] | None:
    """Parse a manifest UTC time without accepting an ambiguous local time."""

    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        return None
    normalized = parsed.astimezone(timezone.utc)
    return normalized.timestamp(), normalized.isoformat().replace("+00:00", "Z")


def _lease_closure_deadline(
    document: dict[str, Any], *, created: tuple[float, str], expiry: tuple[float, str],
) -> tuple[float, str]:
    """Return the finite closure deadline, preserving pre-deadline leases.

    Leases written before this lifecycle field existed retain their recorded
    expiry as their immutable closure deadline.  They remain usable until that
    expiry but cannot be renewed into an unbounded resident.
    """

    if "closure_deadline_at_utc" not in document:
        return expiry
    deadline = parse_utc_timestamp(document.get("closure_deadline_at_utc"))
    if deadline is None or deadline[0] <= created[0] or deadline[0] < expiry[0]:
        raise ValueError("lease closure deadline must be after creation and at or after expiry")
    return deadline


def _validated_lease_id(value: object) -> str:
    if not isinstance(value, str) or LEASE_ID.fullmatch(value) is None:
        raise ValueError("lease_id must be a safe 1-128 character identifier")
    return value


def _relative_protected_path(root: Path, value: Path) -> str:
    root_resolved = root.resolve()
    candidate = value if value.is_absolute() else root_resolved / value
    candidate = candidate.resolve(strict=False)
    try:
        relative = candidate.relative_to(root_resolved)
    except ValueError as exc:
        raise ValueError("protected path must remain below the artifact root") from exc
    if not relative.parts:
        raise ValueError("the artifact root itself cannot be protected by a lease")
    return relative.as_posix()


def _validated_commitment(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise ValueError("committed_new_bytes must be a nonnegative integer")
    return value


def _empty_capacity_protection_view() -> dict[str, Any]:
    return {
        "protected_cache_keys": set(),
        "protected_paths": set(),
        "audit": [],
        "committed_new_bytes": 0,
        "legacy_unknown_commitment_count": 0,
    }


def load_capacity_protection_leases(
    root: Path, *, now: datetime | None = None,
) -> dict[str, Any]:
    """Read one lock-serialized lease view; absent roots remain an empty view."""
    if not (root / PROTECTION_LEASE_DIRECTORY).exists():
        return _empty_capacity_protection_view()
    with capacity_decision_lock(root):
        return _load_capacity_protection_leases_unlocked(root, now=now)


def _load_capacity_protection_leases_unlocked(
    root: Path, *, now: datetime | None = None, lease_directory: Path | None = None,
) -> dict[str, Any]:
    """Load and union active leases, failing closed on an ambiguous document."""

    lease_root = lease_directory or root / PROTECTION_LEASE_DIRECTORY
    result = _empty_capacity_protection_view()
    if not lease_root.exists():
        return result
    if not lease_root.is_dir() or lease_root.is_symlink():
        raise CapacityProtectionLeaseError(lease_root, "lease root is not a real directory")
    observed = (now or datetime.now(timezone.utc)).astimezone(timezone.utc).timestamp()
    for path in sorted(lease_root.iterdir(), key=lambda item: item.name):
        if path.name == CAPACITY_DECISION_LOCK_NAME and path.is_file():
            continue
        if not path.is_file() or path.is_symlink() or path.suffix != ".json":
            raise CapacityProtectionLeaseError(path, "lease directory contains a non-JSON file")
        try:
            document = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
            raise CapacityProtectionLeaseError(path, f"lease JSON is unreadable: {exc}") from exc
        if not isinstance(document, dict):
            raise CapacityProtectionLeaseError(path, "lease JSON must be an object")
        expiry = parse_utc_timestamp(document.get("expires_at_utc"))
        if expiry is None:
            raise CapacityProtectionLeaseError(path, "expires_at_utc must be timezone-aware")
        audit = {
            "path": str(path),
            "lease_id": document.get("lease_id", path.stem),
            "owner": document.get("owner"),
            "expires_at_utc": expiry[1],
        }
        if expiry[0] <= observed:
            result["audit"].append({**audit, "status": "expired_ignored"})
            continue
        required_fields = {
            "schema_version", "role", "lease_id", "owner", "created_at_utc",
            "expires_at_utc", "protected_cache_keys", "protected_paths",
        }
        try:
            lease_id = _validated_lease_id(document.get("lease_id"))
        except ValueError as exc:
            raise CapacityProtectionLeaseError(path, str(exc)) from exc
        created = parse_utc_timestamp(document.get("created_at_utc"))
        keys = document.get("protected_cache_keys")
        paths = document.get("protected_paths")
        malformed = (
            not required_fields.issubset(document)
            or set(document) - (
                required_fields | {"committed_new_bytes", "closure_deadline_at_utc"}
            )
            or document.get("schema_version") != 1
            or document.get("role") != "artifact_capacity_protection_lease"
            or path.name != f"{lease_id}.json"
            or not isinstance(document.get("owner"), str)
            or not document["owner"].strip()
            or created is None
            or created[0] >= expiry[0]
            or not isinstance(keys, list)
            or not isinstance(paths, list)
            or any(not isinstance(key, str) or CACHE_KEY.fullmatch(key) is None for key in keys or ())
            or any(not isinstance(item, str) or not item for item in paths or ())
            or (not keys and not paths)
        )
        if malformed:
            raise CapacityProtectionLeaseError(path, "active lease fields differ from schema version 1")
        try:
            closure_deadline = _lease_closure_deadline(
                document, created=created, expiry=expiry,
            )
        except ValueError as exc:
            raise CapacityProtectionLeaseError(path, str(exc)) from exc
        resolved_paths: set[Path] = set()
        try:
            for item in paths:
                if Path(item).is_absolute() or Path(item).as_posix() != item:
                    raise ValueError("protected paths must be canonical artifact-root-relative paths")
                relative = _relative_protected_path(root, Path(item))
                if relative != item:
                    raise ValueError("protected path is not canonical")
                # Preserve the artifact root's accepted spelling (including a
                # Windows 8.3 temporary path) after the resolved containment
                # check, so comparisons match candidates from the same root.
                resolved_paths.add((root / Path(item)).absolute())
        except ValueError as exc:
            raise CapacityProtectionLeaseError(path, str(exc)) from exc
        normalized_keys = {key.lower() for key in keys}
        legacy_commitment = "committed_new_bytes" not in document
        commitment = document.get("committed_new_bytes", 0)
        try:
            commitment = _validated_commitment(commitment)
        except ValueError as exc:
            raise CapacityProtectionLeaseError(path, str(exc)) from exc
        result["protected_cache_keys"].update(normalized_keys)
        result["protected_paths"].update(resolved_paths)
        result["committed_new_bytes"] += commitment
        result["legacy_unknown_commitment_count"] += int(legacy_commitment)
        result["audit"].append({
            **audit,
            "status": "active",
            "closure_deadline_at_utc": closure_deadline[1],
            "closure_deadline_status": (
                "legacy_expiry_is_closure_deadline"
                if "closure_deadline_at_utc" not in document
                else "declared"
            ),
            "protected_cache_key_count": len(normalized_keys),
            "protected_path_count": len(resolved_paths),
            "protected_cache_keys": sorted(normalized_keys),
            "protected_paths": sorted(str(item) for item in resolved_paths),
            "committed_new_bytes": commitment,
            "commitment_status": "legacy_unknown_treated_as_zero" if legacy_commitment else "declared",
        })
    return result


def path_is_protected(path: Path, protected_paths: Iterable[Path]) -> bool:
    """Compare resolved paths, including missing descendants, in either direction."""
    path = path.resolve(strict=False)
    return any(
        path == item or item in path.parents or path in item.parents
        for item in (value.resolve(strict=False) for value in protected_paths)
    )
