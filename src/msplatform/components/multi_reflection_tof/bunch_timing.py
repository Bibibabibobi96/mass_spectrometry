"""MR complete-cohort global accelerator timing; no file IO or execution."""
from __future__ import annotations
import hashlib
import json
import math
from typing import Any, Iterable, Mapping, Sequence
from msplatform.contracts.machine_contracts import CandidateContractError
from msplatform.contracts import source_phase_space
_CLOCK_BASIS = "ion_time_of_flight_us_from_common_tob_zero_release"

def _canonical_sha256(value: Mapping[str, Any]) -> str:
    payload = json.dumps(dict(value), sort_keys=True, separators=(",", ":"), allow_nan=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()

def solver_problem_identity_from_trial_receipt(
    trial_receipt: Mapping[str, Any],
) -> dict[str, Any]:
    """Bind the field, geometry, voltages and numerics shared by pilot/final runs."""
    required = (
        "selected_axial_energy_per_charge_v", "mirror_voltages_v",
        "stripe_biases_v", "prism_voltages_v", "accelerator_endpoint_voltages_v",
        "accelerator_ring_voltages_v", "trajectory_profile", "inputs",
        "target_drift_period_ratio", "target_half_oscillation_count",
    )
    missing = [name for name in required if name not in trial_receipt]
    if missing:
        raise CandidateContractError(
            "pilot trial receipt lacks solver identity: " + ", ".join(missing)
        )
    inputs = trial_receipt.get("inputs")
    if not isinstance(inputs, dict):
        raise CandidateContractError("pilot trial receipt inputs are invalid")
    stable_inputs = {
        key: value for key, value in inputs.items()
        if key != "accelerator_pulse_schedule_sha256"
    }
    flight_scope = trial_receipt.get("flight_scope")
    if flight_scope is None:
        raise CandidateContractError(
            "pilot trial receipt does not identify the complete 3-D flight scope"
        )
    if flight_scope != "complete_three_dimensional_static_return":
        raise CandidateContractError("pilot trial receipt has a forbidden flight scope")
    projection = {
        "schema_version": 1,
        "role": "mrtof_bunch_solver_problem_identity",
        **{name: trial_receipt[name] for name in required if name != "inputs"},
        "inputs": stable_inputs,
        "flight_scope": flight_scope,
    }
    return {**projection, "canonical_sha256": _canonical_sha256(projection)}

def derive_bunch_pulse_schedule(
    *,
    events: Iterable[Mapping[str, Any]],
    expected_particle_ids: Sequence[int],
    guard_us: float,
    pilot_maximum_step_us: float,
    source_cohort_identity: Mapping[str, Any],
    solver_problem_identity: Mapping[str, Any],
    pulse_off_time_us: float | None = None,
    accelerator_instance: int = 3,
) -> dict[str, Any]:
    """Derive one global off time from every particle's unique safe exit."""
    expected = list(expected_particle_ids)
    if expected != list(range(1, len(expected) + 1)):
        raise CandidateContractError("expected bunch IDs must be contiguous and one-based")
    guard = source_phase_space.finite_source_value(guard_us, "accelerator pulse guard")
    maximum_step = source_phase_space.finite_source_value(pilot_maximum_step_us, "pilot maximum step")
    if type(accelerator_instance) is not int or accelerator_instance != 3:
        raise CandidateContractError("accelerator instance must be 3")
    if maximum_step <= 0 or guard < maximum_step:
        raise CandidateContractError("accelerator pulse guard must cover at least one pilot maximum step")
    if not source_cohort_identity or not solver_problem_identity:
        raise CandidateContractError("source and solver identities are required")

    materialized = [dict(event) for event in events]
    exits = [event for event in materialized if event.get("kind") == "accelerator_safe_exit"]
    unknown = sorted({int(event.get("ion", -1)) for event in exits} - set(expected))
    if unknown:
        raise CandidateContractError(f"safe-exit events contain unknown particles: {unknown}")
    selected: list[dict[str, Any]] = []
    for particle_id in expected:
        matches = [event for event in exits if int(event.get("ion", -1)) == particle_id]
        if len(matches) != 1:
            raise CandidateContractError(
                f"particle {particle_id} must have exactly one accelerator safe exit"
            )
        event = matches[0]
        time_us = source_phase_space.finite_source_value(event.get("t_us"), "safe-exit time")
        if (
            int(event.get("from_instance", -1)) != accelerator_instance
            or int(event.get("to_instance", accelerator_instance)) == accelerator_instance
            or source_phase_space.finite_source_value(event.get("vz_mm_us"), "safe-exit axial velocity") >= 0
        ):
            raise CandidateContractError(f"particle {particle_id} has a non-injection safe exit")
        exit_index = next(
            index for index, item in enumerate(materialized) if item is event
        )
        if any(
            item.get("kind") in {"terminal", "splat"}
            and int(item.get("ion", -1)) == particle_id
            for item in materialized[:exit_index]
        ):
            raise CandidateContractError(f"particle {particle_id} terminated before its safe exit")
        selected.append({
            "particle_id": particle_id,
            "time_us": time_us,
            "from_instance": accelerator_instance,
            "to_instance": int(event["to_instance"]),
        })
    last = max(selected, key=lambda item: (item["time_us"], item["particle_id"]))
    minimum_pulse_off_time_us = last["time_us"] + guard
    if pulse_off_time_us is None:
        selected_pulse_off_time_us = minimum_pulse_off_time_us
        pulse_off_authority = "cohort_last_safe_exit_plus_guard"
    else:
        selected_pulse_off_time_us = source_phase_space.finite_source_value(
            pulse_off_time_us, "common accelerator pulse-off time"
        )
        if selected_pulse_off_time_us < minimum_pulse_off_time_us:
            raise CandidateContractError(
                "common accelerator pulse-off time precedes the cohort safe-exit envelope"
            )
        pulse_off_authority = "caller_common_envelope_verified_against_this_cohort"
    return {
        "schema_version": 2,
        "role": "mrtof_accelerator_global_pulse_schedule",
        "status": "frozen",
        "qualification": "complete_bunch_safe_exit_schedule__numerical_convergence_pending",
        "mode": "fixed_global_time",
        "time_basis": _CLOCK_BASIS,
        "source_cohort": dict(source_cohort_identity),
        "solver_problem_identity": dict(solver_problem_identity),
        "safe_exit_definition": {
            "from_instance": accelerator_instance,
            "to_instance_rule": f"not_{accelerator_instance}",
            "required_project_z_direction": "negative",
            "event_count": len(selected),
            "first_safe_exit_time_us": min(item["time_us"] for item in selected),
            "last_safe_exit_time_us": last["time_us"],
            "last_safe_exit_particle_id": last["particle_id"],
        },
        "guard": {
            "value_us": guard,
            "minimum_basis": "at_least_one_frozen_pilot_maximum_step",
            "pilot_maximum_step_us": maximum_step,
        },
        "pulse_off_time_us": selected_pulse_off_time_us,
        "pulse_off_authority": pulse_off_authority,
        "minimum_pulse_off_time_us": minimum_pulse_off_time_us,
        "additional_common_envelope_margin_us": (
            selected_pulse_off_time_us - minimum_pulse_off_time_us
        ),
        "after_state": {
            "accelerator_electrode_ids": list(range(1, 10)),
            "voltage_v": 0.0,
        },
    }

def validate_fixed_global_pulse_events(
    *,
    events: Iterable[Mapping[str, Any]],
    expected_particle_ids: Sequence[int],
    pulse_off_time_us: float,
    time_tolerance_us: float,
    accelerator_instance: int = 3,
) -> dict[str, Any]:
    """Require a common pulse outside the trial-declared accelerator instance."""
    if type(accelerator_instance) is not int or accelerator_instance != 3:
        raise CandidateContractError("accelerator instance must be 3")
    expected = list(expected_particle_ids)
    if expected != list(range(1, len(expected) + 1)):
        raise CandidateContractError("expected bunch IDs must be contiguous and one-based")
    scheduled = source_phase_space.finite_source_value(pulse_off_time_us, "scheduled accelerator pulse time")
    tolerance = source_phase_space.finite_source_value(time_tolerance_us, "accelerator pulse time tolerance")
    if scheduled <= 0 or tolerance < 0:
        raise CandidateContractError("pulse time must be positive and tolerance nonnegative")
    selected = [
        dict(event) for event in events
        if event.get("kind") == "accelerator_global_pulse_applied"
    ]
    unknown = sorted({int(event.get("ion", -1)) for event in selected} - set(expected))
    if unknown:
        raise CandidateContractError(f"global pulse events contain unknown particles: {unknown}")
    actual_times: list[float] = []
    for particle_id in expected:
        matches = [event for event in selected if int(event.get("ion", -1)) == particle_id]
        if len(matches) != 1:
            raise CandidateContractError(
                f"particle {particle_id} must have exactly one fixed global pulse event"
            )
        event = matches[0]
        actual = source_phase_space.finite_source_value(event.get("t_us"), "actual accelerator pulse time")
        declared = source_phase_space.finite_source_value(event.get("scheduled_t_us"), "event scheduled pulse time")
        if event.get("trigger") != "fixed_global_time":
            raise CandidateContractError(f"particle {particle_id} has the wrong pulse trigger")
        if abs(declared - scheduled) > tolerance or abs(actual - scheduled) > tolerance:
            raise CandidateContractError(f"particle {particle_id} missed the common pulse boundary")
        instance = event.get("instance")
        if (type(instance) not in (int, float) or not math.isfinite(instance)
                or instance < 1 or int(instance) != instance):
            raise CandidateContractError(f"particle {particle_id} lacks a valid pulse-off instance")
        if instance == accelerator_instance:
            raise CandidateContractError(f"particle {particle_id} remained in the accelerator at pulse-off")
        actual_times.append(actual)
    return {
        "status": "pass",
        "particle_count": len(expected),
        "event_count": len(selected),
        "scheduled_pulse_off_time_us": scheduled,
        "maximum_absolute_time_error_us": max(
            (abs(value - scheduled) for value in actual_times), default=0.0,
        ),
        "all_particles_outside_accelerator": True,
    }
