"""Component-level P1/P2-to-Stripe phase-space hand-off for joint solves.

The source-to-analyser trajectory is evaluated by the finite three-dimensional
solver.  This module deliberately does not approximate either triangular
prism.  In the manufactured topology the ordered injection path is P1,
negative-mirror pre-reflection, P2, a low-field reference crossing inside the
P2 grounded shield, and the first post-P2 positive-mirror turn.  The two prism
voltages match the signed direction at the reference section and the turn's
slow coordinate.  The turn's fast coordinate is an observed diagnostic.
"""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Sequence

from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.contracts.source_phase_space import (
    ProjectPhaseSpaceState as _ProjectPhaseSpaceState,
    finite_source_value as _finite,
)
from msplatform.components.multi_reflection_tof.dual_stripe_l0 import (
    CONVERGING_PRISM_ENERGY_RESIDUAL,
)


def prism_handoff_event_prefix(events: list[dict[str, Any]], *, clean_phase: bool = False) -> list[dict[str, Any]]:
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

def prism_station_bounds(contract: dict[str, Any], prism: str) -> tuple[float, float, float, float]:
    """Return the clearance envelope (y min/max, z min/max) at a named prism."""
    electrode_id = contract["prism_transport"][prism]["electrode_id"]
    geometry = contract["prisms"]
    electrode, = (row for row in geometry["electrodes"] if row["id"] == electrode_id)
    shield, = (row for row in geometry["ground_shields"] if row["station"] == electrode["station"])
    y, z = zip(*((_finite(y, "prism clearance y"), _finite(z, "prism clearance z"))
                 for y, z in shield["prism_clearance_polygon_yz_mm"]), strict=True)
    bounds = min(y), max(y), min(z), max(z)
    if not bounds[0] < bounds[1] or not bounds[2] < bounds[3]:
        raise ModelContractError("prism clearance envelope must have positive y and z extent")
    return bounds


def second_prism_reference_geometry(contract: dict[str, Any]) -> tuple[dict[str, Any], tuple[float, float], tuple[float, float]]:
    """Return the P2 shield, cross-slot axial bounds and downstream reference interval.

    The interval belongs to the current geometry. It does not qualify finite
    field flatness or represent a turning point.
    """
    try:
        electrode_id = int(contract["prism_transport"]["second_prism"]["electrode_id"])
        geometry = contract["prisms"]
        electrode, = (row for row in geometry["electrodes"] if isinstance(row, dict) and row.get("id") == electrode_id)
        shield, = (row for row in geometry["ground_shields"] if isinstance(row, dict)
                   and row.get("station") == electrode["station"])
        z_min, z_max = (_finite(value, "P2 cross-aperture z") for value in shield["cross_aperture"]["z_mm"])
        clearance_z = max(_finite(point[1], "P2 clearance z") for point in shield["prism_clearance_polygon_yz_mm"])
    except (KeyError, TypeError, ValueError, IndexError) as error:
        raise ModelContractError("P2 low-field reference needs one grounded shield with finite cross-aperture bounds") from error
    if not z_min < clearance_z < z_max:
        raise ModelContractError("P2 shield geometry has no positive-z low-field reference section")
    return shield, (z_min, z_max), (clearance_z, z_max)


