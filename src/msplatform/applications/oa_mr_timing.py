"""Admit sealed complete-cohort evidence and publish OA-MR timing or TE1 diagnostics."""
from __future__ import annotations
import argparse
from collections import Counter
import hashlib
import json
import math
import sys
from pathlib import Path
from typing import Any, Iterable, Sequence
import numpy as np
from msplatform.results.mr_bunch_source import read_bunch_source_state_table
from msplatform.io.strict_json import load_json_object, parse_json_object
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import record_path
from msplatform.execution.retention import verify_record
from msplatform.applications.mr_bunch_source import (
    resolve_bunch_source_interval,
)
from msplatform.components.multi_reflection_tof.mirror_l0 import derive_mirror_l0_slope_tolerance_per_v
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.components.multi_reflection_tof.native_field_science import _te1_reference
from msplatform.analysis.mr_observations import collision_diagnostics
from msplatform.adapters.simion.mr_observations import read_scientific_events
from msplatform.applications.oa_mr_trial import _resolve_trial_geometry
from msplatform.analysis.mr_observations import _collision_geometry_projection

import msplatform.analysis.oa_mr_timing as _timing

_PROJECT = "multi_reflection_tof"


_MODE = "oa_mr"


def _load_object(path: Path, label: str) -> dict[str, Any]:
    return load_json_object(path, error_type=ModelContractError)


def read_detector_focus_sample(record: dict[str, Any]) -> dict[str, Any]:
    """Read an exact diagnostic, without inventing a missing controlled pair."""
    verify_record("focus diagnostic", record)
    path = record_path(record)
    value = _load_object(path, "focus diagnostic")
    if (value.get("schema_version") != 1
            or value.get("role") != "mrtof_source_z_energy_timing_diagnostic"
            or value.get("status") != "candidate_diagnostic"):
        raise ModelContractError("focus diagnostic identity is invalid")
    try:
        controlled = value["controlled_detector_focus"]
        timing = value["terminal_plane_diagnostic"]["detector_plane"]["absolute_time"]
        median = timing["median"]
        count = value["cohort"]["particle_count"]
        hits = value["cohort"]["detector_hit_count"]
        if (type(count) is not int or count < 2 or type(hits) is not int
                or not 0 <= hits <= count):
            raise ValueError("invalid cohort")
        sample = dict(diagnostic=str(path), median_tof_us=median,
                      detector_hits=hits, particle_count=count,
                      controlled_particle_ids=controlled["particle_ids"])
        if controlled["status"] == "unavailable":
            reason = controlled["reason"]
            if reason != "one_or_both_controlled_z_particles_did_not_reach_detector":
                raise ValueError("invalid unavailable reason")
            return dict(sample, available=False, slope_us_per_mm=None, reason=reason)
        slope = controlled["dt_d_initial_z_us_per_mm"]
        if (controlled["status"] != "observed" or hits < 2
                or isinstance(slope, bool) or not math.isfinite(slope)
                or isinstance(median, bool) or not math.isfinite(median) or median <= 0):
            raise ValueError("invalid observed response")
        return dict(sample, available=True, slope_us_per_mm=slope)
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError("diagnostic lacks a controlled detector-plane response") from error


def candidate_qualification(request: dict[str, Any]) -> dict[str, Any]:
    """Apply the existing Candidate outcome precedence to actual final receipts."""
    from msplatform.components.multi_reflection_tof.collection_gate import accepted_receipt

    resolution = request["measured_resolution"]
    resolution_ok = resolution is not None and resolution >= request["minimum_resolution"]
    collection_ok = request["collection"] is not None and accepted_receipt(request["collection"])
    center_ok = bool(request["center"])
    if request["reclosure_exhausted"]:
        outcome = "warning_center_workpoint_reclosure_exhausted__continue_parameter_scan"
    elif not center_ok:
        outcome = "warning_center_workpoint_shifted__reclose_required"
    elif not collection_ok:
        outcome = "warning_collection_below_preferred__continue_parameter_scan"
    elif not request["focus_converged"]:
        outcome = "warning_focus_not_converged__continue_parameter_scan"
    elif not resolution_ok:
        outcome = "warning_resolution_below_target__continue_parameter_scan"
    else:
        outcome = "within_tolerance"
    return dict(workflow_outcome=outcome, resolution_satisfied=resolution_ok,
                collection_satisfied=collection_ok, center_workpoint_satisfied=center_ok,
                qualification="paired_n100_candidate_within_tolerance" if outcome == "within_tolerance"
                else "paired_n100_candidate_warning__continue_parameter_scan")


def candidate_policy(request: dict[str, Any]) -> dict[str, Any]:
    """Dispatch one complete in-memory Candidate feedback packet, without I/O."""
    action = request["action"]
    if action == "campaign_comparison":
        from msplatform.analysis.mr_condition_comparison import project_detector_comparison, compare_condition_grid
        rows, identities = [], []
        for condition in request["conditions"]:
            rows.append({**condition["row"], "baseline": project_detector_comparison(condition["baseline"]),
                         "focused": project_detector_comparison(condition["focused"])})
            identities.append(condition["focused"]["peak_contract_identity"] if condition["focused"] is not None else None)
        return dict(compare_condition_grid(rows, identities), schema_version=2,
                    role="mrtof_native_candidate_campaign_comparison")
    if action == "focus_configuration":
        return _timing.candidate_focus_configuration(request["radius_mm"], request["minimum_resolution"])
    if action == "center_feedback":
        from msplatform.components.multi_reflection_tof.workpoint_controller_state import center_residual_gate
        result = center_residual_gate(request["status"], request["names"], request["residuals"], request["tolerances"])
        if request.get("focus") is not None:
            result["focus"] = _timing.candidate_focus_decision(**request["focus"], center=result["passed"])
        return result
    if action in ("focus_feedback", "diagnostic_feedback"):
        result = {"focus": _timing.candidate_focus_decision(**request["focus"])}
        if action == "diagnostic_feedback":
            result["z0"] = _timing.classify_z0_focus(request["z0"], request["detector_fwhm"],
                result["focus"]["tolerance_us_per_mm"], request["focus"]["minimum_resolution"])
            if request.get("qualification") is not None:
                result["qualification"] = candidate_qualification(request["qualification"])
        return result
    raise ModelContractError(f"Unknown Candidate policy action: {action}")


def diagnostic_feedback(request: dict[str, Any]) -> dict[str, Any]:
    """Project exact timing evidence into the existing scientific decision kernel."""
    sample = read_detector_focus_sample(request["diagnostic"])
    value = _load_object(record_path(request["diagnostic"]), "focus diagnostic")
    z0 = value.get("central_plane_focus_history", {}).get("target_return_crossing")
    fwhm = None
    if isinstance(z0, dict) and z0.get("status") == "observed":
        fwhm = value["terminal_plane_diagnostic"]["detector_plane"]["absolute_time"]["fwhm"]
    return candidate_policy(dict(
        action="diagnostic_feedback", z0=z0, detector_fwhm=fwhm,
        qualification=request.get("qualification"),
        focus=dict(sample=sample, minimum_resolution=request["minimum_resolution"],
                   source_span_mm=request["source_span_mm"])))


