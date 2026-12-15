"""Pure MR workpoint acceptance, bounded proposals and measured-model decisions.

Inputs are admitted observations and frozen scientific contracts. File identity,
record reading, native execution and publication belong to their consuming owners.
"""
from __future__ import annotations

import copy
import math
import re
from typing import Any, Mapping, Sequence

import numpy as np

from msplatform.analysis.two_coordinate_control import accepted_secant_update, bounded_coordinate_step, scaled_two_coordinate_step
from msplatform.components.multi_reflection_tof.workpoint_math import (
    RESIDUAL_NAMES, UNKNOWN_NAMES, _finite, _joint_ps_step, _vector, merge_s_local_jacobian,
    resolve_active_stripe_axes, resolve_numerics, workpoint_residual_names,
)
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.components.multi_reflection_tof.prism_workpoint_math import measured_prism_jacobian, _same_frozen_problem
from msplatform.components.multi_reflection_tof.workpoint_controller_state import (
    relative_voltage_step, assess_candidate_prediction, assess_staged_model_prediction,
)

SHA256_PATTERN = re.compile(r"^[0-9a-fA-F]{64}$")

TERMINAL_REASONS = {
    "success",
    "collision_or_invalid_topology",
    "missing_target_phase",
    "residual_stagnation",
    "two_point_cycle",
    "oscillation",
    "step_too_small",
    "maximum_iterations",
    "voltage_bound",
    "solver_failure",
    "model_recovery_exhausted",
}


ACCEPTANCE_NAMES = (
    RESIDUAL_NAMES[0],
    "P1_P2_P2_shield_low_field_angle_degrees",
    RESIDUAL_NAMES[2],
    RESIDUAL_NAMES[3],
)


def _terminal(reason: str, *, iteration: int, detail: str, record: Mapping[str, Any] | None = None) -> dict[str, Any]:
    if reason not in TERMINAL_REASONS:
        raise AssertionError(reason)
    result: dict[str, Any] = {
        "schema_version": 1,
        "role": "mrtof_downstream_workpoint_iteration_decision",
        "state": "terminal",
        "terminal_reason": reason,
        "iteration": iteration,
        "detail": detail,
    }
    if record is not None:
        result["observation_record"] = dict(record)
    return result


def solver_failure_decision(iteration: int, detail: str) -> dict[str, Any]:
    """Return the explicit terminal state used when a child solver run fails."""
    return _terminal("solver_failure", iteration=iteration, detail=detail)


def _profile(contract: Mapping[str, Any]) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    profile = contract.get("downstream_fixed_grid_workpoint_profile")
    if not isinstance(profile, Mapping) or profile.get("schema_version") != 1:
        raise ModelContractError("downstream workpoint profile is invalid")
    loop = profile.get("automatic_iteration")
    required = {
        "schema_version", "maximum_iterations", "damping_factor",
        "minimum_step_linf_v", "minimum_relative_improvement",
        "maximum_consecutive_non_improving_iterations", "cycle_voltage_tolerance_v",
        "oscillation_window", "capacity_protection_ttl_seconds", "acceptance_tolerances",
    }
    optional = {"advance_multiplier", "backtrack_multiplier"}
    if (
        not isinstance(loop, Mapping)
        or not required <= set(loop) <= required | optional
        or loop.get("schema_version") != 1
    ):
        raise ModelContractError("automatic downstream iteration contract is incomplete")
    return profile, loop


def assert_bounded_controller_resume(
    previous: Mapping[str, Any], current: Mapping[str, Any], stage_state: Mapping[str, Any] | None,
    *, budget_only: bool = False,
) -> dict[str, Any]:
    """Validate an explicit total budget extension or the original bounded advance change.

    ``None`` checks contract compatibility before a stage state is available;
    actual checkpoint resume must pass its sealed state to preserve debits.
    """
    old, new = copy.deepcopy(dict(previous)), copy.deepcopy(dict(current))
    old_loop = old["downstream_fixed_grid_workpoint_profile"]["automatic_iteration"]
    new_loop = new["downstream_fixed_grid_workpoint_profile"]["automatic_iteration"]
    old_advance = _factor(old_loop, "advance_multiplier", "damping_factor")
    new_advance = _factor(new_loop, "advance_multiplier", "damping_factor")
    old_max, new_max = old_loop["maximum_iterations"], new_loop["maximum_iterations"]
    used = stage_state["candidate_count"] if stage_state is not None else None
    if (any(isinstance(x, bool) or not isinstance(x, int) for x in (old_max, new_max))
            or old_max < 1 or new_max < old_max
            or (stage_state is not None and (type(used) is not int or not 0 <= used <= old_max))):
        raise ModelContractError("controller resume requires a nondecreasing integer total budget and preserved debits")
    only_budget = old_advance == new_advance and new_max > old_max
    legacy_advance = (not budget_only and old_advance == .5 and new_loop.get("advance_multiplier") == 1.0
                      and not isinstance(new_loop.get("advance_multiplier"), bool)
                      and new_max in (old_max, old_max + 1))
    if not (only_budget or legacy_advance):
        raise ModelContractError("controller resume requires only a larger total budget or the bounded half-to-full advance")
    for loop in (old_loop, new_loop):
        if not only_budget:
            loop.pop("advance_multiplier", None)
        loop.pop("maximum_iterations")
    if old != new:
        raise ModelContractError("controller resume differs beyond advance and candidate limit")
    return dict(advance_multiplier=dict(previous=old_advance, current=new_advance),
                maximum_iterations=dict(previous=old_max, current=new_max),
                preserved_candidate_count=used,
                change_kind="execution_budget_only" if only_budget else "bounded_half_to_full_advance")


def assess_staged_prediction(
    decision: Mapping[str, Any], anchor: Mapping[str, Any], current: Mapping[str, Any],
    contract: Mapping[str, Any], policy: Mapping[str, Any] | None,
) -> dict[str, Any]:
    """Assess measured P/S prediction using the existing policy's tolerance fraction, not a voltage policy."""
    predicted = decision.get("predicted_physical_acceptance_residuals")
    if policy is None or not isinstance(predicted, Mapping):
        return dict(status="unmeasured", reason="no_quality_authority_or_prediction")
    if (current["observation"].get("return_topology") != anchor["observation"].get("return_topology")
            or current["observation"].get("termination_diagnostic", {}).get("physical_collision") is True):
        return dict(status="unmeasured", reason="changed_or_invalid_return_branch")
    profile, _ = _profile(contract)
    try:
        if decision.get("next_action") == "run_P_candidate":
            # The frozen decision contains the CLI-compiled proposal bounds.
            numerics = (decision["resolved_numerics"] if "resolved_numerics" in decision
                        else resolve_numerics(contract, current))
            if not isinstance(numerics, Mapping):
                raise ModelContractError("staged prediction resolved numerics must be an object")
            result = decide_prism_preclosure(current, None, None, contract,
                                            numerics, require_columns=False)
            actual = result["physical_acceptance_residuals"]
            names = result.get("prism_acceptance_names", ACCEPTANCE_NAMES[:2])
            tolerances = (result["prism_acceptance_tolerances"] if "prism_acceptance_tolerances" in result else
                          [profile["automatic_iteration"]["acceptance_tolerances"][name] for name in names])
        else:
            if _slow_turn_signature_comparison(anchor, current) == "mismatch":
                return dict(status="unmeasured", reason="changed_slow_turn_branch")
            record = _stripe_stage_record(current, profile)
            actual = record["physical_acceptance_residuals"]
            names, tolerances = record.get("residual_names", RESIDUAL_NAMES), _record_tolerances(record)
    except (KeyError, ModelContractError):
        return dict(status="unmeasured", reason="missing_valid_stage_events")
    return assess_staged_model_prediction(decision, actual, names, tolerances,
        current["voltages_v"], profile, policy)


def _field_binding_reference(field_binding: Mapping[str, Any]) -> dict[str, Any]:
    reference = {name: copy.deepcopy(field_binding[name]) for name in (
        "mode", "path", "representation", "response_weight_l1_norm", "sources"
    ) if name in field_binding}
    if "response_terms" in field_binding:
        reference["response_terms"] = [
            {"coefficient": term["coefficient"], "binding_path": term["binding_path"]}
            for term in field_binding["response_terms"]
        ]
    return reference


def compact_saved_iteration_state(value: Any) -> Any:
    """Read saved controller evidence without duplicating sealed field payloads."""
    if isinstance(value, list):
        return [compact_saved_iteration_state(item) for item in value]
    if not isinstance(value, Mapping):
        return copy.deepcopy(value)
    source = dict(value)
    stage_record = source.pop("stage_observation_record", None)
    if stage_record is not None:
        source.setdefault("observation_record", stage_record)
    result = {name: compact_saved_iteration_state(item) for name, item in source.items()}
    if ("voltages_v" in source and "residuals" in source
            and isinstance(source.get("field_binding"), Mapping)):
        result["field_binding"] = _field_binding_reference(source["field_binding"])
    return result


def _observation_record(
    observation: Mapping[str, Any], materialization: Mapping[str, Any], profile: Mapping[str, Any]
) -> tuple[dict[str, Any], np.ndarray, np.ndarray]:
    residual_map = observation.get("residuals")
    if not isinstance(residual_map, Mapping):
        raise ModelContractError("real flight lacks downstream residuals")
    names = workpoint_residual_names(materialization)
    residuals = np.asarray([_finite(residual_map.get(name), name) for name in names])
    target_ratio = _finite(
        materialization.get("target_low_field_tangent_ratio_vy_over_vz"), "target tangent ratio"
    )
    tolerances = profile["automatic_iteration"]["acceptance_tolerances"]
    if not isinstance(tolerances, Mapping) or set(tolerances) != set(ACCEPTANCE_NAMES):
        raise ModelContractError("automatic iteration tolerances must name all four residuals")
    physical = residuals.copy()
    target = materialization.get("prism_handoff_target")
    acceptance_names = names if target is not None else ACCEPTANCE_NAMES
    if target is None:
        physical[1] = math.degrees(math.atan(target_ratio + residuals[1]) - math.atan(target_ratio))
    tolerance_vector = np.asarray([
        _finite(tolerances[name], f"{name} acceptance tolerance") for name in ACCEPTANCE_NAMES
    ])
    if target is not None:
        tolerance_vector[1] = _finite(target.get("energy_tolerance_per_charge_v"), "clean energy tolerance")
    if np.any(tolerance_vector <= 0.0):
        raise ModelContractError("automatic iteration acceptance tolerances must be positive")
    voltages = _vector([
        *materialization.get("stripe_biases_v", []),
        *materialization.get("prism_voltages_v", []),
    ], 4, "materialized downstream voltages")
    scaled = physical / tolerance_vector
    record = {
        "voltages_v": voltages.tolist(),
        "residuals": dict(zip(names, residuals.tolist(), strict=True)),
        "physical_acceptance_residuals": dict(zip(names, physical.tolist(), strict=True)),
        "acceptance_tolerances": dict(zip(acceptance_names, tolerance_vector.tolist(), strict=True)),
        "scaled_residual_norm": float(np.linalg.norm(scaled)),
        "maximum_scaled_abs_residual": float(np.max(np.abs(scaled))),
    }
    if target is not None:
        record.update(residual_names=list(names), acceptance_names=list(acceptance_names), prism_handoff_target=copy.deepcopy(target))
    field_binding = materialization.get("field_binding")
    if field_binding is not None:
        if (not isinstance(field_binding, Mapping)
                or field_binding.get("mode") not in ("comsol_static_scalar_v", "native_static_pa")
                or not isinstance(field_binding.get("path"), str)
                or not field_binding["path"]):
            raise ModelContractError("static observation requires its actually flown field binding")
        # The sealed child materialization owns the full field authority.  A
        # controller history needs its actual reference, not another field tree.
        record["field_binding"] = _field_binding_reference(field_binding)
    return record, residuals, voltages


