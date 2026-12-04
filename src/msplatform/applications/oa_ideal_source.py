"""Managed application admission and publication of explicit ideal OA source calculations."""
from __future__ import annotations

import sys
from contextlib import ExitStack, nullcontext
from pathlib import Path
from typing import Any


from msplatform.contracts.machine_contracts import load_json
from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.execution.retention import file_record, verify_record, classify_file
from msplatform.io.file_identity import file_sha256

from msplatform.inputs.oa_ideal_source_experiment import validate_experiment
from msplatform.applications.oa_ideal_case import _settings
from msplatform.applications.oa_ideal_replay import (
    _write_json, _legacy_ideal_projection,
    _source_references, _guard_resume_source, _numerical_identity,
)
PROJECT_ID = "single_reflection_oa_tof_mass_analyzer"


_FROZEN_WORKER_COMMAND = r"""
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$OutputEncoding=[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$request=Get-Content -LiteralPath $env:OA_TOF_SCIENTIFIC_REQUEST -Raw -Encoding UTF8|ConvertFrom-Json
if($request.schema_version-ne1-or$request.role-cne'oa_tof_design_scientific_request'){throw 'Unsupported frozen TOF request'}
$package=Get-Content -LiteralPath $request.package_receipt.path -Raw -Encoding UTF8|ConvertFrom-Json
. $request.executor.path
$execution=Invoke-IsolatedFrozenPythonModule -Python $request.python -Package $package `
    -Module $request.module -Arguments @('--worker-request',$env:OA_TOF_SCIENTIFIC_REQUEST) `
    -DistributionNames @($request.distribution_names) -RequiredModuleNames @($request.required_modules) `
    -ForbiddenRoots @($request.forbidden_roots) -StdoutPath $request.outputs.stdout `
    -WorkingDirectory $request.working_directory
$execution|ConvertTo-Json -Depth 32|Set-Content -LiteralPath $request.outputs.environment -Encoding utf8NoBOM
"""


def _declared_path(value: Any, base: Path, label: str) -> Path:
    """Resolve one author declaration once, without any checkout lookup."""
    if not isinstance(value, str) or not value.strip():
        raise ValueError(f"{label} must declare an explicit input path")
    path = Path(value)
    return (path if path.is_absolute() else base / path).resolve(strict=True)


def _source_files(config_path: Path, analysis_path: Path) -> dict[str, Path]:
    """Bind original scientific roles to the actual selected canonical sources."""
    from msplatform.analysis import peak_metrics
    from msplatform.contracts import particle_count_policy, particle_physics
    from msplatform.components.orthogonal_accelerator import accelerator_time_focus
    from msplatform.components.orthogonal_accelerator import three_zone_ideal_theory as accelerator_theory
    from msplatform.assembly.models.oa_tof import ideal_source_comparison
    from msplatform.assembly.models.oa_tof import ideal_time_of_flight
    from msplatform.assembly.models.oa_tof import accelerator_reflectron as oatof_oaaccelerator_coupling
    from msplatform.components.single_reflection_tof import reflectron_theory as reflectron_dual_stage_solver
    from msplatform.applications import oa_ideal_case as numerical_case
    from msplatform.visualization import oa_ideal_source as figures
    from msplatform.assembly.models.oa_tof import ideal_source_working_points
    from msplatform.inputs import oa_ideal_source_experiment as source_experiment_input
    from msplatform.analysis import oa_ideal_source_conclusions as source_conclusions
    modules = {"entrypoint": sys.modules[__name__], "numerical_case": numerical_case,
        "particle_physics": particle_physics, "ideal_source_working_points": ideal_source_working_points,
        "peak_metrics": peak_metrics, "accelerator_time_focus": accelerator_time_focus,
        "accelerator_three_zone_theory": accelerator_theory,
        "ideal_source_comparison": ideal_source_comparison,
        "source_experiment_input": source_experiment_input,
        "source_comparison_conclusions": source_conclusions, "ideal_source_comparison_plot": figures,
        "three_zone_ideal_theory": ideal_time_of_flight,
        "oatof_oaaccelerator_coupling": oatof_oaaccelerator_coupling,
        "reflectron_dual_stage_solver": reflectron_dual_stage_solver}
    return {"experiment": config_path, "analysis_contract": analysis_path,
            "particle_policy": particle_count_policy.POLICY_PATH.resolve(),
            **{name: Path(module.__file__).resolve() for name, module in modules.items()}}


