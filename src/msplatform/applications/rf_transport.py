"""Execute explicit RF finite, interface and mass-filter requests through one Store stage."""
from __future__ import annotations
from contextlib import ExitStack
import json
import sys
from functools import partial
from pathlib import Path
from typing import Any, Mapping, Sequence
from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.contracts.native_process_receipt import validate_writer_completion
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import current_managed_native_store, run_managed_stage, validate_recorded_writer_completions
from msplatform.execution.process_observation import run_observed_process
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.retention import classify_file
from msplatform.execution.run_session import RunSession
from msplatform.execution.native_source_guard import guard_native_source, guard_store_manifests
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path, validate_file_record, verify_record
from msplatform.results.simion_layout_registration import read_layout_registration
from msplatform.storage import ArtifactStore
from msplatform.inputs import rf_transport as request_contract

_RF_WORKER_SUPPORT = 'execution/resources/rf_store_worker.ps1'

_NATIVE_WORKERS = {
    'finite-comsol': {'script': 'applications/resources/run_finite_3d_transport.ps1',
        'dependencies': (_RF_WORKER_SUPPORT,),
        'mode': 'resolved_design_transport', 'role': 'COMSOL', 'stage': 'solver',
        'configuration_role': 'multipole_resolved_comsol_run_config',
        'software': ['COMSOL 6.4', 'MATLAB R2025b', 'Python 3.11']},
    'finite-simion': {'script': 'applications/resources/run_simion_finite_3d_transport.ps1',
        'dependencies': (_RF_WORKER_SUPPORT, 'applications/resources/rf_simion_run_inputs.ps1',
            'adapters/simion/resources/simion_field_checkpoint_support.ps1'),
        'mode': 'resolved_design_transport', 'role': 'SIMION', 'stage': 'prepare',
        'configuration_role': 'multipole_resolved_simion_run_config',
        'software': ['SIMION 2020', 'Python 3.11']},
    'interface-comsol': {'script': 'applications/resources/rf_interface_comsol_stage.ps1',
        'dependencies': ('adapters/comsol/launcher/rf_interface_task.ps1', 'applications/resources/rf_comsol_numerics.ps1'),
        'mode': 'transport_interface_readiness', 'role': 'COMSOL', 'stage': 'solver',
        'configuration_role': 'rf_quadrupole_comsol_run_config',
        'software': ['COMSOL 6.4', 'MATLAB R2025b', 'Python 3.11']},
    'interface-simion': {'script': 'applications/resources/rf_interface_simion_stage.ps1',
        'dependencies': ('applications/resources/rf_simion_run_inputs.ps1', 'adapters/simion/resources/rf_run_config.ps1',
            'applications/resources/rf_simion_continuation_support.ps1',
            'adapters/simion/resources/simion_field_checkpoint_support.ps1'),
        'mode': 'transport_interface_readiness', 'role': 'SIMION', 'stage': 'prepare',
        'software': ['SIMION 2020', 'Python 3.11'],
        'configuration_role': 'rf_quadrupole_simion_run_config'},
    'mass-filter-simion': {'script': 'applications/resources/rf_mass_filter_simion_stage.ps1',
        'dependencies': ('applications/resources/rf_simion_run_inputs.ps1', 'adapters/simion/resources/rf_run_config.ps1',
            'applications/resources/rf_simion_continuation_support.ps1',
            'adapters/simion/resources/simion_execution.ps1',
            'adapters/simion/resources/simion_field_checkpoint_support.ps1'),
        'mode': 'mass_filter_reference', 'role': 'SIMION', 'stage': 'prepare',
        'software': ['SIMION 2020', 'Python 3.11'],
        'configuration_role': 'rf_quadrupole_simion_mass_filter_run_config'},
    'mass-filter-comsol': {'script': 'applications/resources/rf_mass_filter_comsol_stage.ps1',
        'dependencies': ('applications/resources/rf_comsol_numerics.ps1', 'adapters/comsol/launcher/rf_mass_filter_scan.ps1',
            _RF_WORKER_SUPPORT,
            'adapters/comsol/launcher/run_comsol_r2025b.ps1','execution/resources/windows_job_support.ps1',
            'execution/windows_job.py','execution/resources/rf_job_owner.ps1'),
        'mode': 'mass_filter_reference', 'role': 'COMSOL', 'stage': 'solver',
        'configuration_role': 'rf_quadrupole_comsol_mass_filter_run_config',
        'software': ['COMSOL 6.4', 'MATLAB R2025b', 'Python 3.11']},
}

def _matched_source_records(arguments: Mapping[str, _NativeOption], runtime: dict) -> list[dict[str, Any]]:
    particle = runtime["particle_source"]
    binding = particle.get("matched_source")
    if binding is None:
        if "particle_source_derivation" in runtime or "particle_source_phase_derivation" in runtime:
            raise ValueError("finite RF requires a bound matched source profile with its frozen proof")
        return []
    if ("release_spec" in particle or "volume_snapshot_receipt" in particle
            or arguments.get("SourceFamilyPath") is not None):
        raise ValueError("finite RF requires one source authority for the frozen matched source")
    roles = ["source", "proof", "baseline_source"]
    if "n1000_reference" in binding:
        roles.append("n1000_reference")
    records = [validate_file_record(binding[role], f"matched RF {role}") for role in roles]
    selected = arguments.get("ParticleSourcePath")
    source = record_path(records[0]).resolve(strict=True)
    if (selected is None or Path(selected).resolve(strict=True) != source
            or Path(particle["path"]).resolve(strict=True) != source
            or particle["sha256"].casefold() != records[0]["sha256"].casefold()):
        raise ValueError("selected RF particle source differs from the frozen matched-source authority")
    return records


