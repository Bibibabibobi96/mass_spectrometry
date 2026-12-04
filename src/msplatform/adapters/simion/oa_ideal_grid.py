"""Run the existing raw zero-width ideal-grid audit and one-particle crossing operations.

This is not the canonical assembly geometry planner: it observes SIMION raw PA
rows and native crossing events for a current protected OA/TOF runtime source.
"""
from __future__ import annotations
import json
import math
import os
from pathlib import Path
import re
import shutil
import time
from msplatform.io.manifest_records import file_record
from msplatform.adapters.simion import pa_family_validation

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

def _write_json(path: Path, value: dict) -> None:
    path.write_text(json.dumps(value, ensure_ascii=False, indent=2, allow_nan=False) + "\n", encoding="utf-8")


def _resource(name: str) -> Path:
    from msplatform.adapters.simion.resources import native_resource_path
    return native_resource_path(name)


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


def compile_grid_check(contract: dict, component_plan_record: dict) -> tuple[dict, dict, dict]:
    geometry = contract["geometry_mm"]
    accelerator = contract["geometry_derivation"]["accelerator"]
    accelerator_build = contract["simion_geometry_build"]["accelerator"]
    reflectron_build = contract["simion_geometry_build"]["reflectron"]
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
        raise ValueError("Current accelerator PA estimate exceeds its source numerical authority.")
    if reflectron_gib > float(reflectron_build["max_gib"]):
        raise ValueError("Current reflectron PA estimate exceeds its source numerical authority.")
    actual_cells = {
        "accelerator": {"x": float(accelerator_build["cell_xy_mm"]), "y": float(accelerator_build["cell_xy_mm"]), "z": float(accelerator_build["cell_z_mm"])},
        "reflectron": {"axial": float(reflectron_build["cell_axial_mm"]), "radial": float(reflectron_build["cell_radial_mm"])},
    }
    budget = {
        "authority_path": component_plan_record["path"],
        "authority_sha256": component_plan_record["sha256"],
        "accelerator": {"max_gib": float(accelerator_build["max_gib"]), "estimated_gib": accelerator_gib, "dimensions": [nx, nx, nz]},
        "reflectron": {"max_gib": float(reflectron_build["max_gib"]), "estimated_gib": reflectron_gib, "dimensions": [reflectron_nx, reflectron_ny, 1]},
    }
    return actual_cells, budget, {"z_min": z_min, "grid1": round((-z_min + float(accelerator["d1_mm"])) / float(accelerator_build["cell_z_mm"])),
        "grid2": round((-z_min + float(accelerator["d1_mm"]) + float(accelerator["d2_mm"])) / float(accelerator_build["cell_z_mm"])),
        "midgrid": round(float(geometry["L_stage1"]) / float(reflectron_build["cell_axial_mm"]))}


def execute_grid_check(session, *, contract: dict, input_paths: dict, input_records: dict,
                       simion_executable: Path, limits: dict, progress: dict) -> dict:
    actual_cells, pa_budget, derived = compile_grid_check(contract, input_records['component_pa_plan'])
    geometry = contract['geometry_mm']
    accelerator = contract['geometry_derivation']['accelerator']
    voltage = contract['electrodes_V']
    accelerator_build = contract['simion_geometry_build']['accelerator']
    output = session.run_dir / 'simion'
    output.mkdir(parents=True, exist_ok=True)
    session.smoke_output = output
    session.smoke_stage_wall_seconds = {}
    resolved = input_paths['resolved_contract']
    component_plan = input_paths['component_pa_plan']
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
        inputs=[accelerator_script, accelerator_gem, resolved, component_plan], log_stem="accelerator_builder")
    reflectron_script = _resource("build_reflectron_variant.lua")
    reflectron_gem = _resource("oatof_reflectron_ideal_10_5.gem")
    resolved_lua = input_paths["oatof_resolved.lua"]
    progress["stage"] = "reflectron_build"
    _run_operation(session, "reflectron_build", executable=simion_executable,
        arguments=["--nogui", "lua", str(reflectron_script), str(reflectron_gem), str(output / "reflectron.pa#"),
            str(resolved_lua), "refine-all"], role="SIMION", stage="pa_refine", limits=limits,
        inputs=[reflectron_script, reflectron_gem, resolved_lua], log_stem="reflectron_builder")
    expected_accelerator = 4 + int(contract["rings"]["accelerator_count"])
    expected_reflectron = 4 + int(contract["rings"]["stage1_count"]) + int(contract["rings"]["stage2_count"])
    validator = Path(pa_family_validation.__file__).resolve()
    progress["stage"] = "post_build_family_validation"
    for stem, highest in (("accelerator", expected_accelerator), ("reflectron", expected_reflectron)):
        _run_operation(session, stem + "_family_validation", executable=session.context.python_executable,
            arguments=["-I", "-B", "-m", "msplatform.adapters.simion.pa_family_validation",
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
    template_iob, source_fly2 = input_paths['template_iob'], input_paths['oatof_ideal_grounded.fly2']
    source_ion = input_paths['source']
    program, iob_builder = input_paths['oatof_ideal_grounded.lua'], _resource('build_oatof_iob.lua')
    for required in (template_iob, source_fly2, source_ion, program, resolved_lua, iob_builder):
        if not required.is_file():
            raise FileNotFoundError('Native crossing smoke input is missing: ' + str(required))
    smoke_iob = output / "native_ideal_grid_smoke.iob"
    progress["stage"] = "iob_build"
    _run_operation(session, "iob_build", executable=simion_executable,
        arguments=["--nogui", "lua", str(iob_builder), str(resolved_lua), str(smoke_iob), str(template_iob),
                   str(program), str(source_fly2)], role="SIMION", stage="prepare", limits=limits,
        inputs=[iob_builder, resolved_lua, template_iob, program, source_fly2])
    single_ion = session.declare_file(output / "fixed_single_particle.ion", "required_evidence")
    single_ion.write_bytes((source_ion.read_text(encoding="ascii").splitlines()[0] + os.linesep).encode("ascii"))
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
    return dict(actual_cells_mm=actual_cells, pa_resource_budget=pa_budget,
        accelerator_electrodes=expected_accelerator, reflectron_electrodes=expected_reflectron,
        receipts=[raw_receipt, crossing_receipt, timing_receipt, alignment_receipt],
        crossing_log=crossing_log, crossing_error=crossing_error)
