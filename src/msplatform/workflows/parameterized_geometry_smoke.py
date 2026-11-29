"""Store-managed parameterized OA geometry and native ideal-grid crossing smoke."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
from functools import partial
import json
import math
import os
from pathlib import Path
import re
import shutil
import time

from msplatform.execution.artifact_naming import validate_run_id
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.native_source_guard import guard_formal_v1
from msplatform.execution.owner import run_managed_stage, standalone_native_store
from msplatform.execution.retention import classify_file
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore

PROJECT = "single_reflection_oa_tof_mass_analyzer"
MODE = "native_ideal_grid_smoke"
OPERATIONS = (
    "accelerator_build", "reflectron_build",
    "accelerator_family_validation", "reflectron_family_validation",
    "raw_pa_audit", "iob_build", "single_particle_fly",
)
BUILD_TIMING = re.compile(r"^BUILD_TIMING: stage=(\w+) event=complete utc=(\S+) wall_seconds=(\d+)$")
EDGE_WARNING = re.compile(
    r"^WARNING: (accelerator|reflectron)_geometry_edge_not_on_grid_node .*axis=(\w+) label=(\S+) "
    r"value_mm=(\S+) cell_mm=(\S+) grid_coordinate=(\S+) nearest_node_mm=(\S+) offset_mm=([+-]?\S+) "
    r".*action=continue$"
)


def _json(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _declare_tree(session, root: Path) -> list[Path]:
    paths = sorted(path for path in root.rglob("*") if path.is_file()) if root.exists() else []
    for path in paths:
        if str(path.resolve()) not in session.file_roles:
            session.declare_file(path, classify_file(path))
    return paths


def _resource(name: str) -> Path:
    from msplatform.backends.simion.resources import native_resource_path
    return native_resource_path(name)


def _freeze(session, source: Path, name: str) -> Path:
    destination = session.declare_file(session.input_dir / name, "required_evidence")
    shutil.copyfile(source, destination)
    original, copied = file_record(source, "required_evidence"), file_record(destination, "required_evidence")
    if any(original[key] != copied[key] for key in ("bytes", "sha256")):
        raise ValueError("frozen geometry-smoke input differs: " + name)
    session.add_input(name, copied)
    return destination


def _run_operation(session, operation: str, *, executable: Path, arguments: list[str], role: str,
                   stage: str, limits: dict, inputs: list[Path], log_stem: str | None = None) -> None:
    started = time.perf_counter()
    session.run_process(operation, executable=executable, arguments=arguments, role=role, stage=stage,
        limits=limits, immutable_input_records=[file_record(path, "required_evidence") for path in inputs])
    elapsed = round(time.perf_counter() - started, 3)
    session.smoke_stage_wall_seconds[log_stem or operation] = elapsed
    if log_stem is not None:
        index = OPERATIONS.index(operation) + 1
        for suffix, extension in (("stdout", ".log"), ("stderr", ".stderr.log")):
            source = session.log_dir / f"operation_{index:04d}.{suffix}.log"
            target = session.declare_file(session.smoke_output / (log_stem + extension), "required_evidence")
            shutil.copyfile(source, target)


def _geometry_request(science_root: Path) -> tuple[dict, dict, dict, dict, dict]:
    contract = _json(science_root / "config/resolved_geometry.json")
    numerics = _json(science_root / "config/formal_solver_numerics.json")
    geometry = contract["geometry_mm"]
    accelerator = contract["geometry_derivation"]["accelerator"]
    accelerator_build = numerics["simion"]["geometry_build"]["accelerator"]
    reflectron_build = numerics["simion"]["geometry_build"]["reflectron"]
    xy_span = 2 * (float(geometry["accelerator_bore_half"]) + float(geometry["accelerator_ring_width"])
        + float(geometry["accelerator_insulation_gap"]) + float(geometry["accelerator_shield_wall"]))
    z_min = (-float(geometry["accelerator_repeller_thickness"]) - float(geometry["accelerator_rear_clearance"])
             - float(geometry["accelerator_shield_wall"]))
    z_span = float(accelerator["d1_mm"]) + float(accelerator["d2_mm"]) + float(geometry["accelerator_front_vacuum_margin"]) - z_min
    nx = math.floor(xy_span / float(accelerator_build["cell_xy_mm"]) + 0.5) + 1
    nz = math.floor(z_span / float(accelerator_build["cell_z_mm"]) + 0.5) + 1
    accelerator_gib = nx * nx * nz * 8 * 11.25 / math.pow(1024, 3)
    axial_span = float(geometry["L_reflectron"]) + float(geometry["ring_thickness"]) + float(geometry["shield_axial_gap"]) + float(geometry["shield_endcap_thickness"])
    radial_span = float(geometry["flight_tube_r"]) + float(geometry["flight_tube_wall"])
    reflectron_nx = math.ceil(axial_span / float(reflectron_build["cell_axial_mm"])) + 1
    reflectron_ny = math.ceil(radial_span / float(reflectron_build["cell_radial_mm"])) + 1
    array_factor = int(contract["rings"]["stage1_count"]) + int(contract["rings"]["stage2_count"]) + 6.25
    reflectron_gib = reflectron_nx * reflectron_ny * 8 * array_factor / math.pow(1024, 3)
    if accelerator_gib > float(accelerator_build["max_gib"]):
        raise ValueError("Formal accelerator PA estimate exceeds its solver-numerics authority.")
    if reflectron_gib > float(reflectron_build["max_gib"]):
        raise ValueError("Formal reflectron PA estimate exceeds its solver-numerics authority.")
    actual_cells = {
        "accelerator": {"x": float(accelerator_build["cell_xy_mm"]), "y": float(accelerator_build["cell_xy_mm"]), "z": float(accelerator_build["cell_z_mm"])},
        "reflectron": {"axial": float(reflectron_build["cell_axial_mm"]), "radial": float(reflectron_build["cell_radial_mm"])},
    }
    budget = {
        "authority_path": "config/formal_solver_numerics.json",
        "authority_sha256": file_record(science_root / "config/formal_solver_numerics.json")["sha256"],
        "accelerator": {"max_gib": float(accelerator_build["max_gib"]), "estimated_gib": accelerator_gib, "dimensions": [nx, nx, nz]},
        "reflectron": {"max_gib": float(reflectron_build["max_gib"]), "estimated_gib": reflectron_gib, "dimensions": [reflectron_nx, reflectron_ny, 1]},
    }
    return contract, numerics, actual_cells, budget, {"z_min": z_min, "grid1": round((-z_min + float(accelerator["d1_mm"])) / float(accelerator_build["cell_z_mm"])),
        "grid2": round((-z_min + float(accelerator["d1_mm"]) + float(accelerator["d2_mm"])) / float(accelerator_build["cell_z_mm"])),
        "midgrid": round(float(geometry["L_stage1"]) / float(reflectron_build["cell_axial_mm"]))}


def _action_impl(session, *, science_root: Path, artifact_project_root: Path, simion_executable: Path,
                 limits: dict, progress: dict) -> dict:
    contract, _numerics, actual_cells, pa_budget, derived = _geometry_request(science_root)
    geometry = contract["geometry_mm"]
    accelerator = contract["geometry_derivation"]["accelerator"]
    voltage = contract["electrodes_V"]
    accelerator_build = _numerics["simion"]["geometry_build"]["accelerator"]
    output = session.run_dir / "simion"
    output.mkdir(parents=True, exist_ok=True)
    session.smoke_output = output
    session.smoke_stage_wall_seconds = {}
    resolved = _freeze(session, science_root / "config/resolved_geometry.json", "resolved_geometry.json")
    numerics = _freeze(session, science_root / "config/formal_solver_numerics.json", "formal_solver_numerics.json")
    baseline = _freeze(session, science_root / "config/baseline.json", "baseline.json")
    mode = _freeze(session, science_root / "config/modes/formal.json", "formal_mode.json")
    session.add_input("simion_executable", file_record(simion_executable, "required_evidence"))
    accelerator_script = _resource("build_two_zone_pa.lua")
    accelerator_gem = _resource("two_zone_accelerator.gem")
    progress["stage"] = "accelerator_build"
    _run_operation(session, "accelerator_build", executable=simion_executable,
        arguments=["--nogui", "lua", str(accelerator_script), str(accelerator_gem), str(output / "accelerator.pa#"),
            str(accelerator_build["cell_xy_mm"]), str(accelerator_build["cell_z_mm"]),
            str(geometry["accelerator_bore_half"]), str(geometry["accelerator_ring_width"]),
            str(geometry["accelerator_insulation_gap"]), str(geometry["accelerator_rear_clearance"]),
            str(geometry["accelerator_shield_wall"]), "0", str(accelerator_build["max_gib"]), "0", "0", "0",
            str(accelerator["d1_mm"]), str(accelerator["d2_mm"]), str(contract["rings"]["accelerator_count"]),
            str(geometry["accelerator_repeller_thickness"]), str(geometry["accelerator_ring_thickness"]),
            str(geometry["accelerator_front_vacuum_margin"]), str(voltage["repeller"]), str(voltage["grid1"]),
            "0", "0", "0", "0"], role="SIMION", stage="pa_refine", limits=limits,
        inputs=[accelerator_script, accelerator_gem, resolved, numerics], log_stem="accelerator_builder")
    reflectron_script = _resource("build_reflectron_variant.lua")
    reflectron_gem = _resource("oatof_reflectron_ideal_10_5.gem")
    resolved_lua = _resource("oatof_resolved.lua")
    progress["stage"] = "reflectron_build"
    _run_operation(session, "reflectron_build", executable=simion_executable,
        arguments=["--nogui", "lua", str(reflectron_script), str(reflectron_gem), str(output / "reflectron.pa#"),
            str(resolved_lua), "refine-all"], role="SIMION", stage="pa_refine", limits=limits,
        inputs=[reflectron_script, reflectron_gem, resolved_lua], log_stem="reflectron_builder")
    expected_accelerator = 4 + int(contract["rings"]["accelerator_count"])
    expected_reflectron = 4 + int(contract["rings"]["stage1_count"]) + int(contract["rings"]["stage2_count"])
    validator = Path(__file__).resolve().parent / "oa_tof_design/validate_simion_pa_family.py"
    progress["stage"] = "post_build_family_validation"
    for stem, highest in (("accelerator", expected_accelerator), ("reflectron", expected_reflectron)):
        _run_operation(session, stem + "_family_validation", executable=session.context.python_executable,
            arguments=["-I", "-B", "-m", "msplatform.workflows.oa_tof_design.validate_simion_pa_family",
                       str(output), stem, str(highest)], role="GATE", stage="prepare", limits=limits,
            inputs=[validator])
    raw_receipt = session.declare_file(output / "native_ideal_grid_raw_pa_receipt.json", "required_evidence")
    inspector = _resource("inspect_native_ideal_grid_rows.lua")
    progress["stage"] = "raw_pa_audit"
    _run_operation(session, "raw_pa_audit", executable=simion_executable,
        arguments=["--nogui", "lua", str(inspector), str(output / "accelerator.pa#"), str(output / "reflectron.pa#"),
            str(raw_receipt), str(3 + int(contract["rings"]["accelerator_count"])),
            str(2 + int(contract["rings"]["stage1_count"])), str(derived["grid1"]), str(derived["grid2"]), "0",
            str(derived["midgrid"])], role="SIMION", stage="prepare", limits=limits,
        inputs=[inspector, output / "accelerator.pa#", output / "reflectron.pa#"])
    builder_stages, alignment = {}, {}
    for stem in ("accelerator_builder", "reflectron_builder"):
        lines = (output / (stem + ".log")).read_text(encoding="utf-8-sig", errors="replace").splitlines()
        matches = [BUILD_TIMING.match(line) for line in lines]
        builder_stages[stem] = [{"stage": match[1], "utc": match[2], "wall_seconds": int(match[3])}
                                for match in matches if match]
        warning_matches = [EDGE_WARNING.match(line) for line in lines]
        warnings = [{"component": match[1], "axis": match[2], "label": match[3], "value_mm": float(match[4]),
            "cell_mm": float(match[5]), "grid_coordinate": float(match[6]), "nearest_node_mm": float(match[7]),
            "offset_mm": float(match[8])} for match in warning_matches if match]
        alignment[stem] = {"warnings": warnings,
            "max_abs_offset_mm": max((abs(row["offset_mm"]) for row in warnings), default=0.0)}
    alignment_receipt = session.declare_file(output / "native_ideal_grid_geometry_alignment_receipt.json", "required_evidence")
    _write_json(alignment_receipt, {"schema_version": 2, "role": "oa_tof_native_ideal_grid_geometry_alignment_receipt",
        "policy": "zero_width_grids_hard_fail_ordinary_edges_warn_and_continue", "components": alignment})
    timing_receipt = session.declare_file(output / "native_ideal_grid_stage_timing_receipt.json", "required_evidence")
    _write_json(timing_receipt, {"schema_version": 2, "role": "oa_tof_native_ideal_grid_stage_timing_receipt",
        "actual_cells_mm": actual_cells, "runner_wall_seconds": session.smoke_stage_wall_seconds,
        "builder_stages": builder_stages})
    formal_dir = artifact_project_root / "formal/simion"
    formal_iob, formal_fly2 = formal_dir / "oatof_ideal_grounded.iob", formal_dir / "oatof_ideal_grounded.fly2"
    formal_n100 = formal_dir / "oatof_comsol_524amu_gaussian_N100.ion"
    program, iob_builder = _resource("oatof_ideal_grounded.lua"), _resource("build_formal_iob.lua")
    for required in (formal_iob, formal_fly2, formal_n100, program, resolved_lua, iob_builder):
        if not required.is_file():
            raise FileNotFoundError("Native crossing smoke input is missing: " + str(required))
    for pattern in ("flight_tube_ground.pa*", "detector_ground.pa*"):
        for source in formal_dir.glob(pattern):
            shutil.copyfile(source, output / source.name)
    smoke_iob = output / "native_ideal_grid_smoke.iob"
    progress["stage"] = "iob_build"
    _run_operation(session, "iob_build", executable=simion_executable,
        arguments=["--nogui", "lua", str(iob_builder), str(resolved_lua), str(smoke_iob), str(formal_iob),
                   str(program), str(formal_fly2)], role="SIMION", stage="prepare", limits=limits,
        inputs=[iob_builder, resolved_lua, formal_iob, program, formal_fly2])
    single_ion = session.declare_file(output / "fixed_single_particle.ion", "required_evidence")
    single_ion.write_bytes((formal_n100.read_text(encoding="ascii").splitlines()[0] + os.linesep).encode("ascii"))
    progress["stage"] = "single_particle_fly"
    _run_operation(session, "single_particle_fly", executable=simion_executable,
        arguments=["--nogui", "fly", "--trajectory-quality", "8", "--retain-trajectories", "0",
            "--particles", str(single_ion), "--adjustable", "trajectory_quality=8",
            "--adjustable", "trajectory_log_enable=1", str(smoke_iob)], role="SIMION", stage="flight", limits=limits,
        inputs=[single_ion, smoke_iob], log_stem="native_ideal_grid_crossing")
    crossing_log = output / "native_ideal_grid_crossing.log"
    crossing_error = output / "native_ideal_grid_crossing.stderr.log"
    expected_crossings = {"grid1:forward": 1, "grid2:forward": 1, "entgrid:forward": 1,
                          "entgrid:return": 1, "midgrid:forward": 1, "midgrid:return": 1}
    actual_crossings = {}
    for line in crossing_log.read_text(encoding="utf-8-sig", errors="replace").splitlines():
        if not line.startswith("TRACE: native_grid_crossing "):
            continue
        match = re.search(r"grid=(\w+) direction=(\w+)", line)
        if match is None:
            continue
        key = match[1] + ":" + match[2]
        if key not in expected_crossings:
            raise ValueError("Unexpected native grid crossing key: " + key)
        actual_crossings[key] = actual_crossings.get(key, 0) + 1
    for key, expected in expected_crossings.items():
        if actual_crossings.get(key, 0) != expected:
            raise ValueError(f"Native grid crossing count mismatch for {key}: {actual_crossings.get(key, 0)}")
    combined = crossing_log.read_text(encoding="utf-8-sig", errors="replace") + crossing_error.read_text(encoding="utf-8-sig", errors="replace")
    if "TRACE: detector_hit_entity ion=1 instance=4" not in combined:
        raise ValueError("Native ideal-grid smoke particle did not reach the detector entity.")
    if re.search(r"non_detector_splat|TRACE: timeout|Lua error|ERROR:", combined):
        raise ValueError("Native ideal-grid smoke reported a splat, timeout, or Lua error.")
    crossing_receipt = session.declare_file(output / "native_ideal_grid_crossing_receipt.json", "required_evidence")
    _write_json(crossing_receipt, {"schema_version": 2, "role": "oa_tof_native_ideal_grid_crossing_receipt",
        "ideal_grid_model": "simion_one_row_zero_width_native_transmission", "particle_count": 1,
        "detector_hit_count": 1, "crossings": expected_crossings})
    _write_json(timing_receipt, {"schema_version": 2, "role": "oa_tof_native_ideal_grid_stage_timing_receipt",
        "actual_cells_mm": actual_cells, "runner_wall_seconds": session.smoke_stage_wall_seconds,
        "builder_stages": builder_stages})
    progress["stage"] = "terminal_publication"
    summary_value = {"schema_version": 2, "role": "oa_tof_native_ideal_grid_smoke_summary", "status": "success",
        "threshold_result_eligible": True, "ideal_grid_model": "simion_one_row_zero_width_native_transmission",
        "accelerator_electrodes": expected_accelerator, "reflectron_electrodes": expected_reflectron,
        "raw_pa_row_receipt": "native_ideal_grid_raw_pa_receipt.json",
        "native_crossing_receipt": "native_ideal_grid_crossing_receipt.json",
        "stage_timing_receipt": "native_ideal_grid_stage_timing_receipt.json",
        "geometry_alignment_receipt": "native_ideal_grid_geometry_alignment_receipt.json"}
    summary = session.declare_file(session.artifact_run_dir / "summary.json", "required_evidence")
    _write_json(summary, summary_value)
    config = _json(session.run_config)
    config["inputs"].update({"baseline": str(baseline), "resolved_geometry": str(resolved),
                             "solver_numerics": str(numerics), "mode": str(mode)})
    config.update(output_dir=str(output), actual_cells_mm=actual_cells, pa_resource_budget=pa_budget)
    _write_json(session.run_config, config)
    outputs = [*_declare_tree(session, output), *_declare_tree(session, session.result_dir),
               *_declare_tree(session, session.log_dir), summary]
    required = [summary, raw_receipt, crossing_receipt, timing_receipt, alignment_receipt,
                crossing_log, crossing_error, *[path for path in outputs if path.suffix == ".log"]]
    return {"status": "success", "summary": summary_value, "output_paths": list(map(str, dict.fromkeys(outputs))),
        "required_output_paths": list(map(str, dict.fromkeys(required))), "retention_preserve_paths": [],
        "manifest_extra_fields": {"threshold_result_eligible": True}}


def _action(session, **kwargs) -> dict:
    progress = {"stage": "run_initialization"}
    try:
        return _action_impl(session, progress=progress, **kwargs)
    except BaseException as failure:
        summary = session.artifact_run_dir / "summary.json"
        _write_json(summary, {"schema_version": 2, "role": "oa_tof_native_ideal_grid_smoke_summary",
            "status": "failed", "failure_class": "native_ideal_grid_smoke_failed",
            "failure_stage": progress["stage"], "failure_reason": str(failure), "threshold_result_eligible": False})
        outputs = [summary]
        for root in (session.run_dir / "simion", session.result_dir, session.log_dir):
            outputs.extend(_declare_tree(session, root))
        failure.failure_output_paths = outputs
        raise


def run_parameterized_geometry_smoke(context: ExecutionContext, *, artifact_store: ArtifactStore,
        artifact_project_root: Path, science_root: Path, run_id: str, simion_executable: Path,
        committed_new_bytes: int) -> dict:
    """Run the original geometry/crossing smoke under explicit Store ownership."""
    if type(committed_new_bytes) is not int or committed_new_bytes <= 0:
        raise ValueError("parameterized geometry smoke requires a positive Store budget")
    validate_run_id(run_id)
    artifact_project_root, science_root = artifact_project_root.resolve(strict=True), science_root.resolve(strict=True)
    simion_executable = simion_executable.resolve(strict=True)
    if _json(science_root / "config/project.json").get("lifecycle_status") == "formal_revalidation_pending":
        raise ValueError("FORMAL_REVALIDATION_REQUIRED: current Formal assets are not readable for this smoke")
    _geometry_request(science_root)
    stage, policy = read_stage_policy(context, MODE, required_roles=("required_evidence",))
    science_records = [file_record(science_root / relative, "required_evidence") for relative in
        ("config/baseline.json", "config/resolved_geometry.json", "config/formal_solver_numerics.json", "config/modes/formal.json")]
    formal_record = file_record(artifact_project_root / "formal/asset_manifest.json", "required_evidence")
    with ExitStack() as guards:
        for record in science_records:
            guards.enter_context(guarded_file_identity(Path(record["path"]), expected_bytes=record["bytes"],
                                                       expected_sha256=record["sha256"]))
        guards.enter_context(guard_formal_v1(formal_record, project_id=PROJECT,
                                             artifact_project_root=artifact_project_root))
        with standalone_native_store(artifact_store, task_key="oa-geometry-smoke:" + run_id,
                budget=committed_new_bytes) as scope:
            result = run_managed_stage(context, artifact_store=artifact_store,
                descriptor={"project": PROJECT, "mode": MODE, "software": ["SIMION 2020", "Python 3.11"]},
                run_id=run_id, payload={"analysis_only": False}, committed_new_bytes=committed_new_bytes,
                commitment_inputs=[policy, formal_record, *science_records], retention=stage["artifact_retention"],
                expected_operation_ids=OPERATIONS,
                operation_dependencies={"accelerator_family_validation": ["accelerator_build"],
                    "reflectron_family_validation": ["reflectron_build"],
                    "raw_pa_audit": ["accelerator_family_validation", "reflectron_family_validation"],
                    "iob_build": ["raw_pa_audit"], "single_particle_fly": ["iob_build"]},
                action=partial(_action, science_root=science_root, artifact_project_root=artifact_project_root,
                               simion_executable=simion_executable, limits=stage["limits"]),
                action_record=file_record(Path(__file__).resolve(), "required_evidence"),
                completion_api=no_particle_batch_completion_api, use_short_execution_path=True)
            scope["reported_status"] = result["status"]
    return {"run_directory": result["run_directory"], "store_run_id": scope["parent_run_id"],
            "store_run_path": scope["published_path"], "store_stage_asset_id": scope["produced"][-1]}


def recover_parameterized_geometry_finalization(context: ExecutionContext, *, artifact_store: ArtifactStore,
                                                stage_asset_id: str, store_run_id: str) -> dict:
    """Replay only terminal Store stage and outer publication recovery."""
    from msplatform.workflows.oa_candidate.store_execution import recover_store_stage
    return recover_store_stage(context, artifact_store=artifact_store, stage_asset_id=stage_asset_id,
        store_run_id=store_run_id, project=PROJECT, modes={MODE})


def main() -> None:
    from msplatform.workflows.oa_candidate.store_execution import execution_context_from_record
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifact-project-root", required=True, type=Path)
    parser.add_argument("--science-root", required=True, type=Path)
    parser.add_argument("--store-root", required=True, type=Path)
    parser.add_argument("--host-context", required=True, type=Path)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--simion-exe", required=True, type=Path)
    parser.add_argument("--reserve-bytes", required=True, type=int)
    args = parser.parse_args()
    result = run_parameterized_geometry_smoke(execution_context_from_record(args.host_context),
        artifact_store=ArtifactStore(args.store_root), artifact_project_root=args.artifact_project_root,
        science_root=args.science_root, run_id=args.run_id, simion_executable=args.simion_exe,
        committed_new_bytes=args.reserve_bytes)
    print("PARAMETERIZED_GEOMETRY_BUILD_STATUS=PASS")
    print("NATIVE_IDEAL_GRID_RAW_PA_STATUS=PASS")
    print("NATIVE_IDEAL_GRID_CROSSING_STATUS=PASS")
    print(f"OUTPUT_DIR={Path(result['run_directory']) / 'simion'}")
    print(f"STORE_RUN_ID={result['store_run_id']}")


if __name__ == "__main__":
    main()
