"""Verify artifact v2 structure; hash large formal assets only when requested."""

from __future__ import annotations

import hashlib
import json
import math
import re
import stat
from pathlib import Path

from msplatform.execution import capacity_protection as protection
from msplatform.execution import capacity_ledger
from msplatform.execution.artifact_retention import validate_retention
from msplatform.execution.artifact_cache_contract import (
    INTEGRATION_CACHE_ROLES,
)

from msplatform.contracts.artifact_naming import (
    validate_archive_id,
    validate_formal_asset_name,
    validate_run_id,
    validate_task_id,
)

from msplatform.io.file_identity import file_sha256
from msplatform.execution.execution_aliases import execution_alias_root_is_valid

from msplatform.execution.cache_generation import (
    generation_input as cache_generation_input,
    generation_sha256,
)
from msplatform.io.immutable_inventory import payload_sha256

from msplatform.execution.artifact_identity_archive import (
    READ_ONLY_IDENTITY_POLICY,
    historical_project_identities,
    validate_identity_archive_manifest,
    validate_plan,
    validate_pruning_journal,
    verify_pruned_inventory,
)


ALLOWED_PROJECT_ENTRIES = {
    "00_README.txt",
    "formal",
    "runs",
    "archive",
    "scratch",
    "cache",
}
ALLOWED_ARTIFACT_ROOT_ENTRIES = {"common", "projects", "components", "assemblies", "platform"}
REQUIRED_RUN_FILES = {"run_config.json", "summary.json", "run_manifest.json"}
CACHE_SHA256 = re.compile(r"[A-Fa-f0-9]{64}")


def verify_record(root: Path, record: dict, verify_hashes: bool) -> Path:
    relative = Path(record["path"])
    if relative.is_absolute():
        raise AssertionError(f"manifest path must be relative: {relative}")
    path = (root / relative).resolve()
    path.relative_to(root.resolve())
    if not path.is_file():
        raise AssertionError(f"manifest file is missing: {path}")
    if path.stat().st_size != int(record["bytes"]):
        raise AssertionError(f"manifest byte count differs: {path}")
    if verify_hashes and file_sha256(path) != record["sha256"]:
        raise AssertionError(f"manifest SHA-256 differs: {path}")
    return path


