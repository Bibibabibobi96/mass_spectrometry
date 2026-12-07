"""Execute explicit RF finite, interface and mass-filter requests through one Store stage."""
from __future__ import annotations
from contextlib import ExitStack
from functools import partial
from pathlib import Path
from typing import Any, Mapping, Sequence
from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.native_source_guard import guard_native_source, guard_store_manifests
from msplatform.execution.rf_worker import _NativeArguments, _json, _option, _worker_paths, _execute_worker, _limits_from_interface, _project_options
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path, validate_file_record
from msplatform.results.simion_layout_registration import read_layout_registration
from msplatform.storage import ArtifactStore
from msplatform.inputs import rf_transport as request_contract

_NATIVE_WORKERS = {
    'finite-comsol': {'script': 'applications/resources/run_finite_3d_transport.ps1',
        'dependencies': ('execution/resources/rf_store_worker.ps1',),
        'mode': 'resolved_design_transport', 'role': 'COMSOL', 'stage': 'solver',
        'software': ['COMSOL 6.4', 'MATLAB R2025b', 'Python 3.11']},
    'finite-simion': {'script': 'applications/resources/run_simion_finite_3d_transport.ps1',
        'dependencies': ('execution/resources/rf_store_worker.ps1', 'applications/resources/rf_simion_run_inputs.ps1',
            'adapters/simion/resources/simion_field_checkpoint_support.ps1'),
        'mode': 'resolved_design_transport', 'role': 'SIMION', 'stage': 'prepare',
        'software': ['SIMION 2020', 'Python 3.11']},
    'interface-comsol': {'script': 'applications/resources/rf_interface_comsol_stage.ps1',
        'dependencies': ('adapters/comsol/launcher/rf_interface_task.ps1', 'applications/resources/rf_comsol_numerics.ps1'),
        'mode': 'transport_interface_readiness', 'role': 'COMSOL', 'stage': 'solver',
        'software': ['COMSOL 6.4', 'MATLAB R2025b', 'Python 3.11']},
    'interface-simion': {'script': 'applications/resources/rf_interface_simion_stage.ps1',
        'dependencies': ('applications/resources/rf_simion_run_inputs.ps1', 'adapters/simion/resources/rf_run_config.ps1',
            'applications/resources/rf_simion_continuation_support.ps1',
            'adapters/simion/resources/simion_field_checkpoint_support.ps1'),
        'mode': 'transport_interface_readiness', 'role': 'SIMION', 'stage': 'prepare',
        'software': ['SIMION 2020', 'Python 3.11']},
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
            'execution/resources/rf_store_worker.ps1',
            'adapters/comsol/launcher/run_comsol_r2025b.ps1','execution/resources/windows_job_support.ps1',
            'execution/windows_job.py','execution/resources/rf_job_owner.ps1'),
        'mode': 'mass_filter_reference', 'role': 'COMSOL', 'stage': 'solver',
        'configuration_role': 'rf_quadrupole_comsol_mass_filter_run_config',
        'software': ['COMSOL 6.4', 'MATLAB R2025b', 'Python 3.11']},
}

def _matched_source_records(arguments: Sequence[str]) -> list[dict[str, Any]]:
    runtime = _json(Path(_option(arguments, "-ResolvedRuntimeProfilePath") or ""))
    particle = runtime["particle_source"]
    binding = particle.get("matched_source")
    if binding is None:
        if "particle_source_derivation" in runtime or "particle_source_phase_derivation" in runtime:
            raise ValueError("finite RF requires a bound matched source profile with its frozen proof")
        return []
    if ("release_spec" in particle or "volume_snapshot_receipt" in particle
            or _option(arguments, "-SourceFamilyPath") is not None):
        raise ValueError("finite RF requires one source authority for the frozen matched source")
    roles = ["source", "proof", "baseline_source"]
    if "n1000_reference" in binding:
        roles.append("n1000_reference")
    records = [validate_file_record(binding[role], f"matched RF {role}") for role in roles]
    selected = _option(arguments, "-ParticleSourcePath")
    source = record_path(records[0]).resolve(strict=True)
    if (selected is None or Path(selected).resolve(strict=True) != source
            or Path(particle["path"]).resolve(strict=True) != source
            or particle["sha256"].casefold() != records[0]["sha256"].casefold()):
        raise ValueError("selected RF particle source differs from the frozen matched-source authority")
    return records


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


