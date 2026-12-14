"""Publish and discover verified single-worker SIMION observations.

An aggregate parallel peak is never divided by process count. Profiles retain
the actual work-unit count of the worker providing the observed memory peak.
Legacy completed one-process bootstrap receipts remain readable.
"""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256
from msplatform.execution.simion_dispatch import RESOURCE_IDENTITY_KEYS


PROFILE_ROLE = "simion_resource_profile"
PROFILE_FILENAME = "simion_resource_profile.json"


def _load_json(path: Path, description: str) -> dict[str, Any]:
    try:
        document = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ValueError(f"cannot read {description}: {path}") from exc
    if not isinstance(document, dict):
        raise ValueError(f"{description} must be a JSON object: {path}")
    return document


def _positive_int(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 1:
        raise ValueError(f"{name} must be a positive integer")
    return value


def _inside_run(run_dir: Path, relative_path: str, name: str) -> Path:
    path = (run_dir / relative_path).resolve()
    try:
        path.relative_to(run_dir.resolve())
    except ValueError as exc:
        raise ValueError(f"{name} escapes its run directory") from exc
    return path


def publish_resource_profile(
    *, run_id: str, resource_usage_path: Path, dispatch_plan_path: Path,
    resource_usage_relative_path: str = "results/resource_usage.json",
    dispatch_plan_relative_path: str = "inputs/simion_repository_dispatch_plan.json",
) -> dict[str, Any]:
    """Build a profile from current or explicitly versioned historical receipts."""
    usage = _load_json(resource_usage_path, "resource usage")
    plan = _load_json(dispatch_plan_path, "dispatch plan")
    if usage.get("role") != "multipole_resource_usage" or usage.get("status") != "completed":
        raise ValueError("resource usage must be a completed multipole receipt")
    if plan.get("role") != "simion_repository_dispatch_plan":
        raise ValueError("dispatch plan role is not simion_repository_dispatch_plan")
    waves = plan.get("waves")
    if not isinstance(waves, list) or len(waves) != 1 or not isinstance(waves[0], dict):
        raise ValueError("dispatch plan must contain exactly one wave")
    plan_version = plan.get("schema_version")
    usage_version = usage.get("schema_version")
    is_current = plan_version == 3 and usage_version == 3
    is_historical_observation = plan_version == 2 and usage_version == 2
    if is_current:
        first_observation = usage.get("initial_observation")
        if not isinstance(first_observation, dict) or "first_formal_observation" in usage:
            raise ValueError("current resource profile requires only initial_observation")
    elif is_historical_observation:
        first_observation = usage.get("first_formal_observation")
        if not isinstance(first_observation, dict) or "initial_observation" in usage:
            raise ValueError("historical resource profile requires only first_formal_observation")
    else:
        first_observation = None
    is_observation = is_current or is_historical_observation
    is_legacy = not is_observation and waves[0].get("kind") == "bootstrap" and waves[0].get("batch_count") == 1
    legacy_wave = usage.get("execution_wave")
    if is_legacy and legacy_wave is not None and (
        not isinstance(legacy_wave, dict) or legacy_wave.get("process_count") != 1
    ):
        raise ValueError("legacy resource usage must represent exactly one process")
    if not is_observation and not is_legacy:
        raise ValueError("resource profile requires a versioned initial observation")
    identity = plan.get("resource_identity")
    if not isinstance(identity, dict) or identity.get("solver") != "SIMION":
        raise ValueError("dispatch plan has no SIMION resource identity")
    # Admission tracks the managed process tree, not merely its resident set:
    # a SIMION child may have large committed/private memory that is not visible
    # in the root working-set sample.  Older receipts lack the managed field,
    # so retain their historical working-set fallback.
    if is_observation:
        peak = first_observation.get("peak_managed_memory_bytes")
        if not isinstance(peak, int) or isinstance(peak, bool) or peak < 1:
            peak = first_observation.get("peak_working_set_bytes")
    else:
        peak = usage.get("peak_process_tree_managed_memory_bytes")
        if not isinstance(peak, int) or isinstance(peak, bool) or peak < 1:
            peak = usage.get("peak_process_tree_working_set_bytes")
    batches = waves[0].get("batches")
    if not isinstance(batches, list) or not batches or not isinstance(batches[0], dict):
        raise ValueError("dispatch plan has no observed batch work-unit count")
    observed_batch_work_units = _positive_int(
        batches[0].get("count"), "observed batch work-unit count"
    )
    selected_later_worker = False
    worker = usage.get("per_process_memory_observation")
    if is_observation and worker is not None:
        if not isinstance(worker, dict):
            raise ValueError("per-process memory observation must be an object")
        worker_peak = _positive_int(worker.get("peak_managed_memory_bytes"), "worker memory peak")
        worker_count = _positive_int(worker.get("work_units"), "worker work-unit count")
        _positive_int(worker.get("root_process_id"), "worker process ID")
        _positive_int(worker.get("root_process_started_at_utc_ticks"), "worker creation identity")
        if not isinstance(worker.get("process"), str) or not worker["process"]:
            raise ValueError("worker process name is required")
        if worker_peak > _positive_int(peak, "initial observation memory peak"):
            peak, observed_batch_work_units = worker_peak, worker_count
            selected_later_worker = True
    result = {
        "schema_version": 1,
        "role": PROFILE_ROLE,
        "resource_identity": {key: identity.get(key) for key in RESOURCE_IDENTITY_KEYS},
        "per_batch_peak_working_set_bytes": _positive_int(
            peak,
            "peak_process_tree_working_set_bytes",
        ),
        "observed_batch_work_units": observed_batch_work_units,
        "source": {
            "run_id": run_id,
            "resource_usage": {
                "path": resource_usage_relative_path,
                "sha256": file_sha256(resource_usage_path),
            },
            "dispatch_plan": {
                "path": dispatch_plan_relative_path,
                "sha256": file_sha256(dispatch_plan_path),
            },
        },
    }
    if is_observation and not selected_later_worker:
        cpu = first_observation.get("process_cpu_percent")
        if isinstance(cpu, (int, float)) and not isinstance(cpu, bool) and cpu >= 0:
            result["per_batch_cpu_percent"] = float(cpu)
    return result


def _profile_from_verified_run(run_dir: Path) -> dict[str, Any] | None:
    manifest_path = run_dir / "run_manifest.json"
    if not manifest_path.is_file():
        return None
    try:
        manifest = _load_json(manifest_path, "run manifest")
        if manifest.get("role") != "simulation_run_manifest" or manifest.get("status") != "success":
            return None
        records = manifest.get("outputs")
        if not isinstance(records, list):
            return None
        matches = [
            record for record in records
            if isinstance(record, dict) and Path(str(record.get("path", ""))).name == PROFILE_FILENAME
        ]
        if len(matches) != 1:
            return None
        record = matches[0]
        profile_path = Path(str(record["path"]))
        if not profile_path.is_absolute():
            profile_path = run_dir / profile_path
        if not profile_path.is_file() or file_sha256(profile_path) != str(record.get("sha256", "")).upper():
            return None
        profile = _load_json(profile_path, "resource profile")
        if profile.get("role") != PROFILE_ROLE or profile.get("schema_version") != 1:
            return None
        source = profile.get("source")
        if not isinstance(source, dict) or source.get("run_id") != manifest.get("run_id"):
            return None
        for name in ("resource_usage", "dispatch_plan"):
            source_record = source.get(name)
            if not isinstance(source_record, dict) or not isinstance(source_record.get("path"), str):
                return None
            source_path = _inside_run(run_dir, source_record["path"], f"profile {name}")
            if not source_path.is_file() or file_sha256(source_path) != str(source_record.get("sha256", "")).upper():
                return None
        rebuilt = publish_resource_profile(
            run_id=str(manifest["run_id"]),
            resource_usage_path=_inside_run(run_dir, source["resource_usage"]["path"], "profile resource usage"),
            dispatch_plan_path=_inside_run(run_dir, source["dispatch_plan"]["path"], "profile dispatch plan"),
            resource_usage_relative_path=source["resource_usage"]["path"],
            dispatch_plan_relative_path=source["dispatch_plan"]["path"],
        )
        # Historical evidence predates the loading-policy dimension. Missing
        # means unspecified, never the new consumer's named projection policy.
        comparable = dict(profile)
        comparable["resource_identity"] = dict(profile.get("resource_identity", {}))
        comparable["resource_identity"].setdefault("field_loading_policy_id", None)
        return profile if rebuilt == comparable else None
    except (KeyError, TypeError, ValueError):
        return None


def discover_resource_profiles(runs_root: Path) -> list[dict[str, Any]]:
    """Return only manifest-verified single-process bootstrap profiles."""
    if not runs_root.is_dir():
        return []
    profiles = [
        profile for run_dir in sorted(runs_root.iterdir()) if run_dir.is_dir()
        for profile in [_profile_from_verified_run(run_dir)] if profile is not None
    ]
    return profiles


def discover_store_resource_profiles(artifact_store: Any) -> list[dict[str, Any]]:
    """Return verified profiles only from native runs registered in this Store."""
    with artifact_store._db() as db:
        table = db.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_run_ids'"
        ).fetchone()
        rows = [] if table is None else db.execute(
            """SELECT n.run_id,n.asset_id,a.path FROM native_run_ids n
               JOIN assets a ON a.id=n.asset_id WHERE a.state='ready' ORDER BY n.run_id"""
        ).fetchall()
    native_root = (artifact_store.root / "assets" / "native_stage").resolve()
    profiles = []
    for run_id, asset_id, stored_path in rows:
        if not all(isinstance(value, str) and value for value in (run_id, asset_id, stored_path)):
            continue
        relative = Path(stored_path)
        if relative.is_absolute():
            continue
        asset_dir = (artifact_store.root / relative).resolve()
        try:
            asset_dir.relative_to(native_root)
            run_dir = (asset_dir / "runs" / run_id).resolve()
            run_dir.relative_to(asset_dir / "runs")
        except ValueError:
            continue
        if asset_dir != artifact_store.root / relative or run_dir.parent != asset_dir / "runs":
            continue
        profile = _profile_from_verified_run(run_dir)
        if profile is not None and profile["source"]["run_id"] == run_id:
            profiles.append(profile)
    return profiles


