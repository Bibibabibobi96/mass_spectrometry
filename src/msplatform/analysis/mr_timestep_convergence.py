"""Pure event and three-level MR timestep comparison."""
from __future__ import annotations
import hashlib
import json
import math
from typing import Any
from msplatform.contracts.machine_contracts import CandidateContractError
from msplatform.analysis.mr_observations import parse_events

_EVENTS = ("drift_phase_return", "return_positive_mirror_turn", "detector")
_STATE_FIELDS = ("t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
_IDENTITY_TRIAL_FIELDS = (
    "flight_scope", "selected_axial_energy_per_charge_v",
    "source_slow_kinetic_energy_per_charge_v", "source_position_project_mm",
    "source_direction_project", "source_particle_count", "source_time_of_birth_us",
    "source_clock_basis", "source_expected_particle_ids", "source_selection",
    "particle_mass_th", "charge_state", "mirror_voltages_v", "stripe_biases_v",
    "prism_voltages_v", "accelerator_endpoint_voltages_v", "accelerator_ring_voltages_v",
    "analyzer_electrode_voltages_v", "detector_box_mm", "drift_phase_contract",
    "detector_return_policy_authority", "target_drift_period_ratio",
    "target_half_oscillation_count", "runtime_fast_adjust_enable",
    "accelerator_instance", "accelerator_pulse",
)

def _canonical_sha256(value: Any) -> str:
    payload = json.dumps(value, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()

def _finite(value: Any, label: str) -> float:
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise CandidateContractError(f"{label} must be finite") from error
    if not math.isfinite(number):
        raise CandidateContractError(f"{label} must be finite")
    return number

def _one_event(events: list[dict[str, Any]], kind: str) -> dict[str, Any]:
    selected = [event for event in events if event["kind"] == kind and int(event["ion"]) == 1]
    if len(selected) != 1:
        raise CandidateContractError(f"single-centre log requires exactly one ion-1 {kind} event")
    return selected[0]


def _event_state(event: dict[str, Any], label: str) -> dict[str, float]:
    return {field: _finite(event.get(field), f"{label} {field}") for field in _STATE_FIELDS}

def make_level(record: dict[str, Any]) -> dict[str, Any]:
    trial, config = record["trial"], record["config"]
    profile = trial.get("trajectory_profile")
    if not isinstance(profile, dict):
        raise CandidateContractError("trial materialization lacks its trajectory profile")
    maximum_step_us = _finite(profile.get("maximum_step_us"), "maximum trajectory step")
    if maximum_step_us <= 0:
        raise CandidateContractError("maximum trajectory step must be positive")
    events = parse_events(record["log_text"])
    phase = _one_event(events, "drift_phase_return")
    positive_turn = _one_event(events, "return_positive_mirror_turn")
    detector = _one_event(events, "detector")
    terminal = _one_event(events, "terminal")
    if not (
        _finite(phase.get("t_us"), "phase time")
        < _finite(positive_turn.get("t_us"), "positive-turn time")
        < _finite(detector.get("t_us"), "detector time")
    ):
        raise CandidateContractError("natural-return event order is invalid")
    detector_state = _event_state(terminal, "detector terminal")
    detector_time = _finite(detector.get("t_us"), "detector t_us")
    if abs(detector_state["t_us"] - detector_time) > maximum_step_us:
        raise CandidateContractError("detector and terminal times differ by more than one step")
    for coordinate, velocity in (("x_mm", "vx_mm_us"), ("y_mm", "vy_mm_us"),
                                 ("z_mm", "vz_mm_us")):
        displacement_bound = abs(detector_state[velocity]) * maximum_step_us + 1e-9
        if abs(detector_state[coordinate] - _finite(
            detector.get(coordinate), f"detector {coordinate}",
        )) > displacement_bound:
            raise CandidateContractError("detector and terminal positions exceed one-step motion")
    if int(terminal.get("splat", 0)) != 1 or detector_state["vz_mm_us"] >= 0:
        raise CandidateContractError("detector terminal is not the required z-negative programmatic hit")
    trial_identity = {name: trial.get(name) for name in _IDENTITY_TRIAL_FIELDS}
    parameters = config.get("parameters")
    if not isinstance(parameters, dict) or parameters.get("flight_scope") != trial["flight_scope"]:
        raise CandidateContractError("run config and trial flight scope differ")
    return {
        "run_id": record["run_id"],
        "run_dir": record["run_dir"],
        "maximum_step_us": maximum_step_us,
        "trajectory_profile": profile,
        "identity": {"inputs": record["input_identity"], "trial": trial_identity},
        "events": {
            "drift_phase_return": _event_state(phase, "drift phase return"),
            "return_positive_mirror_turn": _event_state(positive_turn, "return positive mirror turn"),
            "detector": detector_state,
        },
        "event_provenance": {"detector_velocity_source": "terminal_matched_to_detector"},
        "evidence": {
            "manifest_sha256": record["manifest_sha256"],
            "summary_sha256": record["summary_sha256"],
            "native_log_sha256": record["native_log_sha256"],
            "trial_receipt_sha256": record["trial_receipt_sha256"],
            "observation_sha256": record["observation_sha256"],
        },
    }

def _event_difference(coarser: dict[str, float], finer: dict[str, float]) -> dict[str, Any]:
    signed = {field: finer[field] - coarser[field] for field in _STATE_FIELDS}
    return {"finer_minus_coarser": signed, "absolute_difference": {
        field: abs(value) for field, value in signed.items()
    }}


def analyze_levels(levels: list[dict[str, Any]]) -> dict[str, Any]:
    if len(levels) != 3:
        raise CandidateContractError("trajectory-step convergence requires exactly three runs")
    if len({item["run_id"] for item in levels}) != 3:
        raise CandidateContractError("trajectory-step convergence requires three distinct runs")
    reference_identity = levels[0]["identity"]
    if any(item["identity"] != reference_identity for item in levels[1:]):
        raise CandidateContractError(
            "geometry, PA, voltage, source, program, pulse, or topology identity differs across runs"
        )
    levels.sort(key=lambda item: item["maximum_step_us"], reverse=True)
    steps = [item["maximum_step_us"] for item in levels]
    if not steps[0] > steps[1] > steps[2]:
        raise CandidateContractError("trajectory-step levels must be distinct and strictly refining")
    adjacent = []
    for coarser, finer in zip(levels, levels[1:]):
        adjacent.append({
            "coarser_run_id": coarser["run_id"], "finer_run_id": finer["run_id"],
            "coarser_maximum_step_us": coarser["maximum_step_us"],
            "finer_maximum_step_us": finer["maximum_step_us"],
            "refinement_ratio": coarser["maximum_step_us"] / finer["maximum_step_us"],
            "events": {
                name: _event_difference(coarser["events"][name], finer["events"][name])
                for name in _EVENTS
            },
        })
    identity = {
        **reference_identity,
        "canonical_sha256": _canonical_sha256(reference_identity),
    }
    return {
        "schema_version": 1,
        "role": "mrtof_single_center_trajectory_timestep_convergence",
        "status": "recorded_diagnostic",
        "qualification": "three_level_measured_timestep_convergence__acceptance_threshold_not_defined",
        "acceptance_threshold": None,
        "identity": identity,
        "levels": [{key: value for key, value in level.items() if key != "identity"} for level in levels],
        "adjacent_differences": adjacent,
        "interpretation": (
            "Signed and absolute adjacent-level changes are reported without a pass/fail decision. "
            "This is recorded numerical diagnostic evidence; no workpoint or performance qualification is established."
        ),
    }