def _validate_finite_budget(arguments: Sequence[str], solver: str, run_id: str) -> dict[str, Any]:
    from msplatform.applications.rf_resource_budget import validate_pilot_budget

    runtime = _json(Path(_option(arguments, "-ResolvedRuntimeProfilePath") or ""))
    if runtime.get("role") != "multipole_resolved_runtime_profile" or runtime.get("schema_version") != 1:
        raise ValueError("finite RF requires the current resolved runtime profile")
    if "campaign" in runtime:
        raise ValueError("finite RF requires explicit current design, source, numerical and budget input")
    if solver == "comsol" and ("case_set" in runtime or _option(arguments, "-CaseSet") is not None):
        raise ValueError("RF case sets are supported only by SIMION")
    applied = runtime["design_profile_resolution"].get("applied_design_variables", {}).get("applied_values", {})
    if solver == "comsol" and set(applied) - {"vacuum_z_min"}:
        raise ValueError("COMSOL finite transport supports only the vacuum_z_min applied variable")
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
        retention_class=retention, run_id=run_id,
        resolved_runtime=runtime,
    )
    return runtime






def _stage_policy(context: ExecutionContext, action: str) -> tuple[dict[str, Any], dict[str, Any]]:
    from msplatform.execution.stage_policy import read_stage_policy
    return read_stage_policy(context, action)


def _retention(workflow: str, arguments: _NativeArguments,
               context: ExecutionContext) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    commitment = [file_record(Path(__file__).resolve(), "required_evidence")]
    if workflow.startswith("finite-"):
        solver = workflow.rsplit("-", 1)[1]
        limits, selected = _limits_from_runtime(arguments, solver)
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
        if selected["runtime"] is not None:
            budget_path = selected["runtime"]["engineering_budget"].get("path")
            if budget_path:
                commitment.append(file_record(Path(budget_path), "required_evidence"))
        return retention, commitment
    if workflow == "interface-comsol":
        retention = dict(policy_version=1, **{"class": "solver_review"},
            reason="Retain completed native solution and GUI observations for review and zero-Compute analysis recovery.")
        commitment.append(file_record(Path(_option(arguments, "-LimitsPath") or ""), "required_evidence"))
        return retention, commitment
    action = {"interface-simion": "rf_interface_simion", "mass-filter-simion": "rf_mass_filter_simion",
              "mass-filter-comsol": "rf_mass_filter_comsol"}[workflow]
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
    discarded = {"-pythonexe", "-artifactrootpath", "-resultpath"}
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


def _run_native(workflow: str, arguments: _NativeArguments, *, context: ExecutionContext,
                 artifact_store: ArtifactStore, script_path: Path | None = None,
                 caller_record: dict | None = None) -> dict[str, Any]:
    """Run one existing RF science worker under the sole managed Store owner."""
    if workflow not in _NATIVE_WORKERS:
        raise ValueError("Unknown RF Store workflow")
    if not isinstance(context, ExecutionContext) or not isinstance(artifact_store, ArtifactStore):
        raise TypeError("RF transport requires an explicit ExecutionContext and ArtifactStore")
    if workflow in {"interface-simion", "mass-filter-simion"}:
        numerical_contract = Path(_option(arguments, "-SolverNumericsContractPath") or "")
        request_contract.validate_simion_numerical_defaults(_json(numerical_contract))
    selected = _NATIVE_WORKERS[workflow]
    if workflow.startswith("interface-"):
        arguments = dict(arguments, WorkspaceRoot=context.workspace,
                         ArtifactRootPath=artifact_store.root, PythonExe=context.python_executable)
    if workflow in {"mass-filter-comsol", "mass-filter-simion"} and _option(arguments, "-PythonExe") is None:
        arguments = [*arguments, "-PythonExe", str(context.python_executable)]
    if workflow.startswith("finite-"):
        arguments = _finite_arguments(arguments, workflow.rsplit("-", 1)[1], context.python_executable)
    run_id = _option(arguments, "-RunId")
    if run_id is None:
        raise ValueError("RF execution requires its explicit run_id")
    validate_run_id(run_id)
    limits = (_limits_from_runtime(arguments, workflow.rsplit("-", 1)[1])[0]
              if workflow.startswith("finite-") else
              _limits_from_interface(arguments) if workflow == "interface-comsol" else
              _stage_policy(context, {"interface-simion": "rf_interface_simion",
                  "mass-filter-simion": "rf_mass_filter_simion", "mass-filter-comsol": "rf_mass_filter_comsol"}[workflow])[0]["limits"])
    runtime = _validate_finite_budget(arguments, workflow.rsplit("-", 1)[1], run_id) if workflow.startswith("finite-") else None
    retention, commitments = _retention(workflow, arguments, context)
    paths = _worker_paths(arguments)
    if runtime is not None:
        matched_source = _matched_source_records(arguments)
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
        for dependency in selected.get('dependencies', ()):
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
            value = _option(arguments, option)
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
            reference_path = Path(_option(arguments, "-LayoutTemplateReferencePath") or "").resolve(strict=True)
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
        recorded_arguments = (
            {name: str(value) if isinstance(value, Path) else value
             for name, value in arguments.items() if value is not None}
            if isinstance(arguments, Mapping) else list(arguments)
        )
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
    return _run_native("finite-" + request.solver, _project_options(options),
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
    return _run_native("mass-filter-" + request.solver, _project_options(options),
                       context=context, artifact_store=artifact_store, caller_record=caller_record)