def audit_two_prism_voltage_definition(contract: dict[str, Any]) -> dict[str, Any]:
    """Classify whether the two pre-Stripe prism voltages are structurally defined.

    In the project-symmetric ``y-z`` transport, the two voltages are two
    physical unknowns.  The compatible Mirror--Stripe solution supplies the
    first positive-mirror turn position and the upstream low-field signed
    ``v_y/v_z`` ratio.
    The negative-mirror turn between P1 and P2 is a required topology event,
    not a voltage residual: P2 has not acted at that event.  ``x=0`` follows
    from symmetry and is not an independently steerable residual.
    """
    if not isinstance(contract, dict):
        raise ModelContractError("two-prism definition audit needs a contract object")
    transport = contract.get("prism_transport")
    model = transport.get("two_prism_injection_l0") if isinstance(transport, dict) else None
    if not isinstance(model, dict):
        raise ModelContractError("two-prism definition audit needs prism_transport.two_prism_injection_l0")
    try:
        prism_ids = (
            int(transport["first_prism"]["electrode_id"]),
            int(transport["second_prism"]["electrode_id"]),
        )
        origin_y = float(
            contract["dual_stripe_l0"]["theory_function_coordinate_registration"]
            ["function_y_zero_project_y_mm"]
        )
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError("two-prism definition audit lacks prism identities or function-origin y") from error
    if prism_ids[0] == prism_ids[1] or not math.isfinite(origin_y):
        raise ModelContractError("two-prism identities must be distinct and the function-origin y finite")
    shield, mechanical_z, (low_field_lower, low_field_upper) = second_prism_reference_geometry(contract)
    low_field_plane = 0.5 * (low_field_lower + low_field_upper)

    common = {
        "unknowns": [
            f"prism_1_id_{prism_ids[0]}_voltage_v",
            f"prism_2_id_{prism_ids[1]}_voltage_v",
        ],
        "unknown_count": 2,
        "independent_target_conditions_before_finite_3d_jacobian": [
            f"first_post_P2_positive_mirror_turn_project_y_equals_{origin_y:g}_mm",
            "P2_shield_low_field_positive_signed_v_y_over_v_z_from_the_compatible_Mirror_Stripe_solution",
        ],
        "event_or_symmetry_conditions_not_counted_as_voltage_residuals": [
            "one_negative_mirror_turn_between_P1_and_P2_is_a_sequence_diagnostic_only",
            "P2_shield_low_field_reference_crossing_has_positive_v_y_and_positive_v_z",
            "first_post_P2_positive_mirror_turn_has_v_z_equals_zero_by_event_definition",
            "positive_mirror_turn_project_z_is_an_observed_diagnostic_only",
            "project_x_equals_0_is_invariant_under_x_symmetric_geometry_and_voltages",
        ],
        "forbidden_implicit_fast_phase_substitutions": [
            "prism_triangle_centroid",
            "grounded_shield_aperture_centroid",
            "CAD_bounding_box_center",
        ],
        "p2_exit_mechanical_acceptance": {
            "project_z_open_interval_mm": [mechanical_z[0], mechanical_z[1]],
            "source": f"P2_station_grounded_shield_id_{shield.get('id')}_cross_aperture",
            "semantics": "the z bounds geometrically bracket the post-P2 low-field reference section",
        },
        "p2_low_field_reference_section": {
            "project_z_open_interval_mm": [low_field_lower, low_field_upper],
            "reference_plane_z_mm": low_field_plane,
            "derivation": "midpoint_between_positive_P2_clearance_vertex_and_positive_cross_slot_end",
            "field_flatness_status": "requires_finite_3d_field_diagnostic",
        },
    }
    return {
        **common,
        "status": "two_physical_targets_declared__finite_3d_jacobian_pending",
        "handoff_events": [
            "p2_low_field_reference",
            "first_post_P2_positive_mirror_turn",
        ],
        "target_project_y_mm": origin_y,
        "target_tangent_ratio_authority": "explicit_compatible_Mirror_Stripe_solution_input",
        "positive_mirror_turn_z_role": "derived_trajectory_diagnostic_only__not_a_voltage_residual",
        "independent_voltage_constraint_rank_before_finite_3d_jacobian": None,
        "nullity_before_finite_3d_jacobian": None,
        "publication_gate": "closed_until_scaled_finite_3d_jacobian_is_full_column_rank_and_compatible",
    }


@dataclass(frozen=True)
class TwoPrismTransportObservation:
    """One collision-free P1/P2 trajectory with distinct angle/turn events."""

    source: _ProjectPhaseSpaceState
    prism_1: _ProjectPhaseSpaceState
    p2_shield_low_field_reference: _ProjectPhaseSpaceState
    positive_mirror_turn: _ProjectPhaseSpaceState
    completed_without_electrode_collision: bool

    def __post_init__(self) -> None:
        if self.completed_without_electrode_collision is not True:
            raise ModelContractError("P1/P2 hand-off must reject an electrode-collision trajectory")
        _vx, vy, vz = self.p2_shield_low_field_reference.velocity_mm_per_us
        if vy <= 0.0 or vz <= 0.0:
            raise ModelContractError(
                "P2-shield low-field reference must have positive project-y and project-z velocity"
            )
        _turn_vx, turn_vy, turn_vz = self.positive_mirror_turn.velocity_mm_per_us
        if (
            self.positive_mirror_turn.position_mm[2] <= 0.0
            or turn_vy <= 0.0
            or abs(turn_vz) > 1e-9
        ):
            raise ModelContractError(
                "first post-P2 positive-mirror turn must be on +z with vy>0 and event-localized vz=0"
            )


