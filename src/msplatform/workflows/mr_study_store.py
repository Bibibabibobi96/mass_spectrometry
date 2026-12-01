"""Store owners for independent MR analytic and native study controllers."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from functools import partial
from importlib.resources import files
import json
import math
import os
from pathlib import Path
from typing import Any, Iterable, Mapping, Sequence

from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext, default_host_state_path, default_simion_executable
from msplatform.execution.owner import (
    recover_store_stage,
    run_managed_stage,
    standalone_native_store,
)
from msplatform.execution.process_observation import run_observed_process
from msplatform.execution.retention import classify_file
from msplatform.execution.run_session import RunSession
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import (
    file_record,
    record_path,
    require_completed_terminal_publication,
)
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.storage import ArtifactStore

_PROJECT = "multi_reflection_tof"
_OPERATION = "mr_study_action"
_SCIPY_STUDIES = {"mirror_l0_l1_candidate", "mirror_exact_k_operating_point", "dual_stripe_operating_seed"}
_RUN_ID_SUFFIXES = {
    "mirror_l0_l1_candidate": "mirror-l0-l1-family",
    "mirror_exact_k_operating_point": "mirror-exact-k-operating-point",
    "dual_stripe_operating_seed": "dual-stripe-operating-seed",
    "mirror_fixed_grid_voltage_correction": "mrtof-fixed-grid-voltage-correction",
    "single_center_timestep_convergence": "mrtof-single-center-timestep-convergence",
    "freeze_bunch_pulse_schedule": "mrtof-bunch-pulse-schedule",
    "ip_prism_distance_study": "ip-prism-distance-study",
    "resolved_cad_export": "mrtof-resolved-cad-export",
}
_MODES = {
    "mirror_l0_l1_candidate": "analytic_mirror_l0_l1_candidate",
    "mirror_exact_k_operating_point": "analytic_mirror_exact_k_operating_point",
    "dual_stripe_operating_seed": "dual_stripe_paper_theory_instance_seed",
    "mirror_fixed_grid_voltage_correction": "fixed_grid_multifidelity_voltage_correction",
    "single_center_timestep_convergence": "single_center_timestep_convergence",
    "freeze_bunch_pulse_schedule": "bunch_global_pulse_schedule_freeze",
    "ip_prism_distance_study": "ip_prism_distance_study",
    "resolved_cad_export": "resolved_engineering_cad_export",
}
_CAD_SWITCHES = ("CheckOnly", "Smoke", "Approved", "InspectMachiningHoles", "OmitMountingHoles",
                 "ConnectedStepContacts", "FrozenMirrorPose")
_CAD_TEXT_OPTIONS = ("SmokePart", "ReuseCadRunPath", "OriginalStripeRunPath", "StripePoseRunPath",
                     "PublishCadRunPath", "EnglishOverviewPath", "OverviewManifestPath",
                     "MachiningHoleAuditRunPath", "ElectricalStepCadRunPath", "IndividualStepDeliveryRunPath")


def _study_mode(study: str, arguments: Mapping[str, Any]) -> str:
    if study == "resolved_cad_export":
        if arguments.get("PublishCadRunPath"):
            return "validated_engineering_cad_publication"
        if arguments.get("InspectMachiningHoles"):
            return "original_stripe_machining_feature_inventory"
        return "resolved_engineering_cad_export"
    if study != "dual_stripe_operating_seed":
        return _MODES[study]
    selected = [name for name in ("ExistingOperatingSeedManifest", "MirrorRunManifest",
                                  "ExactKRunManifest", "FixedGridRunManifest") if arguments.get(name)]
    if len(selected) != 1:
        raise ValueError("Dual-Stripe study requires exactly one scientific input mode")
    return {
        "ExistingOperatingSeedManifest": "fixed_stripe_parameter_authority",
        "MirrorRunManifest": "dual_stripe_paper_theory_instance_seed",
        "ExactKRunManifest": "dual_stripe_exact_k_downstream_seed",
        "FixedGridRunManifest": "dual_stripe_fixed_grid_native_downstream_seed",
    }[selected[0]]


def _read(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _resource(name: str) -> Path:
    return Path(str(files("msplatform.workflows").joinpath("resources/" + name))).resolve(strict=True)


def _request(path: Path) -> dict[str, Any]:
    value = _read(path)
    if not isinstance(value, dict) or set(value) - {"run_id", "arguments", "committed_new_bytes"}:
        raise ValueError("MR study request accepts only run_id, arguments and committed_new_bytes")
    arguments = value.get("arguments")
    if not isinstance(arguments, dict) or any(not isinstance(name, str) or not name for name in arguments):
        raise ValueError("MR study arguments must be a string-keyed object")
    forbidden = {"WorkspaceRoot", "ArtifactRoot", "PythonExe", "RunId", "PackagePath"} & set(arguments)
    if forbidden:
        raise ValueError("MR study execution context is owned by the Store entry: " + ", ".join(sorted(forbidden)))
    run_id = value.get("run_id")
    if run_id is not None and (not isinstance(run_id, str) or not run_id):
        raise ValueError("MR study run_id must be a nonempty string")
    committed = value.get("committed_new_bytes")
    if committed is not None and (type(committed) is not int or committed <= 0):
        raise ValueError("MR study committed_new_bytes must be a positive integer")
    return value


def _argument_values(value: Any) -> Iterable[Any]:
    if isinstance(value, Mapping):
        for item in value.values():
            yield from _argument_values(item)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _argument_values(item)
    else:
        yield value


def _hold(stack: ExitStack, path: Path) -> dict[str, Any]:
    path = path.resolve(strict=True)
    record = file_record(path, "required_evidence")
    stack.enter_context(guarded_file_identity(
        path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
    return record


def _guard_terminal_manifest(stack: ExitStack, path: Path, *,
                             allowed_statuses: tuple[str, ...] = ("success",)) -> dict[str, Any]:
    _hold(stack, path)
    require_completed_terminal_publication(path)
    document = _read(path)
    if not isinstance(document, dict) or document.get("status") not in allowed_statuses:
        raise ValueError("MR study source has an unsupported terminal status: " + str(path))
    if document.get("run_id") != path.parent.name:
        raise ValueError("MR study source run identity differs: " + str(path))
    config_record = document.get("run_config")
    if isinstance(config_record, Mapping):
        config_path = record_path(config_record, base_dir=path.parent)
        if config_path != path.parent / "run_config.json":
            raise ValueError("MR study source config path differs: " + str(path))
        stack.enter_context(guarded_file_identity(
            config_path, expected_bytes=config_record["bytes"], expected_sha256=config_record["sha256"]))
    return document


def _validate_required_inputs(study: str, arguments: Mapping[str, Any]) -> None:
    required = {
        "mirror_exact_k_operating_point": ("MirrorRunManifest",),
        "mirror_fixed_grid_voltage_correction": ("CoarseRefinementRunPath", "FixedGridRunPath"),
        "single_center_timestep_convergence": ("RunManifestPaths",),
        "freeze_bunch_pulse_schedule": ("BunchSourceRunManifest", "StaticPilotRunManifest",
                                         "PilotTrialReceiptPath", "PilotLogPath"),
        "ip_prism_distance_study": ("ContractPath",),
        "resolved_cad_export": ("FieldRunPath", "AssemblyRunPath"),
    }.get(study, ())
    for name in required:
        value = arguments.get(name)
        if not value:
            raise ValueError("MR study requires its scientific input: " + name)
        for item in value if isinstance(value, list) else [value]:
            Path(item).resolve(strict=True)
    if arguments.get("ContractPath"):
        Path(arguments["ContractPath"]).resolve(strict=True)
    if study == "dual_stripe_operating_seed":
        selected = [arguments[name] for name in ("ExistingOperatingSeedManifest", "MirrorRunManifest",
                                                  "ExactKRunManifest", "FixedGridRunManifest") if arguments.get(name)]
        if len(selected) != 1:
            raise ValueError("Dual-Stripe study requires exactly one scientific input")
        Path(selected[0]).resolve(strict=True)
    if study == "single_center_timestep_convergence":
        manifests = arguments["RunManifestPaths"]
        if not isinstance(manifests, list) or len(manifests) != 3 or len({str(Path(path).resolve()) for path in manifests}) != 3:
            raise ValueError("Single-centre convergence requires three distinct source manifests")
    if study == "mirror_fixed_grid_voltage_correction":
        if bool(arguments.get("SourceCorrectionRunPath")) != bool(arguments.get("SecantFixedGridRunPath")):
            raise ValueError("Fixed-grid source correction and secant runs must be supplied together")
        if arguments.get("SourceCorrectionRunPath") and arguments.get("GammaGradientSourceRunPath"):
            raise ValueError("Fixed-grid secant and one-point gradient sources are mutually exclusive")
    if study == "freeze_bunch_pulse_schedule":
        guard = arguments.get("GuardUs")
        if isinstance(guard, bool) or not isinstance(guard, (int, float)) or not math.isfinite(guard) or guard < 0:
            raise ValueError("Bunch pulse GuardUs must be a finite nonnegative number")
        pulse_off = arguments.get("PulseOffTimeUs")
        if pulse_off is not None and (isinstance(pulse_off, bool) or not isinstance(pulse_off, (int, float))
                                      or not math.isfinite(pulse_off)):
            raise ValueError("Bunch pulse PulseOffTimeUs must be finite")
    if study == "resolved_cad_export":
        if not arguments.get("CheckOnly") and not arguments.get("Approved"):
            raise ValueError("Actual CAD export or publication requires Approved")
        if arguments.get("ExchangeFormat", "step") not in {"step", "parasolid"}:
            raise ValueError("CAD ExchangeFormat must be step or parasolid")


def _source_records(stack: ExitStack, arguments: Mapping[str, Any]) -> list[dict[str, Any]]:
    records = []
    seen = set()
    for value in _argument_values(arguments):
        if not isinstance(value, (str, os.PathLike)) or not value:
            continue
        path = Path(value)
        if path.is_dir() and (path / "run_manifest.json").is_file():
            path = path / "run_manifest.json"
        if not path.is_file():
            continue
        resolved = path.resolve()
        if resolved in seen:
            continue
        seen.add(resolved)
        if path.name == "run_manifest.json" or path.name.endswith("_manifest.json"):
            _guard_terminal_manifest(stack, path)
            records.append(file_record(path, "required_evidence"))
        else:
            records.append(_hold(stack, path))
    return records


def _guard_manifest_path(stack: ExitStack, manifest_path: Path, target: Path) -> dict[str, Any]:
    manifest_path = manifest_path.resolve(strict=True)
    target = target.resolve(strict=True)
    manifest = _read(manifest_path)
    matches = [record for record in manifest.get("outputs", []) if isinstance(record, Mapping)
               and record_path(record, base_dir=manifest_path.parent) == target]
    if len(matches) != 1:
        raise ValueError("MR source output is not uniquely manifest-bound: " + str(target))
    expected = matches[0]
    stack.enter_context(guarded_file_identity(target, expected_bytes=expected["bytes"],
                                              expected_sha256=expected["sha256"]))
    return file_record(target, "required_evidence")


def _guard_manifest_output(stack: ExitStack, manifest_path: Path, relative: str) -> dict[str, Any]:
    return _guard_manifest_path(stack, manifest_path, manifest_path.parent / relative)


def _ip_author(arguments: Mapping[str, Any]) -> dict[str, Any]:
    author = _read(Path(arguments["ContractPath"]).resolve(strict=True))
    if not isinstance(author, dict) or author.get("role") == "ip_prism_recorded_aperture_comparison":
        raise ValueError("Recorded aperture comparison is analysis-only and has no native Store stage")
    committed = author.get("committed_new_bytes")
    if type(committed) is not int or committed <= 0:
        raise ValueError("IP/Prism study requires a positive author committed_new_bytes")
    return author


def _guard_ip_sources(stack: ExitStack, arguments: Mapping[str, Any]) -> list[dict[str, Any]]:
    from msplatform.results.mr_reference import verified_reference
    author = _ip_author(arguments)
    records = []
    references = author.get("references", {})
    if isinstance(references, Mapping):
        for reference in references.values():
            if not isinstance(reference, Mapping):
                raise ValueError("IP/Prism source reference must be an object")
            run = Path(reference["run"]).resolve(strict=True)
            manifest_path = run / "run_manifest.json"
            records.append(_hold(stack, manifest_path))
            require_completed_terminal_publication(manifest_path)
            selected = verified_reference(run, reference["relative"],
                required_status=reference.get("required_status", "success"))
            records.append(_hold(stack, selected))
            manifest = _read(manifest_path)
            config_record = manifest.get("run_config")
            if isinstance(config_record, Mapping):
                config_path = record_path(config_record, base_dir=run)
                stack.enter_context(guarded_file_identity(config_path,
                    expected_bytes=config_record["bytes"], expected_sha256=config_record["sha256"]))
    source_runs = []
    if author.get("role") == "ip_prism_local_replay_package":
        source_runs.extend(case["source_run"] for case in author.get("cases", []))
    if author.get("role") == "ip_prism_contour_focus_experiment":
        source_runs.extend(source["source_run"] for source in author.get("field_sources", {}).values()
                           if source.get("action") == "reuse")
    for value in source_runs:
        run = Path(value).resolve(strict=True)
        manifest_path = run / "run_manifest.json"
        records.append(_hold(stack, manifest_path))
        require_completed_terminal_publication(manifest_path)
        manifest = _read(manifest_path)
        config_record = manifest.get("run_config")
        if isinstance(config_record, Mapping):
            config_path = record_path(config_record, base_dir=run)
            stack.enter_context(guarded_file_identity(config_path,
                expected_bytes=config_record["bytes"], expected_sha256=config_record["sha256"]))
    return records


def _cad_commitment(arguments: Mapping[str, Any]) -> int:
    if not arguments.get("PublishCadRunPath"):
        return 536870912
    publish = Path(arguments["PublishCadRunPath"]).resolve(strict=True)
    zip_path = publish / ("mrtof_step_delivery.zip" if (publish / "mrtof_step_delivery.zip").is_file()
                          else "mrtof_cad_delivery.zip")
    return 2 * zip_path.resolve(strict=True).stat().st_size + 16777216


def _guard_cad_sources(stack: ExitStack, arguments: Mapping[str, Any]) -> list[dict[str, Any]]:
    records = []
    successful = ("FieldRunPath", "AssemblyRunPath", "OriginalStripeRunPath", "StripePoseRunPath",
                  "MachiningHoleAuditRunPath", "PublishCadRunPath", "ElectricalStepCadRunPath",
                  "IndividualStepDeliveryRunPath")
    for name in successful:
        if not arguments.get(name):
            continue
        manifest = Path(arguments[name]) / "run_manifest.json"
        _guard_terminal_manifest(stack, manifest)
        records.append(file_record(manifest, "required_evidence"))
    if arguments.get("ReuseCadRunPath"):
        manifest = Path(arguments["ReuseCadRunPath"]) / "run_manifest.json"
        _guard_terminal_manifest(stack, manifest, allowed_statuses=("success", "failed"))
        records.append(file_record(manifest, "required_evidence"))
    field = Path(arguments["FieldRunPath"]) / "run_manifest.json"
    assembly = Path(arguments["AssemblyRunPath"]) / "run_manifest.json"
    records.append(_guard_manifest_output(stack, field, "inputs/resolved_geometry.json"))
    records.append(_guard_manifest_output(stack, field, "inputs/frozen_input.json"))
    records.append(_guard_manifest_output(stack, assembly, "results/two_prism_trial_materialization.json"))
    if arguments.get("OriginalStripeRunPath"):
        original = Path(arguments["OriginalStripeRunPath"]) / "run_manifest.json"
        pose = Path(arguments["StripePoseRunPath"]) / "run_manifest.json"
        for manifest, relative in ((original, "inputs/curve_contract.json"),
                                   (original, "results/native_geometry.json"),
                                   (pose, "results/native_geometry.json"),
                                   (pose, "inputs/child_pose.json"),
                                   (pose, "inputs/current_frame.json")):
            records.append(_guard_manifest_output(stack, manifest, relative))
    if arguments.get("MachiningHoleAuditRunPath"):
        audit = Path(arguments["MachiningHoleAuditRunPath"]) / "run_manifest.json"
        records.append(_guard_manifest_output(stack, audit, "machining_hole_inventory.json"))
        records.append(_guard_manifest_output(stack, audit, "inputs/resolved_geometry.json"))
    if arguments.get("PublishCadRunPath"):
        publish = Path(arguments["PublishCadRunPath"])
        manifest = publish / "run_manifest.json"
        records.append(_guard_manifest_output(stack, manifest, "cad_validation.json"))
        zip_path = publish / ("mrtof_step_delivery.zip" if (publish / "mrtof_step_delivery.zip").is_file()
                              else "mrtof_cad_delivery.zip")
        records.append(_guard_manifest_path(stack, manifest, zip_path))
    if arguments.get("ElectricalStepCadRunPath"):
        electrical = Path(arguments["ElectricalStepCadRunPath"]) / "run_manifest.json"
        records.append(_guard_manifest_output(stack, electrical, "cad_parts_plan.json"))
    for name in ("EnglishOverviewPath", "OverviewManifestPath"):
        if arguments.get(name):
            records.append(_hold(stack, Path(arguments[name])))
    return records


def _study_source_records(stack: ExitStack, study: str,
                          arguments: Mapping[str, Any]) -> list[dict[str, Any]]:
    records = [] if study == "resolved_cad_export" else _source_records(stack, arguments)
    if study == "single_center_timestep_convergence":
        for value in arguments["RunManifestPaths"]:
            manifest = Path(value)
            for relative in ("summary.json", "results/two_prism_trial_materialization.json",
                             "results/two_prism_trial_observation.json", "logs/native_two_prism_flight.log"):
                records.append(_guard_manifest_output(stack, manifest, relative))
    elif study == "freeze_bunch_pulse_schedule":
        source = Path(arguments["BunchSourceRunManifest"])
        pilot = Path(arguments["StaticPilotRunManifest"])
        records.append(_guard_manifest_output(stack, source, "results/bunch_source_receipt.json"))
        records.append(_guard_manifest_path(stack, pilot, Path(arguments["PilotTrialReceiptPath"])))
        records.append(_guard_manifest_path(stack, pilot, Path(arguments["PilotLogPath"])))
    elif study == "mirror_fixed_grid_voltage_correction":
        selections = {
            "CoarseRefinementRunPath": (
                "results/real_3d_mirror_l1_continuous_refinement.json",
                "inputs/real_3d_mirror_l0_voltage_family.json",
                "inputs/real_3d_mirror_axis_response_basis.csv",
                "inputs/real_3d_mirror_l1_response_basis.csv",
                "inputs/mirror_l1_response_sampling_plan.json"),
            "FixedGridRunPath": (
                "results/mirror_period_probe_contract.json",
                "results/mirror_real_field_period_comparison.json",
                "results/fixed_operating_field_l1.json",
                "inputs/simion_candidate_two_zone.json"),
            "NativeL1RunPath": (
                "results/native_transverse_l1.json",
                "results/native_transverse_l1_probe_contract.json"),
            "GammaGradientSourceRunPath": (
                "results/fixed_grid_multifidelity_voltage_correction.json",),
            "SourceCorrectionRunPath": (
                "results/fixed_grid_multifidelity_voltage_correction.json",),
            "SecantFixedGridRunPath": (
                "results/fixed_grid_voltage_point.json",
                "results/mirror_period_probe_contract.json",
                "results/mirror_real_field_period_comparison.json",
                "results/fixed_operating_field_l1.json",
                "inputs/simion_candidate_two_zone.json"),
        }
        for name, relatives in selections.items():
            if not arguments.get(name):
                continue
            manifest = Path(arguments[name]) / "run_manifest.json"
            for relative in relatives:
                records.append(_guard_manifest_output(stack, manifest, relative))
            if name == "SecantFixedGridRunPath":
                for relative in ("results/native_transverse_l1.json",
                                 "results/native_transverse_l1_probe_contract.json"):
                    if (manifest.parent / relative).is_file():
                        records.append(_guard_manifest_output(stack, manifest, relative))
    elif study == "ip_prism_distance_study":
        records.extend(_guard_ip_sources(stack, arguments))
    elif study == "resolved_cad_export":
        records.extend(_guard_cad_sources(stack, arguments))
    return list({str(Path(record["path"]).resolve()): record for record in records}.values())


def _declare_payload(session: RunSession) -> list[Path]:
    for path in session.artifact_run_dir.rglob("*"):
        if path.is_file() and path.name != "run_manifest.json" and str(path) not in session.file_roles:
            session.declare_file(path, classify_file(path))
    config = _read(session.run_config)
    inputs = set()
    for value in config.get("inputs", {}).values():
        if isinstance(value, Mapping) and "path" in value:
            inputs.add(record_path(value, base_dir=session.artifact_run_dir))
        elif isinstance(value, str):
            path = Path(value)
            inputs.add(path.resolve() if path.is_absolute() else (session.artifact_run_dir / value).resolve())
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, Mapping) and "path" in item:
                    inputs.add(record_path(item, base_dir=session.artifact_run_dir))
                elif isinstance(item, str):
                    path = Path(item)
                    inputs.add(path.resolve() if path.is_absolute() else (session.artifact_run_dir / path).resolve())
    return [path for path in session.artifact_run_dir.rglob("*")
            if path.is_file() and path.name not in {"run_config.json", "run_manifest.json"}
            and path.resolve() not in inputs]


def _restore_owner_inputs(session: RunSession) -> None:
    config = _read(session.run_config)
    inputs = config.setdefault("inputs", {})
    required = {"execution_request": str(session.execution_request),
                "capacity_policy": str(session.artifact_run_dir / "inputs/capacity_policy.json")}
    if all(inputs.get(name) == value for name, value in required.items()):
        return
    inputs.update(required)
    write_json_atomic(session.run_config, config)


def _action_arguments(study: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    if study != "resolved_cad_export":
        return dict(arguments)
    return dict(arguments, **{name: arguments.get(name, False) for name in _CAD_SWITCHES},
                **{name: arguments.get(name, "") for name in _CAD_TEXT_OPTIONS},
                ExchangeFormat=arguments.get("ExchangeFormat") or "step")


def _execute(session: RunSession, *, study: str, script: Path, request_path: Path,
             request_record: Mapping[str, Any], arguments: Mapping[str, Any],
             limits: Mapping[str, Any], source_records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    package = session.declare_file(session.input_dir / "mr_study_package.json", "required_evidence")
    write_json_atomic(package, dict(
        schema_version=1, role="mr_store_study_package", study=study, run_id=session.run_id,
        workspace_root=str(session.context.workspace), artifact_root=str(session.artifact_root),
        python_exe=str(session.context.python_executable), simion_exe=str(session.context.tools.get("simion", "")),
        artifact_run_dir=str(session.artifact_run_dir), run_dir=str(session.run_dir),
        input_dir=str(session.input_dir), result_dir=str(session.result_dir), log_dir=str(session.log_dir),
        run_config=str(session.run_config), summary=str(session.artifact_run_dir / "summary.json"),
        arguments=_action_arguments(study, arguments)))
    session.add_input("mr_study_package", file_record(package, "required_evidence"))
    records = [file_record(script, "required_evidence"), request_record,
               file_record(package, "required_evidence"), *source_records]
    unique = list({str(Path(record["path"]).resolve()): record for record in records}.values())
    process_failure = None
    try:
        try:
            session.run_process(_OPERATION, executable=session.context.powershell_executable,
                arguments=["-NoLogo", "-NoProfile", "-NonInteractive", "-File", str(script),
                           "-PackagePath", str(package)],
                role="SIMION" if study == "ip_prism_distance_study" else "GATE",
            stage=("pa_refine" if study == "ip_prism_distance_study" else
                   ("cad_delivery_publication" if arguments.get("PublishCadRunPath") else "cad_export")
                   if study == "resolved_cad_export" else "theory_compute"),
            limits=limits, immutable_input_records=unique)
        except BaseException as failure:
            process_failure = failure
            raise
        finally:
            try:
                _restore_owner_inputs(session)
            except BaseException as secondary:
                if process_failure is None:
                    raise
                process_failure.add_note(f"MR owner input restoration failed: {secondary!r}")
        summary_path = session.artifact_run_dir / "summary.json"
        summary = _read(summary_path)
        if not isinstance(summary, dict) or not isinstance(summary.get("status"), str) or not summary["status"]:
            raise ValueError("MR scientific action did not publish its terminal scientific summary")
        if summary["status"] != "success":
            summary = dict(summary, scientific_status=summary["status"])
        outputs = _declare_payload(session)
        return dict(status="success", summary=summary, output_paths=outputs,
            required_output_paths=[summary_path], retention_preserve_paths=[], manifest_extra_fields={})
    except BaseException as failure:
        if failure is process_failure:
            for stream in ("stdout", "stderr"):
                log = session.artifact_run_dir / f"logs/operation_0001.{stream}.log"
                if log.is_file():
                    failure.add_note(f"MR action {stream}: " + log.read_text(
                        encoding="utf-8", errors="replace")[-4000:])
        try:
            failure.failure_output_paths = _declare_payload(session)
        except BaseException as secondary:
            failure.add_note(f"MR failure evidence selection failed: {secondary!r}")
        raise


def _check_cad(context: ExecutionContext, *, artifact_store: ArtifactStore, script: Path,
               run_id: str, arguments: Mapping[str, Any]) -> dict[str, Any]:
    import tempfile
    with tempfile.TemporaryDirectory(prefix="mr-cad-check-") as directory:
        root = Path(directory)
        package = root / "package.json"
        write_json_atomic(package, dict(schema_version=1, role="mr_store_study_package",
            study="resolved_cad_export", run_id=run_id, workspace_root=str(context.workspace),
            artifact_root=str(artifact_store.root), python_exe=str(context.python_executable),
            simion_exe=str(context.tools.get("simion", "")), artifact_run_dir=str(root / "check-run"),
            run_dir=str(root / "check-run"), input_dir=str(root / "inputs"),
            result_dir=str(root / "results"), log_dir=str(root / "logs"),
            run_config=str(root / "run_config.json"), summary=str(root / "summary.json"),
            arguments=_action_arguments("resolved_cad_export", arguments)))
        completed, _ = run_observed_process([str(context.powershell_executable), "-NoLogo", "-NoProfile",
            "-NonInteractive", "-File", str(script), "-PackagePath", str(package)],
            cwd=context.workspace, stdout=root / "stdout.log", stderr=root / "stderr.log",
            hard_deadline_seconds=300, hard_deadline_action="terminate_process_tree")
        stdout = (root / "stdout.log").read_text(encoding="utf-8", errors="replace")
        stderr = (root / "stderr.log").read_text(encoding="utf-8", errors="replace")
    if stdout:
        print(stdout, end="")
    if stderr:
        print(stderr, end="")
    if completed.returncode != 0:
        raise RuntimeError("CAD physical input preflight failed; see its captured stdout/stderr")
    return dict(status="success", role="mr_cad_check_only", run_id=run_id,
                store_run_created=False, marker="MRTOF_CAD_CHECK_ONLY=PASS")


def _annotate_failure(failure: BaseException, scope: Mapping[str, Any] | None) -> None:
    if scope is None:
        return
    failure.add_note("MR Store run_id: " + str(scope["parent_run_id"]))
    for asset_id in scope["produced"]:
        failure.add_note("MR native stage asset_id: " + str(asset_id))


def _study_software(study: str, arguments: Mapping[str, Any]) -> list[str]:
    if study == "ip_prism_distance_study":
        return ["SIMION 2020", "Python 3.11"]
    if study == "resolved_cad_export":
        return ["Python 3.11"] if arguments.get("PublishCadRunPath") else ["SolidWorks 2022"]
    return ["Python 3.11", "SciPy"] if study in _SCIPY_STUDIES else ["Python 3.11"]


def _study_completion_api(study: str):
    if study == "ip_prism_distance_study":
        from msplatform.backends.simion import native_completion
        return lambda: native_completion
    return no_particle_batch_completion_api


def run_mr_study(context: ExecutionContext, *, artifact_store: ArtifactStore, study: str,
                 request_path: Path) -> dict[str, Any]:
    """Run one independent MR study under its explicit Store and source guards."""
    if study not in _MODES:
        raise ValueError("Unsupported independent MR study: " + study)
    request_path = Path(request_path).resolve(strict=True)
    request_record = file_record(request_path, "required_evidence")
    with ExitStack() as guards:
        guards.enter_context(guarded_file_identity(
            request_path, expected_bytes=request_record["bytes"], expected_sha256=request_record["sha256"]))
        request = _request(request_path)
        arguments = request["arguments"]
        _validate_required_inputs(study, arguments)
        source_records = _study_source_records(guards, study, arguments)
        stage, policy = read_stage_policy(context, "mr_" + study)
        if study == "ip_prism_distance_study":
            simion = context.tools.get("simion")
            if simion is None or not simion.is_file():
                raise ValueError("IP/Prism study requires an explicit available SIMION executable")
            author_commitment = _ip_author(arguments)["committed_new_bytes"]
            if request.get("committed_new_bytes", author_commitment) != author_commitment:
                raise ValueError("IP/Prism reservation must equal its author commitment")
            committed = author_commitment
        elif study == "resolved_cad_export":
            committed = _cad_commitment(arguments)
            if request.get("committed_new_bytes", committed) != committed:
                raise ValueError("CAD reservation is derived from its export/publication scope")
        else:
            committed = request.get("committed_new_bytes", stage["limits"]["transient_run_directory_bytes"])
        if committed > stage["limits"]["transient_run_directory_bytes"]:
            raise ValueError("MR study reservation exceeds its selected stage budget")
        mode = _study_mode(study, arguments)
        run_id = request.get("run_id")
        if run_id is None:
            if study in {"ip_prism_distance_study", "resolved_cad_export"}:
                raise ValueError("This MR study requires an explicit run_id")
            from datetime import datetime
            suffix = _RUN_ID_SUFFIXES[study]
            if arguments.get("ExactKRunManifest"):
                suffix = "dual-stripe-exact-k-operating-seed"
            elif arguments.get("FixedGridRunManifest"):
                suffix = "dual-stripe-fixed-grid-operating-seed"
            elif arguments.get("ExistingOperatingSeedManifest"):
                suffix = "fixed-stripe-parameter-authority"
            run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + f"__analysis__python__{suffix}"
        script = _resource(study + "_action.ps1")
        if study == "resolved_cad_export" and arguments.get("CheckOnly"):
            return _check_cad(context, artifact_store=artifact_store, script=script,
                              run_id=run_id, arguments=arguments)
        scope = None
        try:
            with standalone_native_store(artifact_store, task_key="mr-study:" + run_id,
                                         budget=committed) as scope:
                try:
                    result = run_managed_stage(context, artifact_store=artifact_store,
                        descriptor=dict(project=_PROJECT, mode=mode, software=_study_software(study, arguments)),
                        run_id=run_id, payload=dict(workflow=mode, study=study),
                        committed_new_bytes=committed,
                        commitment_inputs=[policy, request_record, file_record(script, "required_evidence"), *source_records],
                        retention=stage["artifact_retention"], expected_operation_ids=(_OPERATION,),
                        operation_dependencies={}, action=partial(_execute, study=study, script=script,
                            request_path=request_path, request_record=request_record, arguments=arguments,
                            limits=stage["limits"], source_records=source_records),
                        action_record=file_record(Path(__file__).resolve(), "required_evidence"),
                        completion_api=_study_completion_api(study), use_short_execution_path=True)
                    scope["reported_status"] = result["status"]
                except BaseException as failure:
                    scope["reported_status"] = "failed"
                    _annotate_failure(failure, scope)
                    raise
        except BaseException as failure:
            _annotate_failure(failure, scope)
            raise
        return dict(result, run_id=run_id, store_run_id=scope["parent_run_id"],
                    store_run_path=str(scope["published_path"]),
                    native_stage_asset_ids=list(scope["produced"]))


def run_target_operating_point_chain(context: ExecutionContext, *, artifact_store: ArtifactStore,
                                     request_path: Path) -> dict[str, Any]:
    """Run exact-K then dual-Stripe inversion through their two Store owners."""
    from datetime import datetime
    import re
    import tempfile

    request_path = Path(request_path).resolve(strict=True)
    request_record = file_record(request_path, "required_evidence")
    with ExitStack() as guards:
        guards.enter_context(guarded_file_identity(
            request_path, expected_bytes=request_record["bytes"], expected_sha256=request_record["sha256"]))
        request = _request(request_path)
        arguments = request["arguments"]
        for name in ("AcceleratorComponentContractPath", "AcceleratorGeometryProfileId", "MirrorRunManifest"):
            if not arguments.get(name):
                raise ValueError("Target operating-point chain requires " + name)
        Path(arguments["AcceleratorComponentContractPath"]).resolve(strict=True)
        Path(arguments["MirrorRunManifest"]).resolve(strict=True)
        _source_records(guards, arguments)
        stamp = arguments.get("ChainStamp") or datetime.now().strftime("%Y%m%d_%H%M%S")
        if re.fullmatch(r"\d{8}_\d{6}(?:-[A-Za-z0-9][A-Za-z0-9_-]*)?", stamp) is None:
            raise ValueError("ChainStamp must be YYYYMMDD_HHMMSS with an optional safe suffix")
        contract = Path(arguments.get("ContractPath") or
            Path(str(files("msplatform.components.multi_reflection_tof")) / "simion_candidate_two_zone.json")).resolve(strict=True)
        exact_run_id = stamp + "__analysis__python__mirror-exact-k-operating-point"
        stripe_run_id = stamp + "__analysis__python__dual-stripe-exact-k-operating-seed"
        with tempfile.TemporaryDirectory(prefix="mr-target-chain-") as directory:
            exact_request = Path(directory) / "exact.json"
            exact_request.write_text(json.dumps({"run_id": exact_run_id, "arguments": {
                "MirrorRunManifest": arguments["MirrorRunManifest"], "ContractPath": str(contract)}}), encoding="utf-8")
            exact = run_mr_study(context, artifact_store=artifact_store,
                study="mirror_exact_k_operating_point", request_path=exact_request)
            stripe_request = Path(directory) / "stripe.json"
            stripe_request.write_text(json.dumps({"run_id": stripe_run_id, "arguments": {
                "AcceleratorComponentContractPath": arguments["AcceleratorComponentContractPath"],
                "AcceleratorGeometryProfileId": arguments["AcceleratorGeometryProfileId"],
                "ExactKRunManifest": exact["manifest"]["path"], "ContractPath": str(contract)}}), encoding="utf-8")
            stripe = run_mr_study(context, artifact_store=artifact_store,
                study="dual_stripe_operating_seed", request_path=stripe_request)
        exact_manifest = Path(exact["manifest"]["path"])
        stripe_manifest = Path(stripe["manifest"]["path"])
        exact_summary = _read(exact_manifest.parent / "summary.json")
        stripe_summary = _read(stripe_manifest.parent / "summary.json")
        baseline = _read(contract)
        target = float(baseline["nominal"]["target_drift_period_ratio"])
        return dict(status="success", qualification=stripe_summary["qualification"], contract=str(contract),
            target_drift_period_ratio=target,
            achieved_drift_period_ratio=exact_summary["selected_operating_point"]["calculated_td_over_t0"],
            target_half_oscillation_count=round(2.0 * target),
            exact_k_run_manifest=str(exact_manifest), stripe_run_manifest=str(stripe_manifest),
            mirror_energy_per_charge_v=exact_summary["selected_operating_point"]["energy_per_charge_v"],
            mirror_voltages_v=exact_summary["selected_operating_point"]["mirror_voltages_v"],
            stripe_biases_v=stripe_summary["selected_seed"]["stripe_biases_v"],
            next_gate=stripe_summary["next_gate"], exact_k_store_run_id=exact["store_run_id"],
            stripe_store_run_id=stripe["store_run_id"])


def recover_mr_study_stage(*, artifact_store: ArtifactStore, native_stage_asset_id: str,
                           context: ExecutionContext) -> dict[str, Any]:
    """Recover exactly one terminal MR stage without invoking scientific work."""
    if not isinstance(native_stage_asset_id, str) or not native_stage_asset_id.strip():
        raise ValueError("MR recovery requires an exact native stage asset ID")
    result = recover_store_stage(context, artifact_store=artifact_store,
        stage_asset_id=native_stage_asset_id, project=_PROJECT, modes=set(_MODES.values()))
    return dict(role="mr_study_native_stage_recovery", native_stage_asset_id=native_stage_asset_id,
                recovered=result["stage_recovered"])


def recover_mr_study_publication(*, artifact_store: ArtifactStore, store_run_id: str) -> dict[str, Any]:
    """Replay exactly one stopped MR Store parent publication."""
    if not isinstance(store_run_id, str) or not store_run_id.strip():
        raise ValueError("MR publication recovery requires an exact Store run ID")
    result = recover_store_stage(None, artifact_store=artifact_store,
        store_run_id=store_run_id, project=_PROJECT, modes=set(_MODES.values()))
    recovered = result["run_recovered"]
    return dict(role="mr_study_store_publication_recovery", store_run_id=store_run_id,
                recovered=recovered, run_path=str(artifact_store.inspect_run(store_run_id)))


def _default_stage_policy() -> Path:
    return Path(str(files("msplatform.components.multi_reflection_tof")
                .joinpath("config/mr_study_store_policy.json"))).resolve(strict=True)


def _context(args: argparse.Namespace) -> ExecutionContext:
    from msplatform.execution.resources import resource_path
    workspace = Path(args.workspace).absolute()
    simion = Path(args.simion_exe).absolute() if args.simion_exe else default_simion_executable()
    return ExecutionContext(workspace=workspace, python_executable=Path(args.python_exe).absolute(),
        powershell_executable=Path(args.powershell_exe).absolute(), tools={"simion": simion},
        host_state_path=Path(args.host_state_path).absolute() if args.host_state_path else default_host_state_path(workspace),
        policy_path=resource_path("host_resource_policy.json"),
        stage_policy_path=Path(args.stage_policy).absolute() if args.stage_policy else _default_stage_policy())


def _write_result(path: Path | None, result: Mapping[str, Any]) -> None:
    rendered = json.dumps(result, ensure_ascii=False, allow_nan=False, indent=2, default=str) + "\n"
    if path is not None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(rendered, encoding="utf-8", newline="\n")
    print(rendered, end="")


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    run = commands.add_parser("run")
    run.add_argument("--study", choices=sorted([*_MODES, "target_operating_point_chain"]), required=True)
    run.add_argument("--request", type=Path, required=True)
    recover_stage = commands.add_parser("recover-stage")
    recover_stage.add_argument("--native-stage-asset-id", required=True)
    recover_publication = commands.add_parser("recover-publication")
    recover_publication.add_argument("--store-run-id", required=True)
    for command in (run, recover_stage, recover_publication):
        command.add_argument("--store-root", type=Path, required=True)
        command.add_argument("--workspace", required=True)
        command.add_argument("--python-exe", required=True)
        command.add_argument("--powershell-exe", required=True)
        command.add_argument("--simion-exe")
        command.add_argument("--host-state-path")
        command.add_argument("--stage-policy", type=Path)
        command.add_argument("--output", type=Path)
    args = parser.parse_args(argv)
    context = _context(args)
    store = ArtifactStore(args.store_root.absolute())
    if args.action == "run" and args.study == "target_operating_point_chain":
        result = run_target_operating_point_chain(context, artifact_store=store, request_path=args.request)
    elif args.action == "run":
        result = run_mr_study(context, artifact_store=store, study=args.study, request_path=args.request)
    elif args.action == "recover-stage":
        result = recover_mr_study_stage(artifact_store=store,
            native_stage_asset_id=args.native_stage_asset_id, context=context)
    else:
        result = recover_mr_study_publication(artifact_store=store, store_run_id=args.store_run_id)
    _write_result(args.output, result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