def _resolve_inputs(config_path: Path, *, input_root: Path,
                    receipt_root: Path | None, expected_role: str | None = None) -> tuple[dict, dict[str, Path]]:
    """Validate scientific declarations before creating the managed owner."""
    config_path = Path(config_path).resolve(strict=True)
    base = Path(input_root).resolve(strict=True)
    if not base.is_dir():
        raise ValueError("input_root must be the explicit author input directory")
    config = load_json(config_path)
    role = config.get("role")
    if expected_role is not None and role != expected_role:
        raise ValueError("selected scientific configuration role differs")
    extra = {}
    if role == "ideal_acceptance_theory":
        from . import oa_ideal_acceptance as acceptance_theory
        acceptance_theory.validate_theory_config(config)
        reference_path = _declared_path(config["reference_config"], base, "reference_config")
        reference = load_json(reference_path)
        validate_experiment(reference)
        analysis = _declared_path(reference["analysis_contract"], base, "reference analysis_contract")
        from msplatform.assembly.models.oa_tof import ideal_acceptance_theory
        from msplatform.assembly.models.oa_tof import ideal_acceptance_design
        from msplatform.assembly.models.oa_tof import ideal_acceptance_linear_design
        from msplatform.assembly.models.oa_tof import ideal_acceptance_experiment
        kernels = {"ideal_acceptance_theory": ideal_acceptance_theory,
            "ideal_acceptance_design": ideal_acceptance_design,
            "ideal_acceptance_linear_design": ideal_acceptance_linear_design,
            "ideal_acceptance_experiment": ideal_acceptance_experiment}
        if "density" in config["numerics"]:
            from msplatform.assembly.models.oa_tof import ideal_acceptance_density
            kernels["ideal_acceptance_density"] = ideal_acceptance_density
        extra = {"theory_workflow": Path(acceptance_theory.__file__).resolve(),
                 "reference_config": reference_path,
                 **{name: Path(module.__file__).resolve() for name, module in kernels.items()}}
    elif role == "ideal_source_slope_scan":
        from . import oa_ideal_slope as slope_scan
        slope_scan.validate_slope_scan_config(config)
        if receipt_root is None:
            raise ValueError("slope scan requires an explicit receipt_root")
        receipt_base = Path(receipt_root).resolve(strict=True)
        if not receipt_base.is_dir():
            raise ValueError("receipt_root must be the explicit scalar-receipt base directory")
        receipt = slope_scan._receipt_path(config, receipt_root=receipt_base)
        analysis = _declared_path(config["analysis_contract"], base, "analysis_contract")
        from msplatform.assembly.models.oa_tof import ideal_acceptance_linear_design
        extra = {"slope_scan_workflow": Path(slope_scan.__file__).resolve(),
                 "historical_slope_receipt": receipt,
                 "ideal_acceptance_linear_design": Path(ideal_acceptance_linear_design.__file__).resolve()}
    elif role == "ideal_source_comparison":
        validate_experiment(config)
        analysis = _declared_path(config["analysis_contract"], base, "analysis_contract")
    else:
        raise ValueError("unsupported ideal-source configuration role")
    if role != "ideal_source_slope_scan" and receipt_root is not None:
        raise ValueError("receipt_root is supported only by the explicit slope study")
    _settings(analysis)
    return config, {**_source_files(config_path, analysis), **extra}


def _source_package_root() -> Path:
    from importlib.resources import files
    return Path(str(files("msplatform"))).resolve()