def verify_integration_cache_entry(
    entry: Path,
    *,
    expected_role: str,
    expected_key: str,
    expected_project_id: str,
    verify_hashes: bool = True,
) -> dict:
    """Verify one reusable integration PA cache entry and its full inventory."""

    if CACHE_SHA256.fullmatch(expected_key) is None:
        raise AssertionError("cache key is not a SHA-256 identity")
    manifest_path = entry / "cache_manifest.json"
    if not manifest_path.is_file():
        raise AssertionError(f"{entry}: reusable cache manifest is missing")
    if any(not item.is_file() for item in entry.iterdir()):
        raise AssertionError(f"{entry}: reusable cache contains a non-file entry")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    identity = manifest.get("identity", {})
    key_input = manifest.get("cache_key_input")
    solver = identity.get("solver", {}) if isinstance(identity, dict) else {}
    critical_options = (
        identity.get("critical_options", {}) if isinstance(identity, dict) else {}
    )
    if (
        manifest.get("schema_version") != 3
        or manifest.get("role") != expected_role
        or manifest.get("cache_key") != expected_key
        or identity.get("schema_version") != 2
        or identity.get("role") != expected_role
        or identity.get("project_id") != expected_project_id
        or solver.get("name") != "SIMION"
        or not isinstance(solver.get("product_version"), str)
        or not solver.get("product_version")
        or CACHE_SHA256.fullmatch(str(solver.get("executable_sha256", ""))) is None
        or not isinstance(critical_options, dict)
        or not critical_options
        or not isinstance(key_input, str)
        or CACHE_SHA256.fullmatch(str(manifest.get("payload_sha256", ""))) is None
        or CACHE_SHA256.fullmatch(str(manifest.get("generation_sha256", ""))) is None
        or not isinstance(manifest.get("generation_input"), str)
    ):
        raise AssertionError(f"{entry}: reusable cache identity differs")
    try:
        key_input_identity = json.loads(key_input)
    except json.JSONDecodeError as exc:
        raise AssertionError(f"{entry}: cache key input is invalid JSON") from exc
    derived_key = hashlib.sha256(key_input.encode("utf-8")).hexdigest()
    if derived_key != expected_key or key_input_identity != identity:
        raise AssertionError(f"{entry}: cache key does not bind its identity")
    records = manifest.get("files")
    if not isinstance(records, list) or not records:
        raise AssertionError(f"{entry}: reusable cache inventory is incomplete")
    expected = {"cache_manifest.json"}
    for record in records:
        name = record.get("name") if isinstance(record, dict) else None
        if not isinstance(name, str) or Path(name).name != name:
            raise AssertionError(f"{entry}: invalid cache filename")
        if name in expected:
            raise AssertionError(f"{entry}: duplicate cache filename")
        expected.add(name)
        verify_record(entry, {**record, "path": name}, verify_hashes)
    actual = {item.name for item in entry.iterdir() if item.is_file()}
    if actual != expected:
        raise AssertionError(f"{entry}: reusable cache inventory differs")
    payload = actual - {"cache_manifest.json"}
    payload_digest = payload_sha256(records)
    if payload_digest != manifest["payload_sha256"].lower():
        raise AssertionError(f"{entry}: cache payload identity differs")
    try:
        generation_input = json.loads(manifest["generation_input"])
    except json.JSONDecodeError as exc:
        raise AssertionError(f"{entry}: generation input is invalid JSON") from exc
    if generation_input != {
        "schema_version": 1,
        "cache_key": expected_key,
        "payload_sha256": payload_digest,
        "provider_run_id": manifest.get("provider_run_id"),
    }:
        raise AssertionError(f"{entry}: generation input differs")
    expected_generation_input = cache_generation_input(
        expected_key, payload_digest, manifest.get("provider_run_id")
    )
    actual_generation_sha256 = generation_sha256(manifest["generation_input"])
    if (
        manifest["generation_input"] != expected_generation_input
        or actual_generation_sha256 != manifest["generation_sha256"].lower()
        or entry.name != actual_generation_sha256
    ):
        raise AssertionError(f"{entry}: generation path differs from immutable identity")
    upstream_solution_ids: list[int] | None = None
    if expected_role == "simion_single_flight_upstream_bridge_pa_cache":
        declared_solution_ids = critical_options.get("solution_ids")
        if (
            not isinstance(declared_solution_ids, list)
            or not declared_solution_ids
            or any(
                not isinstance(electrode, int)
                or isinstance(electrode, bool)
                or electrode < 0
                for electrode in declared_solution_ids
            )
            or declared_solution_ids
            != list(range(declared_solution_ids[-1] + 1))
        ):
            raise AssertionError(f"{entry}: reusable cache solution identity differs")
        upstream_solution_ids = declared_solution_ids
    required_by_role = {
        "simion_single_flight_frontend_pa_cache": {
            "frontend.gem", "frontend.pa#", "frontend.pa0"
        },
        "simion_single_flight_upstream_bridge_pa_cache": {
            "upstream_bridge.gem",
            "upstream_bridge.pa#",
            "basis_build.json",
            "refinement_complete.json",
            *(
                f"upstream_bridge.pa{electrode}"
                for electrode in upstream_solution_ids or ()
            ),
        },
        "simion_single_flight_connector_collision_pa_cache": {
            "connector_collision.gem",
            "connector_collision.pa0",
        },
        "simion_single_flight_accelerator_main_pa_cache": {
            "accelerator_main.gem",
            "accelerator_main.pa#",
            "accelerator_main.pa+",
            "accelerator_main.pa0",
            "basis_build.json",
            "refinement_complete.json",
            *(f"accelerator_main.pa{electrode}" for electrode in range(36, 44)),
        },
        "simion_single_flight_accelerator_entrance_local_pa_cache": {
            "accelerator_entrance_local.gem",
            "accelerator_entrance_local.pa#",
            "accelerator_entrance_local.pa+",
            "accelerator_entrance_local.pa0",
            "basis_build.json",
            "refinement_complete.json",
            *(f"accelerator_entrance_local.pa{electrode}" for electrode in range(36, 44)),
        },
        "simion_single_flight_accelerator_entrance_zone_collision_pa_cache": {
            "accelerator_main.gem",
            "accelerator_main.pa0",
        },
        "simion_accelerator_overlay_pa_cache": {
            "accelerator_overlay.gem",
            "accelerator_overlay.pa#",
            "basis_build.json",
            *(f"accelerator_overlay.pa{electrode}" for electrode in range(20)),
        },
        "simion_accelerator_entrance_overlay_pa_cache": {
            "accelerator_entrance_overlay.gem",
            "accelerator_entrance_overlay.pa#",
            "basis_build.json",
            *(f"accelerator_entrance_overlay.pa{electrode}" for electrode in range(20)),
        },
        "simion_accelerator_intermediate_overlay_pa_cache": {
            "accelerator_intermediate_overlay.gem",
            "accelerator_intermediate_overlay.pa#",
            "basis_build.json",
            *(f"accelerator_intermediate_overlay.pa{electrode}" for electrode in range(20)),
        },
        "simion_oatof_flight_tube_pa_cache": {
            "flight_tube_ground.pa#", "flight_tube_ground.pa0"
        },
        "simion_oatof_reflectron_pa_cache": {
            "reflectron.pa#", "reflectron.pa0", "reflectron.pa1"
        },
    }
    required = required_by_role.get(expected_role)
    if required is None or not required.issubset(payload):
        raise AssertionError(f"{entry}: reusable cache PA family is incomplete")
    if upstream_solution_ids is not None:
        declared_family = {
            f"upstream_bridge.pa{electrode}" for electrode in upstream_solution_ids
        }
        actual_family = {
            name
            for name in payload
            if re.fullmatch(r"upstream_bridge\.pa\d+", name) is not None
        }
        if actual_family != declared_family:
            raise AssertionError(f"{entry}: reusable cache solution inventory differs")
    return manifest