def _limits_from_runtime(runtime: dict, solver: str) -> dict[str, Any]:
    try:
        budget = runtime["engineering_budget"]["inline_contract"]
        source = budget["pilot_authorization"]["limits"]
        return dict(source, wall_clock_seconds=source["wall_clock_seconds_by_solver"][solver])
    except (KeyError, TypeError) as error:
        raise ValueError("RF runtime does not contain its resolved engineering budget") from error


def _validate_finite_budget(arguments: Mapping[str, _NativeOption], solver: str, run_id: str, runtime: dict) -> dict[str, Any]:
    from msplatform.applications.rf_resource_budget import validate_pilot_budget

    if runtime.get("role") != "multipole_resolved_runtime_profile" or runtime.get("schema_version") != 1:
        raise ValueError("finite RF requires the current resolved runtime profile")
    if "campaign" in runtime:
        raise ValueError("finite RF requires explicit current design, source, numerical and budget input")
    if solver == "comsol" and ("case_set" in runtime or arguments.get("CaseSet") is not None):
        raise ValueError("RF case sets are supported only by SIMION")
    applied = runtime["design_profile_resolution"].get("applied_design_variables", {}).get("applied_values", {})
    if solver == "comsol" and set(applied) - {"vacuum_z_min"}:
        raise ValueError("COMSOL finite transport supports only the vacuum_z_min applied variable")
    particle = runtime["particle_source"]
    source = arguments.get("ParticleSourcePath") or particle.get("path")
    retention = (arguments.get("RetentionClass") or runtime.get("retention_class")
                 or ("compact" if solver == "comsol" else "solver_review"))
    validate_pilot_budget(
        repo_root=Path(__file__).resolve().parents[2],
        budget_path=Path(runtime["engineering_budget"]["path"]),
        project_id=runtime["project_id"], solver=solver,
        runtime_profile_id=runtime["runtime_profile_id"],
        design_profile_id=runtime["design_profile_id"],
        particle_source_path=Path(source) if source else None,
        retention_class=retention, run_id=run_id,
        resolved_runtime=runtime,
    )
    return runtime


def _stage_policy(context: ExecutionContext, action: str) -> tuple[dict[str, Any], dict[str, Any]]:
    from msplatform.execution.stage_policy import read_stage_policy
    return read_stage_policy(context, action)


def _retention(workflow: str, arguments: Mapping[str, _NativeOption], *,
               runtime: dict | None = None, stage_policy: tuple[dict, dict] | None = None
               ) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    commitment = [file_record(Path(__file__).resolve(), "required_evidence")]
    if runtime is not None:
        solver = workflow.rsplit("-", 1)[1]
        class_id = arguments.get("RetentionClass") or runtime.get("retention_class")
        if class_id is None:
            class_id = "compact" if solver == "comsol" else "solver_review"
        reason = arguments.get("RetentionReason")
        if reason is None and class_id != "compact":
            reason = "Producer-owned fractional field/IOB and complete batch evidence retained for explicit stage reuse."
        retention = dict(policy_version=1, **{"class": class_id}, reason=reason)
        commitment.append(file_record(Path(arguments["ResolvedRuntimeProfilePath"]), "required_evidence"))
        budget_path = runtime["engineering_budget"].get("path")
        if budget_path:
            commitment.append(file_record(Path(budget_path), "required_evidence"))
        return retention, commitment
    if workflow == "interface-comsol":
        retention = dict(policy_version=1, **{"class": "solver_review"},
            reason="Retain completed native solution and GUI observations for review and zero-Compute analysis recovery.")
        commitment.append(file_record(Path(arguments.get("LimitsPath") or ""), "required_evidence"))
        return retention, commitment
    assert stage_policy is not None
    stage, record = stage_policy
    commitment.append(record)
    return stage["artifact_retention"], commitment


