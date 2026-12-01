"""Store-owned execution transport for the existing RF scientific workers."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from datetime import datetime
from functools import partial
import json
from pathlib import Path
import sys
import tempfile
from typing import Any, Mapping, Sequence

from msplatform.execution.artifact_naming import validate_run_id
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext, load_environment
from msplatform.execution.owner import (
    current_managed_native_store,
    recover_managed_native_store_stage,
    run_managed_stage,
    validate_writer_completion,
)
from msplatform.execution.native_source_guard import guard_historical_run
from msplatform.execution.process_observation import run_observed_process
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.retention import classify_file
from msplatform.execution.run_session import RunSession
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore


_WORKFLOWS = {
    "finite-comsol": dict(script="run_finite_3d_transport.ps1", mode="resolved_design_transport",
                          role="COMSOL", stage="solver", software=["COMSOL 6.4", "MATLAB R2025b", "Python 3.11"]),
    "finite-simion": dict(script="run_simion_finite_3d_transport.ps1", mode="resolved_design_transport",
                          role="SIMION", stage="prepare", software=["SIMION 2020", "Python 3.11"]),
    "interface-comsol": dict(script="run_comsol.ps1", mode="transport_interface_readiness",
                             role="COMSOL", stage="solver", software=["COMSOL 6.4", "MATLAB R2025b", "Python 3.11"]),
    "interface-simion": dict(script="run_simion.ps1", mode="transport_interface_readiness",
                             role="SIMION", stage="prepare", software=["SIMION 2020", "Python 3.11"]),
    "mass-filter-simion": dict(script="run_mass_filter_simion.ps1", mode="mass_filter_reference",
                               role="SIMION", stage="prepare", software=["SIMION 2020", "Python 3.11"]),
    "mass-filter-comsol": dict(script="run_mass_filter_comsol.ps1", mode="mass_filter_reference",
                               role="COMSOL", stage="solver", software=["COMSOL 6.4", "MATLAB R2025b", "Python 3.11"]),
    "convergence-comparison": dict(script="run_comparison.ps1", mode="same_solver_numerical_convergence",
                                   role="GATE", stage="postprocess", software=["Python 3.11"]),
    "response-comparison": dict(script="compare_responses.ps1", mode="mass_filter_reference",
                                role="GATE", stage="postprocess", software=["Python 3.11"]),
    "cross-solver": dict(script="compare_cross_solver.ps1", mode="transport_interface_readiness_cross_solver_comparison",
                         role="GATE", stage="postprocess", software=["COMSOL 6.4", "SIMION 2020", "Python 3.11"]),
    "campaign-analysis": dict(script="run_rf_campaign_analysis.ps1", mode="multipole_campaign_analysis",
                              role="GATE", stage="postprocess", software=["Python 3.11"]),
}
_FILE_OPTIONS = {
    "-ResolvedRuntimeProfilePath", "-EvidenceContractPath", "-ParticleSourcePath", "-SourceFamilyPath",
    "-ParticleTablePath", "-ParticleBundleMetadataPath", "-ParticleDistributionPath",
    "-SolverNumericsContractPath", "-InterfaceContractPath", "-ScientificModePath",
    "-LayoutTemplateRegistryPath", "-SourceIonPath", "-LimitsPath", "-ParentManifestPath",
    "-StoppedReceiptPath", "-ContinuationPredecessorManifestPath", "-NativeFieldRunPath",
    "-BaselineManifestPath", "-RefinedManifestPath", "-ComsolManifestPath", "-SimionManifestPath", "-L1ManifestPath",
    "-ReferenceComsolManifestPath",
    "-EngineeringBudgetPath", "-OfficialSolverNumericsContractPath", "-PlanPath", "-PreflightPath",
}
_DEPLOYMENT_OPTIONS = {"--workspace", "--execution-environment", "--environment-profile", "--artifact-root"}


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"RF worker record must be a JSON object: {path}")
    return value


def _option(arguments: Sequence[str], name: str) -> str | None:
    matches = [arguments[index + 1] for index, value in enumerate(arguments[:-1])
               if value.lower() == name.lower()]
    if len(matches) > 1:
        raise ValueError(f"RF worker option is repeated: {name}")
    return matches[0] if matches else None


def _required_run_id(workflow: str, arguments: Sequence[str]) -> str:
    run_id = _option(arguments, "-RunId")
    if run_id:
        validate_run_id(run_id)
        return run_id
    suffix = {
        "finite-comsol": "rf-transport__no-collision",
        "finite-simion": "rf-transport__no-collision",
        "interface-comsol": "rf-transport__interface-readiness",
        "interface-simion": "rf-transport__interface-readiness",
        "mass-filter-simion": "mass-filter__n700",
        "mass-filter-comsol": "mass-filter__rf-dc-scan",
        "convergence-comparison": "rf-time-convergence",
        "response-comparison": "rf-mass-filter-response-comparison",
        "cross-solver": "rf-transport__interface-readiness",
        "campaign-analysis": "rf-campaign-analysis",
    }[workflow]
    if workflow == "campaign-analysis":
        return datetime.now().strftime("%Y%m%d_%H%M%S__analysis__python__rf-campaign-analysis")
    if workflow == "convergence-comparison":
        solver = (_option(arguments, "-Solver") or "simion").lower()
        return datetime.now().strftime(f"%Y%m%d_%H%M%S__analysis__python__rf-{solver}-time-convergence")
    if workflow == "response-comparison":
        return datetime.now().strftime("%Y%m%d_%H%M%S__analysis__python__rf-mass-filter-response-comparison")
    if workflow == "cross-solver":
        return datetime.now().strftime("%Y%m%d_%H%M%S__analysis__cross__rf-transport__interface-readiness")
    scope = "comsol" if workflow.endswith("comsol") else "simion"
    return datetime.now().strftime(f"%Y%m%d_%H%M%S__sim__{scope}__{suffix}")


def _limits_from_runtime(arguments: Sequence[str], solver: str) -> tuple[dict[str, Any], dict[str, Any]]:
    resolved = _option(arguments, "-ResolvedRuntimeProfilePath")
    if resolved is None:
        raise ValueError("Store finite transport requires its resolved runtime profile")
    document = _json(Path(resolved))
    try:
        budget = document["engineering_budget"]["inline_contract"]
        source = budget["pilot_authorization"]["limits"]
        limits = dict(source, wall_clock_seconds=source["wall_clock_seconds_by_solver"][solver])
        retention = dict(class_id=document.get("retention_class"),
                         budget=budget, runtime=document)
    except (KeyError, TypeError) as error:
        raise ValueError("RF runtime does not contain its resolved engineering budget") from error
    return limits, retention


def _validate_finite_budget(arguments: Sequence[str], solver: str, run_id: str) -> None:
    from msplatform.workflows.rf_resource_budget import validate_pilot_budget

    runtime = _json(Path(_option(arguments, "-ResolvedRuntimeProfilePath") or ""))
    if runtime.get("role") != "multipole_resolved_runtime_profile":
        return
    particle = runtime["particle_source"]
    source = _option(arguments, "-ParticleSourcePath") or particle.get("path")
    retention = (_option(arguments, "-RetentionClass") or runtime.get("retention_class")
                 or ("compact" if solver == "comsol" else "solver_review"))
    validate_pilot_budget(
        repo_root=Path(__file__).resolve().parents[2],
        budget_path=Path(runtime["engineering_budget"]["path"]),
        project_id=runtime["project_id"], solver=solver,
        runtime_profile_id=runtime["runtime_profile_id"],
        design_profile_id=runtime["design_profile_id"],
        particle_source_path=Path(source) if source else None,
        retention_class=retention, run_id=run_id if solver == "simion" else None,
        resolved_runtime=runtime,
    )


def _limits_from_budget(arguments: Sequence[str], solver: str) -> dict[str, Any]:
    path = _option(arguments, "-EngineeringBudgetPath")
    if path is None:
        raise ValueError("RF finite analysis requires its explicit engineering budget")
    budget = _json(Path(path))
    try:
        source = budget["pilot_authorization"]["limits"]
        return dict(source, wall_clock_seconds=source["wall_clock_seconds_by_solver"][solver])
    except (KeyError, TypeError) as error:
        raise ValueError("RF finite analysis engineering budget differs") from error


def _limits_from_interface(arguments: Sequence[str]) -> dict[str, Any]:
    path = _option(arguments, "-LimitsPath")
    if path is None:
        raise ValueError("Store interface COMSOL requires its explicit LimitsPath")
    limits = _json(Path(path))
    required = {"wall_clock_seconds", "transient_run_directory_bytes",
                "process_tree_working_set_bytes", "minimum_system_available_memory_bytes"}
    if set(limits) != required or any(type(limits[name]) is not int or limits[name] <= 0 for name in required):
        raise ValueError("RF interface Limits document differs")
    return limits


def _stage_policy(context: ExecutionContext, action: str) -> tuple[dict[str, Any], dict[str, Any]]:
    from msplatform.execution.stage_policy import read_stage_policy
    return read_stage_policy(context, action)


def _retention(workflow: str, arguments: Sequence[str],
               context: ExecutionContext) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    commitment = [file_record(Path(__file__).resolve(), "required_evidence")]
    if workflow.startswith("finite-"):
        solver = workflow.rsplit("-", 1)[1]
        analyzing = _option(arguments, "-ParentManifestPath") is not None
        limits, selected = ((None, dict(class_id=None, budget=None, runtime=None)) if analyzing
                            else _limits_from_runtime(arguments, solver))
        class_id = _option(arguments, "-RetentionClass") or selected["class_id"]
        if class_id is None:
            class_id = "compact" if solver == "comsol" else "solver_review"
        reason = _option(arguments, "-RetentionReason")
        if reason is None:
            reason = ("Producer-owned fractional field/IOB and complete batch evidence retained for explicit stage reuse."
                      if class_id != "compact" else None)
        retention = dict(policy_version=1, **{"class": class_id}, reason=reason)
        resolved = _option(arguments, "-ResolvedRuntimeProfilePath")
        if resolved:
            commitment.append(file_record(Path(resolved), "required_evidence"))
        if analyzing:
            commitment.append(file_record(Path(_option(arguments, "-EngineeringBudgetPath") or ""),
                                          "required_evidence"))
        elif selected["runtime"] is not None:
            budget_path = selected["runtime"]["engineering_budget"].get("path")
            if budget_path:
                commitment.append(file_record(Path(budget_path), "required_evidence"))
        return retention, commitment
    if workflow == "interface-comsol":
        analyzing = _option(arguments, "-ParentManifestPath") is not None
        retention = dict(policy_version=1, **{"class": "compact" if analyzing else "solver_review"},
            reason=None if analyzing else "Retain completed native solution and GUI observations for review and zero-Compute analysis recovery.")
        commitment.append(file_record(Path(_option(arguments, "-LimitsPath") or ""), "required_evidence"))
        return retention, commitment
    action = {"interface-simion": "rf_interface_simion", "mass-filter-simion": "rf_mass_filter_simion",
              "mass-filter-comsol": "rf_mass_filter_comsol", "convergence-comparison": "rf_same_solver_convergence",
              "response-comparison": "rf_mass_response_comparison",
              "cross-solver": "rf_cross_solver_analysis", "campaign-analysis": "rf_campaign_analysis"}[workflow]
    stage, record = _stage_policy(context, action)
    commitment.append(record)
    return stage["artifact_retention"], commitment


def _finite_arguments(arguments: Sequence[str], solver: str,
                      python_executable: Path | None = None) -> list[str]:
    resolved = _option(arguments, "-ResolvedRuntimeProfilePath")
    if resolved is None or _option(arguments, "-ProjectId") is not None:
        return list(arguments)
    runtime = _json(Path(resolved))
    numerics = runtime["solver_numerics"][solver]["values"]
    projected = []
    discarded = {"-pythonexe", "-artifactrootpath", "-resultpath", "-campaignpath", "-experimentid"}
    iterator = iter(range(len(arguments)))
    skip = False
    for index in iterator:
        if skip:
            skip = False
            continue
        value = arguments[index]
        if value.lower() in discarded:
            skip = True
            continue
        projected.append(value)
    for name, value in {
        "ProjectId": runtime["project_id"], "RuntimeProfileId": runtime["runtime_profile_id"],
        "DesignProfileId": runtime["design_profile_id"],
        "EngineeringBudgetPath": runtime["engineering_budget"]["path"],
        "RfStepsPerPeriod": numerics["trajectory"]["rf_steps_per_period"],
        "MaximumTimeUs": numerics["trajectory"]["maximum_global_time_us"],
        "StopStage": runtime["stop_stage"],
    }.items():
        if _option(projected, f"-{name}") is None:
            projected.extend([f"-{name}", str(value)])
    particle = runtime["particle_source"]
    if "release_spec" not in particle and _option(projected, "-ParticleSourcePath") is None:
        projected.extend(["-ParticleSourcePath", particle["path"]])
    retention_class = runtime.get("retention_class")
    if retention_class and _option(projected, "-RetentionClass") is None:
        projected.extend(["-RetentionClass", str(retention_class)])
    if retention_class and retention_class != "compact" and _option(projected, "-RetentionReason") is None:
        campaign = runtime.get("campaign", {})
        if campaign:
            reason = (f"Declared campaign retention ({retention_class}): {campaign['campaign_id']} / "
                      f"{campaign['experiment_id']}. {runtime['engineering_budget']['inline_contract']['claim_limit']}")
        else:
            reason = "Producer-owned fractional field/IOB and complete batch evidence retained for explicit stage reuse."
        projected.extend(["-RetentionReason", reason])
    if solver == "comsol":
        mesh = numerics["mesh"]
        if _option(projected, "-MeshAutoLevel") is None:
            projected.extend(["-MeshAutoLevel", str(mesh["global_auto_level"])])
        if mesh.get("minimum_element_size_mm") is not None and _option(projected, "-MinimumElementSizeMm") is None:
            projected.extend(["-MinimumElementSizeMm", str(mesh["minimum_element_size_mm"])])
        if mesh.get("working_region_maximum_element_size_mm") is not None and _option(projected, "-WorkingRegionMaximumElementSizeMm") is None:
            projected.extend(["-WorkingRegionMaximumElementSizeMm",
                              str(mesh["working_region_maximum_element_size_mm"])])
    else:
        if runtime["stop_stage"] != "transport":
            raise ValueError("RF stationary field_solve uses rf-stationary, not the native transport worker")
        cell = numerics["cell_mm_xyz"]
        for axis in "xyz":
            if _option(projected, f"-CellMm{axis.upper()}") is None:
                projected.extend([f"-CellMm{axis.upper()}", str(cell[axis])])
        if _option(projected, "-TrajectoryQuality") is None:
            projected.extend(["-TrajectoryQuality", str(numerics["trajectory_quality"])])
        case_set = runtime.get("case_set")
        if case_set and _option(projected, "-CaseSet") is None:
            projected.extend(["-CaseSet", str(case_set)])
    if python_executable is not None and _option(projected, "-PythonExe") is None:
        projected.extend(["-PythonExe", str(python_executable)])
    return projected


def _worker_paths(arguments: Sequence[str]) -> list[Path]:
    paths = []
    for option in _FILE_OPTIONS:
        value = _option(arguments, option)
        if not value:
            continue
        path = Path(value).absolute()
        if option in {"-ContinuationPredecessorManifestPath", "-NativeFieldRunPath"} and path.is_dir():
            path = path / "run_manifest.json"
        paths.append(path)
    return paths


def _store_manifest(store: ArtifactStore, run_id: str | None) -> Path | None:
    if not run_id:
        return None
    with store._db() as db:
        table = db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_run_ids'").fetchone()
        row = (db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (run_id,)).fetchone()
               if table else None)
    if row is None:
        return None
    return store.asset_status(row[0])["path"] / "runs" / run_id / "run_manifest.json"


def _claim_store_sources(store: ArtifactStore, paths: Sequence[Path], stack: ExitStack) -> None:
    scope = current_managed_native_store()
    for path in paths:
        resolved = path.resolve()
        if not resolved.is_relative_to(store.root / "assets" / "native_stage"):
            continue
        if resolved.name != "run_manifest.json":
            continue
        parts = resolved.relative_to(store.root).parts
        if len(parts) < 6:
            raise ValueError("RF Store source identity differs")
        asset_id = parts[3]
        claimed = stack.enter_context(store.claim_verified(asset_id))
        if not resolved.is_relative_to(claimed):
            raise ValueError("RF Store source claim differs")
        if scope is not None:
            scope["required_source_assets"].add(asset_id)


def _declare_current_files(session: RunSession) -> None:
    for path in session.artifact_run_dir.rglob("*"):
        if path.is_file() and not path.is_symlink() and str(path.resolve()) not in session.file_roles:
            session.declare_file(path, classify_file(path))


def _restore_owner_bindings(session: RunSession, original: Mapping[str, Any], request: Path) -> None:
    current = _json(session.run_config)
    for name in ("run_id", "project", "mode"):
        if current.get(name) != original[name]:
            raise ValueError(f"RF worker changed its managed {name}")
    for name in ("artifact_retention", "paths"):
        if name in current and current[name] != original.get(name):
            raise ValueError(f"RF worker changed its managed {name}")
        current[name] = original.get(name)
    inputs = current.setdefault("inputs", {})
    expected = {"execution_request": str(session.execution_request), "store_worker_request": str(request)}
    for name, path in expected.items():
        if name in inputs and Path(inputs[name]).resolve() != Path(path).resolve():
            raise ValueError(f"RF worker changed managed input {name}")
        inputs[name] = path
    write_json_atomic(session.run_config, current)


def _read_worker_completion(session: RunSession, receipt: Path, run_id: str) -> dict[str, Any]:
    document = _json(receipt)
    required = {"schema_version", "role", "run_id", "status", "summary", "output_paths",
                "required_output_paths", "writer_completion", "writers_stopped", "exception"}
    if (set(document) != required or document["schema_version"] != 1
            or document["role"] != "rf_store_worker_completion" or document["run_id"] != run_id
            or document["status"] not in {"success", "failed", "interrupted"} or document["writers_stopped"] is not True
            or not isinstance(document["summary"], dict)):
        raise ValueError("RF Store worker completion differs")
    writer = document["writer_completion"]
    operations = writer.get("operations", [])
    validate_writer_completion(writers_stopped=True,
        expected_operation_ids=tuple(row.get("operation_id") for row in operations),
        operations=operations, resource_releases=writer.get("resource_releases", []), powershell_owner=True)
    if document["status"] == "success" and document["exception"] is not None:
        raise ValueError("Successful RF worker cannot retain an exception")
    return document


def _validate_source_completions(paths: Sequence[Path]) -> None:
    for manifest in paths:
        if manifest.name != "run_manifest.json":
            continue
        completion_path = manifest.parent / "results/execution_completion.json"
        if not completion_path.is_file():
            continue
        completion = _json(completion_path)
        writer = completion.get("writer_completion", {})
        operations = writer.get("operations", [])
        validate_writer_completion(writers_stopped=True,
            expected_operation_ids=tuple(row.get("operation_id") for row in operations),
            operations=operations, resource_releases=writer.get("resource_releases", []), powershell_owner=True)


def _execute_worker(session: RunSession, *, script: Path, arguments: Sequence[str], run_id: str,
                    input_paths: Sequence[Path]) -> dict[str, Any]:
    package = dict(artifact_run_dir=str(session.artifact_run_dir), run_dir=str(session.run_dir),
        run_directory=str(session.run_dir), input_dir=str(session.input_dir), result_dir=str(session.result_dir),
        log_dir=str(session.log_dir), run_config=str(session.run_config),
        summary=str(session.artifact_run_dir / "summary.json"), result_path=str(session.result_path),
        request_path=str(session.execution_request), execution_request=str(session.execution_request),
        path_context=dict(source_root=str(script.resolve().parents[2].parent), workspace=str(session.context.workspace),
            python_executable=str(session.context.python_executable),
            artifact_root=str(session.artifact_root), execution_root=str(session.context.execution_root),
            host_resource_state_path=str(session.context.host_state_path)))
    request = session.declare_file(session.input_dir / "store_worker_request.json", "required_evidence")
    document = dict(schema_version=1, role="rf_store_worker_request", run_id=run_id,
        project=session.project, mode=session.mode, result_path=str(session.result_path), package=package)
    write_json_atomic(request, document)
    request_record = file_record(request, "required_evidence")
    session.add_input("store_worker_request", request_record)
    original_config = _json(session.run_config)
    receipt = session.declare_file(session.result_dir / "store_worker_completion.json", "required_evidence")
    paths = [Path(__file__).resolve(), script.resolve(), request, *input_paths]
    records = [file_record(path, "required_evidence") for path in dict.fromkeys(paths) if path.is_file()]
    _validate_source_completions(input_paths)
    failure = None
    try:
        with ExitStack() as sources:
            _claim_store_sources(current_managed_native_store()["store"], input_paths, sources)
            for record in records:
                sources.enter_context(guarded_file_identity(Path(record["path"]),
                    expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
            with tempfile.TemporaryDirectory(prefix="rf-store-worker-") as directory:
                completed_process, _ = run_observed_process([str(session.context.powershell_executable),
                    "-NoProfile", "-NonInteractive", "-File", str(script), *arguments,
                    "-StoreWorkerRequest", str(request)], cwd=session.run_dir,
                    stdout=Path(directory) / "stdout.log", stderr=Path(directory) / "stderr.log",
                    environment_overrides=session.environment)
                stdout = (Path(directory) / "stdout.log").read_text(encoding="utf-8", errors="replace")
                stderr = (Path(directory) / "stderr.log").read_text(encoding="utf-8", errors="replace")
            if stdout:
                sys.stdout.write(stdout)
            if stderr:
                sys.stderr.write(stderr)
            if completed_process.returncode:
                raise RuntimeError(f"RF worker failed with exit {completed_process.returncode}")
    except RuntimeError as error:
        failure = error
    try:
        _restore_owner_bindings(session, original_config, request)
        _declare_current_files(session)
        completed = _read_worker_completion(session, receipt, run_id)
        if failure is not None and completed["status"] == "success":
            raise ValueError("RF worker failed after reporting success")
    except BaseException:
        if failure is None:
            raise
        completed = None
    if completed is None:
        if failure is None:
            raise ValueError("RF worker returned without its terminal completion")
        _declare_current_files(session)
        failure.failure_output_paths = [path for path in session.artifact_run_dir.rglob("*")
                                        if path.is_file() and not path.is_symlink()]
        raise failure
    outputs = [session.canonical_path(path) for path in completed["output_paths"]]
    required = [session.canonical_path(path) for path in completed["required_output_paths"]]
    return dict(status=completed["status"], summary=completed["summary"],
        output_paths=[*outputs, receipt], required_output_paths=[*required, receipt],
        retention_preserve_paths=[], manifest_extra_fields={})


def run_workflow(workflow: str, arguments: Sequence[str], *, context: ExecutionContext,
                 artifact_store: ArtifactStore, script_path: Path | None = None) -> dict[str, Any]:
    """Run one existing RF science worker under the sole managed Store owner."""
    if workflow not in _WORKFLOWS:
        raise ValueError("Unknown RF Store workflow")
    selected = _WORKFLOWS[workflow]
    if workflow in {"finite-simion", "interface-simion", "mass-filter-simion"} and \
            _option(arguments, "-HistoricalWorkspaceRoot") is None:
        raise ValueError("RF SIMION template resolution requires explicit -HistoricalWorkspaceRoot")
    if workflow.startswith("interface-") or workflow in {"cross-solver", "response-comparison"}:
        if _option(arguments, "-WorkspaceRoot") is None:
            arguments = [*arguments, "-WorkspaceRoot", str(context.workspace)]
        if _option(arguments, "-ArtifactRootPath") is None:
            arguments = [*arguments, "-ArtifactRootPath", str(artifact_store.root)]
    if workflow.startswith("finite-"):
        arguments = _finite_arguments(arguments, workflow.rsplit("-", 1)[1], context.python_executable)
    run_id = _required_run_id(workflow, arguments)
    limits = ((_limits_from_budget(arguments, workflow.rsplit("-", 1)[1])
               if _option(arguments, "-ParentManifestPath") is not None else
               _limits_from_runtime(arguments, workflow.rsplit("-", 1)[1])[0])
              if workflow.startswith("finite-") else
              _limits_from_interface(arguments) if workflow == "interface-comsol" else
              _stage_policy(context, {"interface-simion": "rf_interface_simion",
                  "mass-filter-simion": "rf_mass_filter_simion", "mass-filter-comsol": "rf_mass_filter_comsol",
                  "convergence-comparison": "rf_same_solver_convergence", "response-comparison": "rf_mass_response_comparison",
                  "cross-solver": "rf_cross_solver_analysis",
                  "campaign-analysis": "rf_campaign_analysis"}[workflow])[0]["limits"])
    if workflow.startswith("finite-") and _option(arguments, "-ParentManifestPath") is None:
        _validate_finite_budget(arguments, workflow.rsplit("-", 1)[1], run_id)
    retention, commitments = _retention(workflow, arguments, context)
    paths = _worker_paths(arguments)
    for option, manifest_option in {
        "-ComsolRunId": "-ComsolManifestPath", "-SimionRunId": "-SimionManifestPath",
        "-ReferenceComsolRunId": "-ReferenceComsolManifestPath", "-BaselineRunId": "-BaselineManifestPath",
        "-RefinedRunId": "-RefinedManifestPath", "-L1RunId": "-L1ManifestPath",
    }.items():
        stored = _store_manifest(artifact_store, _option(arguments, option))
        if stored is not None:
            paths.append(stored)
            if workflow in {"cross-solver", "convergence-comparison", "response-comparison"}:
                arguments = [*arguments, manifest_option, str(stored)]
    if workflow == "campaign-analysis":
        plan = _json(Path(_option(arguments, "-PlanPath") or ""))
        paths.extend(Path(source["run_manifest_path"]) for source in plan.get("sources", []))
    script = script_path
    if script is None:
        from importlib.resources import files
        script = Path(str(files("msplatform").joinpath("workflows/resources", selected["script"])))
    script = script.resolve()
    if not script.is_file():
        raise FileNotFoundError(script)
    operation = ("analysis" if workflow in {"cross-solver", "campaign-analysis", "convergence-comparison", "response-comparison"} or
                 "-analyzeonly" in {value.lower() for value in arguments} else "native_workflow")
    role, stage = ("GATE", "postprocess") if operation == "analysis" else (selected["role"], selected["stage"])
    mode = selected["mode"]
    if workflow == "interface-comsol" and operation == "analysis":
        mode = "transport_interface_postprocess"
    elif workflow == "cross-solver":
        mode = (_option(arguments, "-Mode") or "") + "_cross_solver_comparison"
    elif workflow == "campaign-analysis":
        mode = _json(Path(_option(arguments, "-PlanPath") or ""))["mode"]
    parent_manifest = _option(arguments, "-ParentManifestPath")
    stopped_receipt = _option(arguments, "-StoppedReceiptPath")
    with ExitStack() as source_guards:
        if (parent_manifest and stopped_receipt and not Path(parent_manifest).resolve().is_relative_to(
                artifact_store.root / "assets" / "native_stage")):
            source_guards.enter_context(guard_historical_run(
                file_record(Path(parent_manifest), "required_evidence"),
                expected_project="rf_multipole_ion_optics", expected_mode=selected["mode"],
                stopped_receipt_record=file_record(Path(stopped_receipt), "required_evidence")))
        return run_managed_stage(context, artifact_store=artifact_store,
        descriptor=dict(project="rf_multipole_ion_optics", mode=mode, software=selected["software"]),
        run_id=run_id, payload=dict(workflow=workflow, arguments=list(arguments)),
        committed_new_bytes=limits["transient_run_directory_bytes"], commitment_inputs=commitments,
        retention=retention, expected_operation_ids=(), operation_dependencies={},
        action=partial(_execute_worker, script=script, arguments=arguments, run_id=run_id, input_paths=paths),
        action_record=file_record(Path(__file__).resolve(), "required_evidence"),
        expected_relative_paths=("inputs/store_worker_request.json", "results/store_worker_completion.json"),
        use_short_execution_path=True, completion_api=no_particle_batch_completion_api)


def resume(run_id: str, asset_id: str, *, context: ExecutionContext, artifact_store: ArtifactStore) -> dict[str, Any]:
    """Recover only a stopped RF Store stage, never its scientific worker."""
    validate_run_id(run_id)
    root = artifact_store.asset_status(asset_id)["path"] / "runs" / run_id
    if not root.is_dir():
        raise ValueError("RF Store recovery run identity differs")
    replayed = recover_managed_native_store_stage(artifact_store, asset_id, context=context)
    state = artifact_store.asset_status(asset_id)["state"]
    if state == "ready":
        with artifact_store.claim_verified(asset_id):
            if not (root / "run_manifest.json").is_file():
                raise ValueError("ready RF Store stage lacks its manifest")
    return dict(status=state, run_directory=str(root), replayed=replayed)


def _run_campaign(arguments: Sequence[str], *, context: ExecutionContext,
                  artifact_store: ArtifactStore) -> dict[str, Any]:
    from importlib.resources import files
    script = Path(str(files("msplatform").joinpath(
        "workflows/resources/run_simion_transport_campaign.ps1"))).resolve()
    request = dict(schema_version=1, role="rf_store_campaign_request",
        source_root=str(script.parents[2].parent), workspace=str(context.workspace),
        execution_environment=context.environment["source"]["path"],
        environment_profile=context.environment["profile"], artifact_root=str(artifact_store.root))
    projected = list(arguments)
    if _option(projected, "-RepoRoot") is None:
        projected.extend(["-RepoRoot", request["source_root"]])
    if _option(projected, "-WorkspaceRoot") is None:
        projected.extend(["-WorkspaceRoot", str(context.workspace)])
    if _option(projected, "-PythonExe") is None:
        projected.extend(["-PythonExe", str(context.python_executable)])
    with tempfile.TemporaryDirectory(prefix="rf-store-campaign-") as directory:
        path = Path(directory) / "request.json"
        write_json_atomic(path, request)
        completed, _ = run_observed_process([str(context.powershell_executable), "-NoProfile", "-NonInteractive",
            "-File", str(script), *projected, "-StoreWorkerRequest", str(path)],
            cwd=Path(request["source_root"]), stdout=Path(directory) / "stdout.log",
            stderr=Path(directory) / "stderr.log")
        stdout = (Path(directory) / "stdout.log").read_text(encoding="utf-8", errors="replace")
        stderr = (Path(directory) / "stderr.log").read_text(encoding="utf-8", errors="replace")
    if stdout:
        sys.stdout.write(stdout)
    if stderr:
        sys.stderr.write(stderr)
    if completed.returncode:
        raise RuntimeError(f"RF campaign stopped with exit {completed.returncode}")
    return dict(status="success", workflow="campaign")


def _parse(argv: Sequence[str]) -> tuple[argparse.Namespace, list[str]]:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workflow", choices=[*_WORKFLOWS, "campaign", "resume"])
    parser.add_argument("--workspace", type=Path)
    parser.add_argument("--execution-environment", type=Path)
    parser.add_argument("--environment-profile")
    parser.add_argument("--artifact-root", type=Path)
    parser.add_argument("--asset-id")
    return parser.parse_known_args(argv)


def main(argv: Sequence[str] | None = None) -> int:
    args, worker = _parse(sys.argv[1:] if argv is None else argv)
    if any(value in _DEPLOYMENT_OPTIONS for value in worker):
        raise ValueError("RF deployment options must be separated from scientific worker arguments")
    if args.workflow == "resume":
        run_id = _option(worker, "-RunId") or _option(worker, "--run-id")
        if not run_id or not args.asset_id or any(value.lower() == "--analyze-only" for value in worker):
            raise ValueError("RF Store resume requires --asset-id and the original -RunId")
    elif _option(worker, "-RunId") is None and args.workflow != "campaign":
        worker = [*worker, "-RunId", _required_run_id(args.workflow, worker)]
    if args.workspace is None or args.execution_environment is None or not args.environment_profile or args.artifact_root is None:
        raise ValueError("RF Store execution requires workspace, environment, profile and artifact root")
    context = load_environment(args.execution_environment, workspace=args.workspace, profile=args.environment_profile)
    if Path(sys.executable).resolve() != context.python_executable.resolve():
        raise ValueError("RF Store execution must run under its selected Python")
    store = ArtifactStore(args.artifact_root)
    result = (resume(run_id, args.asset_id, context=context, artifact_store=store)
              if args.workflow == "resume" else
              _run_campaign(worker, context=context, artifact_store=store)
              if args.workflow == "campaign" else
              run_workflow(args.workflow, worker, context=context, artifact_store=store))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2, default=str))
    return 0 if result["status"] in {"success", "ready"} else 1


if __name__ == "__main__":
    raise SystemExit(main())
