"""MR workpoint bounded model and constrained linear program."""
from __future__ import annotations

import math
from dataclasses import asdict
from typing import Any, Mapping, Sequence

import numpy as np
from scipy.optimize import linprog

from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.contracts.source_phase_space import finite_source_value
from msplatform.components.multi_reflection_tof.constraint_classification import classify_constraint_system


def _finite(value: object, label: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ModelContractError(f"{label} must be finite")
    result = float(value)
    if not math.isfinite(result):
        raise ModelContractError(f"{label} must be finite")
    return result


def _vector(values: object, length: int, label: str) -> np.ndarray:
    result = np.asarray(values, dtype=float)
    if result.shape != (length,) or not np.all(np.isfinite(result)):
        raise ModelContractError(f"{label} must contain {length} finite values")
    return result


def _joint_ps_step(columns: np.ndarray, residuals: np.ndarray, tolerances: np.ndarray,
                   voltages: np.ndarray, numerics: Mapping[str, Any], relative: float) -> tuple[np.ndarray, np.ndarray]:
    """Minimize the worst S residual inside the original P acceptance window.

    SciPy HiGHS solves this four-variable linear program: three scaled voltage
    increments and a nonnegative maximum normalized S residual. No P equality
    or regularization is added. Recheck its model constraints before real Fly.
    """
    axes = np.asarray([0, 2, 3])
    scales = _vector(numerics["parameter_scales_v"], 4, "joint parameter scales")[axes]
    if (columns.shape != (4, 3) or residuals.shape != (4,) or tolerances.shape != (4,)
            or not all(np.all(np.isfinite(v)) for v in (columns, residuals, tolerances, voltages, scales))
            or np.any(tolerances <= 0) or np.any(scales <= 0)):
        raise ModelContractError("joint P/S model requires finite 4x3 columns and positive scales")
    a = columns * scales / tolerances[:, None]
    r = residuals / tolerances
    trust = np.minimum(_vector(numerics["maximum_abs_step_v"], 4, "joint maximum step")[axes],
                       relative * np.maximum(np.abs(voltages[axes]), 1.0))
    lower = np.maximum(_vector(numerics["lower_bounds_v"], 4, "joint lower bounds")[axes] - voltages[axes],
                       -trust) / scales
    upper = np.minimum(_vector(numerics["upper_bounds_v"], 4, "joint upper bounds")[axes] - voltages[axes],
                       trust) / scales
    matrix = np.vstack((np.c_[a[:2], np.zeros(2)], np.c_[-a[:2], np.zeros(2)],
                        np.c_[a[2:], -np.ones(2)], np.c_[-a[2:], -np.ones(2)]))
    rhs = np.r_[1-r[:2], 1+r[:2], -r[2:], r[2:]]
    compatibility = _finite(numerics["compatibility_tolerance"], "joint model compatibility")
    solved = linprog([0., 0., 0., 1.], A_ub=matrix, b_ub=rhs,
                     bounds=[*zip(lower, upper, strict=True), (0., None)], method="highs",
                     options={"primal_feasibility_tolerance": compatibility,
                              "dual_feasibility_tolerance": compatibility})
    if not solved.success or not np.all(np.isfinite(solved.x)):
        raise ModelContractError(f"joint P/S linear program failed: {solved.status}: {solved.message}")
    if np.any(matrix @ solved.x - rhs > compatibility):
        raise ModelContractError("joint P/S linear program violates its model constraints")
    delta = solved.x[:3] * scales
    if np.any(delta/scales < lower-compatibility) or np.any(delta/scales > upper+compatibility):
        raise ModelContractError("joint P/S linear program violates its voltage bounds")
    return delta, residuals + columns @ delta


def merge_s_local_jacobian(base_jacobian: np.ndarray, s_columns: np.ndarray) -> np.ndarray:
    """Replace only the two S columns of a full physical Jacobian."""
    base = np.asarray(base_jacobian, dtype=float)
    columns = np.asarray(s_columns, dtype=float)
    if base.shape != (4, 4) or not np.all(np.isfinite(base)):
        raise ModelContractError("base physical Jacobian must be a finite 4x4 matrix")
    if columns.shape != (4, 2) or not np.all(np.isfinite(columns)):
        raise ModelContractError("local S Jacobian columns must be a finite 4x2 matrix")
    merged = base.copy()
    merged[:, :2] = columns
    return merged

UNKNOWN_NAMES = (
    "stripe_1_voltage_v",
    "stripe_2_voltage_v",
    "prism_1_voltage_v",
    "prism_2_voltage_v",
)
RESIDUAL_NAMES = (
    "P1_P2_positive_mirror_turn_y_mm",
    "P1_P2_P2_shield_low_field_signed_vy_over_vz",
    "Stripe_slow_turn_y_minus_L_mm",
    "Stripe_target_phase_y_minus_origin_mm",
)



def _strict_finite(value: Any, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(float(value)):
        raise ModelContractError(f"{label} must be finite")
    return float(value)


def solve_linearized_step(
    baseline: Mapping[str, Any],
    perturbations: Sequence[Mapping[str, Any]],
    *,
    lower_bounds_v: Sequence[float],
    upper_bounds_v: Sequence[float],
    parameter_scales_v: Sequence[float],
    residual_scales: Sequence[float],
    maximum_abs_step_v: Sequence[float],
    relative_rank_tolerance: float,
    compatibility_tolerance: float,
) -> dict[str, Any]:
    """Return a full-rank signed one-sided Jacobian correction with one trust scale."""
    if len(perturbations) != 4:
        raise ModelContractError("downstream workpoint needs exactly four perturbations")
    vectors = [np.asarray(item["voltages_v"], dtype=float) for item in (baseline, *perturbations)]
    residual_vectors = [np.asarray(item["residual_vector"], dtype=float) for item in (baseline, *perturbations)]
    if any(value.shape != (4,) or not np.all(np.isfinite(value)) for value in (*vectors, *residual_vectors)):
        raise ModelContractError("downstream voltage and residual vectors must be finite four-vectors")
    if any(item["frozen_problem"] != baseline["frozen_problem"] for item in perturbations):
        raise ModelContractError("downstream perturbations change the frozen physical problem")
    base_v, base_r = vectors[0], residual_vectors[0]
    columns: list[np.ndarray] = []
    steps: list[float] = []
    for index, trial_v in enumerate(vectors[1:]):
        delta = trial_v - base_v
        changed = np.flatnonzero(delta != 0.0)
        if changed.tolist() != [index]:
            raise ModelContractError(
                f"perturbation {index + 1} must change only {UNKNOWN_NAMES[index]} by a nonzero step"
            )
        steps.append(float(delta[index]))
        columns.append((residual_vectors[index + 1] - base_r) / delta[index])
    jacobian = np.column_stack(columns)
    lower = np.asarray(lower_bounds_v, dtype=float)
    upper = np.asarray(upper_bounds_v, dtype=float)
    parameter_scales = np.asarray(parameter_scales_v, dtype=float)
    residual_scale_array = np.asarray(residual_scales, dtype=float)
    maximum_step = np.asarray(maximum_abs_step_v, dtype=float)
    if any(value.shape != (4,) or not np.all(np.isfinite(value)) for value in (lower, upper, parameter_scales, residual_scale_array, maximum_step)):
        raise ModelContractError("downstream bounds, scales, and trust limits must be finite four-vectors")
    if np.any(lower >= base_v) or np.any(base_v >= upper):
        raise ModelContractError("baseline downstream voltages must lie strictly inside their bounds")
    if np.any(parameter_scales <= 0.0) or np.any(residual_scale_array <= 0.0) or np.any(maximum_step <= 0.0):
        raise ModelContractError("downstream scales and trust limits must be positive")
    rank_tolerance = _strict_finite(relative_rank_tolerance, "relative rank tolerance")
    if rank_tolerance <= 0.0:
        raise ModelContractError("relative rank tolerance must be positive")
    result = solve_with_jacobian(
        baseline,
        jacobian,
        lower_bounds_v=lower,
        upper_bounds_v=upper,
        parameter_scales_v=parameter_scales,
        residual_scales=residual_scale_array,
        maximum_abs_step_v=maximum_step,
        relative_rank_tolerance=rank_tolerance,
        compatibility_tolerance=compatibility_tolerance,
    )
    return {"stencil_steps_v": steps, **result}


def solve_with_jacobian(
    baseline: Mapping[str, Any],
    jacobian_rows: Sequence[Sequence[float]],
    *,
    lower_bounds_v: Sequence[float],
    upper_bounds_v: Sequence[float],
    parameter_scales_v: Sequence[float],
    residual_scales: Sequence[float],
    maximum_abs_step_v: Sequence[float],
    relative_rank_tolerance: float,
    compatibility_tolerance: float,
) -> dict[str, Any]:
    """Apply one bounded Newton step from an already audited local Jacobian."""
    base_v = np.asarray(baseline["voltages_v"], dtype=float)
    base_r = np.asarray(baseline["residual_vector"], dtype=float)
    jacobian = np.asarray(jacobian_rows, dtype=float)
    lower = np.asarray(lower_bounds_v, dtype=float)
    upper = np.asarray(upper_bounds_v, dtype=float)
    parameter_scales = np.asarray(parameter_scales_v, dtype=float)
    residual_scale_array = np.asarray(residual_scales, dtype=float)
    maximum_step = np.asarray(maximum_abs_step_v, dtype=float)
    if (base_v.shape != (4,) or base_r.shape != (4,) or jacobian.shape != (4, 4)
            or not np.all(np.isfinite(base_v)) or not np.all(np.isfinite(base_r))
            or not np.all(np.isfinite(jacobian))):
        raise ModelContractError("downstream baseline and Jacobian must be finite four-dimensional arrays")
    if any(value.shape != (4,) or not np.all(np.isfinite(value))
           for value in (lower, upper, parameter_scales, residual_scale_array, maximum_step)):
        raise ModelContractError("downstream bounds, scales, and trust limits must be finite four-vectors")
    if np.any(lower >= base_v) or np.any(base_v >= upper):
        raise ModelContractError("baseline downstream voltages must lie strictly inside their bounds")
    if np.any(parameter_scales <= 0.0) or np.any(residual_scale_array <= 0.0) or np.any(maximum_step <= 0.0):
        raise ModelContractError("downstream scales and trust limits must be positive")
    rank_tolerance = _strict_finite(relative_rank_tolerance, "relative rank tolerance")
    if rank_tolerance <= 0.0:
        raise ModelContractError("relative rank tolerance must be positive")
    classification = classify_constraint_system(
        UNKNOWN_NAMES,
        RESIDUAL_NAMES,
        jacobian_rows=jacobian.tolist(),
        residuals=base_r.tolist(),
        parameter_scales=parameter_scales.tolist(),
        residual_scales=residual_scale_array.tolist(),
        relative_rank_tolerance=rank_tolerance,
        compatibility_tolerance=compatibility_tolerance,
    )
    if classification.status != "square_exact":
        raise ModelContractError(
            f"downstream finite-3-D Jacobian is not square exact: {classification.status}"
        )
    raw_step = np.linalg.solve(jacobian, -base_r)
    nonzero = np.abs(raw_step) > 0
    alpha = min(1.0, float(np.min(maximum_step[nonzero] / np.abs(raw_step[nonzero])))) if np.any(nonzero) else 1.0
    for index, component in enumerate(raw_step):
        if component > 0.0:
            alpha = min(alpha, float((upper[index] - base_v[index]) / component))
        elif component < 0.0:
            alpha = min(alpha, float((lower[index] - base_v[index]) / component))
    alpha = max(0.0, min(1.0, alpha))
    if alpha <= 0.0:
        raise ModelContractError("no positive bounded trust step is available")
    applied = alpha * raw_step
    proposed = base_v + applied
    predicted = base_r + jacobian @ applied
    return {
        "unknown_names": list(UNKNOWN_NAMES),
        "residual_names": list(RESIDUAL_NAMES),
        "baseline_voltages_v": base_v.tolist(),
        "baseline_residuals": dict(zip(RESIDUAL_NAMES, base_r.tolist())),
        "physical_jacobian_rows": jacobian.tolist(),
        "classification": asdict(classification),
        "unbounded_linear_correction_v": raw_step.tolist(),
        "trust_scale": alpha,
        "applied_correction_v": applied.tolist(),
        "proposed_voltages_v": proposed.tolist(),
        "predicted_residuals": dict(zip(RESIDUAL_NAMES, predicted.tolist())),
    }


def resolve_active_stripe_axes(profile: Mapping[str, Any]) -> tuple[int, ...]:
    """Resolve the explicitly authored voltage coordinates, without a default."""
    names = profile.get("active_stripe_axes")
    if names == [UNKNOWN_NAMES[0]]:
        return (0,)
    if names == list(UNKNOWN_NAMES[:2]):
        return (0, 1)
    raise ModelContractError("active_stripe_axes must explicitly name S1 alone or S1/S2 in canonical order")


def resolve_numerics(contract: Mapping[str, Any], baseline: Mapping[str, Any]) -> dict[str, Any]:
    """Derive bounded local-solve controls from the baseline and frozen trial."""
    profile = contract["downstream_fixed_grid_workpoint_profile"]
    if profile["schema_version"] != 1 or profile["parameter_scale_rule"] != "absolute_baseline_voltage":
        raise ModelContractError("unsupported downstream workpoint profile")
    if profile["voltage_bounds_rule"] != "stripe_seed_energy_envelope_with_baseline_sign__prism_initial_search_window":
        raise ModelContractError("unsupported downstream voltage envelope rule")
    energy = _strict_finite(baseline["frozen_problem"]["selected_axial_energy_per_charge_v"], "axial energy")
    deviation = _strict_finite(contract["accelerator_energy_contract"]["maximum_particle_net_gain_deviation_per_charge_v"], "energy half-window")
    seed = contract["dual_stripe_l0"]["operating_seed_search"]
    floor = energy * _strict_finite(seed["minimum_abs_bias_fraction_of_nominal_energy"], "minimum bias fraction")
    if energy <= deviation or deviation <= 0 or floor <= 0:
        raise ModelContractError("invalid downstream energy/bias envelope")
    voltage = baseline["voltages_v"]
    axes = resolve_active_stripe_axes(profile)
    if not voltage[0] < -floor or (axes == (0, 1) and not voltage[1] > floor):
        raise ModelContractError("active downstream Stripe seed has invalid bias polarity")
    if axes == (0,) and voltage[1] != 0.0:
        raise ModelContractError("inactive S2 must remain grounded at zero volts")
    prism_window = contract["prism_transport"]["two_prism_injection_l0"]["voltage_polarity_contract"]["current_initial_search_window_v"]
    target_ratio = baseline["frozen_problem"]["targets"]["target_low_field_tangent_ratio_vy_over_vz"]
    angle_scale = math.radians(_strict_finite(profile["angle_residual_scale_degrees"], "angle scale"))
    if not 0 < angle_scale < math.pi / 2:
        raise ModelContractError("angle scale must be positive and below 90 degrees")
    target_angle = math.atan(target_ratio)
    ratio_scale = min(math.tan(target_angle + angle_scale) - target_ratio,
                      target_ratio - math.tan(target_angle - angle_scale))
    target = baseline["frozen_problem"].get("prism_handoff_target")
    if target is not None:
        if axes != (0,):
            raise ModelContractError("clean-phase Prism target requires the single-S1 staged controller")
        ratio_scale = _strict_finite(target.get("energy_tolerance_per_charge_v"), "clean-phase energy scale")
    tiers = profile["jacobian_relative_step_tiers"]
    coarse_relative_step = _strict_finite(tiers["coarse"], "coarse relative voltage step")
    if coarse_relative_step <= 0.0:
        raise ModelContractError("coarse relative voltage step must be positive")
    parameter_scales = [max(abs(value), 1.0) for value in voltage]
    return {
        "active_stripe_axes": [UNKNOWN_NAMES[axis] for axis in axes],
        "lower_bounds_v": [-energy, floor if 1 in axes else 0.0, prism_window["prism_1"][0], prism_window["prism_2"][0]],
        "upper_bounds_v": [-floor, math.nextafter(energy - deviation, -math.inf) if 1 in axes else 0.0, prism_window["prism_1"][1], prism_window["prism_2"][1]],
        "parameter_scales_v": parameter_scales,
        "residual_scales": [profile["position_residual_scale_mm"], ratio_scale,
                            profile["slow_turn_residual_scale_mm"], profile["return_phase_residual_scale_mm"]],
        "maximum_abs_step_v": [coarse_relative_step * value for value in parameter_scales],
        "relative_rank_tolerance": contract["dual_stripe_l0"]["determination_numerics"]["relative_singular_value_rank_tolerance"],
        "compatibility_tolerance": contract["dual_stripe_l0"]["determination_numerics"]["scaled_irreducible_residual_norm_tolerance"],
    }


def workpoint_residual_names(materialization: Mapping[str, Any]) -> tuple[str, ...]:
    """Select explicit scientific residual units without relabelling old angle rows."""
    if materialization.get("prism_handoff_target") is not None:
        from msplatform.components.multi_reflection_tof.dual_stripe_l0 import CONVERGING_PRISM_ENERGY_RESIDUAL
        return (RESIDUAL_NAMES[0], CONVERGING_PRISM_ENERGY_RESIDUAL, *RESIDUAL_NAMES[2:])
    return RESIDUAL_NAMES


def workpoint_transport_invariants(trial: Mapping[str, Any]) -> dict[str, Any]:
    frozen = trial["frozen_problem"]
    inputs = frozen["inputs"]
    required_input_names = (
        "fixed_mirror_stripe_authority_sha256",
        "mirror_summary_sha256",
        ("reviewed_physics_contract_sha256" if "reviewed_physics_contract_sha256" in inputs
         else "reviewed_contract_sha256"),
        "stripe_summary_sha256",
    )
    missing = [name for name in required_input_names if name not in inputs]
    if missing:
        raise ModelContractError(f"transport baseline lacks invariant identities: {missing}")
    return {
        "native_bank_identity": frozen.get("native_bank_identity"),
        **({"static_field_problem": frozen["static_field_problem"]}
           if "static_field_problem" in frozen else {}),
        "field_authorities": {name: inputs[name] for name in required_input_names},
        "targets": frozen["targets"],
        "mirror_voltages_v": frozen["mirror_voltages_v"],
        "selected_axial_energy_per_charge_v": frozen["selected_axial_energy_per_charge_v"],
        "source_slow_kinetic_energy_per_charge_v": frozen["source_slow_kinetic_energy_per_charge_v"],
        "drift_phase_contract": frozen["drift_phase_contract"],
        "trajectory_profile": frozen["trajectory_profile"],
        "nonaccelerator_mesh_mm_per_gu": frozen["nonaccelerator_mesh_mm_per_gu"],
    }


def first_slow_turn_signature(
    events: list[dict[str, Any]], slow: dict[str, Any],
) -> dict[str, Any]:
    """Locate a measured local zero within its observed fast half-cycle."""
    time = finite_source_value(slow.get("t_us"), "first slow-turn time")
    turns = [event for event in events if event.get("ion") == slow.get("ion")
             and event.get("kind") == "fast_turn"]
    before = [event for event in turns if finite_source_value(event.get("t_us"), "fast-turn time") < time]
    after = [event for event in turns if finite_source_value(event.get("t_us"), "fast-turn time") > time]
    if not before or not after:
        return {"status": "unknown", "reason": "first slow turn lacks adjacent fast-turn states"}
    left, right = before[-1], after[0]
    numbers = [finite_source_value(event.get("n"), "fast-turn number") for event in (left, right)]
    central = [event for event in events if event.get("ion") == slow.get("ion")
               and event.get("kind") == "central_plane_directional"
               and left["t_us"] < finite_source_value(event.get("t_us"), "central-plane time") < right["t_us"]]
    if numbers[1] != numbers[0] + 1 or len(central) != 1:
        return {"status": "unknown", "reason": "first slow-turn half-cycle is not uniquely observed"}
    direction = finite_source_value(central[0].get("direction_z"), "central-plane direction")
    velocities = [finite_source_value(event.get("vy_mm_us"), "adjacent fast-turn vy") for event in (left, right)]
    if direction not in (-1, 1) or any(value == 0 for value in velocities):
        return {"status": "unknown", "reason": "first slow-turn adjacent direction is unavailable"}
    return {
        "status": "observed",
        "phase_key": {"fast_turn_numbers": numbers, "direction_z": direction,
                      "sampled_vy_signs": [1 if value > 0 else -1 for value in velocities]},
        "first_slow_turn": dict(slow),
        "adjacent_fast_turns": [dict(left), dict(right)],
        "central_plane": dict(central[0]),
    }


STRIPE_RESIDUALS = ("Stripe_slow_turn_y_minus_L_mm", "Stripe_target_phase_y_minus_origin_mm")


def select_stripe_trial(model, numerics, seed, run_trial, *, maximum_trials, maximum_corrections=None,
                         acceptance_tolerances=None, measured_only=False):
    """Return only a remeasured accepted pair; field admission belongs to run_trial."""
    import numpy as np

    from msplatform.analysis.two_coordinate_control import bounded_coordinate_step, scaled_two_coordinate_step
    from msplatform.components.multi_reflection_tof.workpoint_controller_state import relative_voltage_step

    if type(maximum_trials) is not int or maximum_trials < 1:
        raise ValueError("Stripe fitting needs a positive native trial cap")
    profile = model["downstream_fixed_grid_workpoint_profile"]
    loop = profile["automatic_iteration"]
    axes = np.array(resolve_active_stripe_axes(profile), dtype=int)
    lower, upper, scale = (np.asarray(numerics[key], dtype=float)[:2][axes]
                           for key in ("lower_bounds_v", "upper_bounds_v", "parameter_scales_v"))
    scaling = loop["acceptance_tolerances"] if acceptance_tolerances is None else acceptance_tolerances
    tolerance = np.asarray([scaling[name] for name in STRIPE_RESIDUALS])
    if np.any(~np.isfinite(tolerance)) or np.any(tolerance <= 0) or np.any(scale <= 0):
        raise ValueError("Stripe fitting requires positive finite scales and tolerances")
    samples = {}
    phase = None

    def nonclosure(reason):
        pair, (_, observed) = next(reversed(samples.items()))
        return ValueError(f"{reason}: trials {len(samples)}/{maximum_trials}, "
                          f"last Stripe voltage {pair} V, residuals {observed.tolist()} mm, "
                          f"limits {tolerance.tolist()} mm")

    def measured(pair):
        nonlocal phase
        key = tuple(float(value) for value in pair)
        if len(axes) == 1 and key[1] != 0.0:
            raise ValueError("inactive S2 must remain grounded")
        if any(not math.isfinite(value) for value in key) or np.any(pair[axes] < lower) or np.any(pair[axes] > upper):
            raise ValueError("Stripe fitting trial is outside the authored voltage bounds")
        if key not in samples:
            if len(samples) >= maximum_trials:
                raise nonclosure("Stripe fitting exhausted the native trial budget")
            trial = run_trial(key)
            sig = trial["observation"]["first_slow_turn_signature"]
            if (list(key) != trial["stripe_biases_v"] or sig.get("status") != "observed"
                    or not sig.get("phase_key") or (phase is not None and sig["phase_key"] != phase)):
                raise ValueError("Stripe trial changed or did not observe the original slow-turn phase")
            phase = sig["phase_key"]
            residual = np.asarray([trial["observation"][name] for name in STRIPE_RESIDUALS], dtype=float)
            if np.any(~np.isfinite(residual)):
                raise ValueError("Stripe residuals must be finite native measurements")
            samples[key] = trial, residual
        return samples[key]

    def can_measure(pair):
        return tuple(pair) in samples or len(samples) < maximum_trials

    def last_measurement():
        return next(reversed(samples.values()))[0]

    point = np.asarray(seed, dtype=float)
    correction_limit = loop["maximum_iterations"]
    if maximum_corrections is not None:
        if type(maximum_corrections) is not int or maximum_corrections < 0:
            raise ValueError("Stripe maximum corrections must be a nonnegative integer")
        correction_limit = min(correction_limit, maximum_corrections)
    for _ in range(correction_limit):
        trial, residual = measured(point)
        error = float(np.max(np.abs(residual / tolerance)))
        if not measured_only and error <= 1.0:
            return trial
        if measured_only and len(samples) >= maximum_trials:
            return last_measurement()
        relative = relative_voltage_step(profile, error)
        maximum = relative * np.maximum(np.abs(point[axes]), 1.0)
        columns = []
        for index, axis in enumerate(axes):
            plus, minus = upper[index] - point[axis], point[axis] - lower[index]
            step = min(maximum[index], plus if plus >= minus else minus)
            if step <= 0:
                if measured_only:
                    return last_measurement()
                raise ValueError("Stripe active voltage has no measurable stencil")
            step *= 1 if plus >= minus else -1
            sample = point.copy()
            sample[axis] += step
            if measured_only and not can_measure(sample):
                return last_measurement()
            sample_trial, response = measured(sample)
            if not measured_only and np.max(np.abs(response / tolerance)) <= 1.0:
                return sample_trial
            columns.append((response - residual) / step)
        jacobian = np.column_stack(columns)
        scaled = jacobian * scale / tolerance[:, None]
        if np.linalg.matrix_rank(scaled) != len(axes):
            if measured_only:
                return last_measurement()
            raise ValueError("Stripe voltages do not independently control the measured active response")
        raw, _, _ = scaled_two_coordinate_step(jacobian, residual, scale, tolerance)
        raw *= loop["damping_factor"]
        change, alpha = bounded_coordinate_step(point[axes], raw, maximum, lower, upper)
        if alpha <= 0 or np.max(np.abs(change)) < loop["minimum_step_linf_v"]:
            if measured_only:
                return last_measurement()
            raise ValueError("Stripe fitting cannot move within its authored bounds")
        proposed = point.copy()
        proposed[axes] += change
        if measured_only and not can_measure(proposed):
            return last_measurement()
        _, proposed_residual = measured(proposed)
        if not measured_only and np.max(np.abs(proposed_residual / tolerance)) >= error:
            raise ValueError("Stripe measured correction did not improve both-axis scaled closure")
        point = proposed
    trial, residual = measured(point)
    if measured_only:
        return last_measurement()
    if np.max(np.abs(residual / tolerance)) <= 1.0:
        return trial
    if maximum_corrections is not None and correction_limit == maximum_corrections:
        raise nonclosure("Stripe fitting did not close within the authored correction limit")
    raise nonclosure("Stripe fitting exceeded its iteration limit")



def require_stripe_closure(trial, tolerances):
    observation = trial["observation"]
    if (observation["first_slow_turn_signature"]["status"] != "observed"
            or not observation["first_slow_turn_signature"].get("phase_key")
            or any(not math.isfinite(observation[name]) or (tolerances is not None
                   and (not math.isfinite(tolerances[name]) or tolerances[name] <= 0
                        or abs(observation[name]) > tolerances[name])) for name in STRIPE_RESIDUALS)):
        raise ValueError("Stripe trial did not measure the admitted slow-turn phase and both residuals")


def derive_mirror_te1_voltage_delta(
    mirror_voltages_v: Sequence[float], jacobian: Sequence[Sequence[float]],
    gamma_gradient: Sequence[float], *, fine_fraction: float,
) -> list[float]:
    """Compute the fine, gamma-orthogonal B–E voltage direction at this mirror point."""
    try:
        base = _vector(list(mirror_voltages_v), 5, "mirror voltages")
    except ValueError as error:
        raise ModelContractError("mirror voltages must contain numeric finite values") from error
    if not isinstance(jacobian, (list, tuple)) or len(jacobian) != 3:
        raise ModelContractError("mirror correction lacks a 3-by-4 Jacobian")
    if any(not isinstance(row, (list, tuple)) for row in jacobian):
        raise ModelContractError("mirror slope Jacobian row must contain 4 values")
    if not isinstance(gamma_gradient, (list, tuple)):
        raise ModelContractError("mirror gamma gradient must contain 4 values")
    try:
        rows = [_vector(row, 4, "mirror slope Jacobian row") for row in jacobian]
        gamma = _vector(gamma_gradient, 4, "mirror gamma gradient")
    except (TypeError, ValueError) as error:
        raise ModelContractError("mirror TE1 sensitivities must contain numeric values") from error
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


def prism_target_tangent_ratio(drift_result: dict) -> float:
    """Read the nominal direction derived by the same drift/Stripe calculation."""
    ratio = drift_result.get("target_tangent_ratio_vy_over_vz")
    if type(ratio) not in (int, float) or not math.isfinite(ratio) or ratio <= 0:
        raise ValueError("saved drift workpoint lacks its positive Mirror-Stripe target direction")
    return ratio


def require_detector_focus(slope, limit):
    if type(limit) not in (int, float) or not math.isfinite(limit) or limit <= 0.:
        raise ValueError("detector focus requires a positive declared slope limit")
    if not math.isfinite(slope) or abs(slope) > limit:
        raise ValueError(f"measured detector slope exceeds the declared focus limit: {slope} us/mm, limit {limit} us/mm")


def prism_fit_angle_degrees(tangent_ratio):
    if (type(tangent_ratio) not in (int, float) or not math.isfinite(tangent_ratio)
            or tangent_ratio <= 0):
        raise ValueError("fitted prism trajectory requires a positive signed direction")
    return math.degrees(math.atan(tangent_ratio))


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


def select_detector_focus(*, fit, measurement, slope_key, limit, maximum_trials, measure, trial_count):
    """Choose one measured detector coordinate within the authored budget."""
    probe = fit.get("te1_coordinate")
    single_observation = measurement and (maximum_trials == 1 or probe == 0.)
    coordinate = probe if single_observation else 0.
    measured = measure(coordinate)
    baseline = measured[slope_key]
    if (not single_observation and maximum_trials >= 2
            and (measurement or abs(baseline) > limit)):
        if type(probe) not in (int, float) or not -1. <= probe <= 1. or probe == 0.:
            raise ValueError("detector tuning requires an authored nonzero signed TE1 probe within one fine step")
        second = measure(probe)
        response = second[slope_key]
        if not measurement or abs(response) < abs(baseline):
            coordinate, measured = probe, second
        if maximum_trials >= 3 and (measurement or abs(response) > limit):
            if not measurement or response != baseline:
                proposed = detector_plane_secant(0., probe, baseline, response)
                if -1. <= proposed <= 1. and proposed not in (0., probe):
                    third = measure(proposed)
                    if not measurement or abs(third[slope_key]) < abs(
                            measured[slope_key]):
                        coordinate, measured = proposed, third
                elif not measurement:
                    raise ValueError("detector TE1 root does not give a new coordinate within one fine step")
    if limit is not None:
        try:
            require_detector_focus(measured[slope_key], limit)
        except ValueError as failure:
            failure.add_note(f"TE1 trials {trial_count()}/{maximum_trials}; last coordinate {coordinate}")
            raise
    return coordinate, measured