def _verify_integration_content_caches(
    project: Path, cache: Path, verify_hashes: bool
) -> None:
    """Verify registered integration PA entries, including visible legacy entries."""

    generation_only_roots = {
        "simion_single_flight_upstream_bridge",
        "simion_single_flight_connector_collision",
        "simion_single_flight_accelerator_main",
        "simion_single_flight_accelerator_entrance_local",
        "simion_single_flight_accelerator_entrance_zone_collision",
    }
    for cache_name, required_name in (
        ("simion_accelerator_overlay", "accelerator_overlay.pa0"),
        ("simion_oatof_downstream_pa", None),
        ("simion_single_flight_frontend", "frontend.pa0"),
        ("simion_single_flight_upstream_bridge", None),
        ("simion_single_flight_connector_collision", None),
        ("simion_single_flight_accelerator_main", None),
        ("simion_single_flight_accelerator_entrance_local", None),
        ("simion_single_flight_accelerator_entrance_zone_collision", None),
    ):
        content_root = cache / cache_name
        if not content_root.exists():
            continue
        for entry in content_root.iterdir():
            if not entry.is_dir() or re.fullmatch(r"[a-f0-9]{64}", entry.name) is None:
                raise AssertionError(f"{entry}: invalid content-addressed cache entry")
            pointer_path = entry / "current_generation.json"
            if pointer_path.is_file():
                pointer = json.loads(pointer_path.read_text(encoding="utf-8-sig"))
                generation = str(pointer.get("generation_sha256", ""))
                if (
                    pointer.get("schema_version") != 1
                    or pointer.get("cache_key") != entry.name
                    or re.fullmatch(r"[a-f0-9]{64}", generation) is None
                    or pointer.get("generation_relative_path") != f"generations/{generation}"
                ):
                    raise AssertionError(f"{entry}: cache generation pointer differs")
                generation_root = entry / "generations"
                if not generation_root.is_dir():
                    raise AssertionError(f"{entry}: cache generations are missing")
                generations = [item for item in generation_root.iterdir() if item.is_dir()]
                if not generations or any(
                    re.fullmatch(r"[a-f0-9]{64}", item.name) is None for item in generations
                ):
                    raise AssertionError(f"{entry}: cache generation layout differs")
                selected = generation_root / generation
                manifest_path = selected / "cache_manifest.json"
                manifest = (
                    json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                    if manifest_path.is_file()
                    else None
                )
                if not isinstance(manifest, dict) or manifest.get("schema_version") != 3:
                    raise AssertionError(f"{entry}: active cache generation is invalid")
                role = str(manifest.get("role", ""))
                if role not in INTEGRATION_CACHE_ROLES[cache_name]:
                    raise AssertionError(f"{entry}: cache role is not registered")
                verify_integration_cache_entry(
                    selected,
                    expected_role=role,
                    expected_key=entry.name,
                    expected_project_id=project.name,
                    verify_hashes=verify_hashes,
                )
                continue
            if cache_name in generation_only_roots:
                raise AssertionError(f"{entry}: reusable cache generation pointer is missing")
            files = {item.name for item in entry.iterdir() if item.is_file()}
            manifest_path = entry / "cache_manifest.json"
            manifest = (
                json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                if manifest_path.is_file()
                else None
            )
            # Schema-v1/no-manifest entries predate the reusable-cache contract.
            # They remain layout-visible until separately removed, but runtime
            # lookup must treat them as misses.
            if required_name is not None and required_name not in files:
                raise AssertionError(f"{entry}: required cached PA is missing")
            if cache_name == "simion_oatof_downstream_pa":
                pa0_files = [name for name in files if name.endswith(".pa0")]
                stems = {name[:-4] for name in pa0_files}
                if len(stems) != 1:
                    raise AssertionError(f"{entry}: downstream PA identity is ambiguous")
                stem = next(iter(stems))
                if not any(name.startswith(stem + ".pa") for name in files):
                    raise AssertionError(f"{entry}: downstream PA family is incomplete")
            elif cache_name == "simion_accelerator_overlay":
                required = {
                    "accelerator_overlay.gem",
                    "basis_build.json",
                    "cache_manifest.json",
                    *(f"accelerator_overlay.pa{electrode}" for electrode in range(20)),
                }
                if not required.issubset(files):
                    raise AssertionError(f"{entry}: accelerator overlay PA family is incomplete")
                manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
                basis = json.loads(
                    (entry / "basis_build.json").read_text(encoding="utf-8-sig")
                )
                if (
                    manifest.get("schema_version") != 1
                    or manifest.get("role") != "simion_accelerator_overlay_pa_cache"
                    or manifest.get("cache_key") != entry.name
                    or manifest.get("basis_count") != 20
                    or basis.get("schema_version") != 1
                    or basis.get("role") != "simion_accelerator_overlay_basis_build"
                    or basis.get("status") != "pass"
                    or basis.get("basis_array_count") != 20
                ):
                    raise AssertionError(f"{entry}: accelerator overlay cache identity differs")


