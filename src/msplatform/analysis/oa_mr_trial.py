"""Measured OA-MR event diagnostics without file or solver ownership."""
from __future__ import annotations
import math
from typing import Any
from msplatform.contracts.particle_physics import (
    kinetic_energy_ev,
)
from msplatform.components.multi_reflection_tof.dual_stripe_l0 import (
    CONVERGING_PRISM_ENERGY_RESIDUAL,
)
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.contracts.source_phase_space import finite_source_value as _finite
from msplatform.components.multi_reflection_tof.operating_authority import vector as _vector
from msplatform.components.multi_reflection_tof.prism_handoff import (
    ProjectPhaseSpaceState,
    observation_from_simion_events,
    prism_handoff_residuals,
)

import msplatform.assembly.models.oa_mr_flight as _model

def _prism_handoff_event_prefix(events: list[dict[str, Any]], *, clean_phase: bool = False) -> list[dict[str, Any]]:
    """Keep the completed particle-1 injection segment, not downstream losses."""
    turns = [
        index for index, event in enumerate(events)
        if event.get("kind") == "pre_origin_positive_mirror_turn" and event.get("ion") == 1
    ]
    if len(turns) != 1:
        raise ModelContractError("P1/P2 hand-off requires one first positive-mirror turn")
    if clean_phase:
        planes = [index for index, event in enumerate(events)
                  if event.get("ion") == 1 and event.get("kind") == "central_plane_directional"
                  and event.get("n") == 1 and event.get("direction_z") == -1]
        if len(planes) != 1 or planes[0] <= turns[0] or float(events[planes[0]]["t_us"]) <= float(events[turns[0]]["t_us"]):
            raise ModelContractError("clean P handoff requires one ordered first central n1 -z event")
        return events[:planes[0]+1]
    return events[:turns[0] + 1]




def _converging_prism_energy_observation(events: list[dict[str, Any]], trial: dict[str, Any], *, clean_action) -> dict[str, Any]:
    """Measure reference slow energy at the first clean z=0 plane, not at a mirror turn."""
    target = trial.get("prism_handoff_target")
    if target is None:
        return {}
    prefix = _prism_handoff_event_prefix(events, clean_phase=True)
    event = prefix[-1]
    state = {"position_mm": [_finite(event.get(key), "clean position") for key in ("x_mm", "y_mm", "z_mm")],
             "velocity_mm_per_us": [_finite(event.get(key), "clean velocity") for key in ("vx_mm_us", "vy_mm_us", "vz_mm_us")],
             "t_us": _finite(event.get("t_us"), "clean time"), "event": "central_plane_directional__n1__minus_z"}
    y = state["position_mm"][1]
    vy, vz = state["velocity_mm_per_us"][1:]
    lo, hi = target["clean_y_interval_mm"]
    # The canonical central root assigns z_mm=0; this checks event identity,
    # not a new trajectory-integration tolerance.
    if not lo < y < hi or vy <= 0 or vz >= 0 or state["position_mm"][0] != 0 or state["position_mm"][2] != 0:
        raise ModelContractError("first clean central phase is outside its vacuum/reference domain")
    mass, charge = _finite(trial.get("particle_mass_th"), "particle mass"), _finite(trial.get("charge_state"), "particle charge")
    source = trial.get("source_center_state")
    if (mass <= 0 or charge <= 0 or trial["stripe_biases_v"][1] != 0 or not isinstance(source, dict)
            or source.get("mass_th") != mass or source.get("charge_e") != charge):
        raise ModelContractError("clean-phase energy requires valid mass/charge and grounded S2")
    if any(e.get("kind") in {"terminal", "splat"} and e.get("splat", e.get("code")) == -1 for e in prefix):
        raise ModelContractError("clean phase follows an electrode collision")
    action = clean_action(state=state, mass_amu=mass, charge_state=charge,
                                             target=target, stripe_1_voltage_v=trial["stripe_biases_v"][0])
    # Preserve the historical key for old centre receipts; the shared function
    # deliberately names the effective model term so new consumers cannot
    # confuse it with a measured physical scalar potential.
    return {"first_clean_phase_state": state,
            "clean_phase_slow_energy_per_charge_v": action["clean_phase_slow_energy_per_charge_v"],
            "design_potential_delta_v": action["design_effective_potential_delta_v"],
            CONVERGING_PRISM_ENERGY_RESIDUAL: action[CONVERGING_PRISM_ENERGY_RESIDUAL]}


