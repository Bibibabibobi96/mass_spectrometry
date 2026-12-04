"""Compose public artifact layout checks with read-only recorded PA validation."""
from __future__ import annotations
import argparse
import json
from pathlib import Path
from msplatform.adapters.simion.recorded_pa_layout import verify_common_pa_family_cache
from msplatform.execution.artifact_cache_contract import INTEGRATION_CACHE_ROOT_BY_ROLE
from msplatform.execution.verify_artifact_layout import (
    CACHE_SHA256, verify_artifacts_root as verify_generic_artifacts_root, verify_formal,
    verify_integration_cache_entry, verify_project, verify_verified_pulse_cache_entry,
)


def verify_artifacts_root(projects: Path, verify_hashes: bool = False) -> None:
    """Run generic artifact checks followed by the SIMION-owned cache check."""
    artifacts = projects.parent
    for owner in ("common", "platform"):
        simion = artifacts / owner / "simion"
        if simion.exists():
            if not simion.is_dir() or {item.name for item in simion.iterdir()} != {"pa_family_cache"}:
                raise AssertionError(f"artifacts/{owner}/simion: unexpected SIMION artifact entries")
            verify_common_pa_family_cache(simion / "pa_family_cache", verify_hashes=verify_hashes)
    verify_generic_artifacts_root(projects, verify_hashes=verify_hashes)


def add_layout_verification_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("root", type=Path)
    parser.add_argument("--verify-hashes", action="store_true")
    parser.add_argument("--archived-releases-only", action="store_true")
    parser.add_argument("--project")
    parser.add_argument("--repository-root", type=Path)
    parser.add_argument("--cache-entry", type=Path)
    parser.add_argument("--expected-cache-role")
    parser.add_argument("--expected-cache-key")
    parser.add_argument("--expected-cache-project")
    parser.add_argument("--allow-noncurrent-generation", action="store_true")


def run_layout_verification(args: argparse.Namespace, parser: argparse.ArgumentParser) -> int:
    projects = args.root.resolve()
    if args.cache_entry is not None:
        if projects.name != "projects" or not projects.is_dir():
            raise AssertionError("artifact layout root must be the artifacts/projects directory")
        required = (args.expected_cache_role, args.expected_cache_key, args.expected_cache_project)
        if any(value is None for value in required):
            parser.error("narrow cache verification requires role, key, and project")
        cache_root_name = INTEGRATION_CACHE_ROOT_BY_ROLE.get(args.expected_cache_role)
        if cache_root_name is None:
            parser.error("expected cache role is not registered")
        expected_key_directory = (projects / args.expected_cache_project / "cache"
                                  / cache_root_name / args.expected_cache_key).resolve()
        entry = args.cache_entry.resolve()
        if cache_root_name == "verified_pulse":
            if entry != expected_key_directory:
                raise AssertionError("cache entry path differs from its registered role")
            verify_verified_pulse_cache_entry(entry, workspace_root=projects.parent.parent, verify_hashes=True)
        else:
            try:
                relative_entry = entry.relative_to(expected_key_directory / "generations")
            except ValueError as exc:
                raise AssertionError("cache entry path differs from its registered role") from exc
            if len(relative_entry.parts) != 1 or CACHE_SHA256.fullmatch(relative_entry.name) is None:
                raise AssertionError("cache entry path differs from its registered role")
            manifest = verify_integration_cache_entry(
                entry, expected_role=args.expected_cache_role, expected_key=args.expected_cache_key,
                expected_project_id=args.expected_cache_project, verify_hashes=True,
            )
            pointer = json.loads((expected_key_directory / "current_generation.json").read_text(encoding="utf-8-sig"))
            if (not args.allow_noncurrent_generation
                    and (pointer.get("generation_sha256") != manifest.get("generation_sha256")
                         or pointer.get("payload_sha256") != manifest.get("payload_sha256"))):
                raise AssertionError("cache generation pointer differs from frozen payload")
        print("CACHE_ENTRY=PASS "
              f"ROLE={args.expected_cache_role} KEY={args.expected_cache_key} HASHES=True")
        return 0
    verify_artifacts_root(projects, verify_hashes=args.verify_hashes)
    repository_root = args.repository_root.resolve() if args.repository_root else None
    project_dirs = [project for project in projects.iterdir() if project.is_dir()]
    for collection in ("components", "assemblies"):
        root = projects.parent / collection
        if root.is_dir():
            project_dirs.extend(project for project in root.iterdir() if project.is_dir())
    if args.project:
        matches = [project for project in project_dirs if project.name == args.project]
        if len(matches) != 1:
            raise FileNotFoundError(f"artifact owner must be unique and present: {args.project}")
        project_dirs = matches
    if args.archived_releases_only:
        for project in project_dirs:
            verify_formal(project, args.verify_hashes, repository_root)
        print(f"FORMAL_ASSET_LAYOUT=PASS PROJECTS={len(project_dirs)} HASHES={args.verify_hashes}")
        return 0
    totals = [verify_project(project, args.verify_hashes, repository_root) for project in project_dirs]
    print(f"ARTIFACT_LAYOUT=PASS PROJECTS={len(totals)} RUNS={sum(x for x, _ in totals)} "
          f"ARCHIVES={sum(y for _, y in totals)} HASHES={args.verify_hashes}")
    return 0
