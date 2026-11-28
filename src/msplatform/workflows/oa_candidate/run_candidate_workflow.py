"""Execute one prepared oa-TOF candidate workflow without promoting it."""

from __future__ import annotations

import json
import os
import shutil
import sys
from datetime import datetime, timezone
from pathlib import Path
from contextlib import ExitStack
from typing import Any, Callable


from msplatform.backends.simion.native_stage_completion import append_native_stage_completion

from msplatform.contracts.machine_contracts import load_json, sha256
from msplatform.io.file_identity import FileIdentityGuard, guarded_file_identity
from msplatform.contracts.particle_count_policy import validate_standard_particle_count
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.inputs import python_import_roots
from msplatform.execution.retention import verify_record
from msplatform.execution.retention import file_record
from msplatform.io.manifest_records import require_completed_terminal_publication
from msplatform.execution import stage_reuse as candidate_stage_reuse
from msplatform.workflows.oa_candidate.candidate_source_closure import frozen_source_path, verify_candidate_source_closure
from msplatform.workflows.oa_candidate.prepare_candidate_run import (
    freeze_pa_producer_handoffs, plan_pa_producer_handoffs, validate_artifact_capacity,
)
from msplatform.backends.simion.simion_component_pa_plan import compile_component_pa_plan, sum_component_commitments


from msplatform.workflows.oa_candidate.candidate_stage_execution import execute_candidate_stage
from msplatform.workflows.oa_candidate.store_execution import (
    declare_science_files, guard_store_manifests, legacy_native_protection, recover_store_stage,
)

StageExecutor = Callable[[dict[str, Any], dict[str, Any], str], dict[str, Any]]
# A long candidate stage is evidence to inspect, never proof that a healthy
# external solver should be killed.  The runner records one warning and waits
# for its admitted child to complete naturally.
STAGE_PROCESS_WARNING_S = 4 * 60 * 60
CAD_PYTHON_PREFLIGHT_TIMEOUT_S = 30
REUSABLE_STAGES = ("comsol_candidate", "simion_candidate", "cad_candidate")
STAGE_SOURCE_PREFIXES = {
    "comsol_candidate": (
        "src/msplatform/backends/comsol/",
        "src/msplatform/workflows/oa_candidate/analyze_comsol_detector_events.py",
        "src/msplatform/workflows/oa_candidate/reference_analysis_core.py",
        "src/msplatform/workflows/resources/oatof_lifecycle_preflight.ps1",
        "src/msplatform/workflows/oa_candidate/candidate_stage_execution.py",
        "src/msplatform/workflows/oa_candidate/candidate_comsol_stage.py",
    ),
    "simion_candidate": (
        "src/msplatform/backends/simion/",
        "src/msplatform/particle_release/dotnet_gaussian_box_ion11.py",
        "src/msplatform/workflows/resources/oatof_lifecycle_preflight.ps1",
        "src/msplatform/backends/comsol/matlab/oatof_paths.m",
        "src/msplatform/workflows/oa_candidate/candidate_stage_execution.py",
        "src/msplatform/workflows/oa_candidate/candidate_simion_stage.py",
    ),
    "cad_candidate": (
        "src/msplatform/backends/comsol/",
        "src/msplatform/exporters/solidworks/",
        "src/msplatform/workflows/resources/oatof_lifecycle_preflight.ps1",
        "src/msplatform/workflows/oa_candidate/candidate_stage_execution.py",
        "src/msplatform/workflows/oa_candidate/candidate_cad_stage.py",
    ),
}
CAD_MATLAB_SOURCES = frozenset({
    "src/msplatform/backends/comsol/matlab/" + name for name in (
        "export_oatof_cad_step.m", "ms_export_oatof_to_solidworks.m",
        "oatof_cad_export_manifest.m", "run_candidate_cad_sync.m",
    )
})


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _rewrite_paths(value: Any, old_root: Path, new_root: Path) -> Any:
    if isinstance(value, dict):
        return {key: _rewrite_paths(item, old_root, new_root) for key, item in value.items()}
    if isinstance(value, list):
        return [_rewrite_paths(item, old_root, new_root) for item in value]
    if isinstance(value, str):
        try:
            relative = Path(value).resolve().relative_to(old_root.resolve())
        except (OSError, ValueError):
            return value
        return str(new_root / relative)
    return value


def _verify_campaign_binding(config: dict[str, Any]) -> None:
    binding = config.get("campaign_binding")
    if binding is None:
        return
    inputs = config.get("inputs", {})
    hashes = config.get("input_sha256", {})
    table = Path(inputs.get("experiment_campaign", ""))
    selection_path = Path(inputs.get("campaign_selection", ""))
    if (not table.is_file() or not selection_path.is_file()
            or sha256(table) != hashes.get("experiment_campaign")
            or sha256(selection_path) != hashes.get("campaign_selection")
            or sha256(table) != binding.get("campaign_sha256")
            or sha256(selection_path) != binding.get("selection_sha256")):
        raise ValueError("candidate campaign binding inputs changed")
    selection = load_json(selection_path)
    if (selection.get("role") != "oatof_campaign_selection"
            or selection.get("campaign_id") != binding.get("campaign_id")
            or selection.get("campaign_run_id") != binding.get("campaign_run_id")
            or selection.get("experiment_id") != binding.get("experiment_id")
            or selection.get("candidate_run_id") != config.get("run_id")
            or selection.get("particle_source_seed") != config.get("run_instance", {}).get("particle_source_seed")
            or selection.get("campaign_sha256") != sha256(table)):
        raise ValueError("candidate campaign selection identity differs")


def update_candidate_progress(run_root: Path, stage_results: list[dict[str, Any]],
                              declared_stages: list[dict[str, Any]]) -> dict[str, Any]:
    """Persist scientific progress without creating a second lifecycle manifest."""
    completed = {item.get("stage_id") for item in stage_results}
    ordered = stage_results + [
        {"stage_id": item["stage_id"], "status": "blocked"}
        for item in declared_stages if item["stage_id"] not in completed
    ]
    summary = {
        "schema_version": 1, "role": "oa_tof_candidate_run_summary", "status": "running",
        "candidate_decision": "no_candidate_decision", "acceptance_scope": None,
        "performance_claim_allowed": False, "failure_stage": None, "stages": ordered,
        "formal_modified": False, "recorded_at_utc": _utc_now(),
    }
    write_json_atomic(run_root.resolve() / "summary.json", summary)
    return summary


def start_candidate_run(plan_path: Path, *, initialized_config_path: Path | None = None,
                        run_root_override: Path | None = None) -> Path:
    """Materialize prepared science into an existing managed stage or isolated fixture."""
    plan_path = plan_path.resolve()
    plan = load_json(plan_path)
    if plan.get("role") != "oa_tof_candidate_run_plan":
        raise ValueError("input is not an oa-TOF candidate run plan")
    run_id = plan["run_id"]
    from msplatform.execution.artifact_naming import validate_run_id
    validate_run_id(run_id)
    planning_root = Path(plan["planning_root"]).resolve()
    run_root = (run_root_override or Path(plan["run_root"])).resolve()
    if plan_path != planning_root / "candidate_workflow_plan.json":
        raise ValueError("candidate plan is not located at its declared planning root")
    if run_root.parent.name != "runs" or run_root.name != run_id:
        raise ValueError("candidate run root does not match runs/<run_id>")
    if run_root.exists() and initialized_config_path is None:
        raise FileExistsError(f"candidate run already exists: {run_root}")
    initial = None
    if initialized_config_path is not None:
        if initialized_config_path.resolve(strict=True) != run_root / "run_config.json":
            raise ValueError("admitted package differs from the candidate root")
        initial = load_json(initialized_config_path)
        if (initial.get("schema_version") != 2 or initial.get("run_id") != run_id
                or initial.get("project") != "single_reflection_oa_tof_mass_analyzer"
                or initial.get("mode") != "design_candidate"
                or not initial.get("inputs", {}).get("execution_request")):
            raise ValueError("candidate requires the fresh managed stage package")
    if plan["formal_root"].get("mutation_allowed") or plan["promotion"].get("included"):
        raise ValueError("candidate plan requests forbidden formal mutation or promotion")
    baseline = Path(plan["formal_baseline_path_at_planning"])
    if plan["formal_baseline_sha256_at_planning"].lower() != sha256(baseline).lower():
        raise ValueError("formal baseline changed after candidate planning; regenerate the plan")
    verify_candidate_source_closure(plan.get("execution_source_closure", {}))
    config_template = load_json(planning_root / "run_config.template.json")
    if plan.get("campaign_binding") != config_template.get("campaign_binding"):
        raise ValueError("candidate plan and run config campaign bindings differ")
    _verify_campaign_binding(config_template)
    for key, value in config_template.get("inputs", {}).items():
        expected = config_template.get("input_sha256", {}).get(key, "")
        if not expected or sha256(Path(value)).lower() != expected.lower():
            raise ValueError(f"planned candidate input changed before run start: {key}")
    staging = planning_root / "materialized_run"
    if staging.exists():
        raise FileExistsError(f"candidate materialization staging already exists: {staging}")
    staging.mkdir()
    for name in ("inputs", "comsol", "simion", "cad", "results", "logs"):
        (staging / name).mkdir()
    shutil.copytree(planning_root / "inputs", staging / "inputs", dirs_exist_ok=True)
    planned_run_root = Path(plan["run_root"]).resolve()
    runtime_plan = _rewrite_paths(plan, planning_root, run_root)
    runtime_plan = _rewrite_paths(runtime_plan, planned_run_root, run_root)
    runtime_plan.update(status="RUNNING", started_at_utc=_utc_now(), run_root=str(run_root))
    write_json_atomic(staging / "candidate_workflow_plan.json", runtime_plan)
    run_config = _rewrite_paths(config_template, planning_root, run_root)
    run_config = _rewrite_paths(run_config, planned_run_root, run_root)
    if initial is not None:
        run_config = {**initial, **run_config, "schema_version": 2,
                      "inputs": {**initial["inputs"], **run_config["inputs"]}}
        request_path = Path(initial["inputs"]["execution_request"])
        run_config["input_sha256"]["execution_request"] = sha256(request_path)
    run_config["execution_source_closure"] = runtime_plan["execution_source_closure"]
    run_config["started_at_utc"] = runtime_plan["started_at_utc"]
    write_json_atomic(staging / "run_config.json", run_config)
    initial_summary = _candidate_summary("interrupted", [
        {"stage_id": "orchestration", "status": "interrupted"}], "orchestration_not_completed")
    write_json_atomic(staging / "summary.json", initial_summary)
    run_root.parent.mkdir(parents=True, exist_ok=True)
    if initial is None:
        os.replace(staging, run_root)
    else:
        for path in (staging / "inputs").iterdir():
            target = run_root / "inputs" / path.name
            if target.exists():
                raise FileExistsError(f"candidate input collides with admitted package: {target}")
            os.replace(path, target)
        for name in ("comsol", "simion", "cad", "results", "logs"):
            (run_root / name).mkdir(exist_ok=True)
        for name in ("candidate_workflow_plan.json", "run_config.json", "summary.json"):
            os.replace(staging / name, run_root / name)
        for child in staging.iterdir():
            child.rmdir()
        staging.rmdir()
    verify_candidate_source_closure(load_json(run_root / "candidate_workflow_plan.json")["execution_source_closure"])
    return run_root


def _candidate_summary(status: str, stage_results: list[dict[str, Any]],
                       failure_stage: str | None = None) -> dict[str, Any]:
    if status not in {"success", "failed", "interrupted"}:
        raise ValueError(f"unsupported candidate terminal status: {status}")
    if status == "success":
        if not stage_results or any(item.get("status") != "success" for item in stage_results):
            raise ValueError("success requires every declared candidate stage to be successful")
        decision = "candidate_accepted_not_promoted"
    else:
        decision = "no_candidate_decision"
    return {
        "schema_version": 1, "role": "oa_tof_candidate_run_summary", "status": status,
        "candidate_decision": decision,
        "acceptance_scope": "structural_build_and_contract" if status == "success" else None,
        "performance_claim_allowed": False, "failure_stage": failure_stage,
        "stages": stage_results, "formal_modified": False, "recorded_at_utc": _utc_now(),
    }


