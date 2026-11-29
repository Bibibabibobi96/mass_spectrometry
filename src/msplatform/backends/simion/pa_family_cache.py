"""Content-addressed, device-neutral cache for complete SIMION PA families.

The cache deliberately knows no electrode IDs, geometry coordinates, or PA file
suffix conventions.  A caller supplies the complete direct-file family it has
built and a full numerical identity.  A cache entry is usable only when both
the identity and every recorded byte are intact.
"""
from __future__ import annotations

from msplatform.execution.file_lock import acquire_exclusive_byte_lock, release_exclusive_byte_lock

import argparse
import hashlib
from contextlib import contextmanager
import copy
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from enum import Enum
from functools import partial
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import time
from typing import Any, Mapping, Sequence
from uuid import uuid4

from msplatform.execution import capacity_ledger, capacity_protection
from msplatform.io.file_identity import canonical_json_sha256, file_sha256
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.execution.cache_generation import (
    PAYLOAD_VERIFICATION_RETRY_DELAY_S,
    _flush_writable_source,
    _remove_tree_writable,
    materialize_direct_inventory, inventory_named_files, copy_verified_file,
    snapshot_immutable_file, stable_inventory_direct_files,
    validate_direct_inventory, verify_immutable_payload_record,
)
from msplatform.execution.immutable_pa_parity import (
    ALGORITHM as PARITY_ALGORITHM,
    MANIFEST_FILENAME as PARITY_MANIFEST_NAME,
    create_xor_parity_bundle,
    verify_and_recover_xor_parity,
)
from msplatform.backends.simion.standalone_pa_response_set import (
    ResponseExport, _normalize_exports, write_standalone_pa_response_set,
)


SCHEMA_VERSION = 2
LEGACY_SCHEMA_VERSION = 1
ROLE = "simion_pa_family_cache"
MANIFEST_NAME = "cache_manifest.json"
POINTER_NAME = "current_generation.json"
STAGING_DIRECTORY = ".staging"
TRANSACTION_DIRECTORY = ".transactions"
TRANSACTION_NAME = "transaction.json"
LOCK_DIRECTORY = ".locks"
RECOVERY_DIRECTORY = "recovery"
PUBLICATION_ERROR_NAME = "publication_error.json"
TRANSACTION_ROLE = "simion_pa_family_cache_transaction"
VERIFICATION_EVIDENCE_ROLE = "simion_pa_family_verification"
TRANSACTION_STATES = {"building", "prepared", "published", "retired"}
from .pa_identity import (
    CACHE_KEY_FIELDS as CACHE_KEY_FIELDS, WORKING_FIELD_CACHE_KEY_FIELDS as WORKING_FIELD_CACHE_KEY_FIELDS,
    NON_RF_WORKING_FIELD_CACHE_KEY_FIELDS as NON_RF_WORKING_FIELD_CACHE_KEY_FIELDS,
    PAFamilyCacheError, _canonical_identity, canonical_pa_family_cache_key,
)
SHA256 = re.compile(r"^[0-9A-F]{64}$")
REDUNDANCY_CREATION_MAX_ATTEMPTS = 3
NO_REDUNDANCY_ALGORITHM = "none_reconstructible"


class CacheDisposition(str, Enum):
    """Outcome of probing or publishing a content-addressed PA family."""

    HIT = "hit"
    MISS = "miss"
    CORRUPT = "corrupt"
    PUBLISHED = "published"


@dataclass(frozen=True)
class CacheProbe:
    disposition: CacheDisposition
    cache_key: str
    generation_directory: Path | None = None
    detail: str | None = None


@dataclass(frozen=True)
class TransactionAdvance:
    cache_key: str
    status: str
    action_required: str
    transaction_directory: Path
    build_directory: Path
    scratch_directory: Path
    inventory_sha256: str | None = None
    generation_sha256: str | None = None
    generation_directory: Path | None = None
    missing_files: tuple[str, ...] = ()
    publication_metadata_correction_receipt: Path | None = None


@dataclass(frozen=True)
class MaterializedFamily:
    destination_directory: Path
    files: tuple[dict[str, Any], ...]
    source_generation_directory: Path
    predecessor_generation_directory: Path | None = None
    repair_receipt_path: Path | None = None


@dataclass(frozen=True)
class CacheRepair:
    cache_key: str
    generation_sha256: str
    repaired_member: str
    generation_directory: Path
    predecessor_directory: Path
    receipt_path: Path
    current_pointer_advanced: bool


@dataclass(frozen=True)
class ValidatedFamilySubset:
    manifest: dict[str, Any]
    generation_directory: Path
    predecessor_generation_directory: Path | None = None
    repair_receipt_path: Path | None = None


def _set_file_read_only(path: Path) -> None:
    """Seal one published cache payload against solver-side family writes."""
    path.chmod(path.stat().st_mode & ~(stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH))


def _set_file_writable(path: Path) -> None:
    """Make one private materialization writable without changing its bytes."""
    path.chmod(path.stat().st_mode | stat.S_IWUSR)


def _verify_payload_record(root: Path, record: Mapping[str, Any]) -> None:
    """Preserve the PA-family error contract around shared byte verification."""
    try:
        verify_immutable_payload_record(root, record)
    except ValueError as exc:
        raise PAFamilyCacheError(str(exc)) from exc


def _seal_generation_files(directory: Path, manifest: Mapping[str, Any]) -> None:
    for record in manifest["files"]:
        _set_file_read_only(directory / record["name"])
    _set_file_read_only(directory / MANIFEST_NAME)


def _safe_name(value: str) -> str:
    if not isinstance(value, str) or not value or Path(value).name != value:
        raise PAFamilyCacheError(f"PA family filename must be one direct filename: {value!r}")
    if value in {MANIFEST_NAME, POINTER_NAME}:
        raise PAFamilyCacheError(f"PA family filename is reserved: {value}")
    return value


def _family_names(filenames: Sequence[str]) -> tuple[str, ...]:
    if isinstance(filenames, (str, bytes)) or not isinstance(filenames, Sequence):
        raise PAFamilyCacheError("PA family filenames must be a non-empty sequence")
    names = tuple(sorted(_safe_name(name) for name in filenames))
    if not names or len(set(names)) != len(names):
        raise PAFamilyCacheError("PA family filenames must be non-empty and unique")
    return names


def pa_family_inventory(directory: str | Path, filenames: Sequence[str]) -> list[dict[str, Any]]:
    """Return sorted direct-file records (name, bytes, SHA-256) for one family."""

    root = Path(directory)
    names = _family_names(filenames)
    try:
        return inventory_named_files(root, names)
    except ValueError as exc:
        raise PAFamilyCacheError(str(exc)) from exc


def _actual_payload_names(directory: Path) -> set[str]:
    if not directory.is_dir():
        raise PAFamilyCacheError(f"PA family directory is missing: {directory}")
    unexpected_nodes = [item.name for item in directory.iterdir() if not item.is_file()]
    if unexpected_nodes:
        raise PAFamilyCacheError(f"PA family directory contains non-files: {sorted(unexpected_nodes)}")
    return {item.name for item in directory.iterdir() if item.name != MANIFEST_NAME}


def _validate_sealed_generation_metadata(
    generation_directory: str | Path,
    *,
    expected_cache_key: str | None = None,
    expected_filenames: Sequence[str] | None = None,
) -> dict[str, Any]:
    """Validate sealed generation structure without rereading payload bytes.

    Publication already stabilized every payload and generated parity from the
    same records.  A normal current-generation hit only needs to inspect the
    sealed manifest, exact names/sizes, read-only state and parity structure;
    the explicit ``validate_pa_family_cache_generation`` path remains the
    full-byte audit used after an anomaly or for a pinned integrity check.
    """

    root = Path(generation_directory)
    manifest_path = root / MANIFEST_NAME
    if not root.is_dir() or root.is_symlink() or not manifest_path.is_file():
        raise PAFamilyCacheError(f"PA cache generation metadata is missing: {root}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PAFamilyCacheError(f"PA cache manifest is unreadable: {manifest_path}") from exc
    schema_version = manifest.get("schema_version") if isinstance(manifest, dict) else None
    required = {"schema_version", "role", "cache_key", "identity", "generation_sha256", "files"}
    if schema_version == SCHEMA_VERSION:
        required.update(("redundancy", "predecessor_generation_sha256"))
    if not isinstance(manifest, dict) or set(manifest) != required:
        raise PAFamilyCacheError("PA cache manifest fields differ")
    if schema_version not in {LEGACY_SCHEMA_VERSION, SCHEMA_VERSION} or manifest["role"] != ROLE:
        raise PAFamilyCacheError("PA cache manifest identity differs")
    identity = _canonical_identity(manifest["identity"])
    cache_key = manifest["cache_key"]
    if not isinstance(cache_key, str) or not SHA256.fullmatch(cache_key):
        raise PAFamilyCacheError("PA cache key is invalid")
    if canonical_pa_family_cache_key(identity) != cache_key:
        raise PAFamilyCacheError("PA cache key differs from identity")
    if expected_cache_key is not None and cache_key != expected_cache_key:
        raise PAFamilyCacheError("PA cache key differs from requested identity")
    if root.name != manifest["generation_sha256"] or not SHA256.fullmatch(root.name):
        raise PAFamilyCacheError("PA cache generation directory identity differs")
    records = manifest["files"]
    if not isinstance(records, list) or not records:
        raise PAFamilyCacheError("PA cache inventory is empty")
    records_by_name: dict[str, Mapping[str, Any]] = {}
    names: list[str] = []
    for record in records:
        if not isinstance(record, dict) or set(record) != {"name", "bytes", "sha256"}:
            raise PAFamilyCacheError("PA cache inventory record fields differ")
        name = _safe_name(record["name"])
        if (
            not isinstance(record["bytes"], int)
            or isinstance(record["bytes"], bool)
            or record["bytes"] < 0
            or not isinstance(record["sha256"], str)
            or not SHA256.fullmatch(record["sha256"])
        ):
            raise PAFamilyCacheError("PA cache inventory record identity is invalid")
        names.append(name)
        records_by_name[name] = record
    if names != sorted(names) or len(names) != len(set(names)):
        raise PAFamilyCacheError("PA cache inventory filenames are not sorted and unique")
    if _actual_payload_names(root) != set(names):
        raise PAFamilyCacheError("PA cache generation payload inventory differs")
    predecessor = manifest.get("predecessor_generation_sha256")
    if predecessor is not None and (
        not isinstance(predecessor, str) or not SHA256.fullmatch(predecessor)
    ):
        raise PAFamilyCacheError("PA cache predecessor generation is invalid")
    redundancy = manifest.get("redundancy") if schema_version == SCHEMA_VERSION else None
    if manifest["generation_sha256"] != _generation_sha256(
        cache_key, records, redundancy, predecessor
    ):
        raise PAFamilyCacheError("PA cache generation identity differs")
    if schema_version == SCHEMA_VERSION:
        if not isinstance(redundancy, dict) or set(redundancy) != {"algorithm", "groups"}:
            raise PAFamilyCacheError("PA cache redundancy metadata differs")
        if redundancy["algorithm"] == NO_REDUNDANCY_ALGORITHM:
            if redundancy["groups"] != []:
                raise PAFamilyCacheError("reconstructible PA cache must not declare recovery groups")
            recovery_root = root.parents[1] / RECOVERY_DIRECTORY / manifest["generation_sha256"]
            if recovery_root.exists():
                raise PAFamilyCacheError("reconstructible PA cache has an unexpected recovery bundle")
        elif redundancy["algorithm"] == PARITY_ALGORITHM:
            expected_groups = _redundancy_groups(records)
            groups = redundancy["groups"]
            compact_groups = [
                {
                    "bundle": group.get("bundle"),
                    "member_length_bytes": group.get("member_length_bytes"),
                    "members": group.get("members"),
                }
                for group in groups
                if isinstance(group, dict)
            ]
            if compact_groups != expected_groups or len(compact_groups) != len(groups):
                raise PAFamilyCacheError("PA cache redundancy groups differ from payload inventory")
            recovery_root = root.parents[1] / RECOVERY_DIRECTORY / manifest["generation_sha256"]
            for group in groups:
                if set(group) != {
                    "bundle", "member_length_bytes", "members", "manifest_sha256", "parity_sha256"
                }:
                    raise PAFamilyCacheError("PA cache redundancy group fields differ")
                if not SHA256.fullmatch(str(group["manifest_sha256"])) or not SHA256.fullmatch(
                    str(group["parity_sha256"])
                ):
                    raise PAFamilyCacheError("PA cache redundancy digest is invalid")
                bundle = recovery_root / str(group["bundle"])
                parity_manifest_path = bundle / PARITY_MANIFEST_NAME
                if (
                    not parity_manifest_path.is_file()
                    or parity_manifest_path.is_symlink()
                    or parity_manifest_path.stat().st_mode
                    & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
                ):
                    raise PAFamilyCacheError("PA cache redundancy manifest is missing")
                try:
                    parity_manifest = json.loads(
                        parity_manifest_path.read_text(encoding="utf-8-sig")
                    )
                except (OSError, json.JSONDecodeError) as exc:
                    raise PAFamilyCacheError("PA cache redundancy manifest is unreadable") from exc
                if file_sha256(parity_manifest_path) != group["manifest_sha256"]:
                    raise PAFamilyCacheError("PA cache redundancy manifest identity differs")
                if (
                    parity_manifest.get("algorithm") != PARITY_ALGORITHM
                    or parity_manifest.get("members") != [records_by_name[name] for name in group["members"]]
                ):
                    raise PAFamilyCacheError("PA cache redundancy members differ")
                parity = parity_manifest.get("parity")
                if not isinstance(parity, dict) or set(parity) != {"name", "bytes", "sha256"}:
                    raise PAFamilyCacheError("PA cache redundancy payload metadata differs")
                parity_path = bundle / str(parity["name"])
                if (
                    not parity_path.is_file()
                    or parity_path.is_symlink()
                    or parity_path.stat().st_size != group["member_length_bytes"]
                    or parity["bytes"] != group["member_length_bytes"]
                    or parity["sha256"] != group["parity_sha256"]
                    or not SHA256.fullmatch(str(parity["sha256"]))
                    or parity_path.stat().st_mode
                    & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH)
                ):
                    raise PAFamilyCacheError("PA cache redundancy payload metadata differs")
                bundle_entries = {item.name for item in bundle.iterdir()}
                if bundle_entries != {PARITY_MANIFEST_NAME, str(parity["name"])}:
                    raise PAFamilyCacheError("PA cache redundancy bundle inventory differs")
        else:
            raise PAFamilyCacheError("PA cache redundancy algorithm differs")
    selected = _family_names(expected_filenames) if expected_filenames is not None else tuple(names)
    missing = [name for name in selected if name not in records_by_name]
    if missing:
        raise PAFamilyCacheError(
            "PA cache subset is absent from the generation manifest: " + ", ".join(missing)
        )
    for name in names + [MANIFEST_NAME]:
        path = root / name
        if path.stat().st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH):
            raise PAFamilyCacheError(f"PA cache generation is not sealed read-only: {name}")
        if name != MANIFEST_NAME and path.stat().st_size != records_by_name[name]["bytes"]:
            raise PAFamilyCacheError(f"PA cache payload length differs: {name}")
    return manifest


def _generation_sha256(
    cache_key: str,
    records: Sequence[Mapping[str, Any]],
    redundancy: Mapping[str, Any] | None = None,
    predecessor_generation_sha256: str | None = None,
) -> str:
    if redundancy is None:
        return canonical_json_sha256({"cache_key": cache_key, "files": list(records)})
    return canonical_json_sha256(
        {
            "schema_version": SCHEMA_VERSION,
            "cache_key": cache_key,
            "files": list(records),
            "redundancy": dict(redundancy),
            "predecessor_generation_sha256": predecessor_generation_sha256,
        }
    )


def _manifest(
    cache_key: str,
    identity: Mapping[str, Any],
    records: list[dict[str, Any]],
    redundancy: Mapping[str, Any] | None = None,
    predecessor_generation_sha256: str | None = None,
) -> dict[str, Any]:
    document: dict[str, Any] = {
        "schema_version": SCHEMA_VERSION if redundancy is not None else LEGACY_SCHEMA_VERSION,
        "role": ROLE,
        "cache_key": cache_key,
        "identity": _canonical_identity(identity),
        "generation_sha256": _generation_sha256(
            cache_key, records, redundancy, predecessor_generation_sha256
        ),
        "files": records,
    }
    if redundancy is not None:
        document["redundancy"] = dict(redundancy)
        document["predecessor_generation_sha256"] = predecessor_generation_sha256
    return document


def _redundancy_groups(records: Sequence[Mapping[str, Any]]) -> list[dict[str, Any]]:
    """Group every large immutable payload into one recoverable XOR set per size."""

    by_size: dict[int, list[str]] = {}
    for record in records:
        size = int(record["bytes"])
        by_size.setdefault(size, []).append(str(record["name"]))
    return [
        {
            "bundle": canonical_json_sha256(
                {"algorithm": PARITY_ALGORITHM, "bytes": size, "members": sorted(names)}
            )[:24],
            "member_length_bytes": size,
            "members": sorted(names),
        }
        for size, names in sorted(by_size.items())
    ]


