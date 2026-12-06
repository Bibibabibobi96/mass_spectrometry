"""Compose public artifact layout checks with read-only recorded PA validation."""
from __future__ import annotations
import json
from pathlib import Path
from msplatform.adapters.simion.recorded_pa_layout import verify_common_pa_family_cache
from msplatform.execution.resources.workspace_paths import resolve_run_artifact_root
from msplatform.execution.artifact_cache_contract import INTEGRATION_CACHE_ROOT_BY_ROLE
from msplatform.execution.verify_artifact_layout import (
    CACHE_SHA256, require_artifact_layout_root, verify_artifacts_root as verify_generic_artifacts_root, verify_formal,
    verify_integration_cache_entry, verify_project, verify_verified_pulse_cache_entry,
)


def verify_artifacts_root(artifacts: Path, verify_hashes: bool = False, *, historical: bool = False) -> dict[str, Path]:
    """Run selected inventory checks and the corresponding SIMION cache check."""
    collections = verify_generic_artifacts_root(artifacts, verify_hashes=verify_hashes, historical=historical)
    owner = "common" if historical else "platform"
    if owner in collections:
        simion = collections[owner] / "simion"
        if simion.exists():
            if not simion.is_dir() or {item.name for item in simion.iterdir()} != {"pa_family_cache"}:
                raise AssertionError(f"artifacts/{owner}/simion: unexpected SIMION artifact entries")
            verify_common_pa_family_cache(simion / "pa_family_cache", verify_hashes=verify_hashes)
    return collections


class LayoutUsageError(ValueError):
    """The selected inventory arguments are incomplete or inconsistent."""


def run_layout_verification(
    *, root: Path, historical: bool = False, verify_hashes: bool = False,
    archived_releases_only: bool = False, project: str | None = None,
    repository_root: Path | None = None, cache_entry: Path | None = None,
    expected_cache_role: str | None = None, expected_cache_key: str | None = None,
    expected_cache_owner: str | None = None, expected_cache_owner_kind: str | None = None,
    allow_noncurrent_generation: bool = False,
) -> dict:
    """Verify one explicit inventory owner/selection without CLI or Store writes."""
    try:
        artifacts = require_artifact_layout_root(root)
    except ValueError as exc:
        raise LayoutUsageError(str(exc)) from exc
    if cache_entry is not None:
        required = (expected_cache_role, expected_cache_key, expected_cache_owner)
        if any(value is None for value in required):
            raise LayoutUsageError("narrow cache verification requires role, key, and owner")
        if CACHE_SHA256.fullmatch(expected_cache_key) is None:
            raise LayoutUsageError("expected cache key must be SHA-256")
        cache_root_name = INTEGRATION_CACHE_ROOT_BY_ROLE.get(expected_cache_role)
        if cache_root_name is None:
            raise LayoutUsageError("expected cache role is not registered")
        owner_id = expected_cache_owner
        if historical:
            if expected_cache_owner_kind is not None:
                raise LayoutUsageError("historical cache comes from projects; omit --expected-cache-owner-kind")
            if not owner_id or Path(owner_id).name != owner_id or owner_id in {".", ".."} or any(
                char not in "abcdefghijklmnopqrstuvwxyz0123456789_" for char in owner_id
            ):
                raise LayoutUsageError("historical cache owner must be a project identifier")
            owner_root = artifacts / "projects" / owner_id
        else:
            if expected_cache_owner_kind is None:
                raise LayoutUsageError("current cache verification requires --expected-cache-owner-kind")
            try:
                owner_root = resolve_run_artifact_root(artifacts, owner_kind=expected_cache_owner_kind, owner_id=owner_id)
            except ValueError as exc:
                raise LayoutUsageError(str(exc)) from exc
        expected_key_directory = owner_root / "cache" / cache_root_name / expected_cache_key
        if expected_key_directory.resolve() != expected_key_directory:
            raise AssertionError("cache key directory must stay within its registered owner without links")
        entry = cache_entry.resolve()
        if cache_root_name == "verified_pulse":
            if entry != expected_key_directory:
                raise AssertionError("cache entry path differs from its registered role")
            verify_verified_pulse_cache_entry(entry, workspace_root=artifacts.parent, verify_hashes=True)
        else:
            try:
                relative_entry = entry.relative_to(expected_key_directory / "generations")
            except ValueError as exc:
                raise AssertionError("cache entry path differs from its registered role") from exc
            if len(relative_entry.parts) != 1 or CACHE_SHA256.fullmatch(relative_entry.name) is None:
                raise AssertionError("cache entry path differs from its registered role")
            manifest = verify_integration_cache_entry(
                entry, expected_role=expected_cache_role, expected_key=expected_cache_key,
                expected_project_id=owner_id, verify_hashes=True,
            )
            pointer = json.loads((expected_key_directory / "current_generation.json").read_text(encoding="utf-8-sig"))
            if (not allow_noncurrent_generation
                    and (pointer.get("generation_sha256") != manifest.get("generation_sha256")
                         or pointer.get("payload_sha256") != manifest.get("payload_sha256"))):
                raise AssertionError("cache generation pointer differs from frozen payload")
        return dict(kind="cache", role=expected_cache_role, key=expected_cache_key, verify_hashes=True)
    collections = verify_artifacts_root(artifacts, verify_hashes=verify_hashes, historical=historical)
    scope = "historical" if historical else "current"
    repository_root = repository_root.resolve() if repository_root else None
    owner_collections = ("projects",) if historical else ("components", "assemblies")
    project_dirs = [project for name in owner_collections if name in collections
                    for project in collections[name].iterdir() if project.is_dir()]
    if project:
        matches = [project for project in project_dirs if project.name == project]
        if len(matches) != 1:
            raise FileNotFoundError(f"artifact owner must be unique and present: {project}")
        project_dirs = matches
    if archived_releases_only:
        for project in project_dirs:
            verify_formal(project, verify_hashes, repository_root)
        return dict(kind="formal", projects=len(project_dirs), verify_hashes=verify_hashes, scope=scope)
    totals = [verify_project(project, verify_hashes, repository_root) for project in project_dirs]
    return dict(kind="inventory", projects=len(totals), runs=sum(x for x, _ in totals),
                archives=sum(y for _, y in totals), verify_hashes=verify_hashes, scope=scope)
