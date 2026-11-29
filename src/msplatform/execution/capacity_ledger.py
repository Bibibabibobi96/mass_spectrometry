"""Normal calibrated capacity accounting; historical repair stays in outer tools."""
from __future__ import annotations
import json
import math
import os
import re
from datetime import date
from pathlib import Path
from typing import Any, Iterable
from msplatform.execution import capacity_protection as protection
from msplatform.execution.recorded_file_removal import write_json_atomic

CAPACITY_LEDGER_RELATIVE_PATH = Path("platform") / "capacity_ledger.json"
PA_CACHE_RELATIVE_PREFIX = "platform/simion/pa_family_cache/"
LEGACY_PA_CACHE_RELATIVE_PREFIX = "common/simion/pa_family_cache/"
PA_CACHE_RELATIVE_PREFIXES = (PA_CACHE_RELATIVE_PREFIX, LEGACY_PA_CACHE_RELATIVE_PREFIX)


LEDGER_CLASSES = {"light_evidence", "published_cache", "rebuildable_payload"}


LEDGER_STATUSES = {"writing", "ready", "retirement_pending", "retired"}


EXTERNAL_SCOPE_ROLES = {
    "repository_scratch", "repository_generated", "repository_workspace_scratch",
}


SHA256 = re.compile(r"[0-9A-Fa-f]{64}")


LEGACY_LIFECYCLE_FIELDS = {
    "owner", "retention_reason", "review_deadline", "retirement_route",
}


RECOVERY_FIELDS = {"recovery_reason", "recovery_task", "recovery_evidence_paths"}


BASE_OBJECT_FIELDS = {"path", "class", "bytes", "status"}


OPTIONAL_OBJECT_FIELDS = {
    "pin", "identity", "pin_reason", "last_used_epoch", "retired_at_utc",
    "retirement_error", "consumers", "disposition", "manager", *LEGACY_LIFECYCLE_FIELDS,
    *RECOVERY_FIELDS,
}


V2_RECOVERY_FIELDS = {"owner", "recovery_reason", "review_deadline"}


V2_OPTIONAL_OBJECT_FIELDS = {
    "pin", "identity", "pin_reason", "last_used_epoch", "retired_at_utc",
    "retirement_error", "consumers", "disposition", "manager", *V2_RECOVERY_FIELDS,
    "recovery_task", "recovery_evidence_paths",
}


PA_CACHE_MANAGER = "common.simion.pa_family_cache"


def resolve_ledger_path(root: Path, path: Path | None = None) -> Path:
    """Return the configured ledger path without creating it."""

    return (path or (root / CAPACITY_LEDGER_RELATIVE_PATH)).absolute()


def capacity_object_path(root: Path, value: Path | str) -> tuple[Path, str]:
    """Resolve one object path and reject symlink/junction escapes."""

    root = root.resolve(strict=False)
    target = Path(value)
    target = (target if target.is_absolute() else root / target).resolve(strict=False)
    try:
        relative = target.relative_to(root)
    except ValueError as exc:
        raise ValueError("ledger object must remain below artifact root") from exc
    if not relative.parts:
        raise ValueError("ledger object cannot be the artifact root")
    return target, relative.as_posix()


def _ledger_relative_path(value: object) -> str | None:
    """Validate one already-recorded relative path without touching payloads.

    External paths still pass through :func:`capacity_object_path` when they
    enter the ledger or are acted upon.  Loading the trusted ledger must not
    resolve every recorded payload through the filesystem on each startup.
    """

    if not isinstance(value, str) or not value:
        return None
    candidate = Path(value)
    if candidate.is_absolute() or candidate.drive or not candidate.parts:
        return None
    if any(part in {"", ".", ".."} for part in candidate.parts):
        return None
    canonical = candidate.as_posix()
    return canonical if canonical == value else None


def _valid_disposition(value: object, *, expected_bytes: int) -> bool:
    if not isinstance(value, dict) or set(value) not in ({
        "id", "generation", "manifest_sha256", "files",
    }, {
        "id", "generation", "manifest_path", "files",
    }):
        return False
    if any(
        not isinstance(value.get(key), str) or SHA256.fullmatch(value[key]) is None
        for key in ("id", "generation")
    ) or not isinstance(value.get("files"), list) or not value["files"]:
        return False
    legacy_hash_inventory = "manifest_sha256" in value
    if legacy_hash_inventory:
        if not isinstance(value["manifest_sha256"], str) or SHA256.fullmatch(value["manifest_sha256"]) is None:
            return False
    elif _ledger_relative_path(value.get("manifest_path")) is None:
        return False
    seen: set[str] = set()
    total = 0
    for record in value["files"]:
        required = {"path", "bytes", "sha256"} if legacy_hash_inventory else {"path", "bytes"}
        if not isinstance(record, dict) or set(record) != required:
            return False
        path = _ledger_relative_path(record.get("path"))
        size = record.get("bytes")
        if (
            path is None or path in seen or isinstance(size, bool)
            or not isinstance(size, int) or size < 0
        ):
            return False
        if legacy_hash_inventory and (
            not isinstance(record.get("sha256"), str)
            or SHA256.fullmatch(record["sha256"]) is None
        ):
            return False
        seen.add(path)
        total += size
    return total == expected_bytes