def _measured_converging_prism_energy_observation(events: list[dict[str, Any]], trial: dict[str, Any], *, clean_action) -> dict[str, Any]:
    """Apply the same frozen L0 model to a declared measured 3D probe state."""
    target=trial.get("prism_handoff_target")
    if target is None:
        return {}
    if trial.get("source_projection") != "measured_exit_centroid" or trial["stripe_biases_v"][1] != 0:
        raise ModelContractError("Measured clean action requires explicit centroid identity and grounded S2")
    prefix=_prism_handoff_event_prefix(events,clean_phase=True)
    event=prefix[-1]
    state=dict(position_mm=[_finite(event.get(f"{a}_mm"),"measured clean position") for a in "xyz"],
               velocity_mm_per_us=[_finite(event.get(f"v{a}_mm_us"),"measured clean velocity") for a in "xyz"],
               t_us=_finite(event.get("t_us"),"measured clean time"),event="central_plane_directional__n1__minus_z")
    lo,hi=target["clean_y_interval_mm"]
    if (not lo<state["position_mm"][1]<hi or state["position_mm"][2] != 0
            or state["velocity_mm_per_us"][1]<=0 or state["velocity_mm_per_us"][2]>=0):
        raise ModelContractError("Measured clean phase is outside the declared L0 reference domain")
    if any(e.get("kind") in {"terminal","splat"} and e.get("splat",e.get("code")) == -1 for e in prefix):
        raise ModelContractError("Measured clean action follows an electrode collision")
    action=clean_action(state=state,mass_amu=trial["particle_mass_th"],charge_state=trial["charge_state"],
        target=target,stripe_1_voltage_v=trial["stripe_biases_v"][0])
    return dict(action,first_clean_phase_state=state,
                model_scope="Measured 3D state with original x/vx; frozen L0 design effective Psi, not physical 3D potential")


def _bunch_center_prism_handoff_validation(
    events: list[dict[str, Any]], trial: dict[str, Any], *, clean_action, source_state: ProjectPhaseSpaceState | None = None,
) -> dict[str, Any]:
    """Publish the forward P segment without qualifying the full flight."""
    source = _model._bunch_center_source_state(trial) if source_state is None else source_state
    if source is None:
        return {"status": "not_available__legacy_source_receipt"}
    try:
        observation = observation_from_simion_events(
            _prism_handoff_event_prefix(events, clean_phase=trial.get("prism_handoff_target") is not None), source, ion_number=1,
        )
        residuals = dict(prism_handoff_residuals(
            observation,
            target_positive_mirror_turn_y_mm=float(trial["target_positive_mirror_turn_y_mm"]),
            target_tangent_ratio_vy_over_vz=float(
                trial["target_low_field_tangent_ratio_vy_over_vz"]
            ),
        ))
        energy_observation = (_converging_prism_energy_observation(events, trial, clean_action=clean_action) if source_state is None
                              else _measured_converging_prism_energy_observation(events, trial, clean_action=clean_action))
        if energy_observation:
            residuals[CONVERGING_PRISM_ENERGY_RESIDUAL] = energy_observation[CONVERGING_PRISM_ENERGY_RESIDUAL]
    except ModelContractError as error:
        return {"status": "incomplete", "particle_id": 1, "reason": str(error)}
    reference = observation.p2_shield_low_field_reference
    actual_ratio = reference.velocity_mm_per_us[1] / reference.velocity_mm_per_us[2]
    target_ratio = float(trial["target_low_field_tangent_ratio_vy_over_vz"])
    return {
        "status": "observed", "particle_id": 1,
        "p2_low_field_reference_state": {
            "position_mm": reference.position_mm,
            "velocity_mm_per_us": reference.velocity_mm_per_us,
        },
        "positive_mirror_turn_state": {
            "position_mm": observation.positive_mirror_turn.position_mm,
            "velocity_mm_per_us": observation.positive_mirror_turn.velocity_mm_per_us,
        },
        "residuals": residuals,
        **energy_observation,
        "physical_acceptance_residuals": {
            **({CONVERGING_PRISM_ENERGY_RESIDUAL: residuals[CONVERGING_PRISM_ENERGY_RESIDUAL]} if energy_observation else {}),
            "P1_P2_positive_mirror_turn_y_mm": residuals["P1_P2_positive_mirror_turn_y_mm"],
            "P1_P2_P2_shield_low_field_angle_degrees": math.degrees(
                math.atan(actual_ratio) - math.atan(target_ratio)
            ),
        },
    }