def _state_from_event(event: dict[str, Any], label: str) -> _ProjectPhaseSpaceState:
    try:
        position = tuple(float(event[key]) for key in ("x_mm", "y_mm", "z_mm"))
        velocity = tuple(float(event[key]) for key in ("vx_mm_us", "vy_mm_us", "vz_mm_us"))
    except (KeyError, TypeError, ValueError) as error:
        raise ModelContractError(f"{label} event has no complete finite phase-space state") from error
    return _ProjectPhaseSpaceState(position, velocity)


def observation_from_simion_events(
    events: Sequence[dict[str, Any]],
    source: _ProjectPhaseSpaceState,
    *, ion_number: int = 1,
) -> TwoPrismTransportObservation:
    """Extract the post-P2 low-field direction and first positive-mirror turn."""
    if not isinstance(ion_number, int) or isinstance(ion_number, bool) or ion_number <= 0:
        raise ModelContractError("P1/P2 event receipt needs one positive ion identity")
    ion_events = [event for event in events if event.get("ion") == ion_number]
    if any(event.get("kind") in {"terminal", "splat"} and event.get("splat", event.get("code")) == -1
           for event in ion_events):
        raise ModelContractError("P1/P2 hand-off cannot consume an electrode-collision event")
    prism_passes = [event for event in ion_events if event.get("kind") == "prism_pass"]
    p1 = [event for event in prism_passes if event.get("n") == 1]
    p2 = [event for event in prism_passes if event.get("n") == 2]
    pre_reflections = [event for event in ion_events if event.get("kind") == "pre_injection_mirror_turn"]
    references = [
        event for event in ion_events
        if event.get("kind") == "p2_low_field_reference"
    ]
    positive_turns = [
        event for event in ion_events if event.get("kind") == "pre_origin_positive_mirror_turn"
    ]
    if any(len(events) != 1 for events in (
        p1, pre_reflections, p2, references, positive_turns,
    )):
        raise ModelContractError(
            "P1/P2 hand-off needs one P1 pass, the negative-mirror pre-reflection, "
            "one P2 pass, one P2-shield low-field reference crossing, and one "
            "first post-P2 positive-mirror turn"
        )
    ordered = (p1[0], pre_reflections[0], p2[0], references[0], positive_turns[0])
    if any(float(left["t_us"]) >= float(right["t_us"])
           for left, right in zip(ordered, ordered[1:])):
        raise ModelContractError(
            "P1/pre-reflection/P2/low-field-reference/positive-turn events are not in physical order"
        )
    p1_state = _state_from_event(p1[0], "P1")
    reference_state = _state_from_event(references[0], "P2-shield low-field reference")
    turn_state = _state_from_event(positive_turns[0], "first post-P2 positive-mirror turn")
    return TwoPrismTransportObservation(source, p1_state, reference_state, turn_state, True)


def prism_handoff_residuals(
    observation: TwoPrismTransportObservation,
    *,
    target_positive_mirror_turn_y_mm: float,
    target_tangent_ratio_vy_over_vz: float,
) -> tuple[tuple[str, float], ...]:
    """Return the two independent residuals controlled by the two prism voltages.

    The first residual sets the first post-P2 positive-mirror turn on the
    registered theory-function origin.  The second sets signed ``v_y/v_z`` at
    the upstream low-field section.  Turn ``z`` and ``x=0`` are diagnostics.
    """
    try:
        target_y = float(target_positive_mirror_turn_y_mm)
        target_ratio = float(target_tangent_ratio_vy_over_vz)
    except (TypeError, ValueError) as error:
        raise ModelContractError("P1/P2 turn/low-field targets must be finite numbers") from error
    if not math.isfinite(target_y) or not math.isfinite(target_ratio):
        raise ModelContractError("P1/P2 turn/low-field targets must be finite numbers")
    if target_ratio <= 0.0:
        raise ModelContractError("P1/P2 target entrance tangent ratio must be positive")
    actual_turn = observation.positive_mirror_turn
    reference = observation.p2_shield_low_field_reference
    actual_ratio = reference.velocity_mm_per_us[1] / reference.velocity_mm_per_us[2]
    return (
        ("P1_P2_positive_mirror_turn_y_mm", actual_turn.position_mm[1] - target_y),
        ("P1_P2_P2_shield_low_field_signed_vy_over_vz", actual_ratio - target_ratio),
    )