def _physical_jacobian(
    jacobian: np.ndarray, *, target_ratio: float, tangent_residual: float
) -> np.ndarray:
    """Convert the P2 tangent row to the angle unit used for acceptance."""
    physical = jacobian.copy()
    physical[1] *= math.degrees(1.0 / (1.0 + (target_ratio + tangent_residual) ** 2))
    return physical


def _record_physical_vector(record: Mapping[str, Any]) -> np.ndarray:
    return np.asarray([
        _finite(record["physical_acceptance_residuals"][name], name)
        for name in record.get("residual_names", RESIDUAL_NAMES)
    ])


def _record_tolerances(record: Mapping[str, Any]) -> np.ndarray:
    return np.asarray([
        _finite(record["acceptance_tolerances"][name], f"{name} tolerance")
        for name in record.get("acceptance_names", ACCEPTANCE_NAMES)
    ])


def _accepted_anchor(
    history: Sequence[Mapping[str, Any]], coordinate_group: str
) -> Mapping[str, Any] | None:
    """Find the latest explicitly accepted point in the current control phase."""
    for item in reversed(history):
        if not isinstance(item, Mapping) or (
            item.get("coordinate_group") != coordinate_group
            and item.get("rejected_coordinate_group") != coordinate_group
        ):
            continue
        accepted = item.get("accepted_workpoint")
        if isinstance(accepted, Mapping):
            return accepted
    # Checkpoints created before explicit acceptance records only prove a valid
    # flight.  They are a one-time recovery anchor, never a reason to accept a
    # later degrading point.
    for item in reversed(history):
        if isinstance(item, Mapping) and item.get("coordinate_group") == coordinate_group:
            record = item.get("observation_record")
            if isinstance(record, Mapping):
                return record
    return None


