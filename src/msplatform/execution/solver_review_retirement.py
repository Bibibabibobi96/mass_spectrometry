"""Read-only verification of historically retired solver-review payloads.

The original run manifest remains immutable historical evidence. A completed
retirement receipt becomes the only valid verifier for the reduced run.
"""

from __future__ import annotations
from msplatform.contracts.stage_wire import stage_wire_version

import argparse
import copy
import json
import posixpath
from contextlib import ExitStack
from pathlib import Path
from typing import Any, Iterable

from msplatform.io.file_identity import file_sha256
from msplatform.execution.retention import classify_file
from msplatform.execution.resources.workspace_paths import resolve_run_artifact_root
from msplatform.execution.artifact_retention import validate_retention
from msplatform.execution import capacity_protection as protection
from msplatform.io.manifest_records import record_path, verify_record

RECEIPT_NAME = "solver_review_retirement_receipt.json"
HEAVY_ROLES = {"solver_native_binary", "dense_trajectory"}
TERMINAL_STATUSES = {
    "success", "completed", "failed", "interrupted", "cancelled", "aborted",
}
LEGACY_INITIALIZATION_SUMMARY = {
    "schema_version": 1,
    "role": "run_package_initialization_summary",
    "status": "checkpoint",
    "reason": "Run package initialized; task-specific inputs are not frozen yet.",
}


class RetirementError(ValueError):
    """One retirement precondition or verification condition failed."""


def _owner_run_roots(artifact_root: Path, owner: str) -> tuple[Path, Path]:
    kind = "assembly" if owner == "instrument_assembly" else "component"
    current = resolve_run_artifact_root(artifact_root, owner_kind=kind, owner_id=owner) / "runs"
    return current, artifact_root / "projects" / owner / "runs"


def select_retirement_receipt(
    run_dir: Path,
) -> tuple[Path, dict[str, Any] | None, list[tuple[Path, dict[str, Any]]]]:
    """Read and validate the existing retirement receipt chain.

    Only small receipt identities are read here; payload validation stays at
    the verification boundary.
    """
    first = run_dir / RECEIPT_NAME
    numbered = sorted(run_dir.glob("solver_review_retirement_receipt_*.json"))
    if numbered and not first.is_file():
        raise RetirementError("retirement receipt chain lacks its first receipt")
    paths = ([first] if first.exists() else []) + numbered
    history = []
    for sequence, path in enumerate(paths, 1):
        expected = RECEIPT_NAME if sequence == 1 else f"solver_review_retirement_receipt_{sequence:04d}.json"
        if path.name != expected or path.is_symlink():
            raise RetirementError("retirement receipt sequence differs")
        receipt = _json(path)
        if receipt.get("role") != "solver_review_retirement_receipt":
            raise RetirementError("retirement receipt role differs")
        if history:
            previous_path, previous = history[-1]
            if (previous.get("lifecycle_status") != "completed_experiment_payload_retired"
                    or any(item.get("retirement_mode") != "completed_experiment"
                           or item.get("selected_heavy_paths") is None
                           or item.get("stopped_checkpoint_runtime") is not None
                           or _prepared_gui_scope(item) for item in (previous, receipt))):
                raise RetirementError("later retirement batches require ordinary owner selected heavy scope")
            binding = {"sequence": sequence, "previous_receipt": {
                "path": previous_path.name, "bytes": previous_path.stat().st_size,
                "sha256": file_sha256(previous_path),
            }}
            if (receipt.get("retirement_batch") != binding
                    or any(receipt.get(key) != previous.get(key) for key in (
                        "target_run_id", "target_run_path", "target_manifest", "owner",
                        "target_terminal_status"))):
                raise RetirementError("retirement batch identity differs")
        elif receipt.get("retirement_batch") is not None:
            raise RetirementError("first retirement receipt cannot name a previous batch")
        history.append((path, receipt))
    if not history:
        return first, None, history
    path, receipt = history[-1]
    return path, receipt.get("retirement_batch"), history


def _prior_retired_paths(history: list[tuple[Path, dict[str, Any]]], target: Path) -> list[Path]:
    return [_under(target / item["path"], target) for _, receipt in history
            if receipt.get("lifecycle_status") != "retirement_pending"
            for item in receipt["removed_files"]]


def _json(path: Path) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise RetirementError(f"unreadable JSON: {path}: {exc}") from exc
    if not isinstance(value, dict):
        raise RetirementError(f"JSON document must be an object: {path}")
    return value


def _under(path: Path, root: Path) -> Path:
    resolved = path.resolve()
    try:
        resolved.relative_to(root.resolve())
    except ValueError as exc:
        raise RetirementError(f"path escapes governed root: {path}") from exc
    return resolved


def _load_run(
    run: Path, *, allowed_statuses: Iterable[str] = ("success",), label: str = "run",
    allow_legacy_initialization_summary: bool = False,
    expected_run_id: str | None = None,
    stopped_checkpoint_runtime: bool = False,
    prepared_gui_checkpoint: bool = False,
) -> dict[str, Any]:
    required = {name: _json(run / name) for name in ("run_config.json", "summary.json", "run_manifest.json")}
    config, summary, manifest = required.values()
    run_id = expected_run_id or run.name
    if config.get("run_id") != run_id or manifest.get("run_id") != run_id:
        raise RetirementError(f"run identity mismatch: {run}")
    if summary.get("run_id") not in {None, run_id}:
        raise RetirementError(f"summary run identity mismatch: {run}")
    allowed = set(allowed_statuses)
    manifest_status = manifest.get("status")
    summary_status = summary.get("status")
    legacy_initialization_summary = (
        allow_legacy_initialization_summary
        and manifest_status == "success"
        and summary == LEGACY_INITIALIZATION_SUMMARY
    )
    prepared_gui_summary = prepared_gui_checkpoint and manifest_status == "checkpoint" and summary_status == "gui_replay_prepared"
    if manifest_status not in allowed or (
        summary_status != manifest_status and not legacy_initialization_summary and not prepared_gui_summary
    ):
        expected = "/".join(sorted(allowed))
        raise RetirementError(
            f"{label} is not a complete {expected} run: {run_id} "
            f"(manifest={manifest_status!r}, summary={summary_status!r})"
        )
    try:
        retention = validate_retention(config.get("artifact_retention"))
        manifest_retention = validate_retention(manifest.get("artifact_retention"))
    except ValueError as exc:
        raise RetirementError(f"invalid solver_review retention: {run_id}: {exc}") from exc
    required_class = "compact" if stopped_checkpoint_runtime else "solver_review"
    if stopped_checkpoint_runtime and (manifest_status != "checkpoint" or summary_status != "checkpoint"):
        raise RetirementError("stopped runtime retirement requires matching checkpoint states")
    if retention.class_id != required_class:
        raise RetirementError(f"run is not solver_review: {run_id}")
    if manifest_retention.class_id != required_class:
        raise RetirementError(f"manifest retention differs: {run_id}")
    if prepared_gui_checkpoint:
        parameters = config.get("parameters", {})
        if (not prepared_gui_summary or parameters.get("workflow") != "native_gui_replay"
                or parameters.get("manual_gui_confirmed") is not False
                or parameters.get("native_field_construction") != "private_refine_and_native_IOB_prepared_not_flown"
                or summary.get("gui_fly_completed") is not False
                or summary.get("trajectory_equivalence_verified") is not False
                or summary.get("field_construction") != "new_private_refine_from_frozen_GEM"):
            raise RetirementError("prepared GUI retirement requires explicit unflown native preparation evidence")
    return {
        "dir": run,
        "config": config,
        "summary": summary,
        "manifest": manifest,
        "legacy_initialization_summary": legacy_initialization_summary,
    }