def _bunch_center_workpoint_validation(
    events: list[dict[str, Any]], trial: dict[str, Any], *, clean_action, source_state: ProjectPhaseSpaceState | None = None,
) -> dict[str, Any]:
    """Measure the four existing workpoint residuals on frozen particle 1."""
    source = _model._bunch_center_source_state(trial) if source_state is None else source_state
    if source is None:
        return {"status": "not_available__legacy_source_receipt"}
    try:
        observation = observation_from_simion_events(events, source, ion_number=1)
        residuals = dict(prism_handoff_residuals(
            observation,
            target_positive_mirror_turn_y_mm=float(trial["target_positive_mirror_turn_y_mm"]),
            target_tangent_ratio_vy_over_vz=float(
                trial["target_low_field_tangent_ratio_vy_over_vz"]
            ),
        ))
        energy_observation = (_converging_prism_energy_observation(events, trial, clean_action=clean_action) if source_state is None
                              else _measured_converging_prism_energy_observation(events, trial, clean_action=clean_action))
        if energy_observation:
            residuals[CONVERGING_PRISM_ENERGY_RESIDUAL] = energy_observation[CONVERGING_PRISM_ENERGY_RESIDUAL]
        target_ratio = _finite(
            trial["target_low_field_tangent_ratio_vy_over_vz"],
            "target low-field tangent ratio",
        )
        actual_ratio = (
            observation.p2_shield_low_field_reference.velocity_mm_per_us[1]
            / observation.p2_shield_low_field_reference.velocity_mm_per_us[2]
        )
        origins = [
            event for event in events
            if event.get("kind") == "drift_phase_origin" and event.get("ion") == 1
        ]
        if len(origins) != 1:
            raise ModelContractError("bunch centre requires one drift phase origin")
        origin_time = _finite(origins[0].get("t_us"), "bunch centre phase-origin time")
        slow_turns = [
            event for event in events
            if event.get("kind") == "slow_turn" and event.get("ion") == 1
            and float(event["t_us"]) > origin_time
        ]
        target_k = _finite(trial.get("target_drift_period_ratio"), "target K")
        target_samples = [
            event for event in events
            if event.get("kind") == "target_k_phase_sample" and event.get("ion") == 1
            and float(event["t_us"]) > origin_time
            and float(event["k"]) == target_k
        ]
        if not slow_turns or len(target_samples) != 1:
            raise ModelContractError(
                "bunch centre requires a slow turn and one exact target-K phase sample"
            )
        residuals.update({
            "Stripe_slow_turn_y_minus_L_mm": (
                _finite(slow_turns[0].get("y_mm"), "bunch centre slow-turn y")
                - _finite(trial.get("target_slow_turn_y_mm"), "target slow-turn y")
            ),
            "Stripe_target_phase_y_minus_origin_mm": (
                _finite(target_samples[0].get("y_mm"), "bunch centre target-phase y")
                - _finite(
                    trial.get("target_positive_mirror_turn_y_mm"),
                    "target phase-origin y",
                )
            ),
        })
    except ModelContractError as error:
        return {"status": "incomplete", "reason": str(error)}
    return {
        "status": "observed",
        "particle_id": 1,
        "residuals": residuals,
        **energy_observation,
        "physical_acceptance_residuals": {
            **({CONVERGING_PRISM_ENERGY_RESIDUAL: residuals[CONVERGING_PRISM_ENERGY_RESIDUAL]} if energy_observation else {}),
            "P1_P2_positive_mirror_turn_y_mm": residuals[
                "P1_P2_positive_mirror_turn_y_mm"
            ],
            "P1_P2_P2_shield_low_field_angle_degrees": math.degrees(
                math.atan(actual_ratio) - math.atan(target_ratio)
            ),
            "Stripe_slow_turn_y_minus_L_mm": residuals[
                "Stripe_slow_turn_y_minus_L_mm"
            ],
            "Stripe_target_phase_y_minus_origin_mm": residuals[
                "Stripe_target_phase_y_minus_origin_mm"
            ],
        },
    }


