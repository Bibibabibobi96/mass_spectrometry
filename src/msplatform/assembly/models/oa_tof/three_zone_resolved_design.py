"""Derive three-zone designs from explicit scientific inputs."""
from __future__ import annotations
import math
import copy
import numpy as np
from scipy.optimize import root
from msplatform.assembly.models.oa_tof.ideal_acceptance_theory import axial_time_coefficients
from msplatform.assembly.models.oa_tof.ideal_source_comparison import IdealWorkingPoint, NumericalSourceSpec
from typing import Any, Mapping
from msplatform.contracts.machine_contracts import validate_schema
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import (
    AffineSource, OuterGeometry, derive_three_zone_state,
)
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import InnerSolution, ReflectronGeometry, compute_time_derivatives

OUTPUT_SCHEMA = "oa_three_zone_resolved_design.schema.json"

def _finite_float(value: Any, *, label: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number")
    result = float(value)
    if not math.isfinite(result):
        raise ValueError(f"{label} must be a finite number")
    return result

def _outer_values(record: Mapping[str, Any], *, label: str) -> dict[str, float]:
    names = ("d1_mm", "l23_mm", "lambda", "delta_v1_v")
    if set(record) != set(names):
        raise ValueError(f"{label} must contain exactly {names}")
    return {
        name: _finite_float(record[name], label=f"{label}.{name}") for name in names
    }

def _inner_values(record: Mapping[str, Any], *, label: str) -> dict[str, float]:
    names = ("eta", "u_r1_v", "f_r2_v_per_mm")
    if set(record) != set(names):
        raise ValueError(f"{label} must contain exactly {names}")
    return {
        name: _finite_float(record[name], label=f"{label}.{name}") for name in names
    }

def derive_working_point_design(author, *, author_record):
    """Derive exact fields and planes from the author's explicitly selected point."""
    outer_values = _outer_values(author["outer"], label="working_point.outer")
    inner_values = _inner_values(author["inner"], label="working_point.inner")
    source_record = author["source"]
    source = AffineSource.from_velocity(
        mass_to_charge_th=float(source_record["mass_to_charge_th"]),
        center_extraction_position_mm=float(source_record["center_x_mm"]),
        center_velocity_m_per_s=float(source_record["center_velocity_m_per_s"]),
        velocity_slope_m_per_s_per_mm=float(
            source_record["velocity_slope_m_per_s_per_mm"]
        ),
    )
    outer = OuterGeometry(
        zone1_length_mm=outer_values["d1_mm"],
        downstream_length_mm=outer_values["l23_mm"],
        split_fraction=outer_values["lambda"],
        zone1_voltage_drop_v=outer_values["delta_v1_v"],
        nominal_energy_per_charge_v=float(
            source_record["nominal_energy_per_charge_v"]
        ),
    )
    inner = InnerSolution(
        stage1_voltage_drop_v=inner_values["u_r1_v"],
        stage2_field_v_per_mm=inner_values["f_r2_v_per_mm"],
        eta=inner_values["eta"],
    )
    reflectron_record = author["reflectron_geometry"]
    reflectron = ReflectronGeometry(
        stage1_length_mm=float(reflectron_record["stage1_length_mm"]),
        stage2_length_mm=float(reflectron_record["stage2_length_mm"]),
        upstream_drift_mm=float(reflectron_record["upstream_drift_mm"]),
        downstream_drift_mm=float(reflectron_record["downstream_drift_mm"]),
    )
    state = derive_three_zone_state(source, outer, inner.eta)
    derivatives = compute_time_derivatives(source, state, reflectron, inner)

    focus_drift = derivatives.focus_drift_after_exit_mm
    exit_z = -focus_drift
    intermediate2_z = exit_z - state.zone3_length_mm
    intermediate1_z = intermediate2_z - state.zone2_length_mm
    repeller_z = intermediate1_z - state.zone1_length_mm
    result = {
        "schema_version": 2,
        "role": "oa_tof_three_zone_resolved_design",
        "project_id": "single_reflection_oa_tof_mass_analyzer",
        "scientific_qualification": "not_granted",
        "derivation_method": "EXPLICIT_WORKING_POINT_V2",
        "working_point": author_record,
        "source_identity": {
            "authority": "explicit_working_point.source",
            "working_point_sha256": author_record["sha256"],
            "frozen_source": dict(source_record),
        },
        "identities": {
            "topology_id": "three_zone_accelerator_ideal_v1",
            "geometry_id": "three_zone_focus_origin_planes_v1",
            "field_id": "three_zone_piecewise_uniform_ideal_field_v1",
        },
        "accelerator_topology": {
            "topology_id": "three_zone_accelerator_ideal_v1",
            "planes_global_z_mm": {
                "repeller": repeller_z,
                "intermediate1": intermediate1_z,
                "intermediate2": intermediate2_z,
                "exit": exit_z,
            },
            "potentials_v": {
                "repeller": state.repeller_v,
                "intermediate1": state.grid1_v,
                "intermediate2": state.grid2_v,
                "exit": state.exit_v,
            },
        },
        "accelerator_physics": {
            "lengths_mm": {
                "d1": state.zone1_length_mm,
                "d2": state.zone2_length_mm,
                "d3": state.zone3_length_mm,
            },
            "fields_v_per_mm": {
                "e1": state.field1_v_per_mm,
                "e2": state.field2_v_per_mm,
                "e3": state.field3_v_per_mm,
            },
            "focus_drift_after_exit_mm": focus_drift,
        },
        "reflectron": {
            "u_r1_v": inner.stage1_voltage_drop_v,
            "f_r2_v_per_mm": inner.stage2_field_v_per_mm,
        },
        "claim_limit": (
            "Ideal three-zone resolved design input; no SIMION execution, "
            "real-field scientific_qualification, manufacturing scientific_qualification, or Formal promotion."
        ),
    }
    validate_schema(result, OUTPUT_SCHEMA)
    return result


def _ideal_number(value: Any, *, label: str, positive: bool = False) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{label} must be a finite number")
    result = float(value)
    if not math.isfinite(result) or (positive and result <= 0.0):
        raise ValueError(f"{label} must be {'positive ' if positive else ''}finite")
    return result

def derive_selected_ideal_design(
    configuration: dict[str, Any], reference: dict[str, Any], selected: dict[str, Any],
    *, configuration_record: dict, manifest_record: dict, selected_record: dict,
    total_length_mm: float,
) -> dict[str, Any]:
    """Project the verified selected point without changing its scientific formulas."""

    if (
        configuration.get("role") != "ideal_acceptance_theory"
        or _ideal_number(configuration.get("design", {}).get("total_acceleration_length_mm"), label="total acceleration length") != total_length_mm
        or selected.get("full_width_mm") != 4
        or selected.get("theoretical_population_pass") is not True
        or selected.get("independent_particle_pass") is not True
    ):
        raise ValueError(f"{total_length_mm:g} mm ideal-acceptance evidence is not a frozen 4 mm pass")
    point = selected.get("point")
    if not isinstance(point, dict):
        raise ValueError("selected ideal-acceptance point is missing")
    state = point.get("state")
    inner = point.get("inner")
    source_point = point.get("design_source")
    if not all(isinstance(value, dict) for value in (state, inner, source_point)):
        raise ValueError("selected ideal-acceptance state is incomplete")
    reference_source = reference.get("source")
    reference_outer = reference.get("outer")
    if not isinstance(reference_source, dict) or not isinstance(reference_outer, dict):
        raise ValueError("ideal-acceptance reference source is incomplete")
    d1 = _ideal_number(state.get("zone1_length_mm"), label="zone1 length", positive=True)
    d2 = _ideal_number(state.get("zone2_length_mm"), label="zone2 length", positive=True)
    d3 = _ideal_number(state.get("zone3_length_mm"), label="zone3 length", positive=True)
    if not math.isclose(d1 + d2 + d3, total_length_mm, rel_tol=0.0, abs_tol=1e-6):
        raise ValueError(f"selected ideal-acceptance lengths do not sum to {total_length_mm:g} mm")
    focus = _ideal_number(point.get("focus_drift_mm"), label="focus drift", positive=True)
    exit_z = -focus
    intermediate2_z = exit_z - d3
    intermediate1_z = intermediate2_z - d2
    repeller_z = intermediate1_z - d1
    source = {
        "mass_to_charge_th": _ideal_number(reference_source.get("mass_to_charge_th"), label="source mass", positive=True),
        "charge_sign": 1,
        "center_x_mm": _ideal_number(source_point.get("center_x_mm"), label="source center", positive=True),
        "center_velocity_m_per_s": _ideal_number(reference_source.get("center_velocity_m_per_s"), label="source velocity"),
        "velocity_slope_m_per_s_per_mm": _ideal_number(reference_source.get("velocity_slope_m_per_s_per_mm"), label="source slope"),
        "nominal_energy_per_charge_v": _ideal_number(reference_outer.get("nominal_energy_per_charge_v"), label="source energy", positive=True),
    }
    if source["center_x_mm"] >= d1:
        raise ValueError("selected source center is outside the first accelerator zone")
    result = {
        "schema_version": 2,
        "role": "oa_tof_three_zone_resolved_design",
        "project_id": "single_reflection_oa_tof_mass_analyzer",
        "scientific_qualification": "not_granted",
        "derivation_method": f"IDEAL_ACCEPTANCE_{int(total_length_mm)}MM_SELECTED_POINT_V2",
        "campaign": {"campaign_id": f"ideal_acceptance_{int(total_length_mm)}mm", "file": dict(configuration_record)},
        "ideal_acceptance_evidence": {
            "configuration": dict(configuration_record),
            "run_manifest": dict(manifest_record),
            "selected_result": dict(selected_record),
            "selected_design_id": str(selected.get("design_id")),
            "full_width_mm": 4.0,
            "total_acceleration_length_mm": total_length_mm,
        },
        "source_identity": {
            "authority": "ideal_acceptance.selected_point",
            "campaign_id": f"ideal_acceptance_{int(total_length_mm)}mm",
            "campaign_sha256": configuration_record["sha256"],
            "frozen_source": source,
        },
        "identities": {
            "topology_id": "three_zone_accelerator_ideal_v1",
            "geometry_id": "three_zone_focus_origin_planes_v1",
            "field_id": "three_zone_piecewise_uniform_ideal_field_v1",
        },
        "accelerator_topology": {
            "topology_id": "three_zone_accelerator_ideal_v1",
            "planes_global_z_mm": {"repeller": repeller_z, "intermediate1": intermediate1_z, "intermediate2": intermediate2_z, "exit": exit_z},
            "potentials_v": {
                "repeller": _ideal_number(state.get("repeller_v"), label="repeller potential"),
                "intermediate1": _ideal_number(state.get("grid1_v"), label="grid1 potential"),
                "intermediate2": _ideal_number(state.get("grid2_v"), label="grid2 potential"),
                "exit": _ideal_number(state.get("exit_v"), label="exit potential"),
            },
        },
        "accelerator_physics": {
            "lengths_mm": {"d1": d1, "d2": d2, "d3": d3},
            "fields_v_per_mm": {
                "e1": _ideal_number(state.get("field1_v_per_mm"), label="field1", positive=True),
                "e2": _ideal_number(state.get("field2_v_per_mm"), label="field2", positive=True),
                "e3": _ideal_number(state.get("field3_v_per_mm"), label="field3", positive=True),
            },
            "focus_drift_after_exit_mm": focus,
        },
        "reflectron": {
            "u_r1_v": _ideal_number(inner.get("stage1_voltage_drop_v"), label="reflectron stage1", positive=True),
            "f_r2_v_per_mm": _ideal_number(inner.get("stage2_field_v_per_mm"), label="reflectron stage2", positive=True),
        },
        "claim_limit": f"Exploration-only {total_length_mm:g} mm ideal-field selected point. Square and cylindrical real fields, collection, numerical convergence, and Formal qualification remain unverified.",
    }
    validate_schema(result, OUTPUT_SCHEMA)
    return result

def _nearest_grid(value: float, grid: float) -> float:
    """Return a deterministic nearest positive grid multiple."""

    if grid <= 0.0 or not math.isfinite(grid):
        raise ValueError("axial numerical grid must be positive and finite")
    return round(value / grid) * grid

def realize_ideal_design_grid(base, configuration, reference, *, axial_grid_z_mm: float, total_length_mm: float):
    """Re-close the same selected focus equations on explicitly declared grid lengths."""
    source_values = base["source_identity"]["frozen_source"]
    source = NumericalSourceSpec(
        mass_to_charge_th=float(source_values["mass_to_charge_th"]),
        center_x_mm=float(source_values["center_x_mm"]),
        center_velocity_m_per_s=float(source_values["center_velocity_m_per_s"]),
        velocity_slope_m_per_s_per_mm=float(
            source_values["velocity_slope_m_per_s_per_mm"]
        ),
    )
    affine = source.affine()
    original_lengths = base["accelerator_physics"]["lengths_mm"]
    d1 = _nearest_grid(float(original_lengths["d1"]), axial_grid_z_mm)
    downstream = _nearest_grid(
        float(original_lengths["d2"]) + float(original_lengths["d3"]),
        axial_grid_z_mm,
    )
    d2 = _nearest_grid(float(original_lengths["d2"]), axial_grid_z_mm)
    d3 = downstream - d2
    if min(d1, d2, d3) <= 0.0 or not math.isclose(
        d1 + downstream, total_length_mm, rel_tol=0.0, abs_tol=axial_grid_z_mm / 10.0
    ):
        raise ValueError(f"grid realization does not preserve the {total_length_mm:g} mm positive-length topology")
    if not math.isclose(source.center_x_mm / axial_grid_z_mm, round(source.center_x_mm / axial_grid_z_mm), abs_tol=1e-9):
        raise ValueError("selected source center is not aligned to the requested axial grid")
    e1 = float(base["accelerator_physics"]["fields_v_per_mm"]["e1"])
    nominal_energy = float(source_values["nominal_energy_per_charge_v"])
    outer = OuterGeometry(
        zone1_length_mm=d1,
        downstream_length_mm=downstream,
        split_fraction=d2 / downstream,
        zone1_voltage_drop_v=e1 * d1,
        nominal_energy_per_charge_v=nominal_energy,
    )
    reflectron_values = reference.get("reflectron")
    if not isinstance(reflectron_values, dict):
        raise ValueError("ideal-acceptance reference reflectron is missing")
    reflectron = ReflectronGeometry(**reflectron_values)
    focus = float(base["accelerator_physics"]["focus_drift_after_exit_mm"])
    old_fields = base["accelerator_physics"]["fields_v_per_mm"]
    initial_eta = math.log(float(old_fields["e2"]) / float(old_fields["e3"]))
    initial = np.asarray(
        [initial_eta, float(base["reflectron"]["u_r1_v"]), float(base["reflectron"]["f_r2_v_per_mm"])],
        dtype=float,
    )
    half_width = 2.0

    def residual(values: np.ndarray) -> np.ndarray:
        eta, u_r1, f_r2 = (float(item) for item in values)
        if not (-20.0 < eta < 20.0 and 0.0 < u_r1 < nominal_energy and f_r2 > 0.0):
            return np.full(3, 1.0e9)
        point = IdealWorkingPoint(
            affine,
            derive_three_zone_state(affine, outer, eta),
            reflectron,
            InnerSolution(u_r1, f_r2, eta),
            focus,
            None,
        )
        return axial_time_coefficients(point, order=4)[1:4] * (
            half_width ** np.arange(1, 4)
        )

    solved = root(residual, initial, method="hybr", options={"xtol": 1.0e-10})
    solved_residual = residual(np.asarray(solved.x, dtype=float))
    tolerance = float(configuration["numerics"]["coefficient_tolerance_ns"])
    if not solved.success or not np.all(np.isfinite(solved_residual)) or np.max(np.abs(solved_residual)) > tolerance:
        raise ValueError(
            "grid-realized third-order focus closure failed: "
            f"success={solved.success}; max_scaled_residual_ns={np.max(np.abs(solved_residual)):.6g}"
        )
    eta, u_r1, f_r2 = (float(item) for item in solved.x)
    state = derive_three_zone_state(affine, outer, eta)
    exit_z = -focus
    intermediate2_z = exit_z - d3
    intermediate1_z = intermediate2_z - d2
    repeller_z = intermediate1_z - d1
    result = copy.deepcopy(base)
    result["derivation_method"] = f"IDEAL_ACCEPTANCE_{int(total_length_mm)}MM_GRID_REALIZED_V2"
    result["accelerator_topology"] = {
        "topology_id": "three_zone_accelerator_ideal_v1",
        "planes_global_z_mm": {
            "repeller": repeller_z,
            "intermediate1": intermediate1_z,
            "intermediate2": intermediate2_z,
            "exit": exit_z,
        },
        "potentials_v": {
            "repeller": state.repeller_v,
            "intermediate1": state.grid1_v,
            "intermediate2": state.grid2_v,
            "exit": state.exit_v,
        },
    }
    result["accelerator_physics"] = {
        "lengths_mm": {"d1": d1, "d2": d2, "d3": d3},
        "fields_v_per_mm": {
            "e1": state.field1_v_per_mm,
            "e2": state.field2_v_per_mm,
            "e3": state.field3_v_per_mm,
        },
        "focus_drift_after_exit_mm": focus,
    }
    result["reflectron"] = {"u_r1_v": u_r1, "f_r2_v_per_mm": f_r2}
    result["numerical_grid_realization"] = {
        "axial_grid_z_mm": float(axial_grid_z_mm),
        "zone_lengths_mm": {"d1": d1, "d2": d2, "d3": d3},
        "scaled_focus_equation_residual_ns": [float(item) for item in solved_residual],
        "method": "three_zone_a1_a2_a3_root_on_grid_realized_lengths_v1",
    }
    result["claim_limit"] = (
        f"Exploration-only {total_length_mm:g} mm/4 mm ideal-field Candidate whose plane locations and "
        "third-order focus equations were re-closed on a declared "
        f"{axial_grid_z_mm:g} mm axial grid. Square and cylindrical real fields, collection, "
        "numerical convergence, and Formal qualification remain unverified."
    )
    validate_schema(result, OUTPUT_SCHEMA)
    return result

from .paired_control_derivative import C3_SCALES

def _finite_controls(value: object, *, label: str) -> np.ndarray:
    if not isinstance(value, list) or len(value) != 3:
        raise ValueError(f"{label} must be the three physical C2 controls")
    controls = np.asarray(value, dtype=float)
    if not np.all(np.isfinite(controls)):
        raise ValueError(f"{label} must be finite")
    return controls

def _row(result: Mapping[str, Any], source_id: str) -> Mapping[str, Any]:
    if (
        result.get("stage_id") != "C2_J3"
        or result.get("conclusion") != "PASS_CONTINUE"
        or result.get("metrics", {}).get("claim_target") != "j3_local_direction"
    ):
        raise ValueError("C3 physical mapping requires a passing C2_J3 result")
    rows = result.get("metrics", {}).get("rows")
    matches = [
        row for row in rows if isinstance(row, Mapping)
        and row.get("architecture") == "three_zone" and row.get("source_id") == source_id
    ] if isinstance(rows, list) else []
    if len(matches) != 1:
        raise ValueError("C3 physical mapping requires one three-zone C2 row for the source")
    return matches[0]

def _topology(
    source: AffineSource, outer: OuterGeometry, reflectron: ReflectronGeometry,
    controls: np.ndarray,
) -> dict[str, Any]:
    inner = InnerSolution(float(controls[0]), float(controls[1]), float(controls[2]))
    state = derive_three_zone_state(source, outer, inner.eta)
    derivatives = compute_time_derivatives(source, state, reflectron, inner)
    exit_z = -float(derivatives.focus_drift_after_exit_mm)
    intermediate2_z = exit_z - state.zone3_length_mm
    intermediate1_z = intermediate2_z - state.zone2_length_mm
    repeller_z = intermediate1_z - state.zone1_length_mm
    planes = {
        "repeller": repeller_z,
        "intermediate1": intermediate1_z,
        "intermediate2": intermediate2_z,
        "exit": exit_z,
    }
    potentials = {
        "repeller": state.repeller_v,
        "intermediate1": state.grid1_v,
        "intermediate2": state.grid2_v,
        "exit": state.exit_v,
    }
    if not all(planes[left] < planes[right] for left, right in zip(planes, tuple(planes)[1:])):
        raise ValueError("C2 J3 mapping produces unordered accelerator planes")
    if not all(potentials[left] > potentials[right] for left, right in zip(potentials, tuple(potentials)[1:])):
        raise ValueError("C2 J3 mapping produces an inverted accelerator field")
    return {
        "accelerator_topology": {
            "topology_id": "three_zone_accelerator_ideal_v1",
            "planes_global_z_mm": planes,
            "potentials_v": potentials,
        },
        "reflectron": {"u_r1_v": inner.stage1_voltage_drop_v, "f_r2_v_per_mm": inner.stage2_field_v_per_mm},
        "accelerator_physics": {
            "lengths_mm": {"d1": state.zone1_length_mm, "d2": state.zone2_length_mm, "d3": state.zone3_length_mm},
            "fields_v_per_mm": {"e1": state.field1_v_per_mm, "e2": state.field2_v_per_mm, "e3": state.field3_v_per_mm},
            "focus_drift_after_exit_mm": derivatives.focus_drift_after_exit_mm,
        },
    }

def _validate_zero_design(variant: Mapping[str, Any], candidate: Mapping[str, Any]) -> None:
    if (type(candidate.get("schema_version")) is not int or candidate["schema_version"] != 2
            or candidate.get("role") != "oa_tof_three_zone_resolved_design"):
        raise ValueError("C3 physical mapping Candidate identity differs")
    try:
        expected = candidate["accelerator_topology"]
        observed = variant["accelerator_topology"]
        for section, names in (("planes_global_z_mm", ("repeller", "intermediate1", "intermediate2", "exit")), ("potentials_v", ("repeller", "intermediate1", "intermediate2", "exit"))):
            if any(not math.isclose(float(observed[section][name]), float(expected[section][name]), rel_tol=1e-10, abs_tol=1e-10) for name in names):
                raise ValueError("C2 J3 zero point differs from the frozen Candidate")
        if any(not math.isclose(float(variant["reflectron"][name]), float(candidate["reflectron"][name]), rel_tol=1e-10, abs_tol=1e-10) for name in ("u_r1_v", "f_r2_v_per_mm")):
            raise ValueError("C2 J3 zero point differs from the frozen Candidate")
    except (KeyError, TypeError, ValueError) as exc:
        if "frozen Candidate" in str(exc):
            raise
        raise ValueError("C3 physical mapping Candidate topology is incomplete") from exc

def derive_c3_control_family(author, result, source_id, *, author_record, result_record, base_design=None, base_design_record=None):
    """Derive all five controls from the passing C2 direction without choosing a new root."""
    row = _row(result, source_id)
    directions = row.get("directions")
    if not isinstance(directions, Mapping):
        raise ValueError("C2 J3 directions are absent")
    zero = _finite_controls(directions.get("zero", {}).get("controls"), label="C2 zero controls")
    improve = _finite_controls(directions.get("improve", {}).get("controls"), label="C2 improve controls")
    worsen = _finite_controls(directions.get("worsen", {}).get("controls"), label="C2 worsen controls")
    forward, reverse = improve - zero, zero - worsen
    if not np.allclose(forward, reverse, rtol=1e-7, atol=1e-10):
        raise ValueError("C2 improve/zero/worsen controls do not define a symmetric local direction")
    if not np.any(np.abs(forward) > 0.0):
        raise ValueError("C2 J3 physical direction is zero")

    frozen = author["source"]
    source = AffineSource.from_velocity(
        mass_to_charge_th=float(frozen["mass_to_charge_th"]),
        center_extraction_position_mm=float(frozen["center_x_mm"]),
        center_velocity_m_per_s=float(frozen["center_velocity_m_per_s"]),
        velocity_slope_m_per_s_per_mm=float(frozen["velocity_slope_m_per_s_per_mm"]),
    )
    anchor = author["outer"]
    outer = OuterGeometry(
        float(anchor["d1_mm"]), float(anchor["l23_mm"]), float(anchor["lambda"]),
        float(anchor["delta_v1_v"]), float(frozen["nominal_energy_per_charge_v"]),
    )
    reflectron = ReflectronGeometry(**author["reflectron_geometry"])
    variants = []
    for scale in C3_SCALES:
        controls = zero + float(scale) * forward
        variants.append({
            "scale_h": scale,
            "inner_controls": {
                "u_r1_v": float(controls[0]),
                "f_r2_v_per_mm": float(controls[1]),
                "eta": float(controls[2]),
            },
            **_topology(source, outer, reflectron, controls),
            "requires_pa_rebuild": True,
        })
    if base_design is not None:
        _validate_zero_design(variants[2],base_design)
    return {
        "schema_version": 2,
        "role": "oa_tof_c3_j3_physical_control_family",
        "scientific_qualification": "not_granted",
        "source_id": source_id,
        "author_input": dict(author_record),
        "c2_j3_result": dict(result_record),
        "base_design": base_design_record,
        "raw_control_h": {"u_r1_v": float(forward[0]), "f_r2_v_per_mm": float(forward[1]), "eta": float(forward[2])},
        "variants": variants,
        "claim_limit": "Exact C2-to-physical mapping only; no PA, SIMION, derivative, transmission, or peak-width result.",
    }

def derive_c3_variant_design(base, family, scale_h, *, base_record, family_record):
    """Project one explicitly selected finite-difference point into the current design contract."""
    validate_schema(base, "oa_three_zone_resolved_design.schema.json")
    if (type(family.get("schema_version")) is not int or family["schema_version"] != 2
            or family.get("role") != "oa_tof_c3_j3_physical_control_family"
            or family.get("scientific_qualification") != "not_granted"):
        raise ValueError("C3 physical family identity differs")
    binding = family.get("base_design")
    if not isinstance(binding, Mapping) or any(binding.get(key) != base_record[key] for key in ("bytes","sha256")):
        raise ValueError("C3 physical family is not bound to this Candidate")
    variants = family.get("variants")
    if (not isinstance(variants,list) or len(variants)!=5 or any(not isinstance(item,Mapping) for item in variants)
            or sorted(_finite_float(item.get('scale_h'),label='C3 scale') for item in variants)!=list(C3_SCALES)):
        raise ValueError('C3 physical family must contain the exact five scales')
    scale_h=_finite_float(scale_h,label='selected C3 scale')
    matches = [item for item in variants if isinstance(item, Mapping) and float(item.get("scale_h", math.nan)) == scale_h] if isinstance(variants, list) else []
    if len(matches) != 1:
        raise ValueError("C3 physical family does not contain the requested scale")
    variant = matches[0]
    result = copy.deepcopy(base)
    result["derivation_method"] = "C3_J3_EXACT_LOCAL_DIRECTION_V2"
    result["accelerator_topology"] = variant["accelerator_topology"]
    result["accelerator_physics"] = variant["accelerator_physics"]
    result["reflectron"] = variant["reflectron"]
    result["c3_j3_evidence"] = {
        "physical_family": dict(family_record),
        "scale_h": scale_h,
    }
    result["claim_limit"] = "C3 J3 local Candidate only; requires PA rebuild and does not establish a real-field result."
    validate_schema(result, "oa_three_zone_resolved_design.schema.json")
    return result
