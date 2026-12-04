"""Compose public artifact layout checks with read-only recorded PA validation."""
from __future__ import annotations
import argparse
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


def add_layout_verification_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("root", type=Path, help="artifact total root, above owner collections")
    parser.add_argument("--historical", action="store_true", help="inspect only read-only projects/common history")
    parser.add_argument("--verify-hashes", action="store_true")
    parser.add_argument("--archived-releases-only", action="store_true")
    parser.add_argument("--project")
    parser.add_argument("--repository-root", type=Path)
    parser.add_argument("--cache-entry", type=Path)
    parser.add_argument("--expected-cache-role")
    parser.add_argument("--expected-cache-key")
    parser.add_argument("--expected-cache-owner")
    parser.add_argument("--expected-cache-owner-kind", choices=("component", "assembly"))
    parser.add_argument("--allow-noncurrent-generation", action="store_true")


def run_layout_verification(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    try:
        artifacts = require_artifact_layout_root(args.root)
    except ValueError as exc:
        parser.error(str(exc))
    if args.cache_entry is not None:
        required = (args.expected_cache_role, args.expected_cache_key, args.expected_cache_owner)
        if any(value is None for value in required):
            parser.error("narrow cache verification requires role, key, and owner")
        if CACHE_SHA256.fullmatch(args.expected_cache_key) is None:
            parser.error("expected cache key must be SHA-256")
        cache_root_name = INTEGRATION_CACHE_ROOT_BY_ROLE.get(args.expected_cache_role)
        if cache_root_name is None:
            parser.error("expected cache role is not registered")
        owner_id = args.expected_cache_owner
        if args.historical:
            if args.expected_cache_owner_kind is not None:
                parser.error("historical cache comes from projects; omit --expected-cache-owner-kind")
            if not owner_id or Path(owner_id).name != owner_id or owner_id in {".", ".."} or any(
                char not in "abcdefghijklmnopqrstuvwxyz0123456789_" for char in owner_id
            ):
                parser.error("historical cache owner must be a project identifier")
            owner_root = artifacts / "projects" / owner_id
        else:
            if args.expected_cache_owner_kind is None:
                parser.error("current cache verification requires --expected-cache-owner-kind")
            try:
                owner_root = resolve_run_artifact_root(artifacts, owner_kind=args.expected_cache_owner_kind, owner_id=owner_id)
            except ValueError as exc:
                parser.error(str(exc))
        expected_key_directory = owner_root / "cache" / cache_root_name / args.expected_cache_key
        if expected_key_directory.resolve() != expected_key_directory:
            raise AssertionError("cache key directory must stay within its registered owner without links")
        entry = args.cache_entry.resolve()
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
                entry, expected_role=args.expected_cache_role, expected_key=args.expected_cache_key,
                expected_project_id=owner_id, verify_hashes=True,
            )
            pointer = json.loads((expected_key_directory / "current_generation.json").read_text(encoding="utf-8-sig"))
            if (not args.allow_noncurrent_generation
                    and (pointer.get("generation_sha256") != manifest.get("generation_sha256")
                         or pointer.get("payload_sha256") != manifest.get("payload_sha256"))):
                raise AssertionError("cache generation pointer differs from frozen payload")
        print("CACHE_ENTRY=PASS "
              f"ROLE={args.expected_cache_role} KEY={args.expected_cache_key} HASHES=True")
        return 0
    collections = verify_artifacts_root(artifacts, verify_hashes=args.verify_hashes, historical=args.historical)
    scope = "historical" if args.historical else "current"
    repository_root = args.repository_root.resolve() if args.repository_root else None
    owner_collections = ("projects",) if args.historical else ("components", "assemblies")
    project_dirs = [project for name in owner_collections if name in collections
                    for project in collections[name].iterdir() if project.is_dir()]
    if args.project:
        matches = [project for project in project_dirs if project.name == args.project]
        if len(matches) != 1:
            raise FileNotFoundError(f"artifact owner must be unique and present: {args.project}")
        project_dirs = matches
    if args.archived_releases_only:
        for project in project_dirs:
            verify_formal(project, args.verify_hashes, repository_root)
        print(f"FORMAL_ASSET_LAYOUT=PASS PROJECTS={len(project_dirs)} HASHES={args.verify_hashes} SCOPE={scope}")
        return 0
    totals = [verify_project(project, args.verify_hashes, repository_root) for project in project_dirs]
    print(f"ARTIFACT_LAYOUT=PASS PROJECTS={len(totals)} RUNS={sum(x for x, _ in totals)} "
          f"ARCHIVES={sum(y for _, y in totals)} HASHES={args.verify_hashes} SCOPE={scope}")
    return 0