def _finalize_candidate_summary(run_root: Path, status: str, stage_results: list[dict[str, Any]],
                                failure_stage: str | None = None, *,
                                identity_guards: dict | None = None) -> dict[str, Any]:
    """Close the scientific summary; the managed Store stage owns publication."""
    run_root = run_root.resolve()
    config = load_json(run_root / "run_config.json")
    if run_root.name != config.get("run_id"):
        raise ValueError("run folder and run_config run_id differ")
    _verify_campaign_binding(config)
    runtime_plan = load_json(run_root / "candidate_workflow_plan.json")
    if status == "success":
        verify_candidate_source_closure(runtime_plan.get("execution_source_closure", {}))
    expected_stages = [item["stage_id"] for item in runtime_plan["stages"]]
    if [item.get("stage_id") for item in stage_results] != expected_stages:
        raise ValueError("stage results must cover every workflow stage in declared order")
    if status != "success" and not failure_stage:
        raise ValueError("non-success candidate runs require failure_stage")
    summary = _candidate_summary(status, stage_results, failure_stage)
    source_selection = config.get("inputs", {}).get("postprocess_source_selection")
    if source_selection:
        source_path = Path(source_selection)
        if (not source_path.is_relative_to(run_root)
                or sha256(source_path) != config["input_sha256"].get("postprocess_source_selection")):
            raise ValueError("Normal post-solve source selection is not frozen in this run")
        if load_json(source_path).get("science_reference") != config.get("provenance", {}).get("science_reference"):
            raise ValueError("Normal post-solve scientific provenance differs")
        summary["source_identity_verified"] = True
    model_save = config.get("provenance", {}).get("model_save_completion")
    if isinstance(model_save, dict) and model_save.get("status") == "unknown":
        summary.update(data_validity="unknown", model_save_status="unknown",
            scientific_result="not_evaluated_save_incomplete", candidate_decision="no_candidate_decision",
            failure_substage="gui_model_save",
            recovery_action="Use msplatform.workflows.historical_comsol_detector with explicit sealed sources and Store.",
            recovery_requirements="Only sufficient sealed CSV is eligible while model save completion is unknown; otherwise inspect original saved/recovery data. No implicit new solve.")
    native_record = config.get("provenance", {}).get("comsol_native_completion")
    if native_record is not None:
        receipt_path = run_root / "stage_receipts/comsol_native.json"
        if Path(native_record.get("path", "")).resolve() != receipt_path:
            raise ValueError("Native completion must be this run's original public phase receipt")
        verify_record("native completion receipt", native_record)
        receipt = load_json(receipt_path)
        expected = (candidate_stage_reuse.SCHEMA_VERSION, candidate_stage_reuse.RECEIPT_ROLE,
                    config["project"], run_root.name, "comsol_native", "success")
        actual = tuple(receipt.get(name) for name in
                       ("schema_version", "role", "project", "run_id", "stage_id", "status"))
        if actual != expected or set(receipt.get("outputs", {})) != {"model", "saved_context", "build_completion"}:
            raise ValueError("Native completion public receipt identity differs")
        model_record = receipt["outputs"]["model"]
        model = (run_root / model_record["path"]).resolve(strict=True)
        guard = (identity_guards or {}).get(model)
        if type(guard) is not FileIdentityGuard:
            raise ValueError("Producer native completion requires the same live file identity guard")
        guard.assert_matches(model, expected_bytes=model_record["bytes"], expected_sha256=model_record["sha256"])
        for name in ("saved_context", "build_completion"):
            verify_record("native " + name, receipt["outputs"][name], base_dir=run_root)
        summary["stages"].append({"stage_id": "comsol_native", "status": "success",
            "execution": "executed", "evidence": {"receipt": str(receipt_path)},
            "scope": "saved native solution only; extraction, scientific acceptance and sync are separate"})
    return summary


def _write_candidate_stage_receipt(run_root: Path, *, stage_id: str, context: dict,
                                   outputs: dict, identity_guards: dict) -> Path:
    """Serialize a scientific receipt independently of the managed package checkpoint."""
    config = load_json(run_root / "run_config.json")
    summary = load_json(run_root / "summary.json")
    candidate_stage_reuse._validate_identity_guards(identity_guards)
    candidate_stage_reuse._stage_is_success(summary, stage_id)
    receipt = {
        "schema_version": candidate_stage_reuse.SCHEMA_VERSION,
        "role": candidate_stage_reuse.RECEIPT_ROLE,
        "project": config["project"], "run_id": config["run_id"], "stage_id": stage_id, "status": "success",
        "context": candidate_stage_reuse._context_records(context, run_root, identity_guards),
        "outputs": {name: candidate_stage_reuse._record(path, run_root, f"stage output {name!r}", identity_guards)
                    for name, path in sorted(outputs.items())},
    }
    destination = run_root / "stage_receipts" / f"{stage_id}.json"
    destination.parent.mkdir(parents=True, exist_ok=True)
    write_json_atomic(destination, receipt)
    return destination


def _validate_candidate_stage_reuse(run_root: Path, *, parent_run_root: Path, stage_contexts: dict,
                                    identity_guards: dict, provenance_input_name: str) -> Path:
    """Validate existing parent science without requiring a child provisional manifest."""
    config = load_json(run_root / "run_config.json")
    declared = candidate_stage_reuse._declared_child_inputs(config, run_root)
    for stage_id, context in stage_contexts.items():
        candidate_stage_reuse._validate_context(context)
        for entries in context.values():
            for path in entries.values():
                if Path(path).resolve(strict=True) not in declared.values():
                    raise candidate_stage_reuse.StageReuseError("current context is not declared by current run_config.inputs")
    destination = declared[provenance_input_name]
    summary, manifest = candidate_stage_reuse._validate_parent(parent_run_root, config["project"])
    stages = [candidate_stage_reuse._validate_receipt(parent_run_root, config["project"], stage_id,
        summary, manifest, context, run_root, identity_guards)
        for stage_id, context in sorted(stage_contexts.items())]
    parent_manifest = parent_run_root / "run_manifest.json"
    provenance = {
        "schema_version": candidate_stage_reuse.SCHEMA_VERSION,
        "role": candidate_stage_reuse.PROVENANCE_ROLE,
        "project": config["project"], "run_id": config["run_id"], "parent_run_id": parent_run_root.name,
        "parent_run_status": manifest["status"],
        "parent_manifest": {"bytes": parent_manifest.stat().st_size, "sha256": sha256(parent_manifest)},
        "reused_stages": stages,
    }
    write_json_atomic(destination, provenance)
    return destination


class CandidateWorkflowError(RuntimeError):
    def __init__(self, message: str, run_root: Path):
        super().__init__(message)
        self.run_root = run_root


class CandidateWorkflowInterrupted(KeyboardInterrupt):
    def __init__(self, run_root: Path):
        super().__init__(f"candidate workflow interrupted: {run_root}")
        self.run_root = run_root


class CandidateWorkflowTimedOut(TimeoutError):
    def __init__(self, run_root: Path):
        super().__init__(f"candidate workflow timed out: {run_root}")
        self.run_root = run_root


class StageTimedOut(TimeoutError):
    pass




def _run_command(command: list[str], log_path: Path, environment: dict[str, str] | None = None,
                 *, run_directory: Path | None = None, execution_directory: Path | None = None) -> None:
    from msplatform.execution.process_observation import run_observed_process

    env = environment or {}
    execution = execution_directory or (Path(env["MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY"])
                                       if "MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY" in env else None)
    persistent = run_directory or (Path(env["MASS_SPECTROMETRY_RUN_DIRECTORY"])
                                   if "MASS_SPECTROMETRY_RUN_DIRECTORY" in env else None)
    if environment is None and (execution is None or persistent is None):
        from msplatform.execution.run_paths import current_run_directories
        current = current_run_directories()
        if current is not None:
            persistent = persistent or current[0]
            execution = execution or current[1]
    process, _ = run_observed_process(
        command, cwd=execution or persistent or log_path.resolve().parent,
        stdout=log_path, stderr=log_path, environment_overrides=env, merge_stderr=True,
        warning_seconds=STAGE_PROCESS_WARNING_S,
    )
    if process.returncode != 0:
        diagnostic_log = str(log_path)
        if persistent is not None and execution is not None:
            from msplatform.execution.run_paths import project_run_path
            diagnostic_log = project_run_path(log_path, execution, persistent)
        raise RuntimeError(f"command failed with exit code {process.returncode}; log={diagnostic_log}")





def _run_managed_stage_command(
    command: list[str], log_path: Path, plan: dict[str, Any], receipt_path: Path,
    role: str, environment: dict[str, str] | None = None,
) -> None:
    """Carry actual native receipts and canonical persistent paths to the owner."""
    writer = plan.get("writer_completion")
    native_command, native_environment = _native_stage_execution_view(command, environment, plan)
    from msplatform.execution.run_paths import current_run_directories, project_native_run_path
    native_log = Path(project_native_run_path(log_path))
    failure = None
    try:
        _run_command(native_command, native_log, native_environment,
                     run_directory=Path(plan["run_root"]),
                     execution_directory=Path(plan.get("execution_run_directory") or
                         current_run_directories()[1] if current_run_directories() is not None else plan["run_root"]))
    except BaseException as error:
        failure = error
    try:
        append_native_stage_completion(
            writer, receipt_path, role=role, run_id=plan["run_id"],
            context_sha256=plan["context_sha256"], original_failure=failure,
        )
    except BaseException as error:
        failure = error
    observed = [] if writer is None else [operation for operation in writer["operations"]
        if operation.get("resource_release_id") == receipt_path.stem]
    # This permits editing only our JSON after actual native exit. It does not
    # declare host release/capacity/publication complete; the public owner still
    # validates those independent facts and retains protection when unknown.
    if observed and all(item.get("observation", {}).get("exit_confirmed") is True for item in observed):
        try:
            _persist_native_json_paths(plan)
        except BaseException as secondary:
            if failure is None:
                failure = secondary
            else:
                failure.add_note(f"Native JSON path closeout also failed: {secondary}")
    if failure is not None:
        raise failure








def _verify_frozen_cad_python(closure: dict[str, Any], log_path: Path) -> str:
    """Fail before commercial stages when the frozen SolidWorks COM bridge is unavailable."""
    runtime = closure.get("runtime", {})
    python_executable = Path(str(runtime.get("python_executable", ""))).resolve()
    if not python_executable.is_file():
        raise RuntimeError(f"candidate CAD Python runtime is unavailable: {python_executable}")
    from msplatform.execution.process_observation import ObservedProcessDeadlineExceeded, run_observed_process
    try:
        result, _ = run_observed_process(
            [str(python_executable), "-c", "import pythoncom; import win32com.client; print('PYWIN32=PASS')"],
            cwd=log_path.resolve().parent, stdout=log_path, stderr=log_path, merge_stderr=True,
            hard_deadline_seconds=CAD_PYTHON_PREFLIGHT_TIMEOUT_S,
            hard_deadline_action="terminate_process_tree",
        )
    except ObservedProcessDeadlineExceeded as error:
        raise RuntimeError(
            f"candidate CAD Python runtime preflight timed out after {CAD_PYTHON_PREFLIGHT_TIMEOUT_S}s"
        ) from error
    output = log_path.read_text(encoding="utf-8", errors="replace")
    if result.returncode != 0:
        detail = output.strip() or "no diagnostic output"
        raise RuntimeError(
            "candidate CAD Python runtime preflight failed: frozen runtime cannot import "
            f"pythoncom and win32com.client; python={python_executable}; detail={detail}"
        )
    return str(python_executable)




def _ps_arguments(values: dict[str, Any]) -> list[str]:
    result: list[str] = []
    for key, value in values.items():
        result.extend([f"-{key}", str(value)])
    return result