def _first_slow_turn_signature(
    events: list[dict[str, Any]], slow: dict[str, Any],
) -> dict[str, Any]:
    """Locate a measured local zero within its observed fast half-cycle."""
    time = _finite(slow.get("t_us"), "first slow-turn time")
    turns = [event for event in events if event.get("ion") == slow.get("ion")
             and event.get("kind") == "fast_turn"]
    before = [event for event in turns if _finite(event.get("t_us"), "fast-turn time") < time]
    after = [event for event in turns if _finite(event.get("t_us"), "fast-turn time") > time]
    if not before or not after:
        return {"status": "unknown", "reason": "first slow turn lacks adjacent fast-turn states"}
    left, right = before[-1], after[0]
    numbers = [_finite(event.get("n"), "fast-turn number") for event in (left, right)]
    central = [event for event in events if event.get("ion") == slow.get("ion")
               and event.get("kind") == "central_plane_directional"
               and left["t_us"] < _finite(event.get("t_us"), "central-plane time") < right["t_us"]]
    if numbers[1] != numbers[0] + 1 or len(central) != 1:
        return {"status": "unknown", "reason": "first slow-turn half-cycle is not uniquely observed"}
    direction = _finite(central[0].get("direction_z"), "central-plane direction")
    velocities = [_finite(event.get("vy_mm_us"), "adjacent fast-turn vy") for event in (left, right)]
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


def _bunch_center_stripe_stage_validation(
    events: list[dict[str, Any]], trial: dict[str, Any], *, clean_action, source_state: ProjectPhaseSpaceState | None = None,
) -> dict[str, Any]:
    """Measure completed origin/slow-turn/target-K events before downstream loss."""
    if source_state is None and _model._bunch_center_source_state(trial) is None:
        return {"status": "not_available__legacy_source_receipt"}
    try:
        centre = [event for event in events if event.get("ion") == 1]
        target_k = _finite(trial.get("target_drift_period_ratio"), "target K")
        targets = [event for event in centre if event.get("kind") == "target_k_phase_sample"]
        if len(targets) != 1 or _finite(targets[0].get("k"), "stage target K") != target_k:
            raise ModelContractError("S stage requires one exact target-K sample")
        target = targets[0]
        target_time = _finite(target.get("t_us"), "stage target time")
        cutoff = events.index(target)
        prefix = events[:cutoff + 1]
        before = [event for event in centre
                  if _finite(event.get("t_us"), "stage event time") <= target_time]
        forbidden = {"terminal", "splat", "nonmirror_reversal", "post_return_mirror_turn",
                     "return_origin_mirror_turn", "return_p2_entry", "return_p2_pass",
                     "return_positive_mirror_turn", "return_p1_entry", "return_p1_pass",
                     "detector"}
        if any(event.get("kind") in forbidden for event in before):
            raise ModelContractError("S stage terminated or entered an invalid branch before target-K")
        origins = [event for event in centre if event.get("kind") == "drift_phase_origin"]
        if len(origins) != 1:
            raise ModelContractError("S stage requires one phase origin")
        origin=origins[0]
        slow_turns = [event for event in before if event.get("kind") == "slow_turn"
                      and _finite(event.get("t_us"), "stage slow-turn time")
                      > _finite(origin.get("t_us"), "stage origin time")]
        first_slow = ([event for event in before if event.get("kind") == "slow_turn" and event.get("n") == 1]
                      if source_state is None else slow_turns[:1])
        if len(first_slow) != 1:
            raise ModelContractError("S stage requires one first post-origin slow turn")
        slow=first_slow[0]
        if not slow_turns or slow_turns[0] is not slow:
            raise ModelContractError("S stage first slow-turn identity is inconsistent")
        if not (_finite(origin.get("t_us"), "stage origin time")
                < _finite(slow.get("t_us"), "stage slow-turn time") < target_time
                and events.index(origin) < events.index(slow) < cutoff):
            raise ModelContractError("S stage origin/first slow turn/target-K are out of order")
        measured = _bunch_center_workpoint_validation(prefix, trial,source_state=source_state, clean_action=clean_action)
        return dict(measured, stage_only=True, full_workpoint_qualified=False,
                    first_slow_turn_signature=_first_slow_turn_signature(prefix, slow))
    except ModelContractError as error:
        return {"status": "incomplete", "particle_id": 1, "reason": str(error),
                "stage_only": True, "full_workpoint_qualified": False}


