"""Pure argument transport and dispatch for the Candidate native stages."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def native_execution_context(plan: dict[str, Any], run_root: Path) -> tuple[str, str]:
    """Return the explicitly supplied host context and execution directory."""
    context = plan.get("host_context")
    if not isinstance(context, dict):
        raise ValueError("native execution requires an explicit host_context")
    execution = Path(plan.get("execution_run_directory") or run_root)
    return json.dumps(context), str(execution)


def _powershell(entrypoint: str, arguments: list[str]) -> list[str]:
    # The shared COMSOL launcher uses ProcessStartInfo.ArgumentList, which is
    # unavailable under Windows PowerShell 5.1.  Keep integrated commercial
    # workflows on the repository's PowerShell 7 runtime.
    return ["pwsh.exe", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", entrypoint, *arguments]

def _require_pass_report(path: Path) -> None:
    if not path.is_file() or "STATUS=PASS" not in path.read_text(encoding="utf-8", errors="replace"):
        raise RuntimeError(f"required PASS report is missing or failed: {path}")



from .candidate_comsol_stage import execute_comsol_stage
from .candidate_simion_stage import execute_simion_stage

def execute_candidate_stage(stage: dict[str, Any], plan: dict[str, Any], simion_exe: str, *, runtime: Any) -> dict[str, Any]:
    """Dispatch native stages; each stage owns its frozen scientific construction."""
    stage_id = stage["stage_id"]
    if stage_id == "comsol_candidate":
        return execute_comsol_stage(stage, plan, simion_exe, runtime=runtime)
    if stage_id == "simion_candidate":
        return execute_simion_stage(stage, plan, simion_exe, runtime=runtime)
    if stage_id == "cad_candidate":
        from msplatform.adapters.solidworks.saved_comsol_model import SavedModelCadExportRequest, export_saved_model
        from msplatform.io.manifest_records import file_record
        from .candidate_source_closure import verify_candidate_source_closure
        closure = plan["execution_source_closure"]
        verify_candidate_source_closure(closure)
        host, execution = native_execution_context(plan, Path(plan["run_root"]))
        root = Path(plan["run_root"])
        source_root = Path(closure["code_root"])
        sources = {row["source_id"]: dict(row, path=str(source_root / row["source_id"]))
                   for row in closure["sources"]}
        return export_saved_model(SavedModelCadExportRequest(
            file_record(Path(stage["model_path"]), "solver_native_binary"), Path(stage["output_dir"]),
            Path(closure["runtime"]["candidate_artifact_root"]).resolve().parents[1],
            Path(closure["runtime"]["python_executable"]).resolve()),
            source_root=source_root, source_records=sources, host_context=json.loads(host),
            run_id=plan["run_id"], execution_directory=Path(execution),
            task_path=root / "inputs/cad_export_task.m", report_path=root / "logs/cad_build.txt",
            completion_path=root / "logs/cad_completion.json", log_path=root / "logs/cad_launcher.log",
            run_command=lambda command, log, completion, role, env:
                runtime._run_managed_stage_command(command, log, plan, completion, role, env))
    raise ValueError(f"unsupported candidate native stage: {stage_id}")