def _collision_loss_diagnostic(
    run_dir: Path, observation: dict[str, Any], selected_events: dict[tuple[str, int], list[dict[str, Any]]],
) -> dict[str, Any]:
    cohort = observation["cohort_analysis"]
    keys = (
        "collision_component_histogram", "electrode_id_histogram",
        "collision_particles", "dominant_collision_component",
    )
    if all(key in cohort for key in keys):
        result = {key: cohort[key] for key in keys}
    else:
        trial_path = run_dir / "results" / "two_prism_trial_materialization.json"
        if not trial_path.is_file():
            return {
                "status": "unavailable__collision_geometry_not_frozen",
                "collision_component_histogram": {}, "electrode_id_histogram": {},
                "collision_particles": [], "dominant_collision_component": None,
                "p2_collision_surface_histogram": {},
            }
        trial = _load_object(
            trial_path,
            "trial materialization",
        )
        geometry = trial.get("collision_geometry")
        if not isinstance(geometry, dict):
            accelerator_geometry_authority = trial.get("accelerator_geometry_authority")
            if not isinstance(accelerator_geometry_authority, dict):
                return {
                    "status": "unavailable__collision_geometry_not_frozen",
                    "reason": "original collision geometry and complete frozen OA authority are unavailable",
                    "collision_component_histogram": {}, "electrode_id_histogram": {},
                    "collision_particles": [], "dominant_collision_component": None,
                    "p2_collision_surface_histogram": {},
                }
            reviewed = _load_object(
                run_dir / "simion" / "simion_prototype_contract.json",
                "reviewed geometry contract",
            )
            trajectory = _load_object(
                run_dir / "simion" / "trajectory_contract.json",
                "trajectory contract",
            )
            accelerator = _load_object(
                run_dir / "simion" / "accelerator_geometry_contract.json",
                "accelerator geometry contract",
            )
            reviewed["accelerator"]["detector_return_path"] = trajectory["accelerator"][
                "detector_return_path"
            ]
            resolved = _resolve_trial_geometry(reviewed, trajectory, accelerator,
                accelerator_geometry_authority=accelerator_geometry_authority)
            geometry = _collision_geometry_projection(resolved)
        result = collision_diagnostics(
            [event for matches in selected_events.values() for event in matches], geometry,
        )
    p2_surfaces = Counter()
    tolerance = 0.250000001
    for particle in result["collision_particles"]:
        if particle["component"] != "p2_central_prism_ground_shield":
            continue
        if abs(abs(float(particle["z_mm"])) - 97.0) <= tolerance:
            p2_surfaces["stripe_side_y_end_lip"] += 1
        elif abs(abs(float(particle["x_mm"])) - 2.0) <= tolerance:
            p2_surfaces["beam_channel_x_sidewall"] += 1
        else:
            p2_surfaces["other"] += 1
    result["p2_collision_surface_histogram"] = dict(sorted(p2_surfaces.items()))
    return result


def _detector_plane_initial_z_slope(path: Path) -> float:
    """Read detector-plane arrival-time dt/dz in us/mm from one diagnostic."""
    value = _load_object(path, "source-z timing diagnostic")
    controlled = value.get("controlled_detector_focus")
    if isinstance(controlled, dict):
        if controlled.get("status") != "observed":
            raise ModelContractError(
                "controlled detector-plane focus pair did not both reach the detector"
            )
        try:
            slope = float(controlled["dt_d_initial_z_us_per_mm"])
        except (KeyError, TypeError, ValueError) as error:
            raise ModelContractError(
                "controlled detector-plane focus response is incomplete"
            ) from error
        if not math.isfinite(slope):
            raise ModelContractError(
                "controlled detector-plane focus response must be finite"
            )
        return slope
    try:
        hit_count = int(value["cohort"]["detector_hit_count"])
        association = value["terminal_plane_diagnostic"]["detector_plane"][
            "absolute_time"
        ]["initial_z_association"]
        slope = float(association["slope"])
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError(
            "source-z timing diagnostic lacks detector-plane dt/dz evidence"
        ) from error
    if (
        value.get("schema_version") != 1
        or value.get("role") != "mrtof_source_z_energy_timing_diagnostic"
        or value.get("status") != "candidate_diagnostic"
    ):
        raise ModelContractError("source-z timing diagnostic identity is invalid")
    if hit_count < 2:
        raise ModelContractError(
            "source-z timing diagnostic requires at least two detector hits"
        )
    if association.get("status") != "descriptive_linear_association":
        raise ModelContractError("detector-plane initial-z association is unavailable")
    if association.get("slope_unit") != "us/mm" or not math.isfinite(slope):
        raise ModelContractError("detector-plane dt/dz must be finite and use us/mm")
    return slope


def derive_mirror_te1_voltage_delta(
    mirror_voltages_v: Sequence[float], jacobian: Sequence[Sequence[float]],
    gamma_gradient: Sequence[float], *, fine_fraction: float,
) -> list[float]:
    """Compute the fine, gamma-orthogonal B–E voltage direction at this mirror point."""
    base = _timing._finite_vector(list(mirror_voltages_v), 5, "mirror voltages")
    if not isinstance(jacobian, (list, tuple)) or len(jacobian) != 3:
        raise ModelContractError("mirror correction lacks a 3-by-4 Jacobian")
    rows = [_timing._finite_vector(list(row) if isinstance(row, tuple) else row, 4, "mirror slope Jacobian row") for row in jacobian]
    gamma = _timing._finite_vector(
        list(gamma_gradient) if isinstance(gamma_gradient, tuple) else gamma_gradient, 4,
        "mirror gamma gradient",
    )
    if not math.isfinite(fine_fraction) or not 0.0 < fine_fraction < 1.0:
        raise ModelContractError("fine relative voltage step must be between zero and one")
    if any(voltage == 0.0 for voltage in base[1:]):
        raise ModelContractError("TE1 requires nonzero active mirror voltages")
    system = np.asarray([*rows, gamma], dtype=float)
    if np.linalg.matrix_rank(system) != 4:
        raise ModelContractError("mirror TE1 Jacobian is not full rank")
    direction = np.linalg.solve(system, np.asarray([1.0, 1.0, 1.0, 0.0]))
    relative = np.abs(direction / np.asarray(base[1:], dtype=float))
    scale = fine_fraction / float(np.max(relative))
    delta = direction * scale
    if delta[int(np.argmax(np.abs(delta / np.asarray(base[1:]))))] > 0.0:
        delta *= -1.0
    return delta.tolist()