def _profiles_from_manifest_summary(run_dir: Path) -> list[dict[str, Any]]:
    """Read case profiles only from a successful manifest-covered summary."""
    manifest_path = run_dir / "run_manifest.json"
    if not manifest_path.is_file():
        return []
    try:
        manifest = _load_json(manifest_path, "run manifest")
        if manifest.get("role") != "simulation_run_manifest" or manifest.get("status") != "success":
            return []
        records = manifest.get("outputs")
        if not isinstance(records, list):
            return []
        profiles: list[dict[str, Any]] = []
        for record in records:
            if not isinstance(record, dict) or not isinstance(record.get("path"), str):
                continue
            path_value = Path(record["path"])
            summary_path = path_value.resolve() if path_value.is_absolute() else _inside_run(
                run_dir, record["path"], "summary output"
            )
            try:
                summary_path.relative_to(run_dir.resolve())
            except ValueError:
                continue
            if not summary_path.is_file() or file_sha256(summary_path) != str(record.get("sha256", "")).upper():
                continue
            summary = _load_json(summary_path, "summary output")
            declarations = summary.get("simion_case_resource_profiles")
            if not isinstance(declarations, list):
                continue
            for declaration in declarations:
                if not isinstance(declaration, dict):
                    continue
                identity = declaration.get("resource_identity")
                peak = declaration.get("per_batch_peak_working_set_bytes")
                if (
                    not isinstance(identity, dict)
                    or identity.get("solver") != "SIMION"
                    or isinstance(peak, bool)
                    or not isinstance(peak, int)
                    or peak < 1
                ):
                    continue
                profiles.append({
                    "resource_identity": identity,
                    "per_batch_peak_working_set_bytes": peak,
                    "observed_batch_work_units": 1,
                    "source": {"run_id": manifest.get("run_id"), "summary": str(summary_path)},
                })
        return profiles
    except (KeyError, OSError, TypeError, ValueError):
        return []