def select_best_physical_workpoint(history: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    """Select the lowest-demand fully qualified flight for downstream use.

    A controller can reject a physically complete flight solely because its
    improvement is below the iteration floor.  That evidence remains eligible
    for Candidate bunch screening; topology/collision failures never are.  P
    voltage magnitude is the primary selection criterion once P1/P2 have met
    their physical constraints.  Residuals then distinguish electrically
    equivalent choices. No warning-only point can authorize bunch flight.
    """
    candidates: list[tuple[tuple[float, float, float, float, int], Mapping[str, Any]]] = []
    for ordinal, item in enumerate(history, start=1):
        if not isinstance(item, Mapping):
            continue
        record = item.get("observation_record")
        eligible = (
            (item.get("candidate_accepted") is True and item.get("invalid_trial_reason") is None)
            or item.get("invalid_trial_reason") == "residual_stagnation"
            or item.get("terminal_reason") == "success"
        )
        if not eligible or not isinstance(record, Mapping):
            continue
        try:
            norm = _finite(record["scaled_residual_norm"], "physical workpoint residual norm")
            maximum = _finite(record["maximum_scaled_abs_residual"], "physical workpoint maximum residual")
            if norm < 0.0 or maximum < 0.0:
                continue
            voltages = _vector(record["voltages_v"], 4, "physical workpoint voltages")
            residuals = record["physical_acceptance_residuals"]
            tolerances = record["acceptance_tolerances"]
            if not isinstance(residuals, Mapping) or not isinstance(tolerances, Mapping):
                continue
            if not all(name in residuals for name in record.get("residual_names", RESIDUAL_NAMES)):
                continue
            if not all(name in tolerances for name in record.get("acceptance_names", ACCEPTANCE_NAMES)):
                continue
            physical_residuals = _record_physical_vector(record)
            physical_tolerances = _record_tolerances(record)
            if np.any(physical_tolerances <= 0.0) or np.any(
                np.abs(physical_residuals) > physical_tolerances
            ):
                continue
        except (ModelContractError, KeyError, TypeError):
            continue
        p_peak_abs_v = float(np.max(np.abs(voltages[2:])))
        p_total_abs_v = float(np.sum(np.abs(voltages[2:])))
        candidates.append(((p_peak_abs_v, p_total_abs_v, norm, maximum, ordinal), record))
    if not candidates:
        raise ModelContractError(
            "history has no topology-valid workpoint satisfying every downstream tolerance"
        )
    (p_peak_abs_v, p_total_abs_v, norm, maximum, ordinal), record = min(candidates, key=lambda value: value[0])
    return {
        "schema_version": 1,
        "role": "mrtof_best_physical_workpoint_handoff",
        "status": "within_tolerance",
        "qualification": "workpoint_bunch_screening_authorized",
        "selected_history_ordinal": ordinal,
        "selected_workpoint": copy.deepcopy(dict(record)),
        "scaled_residual_norm": norm,
        "maximum_scaled_abs_residual": maximum,
        "selection_order": [
            "maximum_abs_p1_p2_voltage_v",
            "sum_abs_p1_p2_voltage_v",
            "scaled_residual_norm",
            "maximum_scaled_abs_residual",
            "history_ordinal",
        ],
        "selected_p1_p2_voltage_magnitude": {
            "maximum_abs_v": p_peak_abs_v,
            "sum_abs_v": p_total_abs_v,
        },
        "warnings": [],
        "next_action": "materialize_private_composed_operating_pa_then_run_complete_n100_n1000_bunches",
    }


def _factor(loop: Mapping[str, Any], name: str, legacy_name: str) -> float:
    """Read a named controller factor while preserving the frozen legacy contract."""
    value = loop.get(name, loop[legacy_name])
    factor = _finite(value, name)
    if not 0.0 < factor <= 1.0:
        raise ModelContractError(f"{name} must be in (0, 1]")
    return factor


def _latest_recovery_state(history: Sequence[Mapping[str, Any]]) -> Mapping[str, Any] | None:
    for item in reversed(history):
        if not isinstance(item, Mapping):
            continue
        state = item.get("recovery_state")
        if isinstance(state, Mapping) and state.get("schema_version") == 1:
            return state
    return None


def _recovery_state(
    *,
    anchor: Mapping[str, Any] | None,
    advance_multiplier: float,
    backtrack_multiplier: float,
    rejected_line_count: int = 0,
    recovery_origin_voltages_v: Sequence[float] | None = None,
    topology_boundary_voltages_v: Sequence[float] | None = None,
    model_invalid_reason: str | None = None,
    trusted_prediction_count: int = 0,
) -> dict[str, Any]:
    """Create the complete JSON-safe state needed to resume controller recovery."""
    if rejected_line_count < 0 or trusted_prediction_count < 0:
        raise ModelContractError("recovery counters must be non-negative")
    result: dict[str, Any] = {
        "schema_version": 1,
        "accepted_anchor": dict(anchor) if isinstance(anchor, Mapping) else None,
        "advance_multiplier": advance_multiplier,
        "backtrack_multiplier": backtrack_multiplier,
        "rejected_line_count": rejected_line_count,
        "recovery_origin_voltages_v": (
            _vector(recovery_origin_voltages_v, 4, "recovery origin voltages").tolist()
            if recovery_origin_voltages_v is not None else None
        ),
        "topology_boundary_voltages_v": (
            _vector(topology_boundary_voltages_v, 4, "topology boundary voltages").tolist()
            if topology_boundary_voltages_v is not None else None
        ),
        "model_invalid_reason": model_invalid_reason,
        "trusted_prediction_count": trusted_prediction_count,
    }
    return result


def _prediction_direction_error(
    previous: Mapping[str, Any] | None,
    record: Mapping[str, Any],
    rows: np.ndarray,
) -> bool:
    """Return whether a prior model predicted the opposite local residual change."""
    if not isinstance(previous, Mapping):
        return False
    base = previous.get("observation_record")
    predicted = previous.get("predicted_physical_acceptance_residuals")
    if not isinstance(base, Mapping) or not isinstance(predicted, Mapping):
        return False
    try:
        base_vector = _record_physical_vector(base)[rows]
        predicted_vector = np.asarray([_finite(predicted[name], name) for name in RESIDUAL_NAMES])[rows]
        observed_vector = _record_physical_vector(record)[rows]
    except (KeyError, TypeError, ModelContractError):
        return False
    predicted_change = predicted_vector - base_vector
    observed_change = observed_vector - base_vector
    return bool(
        np.linalg.norm(predicted_change) > np.finfo(float).eps
        and np.linalg.norm(observed_change) > np.finfo(float).eps
        and float(predicted_change @ observed_change) < 0.0
    )


def _same_rejected_line(
    history: Sequence[Mapping[str, Any]], anchor: Mapping[str, Any] | None, coordinate_group: str
) -> int:
    """Count consecutive rejected candidates that retreat along one anchor ray."""
    if anchor is None:
        return 0
    anchor_v = _vector(anchor["voltages_v"], 4, "accepted anchor voltages")
    directions: list[np.ndarray] = []
    for item in reversed(history):
        legacy_s_rejection = (
            coordinate_group == "stripe_1_stripe_2"
            and item.get("coordinate_group") == "physical_topology_backtrack"
            and item.get("invalid_trial_reason") == "residual_stagnation"
        ) if isinstance(item, Mapping) else False
        if not isinstance(item, Mapping) or (
            item.get("coordinate_group") != coordinate_group
            and item.get("rejected_coordinate_group") != coordinate_group
            and not legacy_s_rejection
        ):
            break
        if item.get("candidate_accepted") is not False and item.get("rejected_coordinate_group") != coordinate_group:
            break
        record = item.get("observation_record")
        if not isinstance(record, Mapping):
            break
        direction = _vector(record["voltages_v"], 4, "rejected candidate voltages") - anchor_v
        if np.linalg.norm(direction) <= np.finfo(float).eps:
            break
        directions.append(direction / np.linalg.norm(direction))
    if len(directions) < 2:
        return len(directions)
    reference = directions[0]
    return len(directions) if all(float(reference @ direction) > 0.999 for direction in directions[1:]) else 1


def _latest_phase_jacobian(
    history: Sequence[Mapping[str, Any]], coordinate_group: str, fallback: np.ndarray
) -> np.ndarray:
    for item in reversed(history):
        if not isinstance(item, Mapping) or item.get("coordinate_group") != coordinate_group:
            continue
        if coordinate_group == "stripe_1_stripe_2":
            validation = item.get("local_s_model_validation")
            columns = np.asarray(item.get("local_s_physical_jacobian_columns"), dtype=float)
            if (
                isinstance(validation, Mapping)
                and validation.get("passed") is True
                and columns.shape == (4, 2)
                and np.all(np.isfinite(columns))
            ):
                return merge_s_local_jacobian(fallback, columns)
        candidate = np.asarray(item.get("local_physical_jacobian_rows"), dtype=float)
        if candidate.shape == (4, 4) and np.all(np.isfinite(candidate)):
            return candidate
    return fallback


def _broyden_update(
    jacobian: np.ndarray, anchor: Mapping[str, Any] | None, record: Mapping[str, Any]
) -> np.ndarray:
    """Use one accepted same-branch secant without discarding the base model."""
    if anchor is None:
        return jacobian
    delta_v = _vector(record["voltages_v"], 4, "accepted voltages") - _vector(
        anchor["voltages_v"], 4, "anchor voltages"
    )
    if float(delta_v @ delta_v) <= np.finfo(float).tiny:
        return jacobian
    delta_r = _record_physical_vector(record) - _record_physical_vector(anchor)
    return accepted_secant_update(jacobian, delta_v, delta_r)


def refresh_s_local_jacobian(
    anchor: Mapping[str, Any], stripe_1: Mapping[str, Any], stripe_2: Mapping[str, Any] | None,
    *, axes: Sequence[int] = (0, 1),
) -> np.ndarray:
    """Measure the named S columns from independent accepted-anchor flights."""
    anchor_v = _vector(anchor["voltages_v"], 4, "S refresh anchor voltages")
    anchor_r = _record_physical_vector(anchor)
    columns: list[np.ndarray] = []
    samples = (stripe_1, stripe_2)
    for index in axes:
        sample = samples[index]
        if sample is None:
            raise ModelContractError("S refresh is missing an active-axis observation")
        delta = _vector(sample["voltages_v"], 4, "S refresh sample voltages") - anchor_v
        changed = np.flatnonzero(np.abs(delta) > 0.0)
        if changed.tolist() != [index]:
            raise ModelContractError("S refresh samples must independently perturb S1 then S2")
        columns.append((_record_physical_vector(sample) - anchor_r) / delta[index])
    return np.column_stack(columns)


def validate_s_local_jacobian_against_history(
    anchor: Mapping[str, Any],
    s_columns: np.ndarray,
    history: Sequence[Mapping[str, Any]],
    *,
    maximum_normalized_prediction_error: float = 1.0,
    maximum_comparisons: int | None = None,
    trusted_radius_linf_v: float | None = None,
    supported_directions: Sequence[int] | None = None,
    position_tolerance_mm: float | None = None,
) -> dict[str, Any]:
    """Check a refreshed S model against already observed anchor-local flights.

    Only records whose P voltages equal the anchor are comparable: the S-only
    model is not permitted to silently explain a coupled P perturbation.
    """
    maximum_error = _finite(maximum_normalized_prediction_error, "maximum normalized prediction error")
    if maximum_error <= 0.0:
        raise ModelContractError("maximum normalized prediction error must be positive")
    if maximum_comparisons is not None and maximum_comparisons < 1:
        raise ModelContractError("maximum local-model history comparisons must be positive")
    if trusted_radius_linf_v is not None and trusted_radius_linf_v <= 0.0:
        raise ModelContractError("local-model trusted radius must be positive")
    if supported_directions is not None:
        if len(supported_directions) != 2 or any(direction not in (-1, 1) for direction in supported_directions):
            raise ModelContractError("local-model supported directions must contain two signs")
    anchor_v = _vector(anchor["voltages_v"], 4, "local-model anchor voltages")
    anchor_r = _record_physical_vector(anchor)
    tolerances = _record_tolerances(anchor)
    if position_tolerance_mm is not None:
        tolerance = _finite(position_tolerance_mm, "local-model position tolerance")
        if tolerance <= 0.0:
            raise ModelContractError("local-model position tolerance must be positive")
        tolerances[[0, 2, 3]] = tolerance
    columns = np.asarray(s_columns, dtype=float)
    if columns.shape != (4, 2) or not np.all(np.isfinite(columns)):
        raise ModelContractError("local S Jacobian columns must be a finite 4x2 matrix")
    comparisons: list[dict[str, Any]] = []
    for item in history:
        if not isinstance(item, Mapping):
            continue
        record = item.get("observation_record")
        if not isinstance(record, Mapping):
            continue
        voltages = _vector(record["voltages_v"], 4, "local-model history voltages")
        delta = voltages - anchor_v
        if np.max(np.abs(delta)) <= np.finfo(float).eps:
            continue
        if np.max(np.abs(delta[2:])) > np.finfo(float).eps:
            continue
        actual = _record_physical_vector(record)
        predicted = anchor_r + columns @ delta[:2]
        normalized_error = (predicted - actual) / tolerances
        predicted_change = predicted[2:] - anchor_r[2:]
        actual_change = actual[2:] - anchor_r[2:]
        direction_consistent = bool(
            np.linalg.norm(predicted_change) <= np.finfo(float).eps
            or np.linalg.norm(actual_change) <= np.finfo(float).eps
            or float(predicted_change @ actual_change) >= 0.0
        )
        error_norm = float(np.linalg.norm(normalized_error[2:]))
        distance = float(np.max(np.abs(delta[:2])))
        within_radius = bool(trusted_radius_linf_v is None or distance <= trusted_radius_linf_v + np.finfo(float).eps)
        direction_supported = supported_directions is None or all(
            abs(delta[index]) <= np.finfo(float).eps or int(np.sign(delta[index])) == supported_directions[index]
            for index in range(2)
        )
        eligible = bool(within_radius and direction_supported)
        comparisons.append({
            "voltages_v": voltages.tolist(),
            "s_delta_v": delta[:2].tolist(),
            "predicted_physical_acceptance_residuals": dict(zip(RESIDUAL_NAMES, predicted.tolist(), strict=True)),
            "actual_physical_acceptance_residuals": dict(zip(RESIDUAL_NAMES, actual.tolist(), strict=True)),
            "normalized_s_prediction_error": error_norm,
            "direction_consistent": direction_consistent,
            "local_distance_linf_v": distance,
            "within_trusted_radius": within_radius,
            "direction_supported": direction_supported,
            "eligible_for_acceptance": eligible,
            "explained": eligible and direction_consistent and error_norm <= maximum_error,
        })
    if maximum_comparisons is not None:
        comparisons = comparisons[-maximum_comparisons:]
    eligible = [item for item in comparisons if item["eligible_for_acceptance"]]
    return {
        "schema_version": 1,
        "role": "mrtof_s_local_jacobian_history_validation",
        "anchor_voltages_v": anchor_v.tolist(),
        "maximum_normalized_prediction_error": maximum_error,
        "maximum_comparisons": maximum_comparisons,
        "trusted_radius_linf_v": trusted_radius_linf_v,
        "position_tolerance_mm": position_tolerance_mm,
        "supported_directions": list(supported_directions) if supported_directions is not None else None,
        "comparable_observation_count": len(comparisons),
        "eligible_observation_count": len(eligible),
        "comparisons": comparisons,
        "passed": bool(eligible) and all(item["explained"] for item in eligible),
    }


def _invalid_trial_backtrack(
    *,
    prior: Mapping[str, Any],
    materialization: Mapping[str, Any],
    loop: Mapping[str, Any],
    history: Sequence[Mapping[str, Any]],
    iteration: int,
    reason: str,
    detail: str,
) -> dict[str, Any]:
    """Backtrack one invalid real-flight step toward the latest valid point."""
    maximum_iterations = int(loop["maximum_iterations"])
    current = _vector([
        *materialization.get("stripe_biases_v", []),
        *materialization.get("prism_voltages_v", []),
    ], 4, "materialized downstream voltages")
    accepted_indices = [
        index for index, item in enumerate(history)
        if isinstance(item, Mapping) and isinstance(item.get("accepted_workpoint"), Mapping)
    ]
    if accepted_indices:
        anchor_index = accepted_indices[-1]
        anchor = _vector(history[anchor_index]["accepted_workpoint"].get("voltages_v"), 4, "latest accepted voltages")
    else:
        valid_records = [
            item["observation_record"]
            for item in history
            if isinstance(item, Mapping) and isinstance(item.get("observation_record"), Mapping)
        ]
        anchor = _vector(
            valid_records[-1].get("voltages_v") if valid_records else prior.get("baseline_voltages_v"),
            4, "recovery anchor voltages",
        )
        anchor_index = -1
    backtrack_multiplier = _factor(loop, "backtrack_multiplier", "damping_factor")
    if backtrack_multiplier >= 1.0:
        raise ModelContractError("invalid-flight backtracking requires backtrack_multiplier in (0, 1)")
    previous_state = _latest_recovery_state(history)
    repeated_rejections = sum(
        item.get("coordinate_group") == "physical_topology_backtrack"
        for item in history[anchor_index + 1:]
        if isinstance(item, Mapping)
    )
    invalid_attempt_count = 1 + repeated_rejections
    # A S-only proposal is made only after the P constraints have been
    # accepted.  If its first real flight loses topology, repeatedly bisecting
    # the coupled proposal does not identify which S column caused the loss.
    # Ask the existing independent-column recovery instead.  The failed
    # candidate remains recorded as topology evidence, while the accepted
    # anchor remains the only point from which recovery may solve.
    s_displacement = current[:2] - anchor[:2]
    p_displacement = current[2:] - anchor[2:]
    if (
        reason == "collision_or_invalid_topology"
        and accepted_indices
        and repeated_rejections == 0
        and float(np.max(np.abs(s_displacement))) > 1e-12
        and float(np.max(np.abs(p_displacement))) <= 1e-10
        and isinstance(history[anchor_index].get("accepted_workpoint"), Mapping)
    ):
        accepted_anchor = history[anchor_index]["accepted_workpoint"]
        decision = _local_model_refresh_required(
            iteration=iteration,
            coordinate_group="stripe_1_stripe_2",
            record=accepted_anchor,
            anchor=accepted_anchor,
            loop=loop,
            assessment={
                "accepted": False,
                "topology_valid": False,
                "model_invalid_reason": "s_only_topology_loss",
                "candidate_voltages_v": current.tolist(),
            },
            reason="s_only_topology_loss",
            rejected_line_count=1,
        )
        directions = [int(1 if value > 0 else -1) if abs(value) > 1e-12 else 1
                      for value in s_displacement]
        decision.update({
            "invalid_trial_reason": reason,
            "invalid_trial_detail": detail,
            "invalid_candidate_voltages_v": current.tolist(),
        })
        decision["recovery_state"].update({
            "initial_probe_directions": directions,
            "recovery_origin_voltages_v": current.tolist(),
        })
        decision["next_action"] = "refresh_independent_s_columns_after_s_only_topology_loss"
        return decision
    if maximum_iterations < 1 or invalid_attempt_count >= maximum_iterations:
        return _terminal(
            reason, iteration=iteration,
            detail=f"{detail}; maximum invalid-flight backtrack count {maximum_iterations} reached",
            record=None,
        )
    # Always shrink the original rejected ray.  Re-applying a power to the
    # already shrunken proposal caused 1 -> 1/2 -> 1/8 -> 1/64 steps.
    origin = current
    if isinstance(previous_state, Mapping):
        stored_origin = previous_state.get("recovery_origin_voltages_v")
        stored_anchor = previous_state.get("accepted_anchor")
        if isinstance(stored_origin, list) and isinstance(stored_anchor, Mapping):
            if np.allclose(_vector(stored_anchor.get("voltages_v"), 4, "stored recovery anchor"), anchor):
                origin = _vector(stored_origin, 4, "stored recovery origin")
    backtrack_factor = backtrack_multiplier ** (1 + repeated_rejections)
    proposed = anchor + backtrack_factor * (origin - anchor)
    correction = proposed - current
    minimum_step = _finite(loop["minimum_step_linf_v"], "minimum voltage step")
    if float(np.max(np.abs(correction))) < minimum_step:
        return _terminal(reason, iteration=iteration, detail=f"{detail}; backtrack step is too small", record=None)
    return {
        "schema_version": 1,
        "role": "mrtof_downstream_workpoint_iteration_decision",
        "state": "continue",
        "terminal_reason": None,
        "iteration": iteration,
        "coordinate_group": "physical_topology_backtrack",
        "invalid_trial_reason": reason,
        "invalid_trial_detail": detail,
        "backtrack_anchor_voltages_v": anchor.tolist(),
        "backtrack_factor": backtrack_factor,
        "applied_correction_v": correction.tolist(),
        "proposed_voltages_v": proposed.tolist(),
        "candidate_accepted": False,
        "recovery_state": _recovery_state(
            anchor={"voltages_v": anchor.tolist()},
            advance_multiplier=_factor(loop, "advance_multiplier", "damping_factor"),
            backtrack_multiplier=backtrack_multiplier,
            rejected_line_count=repeated_rejections + 1,
            recovery_origin_voltages_v=origin,
            topology_boundary_voltages_v=(
                current
                if reason == "collision_or_invalid_topology"
                else (
                    previous_state.get("topology_boundary_voltages_v")
                    if isinstance(previous_state, Mapping) else None
                )
            ),
        ),
        "next_action": "retry_real_center_flight_with_reduced_step_on_reused_fixed_response_fields",
    }


def _local_model_refresh_required(
    *,
    iteration: int,
    coordinate_group: str,
    record: Mapping[str, Any],
    anchor: Mapping[str, Any] | None,
    loop: Mapping[str, Any],
    assessment: Mapping[str, Any],
    reason: str,
    rejected_line_count: int,
    candidate_accepted: bool = False,
) -> dict[str, Any]:
    """Persist a solver-neutral request for independent local derivative flights."""
    if coordinate_group != "stripe_1_stripe_2":
        raise ModelContractError("local model refresh is currently defined only for S coordinates")
    if anchor is None:
        raise ModelContractError("local model refresh requires an accepted anchor")
    return {
        "schema_version": 1,
        "role": "mrtof_downstream_workpoint_iteration_decision",
        "state": "recovery_required",
        "terminal_reason": None,
        "iteration": iteration,
        "coordinate_group": coordinate_group,
        "observation_record": dict(record),
        "accepted_workpoint": dict(record if candidate_accepted else anchor),
        "candidate_accepted": candidate_accepted,
        "prediction_assessment": dict(assessment),
        "recovery_state": _recovery_state(
            anchor=record if candidate_accepted else anchor,
            advance_multiplier=_factor(loop, "advance_multiplier", "damping_factor"),
            backtrack_multiplier=_factor(loop, "backtrack_multiplier", "damping_factor"),
            rejected_line_count=rejected_line_count,
            model_invalid_reason=reason,
        ),
        "next_action": "refresh_independent_s_local_derivative_columns_from_accepted_anchor",
    }


def _prism_stage_record(trial: Mapping[str, Any]) -> dict[str, Any]:
    observation, materialization = trial["observation"], trial["materialization"]
    stage = observation.get("center_particle_prism_handoff_validation")
    if not isinstance(stage, Mapping) or stage.get("status") != "observed" or stage.get("particle_id") != 1:
        raise ModelContractError("P preclosure requires the observed independent centre P handoff")
    frozen = trial.get("frozen_problem")
    if not isinstance(frozen, Mapping) or not frozen:
        raise ModelContractError("P preclosure requires the existing frozen field/source problem")
    prisms = _vector(materialization.get("prism_voltages_v"), 2, "P voltages")
    if observation.get("prism_voltages_v") != prisms.tolist():
        raise ModelContractError("P observation and materialization voltages differ")
    stripes = _vector(materialization.get("stripe_biases_v"), 2, "S voltages")
    residuals = stage.get("residuals")
    if not isinstance(residuals, Mapping):
        raise ModelContractError("P stage residuals are missing")
    states = {}
    for name in ("p2_low_field_reference_state", "positive_mirror_turn_state"):
        state = stage.get(name)
        if not isinstance(state, Mapping):
            raise ModelContractError(f"P stage lacks {name}")
        states[name] = {key: _vector(state.get(key), 3, name).tolist()
                        for key in ("position_mm", "velocity_mm_per_us")}
    names = workpoint_residual_names(materialization)[:2]
    target = materialization.get("prism_handoff_target")
    if target is not None:
        if stripes[1] != 0.0:
            raise ModelContractError("clean-phase P stage must keep inactive S2 grounded")
        state = stage.get("first_clean_phase_state")
        if not isinstance(state, Mapping):
            raise ModelContractError("clean P stage lacks its first central phase state")
        states["first_clean_phase_state"] = copy.deepcopy(state)
    source_identity = {key: materialization.get("inputs", {}).get(key) for key in (
        "contract_sha256", "reviewed_contract_sha256", "mirror_summary_sha256",
        "stripe_summary_sha256", "accelerator_receipt_sha256")}
    science_inputs = frozen.get("inputs", {})
    for raw_key, science_key in (
        ("contract_sha256", "trajectory_physics_contract_sha256"),
        ("reviewed_contract_sha256", "reviewed_physics_contract_sha256"),
    ):
        if science_key in science_inputs:
            # _trial already verified the raw sealed record before this projection.
            source_identity[raw_key] = science_inputs[science_key]
    if "source_center_projection" in frozen:
        if not isinstance(frozen["source_center_projection"],Mapping):
            raise ModelContractError("P preclosure source projection must be an object")
        selection = materialization.get("source_selection", {})
        mother_keys = ("source_receipt_sha256", "parent_particle_states_sha256", "parent_particle_count")
        centroid = frozen["source_center_projection"].get("role") == "measured_exit_centroid"
        if centroid:
            center = frozen["source_center_projection"]
            if (materialization.get("source_projection") != "measured_exit_centroid"
                    or center.get("cohort") != "constructed_measured_exit_centroid_probe"
                    or not isinstance(center.get("mother_source_receipt"), Mapping)
                    or not isinstance(center.get("probe_source_receipt"), Mapping)
                    or center["probe_source_receipt"].get("role") != "mrtof_measured_exit_centroid_probe_source"
                    or SHA256_PATTERN.fullmatch(str(center["probe_source_receipt"].get("canonical_sha256",""))) is None
                    or not isinstance(center.get("state"), Mapping)
                    or selection):
                raise ModelContractError("Measured centroid P source lacks its independent probe identity")
            source_identity["center"] = copy.deepcopy(center)
        elif (not isinstance(selection, Mapping)
                or selection.get("role") != "contiguous_frozen_source_diagnostic_selection"
                or any(selection.get(key) is None for key in mother_keys)):
            raise ModelContractError("P preclosure centre source lacks its frozen mother identity")
        else:
            source_identity["center"] = copy.deepcopy(frozen["source_center_projection"])
        # Mother identity remains in the sealed materialization. A physically
        # identical selected centre may come from a different diagnostic cohort.
    return dict(
        prism_voltages_v=prisms.tolist(), stripe_biases_v=stripes.tolist(),
        residual_vector=[_finite(residuals.get(name), name) for name in names],
        **({"prism_handoff_target": copy.deepcopy(target), "residual_names": list(names),
            "residual_scales": [trial["frozen_problem"]["targets"]["target_slow_turn_y_mm"], target["slow_energy_reference_per_charge_v"]]}
           if target is not None else {}),
        source_identity=source_identity,
        target_positive_mirror_turn_y_mm=_finite(
            materialization.get("target_positive_mirror_turn_y_mm"), "P turn target"),
        target_low_field_tangent_ratio_vy_over_vz=_finite(
            materialization.get("target_low_field_tangent_ratio_vy_over_vz"), "P angle target"),
        p2_low_field_reference_section=materialization["p2_low_field_reference_section"],
        frozen_problem=copy.deepcopy(dict(frozen)), **states,
    )


def _missing_prism_stage_decision(trial: Mapping[str, Any]) -> dict[str, Any] | None:
    """Valid flight inputs with an absent P event are physical rejects, not corrupt contracts."""
    observation, receipt = trial["observation"], trial["materialization"]
    frozen = trial.get("frozen_problem")
    if not isinstance(frozen, Mapping) or not frozen:
        raise ModelContractError("P preclosure requires the existing frozen field/source problem")
    prisms = _vector(receipt.get("prism_voltages_v"), 2, "P voltages")
    stripes = _vector(receipt.get("stripe_biases_v"), 2, "S voltages")
    if observation.get("prism_voltages_v") != prisms.tolist():
        raise ModelContractError("P observation and materialization voltages differ")
    stage = observation.get("center_particle_prism_handoff_validation")
    if isinstance(stage, Mapping) and stage.get("status") == "observed":
        if stage.get("particle_id") != 1:
            raise ModelContractError("P stage must observe the controlled centre particle")
        return None
    if stage is not None and (not isinstance(stage, Mapping) or stage.get("status") not in {
            "incomplete", "not_available__legacy_source_receipt"}):
        raise ModelContractError("P stage observation status is invalid")
    voltages = [*stripes.tolist(), *prisms.tolist()]
    return dict(schema_version=1, role="mrtof_prism_preclosure_decision",
                coordinate_group="prism_1_prism_2", status="terminal", state="terminal",
                terminal_reason="collision_or_invalid_topology", next_action="stop_preclosure",
                stage_only=True, full_workpoint_qualified=False, stage_observation_available=False,
                voltages_v=voltages, next_voltages_v=voltages,
                detail="Independent centre P handoff events are unavailable",
                stage_observation=copy.deepcopy(stage),
                termination_diagnostic=copy.deepcopy(observation.get("termination_diagnostic")))


def decide_prism_preclosure(
    baseline: Mapping[str, Any], prism_1_trial: Mapping[str, Any] | None,
    prism_2_trial: Mapping[str, Any] | None, contract: Mapping[str, Any],
    resolved_numerics: Mapping[str, Any],
    *, require_columns: bool = True, controller_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """P-only preclosure; completion authorizes only the next full N=1 check."""
    profile, loop = _profile(contract)
    rejected = _missing_prism_stage_decision(baseline)
    if rejected is not None:
        return rejected
    seed = _prism_stage_record(baseline)
    if seed.get("prism_handoff_target") is not None and resolve_active_stripe_axes(profile) != (0,):
        raise ModelContractError("clean-phase P target requires only active S1")
    voltages = np.asarray(seed["stripe_biases_v"] + seed["prism_voltages_v"])
    residuals = np.asarray(seed["residual_vector"])
    ratio = seed["target_low_field_tangent_ratio_vy_over_vz"]
    physical = residuals.copy()
    names = tuple(seed.get("residual_names", RESIDUAL_NAMES[:2]))
    acceptance_names = names if seed.get("prism_handoff_target") is not None else ACCEPTANCE_NAMES[:2]
    if seed.get("prism_handoff_target") is None:
        physical[1] = math.degrees(math.atan(ratio + residuals[1]) - math.atan(ratio))
    tolerances = np.asarray([
        _finite(loop["acceptance_tolerances"][name], name) for name in ACCEPTANCE_NAMES[:2]
    ])
    if seed.get("prism_handoff_target") is not None:
        tolerances[1] = seed["prism_handoff_target"]["energy_tolerance_per_charge_v"]
    if np.any(tolerances <= 0):
        raise ModelContractError("P acceptance tolerances must be positive")
    maximum_residual = float(np.max(np.abs(physical / tolerances)))
    lower = _vector(resolved_numerics.get("lower_bounds_v"), 4, "lower voltage bounds")[2:]
    upper = _vector(resolved_numerics.get("upper_bounds_v"), 4, "upper voltage bounds")[2:]
    if np.any(lower >= upper) or np.any(voltages[2:] < lower) or np.any(voltages[2:] > upper):
        raise ModelContractError("P baseline lies outside compiled voltage bounds")
    result = dict(
        schema_version=1, role="mrtof_prism_preclosure_decision",
        coordinate_group="prism_1_prism_2",
        stage_only=True, full_workpoint_qualified=False,
        voltages_v=voltages.tolist(), next_voltages_v=voltages.tolist(),
        residuals=dict(zip(names, residuals.tolist(), strict=True)),
        physical_acceptance_residuals=dict(zip(acceptance_names, physical.tolist(), strict=True)),
        maximum_scaled_abs_residual=maximum_residual, observation_record=seed,
    )
    if seed.get("prism_handoff_target") is not None:
        result.update(prism_residual_names=list(names), prism_acceptance_names=list(acceptance_names), prism_acceptance_tolerances=tolerances.tolist())
    if maximum_residual <= 1.0:
        return dict(result, status="stage_passed", next_action="complete_N1")
    if prism_1_trial is None or prism_2_trial is None:
        if not require_columns:
            return dict(result, status="needs_stencil", next_action="measure_stencil")
        raise ModelContractError("P correction requires both same-anchor measured columns")
    p1, p2 = _prism_stage_record(prism_1_trial), _prism_stage_record(prism_2_trial)
    if any(trial["stripe_biases_v"] != seed["stripe_biases_v"] for trial in (p1, p2)):
        raise ModelContractError("P preclosure must keep both S voltages fixed")
    jacobian, steps, classification = measured_prism_jacobian(seed, p1, p2, dict(contract))
    physical_jacobian = jacobian.copy()
    if seed.get("prism_handoff_target") is None:
        physical_jacobian[1] *= math.degrees(1.0 / (1.0 + (ratio + residuals[1]) ** 2))
    result.update(finite_difference_steps_v=steps, classification=classification)
    if controller_policy is not None:
        result.update(prism_controller_policy=dict(controller_policy),
                      prediction_quality={"status": "provisional_new_measured_model"},
                      measured_model_bounds_v=[(voltages[2:]-np.abs(steps)).tolist(),
                                               (voltages[2:]+np.abs(steps)).tolist()])
    return _propose_prism_step(result, physical_jacobian, contract, resolved_numerics)


def _propose_prism_step(
    result: dict[str, Any], physical_jacobian: np.ndarray,
    contract: Mapping[str, Any], resolved_numerics: Mapping[str, Any],
) -> dict[str, Any]:
    """Apply the same scaled, continuous bounded P step to a measured or transported model."""
    profile, loop = _profile(contract)
    voltages = np.asarray(result["voltages_v"])
    names = result.get("prism_acceptance_names", ACCEPTANCE_NAMES[:2])
    physical = np.asarray([result["physical_acceptance_residuals"][n] for n in names])
    tolerances = np.asarray(result.get("prism_acceptance_tolerances", [loop["acceptance_tolerances"][n] for n in ACCEPTANCE_NAMES[:2]]))
    lower = np.asarray(resolved_numerics["lower_bounds_v"])[2:]
    upper = np.asarray(resolved_numerics["upper_bounds_v"])[2:]
    parameter_scales = _vector(resolved_numerics.get("parameter_scales_v"), 4, "parameter scales")[2:]
    if np.any(parameter_scales <= 0):
        raise ModelContractError("P parameter scales must be positive")
    raw, method, condition = scaled_two_coordinate_step(
        physical_jacobian, physical, parameter_scales, tolerances,
    )
    advance = _factor(loop, "advance_multiplier", "damping_factor")
    policy = result.get("prism_controller_policy")
    if policy is not None:
        if result["prediction_quality"]["status"] == "trusted":
            advance = policy["trusted_advance_multiplier"]
        relative = profile["jacobian_relative_step_tiers"]["coarse"]
        model_lower, model_upper = np.asarray(result["measured_model_bounds_v"])
        lower, upper = np.maximum(lower, model_lower), np.minimum(upper, model_upper)
    else:
        relative = relative_voltage_step(profile, result["maximum_scaled_abs_residual"])
    raw *= advance
    maximum = relative * np.maximum(np.abs(voltages[2:]), 1.0)
    delta, alpha = bounded_coordinate_step(voltages[2:], raw, maximum, lower, upper)
    if alpha <= 0.0:
        if policy is not None:
            return dict(result, status="needs_stencil", next_action="measure_stencil",
                        model_refresh_reason="measured_P_model_boundary")
        return dict(result, status="voltage_bound", next_action="stop_P_preclosure")
    if float(np.max(np.abs(delta))) < _finite(loop["minimum_step_linf_v"], "minimum step"):
        return dict(result, status="step_too_small", next_action="stop_P_preclosure")
    proposed = voltages.copy()
    proposed[2:] += delta
    if policy is not None:
        # Only remove endpoint addition roundoff; the bounded direction and
        # measured box are unchanged, with no physical tolerance relaxation.
        proposed[2:] = np.clip(proposed[2:], lower, upper)
        delta = proposed[2:] - voltages[2:]
    return dict(
        result, status="proposed", next_action="run_P_candidate",
        next_voltages_v=proposed.tolist(), applied_step_v=[0.0, 0.0, *delta.tolist()],
        physical_jacobian_rows=physical_jacobian.tolist(),
        predicted_physical_acceptance_residuals=dict(zip(names, (physical+physical_jacobian@delta).tolist(), strict=True)),
        model_solver=method, scaled_condition_number=condition,
        relative_trust_tier=relative, damping_line_factor=alpha,
        **({"resolved_advance_multiplier": advance} if policy is not None else {}),
    )


def decide_transported_prism_preclosure(
    baseline: Mapping[str, Any], prior: Mapping[str, Any],
    prior_anchor: Mapping[str, Any], contract: Mapping[str, Any],
    resolved_numerics: Mapping[str, Any],
    *, controller_policy: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Reuse a sealed measured P model only inside its measured finite-difference extent.

    The current point supplies real stage evidence, not a new Jacobian. Lack of
    measured improvement or disagreement with the predicted direction requests fresh columns.
    """
    result = decide_preclosure_stage("prism_preclosure", baseline, None, None, contract, resolved_numerics)
    if result["status"] != "needs_stencil":
        return result
    if prior.get("role") != "mrtof_prism_preclosure_decision" or prior.get("status") != "proposed":
        raise ModelContractError("prior P decision must contain a measured proposed P step")
    if prior.get("model_representation") == "transported_local_approximation":
        raise ModelContractError("prior P decision must be the original measured model")
    seed, current = _prism_stage_record(prior_anchor), _prism_stage_record(baseline)
    _same_frozen_problem([seed, current, dict(prior["observation_record"])])
    if current["stripe_biases_v"] != seed["stripe_biases_v"]:
        raise ModelContractError("transported P correction must keep S fixed")
    origin = _vector(prior.get("voltages_v"), 4, "prior P voltages")
    if origin.tolist() != seed["stripe_biases_v"] + seed["prism_voltages_v"]:
        raise ModelContractError("prior P decision does not match its real anchor")
    jacobian = np.asarray(prior.get("physical_jacobian_rows"), dtype=float)
    if jacobian.shape != (2, 2) or not np.all(np.isfinite(jacobian)):
        raise ModelContractError("prior P decision requires a finite measured 2x2 model")
    extent = np.abs(_vector(prior.get("finite_difference_steps_v"), 2, "measured P steps"))
    if np.any(extent <= 0):
        raise ModelContractError("prior P measurement extent must be positive")
    _, loop = _profile(contract)
    names = result.get("prism_acceptance_names", ACCEPTANCE_NAMES[:2])
    physical = np.asarray([result["physical_acceptance_residuals"][n] for n in names])
    previous = np.asarray([prior["physical_acceptance_residuals"][n] for n in names])
    tolerances = np.asarray(result.get("prism_acceptance_tolerances", [loop["acceptance_tolerances"][n] for n in ACCEPTANCE_NAMES[:2]]))
    displacement = np.asarray(result["voltages_v"])[2:] - origin[2:]
    predicted_change = jacobian @ displacement
    improvement = 1 - result["maximum_scaled_abs_residual"] / _finite(
        prior["maximum_scaled_abs_residual"], "prior P residual")
    reason = None
    if np.any(np.abs(displacement) > extent):
        reason = "outside_measured_P_extent"
    elif (improvement < _finite(loop["minimum_relative_improvement"], "minimum improvement")
          or float(np.dot((physical - previous) / tolerances, predicted_change / tolerances)) <= 0):
        reason = "unconfirmed_P_model_improvement"
    prediction_error = float(np.max(np.abs((physical - previous - predicted_change) / tolerances)))
    if controller_policy is not None:
        result.update(prism_controller_policy=dict(controller_policy),
                      prediction_quality={"status": "trusted" if reason is None and prediction_error <=
                          controller_policy["prediction_error_fraction_of_acceptance_tolerance"] else "untrusted",
                          "maximum_error_fraction_of_acceptance_tolerance": prediction_error},
                      measured_model_bounds_v=[(origin[2:]-extent).tolist(), (origin[2:]+extent).tolist()])
        if reason is None and result["prediction_quality"]["status"] != "trusted":
            reason = "P_model_prediction_error"
    if reason is not None:
        return dict(result, model_refresh_reason=reason)
    result.update(finite_difference_steps_v=prior["finite_difference_steps_v"],
                  classification=prior["classification"],
                  model_representation="transported_local_approximation", requires_real_flight=True,
                  measured_model_anchor_voltages_v=origin.tolist())
    proposed = _propose_prism_step(result, jacobian, contract, resolved_numerics)
    if proposed["status"] == "proposed":
        delta = np.asarray(proposed["applied_step_v"])[2:]
        prediction = physical + jacobian @ delta
        target = np.asarray(proposed["next_voltages_v"])[2:]
        outside = (np.any(target < origin[2:] - extent) or np.any(target > origin[2:] + extent)
                   if controller_policy is not None else np.any(np.abs(target - origin[2:]) > extent))
        if (outside
                or np.max(np.abs(prediction / tolerances)) >= result["maximum_scaled_abs_residual"]):
            return dict(result, status="needs_stencil", next_action="measure_stencil",
                        model_refresh_reason="proposal_outside_P_model_or_no_predicted_improvement")
        proposed["predicted_physical_acceptance_residuals"] = dict(zip(
            names, prediction.tolist(), strict=True))
    return proposed


def _stripe_stage_observation(observation: Mapping[str, Any]) -> Any:
    """An explicit stage rejection never falls back to full-flight observations."""
    return observation.get("center_particle_stripe_stage_validation",
                           observation.get("center_particle_workpoint_validation"))


def _stripe_stage_record(trial: Mapping[str, Any], profile: Mapping[str, Any]) -> dict[str, Any]:
    """Consume the existing controlled centre-event extraction, not a fitted residual."""
    observation = trial["observation"]
    centre = _stripe_stage_observation(observation)
    if not isinstance(centre, Mapping) or centre.get("status") != "observed" or centre.get("particle_id") != 1:
        raise ModelContractError("S preclosure requires observed controlled centre slow-turn/target-K events")
    residuals = centre.get("residuals")
    if not isinstance(residuals, Mapping):
        raise ModelContractError("controlled centre residuals are missing")
    original = observation.get("residuals") or {}
    for name in workpoint_residual_names(trial["materialization"]):
        value = _finite(residuals.get(name), name)
        if original.get(name) is not None and _finite(original[name], name) != value:
            raise ModelContractError("controlled centre and trial residuals differ")
    record, _, _ = _observation_record(
        {**observation, "residuals": residuals}, trial["materialization"], profile,
    )
    record["first_slow_turn_signature"] = centre.get("first_slow_turn_signature", {
        "status": "unknown", "reason": "legacy observation lacks first slow-turn signature",
    })
    return record


def _slow_turn_signature_comparison(anchor: Mapping[str, Any], sample: Mapping[str, Any]) -> str:
    """Reject evidenced local-phase changes, while retaining explicit legacy unknowns."""
    keys, unknown = [], False
    for trial in (anchor, sample):
        stage = _stripe_stage_observation(trial["observation"])
        signature = stage.get("first_slow_turn_signature") if isinstance(stage, Mapping) else None
        if signature is None:
            unknown = True
            continue
        if not isinstance(signature, Mapping):
            raise ModelContractError("invalid first slow-turn signature")
        if signature.get("status") == "unknown":
            unknown = True
            continue
        key = signature.get("phase_key")
        if signature.get("status") != "observed" or not isinstance(key, Mapping):
            raise ModelContractError("invalid first slow-turn signature")
        numbers = _vector(key.get("fast_turn_numbers"), 2, "slow-turn adjacent fast numbers")
        signs = _vector(key.get("sampled_vy_signs"), 2, "slow-turn sampled vy signs")
        if (numbers[1] != numbers[0] + 1 or np.any(numbers != np.floor(numbers))
                or key.get("direction_z") not in (-1, 1) or np.any(np.abs(signs) != 1)):
            raise ModelContractError("invalid first slow-turn phase/direction key")
        # Adjacent vy signs diagnose nearby extra zeros; they do not identify this root.
        keys.append((numbers.tolist(), key["direction_z"]))
    if unknown:
        return "unknown"
    return "matched" if keys[0] == keys[1] else "mismatch"


def _stage_stencils(
    baseline: Mapping[str, Any], samples: Sequence[Mapping[str, Any] | None],
    axes: Sequence[int], *, stripe: bool,
) -> tuple[list[int], dict[str, str]]:
    """Identity failures raise; absent physical stage events reject only that column."""
    missing, rejections = [], {}
    anchor = np.asarray(baseline["materialization"]["stripe_biases_v"]
                        + baseline["materialization"]["prism_voltages_v"])
    for axis, sample in zip(axes, samples, strict=True):
        if sample is None:
            missing.append(axis)
            continue
        if sample.get("frozen_problem") != baseline.get("frozen_problem"):
            raise ModelContractError("stage stencils differ in frozen field/source problem")
        receipt = sample["materialization"]
        voltage = _vector(receipt.get("stripe_biases_v", []) + receipt.get("prism_voltages_v", []),
                          4, "stage stencil voltages")
        if np.flatnonzero(voltage - anchor).tolist() != [axis]:
            raise ModelContractError("stage stencil must perturb only its named voltage axis")
        stage = (_stripe_stage_observation(sample["observation"]) if stripe else
                 sample["observation"].get("center_particle_prism_handoff_validation"))
        if isinstance(stage, Mapping) and stage.get("status") == "observed" and stage.get("particle_id") != 1:
            raise ModelContractError("stage stencil must observe the controlled centre particle")
        if not isinstance(stage, Mapping) or stage.get("status") != "observed" or stage.get("particle_id") != 1:
            missing.append(axis)
            rejections[str(axis)] = str(stage.get("reason", "controlled stage events unavailable")) if isinstance(stage, Mapping) else "controlled stage events unavailable"
        else:
            _same_frozen_problem([_prism_stage_record(baseline), _prism_stage_record(sample)])
            if stripe and _slow_turn_signature_comparison(baseline, sample) == "mismatch":
                missing.append(axis)
                rejections[str(axis)] = "first slow-turn local phase/direction differs from anchor"
    return missing, rejections


def joint_ps_refinement_enabled(profile: Mapping[str, Any], materialization: Mapping[str, Any]) -> bool:
    mode = profile.get("single_stripe_refinement_mode")
    if mode is None:
        return False
    if (mode != "joint_ps_constrained" or resolve_active_stripe_axes(profile) != (0,)
            or (materialization.get("prism_handoff_target") or {}).get("mode") != "converging_clean_phase_energy"
            or materialization["stripe_biases_v"][1] != 0.0):
        raise ModelContractError("joint P/S refinement requires the explicit clean-energy single-S1 grounded-S2 scheme")
    return True


def _decide_joint_ps_refinement(baseline: Mapping[str, Any], samples: Sequence[Mapping[str, Any] | None],
                                profile: Mapping[str, Any], loop: Mapping[str, Any],
                                numerics: Mapping[str, Any], initial: Mapping[str, Any]) -> dict[str, Any]:
    axes = (0, 2, 3)
    record = _stripe_stage_record(baseline, profile)
    residuals, tolerances = _record_physical_vector(record), _record_tolerances(record)
    voltages = np.asarray(record["voltages_v"])
    result = dict(initial, refinement_mode="joint_ps_constrained")
    missing, rejected = _stage_stencils(baseline, samples, axes, stripe=True)
    # P probes may leave the P window, but each measured column needs the full
    # real return branch. Measurement qualification is not candidate acceptance.
    for axis, sample in zip(axes, samples, strict=True):
        if axis in missing:
            continue
        observation = sample["observation"]
        returned = observation.get("static_return_diagnostic", {})
        if (observation.get("return_topology") != baseline["observation"].get("return_topology")
                or returned.get("status") != "detector_hit" or returned.get("event_contract_ok") is not True
                or observation.get("termination_diagnostic", {}).get("physical_collision") is not False):
            missing.append(axis)
            rejected[str(axis)] = "joint column lacks the anchor's complete collision-free return branch"
    if missing:
        return dict(result, status="needs_stencil", next_action="measure_stencil",
                    required_axes=sorted(missing), stencil_rejections=rejected)
    columns = []
    for axis, sample in zip(axes, samples, strict=True):
        measured = _stripe_stage_record(sample, profile)
        _same_frozen_problem([_prism_stage_record(baseline), _prism_stage_record(sample)])
        step = measured["voltages_v"][axis] - voltages[axis]
        columns.append((_record_physical_vector(measured)-residuals)/step)
    columns = np.column_stack(columns)
    relative = relative_voltage_step(profile, float(np.max(np.abs(residuals[2:]/tolerances[2:]))))
    try:
        delta, _ = _joint_ps_step(columns, residuals, tolerances, voltages, numerics, relative)
    except ModelContractError as error:
        return dict(result, status="terminal", state="terminal", terminal_reason="solver_failure",
                    next_action="stop_S_preclosure", detail=str(error))
    delta *= _factor(loop, "advance_multiplier", "damping_factor")
    predicted = residuals + columns @ delta
    if np.max(np.abs(delta)) < _finite(loop["minimum_step_linf_v"], "minimum step"):
        return dict(result, status="step_too_small", next_action="stop_S_preclosure")
    if np.max(np.abs(predicted[2:]/tolerances[2:])) >= (
            1-_finite(loop["minimum_relative_improvement"], "relative improvement"))*result["maximum_scaled_abs_residual"]:
        return dict(result, status="residual_stagnation", next_action="stop_S_preclosure")
    proposed, applied = voltages.copy(), np.zeros(4)
    proposed[list(axes)] += delta
    applied[list(axes)] = delta
    return dict(result, status="proposed", next_action="run_S_candidate", next_voltages_v=proposed.tolist(),
                applied_step_v=applied.tolist(), predicted_s_residuals_mm=predicted[2:].tolist(),
                predicted_physical_acceptance_residuals=dict(zip(record["residual_names"], predicted.tolist(), strict=True)),
                joint_physical_jacobian_columns=columns.tolist(), joint_active_axes=list(axes),
                model_solver="bounded_linear_minimax__prism_acceptance_inequalities", relative_trust_tier=relative)


def decide_stripe_preclosure(
    baseline: Mapping[str, Any], stripe_1_trial: Mapping[str, Any] | None,
    stripe_2_trial: Mapping[str, Any] | None, contract: Mapping[str, Any],
    resolved_numerics: Mapping[str, Any], *, prism_1_trial: Mapping[str, Any] | None = None,
    prism_2_trial: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """Close actual S events at a passed P anchor; full transport stays a separate requirement."""
    profile, loop = _profile(contract)
    joint = joint_ps_refinement_enabled(profile, baseline["materialization"])
    axes = resolve_active_stripe_axes(profile)
    if axes == (0,):
        if baseline["materialization"]["stripe_biases_v"][1] != 0.0:
            raise ModelContractError("inactive S2 must remain grounded at zero volts")
        if stripe_2_trial is not None:
            raise ModelContractError("inactive S2 cannot supply a voltage stencil")
    p = decide_prism_preclosure(baseline, None, None, contract, resolved_numerics, require_columns=False)
    if p["status"] == "terminal":
        return p
    if p["status"] != "stage_passed":
        return dict(p, status="stage_required", next_action="prism_preclosure", stage_next="prism_preclosure")
    centre = _stripe_stage_observation(baseline["observation"])
    if not isinstance(centre, Mapping) or centre.get("status") != "observed":
        termination = baseline["observation"].get("termination_diagnostic", {})
        reason = ("collision_or_invalid_topology" if termination.get("physical_collision") is True
                  or termination.get("kind") == "programmatic_topology_rejection" else "missing_target_phase")
        return dict(p, status="terminal", state="terminal", terminal_reason=reason,
                    next_action="stop_preclosure", coordinate_group="stripe_1_stripe_2")
    record = _stripe_stage_record(baseline, profile)
    voltages = np.asarray(record["voltages_v"])
    residuals = _record_physical_vector(record)[2:]
    tolerances = _record_tolerances(record)[2:]
    maximum_residual = float(np.max(np.abs(residuals / tolerances)))
    indices = np.asarray(axes, dtype=int)
    lower = _vector(resolved_numerics.get("lower_bounds_v"), 4, "lower voltage bounds")[indices]
    upper = _vector(resolved_numerics.get("upper_bounds_v"), 4, "upper voltage bounds")[indices]
    if np.any(lower >= upper) or np.any(voltages[indices] < lower) or np.any(voltages[indices] > upper):
        raise ModelContractError("S baseline lies outside compiled voltage bounds")
    result = dict(schema_version=1, role="mrtof_stripe_preclosure_decision",
                  coordinate_group="stripe_1_stripe_2", stage_only=True,
                  full_workpoint_qualified=False, observation_record=record,
                  active_stripe_axes=[UNKNOWN_NAMES[axis] for axis in axes],
                  voltages_v=voltages.tolist(), next_voltages_v=voltages.tolist(),
                  maximum_scaled_abs_residual=maximum_residual)
    if maximum_residual <= 1.0:
        observation = baseline["observation"]
        termination = observation.get("termination_diagnostic", {})
        static = observation.get("static_return_diagnostic", {})
        qualified = (observation.get("status") == "full_drift_observed"
                     and observation.get("return_topology") in {
                         "exact_target_k_phase_return", "coordinate_return_before_target_phase"}
                     and termination.get("physical_collision") is False
                     and static.get("status") == "detector_hit"
                     and static.get("event_contract_ok") is True
                     and record["maximum_scaled_abs_residual"] <= 1.0)
        return dict(result, status="terminal", state="terminal",
                    terminal_reason="success" if qualified else "collision_or_invalid_topology",
                    next_action="complete" if qualified else "stop_preclosure",
                    stage_only=not qualified, full_workpoint_qualified=qualified)
    if joint:
        return _decide_joint_ps_refinement(baseline, (stripe_1_trial, prism_1_trial, prism_2_trial),
                                           profile, loop, resolved_numerics, result)
    samples = tuple((stripe_1_trial, stripe_2_trial)[axis] for axis in axes)
    missing, rejections = _stage_stencils(baseline, samples, axes, stripe=True)
    signature_checks = {str(axis): _slow_turn_signature_comparison(baseline, sample)
                        for axis, sample in zip(axes, samples, strict=True) if sample is not None}
    result["slow_turn_signature_compatibility"] = {
        "status": ("mismatch" if "mismatch" in signature_checks.values() else
                   "matched" if len(signature_checks) == len(axes) and
                   all(value == "matched" for value in signature_checks.values()) else "unknown"),
        "axes": signature_checks,
    }
    for axis, sample in zip(axes, samples, strict=True):
        if axis in missing:
            continue
        prism = decide_prism_preclosure(
            sample, None, None, contract, resolved_numerics, require_columns=False,
        )
        if prism["status"] != "stage_passed":
            missing.append(axis)
            rejections[str(axis)] = "S stencil P handoff is not within acceptance tolerances"
    missing.sort()
    if missing:
        return dict(result, status="needs_stencil", next_action="measure_stencil",
                    required_axes=missing, stencil_rejections=rejections)
    records = tuple(None if trial is None else _stripe_stage_record(trial, profile)
                    for trial in (stripe_1_trial, stripe_2_trial))
    columns = refresh_s_local_jacobian(record, *records, axes=axes)
    scales = _vector(resolved_numerics.get("parameter_scales_v"), 4, "parameter scales")[indices]
    if np.any(scales <= 0.0):
        raise ModelContractError("S parameter scales must be positive")
    scaled = columns[2:] * scales / tolerances[:, None]
    result["scaled_rank"] = int(np.linalg.matrix_rank(scaled))
    try:
        raw, method, condition = scaled_two_coordinate_step(columns[2:], residuals, scales, tolerances)
    except np.linalg.LinAlgError as error:
        return dict(result, status="terminal", state="terminal", terminal_reason="solver_failure",
                    next_action="stop_S_preclosure", detail=str(error))
    raw *= _factor(loop, "advance_multiplier", "damping_factor")
    relative = relative_voltage_step(profile, maximum_residual)
    delta, alpha = bounded_coordinate_step(
        voltages[indices], raw, relative * np.maximum(np.abs(voltages[indices]), 1.0), lower, upper,
    )
    if alpha <= 0.0 or float(np.max(np.abs(delta))) < _finite(loop["minimum_step_linf_v"], "minimum step"):
        return dict(result, status="voltage_bound" if alpha <= 0.0 else "step_too_small",
                    next_action="stop_S_preclosure")
    proposed = voltages.copy()
    proposed[indices] += delta
    applied = np.zeros(4)
    applied[indices] = delta
    return dict(result, status="proposed", next_action="run_S_candidate",
                next_voltages_v=proposed.tolist(), applied_step_v=applied.tolist(),
                predicted_s_residuals_mm=(residuals + columns[2:] @ delta).tolist(),
                local_s_physical_jacobian_columns=columns.tolist(), model_solver=method,
                scaled_condition_number=condition, relative_trust_tier=relative, damping_line_factor=alpha)


def decide_preclosure_stage(
    stage: str, baseline: Mapping[str, Any], sample_1: Mapping[str, Any] | None,
    sample_2: Mapping[str, Any] | None, contract: Mapping[str, Any],
    resolved_numerics: Mapping[str, Any],
    *, controller_policy: Mapping[str, Any] | None = None,
    joint_prism_trials: Sequence[Mapping[str, Any] | None] = (None, None),
) -> dict[str, Any]:
    """The original controller's two-coordinate bootstrap, without a fictitious full Jacobian."""
    if stage == "stripe_preclosure":
        return decide_stripe_preclosure(baseline, sample_1, sample_2, contract, resolved_numerics,
                                       prism_1_trial=joint_prism_trials[0], prism_2_trial=joint_prism_trials[1])
    if stage != "prism_preclosure":
        raise ModelContractError("unknown preclosure stage")
    passed = decide_prism_preclosure(baseline, None, None, contract, resolved_numerics, require_columns=False)
    if passed["status"] == "terminal":
        return passed
    if passed["status"] == "stage_passed":
        centre = _stripe_stage_observation(baseline["observation"])
        if isinstance(centre, Mapping) and centre.get("status") == "observed" and centre.get("particle_id") == 1:
            return dict(passed, next_action="stripe_preclosure", stage_next="stripe_preclosure")
        return passed
    # A missing column is normal bootstrap progress, not an optimizer failure.
    missing, rejections = _stage_stencils(baseline, (sample_1, sample_2), (2, 3), stripe=False)
    if missing:
        return dict(passed, status="needs_stencil", next_action="measure_stencil",
                    required_axes=missing, stencil_rejections=rejections)
    return decide_prism_preclosure(baseline, sample_1, sample_2, contract, resolved_numerics,
                                  controller_policy=controller_policy)


def decide_iteration(
    prior: Mapping[str, Any],
    observation: Mapping[str, Any],
    materialization: Mapping[str, Any],
    contract: Mapping[str, Any],
    history: Sequence[Mapping[str, Any]],
    iteration: int,
    *,
    recovery_resume: bool = False,
) -> dict[str, Any]:
    """Advance the finite-state machine after one real centre flight."""
    if iteration < 1:
        raise ModelContractError("iteration must be positive")
    profile, loop = _profile(contract)
    if resolve_active_stripe_axes(profile) != (0, 1):
        raise ModelContractError("single active Stripe requires the staged controller, not dual-axis recovery")
    if tuple(prior.get("unknown_names", ())) != UNKNOWN_NAMES or tuple(
        prior.get("residual_names", ())
    ) != RESIDUAL_NAMES:
        raise ModelContractError("prior workpoint Jacobian identity differs")
    if prior.get("status") not in {"linearized_candidate_step", "transported_linearized_candidate_step"}:
        raise ModelContractError("prior workpoint is not an eligible real-flight seed")

    termination = observation.get("termination_diagnostic")
    if isinstance(termination, Mapping) and termination.get("physical_collision") is True:
        return _invalid_trial_backtrack(
            prior=prior, materialization=materialization, loop=loop, history=history, iteration=iteration,
            reason="collision_or_invalid_topology", detail="real centre particle collided with an electrode",
        )
    if observation.get("status") != "full_drift_observed":
        return _invalid_trial_backtrack(
            prior=prior, materialization=materialization, loop=loop, history=history, iteration=iteration,
            reason="collision_or_invalid_topology", detail=f"real flight status is {observation.get('status')!r}",
        )
    topology = observation.get("return_topology")
    if topology not in {"exact_target_k_phase_return", "coordinate_return_before_target_phase"}:
        return _invalid_trial_backtrack(
            prior=prior, materialization=materialization, loop=loop, history=history, iteration=iteration,
            reason="collision_or_invalid_topology", detail=f"unsupported return topology {topology!r}",
        )
    residual_map = observation.get("residuals")
    if not isinstance(residual_map, Mapping) or RESIDUAL_NAMES[3] not in residual_map:
        return _invalid_trial_backtrack(
            prior=prior, materialization=materialization, loop=loop, history=history, iteration=iteration,
            reason="missing_target_phase", detail="real flight did not record a target-K phase y sample",
        )

    static_return = observation.get("static_return_diagnostic")
    if (
        not isinstance(static_return, Mapping)
        or static_return.get("status") != "detector_hit"
        or static_return.get("event_contract_ok") is not True
    ):
        return _invalid_trial_backtrack(
            prior=prior, materialization=materialization, loop=loop, history=history, iteration=iteration,
            reason="collision_or_invalid_topology",
            detail="real flight did not complete the declared static detector-return topology",
        )

    record, residuals, voltages = _observation_record(observation, materialization, profile)
    if record["maximum_scaled_abs_residual"] <= 1.0:
        return _terminal(
            "success", iteration=iteration,
            detail="all four real-flight residuals and the static detector-return contract pass",
            record=record,
        )

    previous_records = [
        item["observation_record"]
        for item in history
        if isinstance(item, Mapping) and isinstance(item.get("observation_record"), Mapping)
    ]
    cycle_tolerance = _finite(loop["cycle_voltage_tolerance_v"], "cycle voltage tolerance")
    # Recovery intentionally replays the accepted anchor once to derive the
    # first candidate from the newly measured local S columns.  It is not a
    # second real flight and therefore cannot be a physical two-point cycle.
    if not recovery_resume and len(previous_records) >= 2:
        two_back = _vector(previous_records[-2].get("voltages_v"), 4, "two-back voltages")
        if float(np.max(np.abs(voltages - two_back))) <= cycle_tolerance:
            return _terminal(
                "two_point_cycle", iteration=iteration,
                detail="voltage vector returned to the two-back point", record=record,
            )

    target_ratio = _finite(materialization.get("target_low_field_tangent_ratio_vy_over_vz"), "target tangent ratio")
    angle_tolerance = _finite(
        profile["automatic_iteration"]["acceptance_tolerances"][ACCEPTANCE_NAMES[1]],
        "angle acceptance tolerance",
    )
    angle_residual = math.degrees(math.atan(target_ratio + residuals[1]) - math.atan(target_ratio))
    prism_out = (
        abs(residuals[0]) > _finite(
            profile["automatic_iteration"]["acceptance_tolerances"][RESIDUAL_NAMES[0]],
            "position tolerance",
        )
        or abs(angle_residual) > angle_tolerance
    )
    coordinate_group = "prism_1_prism_2" if prism_out else "stripe_1_stripe_2"
    rows = np.asarray([0, 1] if prism_out else [2, 3])
    indices = np.asarray([2, 3] if prism_out else [0, 1])
    maximum_iterations = int(loop["maximum_iterations"])
    valid_group_iteration = 1 + sum(
        isinstance(item, Mapping)
        and item.get("coordinate_group") == coordinate_group
        and isinstance(item.get("observation_record"), Mapping)
        for item in history
    )
    if maximum_iterations < 1 or (not recovery_resume and valid_group_iteration >= maximum_iterations):
        return _terminal(
            "maximum_iterations", iteration=iteration,
            detail=(f"maximum valid-flight iteration count {maximum_iterations} reached for "
                    f"{coordinate_group}"),
            record=record,
        )

    def active_scaled(record_value: Mapping[str, Any]) -> np.ndarray:
        residual_values = np.asarray([
            _finite(record_value["physical_acceptance_residuals"][name], name)
            for name in RESIDUAL_NAMES
        ])
        tolerance_values = np.asarray([
            _finite(record_value["acceptance_tolerances"][name], f"{name} tolerance")
            for name in ACCEPTANCE_NAMES
        ])
        return residual_values[rows] / tolerance_values[rows]

    anchor = _accepted_anchor(history, coordinate_group)
    current_active_norm = float(np.linalg.norm(active_scaled(record)))
    anchor_active_norm = float(np.linalg.norm(active_scaled(anchor))) if anchor is not None else None
    improvement_floor = _finite(loop["minimum_relative_improvement"], "improvement floor")
    previous_decision = history[-1] if history and isinstance(history[-1], Mapping) else None
    previous_state = _latest_recovery_state(history)
    predicted_norm = None
    if isinstance(previous_decision, Mapping) and previous_decision.get("coordinate_group") == coordinate_group:
        predicted = previous_decision.get("predicted_physical_acceptance_residuals")
        if isinstance(predicted, Mapping) and anchor is not None:
            predicted_record = {**record, "physical_acceptance_residuals": predicted}
            predicted_norm = float(np.linalg.norm(active_scaled(predicted_record)))
    direction_wrong = _prediction_direction_error(previous_decision, record, rows)
    assessment = assess_candidate_prediction(
        coordinate_group=coordinate_group, current_active_norm=current_active_norm,
        anchor_active_norm=anchor_active_norm, predicted_active_norm=predicted_norm,
        previous_decision=previous_decision, previous_state=previous_state,
        improvement_floor=improvement_floor, direction_wrong=direction_wrong,
        recovery_resume=recovery_resume)
    accepted = assessment["accepted"]
    prediction_assessment = assessment["prediction_assessment"]
    trusted_recovery_prediction = assessment["trusted_recovery_prediction"]
    rejected_line_count = _same_rejected_line(history, anchor, coordinate_group)
    if not accepted:
        rejected_line_count += 1
        if coordinate_group == "stripe_1_stripe_2" and (
            direction_wrong or rejected_line_count >= 2
        ):
            reason = (
                "prediction_direction_wrong"
                if direction_wrong else "consecutive_same_direction_rejected_candidates"
            )
            prediction_assessment["model_invalid_reason"] = reason
            return _local_model_refresh_required(
                iteration=iteration,
                coordinate_group=coordinate_group,
                record=record,
                anchor=anchor,
                loop=loop,
                assessment=prediction_assessment,
                reason=reason,
                rejected_line_count=rejected_line_count,
            )
        rejected = _invalid_trial_backtrack(
            prior=prior, materialization=materialization, loop=loop, history=history, iteration=iteration,
            reason="residual_stagnation",
            detail=(f"{coordinate_group} candidate was physically valid but did not meet the minimum "
                    f"relative-improvement floor: scaled residual norm {anchor_active_norm:.6g} -> "
                    f"{current_active_norm:.6g}"),
        )
        rejected["observation_record"] = record
        rejected["prediction_assessment"] = prediction_assessment
        rejected["candidate_accepted"] = False
        rejected["rejected_coordinate_group"] = coordinate_group
        rejected["recovery_state"] = _recovery_state(
            anchor=anchor,
            advance_multiplier=_factor(loop, "advance_multiplier", "damping_factor"),
            backtrack_multiplier=_factor(loop, "backtrack_multiplier", "damping_factor"),
            rejected_line_count=rejected_line_count,
            recovery_origin_voltages_v=rejected.get("recovery_state", {}).get("recovery_origin_voltages_v"),
            topology_boundary_voltages_v=(
                rejected.get("recovery_state", {}).get("topology_boundary_voltages_v")
            ),
        )
        return rejected

    if coordinate_group == "stripe_1_stripe_2" and direction_wrong and not recovery_resume:
        prediction_assessment["model_invalid_reason"] = "prediction_direction_wrong"
        return _local_model_refresh_required(
            iteration=iteration,
            coordinate_group=coordinate_group,
            record=record,
            anchor=anchor,
            loop=loop,
            assessment=prediction_assessment,
            reason="prediction_direction_wrong",
            rejected_line_count=0,
            candidate_accepted=True,
        )

    phase_records: list[Mapping[str, Any]] = []
    for item in reversed(history):
        if not isinstance(item, Mapping):
            continue
        historical_record = item.get("observation_record")
        if not isinstance(historical_record, Mapping):
            continue
        if item.get("coordinate_group") != coordinate_group:
            break
        phase_records.append(historical_record)
    phase_records.reverse()

    non_improving_limit = int(loop["maximum_consecutive_non_improving_iterations"])
    if non_improving_limit < 1:
        raise ModelContractError("automatic iteration improvement controls are invalid")
    norms = [float(np.linalg.norm(active_scaled(item))) for item in phase_records] + [
        float(np.linalg.norm(active_scaled(record)))
    ]
    non_improving = 0
    for previous, current in zip(reversed(norms[:-1]), reversed(norms[1:])):
        relative = (previous - current) / max(previous, np.finfo(float).tiny)
        if relative >= improvement_floor:
            break
        non_improving += 1
    if non_improving >= non_improving_limit and not recovery_resume and not trusted_recovery_prediction:
        return _terminal(
            "residual_stagnation", iteration=iteration,
            detail=(f"{coordinate_group} residual norm failed to improve for "
                    f"{non_improving} consecutive valid flights"),
            record=record,
        )

    oscillation_window = int(loop["oscillation_window"])
    residual_history = [active_scaled(item) for item in phase_records[-max(0, oscillation_window - 1):]] + [
        active_scaled(record)
    ]
    if oscillation_window >= 3 and len(residual_history) == oscillation_window:
        flips = [float(np.dot(left, right)) < 0.0 for left, right in zip(residual_history, residual_history[1:])]
        recent_norms = norms[-oscillation_window:]
        if all(flips) and min(recent_norms) >= (1.0 - improvement_floor) * recent_norms[0]:
            return _terminal(
                "oscillation", iteration=iteration,
                detail=f"residual direction alternated for {oscillation_window} flights without improvement",
                record=record,
            )

    base_jacobian = np.asarray(prior.get("physical_jacobian_rows"), dtype=float)
    if base_jacobian.shape != (4, 4) or not np.all(np.isfinite(base_jacobian)):
        raise ModelContractError("prior physical Jacobian must be a finite 4x4 matrix")
    physical_jacobian = _physical_jacobian(
        base_jacobian,
        target_ratio=target_ratio,
        tangent_residual=residuals[1],
    )
    jacobian = _latest_phase_jacobian(history, coordinate_group, physical_jacobian)
    jacobian = _broyden_update(jacobian, anchor, record)
    subsystem = jacobian[np.ix_(rows, indices)]
    if np.linalg.matrix_rank(subsystem) != 2:
        return _terminal(
            "solver_failure", iteration=iteration,
            detail="selected two-coordinate Jacobian is rank deficient", record=record,
        )
    numerics = prior.get("resolved_numerics")
    if not isinstance(numerics, Mapping):
        raise ModelContractError("prior workpoint lacks resolved numerics")
    parameter_scales = _vector(numerics.get("parameter_scales_v"), 4, "parameter voltage scales")[indices]
    tolerances = _record_tolerances(record)[rows]
    try:
        raw, model_solver, condition_number = scaled_two_coordinate_step(
            subsystem, _record_physical_vector(record)[rows], parameter_scales, tolerances,
        )
    except np.linalg.LinAlgError as exc:
        return _terminal("solver_failure", iteration=iteration,
                         detail=f"two-coordinate scaled solve failed: {exc}", record=record)
    advance_multiplier = _factor(loop, "advance_multiplier", "damping_factor")
    trusted_prediction_count = 0
    if isinstance(previous_state, Mapping):
        advance_multiplier = _finite(
            previous_state.get("advance_multiplier", advance_multiplier), "stored advance multiplier"
        )
        trusted_prediction_count = int(previous_state.get("trusted_prediction_count", 0))
        if trusted_prediction_count < 0:
            raise ModelContractError("stored trusted prediction count is invalid")
    rho = prediction_assessment.get("realized_over_predicted_reduction")
    if isinstance(rho, (int, float)) and math.isfinite(float(rho)) and float(rho) >= 0.75:
        trusted_prediction_count += 1
        advance_multiplier = min(1.0, advance_multiplier + 0.25)
        prediction_assessment["prediction_confidence"] = "trusted"
    else:
        trusted_prediction_count = 0
        if isinstance(rho, (int, float)) and math.isfinite(float(rho)):
            # A physical improvement can still be a poor local prediction.
            # Preserve that accepted evidence for the Broyden update, but do
            # not let the next proposal inherit its prior aggressive range.
            advance_multiplier *= _factor(loop, "backtrack_multiplier", "damping_factor")
            prediction_assessment["prediction_confidence"] = "poor_shrunk"
        else:
            prediction_assessment["prediction_confidence"] = "unmeasured"
    raw *= advance_multiplier
    relative_step = relative_voltage_step(
        profile, _finite(record["maximum_scaled_abs_residual"], "maximum scaled residual")
    )
    maximum = relative_step * np.maximum(np.abs(voltages[indices]), 1.0)
    topology_boundary_origin = None
    if coordinate_group == "prism_1_prism_2" and isinstance(previous_state, Mapping):
        stored_boundary = previous_state.get("topology_boundary_voltages_v")
        if isinstance(stored_boundary, list):
            origin = _vector(stored_boundary, 4, "stored topology boundary voltages")
            remaining = origin[indices] - voltages[indices]
            if float(raw @ remaining) > 0.0:
                # A real flight already proved ``origin`` invalid and the
                # current point valid.  Continue toward that boundary only by
                # bisecting the remaining voltage gap; otherwise the normal
                # percentage trust tier can repeatedly jump across it.
                boundary_radius = (
                    _factor(loop, "backtrack_multiplier", "damping_factor")
                    * float(np.max(np.abs(remaining)))
                )
                if boundary_radius > 0.0:
                    maximum = np.minimum(maximum, boundary_radius)
                    topology_boundary_origin = origin
                    prediction_assessment["topology_boundary_radius_linf_v"] = boundary_radius
    provisional_bound = None
    if recovery_resume:
        for item in reversed(history):
            if not isinstance(item, Mapping) or item.get("coordinate_group") != coordinate_group:
                continue
            recovery_model = item.get("recovery_state", {}).get("model")
            if isinstance(recovery_model, Mapping) and recovery_model.get("trusted_radius_linf_v") is not None:
                provisional_bound = _finite(
                    recovery_model["trusted_radius_linf_v"], "S recovery trusted radius"
                )
                maximum = np.minimum(maximum, provisional_bound)
                break
            validation = item.get("local_s_model_validation")
            if isinstance(validation, Mapping) and (
                validation.get("validation_status") == "provisional_no_nearby_history"
                and validation.get("first_correction_requires_real_prediction_acceptance") is True
            ):
                provisional_bound = _finite(
                    validation.get("first_correction_max_linf_v"),
                    "provisional S recovery correction bound",
                )
                if provisional_bound <= 0.0:
                    raise ModelContractError("provisional S recovery correction bound must be positive")
                maximum = np.minimum(maximum, provisional_bound)
                break
    else:
        for item in reversed(history):
            if not isinstance(item, Mapping) or item.get("recovery_resume_proposal") is not True:
                continue
            assessment = item.get("prediction_assessment")
            if isinstance(assessment, Mapping) and assessment.get("provisional_local_model_bound_v") is not None:
                provisional_bound = _finite(
                    assessment["provisional_local_model_bound_v"], "persisted S recovery trusted radius"
                )
                # Grow only after each trusted real prediction.  Never jump
                # directly from the recovered local radius back to the 1% tier.
                maximum = np.minimum(maximum, provisional_bound * (2.0 ** min(trusted_prediction_count, 4)))
                prediction_assessment["recovery_trust_bound_v"] = float(np.max(maximum))
                break
    lower = _vector(numerics.get("lower_bounds_v"), 4, "lower voltage bounds")[indices]
    upper = _vector(numerics.get("upper_bounds_v"), 4, "upper voltage bounds")[indices]
    active_delta, alpha = bounded_coordinate_step(
        voltages[indices], raw, maximum, lower, upper,
    )
    if alpha <= 0.0:
        return _terminal(
            "voltage_bound", iteration=iteration,
            detail="no bounded trust-region step remains", record=record,
        )
    delta = np.zeros(4)
    delta[indices] = active_delta
    minimum_step = _finite(loop["minimum_step_linf_v"], "minimum voltage step")
    if float(np.max(np.abs(delta))) < minimum_step:
        return _terminal(
            "step_too_small", iteration=iteration,
            detail=f"bounded step is smaller than {minimum_step} V", record=record,
        )
    proposed = voltages + delta
    predicted_physical = _record_physical_vector(record) + jacobian @ delta
    prediction_assessment["next_advance_multiplier"] = advance_multiplier
    if recovery_resume:
        prediction_assessment["recovery_resume"] = True
        prediction_assessment["first_real_prediction_acceptance_required"] = True
        prediction_assessment["provisional_local_model_bound_v"] = provisional_bound
    return {
        "schema_version": 1,
        "role": "mrtof_downstream_workpoint_iteration_decision",
        "state": "continue",
        "terminal_reason": None,
        "iteration": iteration,
        "coordinate_group": coordinate_group,
        "observation_record": record,
        "accepted_workpoint": record,
        "candidate_accepted": True,
        "recovery_resume_proposal": recovery_resume,
        "prediction_assessment": prediction_assessment,
        "recovery_state": _recovery_state(
            anchor=record,
            advance_multiplier=advance_multiplier,
            backtrack_multiplier=_factor(loop, "backtrack_multiplier", "damping_factor"),
            trusted_prediction_count=trusted_prediction_count,
            topology_boundary_voltages_v=topology_boundary_origin,
        ),
        "local_physical_jacobian_rows": jacobian.tolist(),
        "scaled_subsystem_condition_number": condition_number,
        "model_solver": model_solver,
        "relative_trust_limit": relative_step,
        "predicted_physical_acceptance_residuals": dict(
            zip(RESIDUAL_NAMES, predicted_physical.tolist(), strict=True)
        ),
        "raw_damped_subsystem_step_v": raw.tolist(),
        "trust_scale": alpha,
        "applied_correction_v": delta.tolist(),
        "proposed_voltages_v": proposed.tolist(),
        "next_action": "run_real_center_flight_on_reused_fixed_response_fields",
    }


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
    from msplatform.analysis import oa_mr_timing as _timing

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