def _finite_arguments(arguments: Mapping[str, _NativeOption], solver: str, runtime: dict,
                      python_executable: Path | None = None) -> dict[str, _NativeOption]:
    numerics = runtime["solver_numerics"][solver]["values"]
    projected = {name: value for name, value in arguments.items()
                 if value is not None and name not in {"PythonExe", "ArtifactRootPath", "ResultPath"}}
    for name, value in {
        "ProjectId": runtime["project_id"], "RuntimeProfileId": runtime["runtime_profile_id"],
        "DesignProfileId": runtime["design_profile_id"],
        "EngineeringBudgetPath": runtime["engineering_budget"]["path"],
        "RfStepsPerPeriod": numerics["trajectory"]["rf_steps_per_period"],
        "MaximumTimeUs": numerics["trajectory"]["maximum_global_time_us"],
        "StopStage": runtime["stop_stage"],
    }.items():
        projected.setdefault(name, value)
    particle = runtime["particle_source"]
    if "release_spec" not in particle and "ParticleSourcePath" not in projected:
        projected["ParticleSourcePath"] = particle["path"]
    retention_class = runtime.get("retention_class")
    if retention_class:
        projected.setdefault("RetentionClass", retention_class)
        if retention_class != "compact":
            projected.setdefault("RetentionReason",
                "Producer-owned fractional field/IOB and complete batch evidence retained for explicit stage reuse.")
    if solver == "comsol":
        mesh = numerics["mesh"]
        projected.setdefault("MeshAutoLevel", mesh["global_auto_level"])
        for option, name in (("MinimumElementSizeMm", "minimum_element_size_mm"),
                ("WorkingRegionMaximumElementSizeMm", "working_region_maximum_element_size_mm")):
            if mesh.get(name) is not None:
                projected.setdefault(option, mesh[name])
    else:
        if runtime["stop_stage"] != "transport":
            raise ValueError("RF stationary field_solve uses rf-stationary, not the native transport worker")
        cell = numerics["cell_mm_xyz"]
        for axis in "xyz":
            projected.setdefault(f"CellMm{axis.upper()}", cell[axis])
        projected.setdefault("TrajectoryQuality", numerics["trajectory_quality"])
        case_set = runtime.get("case_set")
        if case_set:
            projected.setdefault("CaseSet", case_set)
    if python_executable is not None:
        projected["PythonExe"] = python_executable
    return projected


