"""SIMION PA family byte/record codecs; no cache selection or lifecycle owner."""
from __future__ import annotations
from dataclasses import dataclass
from enum import Enum
import json
from pathlib import Path
import re
import stat
from typing import Any, Mapping, Sequence
from msplatform.io.file_identity import canonical_json_sha256, file_sha256
from msplatform.io.manifest_records import verify_record
from msplatform.execution.cache_generation import (
    inventory_named_files, validate_direct_inventory, verify_immutable_payload_record,
)
from msplatform.contracts.immutable_pa_parity import (
    ALGORITHM as PARITY_ALGORITHM,
    MANIFEST_FILENAME as PARITY_MANIFEST_NAME,
)
from msplatform.adapters.simion.standalone_pa_response_set import (
    ResponseExport, _normalize_exports,
)
from msplatform.adapters.simion.pa_identity import (
    PAFamilyCacheError, _canonical_identity, canonical_pa_family_cache_key,
)

SCHEMA_VERSION = 2
LEGACY_SCHEMA_VERSION = 1
ROLE = "simion_pa_family_cache"
MANIFEST_NAME = "cache_manifest.json"
POINTER_NAME = "current_generation.json"
TRANSACTION_DIRECTORY = ".transactions"
TRANSACTION_NAME = "transaction.json"
LOCK_DIRECTORY = ".locks"
RECOVERY_DIRECTORY = "recovery"
TRANSACTION_ROLE = "simion_pa_family_cache_transaction"
VERIFICATION_EVIDENCE_ROLE = "simion_pa_family_verification"
TRANSACTION_STATES = {"building", "prepared", "published", "retired"}
SHA256 = re.compile(r"^[0-9A-F]{64}$")
NO_REDUNDANCY_ALGORITHM = "none_reconstructible"
STORE_SCHEMA_VERSION = 3
STORE_KEY_PREFIX = "simion-pa-family-v1:"
STORE_VERIFICATION_NAME = "native_reopen.json"
STORE_VERIFICATION_LOG_NAME = "native_reopen.log"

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
class StoreCachePublication:
    disposition: CacheDisposition
    cache_key: str
    store_key: str
    generation_sha256: str
    generation_directory: Path
    asset_id: str
    manifest: dict[str, Any]

def _verify_payload_record(root: Path, record: Mapping[str, Any]) -> None:
    """Preserve the PA-family error contract around shared byte verification."""
    try:
        verify_immutable_payload_record(root, record)
    except ValueError as exc:
        raise PAFamilyCacheError(str(exc)) from exc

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

def validate_pa_family_cache_generation(
    generation_directory: str | Path,
    *,
    expected_cache_key: str | None = None,
    expected_filenames: Sequence[str] | None = None,
    verify_payload: bool = True,
    require_publication_pin: bool = False,
) -> dict[str, Any]:
    """Fail closed unless a generation's manifest and exact payload inventory agree.

    Historical manifests do not establish current Store ownership.
    ``require_publication_pin`` is refused; current runtimes use the Store owner.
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
        raise PAFamilyCacheError("recorded flat PA families cannot authorize a current native runtime")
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

def _validate_producer_record(producer: object) -> None:
    if (not isinstance(producer, dict)
            or set(producer) != {"run_config_path", "run_config_sha256"}
            or not isinstance(producer["run_config_path"], str)
            or not Path(producer["run_config_path"]).is_absolute()
            or SHA256.fullmatch(str(producer["run_config_sha256"])) is None):
        raise PAFamilyCacheError("PA transaction producer provenance differs")

def read_pa_transaction_metadata(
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