def verify_verified_pulse_cache_entry(
    entry: Path, *, workspace_root: Path, verify_hashes: bool = True
) -> dict:
    """Verify one content-addressed functional pulse-timing reuse receipt."""

    receipt_path = entry / "verified_pulse_timing_receipt.json"
    actual = {item.name for item in entry.iterdir()}
    if actual != {receipt_path.name} or not receipt_path.is_file():
        raise AssertionError(f"{entry}: verified pulse cache inventory differs")
    receipt = json.loads(receipt_path.read_text(encoding="utf-8-sig"))
    content_key = receipt.get("content_key")
    selected_time_us = receipt.get("selected_time_us")
    candidate = receipt.get("candidate_authority")
    verification = receipt.get("verification_authority")
    census = receipt.get("census")
    census_names = (
        "launched",
        "multipole_handoff",
        "pre_pulse_state",
        "accelerator_grid1_forward",
        "accelerator_intermediate2_forward",
        "local_accelerator_exit",
        "detector_crossing",
    )
    counts = [census.get(name) for name in census_names] if isinstance(census, dict) else []
    physical_census = (
        len(counts) == len(census_names)
        and all(
            isinstance(value, int) and not isinstance(value, bool) and value >= 0
            for value in counts
        )
        and counts[0] >= counts[1]
        and counts[0] >= counts[2]
        and counts[3] >= counts[4] >= counts[5] >= counts[6] > 0
    )
    if (
        receipt.get("schema_version") != 1
        or receipt.get("role") != "rf_oatof_verified_pulse_timing_receipt"
        or receipt.get("status") != "success"
        or receipt.get("qualification") != "FUNCTIONAL_ONLY"
        or receipt.get("decision") != "PASS_FOR_IDENTICAL_IDENTITY_REUSE"
        or receipt.get("reusable_verified_pulse") is not True
        or receipt.get("claim_limit") != "IDENTICAL_IDENTITY_FUNCTIONAL_REUSE_ONLY"
        or not isinstance(content_key, str)
        or re.fullmatch(r"[A-F0-9]{64}", content_key) is None
        or entry.name != content_key
        or not isinstance(selected_time_us, (int, float))
        or isinstance(selected_time_us, bool)
        or not math.isfinite(float(selected_time_us))
        or float(selected_time_us) <= 0
        or not isinstance(candidate, dict)
        or not isinstance(candidate.get("selection_preregistered"), bool)
        or not isinstance(verification, dict)
        or not physical_census
    ):
        raise AssertionError(f"{entry}: verified pulse cache identity differs")

    records = (
        candidate.get("parent_manifest"),
        candidate.get("selection_receipt"),
        verification.get("child_manifest"),
        verification.get("pulse_schedule"),
        verification.get("summary"),
    )
    workspace = workspace_root.resolve()
    for record in records:
        if (
            not isinstance(record, dict)
            or set(record) != {"path", "bytes", "sha256"}
            or not isinstance(record.get("path"), str)
            or not isinstance(record.get("bytes"), int)
            or isinstance(record.get("bytes"), bool)
            or record["bytes"] < 1
            or re.fullmatch(r"[A-F0-9]{64}", str(record.get("sha256", ""))) is None
        ):
            raise AssertionError(f"{entry}: verified pulse authority record differs")
        relative = Path(record["path"])
        if relative.is_absolute():
            raise AssertionError(f"{entry}: verified pulse authority path is absolute")
        path = (workspace / relative).resolve()
        try:
            path.relative_to(workspace)
        except ValueError as exc:
            raise AssertionError(
                f"{entry}: verified pulse authority escapes the workspace"
            ) from exc
        if not path.is_file() or path.stat().st_size != record["bytes"]:
            raise AssertionError(f"{entry}: verified pulse authority file differs")
        if verify_hashes and file_sha256(path) != record["sha256"]:
            raise AssertionError(f"{entry}: verified pulse authority SHA-256 differs")
    return receipt