def _run_native(workflow: str, arguments: Mapping[str, _NativeOption], *, context: ExecutionContext,
                 artifact_store: ArtifactStore, script_path: Path | None = None,
                 caller_record: dict | None = None) -> dict[str, Any]:
    """Run one existing RF science worker under the sole managed Store owner."""
    if workflow not in _NATIVE_WORKERS:
        raise ValueError("Unknown RF Store workflow")
    if not isinstance(context, ExecutionContext) or not isinstance(artifact_store, ArtifactStore):
        raise TypeError("RF transport requires an explicit ExecutionContext and ArtifactStore")
    if workflow in {"interface-simion", "mass-filter-simion"}:
        numerical_contract = Path(arguments.get("SolverNumericsContractPath") or "")
        request_contract.validate_simion_numerical_defaults(_json(numerical_contract))
    selected = _NATIVE_WORKERS[workflow]
    solver = workflow.rsplit("-", 1)[1]
    if workflow.startswith("interface-"):
        arguments = dict(arguments, WorkspaceRoot=context.workspace,
                         ArtifactRootPath=artifact_store.root, PythonExe=context.python_executable)
    if workflow.startswith("mass-filter-") and arguments.get("PythonExe") is None:
        arguments = dict(arguments, PythonExe=context.python_executable)
    runtime = None
    if workflow.startswith("finite-"):
        resolved = arguments.get("ResolvedRuntimeProfilePath")
        if resolved is None:
            raise ValueError("Store finite transport requires its resolved runtime profile")
        runtime = _json(Path(resolved))
        arguments = _finite_arguments(arguments, solver, runtime, context.python_executable)
    run_id = arguments.get("RunId")
    if run_id is None:
        raise ValueError("RF execution requires its explicit run_id")
    validate_run_id(run_id)
    stage_policy = None
    if runtime is not None:
        limits = _limits_from_runtime(runtime, solver)
        _validate_finite_budget(arguments, solver, run_id, runtime)
    elif workflow == "interface-comsol":
        limits = _limits_from_interface(arguments)
    else:
        stage_policy = _stage_policy(context, {"interface-simion": "rf_interface_simion",
            "mass-filter-simion": "rf_mass_filter_simion", "mass-filter-comsol": "rf_mass_filter_comsol"}[workflow])
        limits = stage_policy[0]["limits"]
    retention, commitments = _retention(workflow, arguments, runtime=runtime, stage_policy=stage_policy)
    paths = _worker_paths(arguments)
    if runtime is not None:
        matched_source = _matched_source_records(arguments, runtime)
        commitments.extend(matched_source)
        paths.extend(record_path(record) for record in matched_source)
        if workflow == "finite-simion":
            numerics = runtime["solver_numerics"]["simion"]
            if "definition_record" in numerics:
                record = validate_file_record(numerics["definition_record"], "SIMION numerical profile registry")
                path = record_path(record).resolve(strict=True)
                if (path != Path(runtime["solver_numerics_registry_paths"]["simion"]).resolve(strict=True)
                        or record["sha256"].casefold() != numerics["registry_sha256"].casefold()):
                    raise ValueError("SIMION numerical registry differs from its resolved profile")
                commitments.append(record)
                paths.append(path)
    paths.append(Path(__file__).resolve())
    contract_record = file_record(Path(request_contract.__file__).resolve(), "required_evidence")
    commitments.append(contract_record)
    paths.append(Path(contract_record["path"]))
    if caller_record is not None:
        commitments.append(caller_record)
        paths.append(Path(caller_record["path"]))
    script = script_path
    if script is None:
        from importlib.resources import files
        package = files("msplatform")
        script = Path(str(package.joinpath(selected["script"])))
        for dependency in dict.fromkeys((*selected.get('dependencies', ()), _RF_WORKER_SUPPORT)):
            source = Path(str(package.joinpath(dependency))).resolve(strict=True)
            commitments.append(file_record(source, "required_evidence"))
            paths.append(source)
    script = script.resolve()
    if not script.is_file():
        raise FileNotFoundError(script)
    mode = selected["mode"]
    with ExitStack() as source_guards:
        replay_sources = []
        for option in ("-ContinuationPredecessorManifestPath", "-NativeFieldRunPath"):
            value = arguments.get(option.removeprefix("-"))
            if value is not None:
                path = Path(value).resolve(strict=True)
                manifest = path/"run_manifest.json" if path.is_dir() else path
                if manifest.name != "run_manifest.json" or not manifest.is_relative_to(artifact_store.root/"assets/native_stage"):
                    raise ValueError("RF native replay requires an explicit current same-Store source manifest")
                if option == "-ContinuationPredecessorManifestPath":
                    previous = _json(manifest)
                    if (previous.get("project") != "rf_multipole_ion_optics"
                            or previous.get("mode") != selected["mode"]
                            or previous.get("status") not in {"success", "failed", "interrupted"}):
                        raise ValueError("RF continuation must bind the same current scientific capability")
                replay_sources.append(file_record(manifest, "required_evidence"))
        if replay_sources:
            source_guards.enter_context(guard_store_manifests(artifact_store, replay_sources))
        if workflow.endswith("simion"):
            reference_path = Path(arguments.get("LayoutTemplateReferencePath") or "").resolve(strict=True)
            source_guards.enter_context(guarded_file_identity(reference_path))
            reference = _json(reference_path)
            if set(reference) != {"manifest", "product_id"}:
                raise ValueError("RF SIMION requires an explicit current layout artifact reference")
            manifest = record_path(reference["manifest"])
            if not manifest.is_relative_to(artifact_store.root/"assets/native_stage"):
                raise ValueError("RF SIMION layout must belong to the same current ArtifactStore")
            source = source_guards.enter_context(guard_native_source(reference, expected_kind="simion_layout_template",
                expected_artifact_root=artifact_store.root, artifact_store=artifact_store))
            read_layout_registration(source, expected_layout_kind="rf_multipole_single_pa")
            paths.append(manifest)
        recorded_arguments = {name: str(value) if isinstance(value, Path) else value
                              for name, value in arguments.items() if value is not None}
        payload = dict(capability=selected["mode"], solver=selected["role"].lower(), arguments=recorded_arguments)
        if workflow == "mass-filter-comsol":
            payload["native_execution_limits"] = limits
        return run_managed_stage(context, artifact_store=artifact_store,
        descriptor=dict(project="rf_multipole_ion_optics", mode=mode, software=selected["software"]),
        run_id=run_id, payload=payload,
        committed_new_bytes=limits["transient_run_directory_bytes"], commitment_inputs=commitments,
        retention=retention, expected_operation_ids=(), operation_dependencies={},
        action=partial(_execute_worker, script=script, arguments=arguments, run_id=run_id, input_paths=paths,
            use_job=workflow == 'mass-filter-comsol', configuration_role=selected.get('configuration_role')),
        action_record=file_record(Path(_execute_worker.__code__.co_filename).resolve(), "required_evidence"),
        expected_relative_paths=("inputs/store_worker_request.json", "results/store_worker_completion.json"),
        use_short_execution_path=True, completion_api=no_particle_batch_completion_api)





def _execution_arguments(request, *, run_id, simion_exe):
    validate_run_id(run_id)
    if simion_exe is not None and (request.solver != "simion" or not isinstance(simion_exe, Path)):
        raise ValueError("SIMION executable is a SIMION-only explicit Path")
    return {"RunId": run_id, "SimionExe": simion_exe,
            "LayoutTemplateReferencePath": request.layout_template_reference}


def execute_finite_transport(request, *, context, artifact_store, run_id: str,
                             simion_exe: Path | None = None, caller_record: dict | None = None) -> dict:
    if not isinstance(request, request_contract.FiniteRFTransportRequest):
        raise TypeError("expected FiniteRFTransportRequest")
    options = dict(_execution_arguments(request, run_id=run_id, simion_exe=simion_exe),
        ResolvedRuntimeProfilePath=request.resolved_runtime_profile, EvidenceContractPath=request.evidence_contract,
        ParticleSourcePath=request.particle_source, SourceFamilyPath=request.source_family,
        OperatingPointId=request.operating_point_id,
        ContinuationPredecessorManifestPath=request.continuation_predecessor,
        NativeFieldRunPath=request.native_field_manifest.parent if request.native_field_manifest is not None else None)
    return _run_native("finite-" + request.solver, options,
                       context=context, artifact_store=artifact_store, caller_record=caller_record)


