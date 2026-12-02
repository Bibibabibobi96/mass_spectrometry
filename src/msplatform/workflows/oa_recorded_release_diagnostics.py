"""Store-managed saved-asset exports and comparisons for recorded OA releases."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from functools import partial
import json
from pathlib import Path
import shutil

from msplatform.adapters.comsol.native_execution import (
    declare_runtime_files, freeze_native_sources, matlab_text, require_launcher_completion,
)
from msplatform.execution.artifact_naming import validate_run_id
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.native_source_guard import guard_formal_v1, guard_historical_run
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.retention import classify_file
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.manifest_records import file_record, record_path
from msplatform.storage import ArtifactStore
from msplatform.results.paired_source_mapping import read_paired_source_mapping

PROJECT = "single_reflection_oa_tof_mass_analyzer"
MODE = "recorded_release_cross_solver_diagnostics"
PARTICLE_IDS = (18, 52, 97)
OPERATIONS = (
    "particle_pairing", "comsol_axis_export", "comsol_trajectory_export",
    "simion_axis_export", "simion_vector_export", "comsol_vector_export",
    "axis_analysis", "vector_analysis", "trajectory_analysis",
)


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _declare_outputs(session, root: Path) -> list[Path]:
    paths = sorted(path for path in root.rglob("*") if path.is_file())
    for path in paths:
        if str(path.resolve()) not in session.file_roles:
            session.declare_file(path, classify_file(path))
    return paths


def _run_comsol(session, *, operation: str, driver: Path, script: Path, environment: dict[str, str],
                output: Path, report: Path, limits: dict) -> None:
    task = session.declare_file(session.input_dir / f"{operation}.m", "required_evidence")
    settings = "".join(f"setenv({matlab_text(name)},{matlab_text(value)});\n"
                       for name, value in environment.items())
    task.write_text(settings + "run(" + matlab_text(script) + ");\n", encoding="utf-8", newline="\n")
    bootstrap = session.declare_file(session.log_dir / f"{operation}.bootstrap.log", "required_evidence")
    completion = session.declare_file(session.log_dir / f"{operation}.launcher.json", "required_evidence")
    runtime = session.run_dir / "comsol_runtime" / operation
    runtime.mkdir(parents=True)
    host = json.dumps({name: str(getattr(session.context, name)) for name in
                       ("workspace", "python_executable", "host_state_path", "policy_path")})
    launcher = session.context.tools["comsol_launcher"]
    args = ["-NoProfile", "-File", str(driver),
        "-HostContextJson", host, "-WorkingDirectory", str(session.run_dir),
        "-ComsolLauncherPath", str(launcher), "-MatlabRootPath", str(session.context.tools["matlab_root"]),
        "-TaskScript", str(task), "-ReportPath", str(bootstrap), "-StartupAttempts", "1",
        "-RunId", session.run_id, "-RunDir", str(runtime), "-CompletionPath", str(completion)]
    immutable = [file_record(path, "required_evidence") for path in
                 (script, task, Path(environment["OATOF_COMSOL_MODEL_PATH"]))]
    if "OATOF_ACCELERATOR_SAMPLE_CSV" in environment:
        immutable.append(file_record(Path(environment["OATOF_ACCELERATOR_SAMPLE_CSV"]), "required_evidence"))
    try:
        session.run_process(operation, executable=session.context.powershell_executable, arguments=args,
            role="COMSOL", stage="saved_asset_export", limits=limits, immutable_input_records=immutable)
    finally:
        declare_runtime_files(session, runtime, bootstrap=bootstrap)
    require_launcher_completion(completion, session.run_id)
    if "STATUS=PASS" not in bootstrap.read_text(encoding="utf-8-sig") or not output.is_file():
        raise ValueError(operation + " did not produce its declared saved-asset export")


def _run_simion(session, *, operation: str, script: Path, environment: dict[str, str],
                output: Path, report: Path, limits: dict) -> None:
    session.declare_file(report, "required_evidence")
    session.run_process(operation, executable=Path(session.simion_executable),
        arguments=["--nogui", "lua", str(script)], role="SIMION", stage="saved_asset_export",
        limits=limits, environment=environment,
        immutable_input_records=[file_record(script, "required_evidence"),
                                 file_record(Path(environment["OATOF_FORMAL_IOB_PATH"]), "required_evidence")])
    if "STATUS=PASS" not in report.read_text(encoding="utf-8-sig") or not output.is_file():
        raise ValueError(operation + " did not produce its declared saved-asset export")


def _run_python(session, operation: str, module: str, arguments: list[str], limits: dict,
                inputs: list[Path], *, output: Path) -> None:
    try:
        session.run_process(operation, executable=session.context.python_executable,
            arguments=["-I", "-B", "-m", module, *arguments], role="GATE", stage="analysis",
            limits=limits, immutable_input_records=[file_record(path, "required_evidence") for path in inputs])
    except BaseException as failure:
        # Preserve partial evidence without replacing the actual child failure.
        try:
            _declare_outputs(session, output)
        except BaseException as declaration_failure:
            failure.add_note(f"Analysis output declaration failed: {declaration_failure!r}")
        raise
    _declare_outputs(session, output)


def _action(session, *, formal: dict, source: dict, science_root: Path, simion_executable: Path,
            stage_limits: dict) -> dict:
    session.simion_executable = str(simion_executable)
    records = {name: file_record(Path(value), "required_evidence") for name, value in formal.items()
               if Path(value).is_file()}
    records.update({name: file_record(Path(value), "required_evidence") for name, value in source.items()})
    records["simion_executable"] = file_record(simion_executable, "required_evidence")
    for name, record in records.items():
        session.add_input(name, record)
    formal_validation = _json(Path(formal["validation"]))
    resolved = session.declare_file(session.input_dir / "resolved_geometry.json", "required_evidence")
    shutil.copyfile(formal["resolved"], resolved)
    validation = session.declare_file(session.input_dir / "formal_validation.json", "required_evidence")
    shutil.copyfile(formal["validation"], validation)
    contract = _json(resolved)
    geometry, particle_source = contract["geometry_mm"], contract["particle_source"]
    launcher, matlab_records = freeze_native_sources(session, (
        "comsolstartup.m", "export_axis_field_profiles.m", "export_selected_particle_trajectories.m",
        "export_accelerator_vector_field_samples.m"))
    scripts = {name: launcher.parent.parent / "matlab" / name for name in (
        "export_axis_field_profiles.m", "export_selected_particle_trajectories.m",
        "export_accelerator_vector_field_samples.m")}
    simion_scripts = {}
    from msplatform.adapters.simion.resources import native_resource_path
    for name in ("export_axis_field_profiles.lua", "export_accelerator_vector_field_samples.lua"):
        target = session.declare_file(session.input_dir / name, "required_evidence")
        shutil.copyfile(native_resource_path(name), target)
        simion_scripts[name] = target
    runtime = session.run_dir / "simion_runtime"
    receipt = session.declare_file(session.input_dir / "recorded_release_simion_runtime_receipt.json", "required_evidence")
    from msplatform.adapters.simion.runtime_materialization import stage_verified_simion_runtime
    _, runtime_paths = stage_verified_simion_runtime(artifact_project_root=Path(formal["project_root"]),
        destination=runtime, receipt=receipt, project_id=PROJECT)
    for path in runtime_paths:
        session.declare_file(path, classify_file(path))
    iob = runtime / Path(formal_validation["simion"]["iob_artifact_relative_path"]).relative_to("formal/simion")
    if not iob.is_file():
        raise ValueError("staged Formal SIMION runtime lacks its selected IOB")
    session.add_input("recorded_release_simion_runtime_receipt", file_record(receipt, "required_evidence"))
    output, logs = session.result_dir, session.log_dir
    pairing = output / "particle_pairing"
    _run_python(session, "particle_pairing", "msplatform.workflows.oa_tof_design.single_reflection_analysis",
        ["compare", formal["comsol_csv"], formal["simion_csv"], "--mass", "524", "--output", str(pairing),
         "--left-label", "COMSOL", "--right-label", "SIMION", "--require-paired-particle-ids"],
        stage_limits, [Path(formal["comsol_csv"]), Path(formal["simion_csv"])], output=pairing)
    arrivals = pairing / "comparison_metrics.json"
    reference = _json(arrivals)["source_mapping_product"]
    read_paired_source_mapping(pairing, reference, expected_labels=("COMSOL", "SIMION"), columns=["particle_id"])
    arrivals_table = pairing / reference["path"]
    comsol_axis = session.declare_file(output / "comsol_axis_field.csv", "required_evidence")
    comsol_trajectory = session.declare_file(output / "comsol_selected_trajectories.csv", "required_evidence")
    common = {"OATOF_PROJECT_ROOT": str(science_root), "OATOF_COMSOL_MODEL_PATH": formal["model"]}
    _run_comsol(session, operation="comsol_axis_export", driver=launcher, script=scripts["export_axis_field_profiles.m"],
        environment={**common, "OATOF_RESOLVED_GEOMETRY_JSON": str(resolved),
                     "OATOF_TRAJECTORY_PARTICLE_IDS": ",".join(map(str, PARTICLE_IDS)),
                     "OATOF_COMSOL_FIELD_CSV": str(comsol_axis)},
        output=comsol_axis, report=logs / "comsol_axis_field.txt", limits=stage_limits)
    _run_comsol(session, operation="comsol_trajectory_export", driver=launcher, script=scripts["export_selected_particle_trajectories.m"],
        environment={**common, "OATOF_TRAJECTORY_PARTICLE_IDS": ",".join(map(str, PARTICLE_IDS)),
                     "OATOF_COMSOL_TRAJECTORY_CSV": str(comsol_trajectory)},
        output=comsol_trajectory, report=logs / "comsol_selected_trajectories.txt", limits=stage_limits)
    simion_axis = session.declare_file(output / "simion_axis_field.csv", "required_evidence")
    simion_vector = session.declare_file(output / "simion_accelerator_vector_field.csv", "required_evidence")
    simion_axis_report = logs / "simion_axis_field.txt"
    simion_vector_report = logs / "simion_accelerator_vector_field.txt"
    simion_common = {"OATOF_FORMAL_IOB_PATH": str(iob),
        "OATOF_ACCELERATOR_AXIS_X_MM": str(contract["coordinate_convention"]["accelerator_axis_x"]),
        "OATOF_REFLECTRON_AXIS_X_MM": str(contract["coordinate_convention"]["reflectron_axis"][0]),
        "OATOF_SOURCE_Z_MIN_MM": str(particle_source["center_z_mm"] - particle_source["size_z_mm"] / 2),
        "OATOF_SOURCE_Z_MAX_MM": str(particle_source["center_z_mm"] + particle_source["size_z_mm"] / 2),
        "OATOF_ACCELERATOR_SAMPLE_Z_MIN_MM": str(geometry["accelerator_repeller_z"] + 0.2),
        "OATOF_ACCELERATOR_SAMPLE_Z_MAX_MM": str(geometry["accelerator_grid2_z"] - 0.2),
        "OATOF_REFLECTRON_SAMPLE_Z_MIN_MM": str(geometry["L_flight"] + 0.25),
        "OATOF_REFLECTRON_SAMPLE_Z_MAX_MM": str(geometry["L_flight"] + geometry["L_reflectron"] - 0.25)}
    _run_simion(session, operation="simion_axis_export", script=simion_scripts["export_axis_field_profiles.lua"],
        environment={**simion_common, "OATOF_SIMION_FIELD_CSV": str(simion_axis),
                     "OATOF_SIMION_FIELD_REPORT": str(simion_axis_report)},
        output=simion_axis, report=simion_axis_report, limits=stage_limits)
    _run_simion(session, operation="simion_vector_export",
        script=simion_scripts["export_accelerator_vector_field_samples.lua"],
        environment={"OATOF_FORMAL_IOB_PATH": str(iob), "OATOF_ACCELERATOR_SAMPLE_CSV": str(comsol_trajectory),
                     "OATOF_SIMION_VECTOR_FIELD_CSV": str(simion_vector),
                     "OATOF_SIMION_VECTOR_FIELD_REPORT": str(simion_vector_report)},
        output=simion_vector, report=simion_vector_report, limits=stage_limits)
    comsol_vector = session.declare_file(output / "comsol_accelerator_vector_field.csv", "required_evidence")
    _run_comsol(session, operation="comsol_vector_export", driver=launcher, script=scripts["export_accelerator_vector_field_samples.m"],
        environment={**common, "OATOF_ACCELERATOR_SAMPLE_CSV": str(simion_vector),
                     "OATOF_COMSOL_VECTOR_FIELD_CSV": str(comsol_vector)},
        output=comsol_vector, report=logs / "comsol_accelerator_vector_field.txt", limits=stage_limits)
    axis_result, vector_result, trajectory_result = (output / name for name in
        ("axis_field", "accelerator_vector_field", "selected_trajectories"))
    _run_python(session, "axis_analysis", "msplatform.workflows.oa_tof_design.compare_field_profiles",
        [str(comsol_axis), str(simion_axis), "--output", str(axis_result), "--contract", str(resolved)],
        stage_limits, [comsol_axis, simion_axis, resolved], output=axis_result)
    _run_python(session, "vector_analysis", "msplatform.compute.vector_field_samples",
        [str(comsol_vector), str(simion_vector), "--output", str(vector_result)],
        stage_limits, [comsol_vector, simion_vector], output=vector_result)
    _run_python(session, "trajectory_analysis", "msplatform.workflows.oa_tof_design.compare_particle_trajectories",
        [str(comsol_trajectory), source["trace"], "--arrivals", str(arrivals),
         "--particle-ids", ",".join(map(str, PARTICLE_IDS)), "--output", str(trajectory_result),
         "--contract", str(resolved)], stage_limits, [comsol_trajectory, Path(source["trace"]), arrivals, arrivals_table, resolved], output=trajectory_result)
    summary = session.declare_file(session.run_dir / "summary.json", "required_evidence")
    summary.write_text(json.dumps({"schema_version": 1, "role": "oatof_recorded_release_cross_solver_diagnostics_summary",
        "status": "success", "source_recorded_release_run_id": formal_validation["run_id"],
        "particle_ids": list(PARTICLE_IDS), "solver_rerun": False, "recorded_release_modified": False,
        "results": {"axis_field": "results/axis_field/axis_field_metrics.json",
            "accelerator_vector_field": "results/accelerator_vector_field/accelerator_vector_field_metrics.json",
            "selected_trajectories": "results/selected_trajectories/trajectory_metrics.json"},
        "claim_limit": "Diagnostic comparison of frozen recorded-release assets; does not assign scientific qualification."},
        ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    outputs = [*_declare_outputs(session, output), *_declare_outputs(session, logs), summary, receipt]
    return {"status": "success", "summary": _json(summary), "output_paths": list(map(str, outputs)),
        "required_output_paths": list(map(str, outputs)), "retention_preserve_paths": [], "manifest_extra_fields": {}}


def run_cross_solver_diagnostics(context: ExecutionContext, *, artifact_store: ArtifactStore,
        artifact_project_root: Path, science_root: Path, run_id: str, simion_executable: Path,
        committed_new_bytes: int) -> dict:
    """Export frozen Formal assets without solving and publish one Store diagnostic."""
    if type(committed_new_bytes) is not int or committed_new_bytes <= 0:
        raise ValueError("cross-solver diagnostics requires a positive Store budget")
    validate_run_id(run_id)
    stage, policy = read_stage_policy(context, MODE, required_roles=("required_evidence", "solver_native_binary"))
    artifact_project_root = artifact_project_root.resolve(strict=True)
    science_root = science_root.resolve(strict=True)
    validation_path = science_root / "config/formal_validation.json"
    resolved_path = science_root / "config/resolved_geometry.json"
    validation = _json(validation_path)
    formal_root = artifact_project_root / "formal"
    asset_manifest_path = formal_root / "asset_manifest.json"
    asset_manifest_record = file_record(asset_manifest_path, "required_evidence")
    asset_manifest = _json(asset_manifest_path)
    selected = {"model": validation["comsol"]["formal_mph_artifact_relative_path"],
        "iob": validation["simion"]["iob_artifact_relative_path"],
        "comsol_csv": validation["comsol"]["particle_csv_artifact_relative_path"],
        "simion_csv": validation["simion"]["particle_csv_artifact_relative_path"]}
    roles = {name: [role for role, record in asset_manifest["assets"].items()
                    if record["path"] == relative.removeprefix("formal/")]
             for name, relative in selected.items()}
    if any(len(value) != 1 for value in roles.values()):
        raise ValueError("Formal diagnostic assets are not uniquely manifest bound")
    source_root = artifact_project_root / "runs" / validation["run_id"]
    source_manifest_record = file_record(source_root / "run_manifest.json", "required_evidence")
    source_manifest = _json(record_path(source_manifest_record))
    with ExitStack() as guards:
        _, assets = guards.enter_context(guard_formal_v1(asset_manifest_record, project_id=PROJECT,
            artifact_project_root=artifact_project_root,
            asset_roles=tuple(value[0] for value in roles.values())))
        expected = {"model": validation["comsol"]["formal_mph_sha256"],
            "iob": validation["simion"]["iob_sha256"],
            "comsol_csv": validation["comsol"]["particle_csv_sha256"],
            "simion_csv": validation["simion"]["particle_csv_sha256"]}
        formal = {name: str(assets[roles[name][0]]) for name in selected}
        for name, digest in expected.items():
            record = file_record(Path(formal[name]), "required_evidence")
            if record["sha256"].upper() != str(digest).upper():
                raise ValueError("Formal input identity differs from formal_validation.json: " + name)
        historical = guards.enter_context(guard_historical_run(source_manifest_record,
            expected_project=PROJECT, expected_mode=source_manifest.get("mode")))
        trace = historical.output("logs/simion_stdout.log")
        if "TRACE:" not in Path(trace["path"]).read_text(encoding="utf-8-sig"):
            raise ValueError("Formal SIMION source log does not contain sparse trajectory TRACE rows")
        formal.update(validation=str(validation_path), resolved=str(resolved_path),
                      project_root=str(artifact_project_root))
        source = {"manifest": str(record_path(source_manifest_record)), "trace": trace["path"]}
        with standalone_native_store(artifact_store, task_key="oa-recorded-release-diagnostics:" + run_id,
                budget=committed_new_bytes) as scope:
            result = run_managed_stage(context, artifact_store=artifact_store,
                descriptor={"project": PROJECT, "mode": MODE,
                            "software": ["COMSOL 6.4", "SIMION 2020", "Python 3.11"]}, run_id=run_id,
                payload={"source_recorded_release_run_id": validation["run_id"], "particle_ids": list(PARTICLE_IDS),
                         "solver_rerun": False}, committed_new_bytes=committed_new_bytes,
                commitment_inputs=[policy, asset_manifest_record, source_manifest_record,
                                   file_record(validation_path), file_record(resolved_path)],
                retention=stage["artifact_retention"], expected_operation_ids=OPERATIONS,
                operation_dependencies={"simion_vector_export": ["comsol_trajectory_export"],
                    "comsol_vector_export": ["simion_vector_export"],
                    "trajectory_analysis": ["particle_pairing", "comsol_trajectory_export"]},
                action=partial(_action, formal=formal, source=source, science_root=science_root,
                               simion_executable=simion_executable.resolve(strict=True), stage_limits=stage["limits"]),
                action_record=file_record(Path(__file__).resolve(), "required_evidence"),
                completion_api=no_particle_batch_completion_api, use_short_execution_path=True)
            scope["reported_status"] = result["status"]
    return {"run_directory": result["run_directory"], "summary": _json(Path(result["run_directory"]) / "summary.json"),
            "store_run_id": scope["parent_run_id"], "store_run_path": scope["published_path"],
            "store_stage_asset_id": scope["produced"][-1]}


def main() -> None:
    from msplatform.execution.context import execution_context_from_record
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-project-root", required=True, type=Path)
    parser.add_argument("--science-root", required=True, type=Path)
    parser.add_argument("--store-root", required=True, type=Path)
    parser.add_argument("--host-context", required=True, type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--simion-exe", required=True, type=Path)
    parser.add_argument("--reserve-bytes", required=True, type=int)
    args = parser.parse_args()
    result = run_cross_solver_diagnostics(execution_context_from_record(args.host_context),
        artifact_store=ArtifactStore(args.store_root), artifact_project_root=args.artifact_project_root,
        science_root=args.science_root, run_id=args.run_id, simion_executable=args.simion_exe,
        committed_new_bytes=args.reserve_bytes)
    print(f"CROSS_SOLVER_DIAGNOSTICS=PASS RUN_ID={args.run_id} STORE_RUN_ID={result['store_run_id']}")


if __name__ == "__main__":
    main()