def verify_cache(project: Path, verify_hashes: bool = False) -> None:
    """Validate the narrowly registered, disposable project cache layout."""

    cache = project / "cache"
    if not cache.exists():
        return
    allowed = set(INTEGRATION_CACHE_ROLES) | {"simion_pa_basis"}
    unexpected = {entry.name for entry in cache.iterdir()} - allowed
    if unexpected:
        raise AssertionError(f"{project.name}: unexpected cache entries: {sorted(unexpected)}")
    basis_root = cache / "simion_pa_basis"
    for basis in (
        item for item in basis_root.iterdir() if item.is_dir()
    ) if basis_root.exists() else ():
        if re.fullmatch(r"[A-F0-9]{64}", basis.name) is None:
            raise AssertionError(f"{basis}: invalid PA-basis fingerprint directory")
        manifest_path = basis / "manifest.json"
        if not manifest_path.is_file():
            raise AssertionError(f"{basis}: cache manifest is missing")
        manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        identity = manifest.get("identity", {})
        if (
            manifest.get("schema_version") != 1
            or manifest.get("role") != "multipole_simion_pa_basis_cache"
            or manifest.get("fingerprint_sha256") != basis.name
            or identity.get("project_id") != project.name
        ):
            raise AssertionError(f"{basis}: cache manifest identity differs")
        records = manifest.get("files")
        if not isinstance(records, list) or len(records) < 3:
            raise AssertionError(f"{basis}: cache file inventory is incomplete")
        expected = {"manifest.json"}
        for record in records:
            name = record.get("name")
            if not isinstance(name, str) or Path(name).name != name:
                raise AssertionError(f"{basis}: invalid cache filename")
            expected.add(name)
            verify_record(basis, {**record, "path": name}, verify_hashes)
        actual = {item.name for item in basis.iterdir() if item.is_file()}
        if actual != expected:
            raise AssertionError(f"{basis}: cache inventory differs")
    _verify_integration_content_caches(project, cache, verify_hashes)
    verified_pulse_root = cache / "verified_pulse"
    for entry in (
        item for item in verified_pulse_root.iterdir() if item.is_dir()
    ) if verified_pulse_root.exists() else ():
        if re.fullmatch(r"[A-F0-9]{64}", entry.name) is None:
            raise AssertionError(f"{entry}: invalid verified pulse cache key")
        verify_verified_pulse_cache_entry(
            entry,
            workspace_root=project.parents[2],
            verify_hashes=verify_hashes,
        )
    if verified_pulse_root.exists() and any(
        not item.is_dir() for item in verified_pulse_root.iterdir()
    ):
        raise AssertionError(
            f"{verified_pulse_root}: verified pulse cache root contains a non-directory"
        )