def execute_interface_transport(request, *, context, artifact_store, run_id: str,
                                simion_exe: Path | None = None, caller_record: dict | None = None) -> dict:
    if not isinstance(request, request_contract.RFInterfaceTransportRequest):
        raise TypeError("expected RFInterfaceTransportRequest")
    options = dict(_execution_arguments(request, run_id=run_id, simion_exe=simion_exe),
        ScientificModePath=request.scientific_mode, InterfaceContractPath=request.interface_contract,
        ParticleTablePath=request.particle_table, ParticleBundleMetadataPath=request.particle_bundle_metadata,
        SourceFamilyPath=request.source_family, ParticleDistributionPath=request.particle_distribution,
        SolverNumericsContractPath=request.solver_numerics_contract, OperatingPoint=request.operating_point,
        OfficialSolverNumericsContractPath=request.official_solver_numerics_contract,
        SolverNumericsProfileId=request.solver_numerics_profile_id, LimitsPath=request.limits,
        NumericalExperimentId=request.numerical_experiment_id, RfStepsPerPeriod=request.rf_steps_per_period,
        TrajectoryQuality=request.trajectory_quality, ContinuationPredecessorManifestPath=request.continuation_predecessor,
        NativeFieldRunPath=request.native_field_manifest.parent if request.native_field_manifest is not None else None,
        ReleaseConstructionGate=request.release_construction_gate,
        Exploration=request.exploration)
    return _run_native("interface-" + request.solver, options,
                       context=context, artifact_store=artifact_store, caller_record=caller_record)


def execute_mass_filter(request, *, context, artifact_store, run_id: str,
                        simion_exe: Path | None = None, caller_record: dict | None = None) -> dict:
    if not isinstance(request, request_contract.RFMassFilterRequest):
        raise TypeError("expected RFMassFilterRequest")
    options = dict(_execution_arguments(request, run_id=run_id, simion_exe=simion_exe),
        SourceIonPath=request.source_ion, SolverNumericsContractPath=request.solver_numerics_contract,
        SolverNumericsProfileId=request.solver_numerics_profile_id,
        RfStepsPerPeriod=request.rf_steps_per_period, TrajectoryQuality=request.trajectory_quality,
        ContinuationPredecessorManifestPath=request.continuation_predecessor,
        NativeFieldRunPath=request.native_field_manifest.parent if request.native_field_manifest is not None else None,
        Exploration=request.exploration)
    return _run_native("mass-filter-" + request.solver, options,
                       context=context, artifact_store=artifact_store, caller_record=caller_record)


_FILE_OPTIONS = {
    "-ResolvedRuntimeProfilePath", "-EvidenceContractPath", "-ParticleSourcePath", "-SourceFamilyPath",
    "-ParticleTablePath", "-ParticleBundleMetadataPath", "-ParticleDistributionPath",
    "-SolverNumericsContractPath", "-InterfaceContractPath", "-ScientificModePath",
    "-LayoutTemplateReferencePath", "-SourceIonPath", "-LimitsPath", "-ParentManifestPath",
    "-StoppedReceiptPath", "-ContinuationPredecessorManifestPath", "-NativeFieldRunPath",
    "-BaselineManifestPath", "-RefinedManifestPath", "-ComsolManifestPath", "-SimionManifestPath", "-L1ManifestPath",
    "-EngineeringBudgetPath", "-OfficialSolverNumericsContractPath", "-PlanPath", "-PreflightPath",
}


def _json(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"RF worker record must be a JSON object: {path}")
    return value


_NativeOption = str | int | float | Path | bool | None


def _worker_paths(arguments: Mapping[str, _NativeOption]) -> list[Path]:
    paths = []
    for option in _FILE_OPTIONS:
        value = arguments.get(option.removeprefix("-"))
        if not value:
            continue
        path = Path(value).absolute()
        if option in {"-ContinuationPredecessorManifestPath", "-NativeFieldRunPath"} and path.is_dir():
            path = path / "run_manifest.json"
        paths.append(path)
    return paths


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
        asset_id = store.asset_id_at_path(Path(*parts[:4]))
        if asset_id is None:
            raise ValueError('RF source has no registered Store asset')
        claimed = stack.enter_context(store.claim_verified(asset_id))
        if not resolved.is_relative_to(claimed):
            raise ValueError("RF Store source claim differs")
        if scope is not None:
            scope["required_source_assets"].add(asset_id)


def _declare_current_files(session: RunSession) -> None:
    for path in session.artifact_run_dir.rglob("*"):
        if path.is_file() and not path.is_symlink() and str(path.resolve()) not in session.file_roles:
            session.declare_file(path, classify_file(path))