def _valid_range_owner(item: dict[str, Any]) -> bool:
    """Validate the one owner carried by a resident managed range."""

    if item["status"] == "retired":
        return "owner" not in item or (
            isinstance(item["owner"], str) and bool(item["owner"].strip())
        )
    return isinstance(item.get("owner"), str) and bool(item["owner"].strip())


def load_capacity_ledger(root: Path, path: Path | None = None) -> dict[str, Any] | None:
    """Load a calibrated complete ledger without scanning artifact payloads."""

    root = root.resolve(strict=False)
    try:
        document = json.loads(resolve_ledger_path(root, path).read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None
    return document if _is_valid_capacity_ledger(root, document) else None


def _is_valid_capacity_ledger(root: Path, document: object) -> bool:
    """Validate the complete ledger schema and its resident-byte invariant."""

    if not isinstance(document, dict) or document.get("schema_version") not in {2, 3}:
        return False
    is_v3 = document["schema_version"] == 3
    if set(document) != {
        "schema_version", "role", "status", "complete", "artifact_root",
        "resident_bytes", "objects", "external_scopes",
    }:
        return False
    if document.get("role") != "artifact_capacity_ledger":
        return False
    if document.get("status") != "calibrated" or document.get("complete") is not True:
        return False
    try:
        document_root = Path(str(document.get("artifact_root", ""))).resolve(strict=False)
    except (OSError, RuntimeError):
        return False
    if document_root != root:
        return False
    resident = document.get("resident_bytes")
    if isinstance(resident, bool) or not isinstance(resident, int) or resident < 0:
        return False
    objects = document.get("objects", [])
    external_scopes = document.get("external_scopes", [])
    if not isinstance(objects, list) or not isinstance(external_scopes, list):
        return False
    external_bytes = 0
    external_roles: set[str] = set()
    external_paths: set[str] = set()
    for item in external_scopes:
        if not isinstance(item, dict) or set(item) != {"role", "path", "bytes"}:
            return False
        role, path, size = item.get("role"), item.get("path"), item.get("bytes")
        if role not in EXTERNAL_SCOPE_ROLES or not isinstance(path, str) or not path:
            return False
        candidate = Path(path)
        if not candidate.is_absolute() or candidate.resolve(strict=False) != candidate:
            return False
        key = str(candidate).casefold() if os.name == "nt" else str(candidate)
        if role in external_roles or key in external_paths:
            return False
        if isinstance(size, bool) or not isinstance(size, int) or size < 0:
            return False
        external_roles.add(role)
        external_paths.add(key)
        external_bytes += size
    if external_scopes and not external_roles.issubset(EXTERNAL_SCOPE_ROLES):
        return False
    seen_paths: set[str] = set()
    governed_paths: list[str] = []
    governed_bytes = 0
    for item in objects:
        if not isinstance(item, dict) or not isinstance(item.get("path"), str):
            return False
        allowed_object_fields = OPTIONAL_OBJECT_FIELDS if is_v3 else V2_OPTIONAL_OBJECT_FIELDS
        if not BASE_OBJECT_FIELDS.issubset(item) or set(item) - (
            BASE_OBJECT_FIELDS | allowed_object_fields
        ):
            return False
        if item.get("class") not in LEDGER_CLASSES:
            return False
        if item.get("status") not in LEDGER_STATUSES or not isinstance(item.get("pin", False), bool):
            return False
        if is_v3:
            if not _valid_range_owner(item):
                return False
            recovery_present = RECOVERY_FIELDS.intersection(item)
        else:
            recovery_present = V2_RECOVERY_FIELDS.intersection(item)
        if item["status"] == "writing":
            required_recovery_fields = {"recovery_reason"} if is_v3 else V2_RECOVERY_FIELDS
            if not required_recovery_fields.issubset(recovery_present):
                return False
            writing_text_fields = (
                ("recovery_reason",) if is_v3
                else ("owner", "recovery_reason", "review_deadline")
            )
            if any(not isinstance(item[field], str) or not item[field].strip() for field in writing_text_fields):
                return False
            if "recovery_task" in item and (
                not isinstance(item["recovery_task"], str) or not item["recovery_task"].strip()
            ):
                return False
            if is_v3:
                try:
                    date.fromisoformat(str(item.get("review_deadline", "")))
                except ValueError:
                    return False
            if not is_v3:
                try:
                    date.fromisoformat(item["review_deadline"])
                except ValueError:
                    return False
            consumers = item.get("consumers", [])
            if not isinstance(consumers, list) or any(
                not isinstance(value, str) or not value for value in consumers
            ):
                return False
            canonical_consumers = [_ledger_relative_path(value) for value in consumers]
            if any(value is None for value in canonical_consumers):
                return False
            if consumers != sorted(set(canonical_consumers)):
                return False
            evidence_paths = item.get("recovery_evidence_paths", [])
            if not isinstance(evidence_paths, list) or any(
                not isinstance(value, str) or not value for value in evidence_paths
            ):
                return False
            canonical_evidence = [_ledger_relative_path(value) for value in evidence_paths]
            if any(value is None for value in canonical_evidence):
                return False
            if evidence_paths != sorted(set(canonical_evidence)):
                return False
        elif recovery_present or "consumers" in item or "recovery_task" in item or "recovery_evidence_paths" in item:
            return False
        canonical = _ledger_relative_path(item["path"])
        if canonical is None:
            return False
        identity = canonical.casefold() if os.name == "nt" else canonical
        if identity in seen_paths:
            return False
        seen_paths.add(identity)
        value = item.get("bytes", 0)
        if isinstance(value, bool) or not isinstance(value, int) or value < 0:
            return False
        pin = item.get("pin", False)
        if pin and (
            not isinstance(item.get("pin_reason"), str)
            or not item["pin_reason"].strip()
        ):
            return False
        if not pin and "pin_reason" in item:
            return False
        if item["class"] == "published_cache" and (
            not isinstance(item.get("identity"), str)
            or SHA256.fullmatch(item["identity"]) is None
        ):
            return False
        is_pa_family_range = item["path"].startswith(PA_CACHE_RELATIVE_PREFIXES)
        if is_v3 and is_pa_family_range and item["class"] == "published_cache" and item["status"] == "ready":
            if item.get("manager") != PA_CACHE_MANAGER:
                return False
        if item["class"] != "published_cache" and (
            "identity" in item or "last_used_epoch" in item or "manager" in item
        ):
            return False
        if "manager" in item and item["manager"] != PA_CACHE_MANAGER:
            return False
        disposition = item.get("disposition")
        if disposition is not None and (
            item["class"] != "rebuildable_payload"
            or item["status"] not in {"ready", "retirement_pending", "retired"}
            or not _valid_disposition(disposition, expected_bytes=value)
        ):
            return False
        if item["status"] != "retired" and "retired_at_utc" in item:
            return False
        if item["status"] != "retirement_pending" and "retirement_error" in item:
            return False
        last_used = item.get("last_used_epoch")
        if last_used is not None and (
            isinstance(last_used, bool)
            or not isinstance(last_used, (int, float))
            or not math.isfinite(last_used)
            or last_used < 0
        ):
            return False
        if item["status"] != "retired":
            governed_paths.append(identity)
            governed_bytes += value
    # Check each lexical ancestor against a set.  This is linear in the total
    # number of path components and avoids the former pairwise Path.parents
    # walk, which made a historical calibration quadratic in object count.
    governed_path_set = set(governed_paths)
    for governed_path in governed_paths:
        parts = governed_path.split("/")
        if any("/".join(parts[:index]) in governed_path_set for index in range(1, len(parts))):
            return False
    if governed_bytes + external_bytes != resident:
        return False
    return True


def initialize_capacity_ledger(
    root: Path, *, objects: Iterable[dict[str, Any]],
    external_scopes: Iterable[dict[str, Any]] | None = None,
    path: Path | None = None, overwrite: bool = False,
) -> dict[str, Any]:
    """Explicitly publish a calibrated complete baseline from backfill output.

    ``objects`` must already be the complete, reviewed inventory.  This API
    validates and publishes it but deliberately performs no discovery.
    """

    root = root.resolve(strict=False)
    destination = resolve_ledger_path(root, path)
    normalized: list[dict[str, Any]] = []
    for source in objects:
        if not isinstance(source, dict):
            raise ValueError("capacity ledger objects must be mappings")
        _, relative = capacity_object_path(root, str(source.get("path", "")))
        # A calibrated record denotes a whole managed range.  Historical
        # callers may still supply the former duplicated duty fields; omit
        # them on publication so the ledger stays the small accounting view.
        entry = {
            key: value for key, value in source.items()
            if key not in {"retention_reason", "retirement_route"}
        }
        if entry.get("status") != "writing":
            entry.pop("review_deadline", None)
        entry["path"] = relative
        normalized.append(entry)
    document = {
        "schema_version": 3,
        "role": "artifact_capacity_ledger",
        "status": "calibrated",
        "complete": True,
        "artifact_root": str(root),
        "resident_bytes": (
            sum(int(item.get("bytes", 0)) for item in normalized if item.get("status") != "retired")
            + sum(int(item.get("bytes", 0)) for item in (external_scopes or ()))
        ),
        "objects": normalized,
        "external_scopes": list(external_scopes or ()),
    }
    if not _is_valid_capacity_ledger(root, document):
        raise ValueError("explicit capacity ledger baseline is invalid")
    with protection.capacity_decision_lock(root):
        if destination.exists() and not overwrite:
            raise FileExistsError(f"capacity ledger already exists: {destination}")
        write_json_atomic(destination, document)
        validated = load_capacity_ledger(root, destination)
        if validated is None:
            raise RuntimeError("capacity ledger publication could not be read back")
    return validated


def pending_disposal_targets(root: Path, path: Path | None = None) -> set[Path]:
    """Return exact targets whose validated ledger state is retirement-pending."""

    root = root.resolve(strict=False)
    ledger = load_capacity_ledger(root, path)
    if ledger is None:
        raise ValueError("capacity ledger is missing or invalid; pending state is unknown")
    return {
        (root / Path(item["path"])).resolve(strict=False)
        for item in ledger["objects"]
        if item.get("status") == "retirement_pending"
        or (item.get("status") != "retired" and "disposition" in item)
    }


def _assert_unleased(root: Path, target: Path) -> None:
    leases = protection._load_capacity_protection_leases_unlocked(root)
    if (
        protection.path_is_protected(target, leases["protected_paths"])
        or target.name.lower() in leases["protected_cache_keys"]
    ):
        raise ValueError(f"ledger object has an active capacity protection lease: {target}")


def _assert_abandoned_pa_transaction_allowed(
    root: Path, target: Path, relative: str, owner: str, cache_key: str,
    ledger: dict[str, Any], *, allow_transaction_container: bool = False,
) -> dict[str, Any]:
    by_path = {item["path"]: item for item in ledger["objects"]}
    entry = by_path.get(relative)
    is_transaction_container = False
    if entry is None and allow_transaction_container:
        for prefix in PA_CACHE_RELATIVE_PREFIXES:
            container = f"{prefix}.transactions"
            candidate = by_path.get(container)
            if (relative.startswith(container + "/") and candidate is not None
                    and candidate.get("owner") == PA_CACHE_MANAGER):
                entry = candidate
                is_transaction_container = True
                break
    if (entry is None or entry.get("pin", False) or "pin_reason" in entry
            or not ((entry.get("status") == "writing"
                     and entry.get("class") == "rebuildable_payload"
                     and (entry.get("owner") == owner or is_transaction_container))
                    or (entry.get("status") == "ready" and entry.get("class") == "light_evidence"))):
        raise ValueError("abandonment requires the unpinned writing stage owner")
    _assert_unleased(root, target)
    leases = protection._load_capacity_protection_leases_unlocked(root)
    if cache_key.lower() in leases["protected_cache_keys"]:
        raise ValueError("abandonment cache key has an active protection lease")
    for consumer in entry.get("consumers", []):
        _assert_unleased(root, root / consumer)
        other = by_path.get(consumer)
        if other is not None and other["status"] != "retired":
            raise ValueError("abandonment has a resident consumer")
    for other in ledger["objects"]:
        if other is entry or other["status"] == "retired":
            continue
        if protection.path_is_protected(target, {root / value for value in other.get("consumers", [])}):
            raise ValueError("abandonment is referenced by another writing owner")
    return entry


def assert_abandoned_pa_transaction_allowed(
    root: Path, *, path: Path, owner: str, cache_key: str,
) -> dict[str, Any]:
    """Check the existing PA-owner retirement protections without mutation."""
    root = root.resolve()
    target, relative = capacity_object_path(root, path)
    with protection.capacity_decision_lock(root):
        ledger = load_capacity_ledger(root)
        if ledger is None:
            raise ValueError("capacity ledger is missing or invalid")
        return dict(_assert_abandoned_pa_transaction_allowed(
            root, target, relative, owner, cache_key, ledger, allow_transaction_container=True,
        ))
