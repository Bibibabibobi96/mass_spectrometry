"""Transport the existing RF PowerShell wire under the shared managed owner."""
from __future__ import annotations
from contextlib import ExitStack
import json
import sys
import tempfile
from pathlib import Path
from typing import Any, Mapping, Sequence
from msplatform.contracts.native_process_receipt import validate_writer_completion
from msplatform.execution.owner import current_managed_native_store, validate_recorded_writer_completions
from msplatform.execution.process_observation import run_observed_process
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.retention import classify_file
from msplatform.execution.run_session import RunSession
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, validate_file_record, verify_record
from msplatform.storage import ArtifactStore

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
_NativeArguments = Sequence[str] | Mapping[str, _NativeOption]


def _option(arguments: _NativeArguments, name: str) -> _NativeOption:
    if isinstance(arguments, Mapping):
        return arguments.get(name.removeprefix("-"))
    matches = [arguments[index + 1] for index, value in enumerate(arguments[:-1])
               if value.lower() == name.lower()]
    if len(matches) > 1:
        raise ValueError(f"RF worker option is repeated: {name}")
    return matches[0] if matches else None


def _worker_paths(arguments: _NativeArguments) -> list[Path]:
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
            fields.update({"workflow_id", "project_root", "compiled_scientific_spec", "compiled_solver_numerics",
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
        if (science["workflow_id"] != "transport_interface_readiness" or science["mode"] != science["workflow_id"]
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


def _read_worker_completion(session: RunSession, receipt: Path, run_id: str, *,
                            allow_configuration_contribution: bool = False) -> dict[str, Any]:
    document = _json(receipt)
    required = {"schema_version", "role", "run_id", "status", "summary", "output_paths",
                "required_output_paths", "writer_completion", "writers_stopped", "exception"}
    optional = {"configuration_contribution"} if allow_configuration_contribution else set()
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


def _execute_worker(session: RunSession, *, script: Path, arguments: _NativeArguments, run_id: str,
                    input_paths: Sequence[Path], use_job: bool = False,
                    configuration_role: str | None = None,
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
    configuration_path = None
    if configuration_role is not None:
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
    paths = [Path(__file__).resolve(), script.resolve(), request, *input_paths]
    if configuration_path is not None:
        paths.append(session.run_config)
    records = [file_record(path, "required_evidence") for path in dict.fromkeys(paths) if path.is_file()]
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
            with tempfile.TemporaryDirectory(prefix="rf-store-worker-") as directory:
                stdout_path = (session.declare_file(session.log_dir/'job_worker.stdout.log','required_evidence')
                               if use_job else Path(directory)/'stdout.log')
                stderr_path = (session.declare_file(session.log_dir/'job_worker.stderr.log','required_evidence')
                               if use_job else Path(directory)/'stderr.log')
                native_arguments = _project_options(arguments) if isinstance(arguments, Mapping) else arguments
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
    session._account_store_growth(failure)
    try:
        _declare_current_files(session)
        completed = _read_worker_completion(session, receipt, run_id,
            allow_configuration_contribution=configuration_path is not None)
        if failure is not None and completed["status"] == "success":
            raise ValueError("RF worker failed after reporting success")
        if refusal_budget is not None:
            _verify_budget_refusal(session, receipt, completed, failure, native_work, baseline, refusal_budget)
        session.mark_native_work_writer_uncertain(False)
        outputs = [session.canonical_path(path) for path in completed["output_paths"]]
        required = [session.canonical_path(path) for path in completed["required_output_paths"]]
        if any(path.resolve().is_relative_to(native_work) for path in (*outputs, *required)):
            raise ValueError("RF worker cannot publish private native work")
        if configuration_path is None:
            _restore_owner_bindings(session, original_config, request)
        else:
            _publish_worker_configuration(session, original_config, completed, configuration_path, configuration_role)
    except BaseException as completion_error:
        if failure is None:
            raise
        if configuration_path is not None:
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


def _limits_from_interface(arguments: _NativeArguments) -> dict[str, Any]:
    path = _option(arguments, "-LimitsPath")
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