def build_te1_reference_from_mirror_jacobian(
    *, mirror_point_path: Path, mirror_correction_path: Path,
    contract_path: Path, output_path: Path,
) -> dict[str, Any]:
    """Derive the current mirror's TE1 direction from its existing Jacobian."""
    point = _load_object(mirror_point_path, "fixed-grid mirror point")
    correction = _load_object(mirror_correction_path, "mirror correction result")
    contract = _load_object(contract_path, "MR-TOF contract")
    base = _timing._finite_vector(point.get("mirror_voltages_v"), 5, "mirror voltages")
    jacobian = correction.get("updated_local_slope_jacobian_per_v2")
    try:
        fine_fraction = float(
            contract["downstream_fixed_grid_workpoint_profile"]
            ["jacobian_relative_step_tiers"]["fine"]
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError("fine relative voltage step is invalid") from error
    delta = derive_mirror_te1_voltage_delta(
        base, jacobian, correction.get("updated_fine_gamma_gradient_per_v"),
        fine_fraction=fine_fraction,
    )
    target = [0.0, *(base[index + 1] + float(delta[index]) for index in range(4))]
    result = {
        "schema_version": 1,
        "role": "mrtof_terminal_time_mirror_voltage_variation",
        "status": "screening_candidate_materialized",
        "qualification": "diagnostic_only__complete_3d_detector_response_pending",
        "mode": "TE1",
        "coordinate": 1.0,
        "base_mirror_voltages_v": base,
        "target_mirror_voltages_v": target,
        "voltage_delta_v": delta,
        "derivation": {
            "method": "current_mirror_l0_common_slope__gamma_orthogonal_jacobian_solve",
            "relative_voltage_step": fine_fraction,
        },
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return result


def materialize_scaled_te1_variation(
    *, reference_path: Path, coordinate: float, output_path: Path,
    detector_plane_root_fit: dict[str, Any] | None = None,
    mirror_period_path: Path | None = None,
    mirror_correction_path: Path | None = None,
    contract_path: Path | None = None,
) -> dict[str, Any]:
    """Scale one measured TE1 direction continuously without quantizing voltage."""
    _, reference_coordinate, base, reference_delta = _te1_reference(reference_path)
    coordinate = float(coordinate)
    if not math.isfinite(coordinate):
        raise ModelContractError("TE1 coordinate must be finite")
    scale = coordinate / reference_coordinate
    delta = [scale * value for value in reference_delta]
    target = [0.0, *(base[index + 1] + delta[index] for index in range(4))]
    result: dict[str, Any] = {
        "schema_version": 1,
        "role": "mrtof_terminal_time_mirror_voltage_variation",
        "status": "screening_candidate_materialized",
        "qualification": "diagnostic_only__complete_3d_detector_response_pending",
        "mode": "TE1",
        "coordinate": coordinate,
        "base_mirror_voltages_v": base,
        "target_mirror_voltages_v": target,
        "voltage_delta_v": delta,
    }
    if detector_plane_root_fit is not None:
        result["detector_plane_root_fit"] = detector_plane_root_fit
    gate_paths = (mirror_period_path, mirror_correction_path, contract_path)
    if any(path is not None for path in gate_paths):
        if not all(path is not None for path in gate_paths):
            raise ModelContractError(
                "mirror period, correction, and contract are required together"
            )
        period = _load_object(mirror_period_path, "mirror period result")
        correction = _load_object(mirror_correction_path, "mirror correction result")
        contract = _load_object(contract_path, "MR-TOF contract")
        slopes = _timing._finite_vector(
            period.get("simion_normalized_period_slopes_per_v"), 3,
            "mirror period slopes",
        )
        energies = _timing._finite_vector(
            period.get("energy_centers_ev"), 3, "mirror energy nodes"
        )
        jacobian = correction.get("updated_local_slope_jacobian_per_v2")
        if not isinstance(jacobian, list) or len(jacobian) != 3:
            raise ModelContractError("mirror correction lacks a 3-by-4 Jacobian")
        rows = [
            _timing._finite_vector(row, 4, "mirror slope Jacobian row") for row in jacobian
        ]
        try:
            budget = contract["mirror"]["theory_requirements"]["l0_acceptance_budget"]
            tolerance = derive_mirror_l0_slope_tolerance_per_v(
                float(budget["minimum_mass_resolution"]),
                float(budget["mirror_time_width_fraction"]),
                tuple(energies),
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ModelContractError("mirror L0 acceptance budget is invalid") from error
        projected_change = [
            sum(row[index] * delta[index] for index in range(4)) for row in rows
        ]
        predicted = [
            slopes[index] + projected_change[index] for index in range(3)
        ]
        accepted = all(abs(value) <= tolerance for value in predicted)
        result["mirror_l0_gate_prediction"] = {
            "method": "current_fixed_grid_local_jacobian_linear_prediction",
            "accepted": accepted,
            "acceptance_tolerance_per_v": tolerance,
            "base_normalized_period_slopes_per_v": slopes,
            "projected_slope_change_per_v": projected_change,
            "predicted_normalized_period_slopes_per_v": predicted,
            "authority": "advisory_local_bare_mirror_prediction__not_a_terminal_system_gate",
        }
        if not accepted:
            result["qualification"] = (
                "bare_mirror_prediction_outside_old_zero_slope_budget__"
                "complete_system_response_required"
            )
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(
        json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n"
    )
    return result


def materialize_te1_fine_probe(
    *, reference_path: Path, baseline_coordinate: float, output_path: Path,
    mirror_period_path: Path, mirror_correction_path: Path,
    contract_path: Path,
) -> dict[str, Any]:
    """Step negatively along TE1 by the contract fine fraction of actual voltages.

    Coordinates are absolute: U(c)=U_base+c*dU/dc. The step is relative to
    U(baseline), not the reference zero point, including after P/S reclosure.
    Invalid active voltages or an unrepresentable step fail before materializing.
    """
    baseline_coordinate = float(baseline_coordinate)
    if not math.isfinite(baseline_coordinate):
        raise ModelContractError("TE1 baseline coordinate must be finite")
    _, reference_coordinate, base, reference_delta = _te1_reference(reference_path)
    contract = _load_object(contract_path, "MR-TOF contract")
    try:
        fraction = float(contract["downstream_fixed_grid_workpoint_profile"]
                         ["jacobian_relative_step_tiers"]["fine"])
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError("fine relative voltage step is invalid") from error
    if not math.isfinite(fraction) or not 0.0 < fraction < 1.0:
        raise ModelContractError("fine relative voltage step must be between zero and one")
    ratios = []
    for voltage, delta in zip(base[1:], reference_delta, strict=True):
        direction = delta / reference_coordinate
        if direction == 0.0:
            continue
        current_voltage = voltage + baseline_coordinate * direction
        if not math.isfinite(current_voltage) or current_voltage == 0.0:
            raise ModelContractError("TE1 fine probe requires finite nonzero active voltages")
        ratios.append(abs(direction / current_voltage))
    if not ratios or not math.isfinite(max(ratios)) or max(ratios) == 0.0:
        raise ModelContractError("TE1 reference direction has no finite voltage response")
    coordinate = baseline_coordinate - fraction / max(ratios)
    if not math.isfinite(coordinate) or coordinate >= baseline_coordinate:
        raise ModelContractError("TE1 fine probe coordinate step is not representable")
    return materialize_scaled_te1_variation(
        reference_path=reference_path, coordinate=coordinate, output_path=output_path,
        mirror_period_path=mirror_period_path,
        mirror_correction_path=mirror_correction_path, contract_path=contract_path,
    )


def detector_plane_secant(first_coordinate: float, second_coordinate: float,
                          first_slope: float, second_slope: float) -> float:
    """Find the continuous detector-plane slope zero from two measured points."""
    if not all(math.isfinite(value) for value in (first_coordinate, second_coordinate)):
        raise ModelContractError("TE1 diagnostic coordinates must be finite")
    if first_coordinate == second_coordinate:
        raise ModelContractError("TE1 diagnostic coordinates must differ")
    slope_delta = second_slope - first_slope
    if slope_delta == 0.0:
        raise ModelContractError("detector-plane dt/dz slopes must differ")
    root = first_coordinate - first_slope * (second_coordinate - first_coordinate) / slope_delta
    if not math.isfinite(root):
        raise ModelContractError("TE1 detector-plane root coordinate is not finite")
    return root


def materialize_te1_variation_from_diagnostics(
    *, reference_path: Path, first_diagnostic_path: Path, first_coordinate: float,
    second_diagnostic_path: Path, second_coordinate: float, output_path: Path,
    mirror_period_path: Path | None = None,
    mirror_correction_path: Path | None = None,
    contract_path: Path | None = None,
) -> dict[str, Any]:
    """Fit detector-plane dt/dz=0 and write one continuous schema-1 TE1 variation."""
    coordinates = (float(first_coordinate), float(second_coordinate))
    slopes = (
        _detector_plane_initial_z_slope(first_diagnostic_path),
        _detector_plane_initial_z_slope(second_diagnostic_path),
    )
    unconstrained_root_coordinate = detector_plane_secant(*coordinates, *slopes)
    if contract_path is None:
        raise ModelContractError(
            "TE1 detector-plane root requires the relative voltage trust-region contract"
        )
    contract = _load_object(contract_path, "MR-TOF contract")
    try:
        maximum_relative_step = float(
            contract["downstream_fixed_grid_workpoint_profile"]
            ["jacobian_relative_step_tiers"]["coarse"]
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError("coarse relative voltage step is invalid") from error
    if not math.isfinite(maximum_relative_step) or not 0.0 < maximum_relative_step < 1.0:
        raise ModelContractError(
            "coarse relative voltage step must be between zero and one"
        )
    _, reference_coordinate, base, reference_delta = _te1_reference(reference_path)
    voltage_direction = [delta / reference_coordinate for delta in reference_delta]
    if not any(direction != 0.0 for direction in voltage_direction):
        raise ModelContractError("TE1 reference direction has no voltage response")
    current_voltages = [
        voltage + coordinates[1] * direction
        for voltage, direction in zip(base[1:], voltage_direction, strict=True)
    ]
    active_coordinate_limits = [
        maximum_relative_step * abs(voltage) / abs(direction)
        for voltage, direction in zip(current_voltages, voltage_direction, strict=True)
        if direction != 0.0
    ]
    maximum_coordinate_step = min(active_coordinate_limits)
    if maximum_coordinate_step <= 0.0:
        raise ModelContractError(
            "TE1 trust region cannot step from a zero active mirror voltage"
        )
    requested_step = unconstrained_root_coordinate - coordinates[1]
    applied_step = max(-maximum_coordinate_step, min(maximum_coordinate_step, requested_step))
    root_coordinate = coordinates[1] + applied_step

    return materialize_scaled_te1_variation(
        reference_path=reference_path,
        coordinate=root_coordinate,
        output_path=output_path,
        mirror_period_path=mirror_period_path,
        mirror_correction_path=mirror_correction_path,
        contract_path=contract_path,
        detector_plane_root_fit={
            "method": "two_point_continuous_secant_with_relative_voltage_trust_region",
            "target_detector_dt_d_initial_z_us_per_mm": 0.0,
            "unconstrained_coordinate": unconstrained_root_coordinate,
            "anchor_coordinate": coordinates[1],
            "applied_coordinate": root_coordinate,
            "requested_coordinate_step": requested_step,
            "applied_coordinate_step": applied_step,
            "maximum_coordinate_step": maximum_coordinate_step,
            "maximum_relative_voltage_step": maximum_relative_step,
            "trust_region_clipped": not math.isclose(
                applied_step, requested_step, rel_tol=0.0, abs_tol=1e-15
            ),
            "samples": [
                {
                    "coordinate": coordinate,
                    "detector_dt_d_initial_z_us_per_mm": slope,
                    "diagnostic_path": str(path.resolve()),
                }
                for coordinate, slope, path in zip(
                    coordinates, slopes,
                    (first_diagnostic_path, second_diagnostic_path), strict=True,
                )
            ],
        },
    )


def compare_te1_diagnostics(
    *, baseline_path: Path, probe_path: Path, root_path: Path,
    probe_coordinate: float, root_coordinate: float, baseline_coordinate: float = 0.0,
    baseline_focus_path: Path | None = None,
    probe_focus_path: Path | None = None,
    root_focus_path: Path | None = None,
) -> dict[str, Any]:
    """Compare formal baseline/root metrics and keep the probe focus-only."""
    focus_paths = {
        "baseline": baseline_focus_path or baseline_path,
        "probe": probe_focus_path or probe_path,
        "root": root_focus_path or root_path,
    }
    focus_response_samples = []
    for label, coordinate in (
        ("baseline", float(baseline_coordinate)),
        ("probe", float(probe_coordinate)),
        ("root", float(root_coordinate)),
    ):
        focus_path = focus_paths[label]
        focus_value = _load_object(focus_path, f"{label} focus diagnostic")
        try:
            focus_particle_count = int(focus_value["cohort"]["particle_count"])
        except (KeyError, TypeError, ValueError) as error:
            raise ModelContractError(
                f"{label} focus diagnostic lacks its particle count"
            ) from error
        if focus_particle_count <= 0:
            raise ModelContractError(
                f"{label} focus diagnostic particle count is invalid"
            )
        focus_response_samples.append({
            "label": label,
            "te1_coordinate": coordinate,
            "particle_count": focus_particle_count,
            "detector_dt_d_initial_z_us_per_mm": (
                _detector_plane_initial_z_slope(focus_path)
            ),
            "controlled_detector_focus": (
                focus_value.get("controlled_detector_focus")
                if isinstance(focus_value.get("controlled_detector_focus"), dict)
                else None
            ),
            "diagnostic_path": str(focus_path.resolve()),
        })
    focus_by_label = {sample["label"]: sample for sample in focus_response_samples}

    samples: list[dict[str, Any]] = []
    for label, coordinate, path in (
        ("baseline", float(baseline_coordinate), baseline_path),
        ("root", float(root_coordinate), root_path),
    ):
        value = _load_object(path, f"{label} source-z timing diagnostic")
        if (
            value.get("schema_version") != 1
            or value.get("role") != "mrtof_source_z_energy_timing_diagnostic"
            or value.get("status") != "candidate_diagnostic"
        ):
            raise ModelContractError(f"{label} diagnostic identity is invalid")
        try:
            count = int(value["cohort"]["particle_count"])
            hits = int(value["cohort"]["detector_hit_count"])
            source_identity = str(value["evidence"]["source_state_table"]["sha256"]).lower()
            timing = value["terminal_plane_diagnostic"]["detector_plane"]["absolute_time"]
            median = float(timing["median"])
            detector_contract = _timing._require_current_time_peak_result(timing, f"{label} detector")
            method = timing["method_id"]
            raw_fwhm = timing["fwhm"]
            fwhm = None if raw_fwhm is None else float(raw_fwhm)
        except (KeyError, TypeError, ValueError) as error:
            raise ModelContractError(f"{label} diagnostic lacks detector metrics") from error
        if count <= 0 or hits < 2 or hits > count:
            raise ModelContractError(f"{label} diagnostic cohort counts are invalid")
        if len(source_identity) != 64:
            raise ModelContractError(f"{label} diagnostic source identity is invalid")
        if not all(math.isfinite(item) for item in (coordinate, median)):
            raise ModelContractError(f"{label} detector timing metrics are invalid")
        if fwhm is not None and (not math.isfinite(fwhm) or fwhm <= 0.0):
            raise ModelContractError(f"{label} detector FWHM is invalid")
        z0 = value.get("central_plane_focus_history", {}).get("target_return_crossing", {})
        z0_metrics = {
            "z0_reached_particle_count": None,
            "z0_reached_fraction": None,
            "z0_dt_d_initial_z_us_per_mm": None,
            "z0_tof_median_us": None,
            "z0_tof_fwhm_us": None,
            "z0_mass_resolution_t_over_2fwhm": None,
        }
        if isinstance(z0, dict) and z0.get("status") == "observed":
            try:
                z0_timing = z0["absolute_time"]
                z0_contract = _timing._require_current_time_peak_result(z0_timing, f"{label} z=0")
                if z0_contract != detector_contract:
                    raise ModelContractError(f"{label} z=0 and detector require identical frozen peak contracts")
                z0_reached = int(z0["reached_particle_count"])
                z0_median = float(z0_timing["median"])
                z0_fwhm_raw = z0_timing["fwhm"]
                z0_fwhm = None if z0_fwhm_raw is None else float(z0_fwhm_raw)
                z0_slope = float(z0["focus_residual_us_per_mm"])
            except (KeyError, TypeError, ValueError) as error:
                raise ModelContractError(f"{label} diagnostic has invalid z=0 metrics") from error
            if not 2 <= z0_reached <= count or not all(
                math.isfinite(item) for item in (z0_median, z0_slope)
            ):
                raise ModelContractError(f"{label} diagnostic z=0 metrics are invalid")
            if z0_fwhm is not None and (not math.isfinite(z0_fwhm) or z0_fwhm <= 0.0):
                raise ModelContractError(f"{label} diagnostic z=0 FWHM is invalid")
            z0_metrics = {
                "z0_reached_particle_count": z0_reached,
                "z0_reached_fraction": z0_reached / count,
                "z0_dt_d_initial_z_us_per_mm": z0_slope,
                "z0_tof_median_us": z0_median,
                "z0_tof_fwhm_us": z0_fwhm,
                "z0_mass_resolution_t_over_2fwhm": (
                    z0_timing.get("time_equivalent_resolution")
                ),
            }
        samples.append({
            "label": label,
            "te1_coordinate": coordinate,
            "particle_count": count,
            "detector_hit_count": hits,
            "collection_rate": hits / count,
            "detector_dt_d_initial_z_us_per_mm": (
                focus_by_label[label]["detector_dt_d_initial_z_us_per_mm"]
            ),
            "detector_tof_median_us": median,
            "detector_tof_mean_us": timing.get("mean"),
            "peak_method_id": method,
            "peak_analysis_contract": timing.get("analysis_contract"),
            "detector_tof_fwhm_us": fwhm,
            "mass_resolution_t_over_2fwhm": (
                timing.get("time_equivalent_resolution")
            ),
            "focus_particle_count": focus_by_label[label]["particle_count"],
            "focus_diagnostic_path": focus_by_label[label]["diagnostic_path"],
            **z0_metrics,
            "diagnostic_path": str(path.resolve()),
            "_source_identity": source_identity,
        })
    if len({sample["particle_count"] for sample in samples}) != 1:
        raise ModelContractError(
            "formal TE1 baseline/root diagnostics must use equal particle counts"
        )
    if len({sample["_source_identity"] for sample in samples}) != 1:
        raise ModelContractError("TE1 comparison diagnostics must use the same source states")
    for sample in samples:
        del sample["_source_identity"]
    baseline, root = samples
    if baseline["peak_analysis_contract"] is None or baseline["peak_analysis_contract"] != root["peak_analysis_contract"]:
        raise ModelContractError("formal TE1 comparison requires identical frozen peak analysis contracts")
    particle_count = int(baseline["particle_count"])
    baseline_fwhm = baseline["detector_tof_fwhm_us"]
    root_fwhm = root["detector_tof_fwhm_us"]
    baseline_resolution = baseline["mass_resolution_t_over_2fwhm"]
    root_resolution = root["mass_resolution_t_over_2fwhm"]
    baseline_z0_resolution = baseline["z0_mass_resolution_t_over_2fwhm"]
    root_z0_resolution = root["z0_mass_resolution_t_over_2fwhm"]
    return {
        "schema_version": 1,
        "role": "mrtof_detector_plane_te1_comparison",
        "status": "candidate_comparison",
        "qualification": f"paired_n{particle_count}_candidate_diagnostic__not_formal",
        "paired_source_states_verified": True,
        "formal_metric_scope": "baseline_and_root_only",
        "probe_scope": "controlled_focus_response_only__excluded_from_collection_and_fwhm",
        "samples": samples,
        "focus_response_samples": focus_response_samples,
        "root_vs_baseline": {
            "detector_hit_count_delta": root["detector_hit_count"] - baseline["detector_hit_count"],
            "collection_rate_delta": root["collection_rate"] - baseline["collection_rate"],
            "absolute_dt_dz_ratio": (
                abs(root["detector_dt_d_initial_z_us_per_mm"])
                / abs(baseline["detector_dt_d_initial_z_us_per_mm"])
                if baseline["detector_dt_d_initial_z_us_per_mm"] != 0.0 else None
            ),
            "fwhm_ratio": (
                root_fwhm / baseline_fwhm
                if root_fwhm is not None and baseline_fwhm is not None else None
            ),
            "mass_resolution_ratio": (
                root_resolution / baseline_resolution
                if root_resolution is not None and baseline_resolution is not None else None
            ),
            "z0_reached_particle_count_delta": (
                root["z0_reached_particle_count"] - baseline["z0_reached_particle_count"]
                if root["z0_reached_particle_count"] is not None
                and baseline["z0_reached_particle_count"] is not None else None
            ),
            "z0_absolute_dt_dz_ratio": (
                abs(root["z0_dt_d_initial_z_us_per_mm"])
                / abs(baseline["z0_dt_d_initial_z_us_per_mm"])
                if root["z0_dt_d_initial_z_us_per_mm"] is not None
                and baseline["z0_dt_d_initial_z_us_per_mm"] not in (None, 0.0) else None
            ),
            "z0_mass_resolution_ratio": (
                root_z0_resolution / baseline_z0_resolution
                if root_z0_resolution is not None and baseline_z0_resolution is not None else None
            ),
        },
    }


def _verify_manifest(manifest: dict[str, Any], manifest_path: Path) -> None:
    """Verify the manifest structure and run config; consumers verify used records."""
    try:
        verify_record("run_config", manifest["run_config"], base_dir=manifest_path.parent)
        inputs, outputs = manifest.get("inputs"), manifest.get("outputs")
        if not isinstance(inputs, dict) or not isinstance(outputs, list):
            raise AssertionError("manifest inputs/outputs have invalid containers")
    except (AssertionError, KeyError, TypeError) as error:
        raise ModelContractError(f"manifest record verification failed: {error}") from error


def _unique_output(manifest: dict[str, Any], path: Path, label: str) -> dict[str, Any]:
    target = path.resolve()
    matches = [
        record for record in manifest.get("outputs", [])
        if isinstance(record, dict) and isinstance(record.get("path"), str)
        and Path(record["path"]).resolve() == target
    ]
    if len(matches) != 1:
        raise ModelContractError(f"{label} is not a unique manifest output")
    try:
        verify_record(label, matches[0], base_dir=target.parent)
    except (AssertionError, KeyError, TypeError) as error:
        raise ModelContractError(f"{label} record verification failed: {error}") from error
    return matches[0]


def _load_source_rows(
    *, run_dir: Path, manifest: dict[str, Any], expected_count: int,
) -> tuple[
    dict[int, dict[str, float]],
    dict[str, Any],
    dict[str, Any] | None,
    dict[str, Any] | None,
    dict[str, Any] | None,
    list[dict[str, Any]],
]:
    inputs = manifest.get("inputs")
    if not isinstance(inputs, dict):
        raise ModelContractError("flight manifest inputs are missing")
    try:
        verify_record("bunch-source receipt", inputs["bunch_source_receipt"], base_dir=run_dir)
        verify_record(
            "bunch-source run manifest", inputs["bunch_source_run_manifest"],
            base_dir=run_dir,
        )
        receipt_path = record_path(inputs["bunch_source_receipt"], base_dir=run_dir)
        source_manifest_path = record_path(inputs["bunch_source_run_manifest"], base_dir=run_dir)
    except (AssertionError, KeyError, TypeError) as error:
        raise ModelContractError("flight manifest lacks frozen bunch-source inputs") from error
    return _load_source_rows_from_paths(
        receipt_path=receipt_path, source_manifest_path=source_manifest_path,
        run_config_path=record_path(manifest["run_config"], base_dir=run_dir),
        expected_count=expected_count,
    )


def _load_source_rows_from_paths(
    *, receipt_path: Path, source_manifest_path: Path,
    run_config_path: Path, expected_count: int,
) -> tuple:
    """Verify successful source-owner evidence and the actual flight selection."""
    receipt = _load_object(receipt_path, "bunch-source receipt")
    expected_ids = list(range(1, expected_count + 1))
    expected_ids_sha256 = hashlib.sha256(
        json.dumps(expected_ids, separators=(",", ":")).encode("utf-8")
    ).hexdigest()
    if (
        receipt.get("role") != "mrtof_deterministic_ideal_bunch_source"
        or receipt.get("status") != "materialized"
    ):
        raise ModelContractError("source receipt identity differs from the flight run")
    source_manifest = _load_object(source_manifest_path, "bunch-source run manifest")
    if (
        source_manifest.get("project") != _PROJECT
        or source_manifest.get("mode") != "deterministic_bunch_source_materialization"
        or source_manifest.get("status") != "success"
    ):
        raise ModelContractError("bunch-source run manifest is not successful")
    _verify_manifest(source_manifest, source_manifest_path)
    receipt_matches = [
        record for record in source_manifest.get("outputs", [])
        if isinstance(record, dict)
        and str(record.get("sha256", "")).lower() == file_sha256(receipt_path).lower()
        and Path(str(record.get("path", ""))).name == "bunch_source_receipt.json"
    ]
    if len(receipt_matches) != 1:
        raise ModelContractError("copied source receipt is not uniquely bound to its source run")
    try:
        verify_record("source state table receipt", receipt["state_table"])
    except (AssertionError, KeyError, TypeError) as error:
        raise ModelContractError("bunch-source receipt records failed verification") from error
    state_path = Path(str(receipt["state_table"]["path"])).resolve()
    _unique_output(source_manifest, state_path, "source state table")
    rows = read_bunch_source_state_table(state_path)
    ids = [int(row["particle_id"]) for row in rows]

    run_config = _load_object(run_config_path, "flight run config")
    parameters = run_config.get("parameters")
    selection = parameters.get("source_selection") if isinstance(parameters, dict) else None
    selected_parent_min = 1
    selected_parent_max = expected_count
    if selection is None:
        if (
            receipt.get("particle_count") != expected_count
            or receipt.get("expected_particle_ids") != expected_ids
            or str(receipt.get("expected_particle_ids_sha256", "")).lower()
            != expected_ids_sha256
            or ids != expected_ids
        ):
            raise ModelContractError(
                "source receipt identity or particle cohort differs from the flight run"
            )
        selected_rows = rows
    else:
        if not isinstance(selection, dict):
            raise ModelContractError("source selection must be an object")
        try:
            particle_id_min = int(selection["particle_id_min"])
            particle_id_max = int(selection["particle_id_max"])
        except (KeyError, TypeError, ValueError) as error:
            raise ModelContractError("source selection interval is incomplete") from error
        resolved = resolve_bunch_source_interval(
            receipt_path=receipt_path,
            particle_id_min=particle_id_min,
            particle_id_max=particle_id_max,
        )
        resolved_selection = resolved["source_cohort"]["selection"]
        if (
            len(resolved["particle_ids"]) != expected_count
            or selection != resolved_selection
            or parameters.get("source_cohort") != resolved["source_cohort"]
        ):
            raise ModelContractError(
                "source selection identity or particle cohort differs from the flight run"
            )
        selected_rows = rows[particle_id_min - 1:particle_id_max]
        selected_parent_min = particle_id_min
        selected_parent_max = particle_id_max
    parsed: dict[int, dict[str, float]] = {}
    for ion, row in zip(expected_ids, selected_rows, strict=True):
        try:
            values = {
                name: float(row[name]) for name in (
                    "tob_us", "mass_th", "kinetic_energy_ev", "x_mm", "y_mm", "z_mm",
                    "direction_x", "direction_y", "direction_z",
                )
            }
            values["charge_e"] = float(int(row["charge_e"]))
        except (KeyError, TypeError, ValueError) as error:
            raise ModelContractError(f"source state for ion {ion} is incomplete") from error
        if not all(math.isfinite(value) for value in values.values()) or values["mass_th"] <= 0.0:
            raise ModelContractError(f"source state for ion {ion} is nonphysical")
        parsed[ion] = values
    def selected_pair(pair: dict[str, Any] | None) -> dict[str, Any] | None:
        if not isinstance(pair, dict):
            return pair
        try:
            negative = int(pair["negative_particle_id"])
            positive = int(pair["positive_particle_id"])
        except (KeyError, TypeError, ValueError):
            return pair
        if not (
            selected_parent_min <= negative <= selected_parent_max
            and selected_parent_min <= positive <= selected_parent_max
        ):
            return None
        active = dict(pair)
        active["negative_particle_id"] = negative - selected_parent_min + 1
        active["positive_particle_id"] = positive - selected_parent_min + 1
        return active

    selected_position_pairs = []
    for pair in receipt.get("controlled_position_pairs", []):
        if not isinstance(pair, dict):
            continue
        try:
            negative = int(pair["negative_particle_id"])
            positive = int(pair["positive_particle_id"])
        except (KeyError, TypeError, ValueError):
            continue
        if (
            selected_parent_min <= negative <= selected_parent_max
            and selected_parent_min <= positive <= selected_parent_max
        ):
            active = dict(pair)
            active["negative_particle_id"] = negative - selected_parent_min + 1
            active["positive_particle_id"] = positive - selected_parent_min + 1
            selected_position_pairs.append(active)

    energy_pairs = receipt.get("controlled_slow_energy_pairs", [])
    if not isinstance(energy_pairs, list) or any(not isinstance(pair, dict) for pair in energy_pairs):
        raise ModelContractError("controlled slow-energy pairs must be a list of objects")
    selected_energy_pairs = []
    if selected_parent_min == 1:
        # Every energy triplet uses the original centre ID 1. A shifted source
        # interval must not reinterpret its local ID 1 as that centre.
        for pair in energy_pairs:
            active = selected_pair(pair)
            if active is not None:
                selected_energy_pairs.append(active)

    return parsed, {
        "source_run_manifest": {"path": str(source_manifest_path), "sha256": file_sha256(source_manifest_path).lower()},
        "source_state_table": receipt["state_table"],
    }, selected_pair(receipt.get("controlled_focus_pair")), selected_pair(
        receipt.get("controlled_slow_energy_pair")
    ), selected_pair(receipt.get("controlled_transverse_x_pair")), selected_position_pairs, selected_energy_pairs


def _manifest_output_matches(manifest: dict[str, Any], path: Path, sha256: str, label: str) -> None:
    record = _unique_output(manifest, path, label)
    if str(record.get("sha256", "")).lower() != sha256.lower():
        raise ModelContractError(f"{label} receipt identity differs from the flight manifest")


def _event_batches(
    *, run_dir: Path, manifest: dict[str, Any], particle_count: int,
) -> list[tuple[Path, int, int]]:
    inputs = manifest.get("inputs")
    if isinstance(inputs, dict) and "batch_log_merge_receipt" in inputs:
        try:
            verify_record(
                "batch-log merge receipt", inputs["batch_log_merge_receipt"],
                base_dir=run_dir,
            )
        except (AssertionError, KeyError, TypeError) as error:
            raise ModelContractError(
                f"batch-log merge receipt verification failed: {error}"
            ) from error
        receipt_path = record_path(inputs["batch_log_merge_receipt"], base_dir=run_dir)
        receipt = _load_object(receipt_path, "batch-log merge receipt")
        return _batches_from_receipt(receipt, particle_count, manifest)
    path = run_dir / "logs" / "native_two_prism_flight.log"
    _unique_output(manifest, path, "merged native flight log")
    return [(path, 0, particle_count)]


def _batches_from_receipt(
    receipt: dict[str, Any], particle_count: int, manifest: dict[str, Any] | None = None,
) -> list[tuple[Path, int, int]]:
    if (
        receipt.get("role") != "mrtof_rebased_batch_log_merge"
        or receipt.get("status") != "success"
        or receipt.get("particle_count") != particle_count
        or receipt.get("global_particle_ids") != [1, particle_count]
        or receipt.get("all_batch_losses_retained") is not True
    ):
        raise ModelContractError("batch-log merge receipt does not cover the complete cohort")
    batches = receipt.get("batches")
    if not isinstance(batches, list) or not batches:
        raise ModelContractError("batch-log merge receipt has no batches")
    result: list[tuple[Path, int, int]] = []
    covered: list[int] = []
    for index, batch in enumerate(batches, start=1):
        if not isinstance(batch, dict):
            raise ModelContractError("batch-log merge receipt has an invalid batch")
        try:
            path = Path(str(batch["path"])).resolve()
            offset, count = int(batch["offset"]), int(batch["count"])
            sha256 = str(batch["sha256"])
        except (KeyError, TypeError, ValueError) as error:
            raise ModelContractError("batch-log merge receipt has an incomplete batch") from error
        if offset < 0 or count < 1:
            raise ModelContractError("batch-log offset/count is invalid")
        if manifest is not None:
            _manifest_output_matches(manifest, path, sha256, f"native batch log {index}")
        elif file_sha256(path).lower() != sha256.lower():
            raise ModelContractError(f"native batch log {index} differs from merge receipt")
        covered.extend(range(offset + 1, offset + count + 1))
        result.append((path, offset, count, batch["scientific_event_output"]) if "scientific_event_output" in batch else (path, offset, count))
    if covered != list(range(1, particle_count + 1)):
        raise ModelContractError("batch logs do not cover the cohort exactly once")
    return result


def _load_selected_events(
    batches: Iterable[tuple[Path, int, int]],
) -> tuple[dict[tuple[str, int], list[dict[str, Any]]], list[dict[str, Any]]]:
    selected: dict[tuple[str, int], list[dict[str, Any]]] = {}
    evidence: list[dict[str, Any]] = []
    for batch in batches:
        path,offset,count=batch[:3]
        declaration=batch[3] if len(batch)>3 else None
        actual,completions,log_identity=read_scientific_events(path,scientific_event_output=declaration)
        if len(completions) != 1 or completions[0].splats != count:
            raise ModelContractError(f"native log completion differs from its batch plan: {path}")
        for event in actual:
            local_id = int(event.get("ion", -1))
            if not 1 <= local_id <= count:
                raise ModelContractError(f"native log event ID is outside its batch: {path}")
            if event["kind"] not in _timing._SELECTED_EVENT_KINDS:
                continue
            event = dict(event)
            event["ion"] = local_id + offset
            selected.setdefault((event["kind"], int(event["ion"])), []).append(event)
        evidence.append({"path": str(path), "sha256": log_identity, "offset": offset, "count": count})
    return selected, evidence


def _source_rows_from_receipt(
    receipt_path: Path, particle_ids: list[int],
) -> tuple[dict[int, dict[str, float]], dict[str, Any]]:
    """Read only the declared source states needed by an already completed batch."""
    receipt = _load_object(receipt_path, "bunch-source receipt")
    if (
        receipt.get("role") != "mrtof_deterministic_ideal_bunch_source"
        or receipt.get("status") != "materialized"
    ):
        raise ModelContractError("source receipt identity is invalid")
    try:
        state_path = record_path(receipt["state_table"], base_dir=receipt_path.parent)
    except (AssertionError, KeyError, TypeError) as error:
        raise ModelContractError("source receipt lacks its state table") from error
    rows = {int(row["particle_id"]): row for row in read_bunch_source_state_table(state_path)}
    parsed: dict[int, dict[str, float]] = {}
    for ion in particle_ids:
        try:
            row = rows[ion]
            values = {
                name: float(row[name]) for name in (
                    "tob_us", "mass_th", "kinetic_energy_ev", "x_mm", "y_mm", "z_mm",
                    "direction_x", "direction_y", "direction_z",
                )
            }
            values["charge_e"] = float(int(row["charge_e"]))
        except (KeyError, TypeError, ValueError) as error:
            raise ModelContractError(
                f"source state for first-batch ion {ion} is incomplete"
            ) from error
        if not all(math.isfinite(value) for value in values.values()):
            raise ModelContractError(
                f"source state for first-batch ion {ion} is non-finite"
            )
        parsed[ion] = values
    return parsed, receipt


def analyze_controlled_aberration_first_batch(
    *, first_batch_log: Path, source_receipt_path: Path, scientific_event_output: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Analyze the frozen centre and controlled pairs as soon as batch 1 completes."""
    expected_ids = list(range(1, 11))
    source_rows, receipt = _source_rows_from_receipt(
        source_receipt_path, expected_ids,
    )
    events, _ = _load_selected_events([(first_batch_log, 0, 10, scientific_event_output)] if scientific_event_output is not None else [(first_batch_log, 0, 10)])
    observed_ids = sorted(
        ion for (kind, ion), matches in events.items()
        if kind == "terminal" and len(matches) == 1
    )
    if observed_ids != expected_ids:
        raise ModelContractError(
            "completed first batch does not contain terminal events for IDs 1..10"
        )
    terminal_codes = {
        ion: int(_timing._one(events, "terminal", ion).get("splat", 0))
        for ion in expected_ids
    }
    controlled_z = _timing._controlled_detector_focus(
        pair=receipt.get("controlled_focus_pair"),
        source_rows=source_rows,
        events=events,
        terminal_codes=terminal_codes,
    )
    controlled_slow_energy = _timing._controlled_slow_energy_response(
        pair=receipt.get("controlled_slow_energy_pair"),
        source_rows=source_rows,
        events=events,
        terminal_codes=terminal_codes,
    )
    controlled_x = _timing._controlled_transverse_x_response(
        pair=receipt.get("controlled_transverse_x_pair"),
        source_rows=source_rows,
        events=events,
        terminal_codes=terminal_codes,
    )
    if controlled_z is None or controlled_slow_energy is None or controlled_x is None:
        raise ModelContractError(
            "first-batch report requires controlled z, slow-energy, and x triplets"
        )
    controlled_stage_responses = {
        "initial_z": _timing._controlled_first_batch_stage_response(
            coordinate="initial_z",
            coordinate_unit="mm",
            particle_ids=controlled_z["three_point_particle_ids"],
            coordinate_values=controlled_z["three_point_initial_z_mm"],
            events=events,
        ),
        "release_slow_energy": _timing._controlled_first_batch_stage_response(
            coordinate="release_slow_energy",
            coordinate_unit="eV",
            particle_ids=controlled_slow_energy["particle_ids"],
            coordinate_values=controlled_slow_energy["release_slow_energy_ev"],
            events=events,
        ),
        "initial_x": _timing._controlled_first_batch_stage_response(
            coordinate="initial_x",
            coordinate_unit="mm",
            particle_ids=controlled_x["particle_ids"],
            coordinate_values=controlled_x["initial_x_mm"],
            events=events,
        ),
    }
    controlled_position_responses = _timing._controlled_position_stage_responses(
        pairs=[
            pair for pair in receipt.get("controlled_position_pairs", [])
            if isinstance(pair, dict)
        ],
        source_rows=source_rows,
        events=events,
    )
    return {
        "schema_version": 1,
        "role": "mrtof_controlled_aberration_first_batch",
        "status": "candidate_diagnostic",
        "partial_first_batch": True,
        "qualification": (
            "partial_first_batch_controlled_rays_only__"
            "formal_collection_fwhm_and_resolution_unavailable"
        ),
        "cohort": {
            "particle_ids": expected_ids,
            "particle_count": 10,
            "detector_hit_count": sum(code == 1 for code in terminal_codes.values()),
            "terminal_codes": terminal_codes,
        },
        "formal_metrics": {
            "status": "unavailable_until_complete_n100",
            "collection_rate": None,
            "detector_fwhm_us": None,
            "mass_resolution_t_over_2fwhm": None,
        },
        "event_stage_semantics": {
            "p1_entry": {
                "status": "not_available",
                "reason": "no_independent_p1_entry_event_is_logged",
            },
            "p1_target_pass": "prism_pass_with_n_equal_1",
            "p2_entry": "prism_entry_with_n_equal_2",
            "p2_pass": "prism_pass_with_n_equal_2",
            "p2_low_field_crossing": "raw_unfiltered_crossing_event",
            "stripe": {
                "status": "not_reported",
                "reason": "no_dedicated_stripe_event_is_logged",
            },
        },
        "controlled_z_response": controlled_z,
        "controlled_slow_energy_response": controlled_slow_energy,
        "controlled_transverse_x_response": controlled_x,
        "controlled_stage_responses": controlled_stage_responses,
        "controlled_fast_turn_history": _timing._controlled_fast_turn_history(
            events, controlled_slow_energy, controlled_x,
        ),
        "controlled_position_responses": controlled_position_responses,
        "evidence": {
            "first_batch_log": str(first_batch_log.resolve()),
            "source_receipt": str(source_receipt_path.resolve()),
        },
    }


def analyze_source_z_energy_timing(run_dir: Path) -> dict[str, Any]:
    """Validate and analyze one complete N>1 MR-TOF flight run."""
    run_dir = run_dir.resolve()
    manifest_path = run_dir / "run_manifest.json"
    manifest = _load_object(manifest_path, "flight run manifest")
    if (
        (manifest.get("project"), manifest.get("mode")) not in {
            ("instrument_assembly", _MODE),
            (_PROJECT, "finite_3d_two_prism_voltage_trial"),
        }
        or manifest.get("status") != "success"
    ):
        raise ModelContractError("input is not a successful complete MR-TOF flight run")
    _verify_manifest(manifest, manifest_path)
    observation_path = run_dir / "results" / "two_prism_trial_observation.json"
    _unique_output(manifest, observation_path, "flight observation")
    observation = _load_object(observation_path, "flight observation")
    cohort = observation.get("cohort_analysis")
    if not isinstance(cohort, dict) or cohort.get("event_integrity_passed") is not True:
        raise ModelContractError("flight observation did not pass event integrity")
    try:
        particle_count = int(cohort["expected_particle_count"])
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError("flight observation lacks the expected particle count") from error
    expected_ids = list(range(1, particle_count + 1))
    if particle_count <= 1 or cohort.get("observed_particle_ids") != expected_ids:
        raise ModelContractError("diagnostic requires one complete ordered N>1 cohort")
    (
        source_rows,
        source_evidence,
        controlled_pair,
        controlled_slow_energy_pair,
        controlled_transverse_x_pair,
        controlled_position_pairs,
        controlled_slow_energy_pairs,
    ) = (
        _load_source_rows(
        run_dir=run_dir, manifest=manifest, expected_count=particle_count,
        )
    )
    batches = _event_batches(run_dir=run_dir, manifest=manifest, particle_count=particle_count)
    events, log_evidence = _load_selected_events(batches)

    return _timing.analyze_source_z_energy_timing_events(
        source_rows=source_rows, events=events, cohort=cohort,
        source_evidence=source_evidence, log_evidence=log_evidence,
        controlled_pair=controlled_pair,
        controlled_slow_energy_pair=controlled_slow_energy_pair,
        controlled_transverse_x_pair=controlled_transverse_x_pair,
        controlled_position_pairs=controlled_position_pairs,
        controlled_slow_energy_pairs=controlled_slow_energy_pairs,
        collision_loss_diagnostic=_collision_loss_diagnostic(run_dir, observation, events),
        completion_evidence={
            "flight_run_manifest": {"path": str(manifest_path), "sha256": file_sha256(manifest_path).lower()},
            "flight_observation": {"path": str(observation_path), "sha256": file_sha256(observation_path).lower()},
        },
    )


def analyze_completed_source_z_energy_timing(
    *, run_config_path: Path, observation_path: Path, batch_merge_receipt_path: Path,
) -> dict[str, Any]:
    """Preseal adapter for completed evidence, never a synthetic success manifest."""
    config = _load_object(run_config_path, "completed flight run config")
    observation = _load_object(observation_path, "completed flight observation")
    cohort = observation.get("cohort_analysis")
    if not isinstance(cohort, dict) or cohort.get("event_integrity_passed") is not True:
        raise ModelContractError("completed observation did not pass event integrity")
    particle_count = int(cohort["expected_particle_count"])
    inputs = config.get("inputs")
    if not isinstance(inputs, dict):
        raise ModelContractError("completed run config lacks source inputs")
    try:
        receipt_path = Path(inputs["bunch_source_receipt"])
        source_manifest_path = Path(inputs["bunch_source_run_manifest"])
    except (KeyError, TypeError) as error:
        raise ModelContractError("completed run config lacks source-owner paths") from error
    source_rows, source_evidence, z_pair, energy_pair, x_pair, position_pairs, energy_pairs = _load_source_rows_from_paths(
        receipt_path=receipt_path, source_manifest_path=source_manifest_path,
        run_config_path=run_config_path, expected_count=particle_count,
    )
    merge = _load_object(batch_merge_receipt_path, "completed batch-log merge receipt")
    events, log_evidence = _load_selected_events(_batches_from_receipt(merge, particle_count))
    return _timing.analyze_source_z_energy_timing_events(
        source_rows=source_rows, events=events, cohort=cohort,
        source_evidence=source_evidence, log_evidence=log_evidence,
        controlled_pair=z_pair, controlled_slow_energy_pair=energy_pair,
        controlled_transverse_x_pair=x_pair, controlled_position_pairs=position_pairs,
        controlled_slow_energy_pairs=energy_pairs,
        collision_loss_diagnostic=_collision_loss_diagnostic(run_config_path.parent, observation, events),
        completion_evidence={
            "publication_stage": "completed_unsealed__not_a_success_manifest",
            "flight_run_config": {"path": str(run_config_path), "sha256": file_sha256(run_config_path).lower()},
            "flight_observation": {"path": str(observation_path), "sha256": file_sha256(observation_path).lower()},
            "batch_merge_receipt": {"path": str(batch_merge_receipt_path), "sha256": file_sha256(batch_merge_receipt_path).lower()},
        },
    )


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--policy-request", choices=["-"])
    parser.add_argument("--run-dir", type=Path)
    parser.add_argument("--completed-run-config", type=Path)
    parser.add_argument("--observation", type=Path)
    parser.add_argument("--batch-merge-receipt", type=Path)
    parser.add_argument("--first-batch-log", type=Path)
    parser.add_argument("--scientific-events", type=Path)
    parser.add_argument("--source-receipt", type=Path)
    parser.add_argument("--te1-reference", type=Path)
    parser.add_argument("--build-te1-reference", action="store_true")
    parser.add_argument("--mirror-point", type=Path)
    parser.add_argument("--first-diagnostic", type=Path)
    parser.add_argument("--first-coordinate", type=float)
    parser.add_argument("--second-diagnostic", type=Path)
    parser.add_argument("--second-coordinate", type=float)
    parser.add_argument("--te1-coordinate", type=float)
    parser.add_argument("--mirror-period", type=Path)
    parser.add_argument("--mirror-correction", type=Path)
    parser.add_argument("--contract", type=Path)
    parser.add_argument("--compare-baseline", type=Path)
    parser.add_argument("--compare-probe", type=Path)
    parser.add_argument("--compare-root", type=Path)
    parser.add_argument("--baseline-focus-diagnostic", type=Path)
    parser.add_argument("--probe-focus-diagnostic", type=Path)
    parser.add_argument("--root-focus-diagnostic", type=Path)
    parser.add_argument("--baseline-coordinate", type=float)
    parser.add_argument("--probe-coordinate", type=float)
    parser.add_argument("--root-coordinate", type=float)
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    if args.policy_request is not None:
        if str(args.output) != "-" or any(value is not None and value is not False
                for name, value in vars(args).items() if name not in {"policy_request", "output"}):
            parser.error("Candidate policy request requires stdin/stdout and cannot be combined with analysis")
        request = parse_json_object(sys.stdin.buffer.read(), source="timing policy request",
                                    error_type=ModelContractError)
        if request.get("action") == "read_focus_sample":
            result = read_detector_focus_sample(request["diagnostic"])
        elif request.get("action") == "read_diagnostic_feedback":
            result = diagnostic_feedback(request)
        else:
            result = candidate_policy(request)
        print(json.dumps(result, ensure_ascii=False, allow_nan=False))
        return 0
    completed = (args.completed_run_config, args.observation, args.batch_merge_receipt)
    if any(value is not None for value in completed):
        if not all(value is not None for value in completed) or any(
            value is not None and value is not False for name, value in vars(args).items()
            if name not in {"completed_run_config", "observation", "batch_merge_receipt", "output"}
        ):
            parser.error("completed-run config, observation, and merge receipt require their own complete mode")
        result = analyze_completed_source_z_energy_timing(
            run_config_path=args.completed_run_config, observation_path=args.observation,
            batch_merge_receipt_path=args.batch_merge_receipt,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n")
        return 0
    first_batch_arguments = (args.first_batch_log, args.source_receipt)
    if any(value is not None for value in first_batch_arguments) and not all(
        value is not None for value in first_batch_arguments
    ):
        parser.error("first-batch log and source receipt are required together")
    gate_paths = (args.mirror_period, args.mirror_correction, args.contract)
    if not args.build_te1_reference and any(value is not None for value in gate_paths) and not all(
        value is not None for value in gate_paths
    ):
        parser.error("mirror period, correction, and contract are required together")
    root_arguments = (
        args.te1_reference, args.first_diagnostic, args.first_coordinate,
        args.second_diagnostic, args.second_coordinate,
    )
    comparison_arguments = (
        args.compare_baseline, args.compare_probe, args.compare_root,
        args.probe_coordinate, args.root_coordinate,
    )
    focus_comparison_arguments = (
        args.baseline_focus_diagnostic, args.probe_focus_diagnostic,
        args.root_focus_diagnostic,
    )
    if all(value is not None for value in first_batch_arguments):
        if (
            args.build_te1_reference
            or args.run_dir is not None
            or any(value is not None for value in (
                *root_arguments, *comparison_arguments, *focus_comparison_arguments,
                args.te1_coordinate, args.mirror_period, args.mirror_correction,
                args.contract, args.mirror_point,
            ))
        ):
            parser.error("first-batch analysis cannot be combined with another mode")
        result = analyze_controlled_aberration_first_batch(
            first_batch_log=args.first_batch_log,
            source_receipt_path=args.source_receipt,
            scientific_event_output=dict(events_path=str(args.scientific_events)) if args.scientific_events is not None else None,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
    elif args.build_te1_reference:
        if (
            args.mirror_point is None
            or args.mirror_correction is None
            or args.contract is None
            or any(value is not None for value in (
                args.run_dir, *root_arguments, *comparison_arguments,
                *focus_comparison_arguments,
                args.te1_coordinate, args.mirror_period,
            ))
        ):
            parser.error("TE1 reference derivation requires only mirror point, correction, and contract")
        build_te1_reference_from_mirror_jacobian(
            mirror_point_path=args.mirror_point,
            mirror_correction_path=args.mirror_correction,
            contract_path=args.contract,
            output_path=args.output,
        )
    elif args.run_dir is not None:
        if any(value is not None for value in (
            *root_arguments, *comparison_arguments, *focus_comparison_arguments,
        )):
            parser.error("--run-dir cannot be combined with TE1 calibration inputs")
        result = analyze_source_z_energy_timing(args.run_dir)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
    elif all(value is not None for value in comparison_arguments):
        if any(value is not None for value in (
            *root_arguments, args.te1_coordinate,
        )):
            parser.error("TE1 comparison cannot be combined with variation inputs")
        result = compare_te1_diagnostics(
            baseline_path=args.compare_baseline,
            probe_path=args.compare_probe,
            root_path=args.compare_root,
            probe_coordinate=args.probe_coordinate,
            root_coordinate=args.root_coordinate,
            baseline_coordinate=(0.0 if args.baseline_coordinate is None else args.baseline_coordinate),
            baseline_focus_path=args.baseline_focus_diagnostic,
            probe_focus_path=args.probe_focus_diagnostic,
            root_focus_path=args.root_focus_diagnostic,
        )
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(
            json.dumps(result, indent=2) + "\n", encoding="utf-8", newline="\n"
        )
    elif all(value is not None for value in root_arguments) and args.te1_coordinate is None:
        if args.baseline_coordinate is not None:
            parser.error("baseline coordinate is valid only for a fine probe or comparison")
        if any(value is not None for value in focus_comparison_arguments):
            parser.error("focus diagnostic overrides are valid only for TE1 comparison")
        materialize_te1_variation_from_diagnostics(
            reference_path=args.te1_reference,
            first_diagnostic_path=args.first_diagnostic,
            first_coordinate=args.first_coordinate,
            second_diagnostic_path=args.second_diagnostic,
            second_coordinate=args.second_coordinate,
            output_path=args.output,
            mirror_period_path=args.mirror_period,
            mirror_correction_path=args.mirror_correction,
            contract_path=args.contract,
        )
    elif (
        args.te1_reference is not None
        and args.baseline_coordinate is not None
        and args.te1_coordinate is None
        and all(value is not None for value in gate_paths)
        and all(value is None for value in root_arguments[1:])
        and all(value is None for value in comparison_arguments)
        and all(value is None for value in focus_comparison_arguments)
    ):
        materialize_te1_fine_probe(
            reference_path=args.te1_reference,
            baseline_coordinate=args.baseline_coordinate, output_path=args.output,
            mirror_period_path=args.mirror_period,
            mirror_correction_path=args.mirror_correction, contract_path=args.contract,
        )
    elif (
        args.te1_reference is not None
        and args.te1_coordinate is not None
        and args.baseline_coordinate is None
        and all(value is None for value in root_arguments[1:])
        and all(value is None for value in comparison_arguments)
        and all(value is None for value in focus_comparison_arguments)
    ):
        materialize_scaled_te1_variation(
            reference_path=args.te1_reference,
            coordinate=args.te1_coordinate,
            output_path=args.output,
            mirror_period_path=args.mirror_period,
            mirror_correction_path=args.mirror_correction,
            contract_path=args.contract,
        )
    else:
        parser.error("supply exactly one complete analysis, TE1 variation, root, or comparison mode")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