def _prepared_gui_inventory(run: dict[str, Any], records: dict[Path, dict[str, Any]]) -> None:
    """Require a sealed local GEM/IOB and numbered native family; no Fly outputs."""
    local = {path: item for path, item in records.items() if path.is_relative_to(run["dir"])}
    controllers = [path for path in local if path.suffix.lower() == ".pa#"]
    if not controllers:
        raise RetirementError("prepared GUI lacks a sealed native field family")
    for controller in controllers:
        stem = controller.with_suffix("")
        if not all(stem.with_suffix(suffix) in local for suffix in (".gem", ".iob", ".pa0", ".pa1")):
            raise RetirementError("prepared GUI native family lacks sealed GEM/IOB/controller/responses")
        indices = sorted(int(path.suffix[3:]) for path in local
                         if path.parent == controller.parent and path.stem == controller.stem
                         and path.suffix.startswith(".pa") and path.suffix[3:].isdigit())
        if indices != list(range(len(indices))):
            raise RetirementError("prepared GUI native response inventory is not contiguous")
    if any(classify_file(path, bytes_count=item["bytes"]) == "dense_trajectory"
           and "inputs" not in path.relative_to(run["dir"]).parts for path, item in local.items()):
        raise RetirementError("prepared GUI contains trajectory outputs; unflown state is uncertain")
    parameters = run["config"]["parameters"]
    baseline = [path for path in local if path.name == "baseline_manifest.json"]
    if len(baseline) != 1:
        raise RetirementError("prepared GUI lacks its unique frozen scientific source manifest")
    source = _json(baseline[0])
    if (file_sha256(baseline[0]) != str(parameters.get("baseline_manifest_sha256", "")).upper()
            or source.get("run_id") != Path(str(parameters.get("baseline_run", ""))).name
            or source.get("project") != run["config"].get("project")
            or source.get("status") not in {"success", "failed"}):
        raise RetirementError("prepared GUI frozen scientific source identity differs")


def _prepared_gui_scope(document: dict[str, Any]) -> bool:
    value = document.get("prepared_gui_checkpoint")
    if value is None:
        return False
    if value != {"writing_stopped": True} or document.get("retirement_mode") not in {None, "completed_experiment"}:
        raise RetirementError("invalid prepared GUI checkpoint retirement scope")
    return True


def structured_target_references(value: Any, target: Path, run_id: str) -> set[str]:
    """Return exact structured references below ``target``.

    The empty string denotes the target run as a whole.  Other values are
    normalized target-relative paths.  Arbitrary prose and substring matches
    are deliberately ignored; callers decide whether a referenced file is in
    the payload they propose to remove or in the light evidence they retain.
    """

    normalized_run_id = run_id.casefold()
    target_path = target.resolve().as_posix().rstrip("/").casefold()
    prefixes = (f"{target_path}/", f"/runs/{normalized_run_id}/")
    return _structured_target_references(value, normalized_run_id, target_path, prefixes)


def _structured_target_references(
    value: Any, normalized_run_id: str, target_path: str, prefixes: tuple[str, str],
) -> set[str]:
    """Match one document against a target already resolved by this scan."""

    def references(member: Any) -> set[str]:
        if isinstance(member, dict):
            return set().union(*(references(item) for item in member.values())) if member else set()
        if isinstance(member, (list, tuple)):
            return set().union(*(references(item) for item in member)) if member else set()
        if not isinstance(member, str):
            return set()
        raw = member.strip().replace("\\", "/")
        if not raw:
            return set()
        normalized = posixpath.normpath(raw).rstrip("/").casefold()
        if normalized in {normalized_run_id, target_path} or normalized.endswith(
            f"/runs/{normalized_run_id}"
        ):
            return {""}
        for prefix in prefixes:
            if prefix == prefixes[1]:
                marker = normalized.rfind(prefix)
                if marker < 0:
                    continue
                relative = normalized[marker + len(prefix):]
            elif normalized.startswith(prefix):
                relative = normalized[len(prefix):]
            else:
                continue
            if relative and relative != "." and not relative.startswith("../"):
                return {relative}
        return set()

    return references(value)


def _downstream_references(
    artifact_root: Path, target: Path, run_id: str, *,
    removable_paths: Iterable[str] = (), preserved_paths: Iterable[str] = (),
    approved_stopped_consumers: Iterable[dict[str, Any]] = (),
) -> dict[str, list[dict[str, str]]]:
    references: dict[str, list[dict[str, str]]] = {
        "active": [],
        "active_preserved": [],
        "historical": [],
        "corrupt_run_config_reference_unavailable": [],
    }
    removable = {posixpath.normpath(item).casefold() for item in removable_paths}
    preserved = {posixpath.normpath(item).casefold() for item in preserved_paths}
    stopped = {Path(item["run_path"]).resolve() for item in approved_stopped_consumers}
    resolved_target = target.resolve()
    target_path = resolved_target.as_posix().rstrip("/").casefold()
    normalized_run_id = run_id.casefold()
    prefixes = (f"{target_path}/", f"/runs/{normalized_run_id}/")
    for run_dir in artifact_root.glob("projects/*/runs/*"):
        if not run_dir.is_dir():
            continue
        resolved_run = run_dir.resolve()
        if resolved_run == resolved_target:
            continue
        path = run_dir / "run_config.json"
        manifest_path = run_dir / "run_manifest.json"
        manifest: dict[str, Any] | None = None
        try:
            manifest = _json(manifest_path)
            manifest_status = str(manifest.get("status", "")).lower()
            if manifest.get("run_id") not in {None, run_dir.name}:
                manifest_status = "invalid_or_unreadable"
        except RetirementError:
            manifest_status = "missing_or_unreadable"
        category = (
            "historical" if manifest_status in TERMINAL_STATUSES else "active"
        )
        explicitly_stopped = resolved_run in stopped
        if explicitly_stopped:
            category = "historical"
        config: dict[str, Any] | None = None
        if path.exists():
            try:
                config = _json(path)
            except RetirementError:
                # A non-terminal run with a damaged run_config must not pin
                # every retirement target merely because its path exists.
                # First use the valid manifest's local run_config record to
                # distinguish content corruption from an unreadable parser.
                manifest_record = manifest.get("run_config") if manifest else None
                identity_matches = False
                identity_checkable = False
                if isinstance(manifest_record, dict):
                    try:
                        recorded_path = record_path(manifest_record, base_dir=run_dir)
                        identity_checkable = recorded_path == path
                        if identity_checkable:
                            verify_record(
                                "downstream run_config",
                                manifest_record,
                                base_dir=run_dir, retention_classifier=classify_file,
                            )
                            identity_matches = True
                    except (AssertionError, KeyError, OSError, TypeError, ValueError):
                        identity_matches = False
                if category == "active" and identity_checkable and not identity_matches:
                    references["corrupt_run_config_reference_unavailable"].append(
                        {
                            "run_config_path": str(path),
                            "manifest_status": manifest_status,
                            "reason": "corrupt_run_config_reference_unavailable",
                        }
                    )
                else:
                    references[category].append(
                        {
                            "run_config_path": str(path),
                            "manifest_status": manifest_status,
                            "reason": "run_config_unreadable_reference_uncertain",
                        }
                    )
        configured = set()
        if config is not None:
            configured.update(_structured_target_references(config, normalized_run_id, target_path, prefixes))
        if manifest is not None:
            configured.update(_structured_target_references(manifest, normalized_run_id, target_path, prefixes))
        for relative in sorted(configured):
            item = {
                "run_config_path": str(path),
                "manifest_status": manifest_status,
                "reason": "configured_target_run_dependency" if not relative else "configured_target_file_dependency",
            }
            if relative:
                item["path"] = relative
            if explicitly_stopped:
                item["classification_basis"] = "owner_explicit_consumer_abandonment_for_this_runtime"
            if category == "historical":
                references[category].append(item)
            elif not relative or relative in removable:
                references["active"].append(item)
            elif relative in preserved:
                references["active_preserved"].append(item)
    for category in references:
        references[category].sort(key=lambda item: (item["run_config_path"], item.get("path", "")))
    return references