def _freeze_worker_package(session: Any, frozen: dict[str, dict], *, seed: int,
                           identity: str, resume_from: Path | None,
                           max_workers: int | None) -> tuple[Path, list[dict]]:
    """Use the existing provider enumerator, copier and isolated module executor."""
    from msplatform.execution.inputs import enumerate_python_sources, freeze_python_package
    provider = _source_package_root()
    # Freeze the actual independent component and joint-model dependencies.
    # The retained namespace contains scientific kernels, not a component provider.
    # Assembly is included because its package initializer imports the public API.
    component_roots = ["msplatform/components/orthogonal_accelerator",
                       "msplatform/components/single_reflection_tof",
                       "msplatform/components/single_reflection_oa_tof",
                       "msplatform/components/rf_multipole", "msplatform/assembly"]
    selected = enumerate_python_sources(provider.parent, package_roots=[
        "msplatform/analysis", "msplatform/contracts", "msplatform/execution", "msplatform/io",
        *component_roots, "msplatform/results", "msplatform/visualization",
    ], module_paths=["msplatform/applications/__init__.py", "msplatform/applications/operations.py",
                     "msplatform/applications/oa_ideal_source.py",
                     "msplatform/inputs/__init__.py", "msplatform/inputs/oa_ideal_source_experiment.py",
                     "msplatform/applications/oa_ideal_worker.py", "msplatform/applications/oa_ideal_case.py", "msplatform/applications/oa_ideal_worker_context.py",
                     "msplatform/applications/oa_ideal_replay.py", "msplatform/applications/oa_ideal_acceptance.py",
                     "msplatform/applications/oa_ideal_slope.py", "msplatform/components/catalog.py", "msplatform/components/model.py", "msplatform/components/registry.py",
                     # assembly.__init__ imports accelerator_interface, whose
                     # importlib.resources lookup requires the actual MR package.
                     "msplatform/components/multi_reflection_tof/__init__.py"],
        provider_root=provider.name, resource_suffixes=(".json", ".ps1", ".lua", ".m", ".gem", ".iob"),
        require_python_source=True)
    code_root = session.artifact_run_dir / "inputs/analysis_code"
    package = freeze_python_package(provider.parent, code_root, relative_paths=selected)
    guards = []
    def package_inputs():
        for index, entry in enumerate(package["files"]):
            path = session.declare_file(entry["path"], "required_evidence")
            record = dict(path=str(path), exists=True, bytes=path.stat().st_size,
                          sha256=entry["sha256"], retention_role="required_evidence")
            yield f"analysis_code_{index:04d}", record
            guards.append(record)
    session.add_inputs(package_inputs())
    selected_members = {Path(record["path"]): record for record in guards}
    for name, scientific in frozen.items():
        source = Path(scientific.get("source_path", scientific["path"])).resolve()
        if source.is_relative_to(provider):
            member_path = (code_root / provider.name / source.relative_to(provider)).resolve()
            member = selected_members.get(member_path)
            if (member is None or member["bytes"] != scientific["bytes"]
                    or member["sha256"].upper() != scientific["sha256"].upper()):
                raise ValueError("Frozen scientific role differs from selected package member: " + name)
    package_path = session.declare_file(session.input_dir / "analysis_package.json", "required_evidence")
    _write_json(package_path, package)
    package_record = file_record(package_path, "required_evidence")
    session.add_input("analysis_package", package_record)
    executor_path = code_root / provider.name / "execution/resources/frozen_python_package.ps1"
    if not executor_path.is_file():
        raise FileNotFoundError("Required frozen Python executor missing: " + str(executor_path))
    executor = next(row for row in guards if Path(row["path"]) == executor_path.resolve())
    request_path = session.declare_file(session.input_dir / "scientific_request.json", "required_evidence")
    outputs = {name: str(session.declare_file(path, "required_evidence")) for name, path in {
        "completion": session.result_dir / "scientific_completion.json",
        "environment": session.result_dir / "scientific_environment.json",
        "stdout": session.log_dir / "scientific_module.stdout.log"}.items()}
    _write_json(request_path, dict(schema_version=1, role="oa_tof_design_scientific_request",
        python=str(session.context.python_executable), module="msplatform.applications.oa_ideal_worker",
        package_receipt=package_record, executor=executor, scientific_inputs=frozen,
        run_directory=str(session.artifact_run_dir), working_directory=str(session.run_dir),
        seed=seed, numerical_identity=identity,
        numerical_input_sha256=load_json(session.run_config)["numerical_input_sha256"],
        resume_from=None if resume_from is None else str(resume_from.resolve()),
        max_workers=max_workers, outputs=outputs, capacity_session=session.capacity_session,
        forbidden_roots=[str(provider)], distribution_names=["numpy", "scipy", "matplotlib", "Pillow", "pyarrow"],
        required_modules=["msplatform.applications.oa_ideal_worker",
                          "msplatform.applications.oa_ideal_source",
                          "msplatform.inputs.oa_ideal_source_experiment",
                          "msplatform.analysis.oa_ideal_source_conclusions",
                          "msplatform.assembly.models.oa_tof.ideal_source_comparison",
                          "msplatform.visualization.oa_ideal_source",
                          "msplatform.applications.oa_ideal_acceptance",
                          "msplatform.applications.oa_ideal_slope"]))
    request_record = file_record(request_path, "required_evidence")
    session.add_input("scientific_request", request_record)
    return request_path, [*guards, package_record, request_record, *frozen.values()]