def _publish_worker_configuration(session: RunSession, original: dict[str, Any], receipt: dict[str, Any],
                                  path: Path, role: str) -> None:
    """Authenticate private scientific facts, then let the Store owner publish them."""
    if _json(session.run_config) != original:
        raise ValueError("RF worker changed the owner configuration")
    record = receipt.get("configuration_contribution")
    if record is None:
        if receipt["status"] == "success" or path.exists():
            raise ValueError("RF worker configuration contribution is not bound to its receipt")
        return
    record = validate_file_record(record, "RF worker configuration contribution")
    if Path(record["path"]) != path or path.is_symlink() or path.resolve(strict=True) != path:
        raise ValueError("RF worker configuration contribution path differs")
    with guarded_file_identity(path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]):
        science = _json(path)
    identity = {"run_id"}
    fields = {"role", "inputs", "parameters"}
    if role in {"rf_quadrupole_simion_mass_filter_run_config", "rf_quadrupole_simion_run_config"}:
        identity.update({"schema_version", "project", "mode", "artifact_retention"})
        fields.update({"frozen_python", "project_root", "provenance", "output_dir", "run_dir", "rf_steps_per_period",
            "trajectory_quality", "rf_peak_v", "dc_amplitude_v", "frequency_hz", "waveform",
            "parent_resolved_design_sha256", "particles", "execution_batch_count"})
        if role == "rf_quadrupole_simion_run_config":
            fields.update({"source_axial_offset_mm", "operating_point"})
    elif role == "rf_quadrupole_comsol_mass_filter_run_config":
        fields.update({"frozen_python", "compiled_solver_numerics", "solver_numerics_contract_id",
            "solver_numerics_contract_logical_sha256", "solver_numerics_profile_id", "numerical_experiment_id"})
    elif role in {"multipole_resolved_comsol_run_config", "multipole_resolved_simion_run_config"}:
        identity.update({"schema_version", "project", "mode", "artifact_retention"})
        fields.update({"project_root", "provenance"})
    elif role in {"rf_quadrupole_comsol_run_config", "rf_comsol_interface_postprocess_run_config"}:
        identity.update({"schema_version", "project", "mode", "artifact_retention"})
        fields.update({"provenance", "frozen_python"})
        if role == "rf_quadrupole_comsol_run_config":
            fields.update({"project_root", "compiled_scientific_spec", "compiled_solver_numerics",
                "solver_numerics_contract_id", "solver_numerics_contract_logical_sha256", "solver_numerics_profile_id",
                "numerical_experiment_id", "operating_point", "particles", "comsol_rf_steps_per_period",
                "comsol_mesh_auto_level", "maximum_time_us", "output_policy", "results_dir", "comsol_dir",
                "logs_dir", "runtime_dir", "run_dir"})
    elif role == "multipole_finite_comsol_analysis_config":
        fields.add("provenance")
    else:
        raise ValueError("unsupported RF worker configuration role")
    if (set(science) != fields | identity or any(science[key] != original.get(key) for key in identity)
            or science["role"] != role
            or not isinstance(science["inputs"], dict) or not isinstance(science["parameters"], dict)):
        raise ValueError("RF worker configuration contribution identity differs")
    for section in ("inputs", "parameters"):
        owner_names = {key.casefold() for key in original[section]}
        if owner_names & {key.casefold() for key in science[section]}:
            raise ValueError(f"RF worker configuration contribution overwrites owner {section}")
    if role == "rf_quadrupole_simion_run_config" and (
            science["parameters"] != {"transport_table_format": "rf_transport_parquet_v1"}):
        raise ValueError("RF SIMION interface configuration parameters differ")
    if role == "multipole_resolved_simion_run_config":
        parameters = science["parameters"]
        parameter_fields = {"model_level", "transport_table_format", "runtime_profile_id", "design_profile_id",
                  "case_set", "stop_stage", "operating_mode_id", "operating_point_id"}
        if (parameters.keys() - {"continuation_predecessor"} != parameter_fields
                or parameters["model_level"] != "L3" or parameters["stop_stage"] != "transport"
                or parameters["transport_table_format"] != "rf_transport_parquet_v1"):
            raise ValueError("RF finite SIMION configuration parameters differ")
    if role == "rf_quadrupole_comsol_run_config":
        parameters = science["parameters"]
        stage = parameters.get("execution_stage")
        required = {"lifecycle_stage", "execution_stage", "startup_attempts"}
        if stage == "full_particle_transport":
            required.update({"transport_table_format", "release_mapping_format"})
        if (science["mode"] != "transport_interface_readiness"
                or parameters.keys() != required or stage not in {"release_construction_gate", "full_particle_transport"}
                or parameters.get("lifecycle_stage") not in {"inputs_frozen_and_validated", "complete"}
                or type(parameters.get("startup_attempts")) is not int or parameters["startup_attempts"] < 1
                or (stage == "full_particle_transport" and
                    (parameters["transport_table_format"] != "rf_transport_parquet_v1"
                     or parameters["release_mapping_format"] != "comsol_deterministic_release_mapping_parquet_v1"))):
            raise ValueError("RF COMSOL interface configuration parameters differ")
    if role == "rf_comsol_interface_postprocess_run_config" and (
            science["mode"] != "transport_interface_postprocess" or science["parameters"]
            or science["inputs"].keys() != {"native_execution_limits", "native_host_budgets"}):
        raise ValueError("RF COMSOL interface postprocess configuration parameters differ")
    if role == "multipole_finite_comsol_analysis_config":
        parameters = science["parameters"]
        reextract = parameters.get("reextract_from_model")
        names = {"analysis_only", "reextract_from_model", "runtime_profile_id", "design_profile_id"}
        if reextract is True:
            names.add("transport_table_format")
        if (parameters.keys() != names or parameters["analysis_only"] is not True
                or type(reextract) is not bool
                or (reextract and parameters["transport_table_format"] != "rf_transport_parquet_v1")):
            raise ValueError("RF finite analysis configuration parameters differ")
        write_json_atomic(session.run_config, {**original, "parameters": parameters,
            "inputs": {**original["inputs"], **science["inputs"]},
            "provenance": science["provenance"]})
        return
    config = {**original, **{key: value for key, value in science.items()
                             if key in fields - {"inputs", "parameters"}}}
    for section in ("inputs", "parameters"):
        config[section] = {**original[section], **science[section]}
    write_json_atomic(session.run_config, config)