_STATIC_RETURN_KINDS = (
    "drift_phase_return",
    "return_p2_entry",
    "return_p2_pass",
    "return_positive_mirror_turn",
    "detector",
)


def _termination_diagnostic(events: list[dict[str, Any]]) -> dict[str, Any]:
    """Separate physical electrode contact from project-requested SIMION stops."""
    splats = [event for event in events if event["kind"] == "splat"]
    terminals = [event for event in events if event["kind"] == "terminal"]
    if len(splats) != 1 or len(terminals) != 1:
        return {
            "status": "ambiguous",
            "physical_collision": None,
            "splat_count": len(splats),
            "terminal_count": len(terminals),
        }
    code = int(splats[0]["code"])
    kinds = {
        -1: "physical_electrode_collision",
        1: "programmatic_detector_completion",
        2: "programmatic_timeout",
        4: "programmatic_topology_rejection",
        5: "programmatic_diagnostic_stop",
    }
    kind = kinds.get(code, "unclassified_solver_termination")
    diagnostic: dict[str, Any] = {
        "status": "observed",
        "kind": kind,
        "code": code,
        "physical_collision": code == -1,
        "event": splats[0],
    }
    if code == 4:
        diagnostic["explicit_semantics"] = (
            splats[0].get("termination_kind") == kind
            and splats[0].get("physical_collision") == 0
        )
        diagnostic["reason"] = splats[0].get("reason")
    return diagnostic


def _static_return_diagnostic(
    events: list[dict[str, Any]], target_k: float,
) -> dict[str, Any]:
    """Validate the unique P2-to-positive-mirror static return event chain."""
    selected = {kind: [event for event in events if event["kind"] == kind]
                for kind in _STATIC_RETURN_KINDS}
    errors: list[str] = []
    if any(event["kind"] == "prism_voltage_switch" for event in events):
        errors.append("prism_voltage_switch_forbidden")
    if any(event["kind"] in {"return_p1_entry", "return_p1_pass"} for event in events):
        errors.append("return_p1_forbidden__p1_is_injection_only")
    if any(event["kind"] == "nonmirror_reversal" for event in events):
        errors.append("nonmirror_vz_reversal_observed")
    for kind, matches in selected.items():
        if len(matches) != 1:
            errors.append(f"{kind}_count_must_equal_one")
    if all(len(selected[kind]) == 1 for kind in _STATIC_RETURN_KINDS):
        times = [float(selected[kind][0]["t_us"]) for kind in _STATIC_RETURN_KINDS]
        if any(later <= earlier for earlier, later in zip(times, times[1:])):
            errors.append("static_return_events_out_of_order")
        if float(selected["return_p2_entry"][0].get("vz_mm_us", 0.0)) <= 0.0:
            errors.append("return_p2_entry_must_travel_positive_z")
        if float(selected["return_p2_pass"][0].get("vz_mm_us", 0.0)) <= 0.0:
            errors.append("return_p2_pass_must_travel_positive_z")
        positive_turn = selected["return_positive_mirror_turn"][0]
        if (float(positive_turn.get("z_mm", 0.0)) <= 0.0
                or abs(float(positive_turn.get("vz_mm_us", math.inf))) > 1.0e-12):
            errors.append("return_positive_mirror_turn_must_be_positive_z_vz_zero")
        detector = selected["detector"][0]
        if int(detector.get("direction_z", 0)) != -1:
            errors.append("static_detector_hit_must_travel_negative_z")
        if float(detector.get("z_mm", 0.0)) <= 0.0:
            errors.append("static_detector_hit_must_be_in_positive_z_half_space")
    safe_exits = [event for event in events if event["kind"] == "accelerator_safe_exit"]
    inferred_reentry = False
    if len(safe_exits) == 1:
        safe_exit = safe_exits[0]
        accelerator_instance = int(safe_exit["from_instance"])
        inferred_reentry = any(
            event["kind"] == "instance_transition"
            and float(event["t_us"]) > float(safe_exit["t_us"])
            and int(event["instance"]) == accelerator_instance
            for event in events
        )
    if any(event["kind"] == "accelerator_reentry" for event in events) or inferred_reentry:
        errors.append("accelerator_reentry_after_safe_exit_forbidden")
    if any(event["kind"] == "post_return_mirror_turn" for event in events):
        errors.append("legacy_post_return_mirror_turn_forbidden")
    terminals = [event for event in events if event["kind"] == "terminal"]
    splats = [event for event in events if event["kind"] == "splat"]
    if len(terminals) != 1 or int(terminals[0].get("splat", 0)) != 1:
        errors.append("detector_terminal_must_be_unique_splat_one")
    if len(splats) != 1 or int(splats[0].get("code", 0)) != 1:
        errors.append("detector_splat_must_be_unique_code_one")
    event_contract_ok = not errors
    detector_observed = len(selected["detector"]) == 1
    result: dict[str, Any] = {
        "status": "detector_hit" if event_contract_ok else (
            "invalid_static_return" if detector_observed else "detector_not_observed"
        ),
        "event_contract_ok": event_contract_ok,
        "required_event_order": list(_STATIC_RETURN_KINDS),
        "event_counts": {kind: len(matches) for kind, matches in selected.items()},
        "errors": errors,
        "termination": _termination_diagnostic(events),
    }
    if detector_observed:
        result["first_detector_event"] = selected["detector"][0]
    if len(selected["drift_phase_return"]) == 1:
        phase_return = selected["drift_phase_return"][0]
        result["fractional_k"] = phase_return.get("k", phase_return.get("fractional_k"))
        result["fractional_k_minus_target"] = (
            float(result["fractional_k"]) - target_k
            if result["fractional_k"] is not None else None
        )
    return result


