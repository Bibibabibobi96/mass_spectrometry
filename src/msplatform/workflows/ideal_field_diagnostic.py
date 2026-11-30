"""Store-managed 24-case OA ideal-field matrix using the original SIMION controls."""
from __future__ import annotations

import argparse
import csv
import json
from pathlib import Path
import shutil

from msplatform.contracts.field_intervention import (
    IDEAL_MATRIX_CASES as CASES, IDEAL_MATRIX_DISTRIBUTIONS as DISTRIBUTIONS,
)
from msplatform.analysis.detector_census import analyze_detector_census
from msplatform.backends.simion.detector_census import read_detector_census
from msplatform.execution.artifact_naming import validate_run_id
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.native_source_guard import guard_formal_v1
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.retention import classify_file
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.manifest_records import file_record
from msplatform.particle_release.dotnet_gaussian_box_ion11 import write_particle_source
from msplatform.storage import ArtifactStore

PROJECT = "single_reflection_oa_tof_mass_analyzer"
MODE = "simion_ideal_field_matrix"
OPERATIONS = ("geometry_validation", *(f"fly_{distribution}__{mode}" for distribution, mode, _ in CASES))


def _action(session, *, runtime: Path, simion_executable: Path, particle_count: int, seed: int,
            trajectory_quality: int, detector_radius_mm: float, limits: dict) -> dict:
    session.add_input("simion_executable", file_record(simion_executable, "required_evidence"))
    session.add_input("formal_simion_runtime_receipt",
                      file_record(session.input_dir / "formal_simion_runtime_receipt.json", "required_evidence"))
    verifier = Path(__file__).resolve().parent / "resources/verify_geometry_contract.ps1"
    report = session.declare_file(session.log_dir / "actual_runtime_geometry.txt", "required_evidence")
    session.run_process("geometry_validation", executable=session.context.powershell_executable,
        arguments=["-NoProfile", "-File", str(verifier), "-PreparedRuntime", str(runtime),
                   "-SimionExe", str(simion_executable), "-RuntimeReportPath", str(report)],
        role="SIMION", stage="prepare", limits=limits,
        immutable_input_records=[file_record(verifier, "required_evidence"),
                                 file_record(runtime / "oatof_ideal_grounded.iob", "required_evidence")])
    if "STATUS=PASS" not in report.read_text(encoding="utf-8-sig"):
        raise ValueError("actual ideal-field runtime geometry validation did not pass")
    ions = {}
    for name, hx, hy, hz, energy_std in DISTRIBUTIONS:
        path = session.declare_file(session.run_dir / "simion" / f"ions_{name}_N{particle_count}.ion",
                                    "required_evidence")
        from msplatform.workflows.oa_tof_design.particle_source import validate_particle_source
        write_particle_source(source_path=path, particle_count=particle_count, mass_amu=524, charge=1,
            energy_mean_ev=5, energy_std_ev=energy_std, half_width_xyz_mm=(hx, hy, hz),
            center_xyz_mm=(-48.8, 0.0, -18.42918680341103), seed=seed, validator=validate_particle_source)
        ions[name] = path
    rows = []
    iob = runtime / "oatof_ideal_grounded.iob"
    for index, (distribution, mode, flags) in enumerate(CASES, start=2):
        stem = f"{distribution}__{mode}"
        args = ["--default-num-particles", str(particle_count), "--nogui", "fly",
            "--trajectory-quality", str(trajectory_quality), "--retain-trajectories", "0",
            "--particles", str(ions[distribution]), "--adjustable", f"trajectory_quality={trajectory_quality}",
            "--adjustable", f"ideal_accel_enable={flags[0]}",
            "--adjustable", f"ideal_refl_stage1_enable={flags[1]}",
            "--adjustable", f"ideal_refl_stage2_enable={flags[2]}",
            "--adjustable", "trajectory_log_enable=1", str(iob)]
        session.run_process("fly_" + stem, executable=simion_executable, arguments=args,
            role="SIMION", stage="flight", limits=limits,
            immutable_input_records=[file_record(ions[distribution], "required_evidence"),
                                     file_record(iob, "required_evidence")])
        operation_stdout = session.log_dir / f"operation_{index:04d}.stdout.log"
        operation_stderr = session.log_dir / f"operation_{index:04d}.stderr.log"
        stdout = session.declare_file(session.log_dir / f"{stem}.log", "required_evidence")
        stderr = session.declare_file(session.log_dir / f"{stem}.stderr.log", "required_evidence")
        shutil.copyfile(operation_stdout, stdout)
        shutil.copyfile(operation_stderr, stderr)
        initial, crossings = read_detector_census(
            stdout, ions[distribution], allow_incomplete_census=False
        )
        frame, metrics = analyze_detector_census(
            initial, crossings, log_path=stdout, ion_path=ions[distribution],
            mode=mode, distribution=distribution,
            detector_radius_mm=detector_radius_mm, allow_incomplete_census=False)
        if metrics["Emitted"] != particle_count:
            raise ValueError("Diagnostic source particle count differs from its frozen run control.")
        particle_csv = session.declare_file(session.result_dir / f"{stem}_particles.csv", "required_evidence")
        frame.to_csv(particle_csv, index=False)
        rows.append(metrics)
    summary_csv = session.declare_file(session.result_dir / "ideal_field_matrix_summary.csv", "required_evidence")
    with summary_csv.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary = session.declare_file(session.run_dir / "summary.json", "required_evidence")
    summary.write_text(json.dumps({"schema_version": 1, "role": "oa_tof_ideal_field_matrix_summary",
        "status": "success", "cases": len(rows), "results": "results/ideal_field_matrix_summary.csv"},
        indent=2) + "\n", encoding="utf-8")
    outputs = [summary]
    for root in (session.result_dir, session.log_dir, session.run_dir / "simion"):
        for path in sorted(root.rglob("*")):
            if path.is_file():
                if str(path.resolve()) not in session.file_roles:
                    session.declare_file(path, classify_file(path))
                outputs.append(path)
    config = json.loads(session.run_config.read_text(encoding="utf-8-sig"))
    config.update(particles=particle_count, seed=seed, analysis_only=False)
    session.run_config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"status": "success", "summary": json.loads(summary.read_text()),
        "output_paths": list(map(str, outputs)), "required_output_paths": list(map(str, outputs)),
        "retention_preserve_paths": [], "manifest_extra_fields": {"particle_count": particle_count, "seed": seed}}