def _manifest_records(
    run: dict[str, Any], *, retired_paths: Iterable[Path] = (),
    inherit_heavy_identity: bool = False,
    _identity_cache: dict | None = None,
    consumed_paths: set[Path] | None = None,
) -> dict[Path, dict[str, Any]]:
    """Index sealed identities and verify the requested scope plus run identity."""
    result: dict[Path, dict[str, Any]] = {}
    identity_cache = {} if _identity_cache is None else _identity_cache
    retired = set(retired_paths)
    manifest = run["manifest"]
    entries: list[tuple[str, dict[str, Any]]] = [("run_config", manifest.get("run_config", {}))]
    entries.extend((f"input:{name}", record) for name, record in manifest.get("inputs", {}).items())
    entries.extend((f"output:{index}", record) for index, record in enumerate(manifest.get("outputs", [])))
    for role, record in entries:
        if not isinstance(record, dict) or record.get("exists") is not True:
            raise RetirementError(f"invalid manifest record: {role}")
        try:
            path = record_path(record, base_dir=run["dir"])
            if path not in retired and (consumed_paths is None or path in consumed_paths
                                        or role == "run_config" or path == run["dir"] / "summary.json"):
                local_heavy = (
                    inherit_heavy_identity and path.is_relative_to(run["dir"])
                    and classify_file(path, bytes_count=record.get("bytes", 0)) in HEAVY_ROLES
                )
                if local_heavy:
                    if (not path.is_file() or path.is_symlink()
                            or path.stat().st_size != record.get("bytes")
                            or len(str(record.get("sha256", ""))) != 64):
                        raise RetirementError(f"sealed heavy record differs: {path}")
                else:
                    verify_record(role, record, base_dir=run["dir"], _identity_cache=identity_cache,
                                  retention_classifier=classify_file)
        except (AssertionError, KeyError, OSError) as exc:
            raise RetirementError(f"run evidence identity differs: {role}: {exc}") from exc
        identity = {"manifest_role": role, "bytes": record.get("bytes"), "sha256": record.get("sha256")}
        if path in result and any(result[path][key] != identity[key] for key in ("bytes", "sha256")):
            raise RetirementError(f"conflicting sealed records: {path}")
        result[path] = identity
    if record_path(manifest["run_config"], base_dir=run["dir"]) != run["dir"] / "run_config.json":
        raise RetirementError("manifest does not bind the local run config")
    if (
        run["dir"] / "summary.json" not in result
        and not run.get("legacy_initialization_summary")
    ):
        raise RetirementError("manifest does not bind the local summary")
    def configured_paths(value: Any, *, name: str) -> list[Path]:
        if value is None or value == "":
            return []
        if isinstance(value, str):
            return [record_path({"path": value}, base_dir=run["dir"])]
        if isinstance(value, (list, tuple)):
            return [
                path for index, member in enumerate(value)
                for path in configured_paths(member, name=f"{name}[{index}]")
            ]
        if isinstance(value, dict):
            if "path" in value and any(key in value for key in ("exists", "bytes", "sha256")):
                required = {"path", "exists", "bytes", "sha256"}
                digest = value.get("sha256")
                if (not required.issubset(value) or set(value) - required - {"source_path"}
                        or not isinstance(value["path"], str) or not value["path"]
                        or value.get("exists") is not True
                        or isinstance(value.get("bytes"), bool) or not isinstance(value.get("bytes"), int)
                        or value["bytes"] < 0 or not isinstance(digest, str) or len(digest) != 64
                        or any(character not in "0123456789abcdefABCDEF" for character in digest)
                        or "source_path" in value and (
                            not isinstance(value["source_path"], str) or not value["source_path"])):
                    raise RetirementError(f"configured input file record has an invalid shape: {name}")
                path = record_path(value, base_dir=run["dir"])
                # The file may be a generated frozen input sealed as an output.
                # Its source_path is provenance, not a second consumed file.
                bound = result.get(path)
                if bound is None:
                    raise RetirementError(f"manifest does not bind configured input file record: {name}")
                if value["bytes"] != bound["bytes"] or digest.upper() != str(bound["sha256"]).upper():
                    raise RetirementError(f"configured input file record identity differs: {name}")
                return [path]
            return [
                path for key, member in value.items()
                for path in configured_paths(member, name=f"{name}.{key}")
            ]
        raise RetirementError(f"configured input has an invalid shape: {name}")

    def is_bound_path(configured: Path, recorded: Path) -> bool:
        if configured == recorded:
            return True
        try:
            relative = recorded.relative_to(run["dir"])
        except ValueError:
            return False
        # Short execution aliases can disappear after publication.  Accept
        # their durable artifact copy only when the role record is inside this
        # run and the complete multi-component relative suffix agrees.  An
        # existing divergent source remains ambiguous and fails closed.
        return (
            not configured.exists()
            and len(relative.parts) >= 2
            and tuple(part.lower() for part in configured.parts[-len(relative.parts):])
            == tuple(part.lower() for part in relative.parts)
        )

    for name, configured_value in run["config"].get("inputs", {}).items():
        paths = configured_paths(configured_value, name=name)
        if isinstance(configured_value, str) and configured_value:
            record = manifest.get("inputs", {}).get(name)
            if (
                not isinstance(record, dict)
                or not is_bound_path(
                    paths[0], record_path(record, base_dir=run["dir"])
                )
            ):
                raise RetirementError(f"manifest does not bind configured input: {name}")
        elif any(
            not any(is_bound_path(path, recorded) for recorded in result)
            for path in paths
        ):
            raise RetirementError(f"manifest does not bind configured input collection: {name}")
    if inherit_heavy_identity:
        # Only a verified parent record can introduce a nested manifest; never
        # discover arbitrary manifests from the filesystem.
        for path in tuple(result):
            if path.name != "run_manifest.json":
                continue
            if (result[path]["manifest_role"].startswith("input:")
                    and (not path.parent.is_relative_to(run["dir"])
                         or path.is_relative_to(run["dir"] / "inputs"))):
                # A verified external input, including its frozen inputs/ copy,
                # is provenance, not a child whose payload this owner inherits.
                # Output records still require the strict local child contract.
                continue
            if not path.parent.is_relative_to(run["dir"]) or path.parent == run["dir"]:
                raise RetirementError(f"child manifest is not a strict local descendant: {path}")
            child = _load_run(path.parent, expected_run_id=run["config"]["run_id"])
            if (child["config"].get("project") != run["config"].get("project")
                    or child["manifest"].get("project") != run["manifest"].get("project")):
                raise RetirementError(f"child manifest owner differs: {path}")
            for member, identity in _manifest_records(
                child, retired_paths=retired, inherit_heavy_identity=True, _identity_cache=identity_cache,
            ).items():
                if member in result and any(result[member][key] != identity[key] for key in ("bytes", "sha256")):
                    raise RetirementError(f"conflicting sealed records: {member}")
                result[member] = identity
    return result


