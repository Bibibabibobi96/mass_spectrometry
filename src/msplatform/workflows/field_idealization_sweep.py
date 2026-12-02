"""Store-managed regional-Ez field-idealization sweep on one shared mother cohort."""
from __future__ import annotations

import argparse
import csv
from datetime import datetime
from functools import partial
import json
from pathlib import Path
import shutil
import time
import warnings

from msplatform.backends.simion.field_intervention import analyze_field_intervention, build_field_intervention_argv
from msplatform.contracts.field_intervention import _case
from msplatform.execution.artifact_naming import validate_run_id
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.native_source_guard import guard_formal_v1
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.retention import classify_file
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.particle_release.dotnet_gaussian_box_ion11 import write_particle_source
from msplatform.storage import ArtifactStore

PROJECT = "single_reflection_oa_tof_mass_analyzer"
MODE = "simion_field_idealization_sweep"
PURPOSE = "simion_field_idealization_feasibility"
CAPABILITY = "composable Ez by region; Ex/Ey unsupported in current SIMION PA representation"


def validate_sweep_config(path: Path) -> dict:
    """Validate the original case IDs and selectors without starting native work."""
    document = json.loads(Path(path).read_text(encoding="utf-8-sig"))
    cases = document.get("cases") if isinstance(document, dict) else None
    if not isinstance(cases, list) or not cases:
        raise ValueError("At least one diagnostic case is required.")
    identifiers = []
    for case in cases:
        name, _ = _case(case)
        if name in identifiers:
            raise ValueError("Diagnostic case IDs must be unique ASCII identifiers.")
        identifiers.append(name)
    return document


