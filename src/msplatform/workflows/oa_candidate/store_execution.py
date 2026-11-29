"""OA Candidate Store source protection and recovery adapters."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from pathlib import Path
from typing import Any, Iterable, Mapping

from msplatform.contracts.machine_contracts import load_json
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import record_path, validate_file_record


def execution_context_from_record(path: Path):
    """Construct the explicit managed context transported by an OA CLI."""
    import shutil
    from msplatform.execution.context import ExecutionContext
    document = load_json(path)
    powershell = document.get("powershell_executable") or shutil.which("pwsh")
    if not powershell:
        raise ValueError("OA execution requires PowerShell 7")
    return ExecutionContext(workspace=Path(document["workspace"]),
        python_executable=Path(document["python_executable"]),
        powershell_executable=Path(powershell),
        tools={name: Path(value) for name, value in document.get("tools", {}).items()},
        host_state_path=Path(document["host_state_path"]), policy_path=Path(document["policy_path"]),
        execution_root=Path(document["execution_root"]) if document.get("execution_root") else None,
        capacity_policy_path=Path(document["capacity_policy_path"]) if document.get("capacity_policy_path") else None,
        stage_policy_path=Path(document["stage_policy_path"]) if document.get("stage_policy_path") else None)


def store_manifest_asset(store: Any, manifest_path: Path) -> str | None:
    """Return the native-stage identity for a Store run manifest, if it is one."""
    try:
        parts = manifest_path.resolve().relative_to(store.root).parts
    except ValueError:
        return None
    if len(parts) < 6 or parts[:2] != ("assets", "native_stage") or parts[4] != "runs":
        raise ValueError("OA Store source identity differs")
    return parts[3]


@contextmanager
def guard_store_manifests(store: Any, records: Iterable[Mapping[str, Any]]):
    """Hold selected Store or historical parents through outer publication."""
    from msplatform.execution.native_source_guard import guard_stopped_store_evidence
    from msplatform.io.manifest_records import require_completed_terminal_publication
    unique = {Path(record["path"]).resolve(): validate_file_record(record, "OA source manifest")
              for record in records}
    required = set()
    with ExitStack() as guards:
        for record in unique.values():
            manifest_path = record_path(record).resolve(strict=True)
            asset_id = store_manifest_asset(store, manifest_path)
            if asset_id is None:
                if manifest_path.name != "run_manifest.json":
                    raise ValueError("OA external source requires a run manifest")
                run_root = manifest_path.parent
                require_completed_terminal_publication(manifest_path)
                guards.enter_context(guarded_file_identity(manifest_path,
                    expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
                manifest = load_json(manifest_path)
                held = {manifest_path}
                local_records = [manifest.get("run_config"), *manifest.get("inputs", {}).values(),
                                 *manifest.get("outputs", [])]
                for item in local_records:
                    if not isinstance(item, Mapping) or not isinstance(item.get("path"), str):
                        continue
                    value = validate_file_record(item, "OA historical source file")
                    path = record_path(value, base_dir=run_root).resolve(strict=True)
                    if not path.is_relative_to(run_root) or path in held:
                        continue
                    guards.enter_context(guarded_file_identity(path,
                        expected_bytes=value["bytes"], expected_sha256=value["sha256"]))
                    held.add(path)
                continue
            state = store.asset_status(asset_id)["state"]
            if state == "ready":
                asset_root = guards.enter_context(store.claim_verified(asset_id))
                if asset_root != store.root.joinpath(*manifest_path.relative_to(store.root).parts[:4]):
                    raise ValueError("OA Store source owner differs")
                required.add(asset_id)
            elif state == "failed":
                manifest, hold_records = guards.enter_context(guard_stopped_store_evidence(store, record))
                hold_records(manifest["outputs"])
            else:
                raise ValueError("OA Store source stage is not terminal")
        yield tuple(sorted(required))


def declare_science_files(session: Any) -> None:
    """Declare actual run files for the existing retention implementation."""
    from msplatform.execution.retention import classify_file
    paths = [path for path in session.artifact_run_dir.rglob("*") if path.is_file()]
    config = load_json(session.run_config)
    paths.extend(Path(value) for value in config.get("inputs", {}).values() if Path(value).is_file())
    for path in paths:
        if str(path.resolve()) not in session.file_roles:
            session.declare_file(path, classify_file(path))


def recover_store_stage(context: Any, *, artifact_store: Any, stage_asset_id: str,
                        store_run_id: str, project: str, modes: set[str]) -> dict[str, Any]:
    """Replay one terminal OA Store stage and any outer publication."""
    from msplatform.execution.owner import recover_managed_native_store_stage
    stage = artifact_store.asset_status(stage_asset_id)
    runs = Path(stage["path"]) / "runs"
    candidates = list(runs.iterdir()) if runs.is_dir() else []
    if len(candidates) != 1 or not candidates[0].is_dir():
        raise ValueError("OA recovery requires one terminal run")
    manifest_path = candidates[0] / "run_manifest.json"
    if manifest_path.is_file():
        manifest = load_json(manifest_path)
        if (manifest.get("role") != "simulation_run_manifest" or manifest.get("project") != project
                or manifest.get("mode") not in modes or manifest.get("run_id") != candidates[0].name):
            raise ValueError("recovery stage is not the requested OA workflow")
    stage_recovered = recover_managed_native_store_stage(artifact_store, stage_asset_id, context=context)
    status = artifact_store.run_status(store_run_id)
    if status["publication_status"] in {"ready", "publishing"}:
        run_recovered = artifact_store.recover_run_publication(store_run_id)
    elif status["execution_status"] == "failed" and status["publication_status"] == "unpublished":
        run_recovered = False
    else:
        raise ValueError("OA Store run is not eligible for publication recovery")
    return dict(stage_recovered=stage_recovered, run_recovered=run_recovered,
        stage=artifact_store.asset_status(stage_asset_id), run=artifact_store.run_status(store_run_id))