def legacy_identity(repository_root: Path, project_id: str) -> dict | None:
    """Resolve one retired artifact identity without requiring its old source tree."""

    matches = []
    active_ids: set[str] = set()
    for descriptor_path in sorted(
        (repository_root / "src/msplatform/components").glob("*/config/project.json")
    ):
        descriptor = json.loads(descriptor_path.read_text(encoding="utf-8-sig"))
        current_id = descriptor.get("project_id")
        active_ids.add(current_id)
        try:
            matches.extend(
                identity for identity in historical_project_identities(descriptor, repository_root)
                if identity.project_id == project_id
            )
        except (OSError, TypeError, ValueError) as exc:
            raise AssertionError(f"{project_id}: invalid historical artifact identity: {exc}") from exc
    if len(matches) > 1:
        raise AssertionError(f"{project_id}: duplicate legacy identity mappings")
    if not matches:
        return None
    if project_id in active_ids:
        raise AssertionError(f"{project_id}: legacy identity is still an active project")
    identity = matches[0]
    mapping = identity.policy
    expected = dict(READ_ONLY_IDENTITY_POLICY)
    if identity.legacy_mapping is not None:
        expected["migration_kind"] = "administrative_rename_only"
    for field, value in expected.items():
        if mapping.get(field) != value:
            raise AssertionError(f"{project_id}: invalid legacy identity field {field}")
    return mapping


def verify_retired_validation_record(record: dict, project_id: str) -> None:
    """Validate immutable provenance whose retired repository path no longer exists."""

    try:
        relative = Path(record["path"])
        bytes_count = int(record["bytes"])
        sha256 = str(record["sha256"])
    except (KeyError, TypeError, ValueError) as exc:
        raise AssertionError(
            f"{project_id}: invalid retired validation contract record"
        ) from exc
    if (
        relative.is_absolute()
        or ".." in relative.parts
        or len(relative.parts) < 4
        or relative.parts[:3] != ("projects", project_id, "config")
        or relative.suffix.lower() != ".json"
    ):
        raise AssertionError(
            f"{project_id}: retired validation contract path differs"
        )
    if bytes_count <= 0 or re.fullmatch(r"[0-9A-Fa-f]{64}", sha256) is None:
        raise AssertionError(
            f"{project_id}: retired validation contract identity differs"
        )


def verify_formal(project: Path, verify_hashes: bool = False, repository_root: Path | None = None) -> None:
    formal = project / "formal"
    if formal.exists():
        retired_identity = (
            legacy_identity(repository_root, project.name)
            if repository_root is not None
            else None
        )
        asset_manifest_path = formal / "asset_manifest.json"
        if not asset_manifest_path.is_file():
            raise AssertionError(f"{project.name}: formal/asset_manifest.json is missing")
        manifest = json.loads(asset_manifest_path.read_text(encoding="utf-8-sig"))
        if manifest.get("schema_version") != 1 or manifest.get("role") != "formal_asset_manifest":
            raise AssertionError(f"{project.name}: invalid formal asset manifest identity")
        if manifest.get("project") != project.name:
            raise AssertionError(f"{project.name}: formal asset manifest project differs")
        source = manifest.get("source_run", {})
        source_id = source.get("run_id")
        validate_run_id(source_id)
        if source.get("path") != f"runs/{source_id}":
            raise AssertionError(f"{project.name}: formal source run path differs")
        for role in ("run_config", "summary", "run_manifest"):
            verify_record(project, source[role], verify_hashes)
        assets = manifest.get("assets", {})
        if not assets:
            raise AssertionError(f"{project.name}: formal asset manifest has no assets")
        for record in assets.values():
            verify_record(formal, record, verify_hashes)
        if repository_root is not None:
            if retired_identity is None:
                verify_record(
                    repository_root, manifest["validation_contract"], verify_hashes
                )
            else:
                verify_retired_validation_record(
                    manifest["validation_contract"], project.name
                )
        if retired_identity is None:
            for role in ("comsol_model", "solidworks_assembly"):
                if role in assets and "naming_exception" not in assets[role]:
                    validate_formal_asset_name(
                        Path(assets[role]["path"]).name, project.name
                    )