def execute_stage(stage: dict[str, Any], plan: dict[str, Any], simion_exe: str) -> dict[str, Any]:
    stage_id = stage["stage_id"]
    if stage_id in {"comsol_candidate", "simion_candidate", "cad_candidate"}:
        if stage_id == "simion_candidate" and stage.get("status") == "blocked_requires_explicit_nonformal_template":
            raise RuntimeError("candidate SIMION stage is blocked until an explicit non-Formal template is frozen")
        return execute_candidate_stage(stage, plan, simion_exe, runtime=sys.modules[__name__])
    closure = plan.get("execution_source_closure")
    if closure is not None:
        verify_candidate_source_closure(closure)
    if stage_id == "static_inputs":
        if closure is None:
            raise RuntimeError("candidate source closure is required")
        output = Path(stage["pending_output"])
        output.parent.mkdir(parents=True, exist_ok=True)
        from msplatform.particle_release.dotnet_gaussian_box_ion11 import write_particle_source
        arguments = stage["arguments"]
        write_particle_source(
            source_path=output,
            particle_count=arguments["N"],
            mass_amu=arguments["MassAmu"],
            charge=arguments["Charge"],
            energy_mean_ev=arguments["EnergyMeanEv"],
            energy_std_ev=arguments["EnergyStdEv"],
            half_width_xyz_mm=(
                arguments["HalfWidthXmm"],
                arguments["HalfWidthYmm"],
                arguments["HalfWidthZmm"],
            ),
            center_xyz_mm=(arguments["CenterXmm"], arguments["CenterYmm"], arguments["CenterZmm"]),
            seed=arguments["Seed"],
        )
        return {"particle_table": str(output)}
    if stage_id == "structural_acceptance":
        evidence = {item["stage_id"]: item.get("evidence", {}) for item in plan["stage_results_so_far"]}
        required = {
            "static_inputs": ("particle_table",),
            "comsol_candidate": ("model", "sync_report", "analysis_request", "analysis_receipt"),
            "simion_candidate": (
                "iob", "ion_n100", "stage_summary", "runtime_report",
                "transport_summary", "particle_csv", "transport_diagnostics",
            ),
            "cad_candidate": ("cad_report",),
        }
        for source_stage, keys in required.items():
            for key in keys:
                path = Path(evidence.get(source_stage, {}).get(key, ""))
                if not path.is_file():
                    raise RuntimeError(f"cross-stage evidence is missing: {source_stage}.{key}")
        comsol_ion = Path(evidence["static_inputs"]["particle_table"])
        simion_ion = Path(evidence["simion_candidate"]["ion_n100"])
        validate_standard_particle_count(
            sum(1 for line in comsol_ion.read_text(encoding="utf-8").splitlines() if line.strip())
        )
        if sha256(comsol_ion).lower() != sha256(simion_ion).lower():
            raise RuntimeError("COMSOL and SIMION candidate N=100 particle tables differ")
        transport = load_json(Path(evidence["simion_candidate"]["transport_summary"]))
        if (
            transport.get("status") != "success"
            or transport.get("ion", {}).get("sha256", "").lower() != sha256(simion_ion).lower()
            or any(transport.get(key) != 100 for key in ("emitted", "crossed", "hit"))
            or transport.get("particle_csv", {}).get("sha256", "").lower()
            != sha256(Path(evidence["simion_candidate"]["particle_csv"])).lower()
        ):
            raise RuntimeError("SIMION candidate transport evidence is incomplete or changed")
        output_dir = Path(stage["output_dir"])
        output_dir.mkdir(parents=True, exist_ok=True)
        acceptance = {
            "schema_version": 1,
            "role": "oa_tof_candidate_acceptance",
            "status": "success",
            "scope": stage["acceptance_scope"],
            "performance_claim_allowed": bool(stage["performance_claim_allowed"]),
            "formal_modified": False,
            "shared_particle_table_sha256": sha256(comsol_ion),
            "simion_transport_particles": 100,
            "simion_transport_evidence_only": True,
            "comsol_simion_particle_level_comparison": "not_run",
            "evidence": evidence,
        }
        path = output_dir / "candidate_acceptance.json"
        path.write_text(json.dumps(acceptance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
        return {"acceptance": str(path), "scope": acceptance["scope"]}
    return execute_candidate_stage(stage, plan, simion_exe, runtime=sys.modules[__name__])


def _write_identity(path: Path, stage_id: str, category: str, records: list[dict[str, Any]]) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": 1,
        "role": "oa_tof_candidate_stage_identity",
        "stage_id": stage_id,
        "category": category,
        "records": sorted(records, key=lambda item: item["name"]),
    }
    path.write_text(json.dumps(document, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return path


def _identity_record(name: str, path: Path) -> dict[str, Any]:
    resolved = path.resolve(strict=True)
    return {"name": name, "bytes": resolved.stat().st_size, "sha256": sha256(resolved)}


def _stage_source_paths(closure: dict[str, Any], stage_id: str) -> list[Path]:
    prefixes = STAGE_SOURCE_PREFIXES[stage_id]
    paths = []
    code_root = Path(closure["code_root"])
    for source in closure.get("sources", []):
        source_id = str(source.get("source_id", ""))
        if stage_id == "comsol_candidate" and source_id in CAD_MATLAB_SOURCES:
            continue
        if any(source_id == prefix or source_id.startswith(prefix) for prefix in prefixes):
            paths.append(code_root / source_id)
    if not paths:
        raise RuntimeError(f"candidate source closure has no sources for {stage_id}")
    return paths


def _stage_context(
    run_root: Path,
    runtime_plan: dict[str, Any],
    stage_id: str,
    simion_exe: str,
    *,
    cad_model: Path | dict[str, Any] | None = None,
) -> dict[str, dict[str, Path]]:
    inputs = run_root / "inputs"
    candidate = runtime_plan["candidate_inputs"]
    if stage_id == "comsol_candidate":
        # The delivery closure remains complete provenance. These four actual
        # implementations are independent reuse dependencies within this stage.
        from msplatform.workflows.oa_candidate.candidate_source_closure import candidate_comsol_source_phases
        phases = candidate_comsol_source_phases(runtime_plan["execution_source_closure"])
        phase_root = inputs / "stage_contexts/comsol_candidate/phases"
        phase_paths = {}
        for phase_id, identity in phases.items():
            path = phase_root / f"{phase_id}.json"
            write_json_atomic(path, identity)
            phase_paths[phase_id] = path
        runtime_plan["comsol_phase_inputs"] = {name: str(path) for name, path in phase_paths.items()}
        # The native adapter reads the resolved values and the exact frozen ION,
        # never the provenance-only `inputs` paths or the design diff report.
        resolved = load_json(Path(candidate["candidate_resolved_geometry.json"]["path"]))
        resolved_values = {key: value for key, value in resolved.items() if key != "inputs"}
        resolved_identity = phase_root / "resolved_values.json"
        write_json_atomic(resolved_identity, resolved_values)
        solver_identity = phase_root / "solver_settings.json"
        write_json_atomic(solver_identity, resolved["comsol_runtime"])
        return {"inputs": {"comsol_native_resolved": resolved_identity,
                           "comsol_native_source": inputs / "oatof_candidate_N100.ion"},
                "source": {"comsol_native_implementation": phase_paths["native"]},
                "solver": {"comsol_native_solver": solver_identity}}
    names = {
        "comsol_candidate": (
            "candidate_baseline.json",
            "candidate_resolved_geometry.json",
            "candidate_solver_numerics.json",
            "candidate_diff.json",
        ),
        "simion_candidate": (
            "candidate_baseline.json",
            "candidate_resolved_geometry.json",
            "candidate_solver_numerics.json",
            "candidate_simion_template_source_iob",
            "candidate_simion_template_source_con",
            "candidate_simion_template_registration_manifest",
        ),
        "cad_candidate": (
            "candidate_resolved_geometry.json",
            "candidate_solver_numerics.json",
        ),
    }[stage_id]
    input_paths = [Path(candidate[name]["path"]) for name in names]
    particle_table = inputs / "oatof_candidate_N100.ion"
    if stage_id in {"comsol_candidate", "simion_candidate"}:
        input_paths.append(particle_table)
    if stage_id == "cad_candidate":
        if cad_model is None:
            raise RuntimeError("CAD stage context requires the actual Candidate MPH identity")
        if isinstance(cad_model, dict):
            model_record = {
                "name": "candidate_mph",
                "bytes": cad_model["bytes"],
                "sha256": str(cad_model["sha256"]).upper(),
            }
        else:
            model_record = _identity_record("candidate_mph", cad_model)
        model_identity = inputs / "stage_contexts" / stage_id / "candidate_mph.json"
        _write_identity(model_identity, stage_id, "inputs", [model_record])
        input_paths.append(model_identity)

    solver_paths = [Path(candidate["candidate_solver_numerics.json"]["path"])]
    closure = runtime_plan["execution_source_closure"]
    if stage_id == "simion_candidate":
        identity = inputs / "stage_contexts" / stage_id / "simion_executable.json"
        _write_identity(
            identity,
            stage_id,
            "solver",
            [_identity_record("simion_executable", Path(simion_exe))],
        )
        solver_paths.append(identity)
    if stage_id == "cad_candidate":
        identity = inputs / "stage_contexts" / stage_id / "python_executable.json"
        _write_identity(
            identity,
            stage_id,
            "solver",
            [
                _identity_record(
                    "python_executable",
                    Path(closure["runtime"]["python_executable"]),
                )
            ],
        )
        solver_paths.append(identity)
    source_paths = _stage_source_paths(closure, stage_id)
    return {
        "inputs": {
            f"{stage_id}_input_{index:03d}": path
            for index, path in enumerate(input_paths)
        },
        "source": {
            f"{stage_id}_source_{index:03d}": path
            for index, path in enumerate(source_paths)
        },
        "solver": {
            f"{stage_id}_solver_{index:03d}": path
            for index, path in enumerate(solver_paths)
        },
    }


def _declare_context_inputs(
    run_root: Path,
    contexts: dict[str, dict[str, dict[str, Path]]],
    *,
    provenance: set[str],
) -> None:
    config_path = run_root / "run_config.json"
    config = load_json(config_path)
    particle_table = run_root / "inputs" / "oatof_candidate_N100.ion"
    config["inputs"]["candidate_particle_table"] = str(particle_table.resolve())
    config["input_sha256"]["candidate_particle_table"] = sha256(particle_table)
    for context in contexts.values():
        for entries in context.values():
            for name, path in entries.items():
                config["inputs"][name] = str(path.resolve())
                config["input_sha256"][name] = sha256(path)
    phase_root = run_root / "inputs/stage_contexts/comsol_candidate/phases"
    for phase_id in ("native", "export", "analysis", "sync"):
        phase_path = phase_root / f"{phase_id}.json"
        if phase_path.is_file():
            name = f"comsol_phase_{phase_id}"
            config["inputs"][name] = str(phase_path)
            config["input_sha256"][name] = sha256(phase_path)
    for stage_id in sorted(provenance):
        name = f"stage_reuse_{stage_id}_provenance"
        path = run_root / "inputs/stage_contexts" / stage_id / "reuse_provenance.json"
        config["inputs"][name] = str(path)
    config_path.write_text(
        json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )


def _bind_provenance_hash(run_root: Path, stage_id: str, owner_root: Path) -> None:
    """Bind the actual per-stage proof and its explicit original manifest."""
    config_path = run_root / "run_config.json"
    config = load_json(config_path)
    name = f"stage_reuse_{stage_id}_provenance"
    path = Path(config["inputs"][name])
    config["input_sha256"][name] = sha256(path)
    source_name = f"stage_reuse_{stage_id}_source_manifest"
    source = owner_root / "run_manifest.json"
    config["inputs"][source_name] = str(source)
    config["input_sha256"][source_name] = sha256(source)
    config.setdefault("provenance", {}).setdefault("stage_reuse", {})[stage_id] = file_record(path)
    write_json_atomic(config_path, config)


def _verify_frozen_run_inputs(
    run_root: Path,
    *,
    allow_pending_provenance: bool = False,
) -> None:
    config = load_json(run_root / "run_config.json")
    inputs = config.get("inputs", {})
    hashes = config.get("input_sha256", {})
    for name, value in inputs.items():
        path = Path(value)
        if (
            allow_pending_provenance
            and name.startswith("stage_reuse_") and name.endswith("_provenance")
            and not path.exists()
        ):
            continue
        expected = hashes.get(name)
        if expected is None and (name == "capacity_policy" or name.startswith("owner_authority_")):
            continue
        if not expected or not path.is_file() or sha256(path) != str(expected).upper():
            raise RuntimeError(f"frozen candidate run input changed: {name}")


def _verify_identity_descriptor(path: Path, actual: Path, label: str, guard: FileIdentityGuard | None = None) -> None:
    record = load_json(path)["records"][0]
    if guard is not None:
        guard.assert_matches(actual, expected_bytes=record["bytes"], expected_sha256=record["sha256"])
        return
    if (
        not actual.is_file()
        or actual.stat().st_size != record["bytes"]
        or sha256(actual) != str(record["sha256"]).upper()
    ):
        raise RuntimeError(f"{label} differs from its frozen identity descriptor")


def _receipt_outputs(evidence: dict[str, Any]) -> dict[str, Path]:
    return {
        name: Path(value)
        for name, value in evidence.items()
        if isinstance(value, str) and Path(value).is_file()
    }


def _reused_evidence(
    parent_root: Path,
    provenance_path: Path,
) -> tuple[dict[str, dict[str, str]], dict[str, dict[str, dict[str, Any]]]]:
    provenance = load_json(provenance_path)
    evidence: dict[str, dict[str, str]] = {}
    records: dict[str, dict[str, dict[str, Any]]] = {}
    for stage in provenance["reused_stages"]:
        evidence[stage["stage_id"]] = {
            name: str(parent_root / record["path"])
            for name, record in stage["outputs"].items()
        }
        records[stage["stage_id"]] = stage["outputs"]
    return evidence, records


def _bound_stage_file(parent: Path, manifest: dict[str, Any], path: Path, label: str) -> dict[str, Any]:
    """Verify a small original witness against its original manifest binding."""
    path = path.resolve(strict=True)
    if not path.is_relative_to(parent):
        raise ValueError(f"original {label} is outside its original owner")
    records = [*manifest.get("inputs", {}).values(), *manifest.get("outputs", [])]
    matches = [record for record in records if Path(str(record.get("path", ""))).resolve() == path]
    if not matches or len({(item.get("bytes"), item.get("sha256")) for item in matches}) != 1:
        raise ValueError(f"original {label} is not uniquely manifest-bound")
    verify_record(f"original {label}", matches[0])
    return matches[0]



def _resolve_reuse_stage_owner(parent: Path, stage_id: str) -> dict[str, Any]:
    """Resolve one explicitly frozen stage owner without recursive discovery.

    An inherited child is evidence, not a new producer of its parent's MPH/PA.
    New named proofs bind their original manifest as an explicit input; an old
    single proof may use only its own manifest-bound execution request's exact
    reuse_parent. Neither branch guesses an artifact root or scans for a run ID.
    """
    parent = parent.resolve(strict=True)
    manifest_path = parent / "run_manifest.json"
    require_completed_terminal_publication(manifest_path)
    manifest = load_json(manifest_path)
    config = load_json(parent / "run_config.json")
    config_record = manifest.get("run_config", {})
    if Path(str(config_record.get("path", ""))).resolve() != parent / "run_config.json":
        raise ValueError("Reuse source config is not bound by its actual manifest")
    verify_record("reuse source config", config_record)
    if (manifest.get("project") != "single_reflection_oa_tof_mass_analyzer"
            or manifest.get("run_id") != parent.name or config.get("run_id") != parent.name
            or config.get("mode") != "design_candidate"):
        raise ValueError("Stage reuse requires this explicit completed Candidate owner")
    receipt_stage_id = stage_id
    receipt = parent / "stage_receipts" / f"{stage_id}.json"
    if stage_id == "comsol_candidate" and not receipt.is_file() and (parent / "stage_receipts/comsol_native.json").is_file():
        receipt_stage_id = "comsol_native"
        receipt = parent / "stage_receipts/comsol_native.json"
    if receipt.is_file():
        _bound_stage_file(parent, manifest, receipt, f"original {stage_id} receipt")
        return {"run_directory": str(parent), "manifest_record": file_record(manifest_path), "receipt_stage_id":receipt_stage_id}
    _bound_stage_file(parent, manifest, parent / "summary.json", "inherited summary")
    summaries = [item for item in load_json(parent / "summary.json").get("stages", [])
                 if item.get("stage_id") == stage_id]
    inherited_success = len(summaries) == 1 and summaries[0].get("status") == "success" and summaries[0].get("execution") == "reused"
    partial_comsol = (stage_id == "comsol_candidate" and len(summaries) == 1
        and summaries[0].get("status") == "failed"
        and isinstance(config.get("provenance", {}).get("comsol_phases"), dict))
    if not inherited_success and not partial_comsol:
        raise ValueError(f"{stage_id} has neither an original receipt nor confirmed inherited native success")
    inputs = config.get("inputs", {})
    named = f"stage_reuse_{stage_id}_provenance"
    proof_name = named if named in inputs else "stage_reuse_provenance"
    if proof_name not in inputs:
        raise ValueError(f"{stage_id} inherited owner proof is missing; select its explicit original owner")
    proof_path = Path(inputs[proof_name]).resolve(strict=True)
    _bound_stage_file(parent, manifest, proof_path, f"{stage_id} inherited proof")
    proof = load_json(proof_path)
    if (proof.get("schema_version") != 1 or proof.get("role") != "stage_reuse_provenance"
            or proof.get("project") != config.get("project") or proof.get("run_id") != parent.name):
        raise ValueError("Inherited stage proof does not belong to this Candidate child")
    allowed_ids = {stage_id, "comsol_native"} if stage_id == "comsol_candidate" else {stage_id}
    stages = [item for item in proof.get("reused_stages", []) if item.get("stage_id") in allowed_ids]
    if len(stages) != 1:
        raise ValueError(f"Inherited proof must cover exactly one {stage_id} record")
    owner_name = f"stage_reuse_{stage_id}_source_manifest"
    if owner_name in inputs:
        source_manifest = Path(inputs[owner_name]).resolve(strict=True)
        bound = manifest.get("inputs", {}).get(owner_name, {})
        if Path(str(bound.get("path", ""))).resolve() != source_manifest:
            raise ValueError("Named source manifest is not this child's declared frozen input")
        verify_record(f"{stage_id} explicit source manifest", bound)
    elif proof_name == "stage_reuse_provenance":
        request_path = Path(inputs.get("execution_request", "")).resolve(strict=True)
        _bound_stage_file(parent, manifest, request_path, "original inherited execution request")
        explicit = load_json(request_path).get("payload", {}).get("reuse_parent")
        if not isinstance(explicit, str) or not Path(explicit).is_absolute():
            raise ValueError("Old inherited proof lacks an explicit original source; no root guessing is permitted")
        source_manifest = Path(explicit).resolve(strict=True) / "run_manifest.json"
    else:
        raise ValueError("Named stage proof lacks its explicit source manifest")
    record = file_record(source_manifest)
    if (source_manifest.name != "run_manifest.json" or source_manifest.parent.name != proof.get("parent_run_id")
            or record["bytes"] != proof.get("parent_manifest", {}).get("bytes")
            or record["sha256"].upper() != str(proof.get("parent_manifest", {}).get("sha256", "")).upper()):
        raise ValueError("Inherited stage's actual source manifest differs from its original proof")
    source = source_manifest.parent
    require_completed_terminal_publication(source_manifest)
    receipt_stage_id = stages[0]["stage_id"]
    source_receipt = source / "stage_receipts" / f"{receipt_stage_id}.json"
    if not source_receipt.is_file():
        raise ValueError("Inherited proof must flatten to an original receipt owner; recursive lookup is not supported")
    source_manifest_json = load_json(source_manifest)
    receipt_record = _bound_stage_file(source, source_manifest_json, source_receipt, f"{stage_id} original receipt")
    expected = stages[0].get("receipt", {})
    if (receipt_record["bytes"] != expected.get("bytes")
            or receipt_record["sha256"].upper() != str(expected.get("sha256", "")).upper()
            or (source / str(expected.get("path", ""))).resolve() != source_receipt):
        raise ValueError("Inherited stage receipt differs from its manifest-bound proof")
    return {"run_directory": str(source), "manifest_record": record,
            "inherited_via": file_record(manifest_path), "proof_record": file_record(proof_path), "receipt_stage_id":receipt_stage_id}


def _verify_reused_output(path: Path, record: dict[str, Any], label: str, guard: FileIdentityGuard | None = None) -> None:
    if guard is not None:
        guard.assert_matches(path, expected_bytes=record["bytes"], expected_sha256=record["sha256"])
        return
    if (
        not path.is_file()
        or path.stat().st_size != record["bytes"]
        or sha256(path) != str(record["sha256"]).upper()
    ):
        raise RuntimeError(f"reused {label} changed after provenance validation")


def _remaining_results(stages: list[dict[str, Any]], completed: list[dict[str, Any]]) -> list[dict[str, Any]]:
    done = {item["stage_id"] for item in completed}
    return completed + [
        {"stage_id": stage["stage_id"], "status": "blocked"} for stage in stages if stage["stage_id"] not in done
    ]


def _failure_results(
    stages: list[dict[str, Any]],
    completed: list[dict[str, Any]],
    stage_id: str,
    *,
    status: str,
    error: str,
    failure_class: str | None = None,
) -> list[dict[str, Any]]:
    kept = [item for item in completed if item.get("stage_id") != stage_id]
    failure = {"stage_id": stage_id, "status": status, "error": error}
    if failure_class:
        failure["failure_class"] = failure_class
    declared = [item["stage_id"] for item in stages]
    if stage_id not in declared:
        stage_id = next(
            identifier for identifier in declared if identifier not in {
                item.get("stage_id") for item in kept
            }
        )
        failure["stage_id"] = stage_id
    prefix = []
    for identifier in declared:
        match = next((item for item in kept if item.get("stage_id") == identifier), None)
        if match is not None:
            prefix.append(match)
            continue
        if identifier == stage_id:
            prefix.append(failure)
            break
        prefix.append({"stage_id": identifier, "status": "blocked"})
    return _remaining_results(stages, prefix)



def _execute_candidate_stages(
    plan_path: Path,
    simion_exe: str,
    stage_executor: StageExecutor = execute_stage,
    *,
    reuse_parent: Path | None = None,
    reuse_through: str | None = None,
    initialized_config_path: Path | None = None,
    execution_context: dict[str, Any] | None = None,
    run_root_override: Path | None = None,
) -> tuple[Path, dict[str, Any]]:
    if (reuse_parent is None) != (reuse_through is None):
        raise ValueError("reuse_parent and reuse_through must be supplied together")
    if reuse_through is not None and reuse_through not in REUSABLE_STAGES:
        raise ValueError(f"unsupported reuse boundary: {reuse_through}")
    prepared_plan = load_json(Path(plan_path).resolve())
    if prepared_plan.get("status") != "EXECUTION_READY":
        raise ValueError(
            "candidate plan is not execution-ready: "
            f"{prepared_plan.get('status', 'missing status')}"
        )
    run_root = start_candidate_run(plan_path, initialized_config_path=initialized_config_path,
                                   run_root_override=run_root_override)
    runtime_plan_path = run_root / "candidate_workflow_plan.json"
    runtime_plan = load_json(runtime_plan_path)
    runtime_plan.setdefault("execution_run_directory", str(run_root))
    if execution_context is not None:
        runtime_plan.update(execution_context)
        component_path = run_root / "inputs" / "component_pa_plan.json"
        write_json_atomic(component_path, execution_context["component_pa_plan"])
        runtime_plan["component_plan_path"] = str(component_path)
        config_path = run_root / "run_config.json"
        config = load_json(config_path)
        config["inputs"]["component_pa_plan"] = str(component_path)
        config["input_sha256"]["component_pa_plan"] = sha256(component_path)
        if handoff_plan := execution_context.get("pa_producer_handoffs"):
            bound = freeze_pa_producer_handoffs(run_root, handoff_plan,
                expected_cache_keys={item["cache_key"] for item in execution_context["component_pa_plan"]["components"] if item["cacheable"]},
                capacity_session=load_json(Path(execution_context["capacity_session_path"])),
                store_capacity=execution_context.get("store_capacity"))
            config["pa_producer_handoffs"] = {key: bound[key] for key in ("path", "exists", "bytes", "sha256")}
            runtime_plan["producer_handoff_path"] = bound["path"]
            for index, record in enumerate(bound["frozen_input_records"]):
                name = f"pa_producer_handoff_{index}"
                config["inputs"][name] = record["path"]
                config["input_sha256"][name] = record["sha256"]
        write_json_atomic(config_path, config)
    stages = runtime_plan["stages"]
    results: list[dict[str, Any]] = []
    current_stage = "orchestration"
    reuse_guard_stack = ExitStack()
    identity_guards: dict[Path, FileIdentityGuard] = {}
    runtime_plan["_identity_guards"] = identity_guards
    runtime_plan["_model_guard_stack"] = reuse_guard_stack
    try:
        static_stage = stages[0]
        if static_stage["stage_id"] != "static_inputs":
            raise RuntimeError("candidate workflow must begin with static_inputs")
        current_stage = "static_inputs"
        runtime_plan["stage_results_so_far"] = results
        static_evidence = stage_executor(static_stage, runtime_plan, simion_exe)
        results.append(
            {
                "stage_id": "static_inputs",
                "status": "success",
                "execution": "executed",
                "evidence": static_evidence,
            }
        )
        reused: dict[str, dict[str, str]] = {}
        reused_records: dict[str, dict[str, dict[str, Any]]] = {}
        reuse_set = set(REUSABLE_STAGES[:REUSABLE_STAGES.index(reuse_through)+1]) if reuse_through else set()
        reuse_stage_owners: dict[str, dict[str, Any]] = {}
        contexts: dict[str, dict[str, dict[str, Path]]] = {}
        cad_model_path: Path | None = None
        contexts["comsol_candidate"] = _stage_context(
            run_root, runtime_plan, "comsol_candidate", simion_exe
        )
        runtime_plan["comsol_native_context"] = contexts["comsol_candidate"]
        contexts["simion_candidate"] = _stage_context(
            run_root, runtime_plan, "simion_candidate", simion_exe
        )
        _declare_context_inputs(
            run_root,
            contexts,
            provenance=reuse_set,
        )
        _verify_frozen_run_inputs(
            run_root,
            allow_pending_provenance=reuse_set,
        )
        if reuse_through is not None:
            current_stage = "comsol_candidate"
            boundary = REUSABLE_STAGES.index(reuse_through)
            reuse_set = set(REUSABLE_STAGES[: boundary + 1])
            parent_root = Path(reuse_parent).resolve(strict=True)
            reuse_stage_owners = {stage_id: _resolve_reuse_stage_owner(parent_root, stage_id)
                                  for stage_id in sorted(reuse_set)}
            frozen_owners = runtime_plan.get("reuse_stage_owners")
            if frozen_owners is not None and frozen_owners != reuse_stage_owners:
                raise ValueError("Reuse source owners changed after the frozen request; do not search another source")
            native_owner = Path(reuse_stage_owners["comsol_candidate"]["run_directory"])
            model_receipt = load_json(native_owner / "stage_receipts" / (reuse_stage_owners["comsol_candidate"].get("receipt_stage_id", "comsol_candidate")+".json"))
            model_record = model_receipt["outputs"]["model"]
            model_path = (native_owner / model_record["path"]).resolve(strict=True)
            identity_guards[model_path] = reuse_guard_stack.enter_context(guarded_file_identity(
                model_path, expected_bytes=model_record["bytes"], expected_sha256=model_record["sha256"]))
            if "cad_candidate" in reuse_set:
                parent_cad_receipt = load_json(
                    Path(reuse_stage_owners["cad_candidate"]["run_directory"]) / "stage_receipts" / "cad_candidate.json"
                )
                parent_mph_identity_record = parent_cad_receipt["context"]["inputs"][
                    "cad_candidate_input_002"
                ]
                parent_mph_identity = load_json(
                    Path(reuse_stage_owners["cad_candidate"]["run_directory"]) / parent_mph_identity_record["path"]
                )["records"][0]
                contexts["cad_candidate"] = _stage_context(
                    run_root,
                    runtime_plan,
                    "cad_candidate",
                    simion_exe,
                    cad_model=parent_mph_identity,
                )
                _declare_context_inputs(run_root, contexts, provenance=reuse_set)
            for stage_id in sorted(reuse_set):
                owner_root = Path(reuse_stage_owners[stage_id]["run_directory"])
                provenance = _validate_candidate_stage_reuse(
                    run_root, parent_run_root=owner_root,
                    stage_contexts={reuse_stage_owners[stage_id].get("receipt_stage_id",stage_id): contexts[stage_id]},
                    identity_guards=identity_guards,
                    provenance_input_name=f"stage_reuse_{stage_id}_provenance",
                )
                _bind_provenance_hash(run_root, stage_id, owner_root)
                stage_evidence, stage_records = _reused_evidence(owner_root, provenance)
                receipt_id = reuse_stage_owners[stage_id].get("receipt_stage_id", stage_id)
                if receipt_id != stage_id:
                    stage_evidence = {stage_id:stage_evidence[receipt_id]}
                    stage_records = {stage_id:stage_records[receipt_id]}
                reused.update(stage_evidence)
                reused_records.update(stage_records)
            if "comsol_candidate" in reuse_set:
                cad_model_path = Path(reused["comsol_candidate"]["model"])
            if "cad_candidate" not in contexts:
                contexts["cad_candidate"] = _stage_context(
                    run_root,
                    runtime_plan,
                    "cad_candidate",
                    simion_exe,
                    cad_model=reused_records["comsol_candidate"]["model"],
                )
                _declare_context_inputs(run_root, contexts, provenance=reuse_set)

        for stage in stages[1:]:
            current_stage = stage["stage_id"]
            runtime_plan["stage_results_so_far"] = results
            _verify_frozen_run_inputs(run_root)
            if current_stage in reuse_set:
                evidence = reused[current_stage]
                analysis_execution = None
                phase_execution = None
                if current_stage == "comsol_candidate":
                    from msplatform.workflows.oa_candidate.candidate_comsol_stage import execute_reused_comsol_phases
                    disposition = runtime_plan.get("comsol_disposition")
                    if disposition is None:
                        disposition = _comsol_reuse_disposition(Path(reuse_parent), runtime_plan["execution_source_closure"], run_root.parents[3])
                    from msplatform.io.manifest_records import record_path
                    evidence = dict(evidence)
                    for phase, original in disposition["origins"].items():
                        for name, record in original["outputs"].items():
                            if name in {"model", "build_report", "analysis_request", "analysis_receipt", "analysis_contract", "sync_report"}:
                                evidence[name] = str(record_path(record, base_dir=Path(original["owner_directory"])))
                                reused_records[current_stage][name] = record
                    evidence, phase_execution = execute_reused_comsol_phases(stage, runtime_plan, evidence,
                        reused_records[current_stage], disposition, runtime=sys.modules[__name__])
                    analysis_execution = phase_execution["analysis"]
                    reused[current_stage] = evidence
                    _publish_comsol_phase_sources(run_root, runtime_plan, evidence, phase_execution, disposition["origins"])
                results.append(
                    {
                        "stage_id": current_stage,
                        "status": "success",
                        "execution": "reused",
                        "reused_from_run_id": Path(reuse_stage_owners[current_stage]["run_directory"]).name,
                        "inherited_via_run_id": Path(reuse_parent).name,
                        "analysis_execution": analysis_execution,
                        "phase_execution": phase_execution,
                        "native_execution": "reused",
                        "evidence": evidence,
                    }
                )
                continue
            if current_stage == "structural_acceptance":
                for reused_stage, output_records in reused_records.items():
                    for name, record in output_records.items():
                        _verify_reused_output(
                            Path(reused[reused_stage][name]),
                            record,
                            f"{reused_stage}.{name}", identity_guards.get(Path(reused[reused_stage][name]).resolve()),
                        )
            stage_for_execution = dict(stage)
            if current_stage == "cad_candidate":
                if cad_model_path is None:
                    raise RuntimeError(
                        "CAD stage has no verified COMSOL model evidence"
                    )
                stage_for_execution["model_path"] = str(cad_model_path)
                if "comsol_candidate" in reuse_set and cad_model_path is not None:
                    _verify_reused_output(
                        cad_model_path,
                        reused_records["comsol_candidate"]["model"],
                        "comsol_candidate.model", identity_guards.get(cad_model_path.resolve()),
                    )
            if current_stage == "simion_candidate":
                _verify_identity_descriptor(
                    next(
                        path
                        for path in contexts["simion_candidate"]["solver"].values()
                        if path.name == "simion_executable.json"
                    ),
                    Path(simion_exe),
                    "SIMION executable",
                )
            if current_stage == "cad_candidate":
                _verify_identity_descriptor(
                    next(
                        path
                        for path in contexts["cad_candidate"]["inputs"].values()
                        if path.name == "candidate_mph.json"
                    ),
                    Path(stage_for_execution["model_path"]),
                    "Candidate MPH", identity_guards.get(Path(stage_for_execution["model_path"]).resolve()),
                )
                _verify_identity_descriptor(
                    next(
                        path
                        for path in contexts["cad_candidate"]["solver"].values()
                        if path.name == "python_executable.json"
                    ),
                    Path(runtime_plan["execution_source_closure"]["runtime"]["python_executable"]),
                    "CAD Python executable",
                )
            evidence = stage_executor(stage_for_execution, runtime_plan, simion_exe)
            if current_stage == "cad_candidate":
                _verify_identity_descriptor(
                    next(
                        path
                        for path in contexts["cad_candidate"]["inputs"].values()
                        if path.name == "candidate_mph.json"
                    ),
                    Path(stage_for_execution["model_path"]),
                    "Candidate MPH", identity_guards.get(Path(stage_for_execution["model_path"]).resolve()),
                )
            if (
                current_stage == "cad_candidate"
                and "comsol_candidate" in reuse_set
            ):
                _verify_reused_output(
                    Path(stage_for_execution["model_path"]),
                    reused_records["comsol_candidate"]["model"],
                    "comsol_candidate.model", identity_guards.get(Path(stage_for_execution["model_path"]).resolve()),
                )
            if current_stage == "comsol_candidate" and "model" in evidence:
                cad_model_path = Path(evidence["model"]).resolve(strict=True)
            elif current_stage == "comsol_candidate":
                raise RuntimeError(
                    "COMSOL stage did not return model evidence for CAD"
                )
            if (
                current_stage == "comsol_candidate"
                and "cad_candidate" not in contexts
            ):
                contexts["cad_candidate"] = _stage_context(
                    run_root,
                    runtime_plan,
                    "cad_candidate",
                    simion_exe,
                    cad_model=({"bytes":identity_guards[cad_model_path.resolve()].bytes_count,
                                "sha256":identity_guards[cad_model_path.resolve()].sha256}
                               if cad_model_path.resolve() in identity_guards else cad_model_path),
                )
                _declare_context_inputs(
                    run_root,
                    contexts,
                    provenance=reuse_set,
                )
            results.append(
                {
                    "stage_id": current_stage,
                    "status": "success",
                    "execution": "executed",
                    "evidence": evidence,
                }
            )
            if current_stage == "comsol_candidate":
                _publish_comsol_phase_sources(run_root, runtime_plan, evidence,
                    dict.fromkeys(("native", "export", "analysis", "sync"), "executed"))
            if current_stage in REUSABLE_STAGES:
                _verify_frozen_run_inputs(run_root)
                update_candidate_progress(run_root, results, stages)
                _write_candidate_stage_receipt(
                    run_root,
                    stage_id=current_stage,
                    context=contexts[current_stage],
                    outputs=_receipt_outputs(evidence),
                    identity_guards=identity_guards,
                )
        current_stage = stages[-1]["stage_id"]
        summary = _finalize_candidate_summary(run_root, "success", results, identity_guards=identity_guards)
        return run_root, summary
    except KeyboardInterrupt as exc:
        interrupted = _failure_results(
            stages,
            results,
            current_stage,
            status="interrupted",
            error=str(exc),
        )
        summary = _finalize_candidate_summary(run_root, "interrupted", interrupted, current_stage,
                                              identity_guards=identity_guards)
        error = CandidateWorkflowInterrupted(run_root)
        error.summary = summary
        raise error from exc
    except StageTimedOut as exc:
        failed = _failure_results(
            stages,
            results,
            current_stage,
            status="failed",
            error=str(exc),
            failure_class="timeout",
        )
        summary = _finalize_candidate_summary(run_root, "failed", failed, current_stage,
                                              identity_guards=identity_guards)
        error = CandidateWorkflowTimedOut(run_root)
        error.summary = summary
        raise error from exc
    except Exception as exc:
        failed = _failure_results(
            stages,
            results,
            current_stage,
            status="failed",
            error=str(exc),
        )
        summary = _finalize_candidate_summary(run_root, "failed", failed, current_stage,
                                              identity_guards=identity_guards)
        error = CandidateWorkflowError(str(exc), run_root)
        for note in getattr(exc, "__notes__", []):
            error.add_note(note)
        error.summary = summary
        raise error from exc

    finally:
        reuse_guard_stack.close()


def _prepare_execution_request(
    plan_path: Path, simion_exe: str, reuse_parent: Path | None, reuse_through: str | None,
    pa_producer_handoffs: list[tuple[Path, Path]] | None = None,
    host_context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read the frozen plan and reserve disk from its explicit authorities."""
    from msplatform.workflows.oa_candidate.prepare_candidate_run import candidate_native_execution_relative_paths
    plan_path = plan_path.resolve(strict=True)
    plan = load_json(plan_path)
    if not isinstance(host_context, dict) or not host_context:
        raise ValueError("public Candidate execution requires an explicit host_context")
    if plan.get("status") != "EXECUTION_READY":
        raise ValueError(f"candidate plan is not execution-ready: {plan.get('status')}")
    if (reuse_parent is None) != (reuse_through is None) or (
        reuse_through is not None and reuse_through not in REUSABLE_STAGES
    ):
        raise ValueError("candidate reuse requires a parent and a declared stage boundary")
    closure = plan["execution_source_closure"]
    verify_candidate_source_closure(closure)
    for name, record in plan["candidate_inputs"].items():
        path = Path(record["path"])
        if not path.is_file() or sha256(path) != str(record["sha256"]).upper():
            raise ValueError(f"planned candidate input changed before admission: {name}")
    code_root = Path(closure["code_root"]).resolve(strict=True)
    resolved_path = Path(plan["candidate_inputs"]["candidate_resolved_geometry.json"]["path"])
    runtime_path = Path(plan["candidate_inputs"]["candidate_runtime.json"]["path"])
    capacity = validate_artifact_capacity(load_json(runtime_path))
    if capacity != plan.get("artifact_capacity"):
        raise ValueError("candidate disk commitment differs from its frozen runtime contract")
    component_plan = compile_component_pa_plan(
        load_json(resolved_path), repository_root=code_root, simion_exe=Path(simion_exe).resolve(strict=True),
    )
    template_path = plan_path.parent / "run_config.template.json"
    run_root = Path(plan["run_root"]).resolve()
    cache_keys = {item["cache_key"] for item in component_plan["components"] if item["cacheable"]}
    handoff_plan = plan_pa_producer_handoffs(pa_producer_handoffs, expected_cache_keys=cache_keys,
        artifact_root=run_root.parents[3]) if pa_producer_handoffs else None
    protected = [str(plan_path.parent)]
    source_references = []
    reuse_stage_owners = {}
    comsol_disposition = None
    native_input_paths = []
    reused_stages = set(REUSABLE_STAGES[:REUSABLE_STAGES.index(reuse_through)+1]) if reuse_through else set()
    if reuse_parent is not None:
        parent = reuse_parent.resolve(strict=True)
        parent_manifest = parent / "run_manifest.json"
        require_completed_terminal_publication(parent_manifest)
        # Actual original capacity owner pins the explicit source, including a
        # different artifact root. It is not this child's writable scope.
        source_references.append({"manifest_record": file_record(parent_manifest),
                                  "protected_paths": [str(parent)]})
        for stage_id in sorted(reused_stages):
            owner = _resolve_reuse_stage_owner(parent, stage_id)
            reuse_stage_owners[stage_id] = owner
            if all(item["manifest_record"]["path"] != owner["manifest_record"]["path"]
                   for item in source_references):
                source_references.append({"manifest_record": owner["manifest_record"],
                                          "protected_paths": [owner["run_directory"]]})
    if reuse_parent is not None and "comsol_candidate" in reused_stages:
        comsol_disposition = _comsol_reuse_disposition(reuse_parent.resolve(strict=True), closure, run_root.parents[3])
        for original in comsol_disposition["origins"].values():
            record = original["manifest_record"]
            if all(item["manifest_record"]["path"] != record["path"] for item in source_references):
                source_references.append({"manifest_record":record, "protected_paths":[original["owner_directory"]]})
        native = comsol_disposition["origins"]["native"]
        if comsol_disposition["export"] == "executed":
            native_input_paths.extend(native["outputs"][name]["path"] for name in ("model","saved_context"))
        elif comsol_disposition["sync"] == "executed" or "cad_candidate" not in reused_stages:
            native_input_paths.append(native["outputs"]["model"]["path"])
    if native_input_paths and comsol_disposition["origins"]["native"]["outputs"]["model"]["bytes"] > capacity["comsol_bytes"]:
        raise ValueError("Reused model exceeds this request's COMSOL temporary/recovery reservation; explicitly re-evaluate the runtime budget")
    if handoff_plan:
        protected.extend(handoff_plan["protected_paths"])
    entrypoint = Path(frozen_source_path(closure,
        "src/msplatform/workflows/oa_candidate/run_candidate_workflow.py"))
    return {
        "schema_version": 1, "role": "run_artifact_workflow_request",
        "repository_root": str(code_root), "python_executable": closure["runtime"]["python_executable"],
        "host_context": host_context,
        "legacy_artifact_root": str(run_root.parents[3]),
        "execution_run_directory": str(run_root),
        "package": {
            "project": "single_reflection_oa_tof_mass_analyzer", "run_id": plan["run_id"],
            "mode": "design_candidate", "artifact_project_root": str(run_root.parent.parent),
            "software": ["COMSOL", "SIMION", "SolidWorks"], "retention_class": "solver_review",
            **({"expected_execution_relative_paths": candidate_native_execution_relative_paths(
                    closure, code_relative_root=code_root.relative_to(plan_path.parent),
                    model_relative_path=Path(next(stage["model_path"] for stage in plan["stages"]
                        if stage["stage_id"] == "comsol_candidate")).relative_to(run_root))}
               if reused_stages != set(REUSABLE_STAGES) or native_input_paths else {}),
            "retention_reason": "Candidate MPH, CAD and private SIMION delivery remain available for explicit structural review; no promotion is authorized.",
        },
        "capacity": {
            "committed_new_bytes": (
                (0 if "simion_candidate" in reused_stages else sum_component_commitments([component_plan]))
                + (capacity["comsol_bytes"] if "comsol_candidate" not in reused_stages or native_input_paths else 0)
                + (0 if "cad_candidate" in reused_stages else capacity["cad_bytes"])
                + capacity["evidence_bytes"]),
            "source_references": source_references,
            "commitment_inputs": [file_record(path) for path in (plan_path, template_path, runtime_path, resolved_path)]
                + (handoff_plan["source_records"] if handoff_plan else []),
            "protected_paths": sorted(set(protected)),
            "protected_cache_keys": sorted(cache_keys),
        },
        "prepared": {
            "module": "msplatform.workflows.oa_candidate.run_candidate_workflow",
            "function": "_candidate_action", "import_root": str(code_root / "src"), "entrypoint": file_record(entrypoint),
            **({"native_input_paths": sorted(set(native_input_paths))} if native_input_paths else {}),
        },
        "payload": {"plan": file_record(plan_path), "run_config_template": file_record(template_path),
                    "simion_executable": file_record(Path(simion_exe).resolve(strict=True)),
                    "component_pa_plan": component_plan,
                    "pa_producer_handoffs": handoff_plan,
                    "reuse_parent": str(reuse_parent.resolve()) if reuse_parent else None,
                    "reuse_through": reuse_through, "reuse_stage_owners": reuse_stage_owners,
                    "comsol_disposition": comsol_disposition},
    }


def _validate_candidate_writer(writer: dict[str, Any]) -> None:
    from msplatform.execution.owner import validate_writer_completion
    operations = writer["operations"]
    validate_writer_completion(writers_stopped=True,
        expected_operation_ids=tuple(row["operation_id"] for row in operations),
        operations=operations, resource_releases=writer["resource_releases"],
        powershell_owner=True, require_process_identity=False)


def _candidate_action(session: Any, *, request: dict[str, Any], stage_executor: StageExecutor,
                      artifact_store: Any) -> dict[str, Any]:
    try:
        return _candidate_science_action(session, request=request, stage_executor=stage_executor,
                                         artifact_store=artifact_store)
    finally:
        declare_science_files(session)


def _candidate_science_action(session: Any, *, request: dict[str, Any], stage_executor: StageExecutor,
                              artifact_store: Any) -> dict[str, Any]:
    """Run the frozen Candidate worker and return science to the managed Store stage."""
    from msplatform.execution.processes import ProcessExecutionError
    run_root = session.artifact_run_dir
    payload = request["payload"]
    for name in ("plan", "run_config_template", "simion_executable"):
        verify_record(name, payload[name])
    with legacy_native_protection(session, request, artifact_store,
            owner_prefix="oa-candidate-native-sources:") as (capacity_path, protection):
        source_context = run_root / "inputs/native_source_context.json"
        write_json_atomic(source_context, protection.get("source_execution_context"))
        science_path = session.result_dir / "candidate_science.json"
        if science_path.exists():
            raise ValueError("Candidate science result must be new for this run")
        closure = load_json(Path(payload["plan"]["path"]))["execution_source_closure"]
        code_root = Path(closure["code_root"])
        worker = (
            "from pathlib import Path; import sys; "
            "from msplatform.workflows.oa_candidate.run_candidate_workflow "
            "import _execute_candidate_science_worker; "
            "_execute_candidate_science_worker(*(Path(p) for p in sys.argv[1:]))"
        )
        receipt = None
        worker_failure = None
        try:
            receipt = session.run_process("candidate_science", executable=Path(closure["runtime"]["python_executable"]),
                arguments=["-B", "-c", worker, str(session.run_config), str(capacity_path),
                           str(session.execution_request), str(source_context), str(science_path)],
                role="COMSOL", stage="design_candidate", limits=None,
                environment={"PYTHONPATH": os.pathsep.join(python_import_roots(code_root)),
                             "PYTHONDONTWRITEBYTECODE": "1"},
                immutable_input_records=[file_record(session.execution_request, "required_evidence")])
        except ProcessExecutionError as error:
            receipt = error.receipt
            worker_failure = error
        if not science_path.is_file():
            if worker_failure is not None:
                raise worker_failure
            raise RuntimeError("Candidate worker returned no science result")
        science = load_json(science_path)
        if (science.get("role") != "oa_candidate_science_result" or science.get("run_id") != run_root.name
                or science.get("project") != "single_reflection_oa_tof_mass_analyzer"):
            raise ValueError("Candidate science identity differs")
        if receipt["observation"]["exit_code"] and science.get("status") not in {"failed", "interrupted"}:
            raise ValueError("Candidate success contradicts its actual worker exit")
        try:
            _validate_candidate_writer(science["writer_completion"])
        except BaseException as validation_error:
            if science.get("exception") is None:
                raise
            error = RuntimeError(str(science["exception"].get("message") or validation_error))
            error.add_note(f"Candidate writer validation also failed: {validation_error}")
            raise error from validation_error
        summary = dict(science["summary"], run_id=run_root.name)
        outputs = list(dict.fromkeys([*science["output_paths"], str(science_path)]))
        required = [path for path in science["required_output_paths"] if Path(path).is_relative_to(run_root)]
        config = load_json(session.run_config)
        manifest_extra = {"lifecycle_state": "terminal",
            "execution_source_closure": config.get("execution_source_closure", {})}
        if config.get("campaign_binding") is not None:
            manifest_extra["campaign_binding"] = config["campaign_binding"]
        return dict(status=science["status"], summary=summary, output_paths=outputs,
            required_output_paths=required, retention_preserve_paths=[],
            manifest_extra_fields=manifest_extra)


def _execute_candidate_science_worker(run_config_path: Path, capacity_session_path: Path,
        execution_request_path: Path, source_context_path: Path, science_path: Path) -> None:
    """Write one frozen Candidate scientific result, never a second owner completion."""
    run_root = run_config_path.parent
    request = load_json(execution_request_path)
    payload = request["payload"]
    writer: dict[str, Any] = {"operations": [], "resource_releases": []}
    failure = None
    try:
        _, summary = _execute_candidate_stages(
            Path(payload["plan"]["path"]), payload["simion_executable"]["path"],
            reuse_parent=Path(payload["reuse_parent"]) if payload["reuse_parent"] else None,
            reuse_through=payload["reuse_through"], initialized_config_path=run_config_path,
            run_root_override=run_root,
            execution_context={"capacity_session_path": str(capacity_session_path),
                "component_pa_plan": payload["component_pa_plan"],
                "pa_producer_handoffs": payload.get("pa_producer_handoffs"),
                "reuse_stage_owners": payload.get("reuse_stage_owners"),
                "comsol_disposition": payload.get("comsol_disposition"),
                "source_execution_context": load_json(source_context_path),
                "store_capacity_session_path": str(run_root / "logs/capacity_session.json"),
                "store_capacity": load_json(run_root / "logs/capacity_session.json"),
                "host_context": payload["host_context"],
                "execution_run_directory": os.environ.get("MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY", str(run_root)),
                "context_sha256": sha256(execution_request_path).lower(),
                "writer_completion": writer},
        )
    except BaseException as error:
        failure = error
        summary = getattr(error, "summary", None)
        if summary is None:
            summary = {"schema_version": 1, "role": "oa_tof_candidate_run_summary", "status": "failed",
                "failure_stage": "preparation", "candidate_decision": "no_candidate_decision",
                "performance_claim_allowed": False, "stages": []}
    summary = dict(summary, run_id=run_root.name)
    if failure is not None:
        config = load_json(run_config_path)
        for name, value in list(config.get("inputs", {}).items()):
            if (name.startswith("stage_reuse_") and name.endswith("_provenance")
                    and not Path(value).exists()):
                del config["inputs"][name]
                config.get("input_sha256", {}).pop(name, None)
        write_json_atomic(run_config_path, config)
        summary["error"] = f"{type(failure).__name__}: {failure}"
        summary["failure_notes"] = list(getattr(failure, "__notes__", []))
    outputs = sorted(path for path in run_root.rglob("*") if path.is_file()
                     and not path.is_relative_to(run_root / "inputs")
                     and path.name not in {"run_config.json", "run_manifest.json"})
    required = [Path(value) for stage in summary.get("stages", [])
                for value in stage.get("evidence", {}).values()
                if isinstance(value, str) and Path(value).is_file() and Path(value).is_relative_to(run_root)]
    required.extend(path for path in _require_success_evidence(summary)
                    if path not in required and path.is_relative_to(run_root))
    write_json_atomic(science_path, {
        "schema_version": 1, "role": "oa_candidate_science_result", "run_id": run_root.name,
        "project": "single_reflection_oa_tof_mass_analyzer", "status": summary["status"], "summary": summary,
        "output_paths": [str(path) for path in outputs], "required_output_paths": [str(path) for path in required],
        "writer_completion": writer,
        "exception": ({"type": type(failure).__name__, "message": str(failure),
                       "notes": list(getattr(failure, "__notes__", []))} if failure is not None else None),
    })
    if failure is not None and summary["status"] == "success":
        raise ValueError("Candidate failure contradicts its scientific success") from failure
    if failure is not None:
        raise failure


def _require_success_evidence(summary: dict[str, Any]) -> list[Path]:
    """Bind every declared scientific success output, including raw events."""
    if summary.get("status") != "success":
        return []
    required: list[Path] = []
    for stage in summary.get("stages", []):
        if stage.get("stage_id") != "comsol_candidate":
            continue
        evidence = stage.get("evidence", {})
        for name in ("analysis_request", "analysis_receipt"):
            value = evidence.get(name)
            if not isinstance(value, str) or not Path(value).is_file():
                raise RuntimeError(f"successful Candidate is missing required {name}")
            required.append(Path(value))
        request = load_json(required[-2])
        raw_events = Path(request.get("raw_events_csv", ""))
        if not raw_events.is_file():
            raise RuntimeError("successful Candidate is missing required raw detector events")
        required.append(raw_events)
    return required


def _guard_candidate_store_sources(store: Any, request: dict[str, Any]):
    payload = request["payload"]
    records = []
    if payload.get("reuse_parent"):
        records.append(file_record(Path(payload["reuse_parent"]) / "run_manifest.json", "required_evidence"))
    records.extend(value["manifest_record"] for value in payload.get("reuse_stage_owners", {}).values())
    disposition = payload.get("comsol_disposition") or {}
    records.extend(value["manifest_record"] for value in disposition.get("origins", {}).values())
    return guard_store_manifests(store, records)


def _candidate_host_context(context: Any) -> dict[str, Any]:
    return {"workspace": str(context.workspace), "python_executable": str(context.python_executable),
            "host_state_path": str(context.host_state_path), "policy_path": str(context.policy_path)}


def run_candidate_workflow(
    plan_path: Path, simion_exe: str, stage_executor: StageExecutor = execute_stage, *,
    reuse_parent: Path | None = None, reuse_through: str | None = None,
    pa_producer_handoffs: list[tuple[Path, Path]] | None = None,
    host_context: dict[str, Any] | None = None,
    artifact_store: Any = None, context: Any = None,
) -> tuple[Path, dict[str, Any]]:
    """Run Candidate science under an explicit Store and managed execution context."""
    from functools import partial
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.owner import run_managed_stage, standalone_native_store
    if artifact_store is None or not isinstance(context, ExecutionContext):
        raise ValueError("Candidate execution requires an explicit ArtifactStore and ExecutionContext")
    if host_context is not None and host_context != _candidate_host_context(context):
        raise ValueError("Candidate host_context differs from its ExecutionContext")
    request = _prepare_execution_request(plan_path, simion_exe, reuse_parent, reuse_through,
        pa_producer_handoffs, _candidate_host_context(context))
    scope = None
    try:
        with _guard_candidate_store_sources(artifact_store, request) as required_assets:
            with standalone_native_store(artifact_store, task_key="oa-candidate:" + request["package"]["run_id"],
                    budget=request["capacity"]["committed_new_bytes"], required_assets=required_assets) as scope:
                try:
                    result = run_managed_stage(context, artifact_store=artifact_store,
                        descriptor=dict(project=request["package"]["project"], mode="design_candidate",
                                        software=request["package"]["software"]),
                        run_id=request["package"]["run_id"],
                        payload=dict(request["payload"], workflow="design_candidate",
                                     host_context=request["host_context"]),
                        committed_new_bytes=request["capacity"]["committed_new_bytes"],
                        commitment_inputs=request["capacity"]["commitment_inputs"],
                        retention=dict(policy_version=1, **{"class": request["package"]["retention_class"]},
                                       reason=request["package"]["retention_reason"]),
                        expected_operation_ids=("candidate_science",), operation_dependencies={},
                        expected_relative_paths=request["package"].get("expected_execution_relative_paths", []),
                        use_short_execution_path=True,
                        action=partial(_candidate_action, request=request, stage_executor=stage_executor,
                                       artifact_store=artifact_store),
                        action_record=file_record(Path(__file__).resolve(), "required_evidence"),
                        completion_api=no_particle_batch_completion_api)
                    scope["reported_status"] = result["status"]
                except BaseException:
                    scope["reported_status"] = "failed"
                    raise
    except BaseException as failure:
        if scope is not None:
            failure.add_note("OA Candidate Store run_id: " + scope["parent_run_id"])
            for asset_id in scope["produced"]:
                failure.add_note("OA Candidate native stage asset_id: " + asset_id)
        raise
    run_root = Path(result["run_directory"])
    summary = load_json(run_root / "summary.json")
    summary.update(store_run_id=scope["parent_run_id"],
        store_run_path=str(scope["published_path"]) if scope["published_path"] is not None else None,
        store_stage_asset_id=scope["produced"][-1])
    if summary["status"] == "interrupted":
        raise CandidateWorkflowInterrupted(run_root)
    if any(stage.get("failure_class") == "timeout" for stage in summary.get("stages", [])):
        raise CandidateWorkflowTimedOut(run_root)
    if summary["status"] != "success":
        error = CandidateWorkflowError(str(summary.get("error") or summary.get("failure_stage") or "Candidate failed"), run_root)
        error.summary = summary
        for note in summary.get("failure_notes", []):
            error.add_note(note)
        error.add_note("OA Candidate Store run_id: " + scope["parent_run_id"])
        error.add_note("OA Candidate native stage asset_id: " + scope["produced"][-1])
        raise error
    return run_root, summary


def recover_candidate_finalization(context: Any, *, artifact_store: Any, stage_asset_id: str,
                                   store_run_id: str) -> dict[str, Any]:
    """Replay one terminal Candidate Store stage and any outer publication."""
    return recover_store_stage(context, artifact_store=artifact_store, stage_asset_id=stage_asset_id,
        store_run_id=store_run_id, project="single_reflection_oa_tof_mass_analyzer", modes={"design_candidate"})



def _native_stage_execution_view(command: list[str], environment: dict[str, str] | None,
                                 plan: dict[str, Any]) -> tuple[list[str], dict[str, str]]:
    """Transport only this owner's actual native paths through its public view."""
    from msplatform.execution.run_paths import current_run_directories, project_native_run_path
    current = current_run_directories()
    if current is not None and Path(current[0]).resolve() != Path(plan["run_root"]).resolve():
        raise ValueError("Native stage does not belong to the active public run context")
    native_environment = {key: project_native_run_path(value) for key, value in (environment or {}).items()}
    # Only explicitly declared, admitted source inputs may acquire a source
    # execution spelling. External tools and unrelated paths are not searched.
    from msplatform.execution.run_paths import project_run_path
    context = plan.get("source_execution_context")
    for key in ("OATOF_CANDIDATE_MODEL_PATH", "OATOF_COMSOL_MODEL_PATH"):
        if key not in (environment or {}):
            continue
        model = Path(environment[key])
        if model.resolve().is_relative_to(Path(plan["run_root"]).resolve()):
            continue
        if (not isinstance(context, dict) or context.get("role") != "run_source_execution_context"
                or Path(context.get("child_run_directory", "")).resolve() != Path(plan["run_root"]).resolve()
                or str(context.get("request_sha256", "")).lower() != str(plan.get("context_sha256", "")).lower()):
            raise ValueError("Native saved-model consumption lacks its admitted source execution context")
        matches = [source for source in context["sources"] if str(model.resolve()) in source["input_paths"]]
        if len(matches) != 1:
            raise ValueError("Native saved model is not one uniquely declared source input")
        source = matches[0]
        native_environment[key] = project_run_path(model, source["target_directory"], source["execution_directory"])
    original_config = (environment or {}).get("OATOF_CANDIDATE_RUN_CONFIG_PATH")
    if original_config and Path(original_config).is_file():
        # Only the execution view of actual inputs changes. The owner config,
        # capacity metadata and scientific values remain the frozen authority.
        document = load_json(Path(original_config))
        document["inputs"] = {key: project_native_run_path(value)
                              for key, value in document.get("inputs", {}).items()}
        projected_config = Path(plan["run_root"]) / "inputs/native_run_config.json"
        write_json_atomic(projected_config, document)
        native_environment["OATOF_CANDIDATE_RUN_CONFIG_PATH"] = project_native_run_path(projected_config)
    return [project_native_run_path(value) for value in command], native_environment



def _persist_native_json_paths(plan: dict[str, Any]) -> None:
    """Normalize stopped-writer JSON references, never a model or parent input."""
    from msplatform.execution.run_paths import project_run_path
    root = Path(plan["run_root"])
    from msplatform.execution.run_paths import current_run_directories
    current = current_run_directories()
    execution = plan.get("execution_run_directory", str(current[1]) if current is not None else str(root))
    if execution == str(root):
        return
    def canonical(value: Any) -> Any:
        if isinstance(value, dict):
            return {key: canonical(item) for key, item in value.items()}
        if isinstance(value, list):
            return [canonical(item) for item in value]
        if isinstance(value, str):
            return project_run_path(value, execution, root)
        return value
    paths = [*root.glob("comsol/*.mph.postprocess.json"), *root.glob("results/*.analysis_request.json")]
    paths += [root / "results/cold_postprocess_result.json", root / "inputs/native_run_config.json"]
    for path in paths:
        if path.is_file():
            document = load_json(path)
            normalized = canonical(document)
            if normalized != document:
                write_json_atomic(path, normalized)



def _comsol_phase_sources(parent: Path) -> dict[str, dict[str, Any]]:
    """Read four explicit, flat owners from this Candidate's bound provenance.

    A successor never recursively discovers another run. A local phase is
    covered by this manifest; an inherited phase has its original manifest as
    an explicit input. The original owner's records remain its records.
    """
    from msplatform.io.manifest_records import record_path
    parent = parent.resolve(strict=True)
    manifest_path = parent / 'run_manifest.json'
    require_completed_terminal_publication(manifest_path)
    manifest = load_json(manifest_path)
    config_path = parent / 'run_config.json'
    verify_record('phase source config', manifest['run_config'], base_dir=parent)
    config = load_json(config_path)
    phases = config.get('provenance', {}).get('comsol_phases')
    if not isinstance(phases, dict) or set(phases) != {'native','export','analysis','sync'}:
        raise ValueError('Original COMSOL owner lacks comparable native/export phase facts. The current field generator requires explicit Electrostatics initialization; request the necessary new native stage rather than accepting an unproved old implementation. Sufficient sealed detector CSV remains readable with msplatform.workflows.historical_comsol_detector without COMSOL.')
    result = {}
    for phase, item in phases.items():
        implementation_name = 'comsol_phase_' + phase
        implementation = manifest['inputs'].get(implementation_name)
        if implementation is None or config['inputs'].get(implementation_name) != str(record_path(implementation, base_dir=parent)):
            raise ValueError(f'{phase} implementation is not bound by its source manifest/config')
        verify_record(phase+' implementation', implementation, base_dir=parent)
        owner_input = item.get('owner_manifest_input')
        if owner_input is None:
            owner = parent
            owner_manifest = manifest
            owner_record = file_record(manifest_path)
        else:
            if owner_input != 'comsol_' + phase + '_source_manifest':
                raise ValueError('COMSOL phase has an unrecognized owner input')
            owner_record = manifest['inputs'].get(owner_input)
            if owner_record is None or config['inputs'].get(owner_input) != str(record_path(owner_record, base_dir=parent)):
                raise ValueError('COMSOL original owner is not an explicit bound source input')
            verify_record(phase+' original owner manifest', owner_record, base_dir=parent)
            owner_path = record_path(owner_record, base_dir=parent)
            require_completed_terminal_publication(owner_path)
            owner = owner_path.parent
            owner_manifest = load_json(owner_path)
        if owner_manifest.get('project') != 'single_reflection_oa_tof_mass_analyzer' or owner_manifest.get('run_id') != owner.name:
            raise ValueError('COMSOL phase original owner differs')
        outputs = item.get('outputs')
        pending = item.get('status') == 'pending' and phase != 'native'
        if not isinstance(outputs, dict) or (not outputs and not pending):
            raise ValueError('COMSOL phase lacks its actual output records')
        required_outputs = {'native':{'model','build_report'}, 'export':{'analysis_request','raw_events'},
                            'analysis':{'analysis_receipt','analysis_contract'}, 'sync':{'sync_report'}}
        if not pending and not required_outputs[phase] <= outputs.keys():
            raise ValueError('COMSOL '+phase+' does not retain its complete actual output contract')
        bound = [*owner_manifest.get('inputs', {}).values(), *owner_manifest.get('outputs', [])]
        for name, record in outputs.items():
            path = record_path(record, base_dir=owner)
            if not path.is_relative_to(owner):
                raise ValueError('Phase output must belong to its explicitly named actual owner')
            matches = [row for row in bound if record_path(row, base_dir=owner) == path]
            if len(matches) != 1 or any(str(matches[0][key]).upper() != str(record[key]).upper() for key in ('bytes','sha256')):
                raise ValueError(f'COMSOL {phase}.{name} is not bound by its actual owner')
            # Model content is checked by the one active FileIdentityGuard in
            # the engine. This metadata admission does not reread the MPH.
            if name != 'model':
                verify_record(phase+'.'+name, record, base_dir=owner)
            outputs[name] = dict(record, path=str(path))
        if phase == 'export' and not pending:
            request = load_json(Path(outputs['analysis_request']['path']))
            if (request.get('role') != 'oatof_comsol_detector_events_analysis_request'
                    or Path(request.get('raw_events_csv','')).resolve() != Path(outputs['raw_events']['path'])):
                raise ValueError('COMSOL export request does not bind the actual owner CSV')
        result[phase] = {'owner_directory':str(owner), 'manifest_record':owner_record,
            'implementation':load_json(record_path(implementation, base_dir=parent)),
            'status':'pending' if pending else 'success', 'outputs':outputs}
    return result


def _publish_comsol_phase_sources(run_root: Path, runtime_plan: dict, evidence: dict,
                                  execution: dict, inherited: dict | None = None) -> None:
    """Bind actual local outputs or original owners into existing provenance."""
    from msplatform.io.manifest_records import record_path
    config_path = run_root / 'run_config.json'
    config = load_json(config_path)
    names = {'native':('model','build_report'), 'export':('analysis_request',),
             'analysis':('analysis_receipt','analysis_contract'), 'sync':('sync_report',)}
    phases = {}
    for phase, keys in names.items():
        if execution[phase] == 'pending':
            phases[phase] = {'status':'pending', 'owner_manifest_input':None, 'outputs':{}}
            continue
        if execution[phase] == 'reused' and inherited is not None:
            original = inherited[phase]
            if original.get('status', 'success') != 'success':
                raise ValueError('A pending phase cannot be published as reused success')
            input_name = 'comsol_' + phase + '_source_manifest'
            record = original['manifest_record']
            config['inputs'][input_name] = str(record_path(record, base_dir=Path(original['owner_directory'])))
            config['input_sha256'][input_name] = record['sha256']
            phases[phase] = {'owner_manifest_input':input_name, 'outputs':original['outputs']}
        else:
            native_receipt = run_root / 'stage_receipts/comsol_native.json'
            native_records = load_json(native_receipt)['outputs'] if phase == 'native' and native_receipt.is_file() else {}
            outputs = {name:(native_records[name] if name in native_records else file_record(Path(evidence[name]))) for name in keys}
            if phase == 'native':
                context = Path(evidence['model'] + '.postprocess.json')
                if context.is_file():
                    outputs['saved_context'] = native_records.get('saved_context') or file_record(context)
            if phase == 'export':
                request = load_json(Path(evidence['analysis_request']))
                outputs['raw_events'] = file_record(Path(request['raw_events_csv']))
                context = Path(evidence['model'] + '.postprocess.json')
                if context.is_file() and context.is_relative_to(run_root):
                    outputs['saved_context'] = file_record(context)
            phases[phase] = {'owner_manifest_input':None, 'outputs':outputs}
    config.setdefault('provenance', {})['comsol_phases'] = phases
    write_json_atomic(config_path, config)


def _comsol_reuse_disposition(parent: Path, closure: dict, artifact_root: Path) -> dict:
    """Freeze actual required post-solve operations before capacity admission."""
    from msplatform.workflows.oa_candidate.candidate_source_closure import candidate_comsol_source_phases
    from msplatform.workflows.oa_candidate.prepare_candidate_run import select_postprocess_parent
    origins = _comsol_phase_sources(parent)
    current = candidate_comsol_source_phases(closure)
    if origins['native']['implementation'] != current['native']:
        raise ValueError('COMSOL native scientific inputs/implementation changed; request the necessary new native stage')
    disposition = {phase:('reused' if origins[phase]['status'] == 'success' and current[phase] == origins[phase]['implementation'] else 'executed')
                   for phase in ('native','export','analysis','sync')}
    disposition['origins'] = origins
    disposition['analysis_source_owner'] = origins['export']['owner_directory']
    if disposition['export'] == 'reused':
        disposition['csv_selection'] = _comsol_csv_selection(origins)
    if disposition['export'] == 'executed':
        native = origins['native']
        context = native['outputs'].get('saved_context')
        if context is None:
            raise ValueError('Changed COMSOL exporter requires the original bound saved-solution context; CSV reanalysis remains available through msplatform.workflows.historical_comsol_detector')
        selected = select_postprocess_parent(Path(native['owner_directory']), artifact_root)
        selected.update(exports=None, model_record=native['outputs']['model'], context_record=context,
                        parent=native['owner_directory'])
        disposition['cold_selection'] = selected
        disposition['analysis'] = 'executed'
    return disposition


def _record_candidate_native_completion(stage: dict, plan: dict) -> bool:
    """Publish only proven raw-save completion after the actual writer stopped.

    A failed extraction/plot wrapper can still have completed the unique native
    save prefix. The bound sidecar, original inputs and actual public writer
    facts are all required. No PASS is inferred from a model filename alone.
    """
    import math
    root = Path(plan['run_root'])
    model = Path(stage['model_path'])
    context_path = Path(str(model)+'.postprocess.json')
    if not context_path.is_file() or not model.is_file():
        return False
    writer = plan.get('writer_completion')
    operations = [] if not isinstance(writer, dict) else [row for row in writer['operations']
        if row.get('resource_release_id') == 'comsol_build_completion']
    if not operations or any(row.get('observation', {}).get('exit_confirmed') is not True for row in operations):
        return False
    closure = plan['execution_source_closure']
    verify_candidate_source_closure(closure)
    from msplatform.workflows.oa_candidate.candidate_source_closure import project_comsol_native_implementation
    project_comsol_native_implementation(closure)
    writer_path = root/'logs/native_save_writer_facts.json'
    write_json_atomic(writer_path, writer)
    _validate_candidate_writer(writer)
    config = load_json(root/'run_config.json')
    context = load_json(context_path)
    if (context.get('schema_version'),context.get('role'),context.get('solution_tag'),context.get('dataset_tag'),context.get('native_particle_solve_count')) != (1,'oatof_saved_particle_solution','sol2','pdset1',1):
        raise ValueError('Raw-save context does not prove the frozen native solve/save prefix')
    save_state = context.get('model_save_state')
    if not isinstance(save_state,str) or save_state not in {'raw_complete','gui_update_complete'}:
        config.setdefault('provenance', {})['model_save_completion'] = {
            'state':save_state,'status':'unknown','data_validity':'unknown',
            'context_record':file_record(context_path)}
        write_json_atomic(root/'run_config.json',config)
        raise ValueError('MODEL_SAVE_COMPLETION_UNKNOWN: GUI same-path update is unfinished or its completion evidence is missing; do not claim a raw/native saved asset. Sufficient sealed CSV may be analyzed separately; otherwise inspect the original saved/recovery model before another native request.')
    count = plan['run_instance']['particle_count']
    if type(count) is not int or count != 100 or context.get('particle_count') != count:
        raise ValueError('Raw-save population differs from the frozen Candidate request')
    times = context.get('solution_times_s')
    if not isinstance(times,list) or len(times)<2 or any(type(value) not in (int,float) or not math.isfinite(value) for value in times) or any(right<left for left,right in zip(times,times[1:])) or times[-1]<=times[0]:
        raise ValueError('Raw-save solution times are incomplete')
    if context.get('saved_model_bytes') != model.stat().st_size:
        raise ValueError('Raw-save context does not bind the actual persisted model size')
    for field, key in (('contract_path','candidate_resolved_geometry.json'),('source_path','candidate_particle_table')):
        if Path(context.get(field,'')).resolve() != Path(config['inputs'][key]).resolve():
            raise ValueError('Raw-save input differs from the frozen '+field)
    native_context = plan['comsol_native_context']
    model = model.resolve(strict=True)
    if not model.is_relative_to(root.resolve()):
        raise ValueError(f'A producer may establish identity only for its own saved model: {model} outside {root}')
    guards = plan['_identity_guards']
    if model not in guards:
        guards[model] = plan['_model_guard_stack'].enter_context(guarded_file_identity(model))
    if guards[model].bytes_count != context['saved_model_bytes']:
        raise ValueError('Protected raw-save identity differs from its saved context')
    native_fact = {'stage_id':'comsol_native','status':'success','execution':'executed',
        'evidence':{'model':str(model),'saved_context':str(context_path)},
        'scope':'raw native solution saved; export, analysis and sync remain separate'}
    update_candidate_progress(root, [*plan.get('stage_results_so_far', []), native_fact], plan['stages'])
    receipt = _write_candidate_stage_receipt(root, stage_id='comsol_native', context=native_context,
        outputs={'model':model, 'saved_context':context_path,
                 'build_completion':root/'logs/comsol_build_completion.json'}, identity_guards=guards)
    config = load_json(root/'run_config.json')
    config.setdefault('provenance', {})['comsol_native_completion'] = file_record(receipt)
    write_json_atomic(root/'run_config.json',config)
    _publish_comsol_phase_sources(root,plan,
        {'model':str(model),'build_report':str(Path(stage['report_path']))},
        {'native':'executed','export':'pending','analysis':'pending','sync':'pending'})
    return True


def _comsol_csv_selection(origins: dict) -> dict:
    """Project sufficient existing events with their flat original science owner."""
    from msplatform.io.manifest_records import record_path
    from msplatform.workflows.oa_candidate.prepare_candidate_run import validate_artifact_capacity
    science = origins['native']
    science_manifest = load_json(Path(science['manifest_record']['path']))
    root = Path(science['owner_directory'])
    config_record = science_manifest['run_config']
    verify_record('original phase science config',config_record,base_dir=root)
    config = load_json(record_path(config_record,base_dir=root))
    def original_input(name):
        value = config['inputs'].get(name)
        if not isinstance(value,str) or not Path(value).is_absolute():
            raise ValueError('Original phase science lacks frozen '+name)
        record = science_manifest.get('inputs',{}).get(name)
        if record is None or record_path(record,base_dir=root)!=Path(value).resolve():
            raise ValueError('Original phase scientific input is not its declared manifest binding: '+name)
        verify_record(name,record,base_dir=root)
        return dict(record,path=value)
    inputs={'contract_path':original_input('candidate_resolved_geometry.json'),
            'source_path':original_input('candidate_particle_table')}
    budget=original_input('candidate_runtime.json')
    capacity=validate_artifact_capacity(load_json(Path(budget['path'])))
    exporter=origins['export']
    if exporter['status']!='success' or not {'analysis_request','raw_events'}<=exporter['outputs'].keys():
        raise ValueError('Original phase event export is not complete')
    return {'science_reference':{'manifest_record':science['manifest_record']},
        'export_source_reference':{'manifest_record':exporter['manifest_record']},
        'source_reference':{'manifest_record':science['manifest_record']},
        'source_references':[{'manifest_record':owner['manifest_record'],'protected_paths':[owner['owner_directory']]}
                            for owner in (science,exporter)],
        'inputs':inputs,'budget_record':budget,
        'exports':{'request':exporter['outputs']['analysis_request'],'events':exporter['outputs']['raw_events']},
        'new_bytes':capacity['evidence_bytes'],'native_runtime_bytes':0,
        'scope':'comsol_postprocessing_only','parent':science['owner_directory']}


def _freeze_comsol_postprocess_selection(run_root: Path, selection: dict) -> None:
    """Keep the existing recovery input shape for a normal post-solve consumer."""
    path=run_root/'inputs/postprocess_source_selection.json'
    if path.exists() and load_json(path)!=selection:
        raise ValueError('Normal post-solve source selection differs from its frozen request')
    write_json_atomic(path,selection)
    config=load_json(run_root/'run_config.json')
    config['inputs']['postprocess_source_selection']=str(path)
    config['input_sha256']['postprocess_source_selection']=sha256(path)
    config.setdefault('provenance',{})['science_reference']=selection['science_reference']
    write_json_atomic(run_root/'run_config.json',config)
