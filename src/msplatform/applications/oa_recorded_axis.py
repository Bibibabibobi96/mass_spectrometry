"""Compare only authenticated recorded OA axis fields and optional paired trajectories."""
from __future__ import annotations
import csv
import json
from contextlib import ExitStack
from pathlib import Path
from typing import Any,Mapping
import numpy as np
from msplatform.analysis.axis_field_transport import integrate_axis_to_plane_us,load_total_axis_field
from msplatform.execution.native_source_guard import guard_historical_run
from msplatform.results.oa_recorded_three_zone import read_recorded_three_zone_axis_source

_DT_US=(1.0e-4,5.0e-5,2.5e-5)

def _canonical(value: Any) -> str:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True)

def _same(label: str, first: Any, second: Any) -> None:
    if _canonical(first) != _canonical(second):
        raise ValueError(f"square/cylindrical {label} differs; paired axis comparison is invalid")

def _integral(field_z: np.ndarray, field_ez: np.ndarray, start: float, stop: float) -> float:
    endpoint_tolerance_mm = 1.0e-9
    if not (
        field_z[0] - endpoint_tolerance_mm <= start < stop
        <= field_z[-1] + endpoint_tolerance_mm
    ):
        raise ValueError("axis export does not cover the recorded design accelerator planes")
    inside = (field_z > start) & (field_z < stop)
    z = np.concatenate(([start], field_z[inside], [stop]))
    return float(np.trapezoid(np.interp(z, field_z, field_ez), z))

def _drop_report(field_path: Path, planes: Mapping[str, Any], potentials: Mapping[str, Any]) -> dict[str, Any]:
    field = load_total_axis_field(field_path)
    roles = (("zone1", "repeller", "intermediate1"), ("zone2", "intermediate1", "intermediate2"), ("zone3", "intermediate2", "exit"))
    rows = []
    for name, start_role, stop_role in roles:
        start, stop = float(planes[start_role]), float(planes[stop_role])
        intended = float(potentials[start_role]) - float(potentials[stop_role])
        observed = _integral(field.z_mm, field.ez_v_per_mm, start, stop)
        rows.append({"zone": name, "z_start_mm": start, "z_stop_mm": stop, "intended_drop_v": intended, "exported_integral_ez_dz_v": observed, "difference_v": observed - intended})
    total = _integral(field.z_mm, field.ez_v_per_mm, float(planes["repeller"]), float(planes["exit"]))
    intended_total = float(potentials["repeller"]) - float(potentials["exit"])
    return {"axis_field_csv": str(field_path.resolve()), "zones": rows, "whole_accelerator": {"intended_drop_v": intended_total, "exported_integral_ez_dz_v": total, "difference_v": total - intended_total}}

def _field_difference(square_path: Path, cylindrical_path: Path) -> dict[str, float]:
    square, cylindrical = load_total_axis_field(square_path), load_total_axis_field(cylindrical_path)
    start, stop = max(square.z_mm[0], cylindrical.z_mm[0]), min(square.z_mm[-1], cylindrical.z_mm[-1])
    if not start < stop:
        raise ValueError("square/cylindrical axis exports have no common interval")
    grid = np.unique(np.concatenate((square.z_mm[(square.z_mm >= start) & (square.z_mm <= stop)], cylindrical.z_mm[(cylindrical.z_mm >= start) & (cylindrical.z_mm <= stop)])))
    difference = np.interp(grid, square.z_mm, square.ez_v_per_mm) - np.interp(grid, cylindrical.z_mm, cylindrical.ez_v_per_mm)
    return {"common_z_min_mm": float(start), "common_z_max_mm": float(stop), "sample_count": int(grid.size), "ez_difference_rms_v_per_mm": float(np.sqrt(np.mean(difference ** 2))), "ez_difference_max_abs_v_per_mm": float(np.max(np.abs(difference)))}

def _checkpoint_states(path: Path) -> tuple[dict[int, tuple[float, float]], float]:
    states: dict[int, tuple[float, float]] = {}
    exits: dict[int, float] = {}
    with path.open(newline="", encoding="utf-8") as stream:
        for row in csv.DictReader(stream):
            particle_id = int(row["particle_id"])
            if row.get("event") == "pre_pulse_state":
                if particle_id in states:
                    raise ValueError("duplicate pre_pulse_state in trajectory receipt")
                states[particle_id] = (float(row["z_mm"]), float(row["vz_mm_per_us"]))
            elif row.get("event") == "local_accelerator_exit":
                exits[particle_id] = float(row["z_mm"])
    common = set(states).intersection(exits)
    if not common or set(states) != common or set(exits) != common:
        raise ValueError("trajectory receipt lacks one complete pre-pulse-to-local-exit cohort")
    planes = np.asarray([exits[item] for item in sorted(common)], dtype=float)
    if not np.all(np.isfinite(planes)) or np.ptp(planes) > 1.0e-9:
        raise ValueError("trajectory receipt local exit is not one shared plane")
    return states, float(planes[0])