def verify_project(
    project: Path, verify_hashes: bool = False, repository_root: Path | None = None
) -> tuple[int, int]:
    unexpected = {entry.name for entry in project.iterdir()} - ALLOWED_PROJECT_ENTRIES
    if unexpected:
        raise AssertionError(f"{project.name}: unexpected top-level entries: {sorted(unexpected)}")
    if not (project / "00_README.txt").is_file():
        raise AssertionError(f"{project.name}: 00_README.txt is missing")
    verify_formal(project, verify_hashes, repository_root)
    verify_cache(project, verify_hashes)
    retired_identity = legacy_identity(repository_root, project.name) if repository_root is not None else None

    run_count = 0
    runs = project / "runs"
    if runs.exists():
        for run in (item for item in runs.iterdir() if item.is_dir()):
            validate_run_id(run.name)
            missing = REQUIRED_RUN_FILES - {item.name for item in run.iterdir() if item.is_file()}
            if missing:
                raise AssertionError(f"{run}: missing {sorted(missing)}")
            config = json.loads((run / "run_config.json").read_text(encoding="utf-8-sig"))
            manifest = json.loads((run / "run_manifest.json").read_text(encoding="utf-8-sig"))
            if config.get("run_id") != run.name or manifest.get("run_id") != run.name:
                raise AssertionError(f"{run}: folder, config, and manifest run_id differ")
            if retired_identity is not None:
                summary = json.loads((run / "summary.json").read_text(encoding="utf-8-sig"))
                identities = [config.get("project"), manifest.get("project")]
                if "project" in summary:
                    identities.append(summary["project"])
                if any(identity != project.name for identity in identities):
                    raise AssertionError(f"{run}: retired run recorded project identity differs")
            if manifest.get("schema_version") == 2:
                retention = validate_retention(config.get("artifact_retention"))
                if manifest.get("artifact_retention") != {
                    "policy_version": retention.policy_version,
                    "class": retention.class_id,
                    "reason": retention.reason,
                }:
                    raise AssertionError(f"{run}: retention identity differs")
            run_count += 1

    archive_count = 0
    archive_root = project / "archive"
    if archive_root.exists():
        for archive in (item for item in archive_root.iterdir() if item.is_dir()):
            validate_archive_id(archive.name)
            manifest_path = archive / "archive_manifest.json"
            if not manifest_path.is_file():
                raise AssertionError(f"{archive}: archive_manifest.json is missing")
            manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
            if manifest.get("archive_id") != archive.name:
                raise AssertionError(f"{archive}: folder and manifest archive_id differ")
            if manifest.get("role") == "artifact_identity_archive_manifest":
                migration_path = archive / "identity_migration_manifest.json"
                if not migration_path.is_file():
                    raise AssertionError(f"{archive}: identity migration manifest is missing")
                migration = json.loads(migration_path.read_text(encoding="utf-8-sig"))
                try:
                    validate_plan(migration)
                    validate_identity_archive_manifest(manifest, migration)
                except ValueError as exc:
                    raise AssertionError(f"{archive}: identity migration contract differs") from exc
                if (
                    migration.get("status") != "relocated_verified"
                    or migration.get("current_project_id") != project.name
                    or migration.get("destination_root")
                    != f"{project.name}/archive/{archive.name}/legacy-project-root"
                ):
                    raise AssertionError(f"{archive}: relocated identity differs")
                pruning_path = archive / "pruning_manifest.json"
                if pruning_path.exists():
                    pruning = json.loads(pruning_path.read_text(encoding="utf-8-sig"))
                    try:
                        validate_pruning_journal(pruning, migration)
                    except ValueError as exc:
                        raise AssertionError(f"{archive}: pruning journal differs") from exc
                    if pruning.get("state") != "complete":
                        raise AssertionError(f"{archive}: pruning journal is incomplete")
                    verify_pruned_inventory(
                        migration,
                        project.parent,
                        verify_hashes=verify_hashes,
                    )
                elif manifest.get("deletion_performed"):
                    raise AssertionError(f"{archive}: pruning journal is missing")
            archive_count += 1
    scratch = project / "scratch"
    if scratch.exists():
        for task in (item for item in scratch.iterdir() if item.is_dir()):
            validate_task_id(task.name)
    return run_count, archive_count