def _action(session, *, runtime: Path, simion_executable: Path, case_config: Path,
            particle_count: int, seed: int, trajectory_quality: int,
            detector_radius_mm: float, limits: dict) -> dict:
    configuration = validate_sweep_config(case_config)
    cases = configuration["cases"]
    session.add_input("case_config", file_record(case_config, "required_evidence"))
    session.add_input("simion_executable", file_record(simion_executable, "required_evidence"))
    session.add_input("formal_simion_runtime_receipt",
        file_record(session.input_dir / "formal_simion_runtime_receipt.json", "required_evidence"))
    ion = session.declare_file(session.run_dir / "simion" / f"oatof_N{particle_count}.ion", "required_evidence")
    from msplatform.workflows.oa_tof_design.particle_source import validate_particle_source
    write_particle_source(source_path=ion, particle_count=particle_count, mass_amu=524, charge=1,
        energy_mean_ev=5, energy_std_ev=0.4, half_width_xyz_mm=(0.5, 0.5, 0.5),
        center_xyz_mm=(-48.8, 0.0, -18.42918680341103), seed=seed, validator=validate_particle_source)
    iob = runtime / "oatof_ideal_grounded.iob"
    rows = []
    for index, case in enumerate(cases, start=1):
        name = case["id"]
        arguments = build_field_intervention_argv(case=case, particle_count=particle_count,
            particle_table=ion, iob=iob, trajectory_quality=trajectory_quality)
        started = time.perf_counter()
        session.run_process("fly_" + name, executable=simion_executable, arguments=arguments,
            role="SIMION", stage="flight", limits=limits,
            immutable_input_records=[file_record(case_config, "required_evidence"),
                file_record(ion, "required_evidence"), file_record(iob, "required_evidence")])
        solve_seconds = time.perf_counter() - started
        operation_stdout = session.log_dir / f"operation_{index:04d}.stdout.log"
        operation_stderr = session.log_dir / f"operation_{index:04d}.stderr.log"
        stdout = session.declare_file(session.log_dir / f"{name}.log", "required_evidence")
        stderr = session.declare_file(session.log_dir / f"{name}.stderr.log", "required_evidence")
        shutil.copyfile(operation_stdout, stdout)
        shutil.copyfile(operation_stderr, stderr)
        frame, metrics = analyze_field_intervention(case=case, log=stdout, particle_table=ion,
            particle_count=particle_count, detector_radius_mm=detector_radius_mm)
        particle_csv = session.declare_file(session.result_dir / f"{name}_particles.csv", "required_evidence")
        frame.to_csv(particle_csv, index=False)
        rows.append({"case_id": name, "selector": case["selector"], "detected": metrics["Hit"],
            "mean_tof_us": metrics["MeanTofUs"], "tof_std_ns": metrics["StdTofNs"],
            "landing_max_mm": metrics["MaxHitRadiusMm"], "solve_seconds": solve_seconds,
            "particle_csv": str(particle_csv)})
    summary_csv = session.declare_file(session.run_dir / "sweep_summary.csv", "required_evidence")
    with summary_csv.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
        writer.writeheader()
        writer.writerows(rows)
    summary = session.declare_file(session.run_dir / "summary.json", "required_evidence")
    summary.write_text(json.dumps({"schema_version": 1, "status": "success",
        "particle_count": particle_count, "seed": seed, "purpose": "method feasibility, not precision agreement",
        "cases": rows, "capability_boundary": "SIMION validates composable regional Ez interventions only; current PA topology does not expose independent global Ex/Ey."},
        ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")
    outputs = [summary, summary_csv, ion]
    for root in (session.result_dir, session.log_dir):
        for path in sorted(root.rglob("*")):
            if path.is_file():
                if str(path.resolve()) not in session.file_roles:
                    session.declare_file(path, classify_file(path))
                outputs.append(path)
    config = json.loads(session.run_config.read_text(encoding="utf-8-sig"))
    config.update(purpose=PURPOSE, particle_count=particle_count, seed=seed, analysis_only=False,
                  source_run_id=None, capability_scope=CAPABILITY, runtime_package=str(runtime),
                  runtime_package_reused=False)
    session.run_config.write_text(json.dumps(config, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    return {"status": "success", "summary": json.loads(summary.read_text()),
        "output_paths": list(map(str, dict.fromkeys(outputs))),
        "required_output_paths": list(map(str, dict.fromkeys(outputs))),
        "retention_preserve_paths": [], "manifest_extra_fields": {"particle_count": particle_count, "seed": seed}}


def _prepare_and_run(session, *, artifact_project_root: Path, case_config_record: dict, **kwargs):
    from msplatform.adapters.simion.runtime_materialization import stage_verified_simion_runtime
    runtime = session.run_dir / "simion_runtime"
    receipt = session.declare_file(session.input_dir / "formal_simion_runtime_receipt.json", "required_evidence")
    _, paths = stage_verified_simion_runtime(artifact_project_root=artifact_project_root,
        destination=runtime, receipt=receipt, project_id=PROJECT)
    for path in paths:
        session.declare_file(path, classify_file(path))
    frozen = session.declare_file(session.input_dir / "case_config.json", "required_evidence")
    shutil.copyfile(case_config_record["path"], frozen)
    copied = file_record(frozen, "required_evidence")
    if any(copied[name] != case_config_record[name] for name in ("bytes", "sha256")):
        raise ValueError("frozen field-idealization case configuration differs")
    return _action(session, runtime=runtime, case_config=frozen, **kwargs)


def run_field_idealization_sweep(context: ExecutionContext, *, artifact_store: ArtifactStore,
        artifact_project_root: Path, case_config: Path, run_id: str, particle_count: int, seed: int,
        simion_executable: Path, committed_new_bytes: int, trajectory_quality: int = 8,
        detector_radius_mm: float = 40.0) -> dict:
    """Run the original regional-Ez sweep under Store ownership, without a Recipe projection."""
    if (type(particle_count) is not int or particle_count < 1 or type(seed) is not int
            or type(trajectory_quality) is not int or trajectory_quality < 1
            or type(committed_new_bytes) is not int or committed_new_bytes <= 0):
        raise ValueError("field-idealization sweep requires explicit positive count, quality and Store budget")
    validate_run_id(run_id)
    case_config = case_config.resolve(strict=True)
    configuration = validate_sweep_config(case_config)
    if particle_count != configuration.get("particle_count"):
        warnings.warn(f"N={particle_count} overrides the feasibility-plan particle_count={configuration.get('particle_count')}.")
    case_record = file_record(case_config, "required_evidence")
    verify_record("field-idealization case configuration", case_record)
    stage, policy = read_stage_policy(context, MODE, required_roles=("required_evidence", "solver_native_binary"))
    artifact_project_root = artifact_project_root.resolve(strict=True)
    manifest_record = file_record(artifact_project_root / "formal/asset_manifest.json", "required_evidence")
    operations = tuple("fly_" + case["id"] for case in configuration["cases"])
    with guarded_file_identity(case_config, expected_bytes=case_record["bytes"],
                               expected_sha256=case_record["sha256"]):
        with guard_formal_v1(manifest_record, project_id=PROJECT,
                             artifact_project_root=artifact_project_root):
            with standalone_native_store(artifact_store, task_key="oa-field-sweep:" + run_id,
                    budget=committed_new_bytes) as scope:
                result = run_managed_stage(context, artifact_store=artifact_store,
                    descriptor={"project": PROJECT, "mode": MODE, "software": ["SIMION 2020", "Python 3.11"]},
                    run_id=run_id, payload={"purpose": PURPOSE, "particle_count": particle_count,
                        "seed": seed, "trajectory_quality": trajectory_quality, "analysis_only": False},
                    committed_new_bytes=committed_new_bytes,
                    commitment_inputs=[policy, manifest_record, case_record], retention=stage["artifact_retention"],
                    expected_operation_ids=operations, operation_dependencies={},
                    action=partial(_prepare_and_run, artifact_project_root=artifact_project_root,
                        case_config_record=case_record, simion_executable=simion_executable.resolve(strict=True),
                        particle_count=particle_count, seed=seed, trajectory_quality=trajectory_quality,
                        detector_radius_mm=detector_radius_mm, limits=stage["limits"]),
                    action_record=file_record(Path(__file__).resolve(), "required_evidence"),
                    completion_api=no_particle_batch_completion_api, use_short_execution_path=True)
                scope["reported_status"] = result["status"]
    return {"run_directory": result["run_directory"], "store_run_id": scope["parent_run_id"],
            "store_run_path": scope["published_path"], "store_stage_asset_id": scope["produced"][-1]}


def recover_field_sweep_finalization(context: ExecutionContext, *, artifact_store: ArtifactStore,
                                     stage_asset_id: str, store_run_id: str) -> dict:
    """Replay only terminal Store stage and outer publication recovery."""
    from msplatform.execution.owner import recover_store_stage
    return recover_store_stage(context, artifact_store=artifact_store, stage_asset_id=stage_asset_id,
        store_run_id=store_run_id, project=PROJECT, modes={MODE})


def main() -> None:
    from msplatform.execution.context import execution_context_from_record
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--case-config", type=Path)
    parser.add_argument("--validate-config-only", action="store_true")
    parser.add_argument("--artifact-project-root", type=Path)
    parser.add_argument("--science-root", type=Path)
    parser.add_argument("--store-root", type=Path)
    parser.add_argument("--host-context", type=Path)
    parser.add_argument("--run-id")
    parser.add_argument("--particle-count", type=int, default=100)
    parser.add_argument("--seed", type=int, default=20260713)
    parser.add_argument("--trajectory-quality", type=int, default=8)
    parser.add_argument("--simion-exe", type=Path)
    parser.add_argument("--reserve-bytes", type=int)
    args = parser.parse_args()
    if args.validate_config_only:
        if args.case_config is None:
            parser.error("--validate-config-only requires --case-config")
        configuration = validate_sweep_config(args.case_config)
        print(f"SIMION_FIELD_SELECTOR_CONFIG=PASS cases={len(configuration['cases'])}")
        return
    required = ("artifact_project_root", "store_root", "host_context", "simion_exe", "reserve_bytes")
    missing = [name for name in required if getattr(args, name) is None]
    if missing:
        parser.error("normal sweep requires " + ", ".join("--" + name.replace("_", "-") for name in missing))
    case_config = args.case_config
    if case_config is None:
        if args.science_root is None:
            parser.error("default case config requires --science-root")
        case_config = args.science_root / "config/diagnostics/field_idealization_feasibility.json"
    run_id = args.run_id or datetime.now().strftime("%Y%m%d_%H%M%S") + f"__test__simion__field-idealization__n{args.particle_count}"
    result = run_field_idealization_sweep(execution_context_from_record(args.host_context),
        artifact_store=ArtifactStore(args.store_root), artifact_project_root=args.artifact_project_root,
        case_config=case_config, run_id=run_id, particle_count=args.particle_count, seed=args.seed,
        trajectory_quality=args.trajectory_quality, simion_executable=args.simion_exe,
        committed_new_bytes=args.reserve_bytes)
    print(f"SIMION_FIELD_IDEALIZATION=PASS RUN_ID={run_id} STORE_RUN_ID={result['store_run_id']}")


if __name__ == "__main__":
    main()