def converging_prism_energy_observation(events: list[dict[str, Any]], trial: dict[str, Any], *, clean_action) -> dict[str, Any]:
    """Measure reference slow energy at the first clean z=0 plane, not at a mirror turn."""
    target = trial.get("prism_handoff_target")
    if target is None:
        return {}
    prefix = prism_handoff_event_prefix(events, clean_phase=True)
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
    prefix=prism_handoff_event_prefix(events,clean_phase=True)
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


def evaluate_prism_handoff(
    events: list[dict[str, Any]], trial: dict[str, Any], source: _ProjectPhaseSpaceState,
    *, stage_only: bool, measured: bool, clean_action,
) -> tuple[TwoPrismTransportObservation, dict[str, float], dict[str, Any], dict[str, float]]:
    """Evaluate the same MR P1/P2 contract for current flight or recorded evidence."""
    event_scope = (
        prism_handoff_event_prefix(events, clean_phase=trial.get("prism_handoff_target") is not None)
        if stage_only else events
    )
    observation = observation_from_simion_events(event_scope, source, ion_number=1)
    target_ratio = float(trial["target_low_field_tangent_ratio_vy_over_vz"])
    residuals = dict(prism_handoff_residuals(
        observation,
        target_positive_mirror_turn_y_mm=float(trial["target_positive_mirror_turn_y_mm"]),
        target_tangent_ratio_vy_over_vz=target_ratio,
    ))
    observer = _measured_converging_prism_energy_observation if measured else converging_prism_energy_observation
    energy = observer(events, trial, clean_action=clean_action)
    energy_residual = (
        {CONVERGING_PRISM_ENERGY_RESIDUAL: energy[CONVERGING_PRISM_ENERGY_RESIDUAL]} if energy else {}
    )
    residuals.update(energy_residual)
    if not stage_only:
        target_ratio = _finite(trial["target_low_field_tangent_ratio_vy_over_vz"], "target low-field tangent ratio")
    velocity = observation.p2_shield_low_field_reference.velocity_mm_per_us
    acceptance = {
        **energy_residual,
        "P1_P2_positive_mirror_turn_y_mm": residuals["P1_P2_positive_mirror_turn_y_mm"],
        "P1_P2_P2_shield_low_field_angle_degrees": math.degrees(
            math.atan(velocity[1] / velocity[2]) - math.atan(target_ratio)
        ),
    }
    return observation, residuals, energy, acceptance


def post_prism_measurement(entry, arm, turn):
    vy, vz = arm["velocity_m_s"][1:]
    if (not entry["time_s"] < arm["time_s"] < turn["time_s"]
            or arm["crossing_direction"] != 1 or arm["component_id"] != turn["component_id"]
            or min(vy, vz) <= 0 or turn["position_m"][2] <= 0
            or turn["velocity_m_s"][1] <= 0 or turn["velocity_m_s"][2] != 0.):
        raise ValueError("localized mirror turn lacks the ordered post-P2 reference crossing")
    return dict(reference_time_s=arm["time_s"], turn_time_s=turn["time_s"],
                tangent_ratio_vy_over_vz=vy / vz, positive_mirror_turn_y_mm=turn["position_m"][1] * 1000.0)