def _runtime_checkpoint_members(
    run: dict[str, Any], checkpoint_path: Path, records: dict[Path, dict[str, Any]],
    retired_paths: Iterable[Path] = (),
) -> dict[Path, dict[str, Any]]:
    """Inherit only a sealed private native family's direct numbered members.

    The checkpoint remains evidence, not a new PA publication.  No payload is
    hashed; paths, sizes and the existing checkpoint identities govern removal.
    """
    checkpoint_path = _under(checkpoint_path, run["dir"])
    record = records.get(checkpoint_path)
    if not record or not str(record["manifest_role"]).startswith("output:"):
        raise RetirementError("runtime checkpoint must be a manifest-bound local output")
    checkpoint = _json(checkpoint_path)
    receipt = checkpoint.get("runtime_receipt")
    members = checkpoint.get("members")
    if (checkpoint.get("schema_version") != 1 or checkpoint.get("status") != "prepared"
            or not isinstance(receipt, dict) or receipt.get("status") != "prepared"
            or receipt.get("run_id") != run["dir"].name
            or not isinstance(members, list) or not members):
        raise RetirementError("runtime checkpoint owner or prepared inventory differs")
    raw_directory = Path(str(checkpoint.get("directory", "")))
    directory = _under(raw_directory, run["dir"] / "runtime")
    if (directory.parent != run["dir"] / "runtime" or raw_directory.is_symlink()
            or directory.parent.is_symlink() or not directory.is_dir()):
        raise RetirementError("runtime checkpoint directory must be a direct private runtime")
    controller = _under(Path(str(receipt.get("controller_path", ""))), directory)
    responses = receipt.get("source_responses")
    if (controller.parent != directory or controller.suffix.lower() != ".pa0"
            or not isinstance(responses, list) or not responses
            or [item.get("response_id") if isinstance(item, dict) else None for item in responses]
            != list(range(1, len(responses) + 1))):
        raise RetirementError("runtime checkpoint controller or response inventory differs")
    expected_names = [controller.stem + ".pa" + str(index) for index in range(len(responses) + 1)]
    if [item.get("name") if isinstance(item, dict) else None for item in members] != expected_names:
        raise RetirementError("runtime checkpoint must enumerate exactly its numbered family")
    retired = set(retired_paths)
    inherited = {}
    for item in members:
        path = directory / item["name"]
        size, sha = item.get("bytes"), item.get("sha256")
        if (isinstance(size, bool) or not isinstance(size, int) or size <= 0
                or not isinstance(sha, str) or len(sha) != 64
                or any(char not in "0123456789abcdef" for char in sha.lower())
                or path.is_symlink() or (path not in retired and (
                    not path.is_file() or path.stat().st_size != size))):
            raise RetirementError(f"sealed runtime member differs: {path}")
        identity = {"manifest_role": "runtime_checkpoint_member", "bytes": size, "sha256": sha}
        if path in records and any(records[path][key] != identity[key] for key in ("bytes", "sha256")):
            raise RetirementError(f"conflicting sealed runtime member: {path}")
        inherited[path] = identity
    return inherited


def _assert_runtime_retirement_unprotected(artifact_root: Path, target: Path) -> None:
    """Reuse the current-GUI owner's explicit source protection projection."""
    from msplatform.execution.gui_source_protection import current_gui_source_retention

    if current_gui_source_retention(artifact_root, target):
        raise RetirementError("stopped runtime remains a current GUI source")


def _runtime_scope_path(document: dict[str, Any], target: Path) -> Path | None:
    """Validate the explicit stopped scope in a plan or completed receipt."""
    if "stopped_checkpoint_runtime" not in document:
        return None
    scope = document["stopped_checkpoint_runtime"]
    if (document.get("retirement_mode") != "completed_experiment"
            or not isinstance(scope, dict) or set(scope) != {"writing_stopped", "checkpoint"}
            or scope["writing_stopped"] is not True or not isinstance(scope["checkpoint"], dict)):
        raise RetirementError("invalid stopped checkpoint runtime scope")
    record = scope["checkpoint"]
    if set(record) != {"path", "bytes", "sha256"} or not isinstance(record["path"], str):
        raise RetirementError("invalid stopped runtime checkpoint record")
    path = _under(target / record["path"], target)
    if record["path"] != path.relative_to(target).as_posix():
        raise RetirementError("runtime checkpoint scope path must be canonical run-relative")
    try:
        verify_record("stopped runtime checkpoint", {**record, "exists": True}, base_dir=target,
                      retention_classifier=classify_file)
    except (AssertionError, KeyError, OSError, TypeError, ValueError) as exc:
        raise RetirementError("stopped runtime checkpoint identity differs") from exc
    return path