def _invoke_worker(session: Any, request_path: Path, guards: list[dict], stage: dict) -> dict:
    for index, record in enumerate(guards):
        verify_record(f"frozen TOF input {index}", record)
    package_paths = set()
    if guards:
        request = load_json(request_path)
        package = load_json(Path(request["package_receipt"]["path"]))
        package_paths = {Path(entry["path"]).resolve() for entry in package["files"]}
    session.run_process("scientific_analysis", executable=session.context.powershell_executable,
        arguments=["-NoProfile", "-NonInteractive", "-Command", _FROZEN_WORKER_COMMAND],
        role="GATE", stage="oa_tof_design", limits=stage["limits"],
        environment={"OA_TOF_SCIENTIFIC_REQUEST": str(request_path)}, immutable_input_records=guards)
    request = load_json(request_path)
    completion = load_json(Path(request["outputs"]["completion"]))
    if (completion.get("schema_version") != 1 or completion.get("role") != "oa_tof_design_scientific_completion"
            or completion.get("request_sha256") != file_sha256(request_path)):
        raise ValueError("scientific worker completion differs from its bound request")
    for index, record in enumerate(guards):
        if Path(record["path"]).resolve() not in package_paths:
            verify_record(f"completed TOF input {index}", record)
    session.renew_capacity()
    return completion