def _create_redundancy(
    generation_stage: Path,
    recovery_stage: Path,
    records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    records_by_name = {str(record["name"]): dict(record) for record in records}
    groups: list[dict[str, Any]] = []
    for plan in _redundancy_groups(records):
        bundle = recovery_stage / str(plan["bundle"])
        expected_members = [records_by_name[name] for name in plan["members"]]
        parity_manifest: dict[str, Any] | None = None
        observed_members: list[object] = []
        for attempt in range(1, REDUNDANCY_CREATION_MAX_ATTEMPTS + 1):
            if bundle.exists():
                _remove_tree_writable(bundle)
            candidate = create_xor_parity_bundle(
                generation_stage, list(plan["members"]), bundle
            )
            observed_members.append(candidate["members"])
            if candidate["members"] == expected_members:
                parity_manifest = candidate
                break
            if attempt < REDUNDANCY_CREATION_MAX_ATTEMPTS:
                time.sleep(PAYLOAD_VERIFICATION_RETRY_DELAY_S)
        if parity_manifest is None:
            if bundle.exists():
                _remove_tree_writable(bundle)
            raise PAFamilyCacheError(
                "PA redundancy read differs from the just-published payload identity "
                f"after {REDUNDANCY_CREATION_MAX_ATTEMPTS} attempts: "
                f"members={plan['members']} observations={observed_members}"
            )
        groups.append(
            {
                **plan,
                "manifest_sha256": file_sha256(bundle / PARITY_MANIFEST_NAME),
                "parity_sha256": parity_manifest["parity"]["sha256"],
            }
        )
    return {"algorithm": PARITY_ALGORITHM, "groups": groups}


def _validate_redundancy_metadata(
    root: Path, manifest: Mapping[str, Any], *, verify_payload: bool = True
) -> None:
    redundancy = manifest.get("redundancy")
    if not isinstance(redundancy, dict) or set(redundancy) != {"algorithm", "groups"}:
        raise PAFamilyCacheError("PA cache redundancy metadata differs")
    if redundancy["algorithm"] == NO_REDUNDANCY_ALGORITHM:
        if redundancy["groups"] != []:
            raise PAFamilyCacheError("reconstructible PA cache must not declare recovery groups")
        recovery_root = root.parents[1] / RECOVERY_DIRECTORY / manifest["generation_sha256"]
        if recovery_root.exists():
            raise PAFamilyCacheError("reconstructible PA cache has an unexpected recovery bundle")
        return
    if redundancy["algorithm"] != PARITY_ALGORITHM or not isinstance(
        redundancy["groups"], list
    ):
        raise PAFamilyCacheError("PA cache redundancy identity differs")
    expected_plans = _redundancy_groups(manifest["files"])
    compact_groups = [
        {
            "bundle": group.get("bundle"),
            "member_length_bytes": group.get("member_length_bytes"),
            "members": group.get("members"),
        }
        for group in redundancy["groups"]
        if isinstance(group, dict)
    ]
    if compact_groups != expected_plans or len(compact_groups) != len(redundancy["groups"]):
        raise PAFamilyCacheError("PA cache redundancy groups differ from payload inventory")
    recovery_root = root.parents[1] / RECOVERY_DIRECTORY / manifest["generation_sha256"]
    records_by_name = {record["name"]: record for record in manifest["files"]}
    for group in redundancy["groups"]:
        if set(group) != {
            "bundle", "member_length_bytes", "members", "manifest_sha256", "parity_sha256"
        }:
            raise PAFamilyCacheError("PA cache redundancy group fields differ")
        if not SHA256.fullmatch(str(group["manifest_sha256"])) or not SHA256.fullmatch(
            str(group["parity_sha256"])
        ):
            raise PAFamilyCacheError("PA cache redundancy digest is invalid")
        bundle = recovery_root / group["bundle"]
        parity_manifest_path = bundle / PARITY_MANIFEST_NAME
        if not parity_manifest_path.is_file() or file_sha256(parity_manifest_path) != group[
            "manifest_sha256"
        ]:
            raise PAFamilyCacheError("PA cache redundancy manifest differs")
        try:
            parity_manifest = json.loads(parity_manifest_path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PAFamilyCacheError("PA cache redundancy manifest is unreadable") from exc
        if parity_manifest.get("algorithm") != PARITY_ALGORITHM:
            raise PAFamilyCacheError("PA cache redundancy algorithm differs")
        if parity_manifest.get("members") != [
            records_by_name[name] for name in group["members"]
        ]:
            raise PAFamilyCacheError("PA cache redundancy members differ")
        parity = parity_manifest.get("parity")
        if not isinstance(parity, dict) or parity.get("sha256") != group["parity_sha256"]:
            raise PAFamilyCacheError("PA cache redundancy parity identity differs")
        parity_path = bundle / str(parity.get("name", ""))
        if not parity_path.is_file() or parity_path.stat().st_size != group[
            "member_length_bytes"
        ]:
            raise PAFamilyCacheError("PA cache redundancy payload is missing or truncated")
        if verify_payload:
            try:
                _verify_payload_record(bundle, parity)
            except PAFamilyCacheError as exc:
                raise PAFamilyCacheError("PA cache redundancy payload differs") from exc


def _write_json(path: Path, document: Mapping[str, Any]) -> None:
    path.write_text(json.dumps(document, sort_keys=True, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def validate_pa_family_cache_generation(
    generation_directory: str | Path,
    *,
    expected_cache_key: str | None = None,
    expected_filenames: Sequence[str] | None = None,
    verify_payload: bool = True,
    require_publication_pin: bool = False,
) -> dict[str, Any]:
    """Fail closed unless a generation's manifest and exact payload inventory agree.

    ``require_publication_pin`` additionally requires the governed published
    transaction and capacity ledger to agree on the generation's owner and pin.
    It is for durable consumers that must keep a generation available after the
    immediate run; ordinary immutable-field consumers do not require it.
    """

    root = Path(generation_directory)
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise PAFamilyCacheError(f"PA cache manifest is missing: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PAFamilyCacheError(f"PA cache manifest is unreadable: {manifest_path}") from exc
    schema_version = manifest.get("schema_version") if isinstance(manifest, dict) else None
    required = {"schema_version", "role", "cache_key", "identity", "generation_sha256", "files"}
    if schema_version == SCHEMA_VERSION:
        required.update(("redundancy", "predecessor_generation_sha256"))
    if not isinstance(manifest, dict) or set(manifest) != required:
        raise PAFamilyCacheError("PA cache manifest fields differ")
    if manifest["schema_version"] not in {LEGACY_SCHEMA_VERSION, SCHEMA_VERSION} or manifest["role"] != ROLE:
        raise PAFamilyCacheError("PA cache manifest identity differs")
    identity = _canonical_identity(manifest["identity"])
    cache_key = manifest["cache_key"]
    if not isinstance(cache_key, str) or not SHA256.fullmatch(cache_key):
        raise PAFamilyCacheError("PA cache key is invalid")
    if canonical_pa_family_cache_key(identity) != cache_key:
        raise PAFamilyCacheError("PA cache key differs from identity")
    if expected_cache_key is not None and cache_key != expected_cache_key:
        raise PAFamilyCacheError("PA cache key differs from requested identity")
    records = manifest["files"]
    if not isinstance(records, list) or not records:
        raise PAFamilyCacheError("PA cache family inventory is empty")
    names: list[str] = []
    for record in records:
        if not isinstance(record, dict) or set(record) != {"name", "bytes", "sha256"}:
            raise PAFamilyCacheError("PA cache inventory record fields differ")
        name = _safe_name(record["name"])
        if not isinstance(record["bytes"], int) or isinstance(record["bytes"], bool) or record["bytes"] < 0:
            raise PAFamilyCacheError("PA cache inventory byte count is invalid")
        if not isinstance(record["sha256"], str) or not SHA256.fullmatch(record["sha256"]):
            raise PAFamilyCacheError("PA cache inventory SHA-256 is invalid")
        if verify_payload:
            _verify_payload_record(root, record)
        names.append(name)
    if names != sorted(names) or len(names) != len(set(names)):
        raise PAFamilyCacheError("PA cache inventory filenames are not sorted and unique")
    if _actual_payload_names(root) != set(names):
        raise PAFamilyCacheError("PA cache family inventory is incomplete or has extra files")
    if expected_filenames is not None and tuple(names) != _family_names(expected_filenames):
        raise PAFamilyCacheError("PA cache family filenames differ")
    redundancy = manifest.get("redundancy") if manifest["schema_version"] == SCHEMA_VERSION else None
    predecessor = manifest.get("predecessor_generation_sha256")
    if predecessor is not None and (
        not isinstance(predecessor, str) or not SHA256.fullmatch(predecessor)
    ):
        raise PAFamilyCacheError("PA cache predecessor generation is invalid")
    if manifest["generation_sha256"] != _generation_sha256(
        cache_key, records, redundancy, predecessor
    ):
        raise PAFamilyCacheError("PA cache generation identity differs")
    if manifest["schema_version"] == SCHEMA_VERSION:
        _validate_redundancy_metadata(root, manifest, verify_payload=verify_payload)
    if require_publication_pin:
        _require_published_generation_pin(root, manifest)
    return manifest


def validate_pa_family_cache_subset(
    generation_directory: str | Path,
    filenames: Sequence[str],
    *,
    expected_cache_key: str | None = None,
) -> dict[str, Any]:
    """Validate an independently consumable subset without opening native siblings.

    SIMION native ``.paN`` members are build-stage payloads and can be finalized
    after the visible solver process exits.  A caller that consumes only detached
    standalone ``.pa`` outputs must not reopen those native siblings merely to
    validate files it will never use.  This function still validates the complete
    manifest metadata and generation identity, then hashes every requested file
    against its unique manifest record.  Unrequested payload bytes are deliberately
    not read and this function does not qualify the complete generation as intact.
    """

    root = Path(generation_directory)
    manifest_path = root / MANIFEST_NAME
    if not manifest_path.is_file():
        raise PAFamilyCacheError(f"PA cache manifest is missing: {manifest_path}")
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PAFamilyCacheError(f"PA cache manifest is unreadable: {manifest_path}") from exc
    schema_version = manifest.get("schema_version") if isinstance(manifest, dict) else None
    required = {"schema_version", "role", "cache_key", "identity", "generation_sha256", "files"}
    if schema_version == SCHEMA_VERSION:
        required.update(("redundancy", "predecessor_generation_sha256"))
    if not isinstance(manifest, dict) or set(manifest) != required:
        raise PAFamilyCacheError("PA cache manifest fields differ")
    if manifest["schema_version"] not in {LEGACY_SCHEMA_VERSION, SCHEMA_VERSION} or manifest["role"] != ROLE:
        raise PAFamilyCacheError("PA cache manifest identity differs")
    identity = _canonical_identity(manifest["identity"])
    cache_key = manifest["cache_key"]
    if not isinstance(cache_key, str) or not SHA256.fullmatch(cache_key):
        raise PAFamilyCacheError("PA cache key is invalid")
    if canonical_pa_family_cache_key(identity) != cache_key:
        raise PAFamilyCacheError("PA cache key differs from identity")
    if expected_cache_key is not None and cache_key != expected_cache_key:
        raise PAFamilyCacheError("PA cache key differs from requested identity")
    records = manifest["files"]
    if not isinstance(records, list) or not records:
        raise PAFamilyCacheError("PA cache family inventory is empty")
    names: list[str] = []
    records_by_name: dict[str, Mapping[str, Any]] = {}
    for record in records:
        if not isinstance(record, dict) or set(record) != {"name", "bytes", "sha256"}:
            raise PAFamilyCacheError("PA cache inventory record fields differ")
        name = _safe_name(record["name"])
        if not isinstance(record["bytes"], int) or isinstance(record["bytes"], bool) or record["bytes"] < 0:
            raise PAFamilyCacheError("PA cache inventory byte count is invalid")
        if not isinstance(record["sha256"], str) or not SHA256.fullmatch(record["sha256"]):
            raise PAFamilyCacheError("PA cache inventory SHA-256 is invalid")
        names.append(name)
        records_by_name[name] = record
    if names != sorted(names) or len(names) != len(set(names)):
        raise PAFamilyCacheError("PA cache inventory filenames are not sorted and unique")
    redundancy = manifest.get("redundancy") if manifest["schema_version"] == SCHEMA_VERSION else None
    predecessor = manifest.get("predecessor_generation_sha256")
    if predecessor is not None and (
        not isinstance(predecessor, str) or not SHA256.fullmatch(predecessor)
    ):
        raise PAFamilyCacheError("PA cache predecessor generation is invalid")
    if manifest["generation_sha256"] != _generation_sha256(
        cache_key, records, redundancy, predecessor
    ):
        raise PAFamilyCacheError("PA cache generation identity differs")
    if manifest["schema_version"] == SCHEMA_VERSION:
        _validate_redundancy_metadata(root, manifest)
    selected = _family_names(filenames)
    missing = [name for name in selected if name not in records_by_name]
    if missing:
        raise PAFamilyCacheError(
            "PA cache subset is absent from the generation manifest: " + ", ".join(missing)
        )
    for name in selected:
        _verify_payload_record(root, records_by_name[name])
    return manifest


def validate_pa_family_cache_subset_with_repair(
    generation_directory: str | Path,
    filenames: Sequence[str],
    *,
    expected_cache_key: str | None = None,
    lock_timeout_s: float = 30.0,
) -> ValidatedFamilySubset:
    """Validate an exact subset, recovering its pinned generation if possible."""

    source = Path(generation_directory)
    try:
        manifest = validate_pa_family_cache_subset(
            source,
            filenames,
            expected_cache_key=expected_cache_key,
        )
        return ValidatedFamilySubset(manifest, source.resolve())
    except PAFamilyCacheError as original_error:
        try:
            repair = repair_pa_family_cache_generation(
                source, lock_timeout_s=lock_timeout_s
            )
        except PAFamilyCacheError as repair_error:
            # The repair scan re-verifies every payload.  A transient Windows
            # large-file view can therefore make the first subset check fail
            # while the immediately following repair scan observes no damaged
            # member.  Re-run the requested subset once before preserving the
            # original failure; this accepts only a complete manifest-backed
            # verification and never publishes a repair for intact bytes.
            try:
                manifest = validate_pa_family_cache_subset(
                    source,
                    filenames,
                    expected_cache_key=expected_cache_key,
                )
            except PAFamilyCacheError:
                raise original_error from repair_error
            return ValidatedFamilySubset(manifest, source.resolve())
        manifest = validate_pa_family_cache_subset(
            repair.generation_directory,
            filenames,
            expected_cache_key=expected_cache_key,
        )
        return ValidatedFamilySubset(
            manifest,
            repair.generation_directory,
            repair.predecessor_directory,
            repair.receipt_path,
        )


def probe_pa_family_cache(
    cache_root: str | Path,
    identity: Mapping[str, Any],
    *,
    expected_filenames: Sequence[str] | None = None,
) -> CacheProbe:
    """Classify a historical generation without payload writes or ledger updates.

    This never creates a protection lease or changes retirement/GC state. A
    workflow consuming a hit must hold its own explicit protection where needed.
    """

    key = canonical_pa_family_cache_key(identity)
    root = Path(cache_root)
    key_root = root / key
    transaction_path = root / TRANSACTION_DIRECTORY / key / TRANSACTION_NAME
    if transaction_path.exists():
        try:
            transaction = _load_transaction_by_key(transaction_path, key)
        except PAFamilyCacheError as exc:
            return CacheProbe(
                CacheDisposition.CORRUPT,
                key,
                detail=f"transaction authority is unreadable: {exc}",
            )
        if transaction["status"] == "retired":
            return CacheProbe(
                CacheDisposition.MISS,
                key,
                detail="current generation has an approved retirement",
            )
        correction = transaction.get("publication_metadata_correction")
        if correction is not None and not correction["complete"]:
            return CacheProbe(CacheDisposition.CORRUPT, key, detail="publication metadata correction is pending")
    pointer_path = key_root / POINTER_NAME
    if not pointer_path.is_file():
        return CacheProbe(CacheDisposition.MISS, key, detail="current generation pointer is absent")
    directory: Path | None = None
    try:
        pointer = json.loads(pointer_path.read_text(encoding="utf-8-sig"))
        generation = pointer["generation_sha256"]
        if set(pointer) != {"cache_key", "generation_sha256"} or pointer["cache_key"] != key or not isinstance(generation, str) or not SHA256.fullmatch(generation):
            raise PAFamilyCacheError("generation pointer differs")
        directory = key_root / "generations" / generation
        try:
            manifest = _validate_sealed_generation_metadata(
                directory, expected_cache_key=key, expected_filenames=expected_filenames
            )
        except PAFamilyCacheError:
            # A metadata anomaly (length, writable bit, parity structure, or
            # pointer drift) earns one full-byte audit so callers receive the
            # existing corruption detail and repair can remain fail-closed.
            manifest = validate_pa_family_cache_generation(
                directory, expected_cache_key=key, expected_filenames=expected_filenames
            )
        if manifest["generation_sha256"] != generation:
            raise PAFamilyCacheError("generation pointer differs from manifest")
    except (OSError, json.JSONDecodeError, KeyError, PAFamilyCacheError) as exc:
        return CacheProbe(CacheDisposition.CORRUPT, key, directory, detail=str(exc))
    return CacheProbe(CacheDisposition.HIT, key, directory)


def ensure_pa_family_cache(
    cache_root: str | Path,
    identity: Mapping[str, Any],
    *,
    expected_filenames: Sequence[str] | None = None,
    lock_timeout_s: float = 30.0,
) -> CacheProbe:
    """Return a usable hit or miss, repairing one damaged v2 payload once.

    This is the production-consumer counterpart to the read-only ``probe``.
    It never builds a missing family.  A recoverable current generation is
    replaced by a fully validated immutable successor; every other corruption
    remains fail-closed.
    """

    result = probe_pa_family_cache(
        cache_root, identity, expected_filenames=expected_filenames
    )
    if (
        result.disposition is CacheDisposition.CORRUPT
        and result.generation_directory is not None
    ):
        repair_pa_family_cache_generation(
            result.generation_directory, lock_timeout_s=lock_timeout_s
        )
        result = probe_pa_family_cache(
            cache_root, identity, expected_filenames=expected_filenames
        )
    if result.disposition is CacheDisposition.CORRUPT:
        raise PAFamilyCacheError(
            f"cannot ensure PA cache {result.cache_key}: {result.detail}"
        )
    return result


def repair_pa_family_cache_generation(
    generation_directory: str | Path,
    *,
    lock_timeout_s: float = 30.0,
) -> CacheRepair:
    """Recover one damaged payload into a new immutable successor generation.

    If ``generation_directory`` is still current, the pointer advances with a
    compare-under-lock update.  A frozen older generation can also be repaired;
    its successor is returned without regressing a newer current pointer.
    """

    source = Path(generation_directory).resolve()
    if source.parent.name != "generations" or not source.is_dir():
        raise PAFamilyCacheError("PA cache repair requires one published generation")
    key_root = source.parents[1]
    cache_key = key_root.name
    if not SHA256.fullmatch(cache_key) or not SHA256.fullmatch(source.name):
        raise PAFamilyCacheError("PA cache repair path identity is invalid")
    try:
        manifest = json.loads((source / MANIFEST_NAME).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PAFamilyCacheError("PA cache repair manifest is unreadable") from exc
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema_version") != SCHEMA_VERSION
        or manifest.get("role") != ROLE
        or manifest.get("cache_key") != cache_key
        or manifest.get("generation_sha256") != source.name
        or not isinstance(manifest.get("files"), list)
    ):
        raise PAFamilyCacheError("PA cache repair requires a v2 redundancy manifest")
    records = manifest["files"]
    if manifest["generation_sha256"] != _generation_sha256(
        cache_key,
        records,
        manifest["redundancy"],
        manifest.get("predecessor_generation_sha256"),
    ):
        raise PAFamilyCacheError("PA cache repair generation identity differs")
    _validate_redundancy_metadata(source, manifest)
    damaged: list[Mapping[str, Any]] = []
    for record in records:
        try:
            _verify_payload_record(source, record)
        except PAFamilyCacheError:
            damaged.append(record)
    if len(damaged) != 1:
        raise PAFamilyCacheError(
            f"PA cache parity repair requires exactly one damaged payload; observed={len(damaged)}"
        )
    damaged_record = damaged[0]
    group = next(
        (
            item for item in manifest["redundancy"]["groups"]
            if damaged_record["name"] in item["members"]
        ),
        None,
    )
    if group is None:
        raise PAFamilyCacheError("damaged PA payload has no recovery group")

    cache_root = key_root.parent
    with _protected_key_lock(cache_root, cache_key, lock_timeout_s):
        try:
            pointer = json.loads((key_root / POINTER_NAME).read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError) as exc:
            raise PAFamilyCacheError("PA cache repair pointer is unreadable") from exc
        if (
            not isinstance(pointer, dict)
            or set(pointer) != {"cache_key", "generation_sha256"}
            or pointer.get("cache_key") != cache_key
            or not isinstance(pointer.get("generation_sha256"), str)
            or not SHA256.fullmatch(pointer["generation_sha256"])
        ):
            raise PAFamilyCacheError("PA cache repair pointer is invalid")
        source_is_current = pointer["generation_sha256"] == source.name
        stage_parent = cache_root / STAGING_DIRECTORY
        stage_parent.mkdir(exist_ok=True)
        stage = Path(tempfile.mkdtemp(prefix="pa-repair-", dir=stage_parent))
        recovered_stage = stage / "recovered"
        replacement = stage / "generation"
        published_generation: Path | None = None
        published_recovery: Path | None = None
        publication_committed = False
        pointer_advanced = False
        try:
            result = verify_and_recover_xor_parity(
                source,
                key_root / RECOVERY_DIRECTORY / source.name / group["bundle"],
                recovered_stage,
            )
            if result.status != "recovered" or result.damaged_name != damaged_record["name"]:
                raise PAFamilyCacheError("PA cache parity did not recover the expected member")
            replacement.mkdir()
            copied: list[dict[str, Any]] = []
            for record in records:
                origin = (
                    result.recovered_path
                    if record["name"] == damaged_record["name"]
                    else source / record["name"]
                )
                copied_record = (
                    copy_verified_file(origin, replacement / record["name"])
                    if record["name"] == damaged_record["name"]
                    else snapshot_immutable_file(
                        origin, replacement / record["name"], record
                    )
                )
                if copied_record != record:
                    raise PAFamilyCacheError(
                        f"PA cache repair copy differs from manifest: {record['name']}"
                    )
                copied.append(copied_record)
            recovery_stage = stage / "successor-recovery"
            redundancy = _create_redundancy(replacement, recovery_stage, copied)
            successor_manifest = _manifest(
                cache_key,
                manifest["identity"],
                copied,
                redundancy,
                predecessor_generation_sha256=source.name,
            )
            _write_json(replacement / MANIFEST_NAME, successor_manifest)
            _seal_generation_files(replacement, successor_manifest)
            successor = key_root / "generations" / successor_manifest["generation_sha256"]
            recovery_destination = (
                key_root / RECOVERY_DIRECTORY / successor_manifest["generation_sha256"]
            )
            if successor.exists() != recovery_destination.exists():
                raise PAFamilyCacheError(
                    "PA cache repair successor is only partially published"
                )
            if successor.exists():
                incumbent = validate_pa_family_cache_generation(
                    successor,
                    expected_cache_key=cache_key,
                    expected_filenames=[record["name"] for record in records],
                )
                if incumbent != successor_manifest:
                    raise PAFamilyCacheError(
                        "existing PA cache repair successor identity differs"
                    )
            else:
                recovery_destination.parent.mkdir(parents=True, exist_ok=True)
                for bundle in recovery_stage.iterdir():
                    for item in bundle.iterdir():
                        _set_file_read_only(item)
                os.replace(recovery_stage, recovery_destination)
                published_recovery = recovery_destination
                os.replace(replacement, successor)
                published_generation = successor
                validate_pa_family_cache_generation(
                    successor,
                    expected_cache_key=cache_key,
                    expected_filenames=[record["name"] for record in records],
                )
            publication_committed = True
            if source_is_current:
                _publish_pointer(
                    key_root, cache_key, successor_manifest["generation_sha256"]
                )
                pointer_advanced = True
            receipt_directory = key_root / "repair_receipts"
            receipt_directory.mkdir(exist_ok=True)
            receipt = receipt_directory / f"{time.time_ns()}-{uuid4().hex}.json"
            _write_json(
                receipt,
                {
                    "schema_version": 1,
                    "role": "simion_pa_family_cache_single_member_repair",
                    "cache_key": cache_key,
                    "generation_sha256": successor.name,
                    "predecessor_generation_sha256": source.name,
                    "repaired_member": damaged_record["name"],
                    "current_pointer_advanced": pointer_advanced,
                    "files": copied,
                },
            )
            return CacheRepair(
                cache_key,
                successor.name,
                damaged_record["name"],
                successor,
                source,
                receipt,
                pointer_advanced,
            )
        finally:
            if not publication_committed:
                if published_generation is not None and published_generation.exists():
                    _remove_tree_writable(published_generation)
                if published_recovery is not None and published_recovery.exists():
                    _remove_tree_writable(published_recovery)
            if stage.exists():
                _remove_tree_writable(stage)


def _copy_payload(source: Path, destination: Path, filenames: Sequence[str]) -> list[dict[str, Any]]:
    names = _family_names(filenames)
    # A run-local SIMION directory normally also contains GEM, IOB, Lua and
    # frozen-input sidecars.  The explicit family inventory is the authority:
    # require every requested direct file, but never mistake unrelated run
    # inputs for PA-family members.  The *published generation* remains
    # exact-only and is verified by _actual_payload_names.
    if not source.is_dir():
        raise PAFamilyCacheError(f"source PA family directory is missing: {source}")
    missing = [name for name in names if not (source / name).is_file()]
    if missing:
        raise PAFamilyCacheError("source PA family is incomplete: " + ", ".join(missing))
    destination.mkdir(parents=True, exist_ok=False)
    for name in names:
        copy_verified_file(source / name, destination / name)
        shutil.copystat(source / name, destination / name)
    # Bind the generation identity to two consecutive reads of the private
    # persisted snapshot.  On Windows, a just-created large PA can otherwise
    # expose a transient buffered view to the first hash while the following
    # parity pass sees the durable bytes and correctly rejects publication.
    return stable_inventory_direct_files(destination, passes=2)


def _publish_pointer(key_root: Path, cache_key: str, generation_sha256: str) -> None:
    pointer = {"cache_key": cache_key, "generation_sha256": generation_sha256}
    destination = key_root / POINTER_NAME
    if destination.is_file() and not destination.is_symlink():
        try:
            if json.loads(destination.read_text(encoding="utf-8-sig")) == pointer:
                return
        except (OSError, json.JSONDecodeError):
            pass  # A damaged pointer still follows the existing replacement path.
    temporary = key_root / f".{POINTER_NAME}.{uuid4().hex}.tmp"
    _write_json(temporary, pointer)
    os.replace(temporary, destination)


class _PAFamilyCacheKeyLock:
    """A small crash-releasing OS file lock for one cache key publication."""

    def __init__(self, cache_root: Path, cache_key: str, timeout_s: float) -> None:
        if timeout_s < 0.0:
            raise PAFamilyCacheError("PA cache publication lock timeout must be non-negative")
        self.path = cache_root / LOCK_DIRECTORY / f"{cache_key}.lock"
        self.timeout_s = timeout_s
        self.handle: Any | None = None

    @staticmethod
    def _try_lock(handle: Any) -> bool:
        handle.seek(0)
        try:
            acquire_exclusive_byte_lock(handle)
            return True
        except OSError:
            return False

    @staticmethod
    def _unlock(handle: Any) -> None:
        handle.seek(0)
        release_exclusive_byte_lock(handle)

    def __enter__(self) -> "_PAFamilyCacheKeyLock":
        self.path.parent.mkdir(parents=True, exist_ok=True)
        deadline = time.monotonic() + self.timeout_s
        while True:
            handle: Any | None = None
            try:
                try:
                    handle = self.path.open("x+b", buffering=0)
                    handle.write(b"\n")
                    handle.flush()
                    os.fsync(handle.fileno())
                except FileExistsError:
                    handle = self.path.open("r+b", buffering=0)
                    if self.path.stat().st_size == 0:
                        handle.write(b"\n")
                        handle.flush()
                        os.fsync(handle.fileno())
                break
            except PermissionError:
                if handle is not None:
                    handle.close()
                if time.monotonic() >= deadline:
                    raise PAFamilyCacheError(f"PA cache publication lock is held: {self.path}")
                time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))
        while True:
            if self._try_lock(handle):
                self.handle = handle
                owner = json.dumps(
                    {"cache_key": self.path.stem, "pid": os.getpid()},
                    sort_keys=True,
                ).encode("utf-8")
                handle.seek(0)
                handle.truncate()
                handle.write(owner + b"\n")
                handle.flush()
                os.fsync(handle.fileno())
                return self
            if time.monotonic() >= deadline:
                handle.close()
                raise PAFamilyCacheError(f"PA cache publication lock is held: {self.path}")
            time.sleep(min(0.1, max(0.0, deadline - time.monotonic())))

    def __exit__(self, exception_type: object, exception: object, traceback: object) -> None:
        if self.handle is not None:
            try:
                self._unlock(self.handle)
                self.handle.close()
                self.handle = None
            except OSError as exc:
                raise PAFamilyCacheError(f"cannot release PA cache publication lock: {self.path}") from exc


@dataclass(frozen=True)
class _ArtifactLedgerBinding:
    artifact_root: Path
    key_root: Path


def _artifact_root_for_cache(cache_root: Path) -> Path | None:
    absolute = cache_root.resolve(strict=False)
    return next(
        (path for path in (absolute, *absolute.parents) if path.name.lower() == "artifacts"),
        None,
    )




def _artifact_ledger_binding(
    cache_root: Path, cache_key: str, *, required: bool
) -> _ArtifactLedgerBinding | None:
    artifact_root = _artifact_root_for_cache(cache_root)
    if artifact_root is None:
        return None
    ledger = capacity_ledger.load_capacity_ledger(artifact_root)
    if ledger is None:
        if required:
            raise PAFamilyCacheError(
                "artifact PA cache publication requires a calibrated capacity ledger"
            )
        return None
    return _ArtifactLedgerBinding(
        artifact_root=artifact_root,
        key_root=(cache_root / cache_key).resolve(strict=False),
    )


def _require_published_generation_pin(
    generation_directory: Path, manifest: Mapping[str, Any]
) -> None:
    """Require the existing governed owner records to retain one generation."""

    cache_key = str(manifest["cache_key"])
    generation = str(manifest["generation_sha256"])
    if (
        generation_directory.name != generation
        or generation_directory.parent.name != "generations"
        or generation_directory.parent.parent.name != cache_key
    ):
        raise PAFamilyCacheError("PA cache generation path differs from manifest identity")
    cache_root = generation_directory.parent.parent.parent
    binding = _artifact_ledger_binding(cache_root, cache_key, required=True)
    if binding is None:
        raise PAFamilyCacheError("PA cache publication pin requires a governed artifact ledger")
    try:
        transaction = _load_transaction_by_key(
            cache_root / TRANSACTION_DIRECTORY / cache_key / TRANSACTION_NAME,
            cache_key,
        )
        reason = transaction.get("published_pin_reason")
        owner = transaction.get("owner")
        if (
            transaction.get("status") != "published"
            or transaction.get("generation_sha256") != generation
            or not isinstance(owner, str)
            or not owner.strip()
            or not isinstance(reason, str)
            or not reason.strip()
        ):
            raise ValueError("PA transaction does not retain this published generation")
        ledger = capacity_ledger.load_capacity_ledger(binding.artifact_root)
        if ledger is None:
            raise ValueError("capacity ledger is missing or invalid")
        _, key_relative = capacity_ledger.capacity_object_path(
            binding.artifact_root, binding.key_root
        )
        entry = next((item for item in ledger["objects"] if item.get("path") == key_relative), None)
        if (
            not isinstance(entry, dict)
            or entry.get("class") != "published_cache"
            or entry.get("status") != "ready"
            or entry.get("identity") != generation
            or entry.get("manager") != capacity_ledger.PA_CACHE_MANAGER
            or entry.get("owner") != owner
            or entry.get("pin") is not True
            or entry.get("pin_reason") != reason
        ):
            raise ValueError("PA capacity ledger pin binding differs")
    except (OSError, RuntimeError, ValueError) as exc:
        raise PAFamilyCacheError(f"managed PA publication pin binding is invalid: {exc}") from exc


def _key_root_bytes(key_root: Path) -> int:
    """Measure one governed key-root using metadata only, never payload hashes."""

    if not key_root.exists():
        return 0
    if not key_root.is_dir() or key_root.is_symlink():
        raise PAFamilyCacheError(f"PA cache key root is not a real directory: {key_root}")
    total = 0
    for directory, directories, filenames in os.walk(key_root):
        root = Path(directory)
        for name in directories:
            child = root / name
            if child.is_symlink():
                raise PAFamilyCacheError(
                    f"PA cache key root contains a directory symlink: {child}"
                )
        for name in filenames:
            child = root / name
            if child.is_symlink() or not child.is_file():
                raise PAFamilyCacheError(
                    f"PA cache key root contains a non-file payload: {child}"
                )
            total += child.stat().st_size
    return total


def _record_artifact_cache_state(
    binding: _ArtifactLedgerBinding | None,
    generation_sha256: str,
    status: str,
    *, published_pin_reason: str | None = None, owner: str | None = None,
) -> None:
    if binding is None:
        return
    try:
        ledger = capacity_ledger.load_capacity_ledger(binding.artifact_root)
        _, key_relative = capacity_ledger.capacity_object_path(
            binding.artifact_root, binding.key_root
        )
        existing = (
            next(
                (item for item in ledger["objects"] if item.get("path") == key_relative),
                None,
            )
            if ledger is not None else None
        )
        registered_owner = existing.get("owner") if isinstance(existing, dict) else None
        if owner is None:
            owner = registered_owner
        elif existing is not None and existing.get("status") != "retired" and (
            registered_owner != owner or existing.get("identity") != generation_sha256
            or existing.get("pin") is not (published_pin_reason is not None)
            or existing.get("pin_reason") != published_pin_reason
        ):
            raise ValueError("PA cache range identity, owner or pin differs from its transaction")
        if not isinstance(owner, str) or not owner.strip():
            raise ValueError("PA cache range has no managed owner")
        recovery = {}
        if status == "writing":
            transaction = (
                binding.key_root.parent / TRANSACTION_DIRECTORY
                / binding.key_root.name / TRANSACTION_NAME
            )
            recovery = {
                "recovery_reason": "pa_cache_publication_incomplete",
                "review_deadline": (
                    datetime.now(timezone.utc).date() + timedelta(days=7)
                ).isoformat(),
                "recovery_task": "resume or retire the exact PA owner transaction",
                "recovery_evidence_paths": (transaction,),
            }
        capacity_ledger.record_capacity_object(
            binding.artifact_root,
            path=binding.key_root,
            object_class="published_cache",
            bytes_count=_key_root_bytes(binding.key_root),
            status=status,
            identity=generation_sha256,
            pin=published_pin_reason is not None,
            pin_reason=published_pin_reason,
            owner=owner,
            **recovery,
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise PAFamilyCacheError(
            f"cannot record PA cache {status} lifecycle state: {binding.key_root}"
        ) from exc


def _touch_artifact_cache(
    binding: _ArtifactLedgerBinding | None, generation_sha256: str
) -> None:
    if binding is None:
        return
    error_receipt = binding.key_root / PUBLICATION_ERROR_NAME
    error_receipt.unlink(missing_ok=True)
    _record_artifact_cache_state(binding, generation_sha256, "ready")
    try:
        capacity_ledger.touch_capacity_object(
            binding.artifact_root,
            path=binding.key_root,
            when_epoch=time.time(),
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise PAFamilyCacheError(
            f"cannot update PA cache last-used time: {binding.key_root}"
        ) from exc




def _record_cache_hit(cache_root: Path, cache_key: str, generation_sha256: str) -> None:
    binding = _artifact_ledger_binding(cache_root, cache_key, required=False)
    if binding is None:
        return
    try:
        ledger = capacity_ledger.load_capacity_ledger(binding.artifact_root)
        if ledger is None:
            # ``_artifact_ledger_binding`` already observed a valid ledger.  A
            # disappearance or invalidation between those reads is a capacity
            # state race, not permission to continue with an ungoverned hit.
            raise ValueError("capacity ledger changed while recording cache use")
        _, relative = capacity_ledger.capacity_object_path(
            binding.artifact_root, binding.key_root
        )
        entry = next(
            (item for item in ledger["objects"] if item.get("path") == relative),
            None,
        )
        if entry is None:
            raise ValueError("calibrated capacity ledger omits the cache key root")
        if entry.get("class") != "published_cache":
            raise ValueError("cache key root has the wrong capacity object class")
        if entry.get("status") == "writing":
            # A pointer can be durably published before the final ledger touch
            # fails.  Only the matching failure receipt proves that this exact
            # current generation, rather than an in-flight successor, owns the
            # writing state.  A normal probe may then finish the interrupted
            # bookkeeping without rebuilding or weakening payload validation.
            error_path = binding.key_root / PUBLICATION_ERROR_NAME
            try:
                error = json.loads(error_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                return
            if (
                not isinstance(error, dict)
                or error.get("role") != "simion_pa_family_cache_publication_error"
                or error.get("status") != "writing"
                or error.get("generation_sha256") != generation_sha256
            ):
                return
            _touch_artifact_cache(binding, generation_sha256)
            return
        if entry.get("status") != "ready":
            raise ValueError("cache key root is not available for consumption")
        if entry.get("identity") != generation_sha256:
            raise ValueError("cache generation differs from its capacity identity")
        capacity_ledger.touch_capacity_object(
            binding.artifact_root,
            path=binding.key_root,
            when_epoch=time.time(),
        )
    except (OSError, RuntimeError, ValueError) as exc:
        raise PAFamilyCacheError(
            f"cannot update PA cache last-used time: {binding.key_root}"
        ) from exc


def _require_managed_pa_consumer_binding(
    cache_root: Path,
    manifest: Mapping[str, Any],
    *,
    capacity_lease_id: str | None,
    capacity_lease_owner: str | None,
) -> None:
    """Fail closed before copying a governed PA into a consumer workspace.

    This checks only transaction, ledger, lease and sealed-manifest metadata.
    In particular, it deliberately does not hash PA payloads on a healthy hit.
    """

    cache_key = str(manifest["cache_key"])
    generation = str(manifest["generation_sha256"])
    binding = _artifact_ledger_binding(cache_root, cache_key, required=False)
    if _artifact_root_for_cache(cache_root) is not None and binding is None:
        raise PAFamilyCacheError(
            "managed PA consumption requires a valid capacity ledger binding"
        )
    if binding is None:
        return
    if not isinstance(capacity_lease_id, str) or not capacity_lease_id:
        raise PAFamilyCacheError("managed PA consumption requires an active protection lease id")
    if not isinstance(capacity_lease_owner, str) or not capacity_lease_owner.strip():
        raise PAFamilyCacheError("managed PA consumption requires the protection lease owner")
    try:
        transaction = _load_transaction_by_key(
            cache_root / TRANSACTION_DIRECTORY / cache_key / TRANSACTION_NAME,
            cache_key,
        )
        if (
            transaction["status"] != "published"
            or transaction["generation_sha256"] != generation
        ):
            raise ValueError("PA transaction is not the active published generation")
        ledger = capacity_ledger.load_capacity_ledger(binding.artifact_root)
        if ledger is None:
            raise ValueError("capacity ledger is missing or invalid")
        _, relative = capacity_ledger.capacity_object_path(
            binding.artifact_root, binding.key_root
        )
        entry = next((item for item in ledger["objects"] if item.get("path") == relative), None)
        if (
            entry is None
            or entry.get("class") != "published_cache"
            or entry.get("status") != "ready"
            or entry.get("identity") != generation
            or entry.get("manager") != capacity_ledger.PA_CACHE_MANAGER
        ):
            raise ValueError("PA capacity ledger binding differs")
        leases = capacity_protection.load_capacity_protection_leases(binding.artifact_root)
        active = next(
            (
                item for item in leases["audit"]
                if item.get("status") == "active"
                and item.get("lease_id") == capacity_lease_id
                and item.get("owner") == capacity_lease_owner.strip()
                and cache_key.lower() in item.get("protected_cache_keys", [])
            ),
            None,
        )
        if active is None:
            raise ValueError("PA protection lease is absent, expired, or does not cover the cache key")
    except (OSError, RuntimeError, ValueError) as exc:
        raise PAFamilyCacheError(f"managed PA consumption binding is invalid: {exc}") from exc




@contextmanager
def _capacity_protected_key(cache_root: Path, cache_key: str):
    """Protect one cache key from governed cleanup for a bounded operation."""
    artifact_root = next(
        (path for path in (cache_root, *cache_root.parents) if path.name.lower() == "artifacts"),
        None,
    )
    lease_id: str | None = None
    if artifact_root is not None and artifact_root.is_dir():
        lease_id = f"pa-family-{os.getpid()}-{uuid4().hex}"
        capacity_protection.create_capacity_protection_lease(
            artifact_root,
            lease_id=lease_id,
            owner=f"common.simion.pa_family_cache pid={os.getpid()}",
            ttl_seconds=6 * 60 * 60,
            protected_cache_keys=[cache_key],
        )
    try:
        yield lease_id
    finally:
        if lease_id is not None:
            capacity_protection.delete_capacity_protection_lease(
                artifact_root, lease_id=lease_id
            )


@contextmanager
def _protected_key_lock(cache_root: Path, cache_key: str, timeout_s: float):
    """Hold both the publisher lock and cleanup-visible capacity protection."""

    with _capacity_protected_key(cache_root, cache_key) as lease_id:
        with _PAFamilyCacheKeyLock(cache_root, cache_key, timeout_s):
            yield lease_id




def _inventory_transaction_payload(
    payload: Path,
    filenames: Sequence[str],
) -> list[dict[str, Any]]:
    try:
        names = _family_names(filenames)
        # A transaction owns payload only after all producers have exited.  A
        # flush establishes its final byte view; the following single hash
        # inventory becomes the immutable generation identity.  Recopying the
        # complete family to "prove" the same closure wastes large-file I/O
        # and cannot create a stronger writer boundary than the transaction
        # lock already supplies.
        for name in names:
            _flush_writable_source(payload / name)
        return inventory_named_files(payload, names, unbuffered_large_files=True)
    except (OSError, ValueError) as exc:
        raise PAFamilyCacheError(
            f"PA transaction payload inventory is not stable: {payload}"
        ) from exc


def _write_transaction(path: Path, document: Mapping[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(f".{path.name}.tmp")
    try:
        _write_json(temporary, document)
        _flush_writable_source(temporary)
        os.replace(temporary, path)
    finally:
        temporary.unlink(missing_ok=True)


def _validate_producer_record(producer: object) -> None:
    if (not isinstance(producer, dict)
            or set(producer) != {"run_config_path", "run_config_sha256"}
            or not isinstance(producer["run_config_path"], str)
            or not Path(producer["run_config_path"]).is_absolute()
            or SHA256.fullmatch(str(producer["run_config_sha256"])) is None):
        raise PAFamilyCacheError("PA transaction producer provenance differs")


def _load_transaction(
    path: Path, *, cache_key: str, identity: Mapping[str, Any], filenames: Sequence[str]
) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PAFamilyCacheError(f"PA cache transaction is unreadable: {path}") from exc
    required = {
        "schema_version", "role", "cache_key", "identity", "filenames", "status",
        "owner", "files", "inventory_sha256", "verification",
        "generation_sha256", "published_pin_reason", "retirement", "last_error",
    }
    if (not isinstance(document, dict) or not required <= set(document)
            or set(document) - required - {"store_key", "producer", "member_recovery", "response_receipt", "retained_inventory_recovery", "publication_metadata_correction", "abandonment", "pin_release", "producer_handoff"}):
        raise PAFamilyCacheError("PA cache transaction fields differ")
    if (
            document["schema_version"] != 1
        or document["role"] != TRANSACTION_ROLE
        or document["cache_key"] != cache_key
        or _canonical_identity(document["identity"]) != _canonical_identity(identity)
        or tuple(document["filenames"]) != _family_names(filenames)
        or document["status"] not in TRANSACTION_STATES
        or not isinstance(document["owner"], str)
        or not document["owner"].strip()
        or len(document["owner"]) > 256
        or (
            document["published_pin_reason"] is not None
            and (
                not isinstance(document["published_pin_reason"], str)
                or not document["published_pin_reason"].strip()
            )
        )
        or (document["last_error"] is not None and not isinstance(document["last_error"], str))
    ):
        raise PAFamilyCacheError("PA cache transaction identity differs")
    if "store_key" in document and document["store_key"] != pa_family_store_key(identity, filenames):
        raise PAFamilyCacheError("Store PA transaction key differs")
    records = validate_direct_inventory(document["files"]) if document["files"] else []
    if records and [item["name"] for item in records] != list(_family_names(filenames)):
        raise PAFamilyCacheError("PA cache transaction inventory differs")
    digest = canonical_json_sha256(records) if records else None
    if document["inventory_sha256"] != digest:
        raise PAFamilyCacheError("PA cache transaction inventory digest differs")
    if "producer" in document:
        _validate_producer_record(document["producer"])
    generation = document["generation_sha256"]
    if generation is not None and (
        not isinstance(generation, str) or SHA256.fullmatch(generation) is None
    ):
        raise PAFamilyCacheError("PA cache transaction generation identity differs")
    retirement = document["retirement"]
    if document["status"] == "retired":
        if (
            not isinstance(retirement, dict)
            or retirement.get("generation") != generation
            or SHA256.fullmatch(str(retirement.get("id", ""))) is None
        ):
            raise PAFamilyCacheError("PA cache transaction retirement identity differs")
    elif retirement is not None:
        raise PAFamilyCacheError("active PA cache transaction declares retirement")
    if "producer_handoff" in document:
        journal = document["producer_handoff"]
        if (not isinstance(journal, dict) or set(journal) != {
                "request", "prior_owner", "prior_producer", "new_owner", "new_producer"}
                or not isinstance(journal["prior_owner"], str) or not journal["prior_owner"]
                or journal["prior_owner"] == journal["new_owner"]
                or document["owner"] != journal["new_owner"]
                or document.get("producer") != journal["new_producer"]):
            raise PAFamilyCacheError("PA producer handoff journal differs")
        _validate_producer_record(journal["prior_producer"])
        _validate_producer_handoff_request(journal["request"])
    if "pin_release" in document:
        release = document["pin_release"]
        if (not isinstance(release, dict) or set(release) != {
                "retirement_intent_sha256", "replacement_evidence_sha256"}
                or any(SHA256.fullmatch(str(release.get(key, ""))) is None for key in release)):
            raise PAFamilyCacheError("PA cache transaction pin release differs")
        # A released pin remains evidence after the subsequently approved
        # generation retirement; older valid transactions retain this record.
        if document["published_pin_reason"] is not None or document["status"] not in {"published", "retired"}:
            raise PAFamilyCacheError("PA cache transaction pin release state differs")
    if "member_recovery" in document:
        journal = document["member_recovery"]
        if not isinstance(journal, dict) or set(journal) != {"request", "files", "complete"} or type(journal["complete"]) is not bool:
            raise PAFamilyCacheError("PA member recovery journal fields differ")
        _validate_member_recovery_request(journal["request"], document, journal["files"])
        if not journal["complete"] and (document["files"] or document["status"] != "building" or document["verification"] is not None or generation is not None):
            raise PAFamilyCacheError("pending PA member recovery state differs")
    if "response_receipt" in document:
        if _normalize_response_receipt(document["response_receipt"], filenames) != document["response_receipt"]:
            raise PAFamilyCacheError("PA response receipt specification differs")
    if "retained_inventory_recovery" in document:
        journal = document["retained_inventory_recovery"]
        if not isinstance(journal, dict) or set(journal) != {"request", "prior_files", "verified_records"}:
            raise PAFamilyCacheError("PA retained inventory recovery journal fields differ")
        replacements = _validate_retained_inventory_request(journal["request"], document, journal["prior_files"])
        expected_files = [replacements.get(item["name"], item) for item in journal["prior_files"]]
        compared = document.get("publication_metadata_correction", {}).get("prior_files", records)
        if journal["verified_records"] != list(replacements.values()) or compared != expected_files:
            raise PAFamilyCacheError("PA retained inventory recovery evidence differs")
    if "publication_metadata_correction" in document:
        journal = document["publication_metadata_correction"]
        if journal.get("store_schema") != 1:
            _validate_publication_correction_journal(document)
        elif (set(journal) != {"store_schema", "request", "prior_asset_id", "receipt", "complete"}
              or journal["complete"] is not True or not Path(journal["receipt"]).is_file()):
            raise PAFamilyCacheError("Store PA publication correction journal differs")
    return document


def _load_transaction_by_key(transaction_path: Path, cache_key: str) -> dict[str, Any]:
    """Load the one authoritative transaction without caller-owned science fields."""

    try:
        raw = json.loads(transaction_path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PAFamilyCacheError(
            f"PA cache transaction is unreadable: {transaction_path}"
        ) from exc
    if not isinstance(raw, dict):
        raise PAFamilyCacheError("PA cache transaction must be a JSON object")
    identity = raw.get("identity")
    filenames = raw.get("filenames")
    if not isinstance(identity, Mapping) or not isinstance(filenames, list):
        raise PAFamilyCacheError("PA cache transaction identity fields differ")
    return _load_transaction(
        transaction_path,
        cache_key=cache_key,
        identity=identity,
        filenames=filenames,
    )


def load_pa_family_cache_transaction(cache_root: str | Path, cache_key: str) -> dict[str, Any]:
    """Validate one owner transaction read-only, without payload reads or ledger writes."""
    if not isinstance(cache_key, str) or SHA256.fullmatch(cache_key) is None:
        raise PAFamilyCacheError("PA cache transaction key identity is invalid")
    path = Path(cache_root) / TRANSACTION_DIRECTORY / cache_key / TRANSACTION_NAME
    if path.is_symlink() or not path.is_file():
        raise PAFamilyCacheError("PA cache transaction must be a regular file")
    return _load_transaction_by_key(path, cache_key)


def _transaction_ledger_binding(
    cache_root: Path, cache_key: str, transaction_directory: Path
) -> tuple[Path, Path, Path] | None:
    artifact_root = _artifact_root_for_cache(cache_root)
    if artifact_root is None:
        return None
    if capacity_ledger.load_capacity_ledger(artifact_root) is None:
        raise PAFamilyCacheError("artifact PA transaction requires a calibrated capacity ledger")
    return artifact_root, transaction_directory.resolve(strict=False), (cache_root / cache_key).resolve(strict=False)






def _validate_verification_evidence(
    evidence: Mapping[str, Any], *, cache_key: str, inventory_sha256: str
) -> dict[str, Any]:
    required = {
        "schema_version", "role", "status", "cache_key", "inventory_sha256",
        "solver_release", "verifier_sha256", "verifier_path",
        "verification_output_path", "verification_output_sha256",
    }
    if not isinstance(evidence, Mapping) or set(evidence) != required:
        raise PAFamilyCacheError("SIMION verification evidence fields differ")
    normalized = dict(evidence)
    if (
        normalized["schema_version"] != 1
        or normalized["role"] != VERIFICATION_EVIDENCE_ROLE
        or normalized["status"] != "pass"
        or normalized["cache_key"] != cache_key
        or normalized["inventory_sha256"] != inventory_sha256
        or normalized["solver_release"] != "SIMION 2020"
    ):
        raise PAFamilyCacheError("SIMION verification evidence identity differs")
    for path_field, digest_field in (
        ("verifier_path", "verifier_sha256"),
        ("verification_output_path", "verification_output_sha256"),
    ):
        candidate = Path(str(normalized[path_field]))
        digest = normalized[digest_field]
        if (
            not isinstance(digest, str)
            or SHA256.fullmatch(digest) is None
            or candidate.is_symlink()
            or not candidate.is_file()
            or file_sha256(candidate) != digest
        ):
            raise PAFamilyCacheError(f"SIMION verification evidence {path_field} identity differs")
        normalized[path_field] = str(candidate.resolve())
    return normalized


def _transaction_progress(
    document: Mapping[str, Any],
    transaction_directory: Path,
    build_directory: Path,
    scratch_directory: Path,
    *,
    action_required: str,
    missing_files: Sequence[str] = (),
) -> TransactionAdvance:
    generation = document.get("generation_sha256")
    generation_directory = (
        transaction_directory.parents[1] / str(document["cache_key"])
        / "generations" / str(generation)
        if generation is not None else None
    )
    return TransactionAdvance(
        cache_key=str(document["cache_key"]),
        status=str(document["status"]),
        action_required=action_required,
        transaction_directory=transaction_directory,
        build_directory=build_directory,
        scratch_directory=scratch_directory,
        inventory_sha256=document.get("inventory_sha256"),
        generation_sha256=generation,
        generation_directory=generation_directory,
        missing_files=tuple(missing_files),
        publication_metadata_correction_receipt=(
            transaction_directory.parents[1] / str(document["cache_key"])
            / "metadata-correction" / "receipt.json"
            if document.get("publication_metadata_correction", {}).get("complete") else None
        ),
    )


def _validate_prepared_payload_metadata(
    payload: Path, records: Sequence[Mapping[str, Any]]
) -> None:
    """Confirm a sealed private transaction still has its frozen members.

    The final transaction inventory is the sole full-byte publication read for
    a reconstructible family.  Once that inventory is written, every member is
    read-only and the key lock excludes another cache producer.  Rehashing the
    same multi-gigabyte files immediately before the atomic directory move adds
    no independent protection; it only repeats the expensive read.  A later
    anomaly still enters the explicit full-audit path.
    """

    expected = validate_direct_inventory(records)
    if not payload.is_dir() or payload.is_symlink():
        raise PAFamilyCacheError("prepared PA transaction payload is missing or indirect")
    entries = list(payload.iterdir())
    if any(entry.is_symlink() or not entry.is_file() for entry in entries):
        raise PAFamilyCacheError("prepared PA transaction payload contains an indirect entry")
    if {entry.name for entry in entries} - {MANIFEST_NAME} != {record["name"] for record in expected}:
        raise PAFamilyCacheError("prepared PA transaction payload inventory differs")
    for record in expected:
        path = payload / record["name"]
        metadata = path.stat()
        if metadata.st_size != record["bytes"]:
            raise PAFamilyCacheError(
                f"prepared PA transaction payload length differs: {record['name']}"
            )
        if metadata.st_mode & (stat.S_IWUSR | stat.S_IWGRP | stat.S_IWOTH):
            raise PAFamilyCacheError(
                f"prepared PA transaction payload is not sealed read-only: {record['name']}"
            )






def _published_key_inventory(
    key_root: Path, manifest: Mapping[str, Any]
) -> list[dict[str, Any]]:
    """Describe one sealed key root without rereading large payload bytes."""

    pointer_path = key_root / POINTER_NAME
    expected: dict[str, dict[str, Any]] = {}

    def add(path: Path, *, bytes_count: int, sha256: str) -> None:
        relative = path.relative_to(key_root).as_posix()
        if relative in expected:
            raise PAFamilyCacheError(f"duplicate PA retirement payload: {relative}")
        expected[relative] = {
            "path": relative,
            "bytes": bytes_count,
            "sha256": sha256,
        }

    add(
        pointer_path,
        bytes_count=pointer_path.stat().st_size,
        sha256=file_sha256(pointer_path),
    )
    generations_root = key_root / "generations"
    if not generations_root.is_dir() or generations_root.is_symlink():
        raise PAFamilyCacheError("PA retirement generations root is invalid")
    generation_directories = sorted(generations_root.iterdir(), key=lambda path: path.name)
    if not generation_directories:
        raise PAFamilyCacheError("PA retirement generations root is empty")
    for generation_root in generation_directories:
        if not generation_root.is_dir() or generation_root.is_symlink():
            raise PAFamilyCacheError("PA retirement generation entry is indirect")
        generation_manifest = _validate_sealed_generation_metadata(
            generation_root,
            expected_cache_key=str(manifest["cache_key"]),
        )
        generation = str(generation_manifest["generation_sha256"])
        if generation_root.name != generation:
            raise PAFamilyCacheError("PA retirement generation directory differs")
        manifest_path = generation_root / MANIFEST_NAME
        add(
            manifest_path,
            bytes_count=manifest_path.stat().st_size,
            sha256=file_sha256(manifest_path),
        )
        for record in validate_direct_inventory(generation_manifest["files"]):
            add(
                generation_root / record["name"],
                bytes_count=int(record["bytes"]),
                sha256=str(record["sha256"]),
            )
        for group in generation_manifest["redundancy"]["groups"]:
            bundle = key_root / RECOVERY_DIRECTORY / generation / group["bundle"]
            parity_manifest_path = bundle / PARITY_MANIFEST_NAME
            parity_manifest = json.loads(
                parity_manifest_path.read_text(encoding="utf-8-sig")
            )
            parity = parity_manifest["parity"]
            add(
                parity_manifest_path,
                bytes_count=parity_manifest_path.stat().st_size,
                sha256=str(group["manifest_sha256"]),
            )
            add(
                bundle / parity["name"],
                bytes_count=int(parity["bytes"]),
                sha256=str(group["parity_sha256"]),
            )

    correction_root = key_root / "metadata-correction"
    if correction_root.exists():
        transaction = _load_transaction_by_key(key_root.parent / TRANSACTION_DIRECTORY / key_root.name / TRANSACTION_NAME, key_root.name)
        journal = transaction.get("publication_metadata_correction")
        if not journal or not journal["complete"]:
            raise PAFamilyCacheError("PA retirement metadata correction is not complete")
        for name, content in (("original_manifest.json", journal["prior_manifest"]), ("receipt.json", _publication_correction_receipt(journal))):
            path = correction_root / name
            if path.is_symlink() or not path.is_file() or json.loads(path.read_text(encoding="utf-8-sig")) != content:
                raise PAFamilyCacheError("PA retirement metadata correction evidence differs")
            add(path, bytes_count=path.stat().st_size, sha256=file_sha256(path))

    observed: dict[str, int] = {}
    for directory, directories, filenames in os.walk(key_root):
        root = Path(directory)
        for name in directories:
            child = root / name
            if child.is_symlink():
                raise PAFamilyCacheError(
                    f"PA retirement payload contains a directory symlink: {child}"
                )
        for name in filenames:
            child = root / name
            if child.is_symlink() or not child.is_file():
                raise PAFamilyCacheError(
                    f"PA retirement payload contains an indirect file: {child}"
                )
            observed[child.relative_to(key_root).as_posix()] = child.stat().st_size
    expected_sizes = {path: record["bytes"] for path, record in expected.items()}
    if observed != expected_sizes:
        raise PAFamilyCacheError("PA retirement payload inventory differs")
    return [expected[path] for path in sorted(expected)]






def _validate_member_recovery_request(
    request: Mapping[str, Any], document: Mapping[str, Any], records: Sequence[Mapping[str, Any]],
) -> list[dict[str, Any]]:
    """Bind explicit mismatches to one old sealed inventory without reading PA bytes."""
    fields = {"schema_version", "role", "cache_key", "owner", "inventory_sha256", "receipt", "members"}
    if not isinstance(request, Mapping) or set(request) != fields:
        raise PAFamilyCacheError("PA member recovery request fields differ")
    original = validate_direct_inventory(records)
    indexed = {item["name"]: item for item in original}
    if (request["schema_version"] != 1 or request["role"] != "simion_pa_family_member_recovery"
            or request["cache_key"] != document["cache_key"] or request["owner"] != document["owner"]
            or request["inventory_sha256"] != canonical_json_sha256(original)
            or list(indexed) != list(document["filenames"])):
        raise PAFamilyCacheError("PA member recovery authority differs")
    receipt = validate_direct_inventory([request["receipt"]])[0]
    if indexed.get(receipt["name"]) != receipt:
        raise PAFamilyCacheError("PA member recovery receipt identity differs")
    members = request["members"]
    if not isinstance(members, list) or not members:
        raise PAFamilyCacheError("PA member recovery requires explicit mismatched members")
    removed = []
    for member in members:
        if not isinstance(member, dict) or set(member) != {"sealed", "expected", "receipt_record_path"}:
            raise PAFamilyCacheError("PA member recovery member fields differ")
        sealed = validate_direct_inventory([member["sealed"]])[0]
        expected = validate_direct_inventory([member["expected"]])[0]
        path = member["receipt_record_path"]
        if (indexed.get(sealed["name"]) != sealed or expected["name"] != sealed["name"]
                or expected == sealed or sealed["name"] == receipt["name"]
                or not isinstance(path, list) or not path
                or any(not isinstance(part, str) and (type(part) is not int or part < 0) for part in path)):
            raise PAFamilyCacheError("PA member recovery does not identify a sealed mismatch")
        removed.append(sealed)
    return validate_direct_inventory([*removed, receipt])


def _advance_member_recovery(
    document: dict[str, Any], transaction_path: Path, payload: Path,
    request: Mapping[str, Any] | None,
) -> None:
    """Journal invalidation before deleting only explicitly bound incomplete members."""
    journal = document.get("member_recovery")
    if request is None and (journal is None or journal["complete"]):
        return
    if (document["status"] != "building" or document["verification"] is not None
            or document["generation_sha256"] is not None):
        raise PAFamilyCacheError("PA member recovery requires building without verification or publication")
    if journal is not None and request == journal["request"] and journal["complete"]:
        return  # Repeating the same request must never delete rebuilt members.
    if "retained_inventory_recovery" in document:
        raise PAFamilyCacheError("PA member recovery cannot replace completed retained inventory evidence")
    if journal is not None and not journal["complete"]:
        if request is not None and request != journal["request"]:
            raise PAFamilyCacheError("PA member recovery differs from pending request")
        request = journal["request"]
        removed = _validate_member_recovery_request(request, document, journal["files"])
    else:
        removed = _validate_member_recovery_request(request, document, document["files"])
        _validate_prepared_payload_metadata(payload, document["files"])
        receipt_path = payload / request["receipt"]["name"]
        if file_sha256(receipt_path).upper() != request["receipt"]["sha256"].upper():
            raise PAFamilyCacheError("PA member recovery receipt bytes differ")
        try:
            receipt = json.loads(receipt_path.read_text(encoding="utf-8-sig"))
            for member in request["members"]:
                referenced = receipt
                for part in member["receipt_record_path"]:
                    referenced = referenced[part]
                if validate_direct_inventory([referenced]) != validate_direct_inventory([member["expected"]]):
                    raise PAFamilyCacheError("PA member recovery receipt reference differs")
        except (OSError, KeyError, IndexError, TypeError, ValueError) as exc:
            raise PAFamilyCacheError("PA member recovery receipt reference is invalid") from exc
        journal = {"request": dict(request), "files": document["files"], "complete": False}
        document.update(member_recovery=journal, files=[], inventory_sha256=None, last_error=None)
        _write_transaction(transaction_path, document)
    if not payload.is_dir() or payload.is_symlink():
        raise PAFamilyCacheError("PA member recovery payload is missing or indirect")
    # Preflight the whole deletion set before any mutation; no recursive removal.
    for record in removed:
        path = payload / record["name"]
        if path.is_symlink() or (path.exists() and (not path.is_file() or path.stat().st_size != record["bytes"])):
            raise PAFamilyCacheError("PA member recovery target metadata differs")
    for record in removed:
        path = payload / record["name"]
        if path.exists():
            _set_file_writable(path)
            path.unlink()
    journal["complete"] = True
    _write_transaction(transaction_path, document)


def _validate_retained_member_inventory(document: Mapping[str, Any]) -> None:
    """Enforce the precise recovery promise for every retained file, including raw PA."""
    journal = document.get("member_recovery")
    if journal is None:
        return
    if journal["complete"] is not True:
        raise PAFamilyCacheError("PA retained member inventory requires completed member recovery")
    removed = {item["name"] for item in _validate_member_recovery_request(
        journal["request"], document, journal["files"]
    )}
    final = {item["name"]: item for item in document["files"]}
    mismatches = [item["name"] for item in journal["files"]
                  if item["name"] not in removed and final.get(item["name"]) != item]
    if mismatches:
        raise PAFamilyCacheError(
            "PA retained member inventory differs from original recovery journal: " + ", ".join(mismatches)
        )


def _validate_retained_inventory_request(
    request: Mapping[str, Any], document: Mapping[str, Any], records: Sequence[Mapping[str, Any]],
) -> dict[str, dict[str, Any]]:
    """Select only unchanged retained members from the owner's original inventory."""
    fields = {"schema_version", "cache_key", "owner", "inventory_sha256", "names"}
    if not isinstance(request, Mapping) or set(request) != fields:
        raise PAFamilyCacheError("PA retained inventory recovery request fields differ")
    current = validate_direct_inventory(records)
    prior = document.get("member_recovery")
    if (type(request["schema_version"]) is not int or request["schema_version"] != 1
            or request["cache_key"] != document["cache_key"] or request["owner"] != document["owner"]
            or request["inventory_sha256"] != canonical_json_sha256(current)
            or [item["name"] for item in current] != document["filenames"]
            or not isinstance(prior, Mapping) or prior.get("complete") is not True):
        raise PAFamilyCacheError("PA retained inventory recovery authority differs")
    names = request["names"]
    if not isinstance(names, list) or not names or any(not isinstance(name, str) for name in names) or len(set(names)) != len(names):
        raise PAFamilyCacheError("PA retained inventory recovery requires unique explicit names")
    removed = {item["name"] for item in _validate_member_recovery_request(prior["request"], document, prior["files"])}
    original = {item["name"]: item for item in prior["files"]}
    indexed = {item["name"]: item for item in current}
    replacements = {}
    for name in sorted(names):
        if (name in removed or name not in original or name not in indexed
                or original[name] == indexed[name]):
            raise PAFamilyCacheError("PA retained inventory recovery member is not a retained mismatch")
        replacements[name] = original[name]
    return replacements


def _advance_retained_inventory_recovery(
    document: dict[str, Any], transaction_path: Path, payload: Path, request: Mapping[str, Any] | None,
) -> None:
    """Correct only proven transient inventory reads, without touching payload bytes."""
    if request is None:
        return
    if (document["status"] != "building" or document["verification"] is not None
            or document["generation_sha256"] is not None):
        raise PAFamilyCacheError("PA retained inventory recovery requires building without verification or publication")
    journal = document.get("retained_inventory_recovery")
    if journal is not None:
        if request != journal["request"]:
            raise PAFamilyCacheError("PA retained inventory recovery differs from completed request")
        return
    replacements = _validate_retained_inventory_request(request, document, document["files"])
    _validate_prepared_payload_metadata(payload, document["files"])
    scratch = transaction_path.parent / "recovery-scratch"
    scratch.mkdir(exist_ok=True)
    try:
        for name, expected in replacements.items():
            with tempfile.TemporaryDirectory(prefix="retained-inventory-", dir=scratch) as temporary:
                observed = snapshot_immutable_file(payload / name, Path(temporary) / name, expected)
                if observed != expected:
                    raise PAFamilyCacheError("PA retained inventory snapshot differs from original identity")
    except (OSError, ValueError) as exc:
        raise PAFamilyCacheError("PA retained inventory recovery snapshot verification failed") from exc
    finally:
        if scratch.is_dir() and not any(scratch.iterdir()):
            scratch.rmdir()
    prior_files = document["files"]
    records = [replacements.get(item["name"], item) for item in prior_files]
    document.update(
        files=records, inventory_sha256=canonical_json_sha256(records), last_error=None,
        retained_inventory_recovery={"request": dict(request), "prior_files": prior_files,
                                     "verified_records": list(replacements.values())},
    )
    _write_transaction(transaction_path, document)


def _normalize_response_receipt(spec: Mapping[str, Any], names: Sequence[str]) -> dict[str, Any]:
    """Read the two declared recipe versions without rewriting sealed journals."""
    if (not isinstance(spec, Mapping)
            or type(spec.get("schema_version")) is not int or spec["schema_version"] not in (1, 2)):
        raise PAFamilyCacheError("PA response receipt specification fields differ")
    version = spec["schema_version"]
    fields = {"schema_version", "receipt_name", "exporter_path", "exports"}
    if version == 2:
        fields.add("source_location")
    if (set(spec) != fields
            or (version == 2 and spec["source_location"] not in ("payload", "build_scratch"))
            or not isinstance(spec["exports"], list)
            or not isinstance(spec["exporter_path"], str) or not spec["exporter_path"]):
        raise PAFamilyCacheError("PA response receipt specification fields differ")
    source_location = "payload" if version == 1 else spec["source_location"]
    receipt_name = spec["receipt_name"]
    if not isinstance(receipt_name, str) or receipt_name not in names or not receipt_name.endswith(".json"):
        raise PAFamilyCacheError("PA response receipt must name a declared JSON member")
    try:
        exports = _normalize_exports([ResponseExport(**item) for item in spec["exports"]])
    except (TypeError, ValueError) as exc:
        raise PAFamilyCacheError("PA response receipt exports are invalid") from exc
    if any(item.standalone_name not in names
           or (source_location == "payload" and item.source_name not in names)
           or (source_location == "build_scratch" and item.source_name in names)
           for item in exports):
        raise PAFamilyCacheError("PA response receipt export is outside the family")
    normalized = {
        "schema_version": version, "receipt_name": receipt_name,
        "exporter_path": str(Path(spec["exporter_path"]).resolve()),
        "exports": [dict(response_id=item.response_id, source_name=item.source_name,
                         standalone_name=item.standalone_name) for item in exports],
    }
    if version == 2:
        normalized["source_location"] = source_location
    return normalized


def _inventory_with_response_receipt(
    payload: Path, build_scratch: Path, names: Sequence[str], spec: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Seal data once and derive the small receipt from that same byte inventory."""
    if not Path(spec["exporter_path"]).is_file():
        raise PAFamilyCacheError("PA response receipt exporter is missing")
    data_names = [name for name in names if name != spec["receipt_name"]]
    records = _inventory_transaction_payload(payload, data_names)
    source_root = build_scratch if spec.get("source_location", "payload") == "build_scratch" else payload
    sources = (_inventory_transaction_payload(source_root, [item["source_name"] for item in spec["exports"]])
               if source_root == build_scratch else [])
    for record in sources:
        _set_file_read_only(source_root / record["name"])
    for record in records:
        _set_file_read_only(payload / record["name"])
    destination = payload / spec["receipt_name"]
    # An interrupted attempt may have left its unsealed owner-generated receipt.
    # The recipe was journaled before any creation; only that file is replaced.
    if destination.exists():
        _set_file_writable(destination)
        destination.unlink()
    write_standalone_pa_response_set(
        payload, spec["exporter_path"], [ResponseExport(**item) for item in spec["exports"]],
        destination, source_directory=source_root, _owner_inventory=[*records, *sources],
    )
    _flush_writable_source(destination)
    return validate_direct_inventory([*records, *inventory_named_files(payload, [destination.name])])


def _correction_request(request: Mapping[str, Any]) -> dict[str, Any]:
    fields = {"schema_version", "cache_key", "owner", "generation_sha256", "inventory_sha256",
              "member_name", "sealed_sha256", "retained_sha256"}
    if not isinstance(request, Mapping) or set(request) - fields - {"capacity_lease_id", "capacity_lease_owner"} or not fields <= set(request):
        raise PAFamilyCacheError("publication metadata correction request fields differ")
    if request["schema_version"] != 1:
        raise PAFamilyCacheError("publication metadata correction schema differs")
    _family_names([request["member_name"]])
    for field in ("cache_key", "generation_sha256", "inventory_sha256", "sealed_sha256", "retained_sha256"):
        if not isinstance(request[field], str) or not SHA256.fullmatch(request[field]):
            raise PAFamilyCacheError("publication metadata correction digest differs")
    return {field: request[field] for field in sorted(fields)}


def _validate_publication_correction_journal(document: Mapping[str, Any]) -> None:
    journal = document["publication_metadata_correction"]
    fields = {"request", "prior_files", "prior_manifest", "prior_verification", "corrected_files",
              "successor_manifest", "member_metadata", "persisted_sha256", "complete"}
    if not isinstance(journal, dict) or set(journal) != fields or type(journal["complete"]) is not bool:
        raise PAFamilyCacheError("publication metadata correction journal fields differ")
    request = _correction_request(journal["request"])
    if (request["cache_key"] != document["cache_key"] or request["owner"] != document["owner"]
            or document["status"] not in ({"published", "retired"} if journal["complete"] else {"published"})):
        raise PAFamilyCacheError("publication metadata correction owner differs")
    prior = validate_direct_inventory(journal["prior_files"])
    if canonical_json_sha256(prior) != request["inventory_sha256"]:
        raise PAFamilyCacheError("publication metadata correction prior inventory differs")
    old = journal["prior_manifest"]
    if (old.get("files") != prior or old.get("generation_sha256") != request["generation_sha256"]
            or old.get("redundancy", {}).get("algorithm") != NO_REDUNDANCY_ALGORITHM
            or _generation_sha256(request["cache_key"], prior, old.get("redundancy"), old.get("predecessor_generation_sha256")) != request["generation_sha256"]):
        raise PAFamilyCacheError("publication metadata correction prior manifest differs")
    original = document.get("member_recovery")
    if not original or original["complete"] is not True:
        raise PAFamilyCacheError("publication metadata correction requires original retained evidence")
    removed = {item["name"] for item in _validate_member_recovery_request(original["request"], document, original["files"])}
    retained = next((item for item in original["files"] if item["name"] == request["member_name"]), None)
    sealed = next((item for item in prior if item["name"] == request["member_name"]), None)
    if (retained is None or sealed is None or retained["name"] in removed
            or retained["sha256"] != request["retained_sha256"] or sealed["sha256"] != request["sealed_sha256"]
            or retained["sha256"] == sealed["sha256"] or retained["bytes"] != sealed["bytes"]
            or journal["persisted_sha256"] != retained["sha256"]):
        raise PAFamilyCacheError("publication metadata correction is not an unchanged retained member")
    corrected = [retained if item["name"] == retained["name"] else item for item in prior]
    expected = _manifest(request["cache_key"], document["identity"], corrected, old["redundancy"], request["generation_sha256"])
    if journal["corrected_files"] != corrected or journal["successor_manifest"] != expected:
        raise PAFamilyCacheError("publication metadata correction successor differs")
    _validate_retained_member_inventory({**document, "files": corrected})
    expected_files = corrected if journal["complete"] else prior
    expected_generation = expected["generation_sha256"] if journal["complete"] else request["generation_sha256"]
    if document["files"] != expected_files or document["generation_sha256"] != expected_generation or document["verification"] != journal["prior_verification"]:
        raise PAFamilyCacheError("publication metadata correction transaction binding differs")






def _publication_correction_receipt(journal: Mapping[str, Any]) -> dict[str, Any]:
    request = journal["request"]
    return {"schema_version": 1, "role": "simion_pa_publication_metadata_correction", "status": "pass",
            "no_solver_rerun": True, "pa_bytes_written": 0, "request": request,
            "prior_verification": journal["prior_verification"], "prior_inventory_sha256": request["inventory_sha256"],
            "corrected_inventory_sha256": canonical_json_sha256(journal["corrected_files"]),
            "persisted_sha256": journal["persisted_sha256"], "generation_sha256": journal["successor_manifest"]["generation_sha256"],
            "proof": "original retained identity matches current unbuffered bytes; original format verification preserved"}




def _validate_producer_handoff_request(request: Mapping[str, Any]) -> None:
    """Validate the frozen owner records and selected workflow lease format."""
    fields = {"schema_version", "transaction_record", "predecessor_manifest", "stopped_receipt",
              "capacity_lease_id", "capacity_lease_owner"}
    if (not isinstance(request, Mapping) or set(request) != fields or request["schema_version"] != 1
            or any(not isinstance(request[name], str) or not request[name].strip()
                   for name in ("capacity_lease_id", "capacity_lease_owner"))):
        raise PAFamilyCacheError("PA producer handoff request fields differ")
    for name in ("transaction_record", "predecessor_manifest", "stopped_receipt"):
        record = request[name]
        if (not isinstance(record, dict) or not isinstance(record.get("path"), str)
                or type(record.get("bytes")) is not int or record["bytes"] < 0
                or SHA256.fullmatch(str(record.get("sha256", ""))) is None):
            raise PAFamilyCacheError(f"PA producer handoff {name} record differs")






def _missing_transaction_members(
    payload: Path, build_scratch: Path, names: Sequence[str], receipt_spec: Mapping[str, Any] | None,
) -> list[str]:
    """Report incomplete build members without treating presence as verification."""
    actual = _actual_payload_names(payload)
    unexpected = sorted(actual - set(names))
    if unexpected:
        raise PAFamilyCacheError("PA transaction payload has unexpected members: " + ", ".join(unexpected))
    missing = [name for name in names if name not in actual
               and (receipt_spec is None or name != receipt_spec["receipt_name"])]
    if receipt_spec is not None and receipt_spec.get("source_location", "payload") == "build_scratch":
        missing.extend(item["source_name"] for item in receipt_spec["exports"]
                       if not (build_scratch / item["source_name"]).is_file())
    return missing










def release_pa_family_cache_retirement_pin(
    cache_root: str | Path, cache_key: str, expected_generation_sha256: str, *,
    owner: str, retirement_intent: Mapping[str, Any], replacement_evidence: Mapping[str, Any],
    lock_timeout_s: float = 30.0,
) -> TransactionAdvance:
    """Release one PA publication pin after its owner supplies replacement evidence.

    This changes no payload and never authorizes deletion.  Capacity can only
    proceed through the ordinary exact-generation retirement approval later.
    """
    if (not isinstance(cache_key, str) or SHA256.fullmatch(cache_key) is None
            or not isinstance(expected_generation_sha256, str)
            or SHA256.fullmatch(expected_generation_sha256) is None
            or not isinstance(owner, str) or not owner.strip()):
        raise PAFamilyCacheError("PA pin release identity is invalid")
    root = Path(cache_root)
    artifact_root = _artifact_root_for_cache(root)
    if artifact_root is None:
        raise PAFamilyCacheError("PA pin release requires an artifact-root cache")
    evidence_required = {"schema_version", "role", "status", "cache_key", "generation_sha256", "source_path", "source_sha256"}
    intent_required = {"schema_version", "role", "status", "cache_key", "generation_sha256", "owner", "replacement_generation_sha256", "replacement_evidence_sha256"}
    if (not isinstance(replacement_evidence, Mapping) or set(replacement_evidence) != evidence_required
            or replacement_evidence.get("schema_version") != 1
            or replacement_evidence.get("role") != "simion_pa_family_cache_replacement_evidence"
            or replacement_evidence.get("status") != "verified"
            or replacement_evidence.get("cache_key") != cache_key
            or not isinstance(replacement_evidence.get("source_path"), str) or not replacement_evidence["source_path"]
            or any(SHA256.fullmatch(str(replacement_evidence.get(key, ""))) is None for key in ("generation_sha256", "source_sha256"))):
        raise PAFamilyCacheError("PA pin release replacement evidence differs")
    evidence_relative = Path(str(replacement_evidence["source_path"]))
    if evidence_relative.is_absolute() or evidence_relative.drive or any(part in {"", ".", ".."} for part in evidence_relative.parts):
        raise PAFamilyCacheError("PA pin release replacement evidence path differs")
    evidence_path = artifact_root
    for part in evidence_relative.parts:
        evidence_path /= part
        if evidence_path.is_symlink():
            raise PAFamilyCacheError("PA pin release replacement evidence is indirect")
    if not evidence_path.is_file() or file_sha256(evidence_path).upper() != replacement_evidence["source_sha256"].upper():
        raise PAFamilyCacheError("PA pin release replacement evidence identity differs")
    evidence_sha = canonical_json_sha256(dict(replacement_evidence))
    if (not isinstance(retirement_intent, Mapping) or set(retirement_intent) != intent_required
            or retirement_intent.get("schema_version") != 1
            or retirement_intent.get("role") != "simion_pa_family_cache_retirement_intent"
            or retirement_intent.get("status") != "approved"
            or retirement_intent.get("cache_key") != cache_key
            or retirement_intent.get("generation_sha256") != expected_generation_sha256
            or retirement_intent.get("owner") != owner
            or retirement_intent.get("replacement_generation_sha256") != replacement_evidence["generation_sha256"]
            or retirement_intent.get("replacement_evidence_sha256") != evidence_sha
            or SHA256.fullmatch(str(retirement_intent.get("replacement_generation_sha256", ""))) is None
            or retirement_intent["replacement_generation_sha256"] == expected_generation_sha256):
        raise PAFamilyCacheError("PA pin release retirement intent differs")
    transaction = root / TRANSACTION_DIRECTORY / cache_key
    binding = _transaction_ledger_binding(root, cache_key, transaction)
    if binding is None:
        raise PAFamilyCacheError("PA pin release requires a governed artifact ledger")
    with _PAFamilyCacheKeyLock(root, cache_key, lock_timeout_s):
        document = _load_transaction_by_key(transaction / TRANSACTION_NAME, cache_key)
        if (document["status"] != "published" or document["generation_sha256"] != expected_generation_sha256
                or document["owner"] != owner):
            raise PAFamilyCacheError("PA pin release transaction differs")
        intent_sha = canonical_json_sha256(dict(retirement_intent))
        release = {"retirement_intent_sha256": intent_sha, "replacement_evidence_sha256": evidence_sha}
        if document["published_pin_reason"] is None:
            if document.get("pin_release") != release:
                raise PAFamilyCacheError("PA pin release is not the recorded owner release")
        else:
            document["published_pin_reason"] = None
            document["pin_release"] = release
            _write_transaction(transaction / TRANSACTION_NAME, document)
        _record_artifact_cache_state(
            _ArtifactLedgerBinding(artifact_root=binding[0], key_root=binding[2]),
            expected_generation_sha256, "ready",
        )
        return _transaction_progress(document, transaction, transaction / "payload", transaction / "build-scratch", action_required="retire_or_consume")


def approve_pa_family_cache_retirement(
    cache_root: str | Path,
    cache_key: str,
    expected_generation_sha256: str,
    *,
    lock_timeout_s: float = 30.0,
) -> TransactionAdvance:
    """Let capacity retire one exact unpinned generation through its PA owner."""

    if not isinstance(cache_key, str) or SHA256.fullmatch(cache_key) is None:
        raise PAFamilyCacheError("PA cache retirement key identity is invalid")
    if (
        not isinstance(expected_generation_sha256, str)
        or SHA256.fullmatch(expected_generation_sha256) is None
    ):
        raise PAFamilyCacheError("PA cache retirement generation identity is invalid")
    root = Path(cache_root)
    transaction = root / TRANSACTION_DIRECTORY / cache_key
    transaction_path = transaction / TRANSACTION_NAME
    payload = transaction / "payload"
    scratch = transaction / "build-scratch"
    binding = _transaction_ledger_binding(root, cache_key, transaction)
    if binding is None:
        raise PAFamilyCacheError("PA cache retirement requires a governed artifact ledger")

    with _PAFamilyCacheKeyLock(root, cache_key, lock_timeout_s):
        document = _load_transaction_by_key(transaction_path, cache_key)
        if document["generation_sha256"] != expected_generation_sha256:
            raise PAFamilyCacheError("PA cache retirement generation differs")
        if document["status"] not in {"published", "retired"}:
            raise PAFamilyCacheError("only a published PA cache transaction can retire")
        if document["published_pin_reason"] is not None:
            raise PAFamilyCacheError("pinned PA cache transactions cannot retire automatically")

        key_root = root / cache_key
        if document["status"] == "published":
            pointer_path = key_root / POINTER_NAME
            try:
                pointer = json.loads(pointer_path.read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError) as exc:
                raise PAFamilyCacheError("PA cache retirement pointer is unreadable") from exc
            if pointer != {
                "cache_key": cache_key,
                "generation_sha256": expected_generation_sha256,
            }:
                raise PAFamilyCacheError("PA cache retirement target is not current")
            generation = key_root / "generations" / expected_generation_sha256
            names = _family_names(document["filenames"])
            manifest = _validate_sealed_generation_metadata(
                generation,
                expected_cache_key=cache_key,
                expected_filenames=names,
            )
            if manifest["files"] != validate_direct_inventory(document["files"]):
                raise PAFamilyCacheError("PA cache retirement payload identity differs")
            sealed_files = _published_key_inventory(key_root, manifest)
            expected_bytes = sum(int(record["bytes"]) for record in sealed_files)
            if expected_bytes != _key_root_bytes(key_root):
                raise PAFamilyCacheError("PA cache retirement byte count differs")
            manifest_relative = (
                f"generations/{expected_generation_sha256}/{MANIFEST_NAME}"
            )
            manifest_sha256 = next(
                record["sha256"]
                for record in sealed_files
                if record["path"] == manifest_relative
            )
            disposition_id = canonical_json_sha256(
                {
                    "cache_key": cache_key,
                    "generation_sha256": expected_generation_sha256,
                    "manifest_sha256": manifest_sha256,
                    "files": sealed_files,
                }
            )
            disposition = {
                "id": disposition_id,
                "generation": expected_generation_sha256,
                "manifest_sha256": manifest_sha256,
                "files": sealed_files,
            }
        else:
            disposition = document["retirement"]
            sealed_files = disposition["files"]
            expected_bytes = sum(int(record["bytes"]) for record in sealed_files)
            disposition_id = disposition["id"]
            manifest_sha256 = disposition["manifest_sha256"]

        def commit_owner_retirement(approved: dict[str, Any]) -> None:
            if approved != disposition:
                raise PAFamilyCacheError("capacity retirement disposition differs")
            if document["status"] == "retired":
                return
            document["status"] = "retired"
            document["retirement"] = approved
            document["last_error"] = None
            _write_transaction(transaction_path, document)

        artifact_root, _, _ = binding
        try:
            capacity_ledger.approve_published_cache_retirement(
                artifact_root,
                path=key_root,
                expected_identity=expected_generation_sha256,
                expected_bytes=expected_bytes,
                disposition_id=disposition_id,
                manifest_sha256=manifest_sha256,
                files=sealed_files,
                commit_owner_retirement=commit_owner_retirement,
            )
        except (OSError, RuntimeError, ValueError) as exc:
            raise PAFamilyCacheError(
                f"cannot approve PA cache retirement: {key_root}"
            ) from exc
        return _transaction_progress(
            document, transaction, payload, scratch, action_required="complete"
        )






def materialize_pa_family_cache(
    generation_directory: str | Path,
    destination_directory: str | Path,
    *,
    expected_filenames: Sequence[str] | None = None,
    capacity_lease_id: str | None = None,
    capacity_lease_owner: str | None = None,
) -> MaterializedFamily:
    """Copy a validated family into a run-local directory without overwriting it.

    A run's SIMION directory commonly already contains frozen GEM, Lua and
    Fly2 inputs.  Those sidecars are not cache payload and may remain in the
    destination.  Every declared PA filename, however, must be absent before
    publication; this prevents a cache hit from silently mixing two families.
    """

    source = Path(generation_directory)
    repair: CacheRepair | None = None
    try:
        manifest = _validate_sealed_generation_metadata(
            source, expected_filenames=expected_filenames
        )
    except PAFamilyCacheError as original_error:
        try:
            repair = repair_pa_family_cache_generation(source)
        except PAFamilyCacheError as repair_error:
            raise original_error from repair_error
        source = repair.generation_directory
        manifest = validate_pa_family_cache_generation(
            source, expected_filenames=expected_filenames
        )
    _require_managed_pa_consumer_binding(
        source.parents[2],
        manifest,
        capacity_lease_id=capacity_lease_id,
        capacity_lease_owner=capacity_lease_owner,
    )
    destination = Path(destination_directory)
    collisions = [
        record["name"] for record in manifest["files"]
        if (destination / record["name"]).exists()
        or (destination / record["name"]).is_symlink()
    ]
    if collisions:
        raise PAFamilyCacheError(
            "materialization would overwrite existing files: " + ", ".join(collisions)
        )
    try:
        if not destination.exists():
            copied = materialize_direct_inventory(source, destination, manifest["files"])
        else:
            if not destination.is_dir():
                raise ValueError("materialization destination is not a directory")
            temporary = destination.parent / f".{destination.name}.family-{uuid4().hex}"
            moved: list[Path] = []
            try:
                copied = materialize_direct_inventory(source, temporary, manifest["files"])
                for record in manifest["files"]:
                    target = destination / record["name"]
                    os.replace(temporary / record["name"], target)
                    moved.append(target)
            except Exception:
                for target in moved:
                    target.unlink(missing_ok=True)
                raise
            finally:
                if temporary.exists():
                    shutil.rmtree(temporary)
    except ValueError as exc:
        raise PAFamilyCacheError(str(exc)) from exc
    # Consumption updates only the governed LRU timestamp.  The caller must
    # hold an explicit workflow lease if retirement must remain excluded while
    # the private materialization is in use.
    _record_cache_hit(
        source.parents[2], manifest["cache_key"], manifest["generation_sha256"]
    )
    return MaterializedFamily(
        destination.resolve(),
        tuple(copied),
        source.resolve(),
        repair.predecessor_directory if repair is not None else None,
        repair.receipt_path if repair is not None else None,
    )


def _cli_identity(path: Path) -> dict[str, Any]:
    """Read one caller-owned cache identity without adding device semantics."""
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PAFamilyCacheError(f"PA cache identity JSON is unreadable: {path}") from exc
    return _canonical_identity(value)


def _cli_filenames(value: str) -> tuple[str, ...]:
    """Parse an explicit direct-file inventory for the command-line adapter."""
    return _family_names(value.split(","))


def audit_pa_transaction_maintenance(cache_root: str | Path) -> dict[str, int]:
    """Classify recoverable PA transactions without opening their payloads.

    The owner deliberately does not turn a ``build`` result into a solver run.
    A building transaction with members but no verified inventory needs its
    original failed-producer evidence before any retirement path exists.
    """

    root = Path(cache_root)
    directory = root / TRANSACTION_DIRECTORY
    result = {"checked_count": 0, "replayable_count": 0, "awaiting_verification_count": 0,
              "missing_failure_evidence_count": 0, "invalid_count": 0,
              "runtime_ready_count": 0, "runtime_ready_bytes": 0}
    artifact_root = _artifact_root_for_cache(root)
    if artifact_root is not None:
        runtime = capacity_ledger.reconcile_pa_runtime_state(artifact_root)
        result["runtime_ready_count"] = runtime["ready_count"]
        result["runtime_ready_bytes"] = runtime["ready_bytes"]
        result["invalid_count"] += runtime["invalid_count"]
    if not directory.exists():
        return result
    if not directory.is_dir() or directory.is_symlink():
        raise PAFamilyCacheError("PA transaction directory is not a regular directory")
    closed_transactions = True
    transaction_count = 0
    for transaction in sorted(directory.iterdir()):
        if not transaction.is_dir() or transaction.is_symlink() or SHA256.fullmatch(transaction.name) is None:
            result["invalid_count"] += 1
            closed_transactions = False
            continue
        transaction_count += 1
        result["checked_count"] += 1
        try:
            document = _load_transaction_by_key(transaction / TRANSACTION_NAME, transaction.name)
        except PAFamilyCacheError:
            result["invalid_count"] += 1
            closed_transactions = False
            continue
        if document["status"] not in {"published", "retired"}:
            closed_transactions = False
        if document["status"] in {"prepared", "published", "retired"}:
            result["replayable_count"] += 1
        elif document["files"]:
            result["awaiting_verification_count"] += 1
        else:
            # Listing direct member names is metadata-only; their bytes are
            # neither opened nor hashed here.
            payload = transaction / "payload"
            if payload.is_dir() and any(payload.iterdir()):
                result["missing_failure_evidence_count"] += 1
            else:
                result["replayable_count"] += 1
    if artifact_root is not None and transaction_count and closed_transactions:
        # A former aggregate transaction range may predate per-transaction
        # closure.  Once all constituent records are valid and closed, retain
        # the small evidence container as ready without opening PA members.
        ledger = capacity_ledger.load_capacity_ledger(artifact_root)
        _, relative = capacity_ledger.capacity_object_path(artifact_root, directory)
        aggregate = next(
            (item for item in ledger["objects"] if item["path"] == relative), None
        )
        if aggregate is not None and aggregate["status"] != "retired":
            capacity_ledger.record_capacity_object(
                artifact_root, path=directory, object_class="light_evidence",
                bytes_count=_key_root_bytes(directory), status="ready",
                owner=capacity_ledger.PA_CACHE_MANAGER,
            )
    return result


STORE_SCHEMA_VERSION = 3
STORE_KEY_PREFIX = "simion-pa-family-v1:"
STORE_VERIFICATION_NAME = "native_reopen.json"
STORE_VERIFICATION_LOG_NAME = "native_reopen.log"


@dataclass(frozen=True)
class StoreCachePublication:
    disposition: CacheDisposition
    cache_key: str
    store_key: str
    generation_sha256: str
    generation_directory: Path
    asset_id: str
    manifest: dict[str, Any]


def pa_family_store_key(identity: Mapping[str, Any], filenames: Sequence[str]) -> str:
    """Return the Store cache key, including the independent member namespace."""

    cache_key = canonical_pa_family_cache_key(identity)
    slot = canonical_json_sha256({"cache_key": cache_key, "filenames": list(_family_names(filenames))})
    return STORE_KEY_PREFIX + slot


def _store_document(
    identity: Mapping[str, Any], filenames: Sequence[str], records: list[dict[str, Any]],
    verification: Mapping[str, Any], verification_record: Mapping[str, Any],
    verification_log_record: Mapping[str, Any],
    correction: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    cache_key = canonical_pa_family_cache_key(identity)
    inventory_sha256 = canonical_json_sha256(records)
    valid_inventory = {inventory_sha256}
    if correction is not None:
        valid_inventory.add(correction["prior_inventory_sha256"])
    if verification.get("cache_key") != cache_key or verification.get("inventory_sha256") not in valid_inventory:
        raise PAFamilyCacheError("native reopen evidence does not bind the Store PA inventory")
    document = {
        "schema_version": STORE_SCHEMA_VERSION,
        "role": ROLE,
        "cache_key": cache_key,
        "store_key": pa_family_store_key(identity, filenames),
        "identity": _canonical_identity(identity),
        "generation_sha256": _generation_sha256(cache_key, records),
        "filenames": list(_family_names(filenames)),
        "files": records,
        "verification": dict(verification),
        "verification_record": dict(verification_record),
        "verification_log": dict(verification_log_record),
    }
    if correction is not None:
        document["publication_correction"] = dict(correction)
    return document

def validate_store_pa_family_cache(
    generation_directory: str | Path, *, identity: Mapping[str, Any],
    expected_filenames: Sequence[str], verify_payload: bool = True,
) -> dict[str, Any]:
    """Validate a Store asset's exact member identity and native reopen proof."""

    root = Path(generation_directory)
    try:
        manifest = json.loads((root / MANIFEST_NAME).read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise PAFamilyCacheError("Store PA cache manifest is unreadable") from exc
    expected = _store_document(
        identity, expected_filenames, manifest.get("files", []), manifest.get("verification", {}),
        manifest.get("verification_record", {}), manifest.get("verification_log", {}),
        manifest.get("publication_correction"),
    ) if isinstance(manifest, dict) else {}
    if manifest != expected or manifest.get("store_key") != pa_family_store_key(identity, expected_filenames):
        raise PAFamilyCacheError("Store PA cache identity or fields differ")
    expected_fields = {
        "schema_version", "role", "cache_key", "store_key", "identity", "generation_sha256",
        "filenames", "files", "verification", "verification_record", "verification_log",
    }
    if "publication_correction" in manifest:
        expected_fields.add("publication_correction")
    if set(manifest) != expected_fields:
        raise PAFamilyCacheError("Store PA cache manifest fields differ")
    records = validate_direct_inventory(manifest["files"])
    if [row["name"] for row in records] != list(_family_names(expected_filenames)):
        raise PAFamilyCacheError("Store PA cache member namespace differs")
    expected_names = {*manifest["filenames"], MANIFEST_NAME, STORE_VERIFICATION_NAME, STORE_VERIFICATION_LOG_NAME}
    actual_names = {item.name for item in root.iterdir() if item.is_file()}
    if actual_names != expected_names or any(not item.is_file() or item.is_symlink() for item in root.iterdir()):
        raise PAFamilyCacheError("Store PA cache inventory differs")
    for name, record in ((STORE_VERIFICATION_NAME, manifest["verification_record"]),
                         (STORE_VERIFICATION_LOG_NAME, manifest["verification_log"])):
        verify_record("Store PA cache native reopen evidence", dict(record, path=str(root / name)))
    if json.loads((root / STORE_VERIFICATION_NAME).read_text(encoding="utf-8-sig")) != manifest["verification"]:
        raise PAFamilyCacheError("Store PA cache native reopen receipt differs")
    if verify_payload:
        for record in records:
            _verify_payload_record(root, record)
    return manifest


def _store_asset_generation(directory: Path) -> Path:
    nested = directory / "generation"
    return nested if nested.is_dir() else directory


def probe_store_pa_family_cache(
    store, identity: Mapping[str, Any], filenames: Sequence[str],
) -> CacheProbe:
    """Probe only ready Store assets; a missing or modified asset is a cache miss."""

    key = canonical_pa_family_cache_key(identity)
    with store.claim_key(pa_family_store_key(identity, filenames)) as selected:
        if selected is None:
            return CacheProbe(CacheDisposition.MISS, key, detail="no intact Store asset")
        _asset_id, asset_directory = selected
        directory = _store_asset_generation(asset_directory)
        try:
            validate_store_pa_family_cache(directory, identity=identity, expected_filenames=filenames)
        except (OSError, ValueError, PAFamilyCacheError) as exc:
            return CacheProbe(CacheDisposition.CORRUPT, key, directory, str(exc))
        return CacheProbe(CacheDisposition.HIT, key, directory)


def publish_store_pa_family_cache(
    store, identity: Mapping[str, Any], source_directory: str | Path, filenames: Sequence[str],
    verification_evidence: str | Path, *, pin_reason: str | None = None,
) -> StoreCachePublication:
    """Publish one complete verified family through the Store's atomic asset owner."""

    source = Path(source_directory)
    evidence_path = Path(verification_evidence)
    try:
        evidence = json.loads(evidence_path.read_text(encoding="utf-8-sig"))
        output = Path(evidence["verification_output_path"]).resolve(strict=True)
    except (OSError, KeyError, TypeError, json.JSONDecodeError) as exc:
        raise PAFamilyCacheError("Store PA cache native reopen evidence is unreadable") from exc
    existing = probe_store_pa_family_cache(store, identity, filenames)
    if existing.disposition is CacheDisposition.HIT:
        manifest = validate_store_pa_family_cache(
            existing.generation_directory, identity=identity, expected_filenames=filenames,
        )
        with store.claim_key(manifest["store_key"]) as selected:
            if selected is None or _store_asset_generation(selected[1]) != existing.generation_directory:
                raise PAFamilyCacheError("Store PA cache changed during publication reuse")
            asset_id = selected[0]
        return StoreCachePublication(
            CacheDisposition.HIT, existing.cache_key, manifest["store_key"],
            manifest["generation_sha256"], existing.generation_directory, asset_id, manifest,
        )
    if existing.disposition is CacheDisposition.CORRUPT:
        raise PAFamilyCacheError(f"refusing to replace corrupt Store PA asset: {existing.detail}")
    work = store.new_work()
    publication_started = False
    try:
        payload = work / "payload"
        records = _copy_payload(source, payload, filenames)
        for item in payload.iterdir():
            os.replace(item, work / item.name)
        payload.rmdir()
        evidence_record = copy_verified_file(evidence_path, work / STORE_VERIFICATION_NAME)
        log_record = copy_verified_file(output, work / STORE_VERIFICATION_LOG_NAME)
        manifest = _store_document(identity, filenames, records, evidence, evidence_record, log_record)
        _write_json(work / MANIFEST_NAME, manifest)
        publication_started = True
        with store.put_asset_claimed(
            "simion_pa_family", manifest["store_key"], work, retention="cache",
        ) as (asset_id, directory):
            validate_store_pa_family_cache(directory, identity=identity, expected_filenames=filenames)
            if pin_reason is not None:
                if not isinstance(pin_reason, str) or not pin_reason.strip():
                    raise PAFamilyCacheError("Store PA cache pin reason must be nonempty")
                store.pin(asset_id)
        return StoreCachePublication(
            CacheDisposition.PUBLISHED, manifest["cache_key"], manifest["store_key"],
            manifest["generation_sha256"], directory, asset_id, manifest,
        )
    except BaseException:
        if work.exists() and not publication_started:
            store.discard_work(work)
        raise


def materialize_store_pa_family_cache(
    store, identity: Mapping[str, Any], filenames: Sequence[str], destination: str | Path,
) -> MaterializedFamily:
    """Copy the selected exact members while a Store claim prevents collection."""

    with store.claim_key(pa_family_store_key(identity, filenames)) as selected:
        if selected is None:
            raise PAFamilyCacheError("Store PA family is missing or modified")
        _asset_id, asset_directory = selected
        source = _store_asset_generation(asset_directory)
        validate_store_pa_family_cache(source, identity=identity, expected_filenames=filenames)
        target = Path(destination)
        if target.exists():
            raise PAFamilyCacheError("Store PA materialization destination already exists")
        records = _copy_payload(source, target, filenames)
        return MaterializedFamily(target, tuple(records), source)


@contextmanager
def _store_builder_slot(store, identity: Mapping[str, Any], filenames: Sequence[str]):
    from msplatform.execution.file_lock import process_file_lock

    store_key = pa_family_store_key(identity, filenames)
    key_lock = store.root / "control" / ("pa-family-builder-" + hashlib.sha256(store_key.encode()).hexdigest() + ".lock")
    with process_file_lock(key_lock, timeout_seconds=30):
        with store._db() as db:
            rows = db.execute("SELECT id,path,work FROM assets WHERE key=? AND state='publishing'", (store_key,)).fetchall()
        if len(rows) > 1:
            raise PAFamilyCacheError("multiple Store PA builders claim one scientific slot")
        if rows:
            asset_id, relative, work = rows[0]
            if not work.startswith("inplace:"):
                raise PAFamilyCacheError("Store PA builder is not an in-place asset")
            token = work[len("inplace:"):]
            with store._control_lock(token):
                yield asset_id, store.root / relative
            return
        with store.inplace_asset("simion_pa_family", store_key, retention="cache") as (asset_id, directory, _claim, _seal):
            (directory / "payload").mkdir()
            (directory / "build-scratch").mkdir()
            document = {
                "schema_version": 1, "role": TRANSACTION_ROLE, "store_key": store_key,
                "cache_key": canonical_pa_family_cache_key(identity), "identity": _canonical_identity(identity),
                "filenames": list(_family_names(filenames)), "status": "building", "owner": asset_id,
                "files": [], "inventory_sha256": None, "verification": None,
                "generation_sha256": None, "published_pin_reason": None, "retirement": None, "last_error": None,
            }
            _write_transaction(directory / TRANSACTION_NAME, document)
            yield asset_id, directory


def _store_transaction_progress(asset_id: str, directory: Path, document: Mapping[str, Any], action: str, missing=()) -> TransactionAdvance:
    generation = document.get("generation_sha256")
    correction = document.get("publication_metadata_correction", {})
    receipt = Path(correction["receipt"]) if correction.get("store_schema") == 1 and correction.get("complete") else None
    return TransactionAdvance(
        cache_key=str(document["cache_key"]), status=str(document["status"]), action_required=action,
        transaction_directory=directory, build_directory=directory / "payload",
        scratch_directory=directory / "build-scratch", inventory_sha256=document.get("inventory_sha256"),
        generation_sha256=generation, generation_directory=directory / "generation" if generation is not None else None,
        missing_files=tuple(missing), publication_metadata_correction_receipt=receipt,
    )


def correct_store_pa_family_publication(
    store, identity: Mapping[str, Any], filenames: Sequence[str], request: Mapping[str, Any],
) -> TransactionAdvance:
    """Publish a new immutable generation for one retained metadata correction."""

    names = _family_names(filenames)
    normalized = _correction_request(request)
    transaction_path, original = read_store_pa_family_transaction_by_key(store, normalized["cache_key"])
    journal = original.get("publication_metadata_correction")
    if journal is not None:
        if journal.get("store_schema") == 1 and journal["request"] == normalized:
            return _store_transaction_progress(original["owner"], transaction_path.parent, original, "complete")
        raise PAFamilyCacheError("Store PA publication correction differs from completed request")
    asset = transaction_path.parent
    old_generation = asset / "generation"
    old_manifest = validate_store_pa_family_cache(old_generation, identity=identity, expected_filenames=names)
    if (original["owner"] != normalized["owner"] or original["generation_sha256"] != normalized["generation_sha256"]
            or original["inventory_sha256"] != normalized["inventory_sha256"]):
        raise PAFamilyCacheError("Store PA correction authority differs")
    prior = original.get("member_recovery")
    if not isinstance(prior, Mapping) or prior.get("complete") is not True:
        raise PAFamilyCacheError("Store PA correction requires original member recovery")
    sealed = next((row for row in original["files"] if row["name"] == normalized["member_name"]), None)
    retained = next((row for row in prior["files"] if row["name"] == normalized["member_name"]), None)
    if (sealed is None or retained is None or sealed["sha256"] != normalized["sealed_sha256"]
            or retained["sha256"] != normalized["retained_sha256"] or sealed == retained
            or sealed["bytes"] != retained["bytes"]):
        raise PAFamilyCacheError("Store PA correction member proof differs")
    corrected = [retained if row["name"] == retained["name"] else row for row in original["files"]]
    store_key = pa_family_store_key(identity, names)
    with store.inplace_asset("simion_pa_family", store_key, retention="cache") as (asset_id, directory, _claim, seal):
        generation = directory / "generation"
        generation.mkdir()
        for record in corrected:
            observed = snapshot_immutable_file(old_generation / record["name"], generation / record["name"], record)
            if observed != record:
                raise PAFamilyCacheError("Store PA retained payload differs from correction proof")
        for name in (STORE_VERIFICATION_NAME, STORE_VERIFICATION_LOG_NAME):
            copy_verified_file(old_generation / name, generation / name)
        evidence_record = pa_family_inventory(generation, [STORE_VERIFICATION_NAME])[0]
        log_record = pa_family_inventory(generation, [STORE_VERIFICATION_LOG_NAME])[0]
        correction = {
            "prior_asset_id": original["owner"], "prior_inventory_sha256": normalized["inventory_sha256"],
            "member_name": normalized["member_name"], "sealed_sha256": normalized["sealed_sha256"],
            "retained_sha256": normalized["retained_sha256"],
        }
        manifest = _store_document(
            identity, names, corrected, old_manifest["verification"], evidence_record, log_record, correction,
        )
        _write_json(generation / MANIFEST_NAME, manifest)
        _seal_generation_files(generation, manifest)
        receipt = directory / "publication_metadata_correction.json"
        _write_json(receipt, {"schema_version": 1, "role": "simion_pa_publication_metadata_correction", "status": "pass", **correction,
                              "generation_sha256": manifest["generation_sha256"]})
        updated = dict(original)
        member_journal = copy.deepcopy(dict(prior))
        member_journal["request"] = dict(member_journal["request"], owner=asset_id)
        updated.update(
            owner=asset_id, files=corrected, inventory_sha256=canonical_json_sha256(corrected),
            generation_sha256=manifest["generation_sha256"], member_recovery=member_journal,
            publication_metadata_correction={"store_schema": 1, "request": normalized, "prior_asset_id": original["owner"],
                                             "receipt": str(receipt), "complete": True},
        )
        _write_transaction(directory / TRANSACTION_NAME, updated)
        validate_store_pa_family_cache(generation, identity=identity, expected_filenames=names)
        seal()
    if original.get("published_pin_reason") is not None:
        store.pin(asset_id)
    return _store_transaction_progress(asset_id, directory, updated, "complete")


def advance_store_pa_family_transaction(
    store, identity: Mapping[str, Any], filenames: Sequence[str], *,
    verification_evidence: Mapping[str, Any] | None = None,
    response_receipt: Mapping[str, Any] | None = None,
    member_recovery: Mapping[str, Any] | None = None,
    retained_inventory_recovery: Mapping[str, Any] | None = None,
    publication_metadata_correction: Mapping[str, Any] | None = None,
    published_pin_reason: str | None = None,
) -> TransactionAdvance:
    """Advance a resumable PA build while Store remains the sole lifecycle owner."""

    names = _family_names(filenames)
    receipt = None if response_receipt is None else _normalize_response_receipt(response_receipt, names)
    if receipt is not None and receipt["schema_version"] != 2:
        raise PAFamilyCacheError("new PA response receipt recipes require schema_version 2")
    if published_pin_reason is not None and (not isinstance(published_pin_reason, str) or not published_pin_reason.strip()):
        raise PAFamilyCacheError("Store PA pin reason must be nonempty")
    if publication_metadata_correction is not None:
        return correct_store_pa_family_publication(store, identity, names, publication_metadata_correction)
    existing = probe_store_pa_family_cache(store, identity, names)
    if existing.disposition is CacheDisposition.HIT:
        asset = existing.generation_directory.parent if existing.generation_directory.name == "generation" else existing.generation_directory
        document = _load_transaction(asset / TRANSACTION_NAME, cache_key=existing.cache_key, identity=identity, filenames=names)
        return _store_transaction_progress(document["owner"], asset, document, "complete")
    if existing.disposition is CacheDisposition.CORRUPT:
        raise PAFamilyCacheError(f"Store PA cache is corrupt: {existing.detail}")
    with _store_builder_slot(store, identity, names) as (asset_id, directory):
        transaction_path = directory / TRANSACTION_NAME
        document = _load_transaction(transaction_path, cache_key=canonical_pa_family_cache_key(identity), identity=identity, filenames=names)
        if document["owner"] != asset_id:
            raise PAFamilyCacheError("Store PA builder owner differs")
        if published_pin_reason is not None:
            if document["published_pin_reason"] not in {None, published_pin_reason}:
                raise PAFamilyCacheError("Store PA builder pin reason differs")
            document["published_pin_reason"] = published_pin_reason
            _write_transaction(transaction_path, document)
        payload = directory / "payload"
        scratch = directory / "build-scratch"
        if document["status"] == "building":
            if receipt is not None:
                registered = document.get("response_receipt")
                if registered is not None:
                    if registered != receipt:
                        raise PAFamilyCacheError("PA response receipt recipe differs from Store builder")
                elif document["files"]:
                    raise PAFamilyCacheError("PA response receipt recipe cannot be added after inventory")
                else:
                    document["response_receipt"] = receipt
                    _write_transaction(transaction_path, document)
            _advance_member_recovery(document, transaction_path, payload, member_recovery)
            _advance_retained_inventory_recovery(document, transaction_path, payload, retained_inventory_recovery)
            receipt = document.get("response_receipt")
            if not document["files"]:
                payload.mkdir(exist_ok=True)
                scratch.mkdir(exist_ok=True)
                missing = _missing_transaction_members(payload, scratch, names, receipt)
                if missing:
                    return _store_transaction_progress(asset_id, directory, document, "build", missing)
                records = (_inventory_transaction_payload(payload, names) if receipt is None else
                           _inventory_with_response_receipt(payload, scratch, names, receipt))
                for record in records:
                    _set_file_read_only(payload / record["name"])
                document.update(files=records, inventory_sha256=canonical_json_sha256(records), last_error=None)
                _write_transaction(transaction_path, document)
            if verification_evidence is None:
                return _store_transaction_progress(asset_id, directory, document, "verify")
            _validate_retained_member_inventory(document)
            document["verification"] = _validate_verification_evidence(
                verification_evidence, cache_key=document["cache_key"], inventory_sha256=document["inventory_sha256"],
            )
            document["status"] = "prepared"
            _write_transaction(transaction_path, document)
        if document["status"] == "prepared":
            _validate_retained_member_inventory(document)
            evidence = _validate_verification_evidence(
                document["verification"], cache_key=document["cache_key"], inventory_sha256=document["inventory_sha256"],
            )
            if verification_evidence is not None and evidence != _validate_verification_evidence(
                verification_evidence, cache_key=document["cache_key"], inventory_sha256=document["inventory_sha256"],
            ):
                raise PAFamilyCacheError("Store PA verification evidence differs")
            generation = directory / "generation"
            if not generation.exists():
                source_evidence = directory / "native-reopen-source.json"
                _write_json(source_evidence, evidence)
                def copy_evidence(source: Path, destination: Path) -> dict[str, Any]:
                    if destination.exists():
                        if (source.stat().st_size != destination.stat().st_size
                                or file_sha256(source) != file_sha256(destination)):
                            raise PAFamilyCacheError("Store PA persisted verification evidence differs")
                        return dict(pa_family_inventory(destination.parent, [destination.name])[0], name=destination.name)
                    return dict(copy_verified_file(source, destination), name=destination.name)
                evidence_record = copy_evidence(source_evidence, payload / STORE_VERIFICATION_NAME)
                source_evidence.unlink()
                log_record = copy_evidence(Path(evidence["verification_output_path"]), payload / STORE_VERIFICATION_LOG_NAME)
                manifest = _store_document(identity, names, document["files"], evidence, evidence_record, log_record)
                manifest_path = payload / MANIFEST_NAME
                if manifest_path.exists():
                    if json.loads(manifest_path.read_text(encoding="utf-8-sig")) != manifest:
                        raise PAFamilyCacheError("Store PA persisted generation manifest differs")
                else:
                    _write_json(manifest_path, manifest)
                for name in (STORE_VERIFICATION_NAME, STORE_VERIFICATION_LOG_NAME):
                    _set_file_read_only(payload / name)
                _seal_generation_files(payload, manifest)
                document["generation_sha256"] = manifest["generation_sha256"]
                _write_transaction(transaction_path, document)
                os.replace(payload, generation)
            manifest = validate_store_pa_family_cache(generation, identity=identity, expected_filenames=names)
            if manifest["files"] != document["files"]:
                raise PAFamilyCacheError("Store PA generation differs from prepared inventory")
            document["status"] = "published"
            _write_transaction(transaction_path, document)
            if scratch.exists():
                _remove_tree_writable(scratch)
        if document["status"] != "published":
            raise PAFamilyCacheError("Store PA builder state differs")
    store._recover_inplace_asset(asset_id, verify=lambda _path: ("ready", None))
    document = _load_transaction(directory / TRANSACTION_NAME, cache_key=document["cache_key"], identity=identity, filenames=names)
    if document["published_pin_reason"] is not None:
        store.pin(asset_id)
    return _store_transaction_progress(asset_id, directory, document, "complete")


def _store_publication_document(result: StoreCachePublication) -> dict[str, Any]:
    return {
        "disposition": result.disposition.value,
        "cache_key": result.cache_key,
        "store_key": result.store_key,
        "generation_sha256": result.generation_sha256,
        "generation_directory": str(result.generation_directory),
        "asset_id": result.asset_id,
        "files": result.manifest["files"],
    }


def _store_coarse_action(session, *, script: Path, action_arguments: Sequence[str], source_records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Run the reviewed PowerShell scientific action inside its Store stage."""

    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.execution.retention import classify_file

    package = session.declare_file(session.input_dir / "native_action_package.json", "required_evidence")
    write_json_atomic(package, {
        "run_dir": str(session.run_dir), "artifact_run_dir": str(session.artifact_run_dir),
        "input_dir": str(session.input_dir), "result_dir": str(session.result_dir),
        "log_dir": str(session.log_dir), "run_config": str(session.run_config),
        "summary": str(session.artifact_run_dir / "summary.json"),
    })
    package_record = file_record(package, "required_evidence")
    session.add_input("native_action_package", package_record)
    immutable_records = [package_record, file_record(script, "required_evidence"), *source_records]
    immutable_records = list({str(Path(record["path"]).resolve()): record for record in immutable_records}.values())
    def declare_action_files():
        for path in session.artifact_run_dir.rglob("*"):
            if path.is_file() and path.name != "run_manifest.json" and str(path) not in session.file_roles:
                session.declare_file(path, classify_file(path))
        return [path for path in session.artifact_run_dir.rglob("*") if path.is_file() and path.name != "run_manifest.json"]
    try:
        session.run_process(
            "native_action", executable=session.context.powershell_executable,
            arguments=["-NoProfile", "-NonInteractive", "-File", str(script), "-PackagePath", str(package), *action_arguments],
            role="GATE", stage="native_analyzer_coarse_raw", limits=None,
            environment={
                "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": "",
                "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID": "",
                "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE": "",
            },
            immutable_input_records=immutable_records,
        )
    except BaseException as failure:
        failure.failure_output_paths = declare_action_files()
        raise
    outputs = declare_action_files()
    summary = json.loads((session.artifact_run_dir / "summary.json").read_text(encoding="utf-8-sig"))
    return {
        "status": "success" if summary.get("status") == "success" else "failed",
        "summary": summary, "output_paths": outputs,
        "required_output_paths": [session.artifact_run_dir / "summary.json"],
        "retention_preserve_paths": [], "manifest_extra_fields": {},
    }


def run_store_coarse_raw(
    *, store, workspace: Path, python_executable: Path, powershell_executable: Path,
    host_state_path: Path, policy_path: Path, execution_root: Path, script: Path,
    accelerator_contract: Path, accelerator_profile_id: str, run_id: str, simion: Path,
    store_root: Path, artifact_root: Path, contract: Path,
) -> dict[str, Any]:
    """Own the coarse-raw native vertical with the existing managed-stage protocol."""

    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.artifact_retention import load_policy

    with tempfile.TemporaryDirectory(prefix="mrtof-coarse-prepare-") as temporary:
        prepared = Path(temporary)
        identity = prepared / "coarse_raw_identity.json"
        gem = prepared / "mrtof_analyzer.gem"
        subprocess.run([
            str(python_executable), "-I", "-B", "-m", "msplatform.backends.simion.native_analyzer_coarse_raw",
            "--accelerator-component-contract", str(accelerator_contract), "--accelerator-geometry-profile-id", accelerator_profile_id,
            "--contract", str(contract), "--simion-executable", str(simion), "--simion-release", "SIMION 2020",
            "--identity-output", str(identity), "--gem-output", str(gem),
        ], cwd=workspace, check=True, timeout=60)
        plan = json.loads(identity.read_text(encoding="utf-8-sig"))
        estimated = 8
        for dimension in plan["geometry"]["grid_shape"]:
            estimated *= int(dimension)
        context = ExecutionContext(
            workspace=workspace, python_executable=python_executable, powershell_executable=powershell_executable,
            tools={"simion": simion}, host_state_path=host_state_path, policy_path=policy_path,
            execution_root=execution_root,
        )
        policy = load_policy()
        records = [file_record(path, "required_evidence") for path in (accelerator_contract, contract, identity, gem)]
        action_arguments = [
            "-AcceleratorComponentContractPath", str(accelerator_contract),
            "-AcceleratorGeometryProfileId", accelerator_profile_id,
            "-WorkspaceRoot", str(workspace), "-ArtifactRoot", str(artifact_root),
            "-StoreRoot", str(store_root), "-PythonExe", str(python_executable),
            "-RunId", run_id, "-SimionExe", str(simion), "-ContractPath", str(contract),
            "-PreparedIdentityPath", str(identity), "-PreparedGemPath", str(gem),
        ]
        action = partial(_store_coarse_action, script=script, action_arguments=action_arguments, source_records=records)
        return run_managed_stage(
            context, descriptor={"project": "multi_reflection_tof", "mode": "native_analyzer_symmetric_coarse_raw", "software": ["SIMION 2020", "Python 3.11"]},
            run_id=run_id, payload={"store_root": str(store_root)}, committed_new_bytes=2 * estimated + 1048576,
            commitment_inputs=records, retention={"policy_version": policy["schema_version"], "class": policy["default_class"], "reason": None},
            expected_operation_ids=("native_action",), operation_dependencies={}, action=action,
            action_record=file_record(Path(__file__).resolve(), "required_evidence"),
            use_short_execution_path=True, completion_api=no_particle_batch_completion_api,
            artifact_store=store,
        )


def read_store_pa_family_transaction_by_key(store, cache_key: str) -> tuple[Path, dict[str, Any]]:
    """Read the unique atomic Store builder journal for explicit continuation."""

    with store._db() as db:
        rows = db.execute("SELECT id,path FROM assets WHERE path LIKE 'assets/simion_pa_family/%' AND state IN ('publishing','ready') ORDER BY created DESC,id DESC").fetchall()
    matches = []
    for _asset_id, relative in rows:
        path = store.root / relative / TRANSACTION_NAME
        try:
            document = json.loads(path.read_text(encoding="utf-8-sig"))
        except (OSError, json.JSONDecodeError):
            continue
        if document.get("cache_key") == cache_key:
            matches.append((path, document))
    if not matches:
        raise PAFamilyCacheError("explicit Store PA transaction is missing")
    if len(matches) > 1 and matches[0][1].get("publication_metadata_correction", {}).get("complete") is not True:
        raise PAFamilyCacheError("explicit Store PA transaction is ambiguous")
    return matches[0]


def resolve_store_pa_family_generation(store, cache_key: str, generation_sha256: str) -> tuple[str, Path, dict[str, Any]]:
    """Resolve an explicitly identified ready generation under a Store claim."""

    with store._db() as db:
        rows = db.execute("SELECT id,path FROM assets WHERE state='ready' AND path LIKE 'assets/simion_pa_family/%'").fetchall()
    for asset_id, relative in rows:
        with store.claim(asset_id) as asset:
            directory = _store_asset_generation(asset)
            try:
                manifest = json.loads((directory / MANIFEST_NAME).read_text(encoding="utf-8-sig"))
            except (OSError, json.JSONDecodeError):
                continue
            if manifest.get("cache_key") == cache_key and manifest.get("generation_sha256") == generation_sha256:
                validate_store_pa_family_cache(
                    directory, identity=manifest["identity"], expected_filenames=manifest["filenames"],
                )
                return asset_id, directory, manifest
    raise PAFamilyCacheError("Store PA generation is missing or modified")


def run_store_corridor_action(
    *, store, kind: str, request_path: Path, workspace: Path, python_executable: Path,
    powershell_executable: Path, host_state_path: Path, policy_path: Path,
    execution_root: Path, script: Path,
) -> dict[str, Any]:
    """Run one reviewed corridor PowerShell action with its original argument vector."""

    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.owner import run_managed_stage
    from msplatform.execution.artifact_retention import load_policy

    request = json.loads(request_path.read_text(encoding="utf-8-sig"))
    parameters = request["parameters"]
    if request.get("kind") != kind or not isinstance(parameters, dict):
        raise ValueError("corridor action request differs")
    run_id = parameters["RunId"]
    store_root = Path(parameters["StoreRoot"])
    artifact_root = Path(parameters["ArtifactRoot"])
    paths = {script, request_path}
    for value in parameters.values():
        if isinstance(value, str) and value and Path(value).is_file():
            paths.add(Path(value))
    if kind == "native_corridor_pa_family_qualification":
        plan = json.loads(Path(parameters["FrozenInputDirectory"]).joinpath("native_corridor_plan.json").read_text(encoding="utf-8-sig"))
        committed = 4 * int(plan["family_bytes"]) + 1048576
        operation = "run-corridor-qualification"
    else:
        frozen = parameters.get("FrozenInputDirectory", "")
        if frozen:
            plan = json.loads(Path(frozen).joinpath("native_corridor_plan.json").read_text(encoding="utf-8-sig"))
            committed = 4 * int(plan["family_bytes"]) + 1048576
        else:
            coarse = json.loads(Path(parameters["CoarseRawGenerationManifest"]).read_text(encoding="utf-8-sig"))
            committed = 128 * sum(int(row["bytes"]) for row in coarse["files"]) + 1048576
        operation = "run-response-bank"
    arguments = []
    for name, value in parameters.items():
        option = "-" + name
        if isinstance(value, list):
            if value:
                arguments.append(option)
                arguments.extend(str(item) for item in value)
        elif value is not None and value != "":
            arguments.extend([option, str(value)])
    records = [file_record(path.resolve(), "required_evidence") for path in sorted(paths)]
    context = ExecutionContext(
        workspace=workspace, python_executable=python_executable, powershell_executable=powershell_executable,
        tools={"simion": Path(parameters["SimionExe"])}, host_state_path=host_state_path,
        policy_path=policy_path, execution_root=execution_root,
    )
    policy = load_policy()
    action = partial(_store_coarse_action, script=script, action_arguments=arguments, source_records=records)
    result = run_managed_stage(
        context, descriptor={"project": "multi_reflection_tof", "mode": kind, "software": ["SIMION 2020", "Python 3.11"]},
        run_id=run_id, payload={"store_root": str(store_root), "artifact_root": str(artifact_root), "operation": operation},
        committed_new_bytes=committed, commitment_inputs=records,
        retention={"policy_version": policy["schema_version"], "class": policy["default_class"], "reason": None},
        expected_operation_ids=("native_action",), operation_dependencies={}, action=action,
        action_record=file_record(Path(__file__).resolve(), "required_evidence"),
        use_short_execution_path=True, completion_api=no_particle_batch_completion_api, artifact_store=store,
    )
    return result


def _store_main(arguments: Sequence[str]) -> int:
    from msplatform.storage import ArtifactStore

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--action", choices=("store-probe", "store-publish", "store-materialize", "store-advance", "store-resolve-generation", "store-transaction-info", "store-recover", "store-collect", "run-coarse-raw", "run-corridor-qualification", "run-response-bank"), required=True)
    parser.add_argument("--store-root", type=Path, required=True)
    parser.add_argument("--workspace-root", type=Path)
    parser.add_argument("--artifact-root", type=Path)
    parser.add_argument("--python-exe", type=Path)
    parser.add_argument("--powershell-exe", type=Path)
    parser.add_argument("--host-state-path", type=Path)
    parser.add_argument("--policy-path", type=Path)
    parser.add_argument("--execution-root", type=Path)
    parser.add_argument("--entry-script", type=Path)
    parser.add_argument("--accelerator-contract", type=Path)
    parser.add_argument("--accelerator-profile-id")
    parser.add_argument("--run-id")
    parser.add_argument("--simion-exe", type=Path)
    parser.add_argument("--contract", type=Path)
    parser.add_argument("--action-request", type=Path)
    parser.add_argument("--cache-key")
    parser.add_argument("--generation-sha256")
    parser.add_argument("--identity", type=Path)
    parser.add_argument("--filenames")
    parser.add_argument("--source-directory", type=Path)
    parser.add_argument("--destination-directory", type=Path)
    parser.add_argument("--verification-evidence", type=Path)
    parser.add_argument("--response-receipt", type=Path)
    parser.add_argument("--member-recovery", type=Path)
    parser.add_argument("--retained-inventory-recovery", type=Path)
    parser.add_argument("--publication-metadata-correction", type=Path)
    parser.add_argument("--pin-reason")
    parser.add_argument("--target-bytes", type=int, default=0)
    args = parser.parse_args(arguments)
    store = ArtifactStore(args.store_root)
    if args.action == "run-coarse-raw":
        required = {
            "workspace_root": args.workspace_root, "artifact_root": args.artifact_root,
            "python_exe": args.python_exe, "powershell_exe": args.powershell_exe,
            "host_state_path": args.host_state_path, "policy_path": args.policy_path,
            "execution_root": args.execution_root, "entry_script": args.entry_script,
            "accelerator_contract": args.accelerator_contract, "accelerator_profile_id": args.accelerator_profile_id,
            "run_id": args.run_id, "simion_exe": args.simion_exe, "contract": args.contract,
        }
        missing = [name for name, value in required.items() if value is None]
        if missing:
            parser.error("run-coarse-raw requires " + ", ".join(missing))
        document = run_store_coarse_raw(
            store=store, workspace=args.workspace_root, python_executable=args.python_exe,
            powershell_executable=args.powershell_exe, host_state_path=args.host_state_path,
            policy_path=args.policy_path, execution_root=args.execution_root, script=args.entry_script,
            accelerator_contract=args.accelerator_contract, accelerator_profile_id=args.accelerator_profile_id,
            run_id=args.run_id, simion=args.simion_exe, store_root=args.store_root,
            artifact_root=args.artifact_root, contract=args.contract,
        )
    elif args.action in {"run-corridor-qualification", "run-response-bank"}:
        required = [args.workspace_root, args.python_exe, args.powershell_exe, args.host_state_path,
                    args.policy_path, args.execution_root, args.entry_script, args.action_request]
        if any(value is None for value in required):
            parser.error("managed corridor action requires its complete execution context and request")
        document = run_store_corridor_action(
            store=store, kind="native_corridor_pa_family_qualification" if args.action == "run-corridor-qualification" else "native_corridor_detached_response_bank",
            request_path=args.action_request, workspace=args.workspace_root, python_executable=args.python_exe,
            powershell_executable=args.powershell_exe, host_state_path=args.host_state_path,
            policy_path=args.policy_path, execution_root=args.execution_root, script=args.entry_script,
        )
    elif args.action == "store-transaction-info":
        if args.cache_key is None:
            parser.error("transaction info requires cache key")
        path, transaction = read_store_pa_family_transaction_by_key(store, args.cache_key)
        document = {"transaction_path": str(path), "transaction_directory": str(path.parent), "transaction": transaction}
    elif args.action == "store-resolve-generation":
        if args.cache_key is None or args.generation_sha256 is None:
            parser.error("generation resolution requires cache key and generation SHA-256")
        asset_id, directory, manifest = resolve_store_pa_family_generation(store, args.cache_key, args.generation_sha256)
        document = {"asset_id": asset_id, "generation_directory": str(directory),
                    "manifest_path": str(directory / MANIFEST_NAME), "files": manifest["files"]}
    elif args.action == "store-recover":
        document = {"recovered": store.recover_publications()}
    elif args.action == "store-collect":
        document = store.collect(args.target_bytes)
    else:
        if args.identity is None or args.filenames is None:
            parser.error("Store cache operation requires identity and filenames")
        identity = _cli_identity(args.identity)
        filenames = _cli_filenames(args.filenames)
        if args.action == "store-probe":
            result = probe_store_pa_family_cache(store, identity, filenames)
            generation_sha256 = None
            if result.disposition is CacheDisposition.HIT:
                generation_sha256 = validate_store_pa_family_cache(
                    result.generation_directory, identity=identity, expected_filenames=filenames,
                )["generation_sha256"]
            document = {
                "disposition": result.disposition.value, "cache_key": result.cache_key,
                "store_key": pa_family_store_key(identity, filenames),
                "generation_sha256": generation_sha256,
                "generation_directory": str(result.generation_directory) if result.generation_directory else None,
                "detail": result.detail,
            }
        elif args.action == "store-advance":
            evidence = json.loads(args.verification_evidence.read_text(encoding="utf-8-sig")) if args.verification_evidence else None
            receipt = json.loads(args.response_receipt.read_text(encoding="utf-8-sig")) if args.response_receipt else None
            recovery = json.loads(args.member_recovery.read_text(encoding="utf-8-sig")) if args.member_recovery else None
            retained = json.loads(args.retained_inventory_recovery.read_text(encoding="utf-8-sig")) if args.retained_inventory_recovery else None
            correction = json.loads(args.publication_metadata_correction.read_text(encoding="utf-8-sig")) if args.publication_metadata_correction else None
            result = advance_store_pa_family_transaction(
                store, identity, filenames, verification_evidence=evidence, response_receipt=receipt,
                member_recovery=recovery, retained_inventory_recovery=retained,
                publication_metadata_correction=correction, published_pin_reason=args.pin_reason,
            )
            document = {
                "cache_key": result.cache_key, "status": result.status, "action_required": result.action_required,
                "owner": json.loads((result.transaction_directory / TRANSACTION_NAME).read_text(encoding="utf-8-sig"))["owner"],
                "transaction_directory": str(result.transaction_directory), "build_directory": str(result.build_directory),
                "scratch_directory": str(result.scratch_directory), "inventory_sha256": result.inventory_sha256,
                "generation_sha256": result.generation_sha256,
                "generation_directory": str(result.generation_directory) if result.generation_directory else None,
                "missing_files": list(result.missing_files),
                "publication_metadata_correction_receipt": str(result.publication_metadata_correction_receipt) if result.publication_metadata_correction_receipt else None,
            }
        elif args.action == "store-publish":
            if args.source_directory is None or args.verification_evidence is None:
                parser.error("Store publication requires source and native reopen evidence")
            result = publish_store_pa_family_cache(
                store, identity, args.source_directory, filenames, args.verification_evidence,
                pin_reason=args.pin_reason,
            )
            document = _store_publication_document(result)
        else:
            if args.destination_directory is None:
                parser.error("Store materialization requires a destination")
            result = materialize_store_pa_family_cache(store, identity, filenames, args.destination_directory)
            document = {
                "disposition": "materialized", "cache_key": canonical_pa_family_cache_key(identity),
                "generation_directory": str(result.source_generation_directory),
                "destination_directory": str(result.destination_directory), "files": list(result.files),
            }
    print(json.dumps(document, ensure_ascii=False, sort_keys=True))
    return 0


def main(arguments: Sequence[str] | None = None) -> int:
    """Expose historical read/copy operations and explicit Store cache operations."""
    selected = list(sys.argv[1:] if arguments is None else arguments)
    if "--action" in selected and (
        selected[selected.index("--action") + 1].startswith("store-")
        or selected[selected.index("--action") + 1] in {"run-coarse-raw", "run-corridor-qualification", "run-response-bank"}
    ):
        return _store_main(selected)

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--action", choices=("probe", "materialize"), required=True)
    parser.add_argument("--cache-root", required=True, type=Path)
    parser.add_argument("--identity", required=True, type=Path)
    parser.add_argument("--filenames", required=True, help="comma-separated direct PA-family filenames")
    parser.add_argument("--destination-directory", type=Path)
    parser.add_argument("--capacity-lease-id")
    parser.add_argument("--capacity-lease-owner")
    parser.add_argument("--lock-timeout-s", type=float, default=30.0)
    args = parser.parse_args(arguments)
    identity = _cli_identity(args.identity)
    filenames = _cli_filenames(args.filenames)
    if args.action != "materialize" and (
        args.capacity_lease_id is not None or args.capacity_lease_owner is not None
    ):
        parser.error("capacity lease identity is accepted only by materialize")

    if args.action == "probe":
        if args.destination_directory is not None:
            parser.error("probe does not accept a destination")
        result = probe_pa_family_cache(args.cache_root, identity, expected_filenames=filenames)
        document = {
            "disposition": result.disposition.value, "cache_key": result.cache_key,
            "generation_sha256": result.generation_directory.name if result.generation_directory else None,
            "generation_directory": str(result.generation_directory) if result.generation_directory else None,
            "detail": result.detail,
        }
    else:
        if args.destination_directory is None:
            parser.error("materialize requires a destination")
        probe = ensure_pa_family_cache(
            args.cache_root, identity, expected_filenames=filenames, lock_timeout_s=args.lock_timeout_s,
        )
        if probe.disposition is not CacheDisposition.HIT or probe.generation_directory is None:
            raise PAFamilyCacheError(
                f"cannot materialize PA cache {probe.cache_key}: {probe.disposition.value}: {probe.detail}"
            )
        result = materialize_pa_family_cache(
            probe.generation_directory, args.destination_directory, expected_filenames=filenames,
            capacity_lease_id=args.capacity_lease_id, capacity_lease_owner=args.capacity_lease_owner,
        )
        document = {
            "disposition": "materialized", "cache_key": probe.cache_key,
            "generation_directory": str(result.source_generation_directory),
            "destination_directory": str(result.destination_directory), "files": list(result.files),
        }
    print(json.dumps(document, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