def _project_selected_center_observation(result: dict[str, Any], trial: dict[str, Any],
                                         events: list[dict[str, Any]]) -> None:
    """Expose existing center residuals only for a declared frozen diagnostic center."""
    selection = trial.get("source_selection") or {}
    center = trial.get("source_center_state") or {}
    if (trial.get("source_cohort_role") != "controlled_diagnostic"
            or selection.get("role") != "contiguous_frozen_source_diagnostic_selection"
            or trial.get("source_expected_particle_ids") != [1]
            or center.get("particle_id") != 1):
        return
    validation = result["center_particle_workpoint_validation"]
    static_return = _static_return_diagnostic(
        events, _finite(trial.get("target_drift_period_ratio"), "target K")
    )
    result["static_return_diagnostic"] = static_return
    result["extraction_diagnostic"] = static_return
    result["termination_diagnostic"] = _termination_diagnostic(events)
    result["qualification"] = "candidate_frozen_center_diagnostic__not_formal"
    if validation.get("status") == "observed":
        result["residuals"] = dict(validation["residuals"])
    if (validation.get("status") == "observed"
            and result["cohort_analysis"]["event_integrity_passed"]
            and static_return["event_contract_ok"]):
        result["status"] = "full_drift_observed"
        result["return_topology"] = "exact_target_k_phase_return"
        result["fractional_k"] = static_return.get("fractional_k")
    else:
        result["status"] = "selected_center_observation_incomplete"