def run_ideal_field_matrix(context: ExecutionContext, *, artifact_store: ArtifactStore,
        artifact_project_root: Path, science_root: Path, run_id: str, particle_count: int, seed: int,
        trajectory_quality: int, simion_executable: Path, committed_new_bytes: int,
        detector_radius_mm: float = 40.0) -> dict:
    """Run the original matrix under Store ownership without changing its science."""
    if (type(particle_count) is not int or particle_count < 1 or type(seed) is not int
            or type(trajectory_quality) is not int or trajectory_quality < 1
            or type(committed_new_bytes) is not int or committed_new_bytes <= 0):
        raise ValueError("ideal-field matrix requires explicit positive count, quality and Store budget")
    validate_run_id(run_id)
    project = json.loads((science_root / "config/project.json").read_text(encoding="utf-8-sig"))
    if project.get("lifecycle_status") == "formal_revalidation_pending":
        raise ValueError("FORMAL_REVALIDATION_REQUIRED: current Formal assets are not readable for this diagnostic")
    stage, policy = read_stage_policy(context, MODE, required_roles=("required_evidence", "solver_native_binary"))
    artifact_project_root = artifact_project_root.resolve(strict=True)
    manifest_record = file_record(artifact_project_root / "formal/asset_manifest.json", "required_evidence")
    with guard_formal_v1(manifest_record, project_id=PROJECT,
                         artifact_project_root=artifact_project_root) as _:
        with standalone_native_store(artifact_store, task_key="oa-ideal-matrix:" + run_id,
                budget=committed_new_bytes) as scope:
            from functools import partial
            result = run_managed_stage(context, artifact_store=artifact_store,
                descriptor={"project": PROJECT, "mode": MODE, "software": ["SIMION 2020", "Python 3.11"]},
                run_id=run_id, payload={"particle_count": particle_count, "seed": seed,
                    "trajectory_quality": trajectory_quality, "analysis_only": False},
                committed_new_bytes=committed_new_bytes, commitment_inputs=[policy, manifest_record],
                retention=stage["artifact_retention"], expected_operation_ids=OPERATIONS,
                operation_dependencies={name: ["geometry_validation"] for name in OPERATIONS[1:]},
                action=partial(_prepare_and_run, simion_executable=simion_executable.resolve(strict=True),
                    particle_count=particle_count, seed=seed, trajectory_quality=trajectory_quality,
                    detector_radius_mm=detector_radius_mm, limits=stage["limits"],
                    artifact_project_root=artifact_project_root),
                action_record=file_record(Path(__file__).resolve(), "required_evidence"),
                completion_api=no_particle_batch_completion_api, use_short_execution_path=True)
            scope["reported_status"] = result["status"]
    return {"run_directory": result["run_directory"], "store_run_id": scope["parent_run_id"],
            "store_run_path": scope["published_path"], "store_stage_asset_id": scope["produced"][-1]}


def _prepare_and_run(session, **kwargs):
    from msplatform.backends.simion.runtime_materialization import stage_verified_simion_runtime
    runtime = session.run_dir / "simion_runtime"
    receipt = session.declare_file(session.input_dir / "formal_simion_runtime_receipt.json", "required_evidence")
    _, paths = stage_verified_simion_runtime(artifact_project_root=kwargs.pop("artifact_project_root"),
        destination=runtime, receipt=receipt, project_id=PROJECT)
    for path in paths:
        session.declare_file(path, classify_file(path))
    return _action(session, runtime=runtime, **kwargs)


def main() -> None:
    from msplatform.execution.context import execution_context_from_record
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-project-root", required=True, type=Path)
    parser.add_argument("--science-root", required=True, type=Path)
    parser.add_argument("--store-root", required=True, type=Path)
    parser.add_argument("--host-context", required=True, type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--particle-count", required=True, type=int)
    parser.add_argument("--seed", required=True, type=int)
    parser.add_argument("--trajectory-quality", required=True, type=int)
    parser.add_argument("--simion-exe", required=True, type=Path)
    parser.add_argument("--reserve-bytes", required=True, type=int)
    args = parser.parse_args()
    result = run_ideal_field_matrix(execution_context_from_record(args.host_context),
        artifact_store=ArtifactStore(args.store_root), artifact_project_root=args.artifact_project_root,
        science_root=args.science_root, run_id=args.run_id, particle_count=args.particle_count,
        seed=args.seed, trajectory_quality=args.trajectory_quality, simion_executable=args.simion_exe,
        committed_new_bytes=args.reserve_bytes)
    print(f"IDEAL_FIELD_MATRIX=PASS RUN_ID={args.run_id} STORE_RUN_ID={result['store_run_id']}")


if __name__ == "__main__":
    main()