def post_prism_observations(events, entry: dict, declaration: dict, *,
                             stripe_gap=None, plane_tolerance_mm: float = 0.0) -> dict | None:
    """Pair the localized turn with the first accepted post-P2 crossing."""
    pid = entry["particle_id"]
    if declaration["particle_id"] != pid:
        raise ValueError("post-P2 observation has a different reference particle")
    rows = [row for row in events if row["particle_id"] == pid]
    turns = [row for row in rows if row["event_kind"] == "mr_phase_origin"]
    if not turns:
        return None
    if len(turns) != 1:
        raise ValueError("post-P2 observation needs one localized positive-mirror turn")
    turn, = turns
    aperture = declaration["arm_aperture_mm"]
    arm = next((row for row in rows if row["event_kind"] == "observation"
                and row["surface_id"] == declaration["arm_observation_id"]
                and entry["time_s"] < row["time_s"] < turn["time_s"]
                and row["crossing_direction"] == 1
                and all(value > 0.0 for value in row["velocity_m_s"][1:])
                and all(aperture[axis][0] < coord * 1000.0 < aperture[axis][1]
                        for axis, coord in zip(("x_mm", "y_mm"), row["position_m"][:2], strict=True))), None)
    mirror = declaration["mirror_regions"]["positive"]
    if arm is None or not mirror["z_min_mm"] <= turn["position_m"][2] * 1000.0 <= mirror["z_max_mm"]:
        raise ValueError("localized mirror turn lacks the ordered post-P2 reference crossing")
    measured = post_prism_measurement(entry, arm, turn)
    if stripe_gap is not None:
        for row in rows:
            if (row["event_kind"] != "observation" or row["surface_id"] != "return_stripe_outer_face"
                    or row["time_s"] <= turn["time_s"] or row["component_id"] != turn["component_id"]
                    or row["crossing_direction"] != -1 or row["velocity_m_s"][2] >= 0.0):
                continue
            gap = stripe_gap(*(value * 1000.0 for value in row["position_m"]))
            if gap is not None and abs(gap) <= plane_tolerance_mm:
                # This identifies only a geometric crossing, not an open native
                # interval, completed Stripe pass, or field-action threshold.
                measured["stripe_geometric_entry_candidate"] = {
                    key: row[key] for key in ("particle_id", "surface_id", "time_s")
                }
                break
    return measured


def prism_seed(state, contract, to_mr, *, prism_name, target_direction):
    from msplatform.components.multi_reflection_tof.prism_analytic import (
        solve_triangular_prism_seed, trace_triangular_hard_boundary_prism,
    )
    from msplatform.contracts.particle_physics import ELEMENTARY_CHARGE_C
    from msplatform.contracts.rigid_transform import FramedPosition, FramedVector

    frame = state["frame_id"]
    x, y, z = to_mr.transform_position(FramedPosition(frame, tuple(state["position_mm"]))).coordinates_mm
    _, vy, vz = to_mr.transform_vector(FramedVector(frame, tuple(state["velocity_m_s"]))).components
    block = contract["prism_transport"]
    reference = block[prism_name]
    prism, = (row for row in contract["prisms"]["electrodes"] if row["id"] == reference["electrode_id"])
    left, right = sorted(prism["x_bands_mm"])
    front, back = prism["polygons_yz_mm"]
    if front != back or not left[1] < x < right[0]:
        raise ValueError("prism planar seed needs matched faces and a reference ray inside the gap")
    triangle = list(zip(front[::2], front[1::2], strict=True))
    charge = state["charge_state"]
    if charge == 0:
        raise ValueError("prism seed requires a charged reference particle")
    energy = state["mass_kg"] * (vy**2 + vz**2) / (2 * abs(charge) * ELEMENTARY_CHARGE_C)
    window = "prism_1" if prism_name == "first_prism" else "prism_2"
    bounds = block["two_prism_injection_l0"]["voltage_polarity_contract"]["current_initial_search_window_v"][window]
    sign = 1 if charge > 0 else -1
    if sign < 0:
        bounds = (-bounds[1], -bounds[0])
    if target_direction is None:
        # P1 only seeds the approach to the pre-reflection. The target drift
        # direction applies after P2, not at the P1 exit.
        trial = trace_triangular_hard_boundary_prism(
            triangle, (y, z), (vy, vz), energy, sum(bounds) / 2, charge_sign=sign,
        )
        if trial.status != "transmitted" or trial.resulting_unit_direction_yz[1] * vz <= 0:
            raise ValueError("first-prism discovery seed must transmit toward the pre-reflection")
        return trial
    return solve_triangular_prism_seed(triangle, (y, z), (vy, vz), target_direction(energy, vz), energy,
                                     charge_sign=sign, voltage_bounds_v=bounds)


def first_prism_seed(drift, contract, to_mr):
    """Seed one P1 trial from the measured focus and authored voltage window."""
    return prism_seed(drift["reference_state"], contract, to_mr, prism_name="first_prism", target_direction=None)