def _run_action(session: Any, *, requested: dict[str, Path], original: dict[str, dict],
                config: dict, seed: int, identity: str, resume_from: Path | None,
                max_workers: int | None, stage: dict, policy_record: dict,
                legacy_protection: dict | None) -> dict:
    """Freeze once, observe one scientific family, and return to the sole publisher."""
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.recorded_file_removal import write_json_atomic
    frozen = {}
    try:
        for name, source in requested.items():
            verify_record("selected TOF " + name, original[name])
            target = session.declare_file(session.input_dir / (name + source.suffix), "required_evidence")
            record = dict(freeze_file(source, target), retention_role="required_evidence")
            if record["sha256"] != original[name]["sha256"]:
                raise ValueError("TOF input changed while freezing: " + name)
            session.add_input(name, record)
            frozen[name] = record
        identities = {name: record["sha256"] for name, record in frozen.items()}
        projection = None
        if resume_from is not None:
            previous = load_json(resume_from / "run_config.json")
            if legacy_protection is not None:
                protection = dict(legacy_protection,
                                  execution_context=load_json(session.run_config)["paths"])
                projection = _legacy_ideal_projection(Path(protection["original_owner"]),
                    identities, seed, config["role"], protection)
                if "numerical_case" in previous.get("input_sha256", {}) and previous.get("numerical_identity") != identity:
                    raise ValueError("derived legacy numerical code/config/seed/environment differs")
            elif previous.get("numerical_identity") != identity:
                raise ValueError("resume code/config/seed/environment differs; start a new comparison without --resume-from")
            external = set(previous.get("legacy_external_case_inputs", {}).values()) if projection else set()
            for name, expected_sha in previous["input_sha256"].items():
                path = previous["inputs"][name]
                if name not in external and file_sha256(Path(path)) != expected_sha:
                    raise ValueError("resume frozen input changed: " + name)
        if projection is not None:
            for name, source in (("legacy_original_entrypoint", Path(projection["original_source"]["path"])),
                                 ("legacy_original_manifest", Path(projection["original_owner"]) / "run_manifest.json")):
                target = session.declare_file(session.input_dir / (name + source.suffix), "required_evidence")
                record = dict(freeze_file(source, target), retention_role="required_evidence")
                frozen[name] = record
                session.add_input(name, record)
            projection["original_source_witness"] = frozen["legacy_original_entrypoint"]
            target = session.declare_file(session.input_dir / "legacy_numerical_projection.json", "required_evidence")
            _write_json(target, projection)
            frozen["legacy_numerical_projection"] = file_record(target, "required_evidence")
            session.add_input("legacy_numerical_projection", frozen["legacy_numerical_projection"])
        run_config = load_json(session.run_config)
        run_config.update(input_sha256={name: row["sha256"] for name, row in frozen.items()},
            numerical_input_sha256={name: value for name, value in identities.items()
                if name not in {"entrypoint", "ideal_source_comparison_plot"}},
            numerical_identity=identity, run_instance=dict(seed=seed,
                resume_from=None if resume_from is None else str(resume_from)),
            claim_scope=config["scope"],
            execution_source_sha256=dict(stage_policy=policy_record["sha256"]),
            selected_scientific_sources={name: dict(source_path=str(requested[name]),
                frozen_record=frozen[name]) for name in requested})
        write_json_atomic(session.run_config, run_config)
        request, guards = _freeze_worker_package(session, frozen, seed=seed, identity=identity,
            resume_from=resume_from, max_workers=max_workers)
        completion = _invoke_worker(session, request, guards, stage)
        scientific = completion["result"]
        external = scientific.get("external_inputs", {})
        external_roles = {}
        for name, record in external.items():
            session.add_input(name, dict(record, retention_role="required_evidence"))
            run_config = load_json(session.run_config)
            run_config["input_sha256"][name] = record["sha256"]
            external_roles[name.removeprefix("legacy_case_csv_")] = name
            write_json_atomic(session.run_config, run_config)
        run_config = load_json(session.run_config)
        if external_roles:
            run_config["legacy_external_case_inputs"] = external_roles
        run_config["scientific_execution"] = scientific.get("execution", {})
        write_json_atomic(session.run_config, run_config)
        outputs = [path for root in (session.result_dir, session.log_dir)
                   for path in root.rglob("*") if path.is_file()]
        required = []
        for path in outputs:
            role = session.file_roles.get(str(session.canonical_path(path)))
            if role is None:
                role = "required_evidence" if path.suffix.lower() in {".csv", ".json", ".parquet"} else classify_file(path)
                session.declare_file(path, role)
            if role == "required_evidence":
                required.append(path)
        return dict(status=scientific["summary"]["status"], summary=scientific["summary"],
            output_paths=outputs, required_output_paths=required,
            retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as primary:
        # Actual process/writer completion is exclusively the existing owner's decision.
        primary.failure_output_paths = []
        try:
            for root in (session.result_dir, session.log_dir):
                for path in root.rglob("*"):
                    if path.is_file():
                        role = session.file_roles.get(str(session.canonical_path(path)))
                        if role is None:
                            role = "required_evidence" if path.suffix.lower() in {".csv", ".json", ".parquet"} else classify_file(path)
                            session.declare_file(path, role)
                        primary.failure_output_paths.append(path)
        except Exception as secondary:
            primary.add_note(f"TOF failure evidence selection also failed: {secondary!r}")
        raise


def _execute_role(config_path: Path, *, input_root: Path, context: Any, seed: int,
                  run_id: str, resume_from: Path | None, max_workers: int | None = None,
                  receipt_root: Path | None = None, expected_role: str | None = None,
                  artifact_store: Any = None) -> dict[str, Any]:
    """Run one scientific role in an explicit Store or its matching parent scope."""
    from functools import partial
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.owner import current_managed_native_store, run_managed_stage, standalone_native_store
    from msplatform.execution.stage_policy import read_stage_policy
    from msplatform.execution.completion import no_particle_batch_completion_api
    if not isinstance(context, ExecutionContext):
        raise ValueError("execution requires an explicit managed ExecutionContext")
    validate_run_id(run_id)
    parent_scope = current_managed_native_store()
    if artifact_store is None and parent_scope is None:
        raise ValueError("OA source comparison requires an explicit ArtifactStore or protected parent scope")
    store = artifact_store if artifact_store is not None else parent_scope["store"]
    if parent_scope is not None and parent_scope["store"] is not store:
        raise ValueError("OA source comparison must use the parent Store")
    config, requested = _resolve_inputs(config_path, input_root=input_root,
        receipt_root=receipt_root, expected_role=expected_role)
    if max_workers is not None and config["role"] != "ideal_acceptance_theory":
        raise ValueError("max workers is supported only by ideal_acceptance_theory runs")
    original = {name: file_record(path, "required_evidence") for name, path in requested.items()}
    identities = {name: row["sha256"] for name, row in original.items()}
    identity = _numerical_identity(identities, seed=seed)
    previous = None if resume_from is None else Path(resume_from).resolve(strict=True)
    stage, policy_record = read_stage_policy(context, config["role"])
    with ExitStack() as source_guards:
        required_assets = set(source_guards.enter_context(_guard_resume_source(previous, store)))
        references, legacy = _source_references(previous)
        if legacy is not None and Path(legacy["original_owner"]) != previous:
            required_assets.update(source_guards.enter_context(_guard_resume_source(
                Path(legacy["original_owner"]), store)))
        required_assets = tuple(sorted(required_assets))
        if parent_scope is not None and parent_scope["retain_source_assets"]:
            parent_scope["required_source_assets"].update(required_assets)
        scope = (standalone_native_store(store, task_key="oa-source:" + run_id,
            budget=stage["limits"]["transient_run_directory_bytes"], required_assets=required_assets)
            if parent_scope is None else nullcontext(parent_scope))
        with scope as active_scope:
            produced_before = len(active_scope["produced"])
            result = run_managed_stage(context, descriptor=dict(project=PROJECT_ID, mode=config["role"],
                software=["Python solver-free OA-TOF design"]), run_id=run_id,
                payload=dict(claim_scope=config["scope"],
                    scientific_role=config["role"], numerical_identity=identity,
                    requested_input_paths={name: str(path) for name, path in requested.items()}),
                committed_new_bytes=stage["limits"]["transient_run_directory_bytes"],
                commitment_inputs=[policy_record, *original.values()], retention=stage["artifact_retention"],
                expected_operation_ids=["scientific_analysis"], operation_dependencies={},
                expected_relative_paths=["."],
                action=partial(_run_action, requested=requested, original=original, config=config,
                    seed=seed, identity=identity, resume_from=previous, max_workers=max_workers,
                    stage=stage, policy_record=policy_record, legacy_protection=legacy),
                action_record=file_record(Path(__file__).resolve(), "required_evidence"),
                source_references=references, completion_api=no_particle_batch_completion_api,
                artifact_store=store)
            if parent_scope is None:
                active_scope["reported_status"] = result["status"]
        produced = active_scope["produced"]
        if len(produced) != produced_before + 1:
            raise ValueError("OA source comparison Store stage identity is unavailable")
        return dict(result, store_run_id=active_scope["parent_run_id"],
            store_run_path=(str(active_scope["published_path"])
                            if active_scope["published_path"] is not None else None),
            store_stage_asset_id=produced[-1])


def execute(config_path: Path, *, input_root: Path, context: Any, seed: int,
            run_id: str, resume_from: Path | None = None, max_workers: int | None = None,
            receipt_root: Path | None = None, artifact_store: Any = None) -> dict[str, Any]:
    """Run one explicitly selected scientific role; failed science still returns its result."""
    return _execute_role(config_path, input_root=input_root, context=context, seed=seed,
        run_id=run_id, resume_from=resume_from, max_workers=max_workers, receipt_root=receipt_root,
        artifact_store=artifact_store)


def preview(config_path: Path, *, input_root: Path, seed: int,
            receipt_root: Path | None = None):
    """Validate explicit authors and return the original scientific case selection."""
    from msplatform.applications.oa_ideal_case import build_case_plan
    config, _ = _resolve_inputs(config_path, input_root=input_root, receipt_root=receipt_root)
    return build_case_plan(config, seed) if config['role'] == 'ideal_source_comparison' else config