def accelerator_safe_exit_measurement(events: list[dict[str, Any]], trial: dict[str, Any], *, evidence: dict[str, Any]) -> dict[str, Any]:
    """Classify the measured signed exit state using already admitted evidence."""
    exits = [event for event in events if event["kind"] == "accelerator_safe_exit"]
    base = evidence
    if not exits:
        return {**base, "status": "not_observed", "state": None}
    errors: list[str] = []
    if len(exits) != 1:
        errors.append("accelerator_safe_exit_count_must_equal_one")
    event = exits[0]
    try:
        ion = int(event.get("ion"))
        time_us = _finite(event.get("t_us"), "accelerator safe-exit time")
        source_time_us = _finite(
            trial.get("source_time_of_birth_us"), "source time of birth"
        )
        from_instance = int(event.get("from_instance"))
        to_instance = int(event.get("to_instance"))
        position = _vector(
            [event.get(key) for key in ("x_mm", "y_mm", "z_mm")], 3,
            "accelerator safe-exit position",
        )
        velocity = _vector(
            [event.get(key) for key in ("vx_mm_us", "vy_mm_us", "vz_mm_us")], 3,
            "accelerator safe-exit velocity",
        )
        mass = _finite(trial.get("particle_mass_th"), "particle mass")
        charge = trial.get("charge_state")
        accelerator_instance = int(trial.get("accelerator_instance", 3))
        if accelerator_instance != 3:
            errors.append("accelerator_instance_is_invalid")
        if ion != 1:
            errors.append("accelerator_safe_exit_must_belong_to_ion_one")
        if time_us < 0.0:
            errors.append("accelerator_safe_exit_time_must_be_nonnegative")
        if time_us < source_time_us:
            errors.append("accelerator_safe_exit_cannot_precede_source_release")
        if from_instance != accelerator_instance or to_instance == accelerator_instance:
            errors.append("accelerator_safe_exit_instance_transition_is_invalid")
        if velocity[2] >= 0.0:
            errors.append("accelerator_safe_exit_must_travel_toward_negative_project_z")
        if mass <= 0.0 or not isinstance(charge, int) or isinstance(charge, bool) or charge == 0:
            errors.append("accelerator_safe_exit_species_is_invalid")
    except (ModelContractError, TypeError, ValueError) as error:
        errors.append(str(error))
        position = velocity = []
        time_us = 0.0
        mass = 0.0
        charge = 0
        from_instance = to_instance = 0
    exit_index = next(
        (index for index, candidate in enumerate(events) if candidate is event), -1
    )
    p1_entries = [
        (index, candidate) for index, candidate in enumerate(events)
        if candidate["kind"] == "prism_entry" and candidate.get("n") == 1
    ]
    p1_passes = [
        (index, candidate) for index, candidate in enumerate(events)
        if candidate["kind"] == "prism_pass" and candidate.get("n") == 1
    ]
    if len(p1_entries) > 1:
        errors.append("first_prism_entry_count_exceeds_one")
    elif p1_entries:
        try:
            p1_index, p1_entry = p1_entries[0]
            if (
                p1_index <= exit_index
                or _finite(p1_entry.get("t_us"), "P1 entry time") <= time_us
            ):
                errors.append("accelerator_safe_exit_does_not_precede_P1")
        except ModelContractError as error:
            errors.append(str(error))
    elif len(p1_passes) > 1:
        errors.append("first_prism_pass_count_exceeds_one")
    elif p1_passes:
        try:
            p1_index, p1_pass = p1_passes[0]
            if (
                p1_index <= exit_index
                or _finite(p1_pass.get("t_us"), "P1 pass time") <= time_us
            ):
                errors.append("accelerator_safe_exit_does_not_precede_P1_pass")
        except ModelContractError as error:
            errors.append(str(error))
    signed_bias = None
    reference = trial.get("source_transverse_reference")
    exit_contract = trial.get("accelerator_exit_energy_contract")
    if isinstance(reference, dict) and isinstance(exit_contract, dict):
        try:
            tolerance = _finite(
                exit_contract.get("maximum_exit_transverse_velocity_bias_mm_per_us"),
                "accelerator exit transverse-velocity bias tolerance",
            )
            delta_x = position[0] - _finite(reference.get("center_x_mm"), "source center x")
            delta_vx = velocity[0] - _finite(
                reference.get("center_vx_mm_per_us"), "source center vx",
            )
            passed = abs(delta_vx) <= tolerance
            signed_bias = {
                "comparison": "source_to_accelerator_safe_exit",
                "center_delta_x_mm": delta_x,
                "center_delta_vx_mm_per_us": delta_vx,
                "maximum_absolute_velocity_bias_mm_per_us": tolerance,
                "passed": passed,
            }
            if not passed:
                errors.append("accelerator_safe_exit_transverse_velocity_bias_exceeds_provider_tolerance")
        except (ModelContractError, IndexError) as error:
            errors.append(str(error))
    if errors:
        return {
            **base, "status": "invalid", "state": None, "errors": errors,
            "signed_transverse_bias": signed_bias,
        }
    return {
        **base,
        "status": "observed",
        "state": {
            "ion": 1,
            "time_us": time_us,
            "position_mm": position,
            "velocity_mm_per_us": velocity,
            "particle_mass_th": mass,
            "charge_state": charge,
            "kinetic_energy_ev": kinetic_energy_ev(
                mass, *(value * 1000.0 for value in velocity)
            ),
            "from_instance": from_instance,
            "to_instance": to_instance,
        },
        "signed_transverse_bias": signed_bias,
        "p1_ordering": (
            "verified_safe_exit_before_P1_entry"
            if p1_entries
            else (
                "before_P1_pass_only__P1_entry_not_observed"
                if p1_passes else "P1_entry_and_pass_not_observed"
            )
        ),
    }