def _freeze_stopped_consumers(
    paths: Iterable[Path], artifact_root: Path, target: Path, owner: str,
    *, _leases: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Bind stopped consumers to this owner decision without changing their state.

    Writer/child-process cessation is the owner's explicit confirmation at the
    existing entry point.  Leases, current GUI use and sealed small identities
    are independently rechecked here; missing manifests never imply cessation.
    """
    result = []
    paths = tuple(paths)
    if not paths:
        return result
    seen = set()
    leases = _leases if _leases is not None else protection.load_capacity_protection_leases(artifact_root)
    for path in paths:
        run = _under(path, artifact_root)
        if (run in seen or run == target or path.is_symlink() or not run.is_dir()
                or run.parent not in _owner_run_roots(artifact_root, owner)):
            raise RetirementError("approved stopped consumer must be a unique same-owner project run")
        seen.add(run)
        config, summary, manifest = (_json(run / name) for name in (
            "run_config.json", "summary.json", "run_manifest.json"))
        if (config.get("run_id") != run.name or manifest.get("run_id") != run.name
                or summary.get("run_id") not in {None, run.name}
                or config.get("project") != owner or manifest.get("project") != owner
                or manifest.get("status") != "checkpoint" or summary.get("status") != "checkpoint"):
            raise RetirementError("approved stopped consumer identity or checkpoint state differs")
        if protection.path_is_protected(run, leases["protected_paths"]):
            raise RetirementError("approved stopped consumer has an active protection lease")
        _assert_runtime_retirement_unprotected(artifact_root, run)
        config_record = manifest.get("run_config")
        summary_records = [record for record in manifest.get("outputs", [])
                           if isinstance(record, dict)
                           and record_path(record, base_dir=run) == run / "summary.json"]
        if (not isinstance(config_record, dict) or record_path(config_record, base_dir=run) != run / "run_config.json"
                or len(summary_records) != 1):
            raise RetirementError("approved stopped consumer must seal its local config and summary")
        records = {}
        for name, record in (("run_config", config_record), ("summary", summary_records[0])):
            try:
                verify_record("approved stopped consumer " + name, record, base_dir=run,
                              retention_classifier=classify_file)
            except (AssertionError, KeyError, OSError, TypeError, ValueError) as exc:
                raise RetirementError("approved stopped consumer sealed evidence differs") from exc
            records[name] = {"path": str(run / (name + ".json")), "bytes": record["bytes"],
                             "sha256": str(record["sha256"]).upper()}
        if not (structured_target_references(config, target, target.name)
                | structured_target_references(manifest, target, target.name)):
            raise RetirementError("approved stopped consumer does not reference this retirement target")
        manifest_path = run / "run_manifest.json"
        result.append({"run_path": str(run), "run_id": run.name, "owner": owner, **records,
                       "manifest": {"path": str(manifest_path), "bytes": manifest_path.stat().st_size,
                                    "sha256": file_sha256(manifest_path)}})
    return sorted(result, key=lambda item: item["run_path"])



def _freeze_closed_diagnostic_consumers(
    paths: Iterable[Path], authorities: dict[str, dict[str, Any]], artifact_root: Path,
    target: Path, owner: str, *, _leases: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Bind explicitly abandoned, capacity-sealed diagnostic checkpoints."""
    from msplatform.execution.historical_capacity_evidence import read_historical_capacity_owner

    if not isinstance(authorities, dict):
        raise RetirementError("closed consumer authorities must be an explicit mapping")
    leases = _leases if _leases is not None else protection.load_capacity_protection_leases(artifact_root)
    result = []
    seen = set()
    for supplied in paths:
        run = _under(supplied, artifact_root)
        if (run in seen or run == target or supplied.is_symlink() or not run.is_dir()
                or run.parent not in _owner_run_roots(artifact_root, owner)):
            raise RetirementError("closed consumer must be a unique same-owner project run")
        seen.add(run)
        authority = authorities.get(str(run))
        required = {"manifest", "closure", "workflow_result", "process_receipt", "usage",
                    "execution_request", "capacity_session", "completion", "writing_stopped", "abandonment_reason"}
        if (not isinstance(authority, dict) or set(authority) != required
                or authority["writing_stopped"] is not True
                or not isinstance(authority["abandonment_reason"], str)
                or not authority["abandonment_reason"].strip()):
            raise RetirementError("closed consumer needs explicit stopped-owner evidence and reason")
        if protection.path_is_protected(run, leases["protected_paths"]):
            raise RetirementError("closed consumer has an active protection lease")
        _assert_runtime_retirement_unprotected(artifact_root, run)
        try:
            if record_path(authority["manifest"]) != run / "run_manifest.json":
                raise ValueError("consumer manifest path differs")
            resolved = read_historical_capacity_owner(authority["manifest"],
                stopped_receipt_record=authority["closure"], consumer_artifact_root=artifact_root)
            if Path(resolved["run_directory"]) != run or Path(resolved["artifact_root"]) != artifact_root:
                raise ValueError("consumer capacity owner differs")
            closure = _json(record_path(authority["closure"]))
            role = closure.get("role")
            if role == "capacity_only_administrative_closure" and "schema_version" not in closure:
                raw_inventory = closure.get("files_before")
            elif (role == "capacity_only_stopped_diagnostic" and type(closure.get("schema_version")) is int
                  and closure["schema_version"] == 1):
                raw_inventory = closure.get("before_inventory")
            else:
                raise ValueError("consumer closure has no supported administrative inventory")
            if not isinstance(raw_inventory, dict):
                raise ValueError("consumer closure inventory differs")
            inventory = {}
            for path, identity in raw_inventory.items():
                if not isinstance(path, str):
                    raise ValueError("consumer closure inventory path differs")
                canonical = path.replace("\\", "/")
                if (not canonical or canonical.startswith("/") or ":" in canonical
                        or posixpath.normpath(canonical) != canonical or ".." in canonical.split("/")
                        or canonical.casefold() in inventory):
                    raise ValueError("consumer closure inventory path differs")
                if isinstance(identity, list) and len(identity) == 2:
                    size, digest = identity
                elif isinstance(identity, dict):
                    size, digest = identity.get("bytes"), identity.get("sha256")
                else:
                    raise ValueError("consumer closure inventory identity differs")
                if type(size) is not int or size < 0 or not isinstance(digest, str):
                    raise ValueError("consumer closure inventory identity differs")
                inventory[canonical.casefold()] = (size, digest.upper())
            sealed = closure["seal"]
            if sealed["ledger_entry"].get("consumers"):
                raise ValueError("consumer capacity range has active consumers")
            manifest = _json(run / "run_manifest.json")
            config = _json(run / "run_config.json")
            summary = _json(run / "summary.json")
            if (manifest.get("status") != "checkpoint" or summary.get("status") != "checkpoint"
                    or manifest.get("run_id") != run.name or config.get("run_id") != run.name
                    or config.get("project") != owner or manifest.get("project") != owner):
                raise ValueError("consumer checkpoint identity differs")
            summaries = [record for record in manifest.get("outputs", [])
                         if record_path(record, base_dir=run) == run / "summary.json"]
            if len(summaries) != 1:
                raise ValueError("consumer summary is not bound by checkpoint")
            verify_record("closed consumer checkpoint summary", summaries[0], base_dir=run)
            expected_paths = {
                "workflow_result": run.parent.parent / "scratch" / "workflow_results" / run.name / "result.json",
                "process_receipt": run / "logs" / "operation_0001.process.json",
                "usage": run / "logs" / "operation_0001.usage.json",
                "execution_request": run / "inputs" / "execution_request.json",
                "capacity_session": run / "logs" / "capacity_session.json",
            }
            for key, expected in expected_paths.items():
                if record_path(authority[key]) != expected:
                    raise ValueError("consumer evidence path differs: " + key)
                verify_record("closed consumer " + key, authority[key])
            workflow = _json(expected_paths["workflow_result"])
            process = _json(expected_paths["process_receipt"])
            usage = _json(expected_paths["usage"])
            request = _json(expected_paths["execution_request"])
            session = _json(expected_paths["capacity_session"])
            released = closure.get("lease_release") if role == "capacity_only_administrative_closure" else closure.get("release")
            if (session.get("role") != "artifact_workflow_capacity_session"
                    or session.get("owner") != f"run-artifact-workflow:{owner}:{run.name}"
                    or session.get("source_protection_leases") != []
                    or not isinstance(released, dict)
                    or released.get("role") != "artifact_capacity_protection_lease_deletion"
                    or released.get("deleted") is not True or released.get("lease_id") != session.get("lease_id")):
                raise ValueError("consumer capacity-session release differs")
            if (workflow.get("status") != "failed" or workflow.get("stage") != "finalization"
                    or workflow.get("writers_confirmed") is not True
                    or Path(workflow.get("run_directory", "")).resolve() != run
                    or Path(workflow.get("execution_request", "")).resolve() != expected_paths["execution_request"]
                    or len(request.get("expected_operation_ids", [])) != 1):
                raise ValueError("consumer workflow writer confirmation differs")
            observation = process["observation"]; release = process["host_release"]
            last = usage["last_process_observation"]; sample = last["sample"]
            pid = observation["root_process_id"]; birth = observation["root_process_started_at_utc_ticks"]
            start = usage["process_start"]
            if (process.get("error") is not None or type(observation.get("exit_code")) is not int
                    or Path(observation.get("usage_path", "")).resolve() != expected_paths["usage"]
                    or type(pid) is not int or pid <= 0 or type(birth) is not int or birth <= 0
                    or start.get("root_process_id") != pid or start.get("root_process_started_at_utc_ticks") != birth
                    or last.get("root_process_id") != pid or last.get("root_process_started_at_utc_ticks") != birth
                    or last.get("root_exit_confirmed") is not True
                    or last.get("wait_phase") != "immutable_drain_confirmed_empty"
                    or sample.get("ancestry_complete") is not True or sample.get("active_process_ids")
                    or sample.get("unknown_ancestry_process_ids")
                    or release.get("inherited") is not False or release.get("error") is not None
                    or not isinstance(release.get("token"), str) or not release["token"]
                    or release.get("result") != {"status": "released", "token": release["token"]}):
                raise ValueError("consumer writer or drain remains unknown")
            completion_path = run / "results" / "execution_completion.json"
            if authority["completion"] is None:
                if completion_path.exists():
                    raise ValueError("consumer completion appeared")
            else:
                if record_path(authority["completion"]) != completion_path:
                    raise ValueError("consumer completion path differs")
                verify_record("closed consumer completion", authority["completion"])
                completion = _json(completion_path)
                stage_wire_version(completion, "completion")
                if (completion.get("run_id") != run.name or completion.get("project") != owner
                        or completion.get("status") not in {"success", "failed"}
                        or record_path(completion["execution_request"]) != expected_paths["execution_request"]):
                    raise ValueError("consumer completion identity differs")
                verify_record("consumer completion request", completion["execution_request"])
                from msplatform.contracts.native_process_receipt import validate_writer_completion
                writers = completion["writer_completion"]
                validate_writer_completion(writers_stopped=workflow["writers_confirmed"],
                    expected_operation_ids=tuple(request["expected_operation_ids"]),
                    operations=writers["operations"], resource_releases=writers["resource_releases"])
                if (len(writers["operations"]) != 1 or len(writers["resource_releases"]) != 1
                        or writers["operations"][0]["observation"].get("process_id") != pid
                        or writers["operations"][0]["observation"].get("process_started_at_utc_ticks") != birth
                        or writers["operations"][0]["observation"].get("returncode") != observation.get("exit_code")
                        or writers["resource_releases"][0]["completion_receipt"].get("host_release") != release):
                    raise ValueError("consumer completion and process receipt differ")
            bound_records = [authority["manifest"], sealed["run_config"], summaries[0],
                             authority["execution_request"], authority["process_receipt"], authority["usage"],
                             authority["capacity_session"]]
            if authority["completion"] is not None:
                bound_records.append(authority["completion"])
            for record in bound_records:
                path = record_path(record, base_dir=run)
                try:
                    relative = path.relative_to(run).as_posix().casefold()
                except ValueError as exc:
                    raise ValueError("consumer evidence is outside its run") from exc
                if inventory.get(relative) != (record["bytes"], str(record["sha256"]).upper()):
                    raise ValueError("consumer closure inventory differs from supplied evidence")
            if not (structured_target_references(config, target, target.name)
                    | structured_target_references(manifest, target, target.name)):
                raise ValueError("closed consumer does not reference this target")
        except (AssertionError, KeyError, OSError, TypeError, ValueError) as exc:
            raise RetirementError("closed consumer evidence differs: " + str(exc)) from exc
        result.append({"run_path": str(run), "run_id": run.name, "owner": owner,
                       "mode": "capacity_sealed_owner_abandoned", "authority": copy.deepcopy(authority),
                       "config": copy.deepcopy(sealed["run_config"]), "summary": copy.deepcopy(summaries[0])})
    if set(authorities) != {str(run) for run in seen}:
        raise RetirementError("closed consumer authority scope differs")
    return sorted(result, key=lambda item: item["run_path"])

def _verify_stopped_consumers(
    document: dict[str, Any], target: Path, *, _leases: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Recheck the same frozen list for apply, pending replay and verification."""
    approved = document.get("approved_stopped_consumers", [])
    if not isinstance(approved, list):
        raise RetirementError("approved stopped consumers must be a frozen list")
    if not approved:
        return []
    if _runtime_scope_path(document, target) is None:
        if (document.get("retirement_mode") != "completed_experiment"
                or not document.get("failed_payload_equivalence") or not document.get("selected_heavy_paths")
                or any(not isinstance(row, dict) or row.get("mode") != "capacity_sealed_owner_abandoned" for row in approved)):
            raise RetirementError("stopped consumer approval is limited to supported owner scope")
        paths = [Path(row["run_path"]) for row in approved]
        authorities = {row["run_path"]: row["authority"] for row in approved}
        refreshed = _freeze_closed_diagnostic_consumers(paths, authorities, Path(document["artifact_root"]),
                                                         target, document["owner"], _leases=_leases)
        if refreshed != approved:
            raise RetirementError("approved closed consumer evidence changed")
        return refreshed
    if any(not isinstance(item, dict) or not isinstance(item.get("run_path"), str) for item in approved):
        raise RetirementError("approved stopped consumer record is invalid")
    refreshed = _freeze_stopped_consumers(
        [Path(item["run_path"]) for item in approved], Path(document["artifact_root"]), target, document["owner"],
        _leases=_leases)
    if refreshed != approved:
        raise RetirementError("approved stopped consumer evidence changed")
    return refreshed


def _selected_heavy_paths(value: Iterable[str] | None) -> list[str] | None:
    """Validate an explicit owner selection without inferring scientific roles."""
    if value is None:
        return None
    if isinstance(value, str):
        raise RetirementError("selected heavy paths must be a collection")
    paths = list(value)
    if (not paths or any(not isinstance(p, str) or not p or "\\" in p
            or Path(p).is_absolute() or ":" in p or p != posixpath.normpath(p)
            or any(part in {"", ".", ".."} for part in p.split("/")) for p in paths)
            or len({p.casefold() for p in paths}) != len(paths)):
        raise RetirementError("selected heavy paths must be nonempty unique canonical run-relative paths")
    return sorted(paths)


def _selected_heavy_records(inventory: list[dict[str, Any]], selected: list[str] | None,
                            *, failed_equivalence: dict[str, Any] | None = None) -> list[dict[str, Any]]:
    heavy = [item for item in inventory if item["retention_role"] in HEAVY_ROLES]
    if selected is None:
        return heavy
    chosen = [item for item in heavy if item["path"] in selected]
    proved = {row["target_path"] for row in (failed_equivalence or {}).get("files", [])}
    if ({item["path"] for item in chosen} != set(selected)
            or any((not item.get("manifest_sha256") or not item.get("manifest_role"))
                   and not (item.get("identity_source") == "failed_equivalence" and item["path"] in proved)
                   for item in chosen)):
        raise RetirementError("selected paths must identify sealed governed heavy payload only")
    return chosen



def validate_failed_payload_equivalence(
    artifact_root: Path, target_run: Path,
    paths: dict[str, dict[str, Any]], *, expected_proof: dict[str, Any] | None = None,
    removed_paths: Iterable[str] = (),
) -> dict[str, Any]:
    """Verify explicit failed-owner payloads against published keeper outputs.

    This read-only admission does not authorize or perform retirement.
    Each target maps to an explicit published artifact reference and member key.
    """
    from msplatform.execution.capacity_ledger import load_capacity_ledger
    from msplatform.contracts.native_process_receipt import validate_writer_completion
    from msplatform.results.artifacts import open_artifact

    root = artifact_root.resolve(strict=True)
    target = _under(target_run, root)
    if not isinstance(paths, dict) or not paths:
        raise RetirementError("explicit target and keeper members are required")
    selected = _selected_heavy_paths(paths.keys())
    removed = set(removed_paths)
    if not removed.issubset(selected) or (removed and expected_proof is None):
        raise RetirementError("missing target requires frozen equivalence evidence")
    previous = {row["target_path"]: row for row in (expected_proof or {}).get("files", [])}
    if expected_proof is not None and set(previous) != set(selected):
        raise RetirementError("frozen equivalence scope differs")
    failed = _load_run(target, allowed_statuses=("failed",), label="target")
    target_records = _manifest_records(failed, inherit_heavy_identity=True)
    summary_path = target / "summary.json"
    completion_path = target / "results" / "execution_completion.json"
    if summary_path not in target_records or completion_path not in target_records:
        raise RetirementError("failed summary or completion is not manifest-bound")
    completion = _json(completion_path)
    stage_wire_version(completion, "completion")
    if (completion.get("status") != "failed"
            or completion.get("run_id") != target.name
            or completion.get("project") != failed["config"].get("project")
            or failed["summary"].get("writers_stopped") is not True):
        raise RetirementError("failed completion or stopped-writer identity differs")
    request_record = completion.get("execution_request")
    try:
        request_path = record_path(request_record, base_dir=target)
        if request_path not in target_records:
            raise RetirementError("execution request is not manifest-bound")
        verify_record("execution request", request_record, base_dir=target)
        request = _json(request_path)
        writers = completion["writer_completion"]
        validate_writer_completion(writers_stopped=failed["summary"]["writers_stopped"],
            expected_operation_ids=tuple(request["expected_operation_ids"]),
            operations=writers["operations"], resource_releases=writers["resource_releases"])
    except (KeyError, TypeError, ValueError, OSError) as exc:
        raise RetirementError("failed writer completion or request is invalid") from exc
    ledger = load_capacity_ledger(root)
    relative = target.relative_to(root).as_posix()
    entry = next((row for row in ledger["objects"] if row["path"] == relative), None) if ledger else None
    if (entry is None or entry.get("owner") != failed["config"].get("project")
            or entry.get("class") != "rebuildable_payload" or entry.get("status") != "ready"
            or entry.get("pin") is not True or entry.get("consumers") or entry.get("disposition")
            or not str(entry.get("retention_reason", "")).startswith("owner sealed stopped payload; ")
            or type(entry.get("bytes")) is not int or entry["bytes"] <= 0):
        raise RetirementError("failed payload lacks sealed capacity ownership")
    roles = completion.get("file_roles")
    if not isinstance(roles, dict):
        raise RetirementError("failed completion lacks file roles")
    rows = []
    opened_keepers = {}
    for name in selected:
        source = _under(target / name, target)
        selected_keeper = paths[name]
        if (not isinstance(selected_keeper, dict) or set(selected_keeper) != {"reference", "member"}
                or not isinstance(selected_keeper["member"], str) or not selected_keeper["member"]):
            raise RetirementError("keeper requires explicit artifact reference and member")
        try:
            # This cache lives only for this validation call.  Bind the full
            # explicit reference, including every manifest field and product ID.
            reference_key = json.dumps(selected_keeper["reference"], sort_keys=True,
                                       separators=(",", ":"), allow_nan=False)
            if reference_key not in opened_keepers:
                opened_keepers[reference_key] = open_artifact(
                    selected_keeper["reference"], expected_kind="geometry_artifact")
            artifact = opened_keepers[reference_key]
            if artifact.producer.get("status") != "success" or artifact.producer.get("project") != failed["config"].get("project"):
                raise RetirementError("keeper project or terminal status differs")
            keeper = _under(artifact.manifest_location.parent, root)
            retained_path = _under(artifact.data_path(selected_keeper["member"]), keeper)
            record = artifact.data_records[selected_keeper["member"]]
        except (KeyError, TypeError, ValueError, AssertionError, OSError) as exc:
            raise RetirementError("keeper published artifact or member differs") from exc
        if keeper == target or source != target / name or source.is_symlink():
            raise RetirementError("target payload is linked or not independent")
        if name in removed:
            if source.exists():
                raise RetirementError("retired target payload reappeared")
        elif not source.is_file():
            raise RetirementError("target payload is missing")
        if roles.get(str(source)) != "solver_native_binary":
            raise RetirementError("payload is not an owned native output")
        keeper_entry = next((row for row in ledger["objects"]
            if row["path"] == keeper.relative_to(root).as_posix()), None)
        if (keeper_entry is None or keeper_entry.get("owner") != failed["config"].get("project")
                or keeper_entry.get("status") != "ready" or keeper_entry.get("pin") is not True
                or keeper_entry.get("class") != "rebuildable_payload" or keeper_entry.get("disposition")):
            raise RetirementError("keeper capacity owner is not pinned and ready")
        size = previous[name]["bytes"] if name in removed else source.stat().st_size
        if classify_file(source, bytes_count=size) not in HEAVY_ROLES:
            raise RetirementError("target is not a governed heavy payload")
        target_sha = previous[name]["sha256"] if name in removed else file_sha256(source)
        if record["bytes"] != size or target_sha.upper() != str(record["sha256"]).upper():
            raise RetirementError("target and published keeper bytes differ")
        rows.append(dict(target_path=name, keeper_reference=artifact.reference,
            keeper_member=selected_keeper["member"], keeper_path=str(retained_path),
            bytes=size, sha256=target_sha.upper()))
    if not removed and sum(row["bytes"] for row in rows) > entry["bytes"]:
        raise RetirementError("selected payload exceeds sealed capacity ownership")
    result = dict(schema_version=1, role="failed_payload_equivalence",
        target_run=str(target),
        target_manifest_sha256=file_sha256(target / "run_manifest.json"),
        completion_sha256=file_sha256(completion_path), files=rows)
    if expected_proof is not None and result != expected_proof:
        raise RetirementError("frozen failed equivalence evidence differs")
    return result

def _verify_retirement_receipt(
    run_dir: Path, receipt: dict[str, Any], *, retired_paths: set[Path],
    removed_records: list[dict[str, Any]],
    consumed_paths: set[Path] | None = None,
    _leases: dict[str, Any] | None = None,
) -> dict[str, Any]:
    owner_mode = receipt.get("retirement_mode") == "completed_experiment"
    expected_status = "completed_experiment_payload_retired" if owner_mode else "superseded_payload_retired"
    if receipt.get("role") != "solver_review_retirement_receipt" or receipt.get("lifecycle_status") != expected_status:
        raise RetirementError("retirement receipt is not complete")
    if receipt.get("target_run_id") != run_dir.name:
        raise RetirementError("retirement target identity differs")
    for name in ("run_config.json", "summary.json", "run_manifest.json"):
        if not (run_dir / name).is_file():
            raise RetirementError(f"required historical record missing: {name}")
    if file_sha256(run_dir / "run_manifest.json") != receipt["target_manifest"]["sha256"]:
        raise RetirementError("original run manifest changed")
    # Receipts written before failed-target retirement existed can only have
    # described successful targets, so preserve their verification contract.
    target_status = receipt.get("target_terminal_status", "success")
    runtime_checkpoint_path = _runtime_scope_path(receipt, run_dir)
    runtime_mode = runtime_checkpoint_path is not None
    gui_mode = _prepared_gui_scope(receipt)
    selected = _selected_heavy_paths(receipt.get("selected_heavy_paths"))
    if selected is not None and (not owner_mode or runtime_mode):
        raise RetirementError("selected heavy scope requires ordinary owner completion")
    allowed_statuses = {"checkpoint"} if runtime_mode or gui_mode else (
        {"success", "failed", "interrupted"} if owner_mode else {"success", "failed"})
    if target_status not in allowed_statuses:
        raise RetirementError("retirement target terminal status is invalid")
    manifest_status = _json(run_dir / "run_manifest.json").get("status")
    summary = _json(run_dir / "summary.json")
    legacy_initialization_summary = receipt.get(
        "target_legacy_initialization_summary", False
    )
    if not isinstance(legacy_initialization_summary, bool):
        raise RetirementError("retirement target legacy summary flag is invalid")
    if manifest_status != target_status or (
        summary.get("status") != target_status
        and not (
            legacy_initialization_summary
            and target_status == "success"
            and summary == LEGACY_INITIALIZATION_SUMMARY
        )
        and not (gui_mode and summary.get("status") == "gui_replay_prepared")
    ):
        raise RetirementError("retirement target terminal status differs")
    if owner_mode:
        if (receipt.get("owner") != _json(run_dir / "run_config.json").get("project")
                or not str(receipt.get("owner_abandonment_reason", "")).strip()
                or any(receipt.get(key) for key in (
                    "replacement_run_path", "replacement_run_id", "replacement_manifest",
                    "compatibility_assertion", "compatibility_checks",
                ))):
            raise RetirementError("completed experiment owner decision is invalid")
    else:
        replacement = Path(receipt["replacement_run_path"])
        replacement_state = _load_run(replacement, label="replacement",
            allowed_statuses=("checkpoint",) if gui_mode else ("success",), prepared_gui_checkpoint=gui_mode)
        replacement_records = _manifest_records(replacement_state)
        if gui_mode:
            _prepared_gui_inventory(replacement_state, replacement_records)
        if file_sha256(replacement / "run_manifest.json") != receipt["replacement_manifest"]["sha256"]:
            raise RetirementError("replacement run manifest changed")
    _verify_stopped_consumers(receipt, run_dir, _leases=_leases)
    records = {}
    if gui_mode:
        state = _load_run(run_dir, allowed_statuses=("checkpoint",), prepared_gui_checkpoint=True)
        records = _manifest_records(state,
            retired_paths={_under(run_dir / item["path"], run_dir) for item in receipt["removed_files"]},
            inherit_heavy_identity=True, consumed_paths=consumed_paths)
        _prepared_gui_inventory(state, records)
    if runtime_mode:
        state = _load_run(run_dir, allowed_statuses=("checkpoint",), stopped_checkpoint_runtime=True)
        retired_paths = {_under(run_dir / item["path"], run_dir) for item in receipt["removed_files"]}
        records = _manifest_records(state, retired_paths=retired_paths, inherit_heavy_identity=True,
                                    consumed_paths=consumed_paths)
        members = _runtime_checkpoint_members(state, runtime_checkpoint_path, records, retired_paths)
        if retired_paths != set(members) or any(
            item.get("bytes") != members[_under(run_dir / item["path"], run_dir)]["bytes"]
            or str(item.get("sha256", "")).upper()
            != members[_under(run_dir / item["path"], run_dir)]["sha256"].upper()
            for item in receipt["removed_files"]
        ):
            raise RetirementError("retired runtime scope differs from its sealed checkpoint inventory")
    if selected is not None:
        proof = receipt.get("failed_payload_equivalence")
        if proof is not None:
            members = {row["target_path"]: {"reference": row["keeper_reference"],
                       "member": row["keeper_member"]} for row in proof["files"]}
            if sorted(members) != selected:
                raise RetirementError("failed equivalence receipt scope differs")
            from msplatform.io.file_identity import guarded_file_identity
            with ExitStack() as guards:
                guarded = set()
                for row in proof["files"]:
                    manifest = row["keeper_reference"]["manifest"]
                    for path, size, digest in ((Path(manifest["path"]), manifest["bytes"], manifest["sha256"]),
                                               (Path(row["keeper_path"]), row["bytes"], row["sha256"])):
                        path = _under(path, Path(receipt["artifact_root"]))
                        if path not in guarded:
                            guards.enter_context(guarded_file_identity(path, expected_bytes=size, expected_sha256=digest))
                            guarded.add(path)
                validate_failed_payload_equivalence(Path(receipt["artifact_root"]), run_dir, members,
                    expected_proof=proof, removed_paths=selected)
        _selected_heavy_records(receipt["removed_files"], selected, failed_equivalence=proof)
        if sorted(item["path"] for item in receipt["removed_files"]) != selected:
            raise RetirementError("retired payload differs from selected heavy scope")
        state = _load_run(run_dir, allowed_statuses=allowed_statuses, prepared_gui_checkpoint=gui_mode)
        records = _manifest_records(state, retired_paths=retired_paths, inherit_heavy_identity=True,
                                    consumed_paths=consumed_paths)
        for item in removed_records:
            record = records.get(_under(run_dir / item["path"], run_dir))
            evidence = next((row for row in (proof or {}).get("files", []) if row["target_path"] == item["path"]), None)
            if record is None and evidence is not None:
                if item["bytes"] != evidence["bytes"] or item["sha256"].upper() != evidence["sha256"].upper():
                    raise RetirementError("selected retired payload differs from equivalence evidence")
            elif not record or item["bytes"] != record["bytes"] or item["sha256"].upper() != record["sha256"].upper():
                raise RetirementError("selected retired payload differs from sealed manifest")
    elif consumed_paths is not None and not records:
        state = _load_run(run_dir, allowed_statuses=allowed_statuses,
                          allow_legacy_initialization_summary=legacy_initialization_summary)
        records = _manifest_records(state, retired_paths=retired_paths, inherit_heavy_identity=True,
                                    consumed_paths=consumed_paths)
    for item in removed_records:
        if (run_dir / item["path"]).exists():
            raise RetirementError(f"retired heavy payload reappeared: {item['path']}")
    for item in receipt["preserved_files"]:
        path = run_dir / item["path"]
        if consumed_paths is not None and path.resolve() not in consumed_paths:
            continue
        bound = records.get(path.resolve())
        verified = bound is not None and classify_file(path, bytes_count=item["bytes"]) not in HEAVY_ROLES
        if (not path.is_file() or path.stat().st_size != item["bytes"]
                or (verified and (bound["bytes"], bound["sha256"]) != (item["bytes"], item["sha256"]))
                or (not verified and file_sha256(path) != item["sha256"])):
            raise RetirementError(f"preserved evidence identity differs: {item['path']}")
    return {
        "schema_version": 1,
        "role": "solver_review_retirement_verification",
        "status": "PASS",
        "run_id": run_dir.name,
        "target_terminal_status": target_status,
        "replacement_run_id": receipt["replacement_run_id"],
        "removed_bytes": receipt["removed_bytes"],
    }


def verify_retirement(run_dir: Path, *, consumed_paths: Iterable[str] | None = None) -> dict[str, Any]:
    """Verify using the standalone public protection reader when needed."""
    return _verify_retirement_with_leases(run_dir, consumed_paths=consumed_paths, _leases=None)


def _verify_retirement_with_leases(
    run_dir: Path, *, consumed_paths: Iterable[str] | None = None,
    _leases: dict[str, Any] | None,
) -> dict[str, Any]:
    """Verify complete retirement, or an explicit preserved-file consumption scope."""
    _, _, history = select_retirement_receipt(run_dir)
    if not history:
        raise RetirementError("retirement receipt is missing")
    consumed = None
    if consumed_paths is not None:
        names = list(consumed_paths)
        preserved = {row["path"] for row in history[-1][1]["preserved_files"]}
        if (not names or any(not isinstance(name, str) or not name or "\\" in name or ":" in name
                             or name.startswith("/") or ".." in name.split("/")
                             or posixpath.normpath(name) != name for name in names)
                or len(set(names)) != len(names) or not set(names).issubset(preserved)):
            raise RetirementError("retirement consumption requires unique canonical preserved paths")
        consumed = {_under(run_dir / name, run_dir) for name in names}
    retired = set(_prior_retired_paths(history, run_dir))
    previous = None
    removed_records = []
    for path, receipt in history:
        if previous is not None:
            previous_path, previous_receipt = previous
            expected = {item["path"]: (item["bytes"], item["sha256"])
                        for item in previous_receipt["preserved_files"]}
            expected[previous_path.name] = (previous_path.stat().st_size, file_sha256(previous_path))
            if {item["path"]: (item["bytes"], item["sha256"])
                    for item in receipt["original_file_inventory"]} != expected:
                raise RetirementError("retirement batch inventory differs from previous remainder")
        if len(history) > 1:
            selected = _selected_heavy_paths(receipt.get("selected_heavy_paths"))
            _selected_heavy_records(receipt["removed_files"], selected)
            original = {item["path"]: (item["bytes"], item["sha256"])
                        for item in receipt["original_file_inventory"]}
            removed = {item["path"]: (item["bytes"], item["sha256"])
                       for item in receipt["removed_files"]}
            preserved = {item["path"]: (item["bytes"], item["sha256"])
                         for item in receipt["preserved_files"]}
            if (receipt.get("lifecycle_status") != "completed_experiment_payload_retired"
                    or len(original) != len(receipt["original_file_inventory"])
                    or removed.keys() & preserved.keys() or original != {**removed, **preserved}
                    or receipt.get("removed_bytes") != sum(item["bytes"] for item in receipt["removed_files"])):
                raise RetirementError("retirement batch inventory partition differs")
        removed_records.extend(receipt["removed_files"])
        previous = (path, receipt)
    result = _verify_retirement_receipt(
        run_dir, history[-1][1], retired_paths=retired, removed_records=removed_records, consumed_paths=consumed, _leases=_leases)
    if consumed is not None:
        result.update(scope="consumer_projection", consumed_paths=sorted(names))
    if len(history) > 1:
        result.update(retirement_batches=len(history),
                      removed_bytes=sum(receipt["removed_bytes"] for _, receipt in history))
    return result


def main(argv: Iterable[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Verify a historical solver-review retirement receipt.")
    parser.add_argument("--verify", type=Path, required=True)
    args = parser.parse_args(argv)
    try:
        result = verify_retirement(args.verify.resolve())
    except RetirementError as exc:
        print(json.dumps({"role": "solver_review_retirement_error", "status": "FAIL", "error": str(exc)}, indent=2))
        return 2
    print(json.dumps(result, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