def discover_case_resource_profiles(runs_root: Path) -> list[dict[str, Any]]:
    """Discover only manifest-verified complete-case peak observations."""
    if not runs_root.is_dir():
        return []
    return [
        profile for run_dir in sorted(runs_root.iterdir()) if run_dir.is_dir()
        for profile in _profiles_from_manifest_summary(run_dir)
    ]


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    subparsers = parser.add_subparsers(dest="command", required=True)
    publish = subparsers.add_parser("publish")
    publish.add_argument("--run-id", required=True)
    publish.add_argument("--resource-usage", type=Path, required=True)
    publish.add_argument("--dispatch-plan", type=Path, required=True)
    publish.add_argument("--resource-usage-relative-path", default="results/resource_usage.json")
    publish.add_argument("--dispatch-plan-relative-path", default="inputs/simion_repository_dispatch_plan.json")
    publish.add_argument("--output", type=Path, required=True)
    discover = subparsers.add_parser("discover")
    source = discover.add_mutually_exclusive_group(required=True)
    source.add_argument("--runs-root", type=Path)
    source.add_argument("--store-root", type=Path)
    discover.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.command == "publish":
        document = publish_resource_profile(
            run_id=args.run_id, resource_usage_path=args.resource_usage,
            dispatch_plan_path=args.dispatch_plan,
            resource_usage_relative_path=args.resource_usage_relative_path,
            dispatch_plan_relative_path=args.dispatch_plan_relative_path,
        )
        message = "SIMION_RESOURCE_PROFILE=PASS"
    else:
        if args.store_root is not None:
            from msplatform.storage import ArtifactStore
            document = discover_store_resource_profiles(ArtifactStore(args.store_root, create=False))
        else:
            document = discover_resource_profiles(args.runs_root)
        message = f"SIMION_RESOURCE_PROFILES=PASS COUNT={len(document)}"
    args.output.parent.mkdir(parents=True, exist_ok=True)
    args.output.write_text(json.dumps(document, indent=2) + "\n", encoding="utf-8")
    print(message)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