def _read_worker_completion(session: RunSession, receipt: Path, run_id: str) -> dict[str, Any]:
    document = _json(receipt)
    required = {"schema_version", "role", "run_id", "status", "summary", "output_paths",
                "required_output_paths", "writer_completion", "writers_stopped", "exception"}
    optional = {"configuration_contribution"}
    if (set(document) - optional != required or document["schema_version"] != 1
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


def _verify_budget_refusal(session, receipt, completed, failure, native_work, baseline, budget):
    """Allow only an observed stopped prepare refusal under owner evidence capacity."""
    authorized, compact = budget
    summary = completed["summary"]
    refused = summary.get("admission_failure")
    writer = completed["writer_completion"]
    exception = completed["exception"]
    if (failure is None or completed["status"] != "failed" or summary.get("failure_stage") != "prepare"
            or not isinstance(refused, dict) or set(refused) != {"reason", "required_new_bytes", "authorized_new_bytes"}
            or refused["reason"] != "new_payload_budget_insufficient"
            or type(refused["required_new_bytes"]) is not int or refused["required_new_bytes"] < compact
            or type(refused["authorized_new_bytes"]) is not int or refused["authorized_new_bytes"] != authorized
            or not isinstance(exception, dict) or not exception.get("message")
            or summary.get("failure_reason") != exception["message"]
            or writer != {"operations": [], "resource_releases": []}
            or "configuration_contribution" in completed or completed["output_paths"]
            or [session.canonical_path(path) for path in completed["required_output_paths"]]
            != [session.artifact_run_dir / "summary.json"]):
        raise ValueError("RF analysis refusal does not bind a stopped, pre-science budget rejection")
    entries = {path for path in session.artifact_run_dir.rglob("*")}
    if entries != baseline.keys() | {receipt} or receipt.is_symlink() or any(native_work.iterdir()):
        raise ValueError("RF analysis refusal cannot publish new payload or private worker output")
    for path, record in baseline.items():
        if path.is_symlink() or (record is None and not path.is_dir()):
            raise ValueError("RF analysis refusal changed an owner path")
        if record is not None:
            verify_record("RF budget refusal owner file", record)


def _execute_worker(session: RunSession, *, script: Path, arguments: Mapping[str, _NativeOption], run_id: str,
                    input_paths: Sequence[Path], use_job: bool = False,
                    configuration_role: str,
                    refusal_budget: tuple[int, int] | None = None) -> dict[str, Any]:
    native_work = session.native_work_directory()
    package = dict(native_work=str(native_work), artifact_run_dir=str(session.artifact_run_dir), run_dir=str(session.run_dir),
        run_directory=str(session.run_dir), input_dir=str(session.input_dir), result_dir=str(session.result_dir),
        log_dir=str(session.log_dir), run_config=str(session.run_config),
        summary=str(session.artifact_run_dir / "summary.json"), result_path=str(session.result_path),
        request_path=str(session.execution_request), execution_request=str(session.execution_request),
        path_context=dict(source_root=str(Path(__file__).resolve().parents[1]), workspace=str(session.context.workspace),
            python_executable=str(session.context.python_executable),
            artifact_root=str(session.artifact_root), execution_root=str(session.context.execution_root),
            host_resource_state_path=str(session.context.host_state_path)))
    if native_work.resolve().is_relative_to(session.artifact_run_dir.resolve()):
        raise ValueError("RF worker configuration work must be outside the public run")
    configuration_path = native_work / "rf_run_configuration.json"
    package["configuration_contribution"] = str(configuration_path)
    request = session.declare_file(session.input_dir / "store_worker_request.json", "required_evidence")
    document = dict(schema_version=1, role="rf_store_worker_request", run_id=run_id,
        project=session.project, mode=session.mode, result_path=str(session.result_path), package=package)
    write_json_atomic(request, document)
    request_record = file_record(request, "required_evidence")
    session.add_input("store_worker_request", request_record)
    original_config = _json(session.run_config)
    receipt = session.declare_file(session.result_dir / "store_worker_completion.json", "required_evidence")
    paths = [Path(__file__).resolve(), script.resolve(), request, *input_paths, session.run_config]
    records = [request_record if path == request else file_record(path, "required_evidence")
               for path in dict.fromkeys(paths) if path == request or path.is_file()]
    baseline = ({path: file_record(path) if path.is_file() else None
                 for path in session.artifact_run_dir.rglob("*")}
                if refusal_budget is not None else None)
    validate_recorded_writer_completions(input_paths)
    failure = None
    try:
        with ExitStack() as sources:
            _claim_store_sources(current_managed_native_store()["store"], input_paths, sources)
            for record in records:
                sources.enter_context(guarded_file_identity(Path(record["path"]),
                    expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
            stdout_path = (session.declare_file(session.log_dir/'job_worker.stdout.log','required_evidence')
                           if use_job else native_work/'rf_worker.stdout.log')
            stderr_path = (session.declare_file(session.log_dir/'job_worker.stderr.log','required_evidence')
                           if use_job else native_work/'rf_worker.stderr.log')
            native_arguments = _project_options(arguments)
            command = [str(session.context.powershell_executable),
                "-NoProfile", "-NonInteractive", "-File", str(script), *native_arguments,
                "-StoreWorkerRequest", str(request)]
            # Python owns the enclosing stage, but cannot infer that the
            # native child stopped just because the external host exited.
            session.mark_native_work_writer_uncertain(True)
            if use_job:
                from msplatform.execution.processes import run_job_bound_worker
                run_job_bound_worker(session.context,executable=session.context.powershell_executable,
                    arguments=command[1:],working_directory=session.run_dir,run_directory=session.artifact_run_dir,
                    stdout_path=stdout_path,stderr_path=stderr_path,
                    environment=session.environment,run_id=run_id,immutable_input_records=records)
                returncode=0
            else:
                completed_process, _ = run_observed_process(command, cwd=session.run_dir,
                    stdout=stdout_path, stderr=stderr_path,
                    environment_overrides=session.environment)
                returncode=completed_process.returncode
            stdout = stdout_path.read_text(encoding="utf-8", errors="replace")
            stderr = stderr_path.read_text(encoding="utf-8", errors="replace")
            if stdout:
                sys.stdout.write(stdout)
            if stderr:
                sys.stderr.write(stderr)
            if returncode:
                raise RuntimeError(f"RF worker failed with exit {returncode}")
    except RuntimeError as error:
        failure = error
    session.account_store_growth(failure)
    try:
        _declare_current_files(session)
        completed = _read_worker_completion(session, receipt, run_id)
        if failure is not None and completed["status"] == "success":
            raise ValueError("RF worker failed after reporting success")
        if not use_job:
            # Private transport diagnostics are replayed above; only a proven stopped writer permits cleanup.
            stdout_path.unlink(missing_ok=True)
            stderr_path.unlink(missing_ok=True)
        if refusal_budget is not None:
            _verify_budget_refusal(session, receipt, completed, failure, native_work, baseline, refusal_budget)
        session.mark_native_work_writer_uncertain(False)
        outputs = [session.canonical_path(path) for path in completed["output_paths"]]
        required = [session.canonical_path(path) for path in completed["required_output_paths"]]
        if any(path.resolve().is_relative_to(native_work) for path in (*outputs, *required)):
            raise ValueError("RF worker cannot publish private native work")
        _publish_worker_configuration(session, original_config, completed, configuration_path, configuration_role)
    except BaseException as completion_error:
        if failure is None:
            raise
        failure.add_note(f"RF worker completion rejected: {completion_error!r}")
        completed = None
    if completed is None:
        if failure is None:
            raise ValueError("RF worker returned without its terminal completion")
        _declare_current_files(session)
        failure.failure_output_paths = [path for path in session.artifact_run_dir.rglob("*")
                                        if path.is_file() and not path.is_symlink()]
        raise failure
    return dict(status=completed["status"], summary=completed["summary"],
        output_paths=[*outputs, receipt], required_output_paths=[*required, receipt],
        retention_preserve_paths=[], manifest_extra_fields={})



def _limits_from_budget(arguments: Mapping[str, _NativeOption], solver: str) -> dict[str, Any]:
    path = arguments.get("EngineeringBudgetPath")
    if path is None:
        raise ValueError("RF finite analysis requires its explicit engineering budget")
    budget = _json(Path(path))
    try:
        source = budget["pilot_authorization"]["limits"]
        return dict(source, wall_clock_seconds=source["wall_clock_seconds_by_solver"][solver])
    except (KeyError, TypeError) as error:
        raise ValueError("RF finite analysis engineering budget differs") from error


def _limits_from_interface(arguments: Mapping[str, _NativeOption]) -> dict[str, Any]:
    path = arguments.get("LimitsPath")
    if path is None:
        raise ValueError("Store interface COMSOL requires its explicit LimitsPath")
    limits = _json(Path(path))
    required = {"wall_clock_seconds", "transient_run_directory_bytes",
                "process_tree_working_set_bytes", "minimum_system_available_memory_bytes"}
    if set(limits) != required or any(type(limits[name]) is not int or limits[name] <= 0 for name in required):
        raise ValueError("RF interface Limits document differs")
    return limits



def _project_options(values: Mapping[str, _NativeOption]) -> list[str]:
    arguments = []
    for key, value in values.items():
        if value is not None:
            if type(value) is bool:
                if value:
                    arguments.append("-" + key)
            else:
                arguments.extend(("-" + key, str(value)))
    return arguments