def _integrator_report(axis_run: Mapping[str, Any], trajectory: Mapping[str,Any] | None) -> dict[str, Any]:
    """Use saved artifacts only; never run a solver or manufacture a state."""
    if trajectory is None:
        return {"status": "NOT_RUN", "reason": "No trajectory run was supplied.", "required_interface": {"trajectory_run": "successful paired full-flight run with results/single_flight_particle_checkpoints.csv", "required_events": ["pre_pulse_state", "local_accelerator_exit"]}}
    for label in ("design_source_sha256", "planes_global_z_mm", "potentials_v", "numerics", "pulse", "source"):
        _same(f"trajectory attachment {label}", axis_run[label], trajectory[label])
    states, exit_plane = _checkpoint_states(trajectory["checkpoint_path"])
    source = axis_run["particle_species"]
    field = load_total_axis_field(axis_run["field_path"])
    elapsed_by_dt: dict[str, float] = {}
    for dt_us in _DT_US:
        values = [integrate_axis_to_plane_us(field, z0_mm=z, vz0_mm_per_us=vz, z_stop_mm=exit_plane, mass_to_charge_th=float(source["mass_to_charge_th"]), charge_sign=int(source["charge_sign"]), dt_us=dt_us) for z, vz in states.values()]
        elapsed_by_dt[str(dt_us)] = float(np.mean(values) * 1000.0)
    fine, previous = elapsed_by_dt[str(_DT_US[-1])], elapsed_by_dt[str(_DT_US[-2])]
    return {"status": "RUN", "trajectory_run": trajectory["run_directory"], "particle_count": len(states), "local_exit_z_mm": exit_plane, "mean_pre_pulse_to_local_exit_ns_by_dt_us": elapsed_by_dt, "finest_pair_relative_difference": abs(fine - previous) / max(abs(fine), 1.0e-15)}

def compare_recorded_axis_sources(*,square_manifest,cylindrical_manifest,square_trajectory_manifest=None,cylindrical_trajectory_manifest=None):
    """Hold each explicit immutable source through the complete read-only comparison."""
    with ExitStack() as held:
        def read(reference,axis):
            source=held.enter_context(guard_historical_run(reference,
                expected_project='rf_multipole_ion_optics_to_single_reflection_oa_tof_mass_analyzer',
                expected_mode='rf_to_oatof_simion_single_flight'))
            return read_recorded_three_zone_axis_source(source,require_axis_field=axis)
        square=read(square_manifest,True);cylindrical=read(cylindrical_manifest,True)
        square_trajectory_run=None if square_trajectory_manifest is None else read(square_trajectory_manifest,False)
        cylindrical_trajectory_run=None if cylindrical_trajectory_manifest is None else read(cylindrical_trajectory_manifest,False)
        for label in ("design_source_sha256", "planes_global_z_mm", "potentials_v", "rings", "numerics", "pulse", "source"):
            _same(label, square[label], cylindrical[label])
        if square["realization_id"] == cylindrical["realization_id"]:
            raise ValueError("paired runs must declare distinct accelerator realizations")
        result={"schema_version": 2, "role": "oa_tof_recorded_axis_realization_comparison", "claim_limit": "Post-run on-axis real-PA comparison only. It does not establish transverse equivalence, collection, peak width, resolution, or a Formal result.", "conclusion": "PASS_CONTINUE", "identities": {key: square[key] for key in ("design_source_sha256", "planes_global_z_mm", "potentials_v", "rings", "numerics", "pulse", "source")}, "realizations": {"square": {"run_directory": square["run_directory"], "realization_id": square["realization_id"], "integrated_drops": _drop_report(square["field_path"], square["planes_global_z_mm"], square["potentials_v"])}, "cylindrical": {"run_directory": cylindrical["run_directory"], "realization_id": cylindrical["realization_id"], "integrated_drops": _drop_report(cylindrical["field_path"], cylindrical["planes_global_z_mm"], cylindrical["potentials_v"]) }}, "square_minus_cylindrical_axis_field_diagnostic": _field_difference(square["field_path"], cylindrical["field_path"]), "independent_axis_integrator": {"square": _integrator_report(square, square_trajectory_run), "cylindrical": _integrator_report(cylindrical, cylindrical_trajectory_run)}, "claims_supported": ["The two supplied successful runs consumed one recorded design, identical axial planes/potentials/rings/numerics/pulse/source identities, and exported comparable on-axis fields."], "claims_prohibited": ["The square and cylindrical three-dimensional fields are identical.", "Either realization has better collection, peak width, resolution, or transverse performance."]}
        result['sources']={'square':dict(square_manifest),'cylindrical':dict(cylindrical_manifest),
            **({} if square_trajectory_manifest is None else {'square_trajectory':dict(square_trajectory_manifest)}),
            **({} if cylindrical_trajectory_manifest is None else {'cylindrical_trajectory':dict(cylindrical_trajectory_manifest)})}
        return result