def require_artifact_layout_root(artifacts: Path) -> Path:
    """Resolve the inventory parent, never a Store or an old owner collection."""
    if artifacts.name in ALLOWED_ARTIFACT_ROOT_ENTRIES:
        raise ValueError("Pass the artifact total root, not its collection; use --historical for projects/common.")
    if not artifacts.is_dir():
        raise ValueError("Artifact layout root must be an existing artifact total directory.")
    artifacts = artifacts.resolve()
    if artifacts.name in ALLOWED_ARTIFACT_ROOT_ENTRIES:
        raise ValueError("Pass the artifact total root, not its collection; use --historical for projects/common.")
    if (artifacts / ".msplatform-store").exists():
        raise ValueError("Use msplatform results inspect RUN_ID --artifact-root for an ArtifactStore.")
    return artifacts


def artifact_layout_collections(artifacts: Path, *, historical: bool) -> dict[str, Path]:
    names = ("projects", "common") if historical else ("components", "assemblies", "platform")
    collections = {}
    for name in names:
        path = artifacts / name
        if not path.exists() and not path.is_symlink():
            continue
        if (not path.is_dir() or path.is_symlink()
                or getattr(path.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT):
            raise AssertionError(f"artifacts/{name}: expected a regular collection directory")
        collections[name] = path
    if not collections:
        raise AssertionError(f"No {'historical' if historical else 'current'} artifact layout collections found.")
    return collections


def verify_artifacts_root(artifacts: Path, verify_hashes: bool = False, *, historical: bool = False) -> dict[str, Path]:
    """Verify the selected current inventory or explicit read-only historical layout."""
    artifacts = require_artifact_layout_root(artifacts)
    unexpected = {entry.name for entry in artifacts.iterdir()} - ALLOWED_ARTIFACT_ROOT_ENTRIES
    if unexpected:
        raise AssertionError(
            f"artifacts: unexpected top-level entries: {sorted(unexpected)}"
        )
    collections = artifact_layout_collections(artifacts, historical=historical)
    for name in ("common",) if historical else ("platform",):
        if name not in collections:
            continue
        shared = collections[name]
        allowed_shared = {
            "simion", "capacity_protection_leases", "capacity_protection_lease_pruning_receipts",
            "capacity_disposal_receipts", "capacity_calibration", "execution_aliases", "host_resources.sqlite3",
            "capacity_ledger.json",
        }
        entries = {item.name for item in shared.iterdir()} if shared.is_dir() else set()
        if not shared.is_dir() or entries - allowed_shared:
            raise AssertionError(f"artifacts/{name}: unexpected {name} artifact entries")
        aliases = shared / "execution_aliases"
        if "execution_aliases" in entries and (
            not aliases.is_dir() or aliases.is_symlink()
            or getattr(aliases.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
            or not execution_alias_root_is_valid(artifacts, aliases)
        ):
            raise AssertionError(f"artifacts/{name}: invalid execution aliases")
        database = shared / "host_resources.sqlite3"
        if "host_resources.sqlite3" in entries and (
            not database.is_file() or database.is_symlink()
            or getattr(database.lstat(), "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        ):
            raise AssertionError("host resource database must be a regular file")
        ledger_path = shared / "capacity_ledger.json"
        if ledger_path.exists() and (
            not ledger_path.is_file() or ledger_path.is_symlink()
            or capacity_ledger.load_capacity_ledger(artifacts, ledger_path) is None
        ):
            raise AssertionError(f"artifacts/{name}: invalid capacity ledger")
        receipts = shared / "capacity_disposal_receipts"
        if receipts.exists():
            if not receipts.is_dir() or receipts.is_symlink():
                raise AssertionError("capacity disposal receipts must be a regular directory")
            for receipt in receipts.iterdir():
                if not receipt.is_file() or receipt.is_symlink() or receipt.suffix != ".json":
                    raise AssertionError("capacity disposal receipts permit only direct JSON records")
                try:
                    document = json.loads(receipt.read_text(encoding="utf-8-sig"))
                except (OSError, ValueError) as exc:
                    raise AssertionError(f"invalid capacity disposal receipt: {receipt.name}") from exc
                if not isinstance(document, dict):
                    raise AssertionError("capacity disposal receipt must be a JSON object")
        leases = shared / "capacity_protection_leases"
        if leases.exists():
            try:
                protection._load_capacity_protection_leases_unlocked(artifacts, lease_directory=leases)
            except protection.CapacityProtectionLeaseError as exc:
                raise AssertionError(str(exc)) from exc
    return collections
