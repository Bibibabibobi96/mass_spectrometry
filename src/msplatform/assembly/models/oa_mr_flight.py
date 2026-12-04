"""OA-MR source, energy and clock projections on admitted scientific values."""
from __future__ import annotations
from msplatform.assembly.models.mr_static_field import validate_voltages
import math
from typing import Any, Mapping
from msplatform.contracts.particle_physics import (
    AMU_KG,
    ELEMENTARY_CHARGE_C,
    kinetic_energy_ev,
)
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.components.multi_reflection_tof.operating_authority import (
    finite as _finite,
    vector as _vector,
)
from msplatform.components.multi_reflection_tof.prism_handoff import (
    ProjectPhaseSpaceState,
)


_GLOBAL_PULSE_TIME_BASIS = "ion_time_of_flight_us_from_common_tob_zero_release"


def _apply_trajectory_step_scale(
    trajectory_profile: dict[str, Any], trajectory_step_scale: float,
) -> dict[str, Any]:
    scale = _finite(trajectory_step_scale, "trajectory step scale")
    if scale <= 0:
        raise ModelContractError("trajectory step scale must be positive")
    if scale == 1:
        return trajectory_profile
    profile = dict(trajectory_profile)
    base_profile_id = str(profile["profile_id"])
    base_maximum_step_us = _finite(
        profile["maximum_step_us"], "base maximum trajectory step",
    )
    maximum_step_us = _finite(base_maximum_step_us * scale, "scaled maximum trajectory step")
    if maximum_step_us <= 0:
        raise ModelContractError("scaled maximum trajectory step must be positive")
    profile.update({
        "profile_id": f"{base_profile_id}__step_scale_{scale:.12g}",
        "base_profile_id": base_profile_id,
        "base_maximum_step_us": base_maximum_step_us,
        "step_scale": scale,
        "maximum_step_us": maximum_step_us,
        "purpose": (
            f"{profile['purpose']}; run-local numerical step scaling "
            "of one frozen source interval"
        ),
    })
    return profile


def _accelerator_energy_binding(
    accelerator: dict[str, Any], analyzer_axial_energy_per_charge_v: float,
) -> dict[str, float]:
    """Validate the calibrated accelerator command against its physical target."""
    analyzer_target = _finite(
        analyzer_axial_energy_per_charge_v, "analyser selected axial energy",
    )
    applied = _finite(
        accelerator.get("energy_per_charge_v"),
        "accelerator applied net-gain parameter",
    )
    target = _finite(
        accelerator.get("target_axial_energy_per_charge_v"),
        "accelerator target axial energy",
    )
    correction = _finite(
        accelerator.get("finite_3d_gain_correction_v"),
        "accelerator finite-3D gain correction",
    )
    if abs(target - analyzer_target) > 1e-9:
        raise ModelContractError(
            "accelerator target axial energy and analyser selected axial energy differ"
        )
    if abs((applied - correction) - target) > 1e-9:
        raise ModelContractError(
            "accelerator applied net-gain parameter, finite-3D correction, and "
            "target axial energy are inconsistent"
        )
    return {
        "applied_net_gain_parameter_v": applied,
        "target_axial_energy_per_charge_v": target,
        "finite_3d_gain_correction_v": correction,
    }


def _provider_exit_energy_contract(projection: dict[str, Any]) -> dict[str, Any]:
    """Project only the OA component energy targets needed by MR diagnostics."""
    release = projection.get("accepted_release")
    acceptance = projection.get("provider_exit_energy_acceptance")
    if not isinstance(release, dict) or not isinstance(acceptance, dict):
        raise ModelContractError("provider receipt lacks exit-energy acceptance")
    center = acceptance.get("center_particle")
    tolerances = acceptance.get("tolerances")
    if acceptance.get("passed") is not True or not isinstance(center, dict) or not isinstance(tolerances, dict):
        raise ModelContractError("provider exit-energy acceptance is incomplete or failed")
    targets = {
        "Ex": _finite(
            center.get("source_transverse_energy_per_charge_v"),
            "provider target transverse energy",
        ),
        "Ey": _finite(
            release.get("slow_energy_center_per_charge_v"),
            "provider target slow energy",
        ),
        "Ez": _finite(
            acceptance.get("target_axial_energy_per_charge_v"),
            "provider target axial energy",
        ),
    }
    limits = {
        "Ex": _finite(
            tolerances.get("maximum_exit_transverse_energy_error_per_charge_v"),
            "provider transverse-energy tolerance",
        ),
        "Ey": _finite(
            tolerances.get("maximum_exit_slow_energy_error_per_charge_v"),
            "provider slow-energy tolerance",
        ),
        "Ez": _finite(
            tolerances.get("maximum_exit_axial_energy_error_per_charge_v"),
            "provider axial-energy tolerance",
        ),
    }
    velocity_bias_tolerance = _finite(
        tolerances.get("maximum_exit_transverse_velocity_bias_mm_per_us"),
        "provider transverse-velocity bias tolerance",
    )
    if any(value < 0.0 for value in limits.values()) or velocity_bias_tolerance < 0.0:
        raise ModelContractError("provider exit-energy tolerances must be nonnegative")
    expected_slow = _finite(
        center.get("source_slow_energy_per_charge_v"),
        "provider center source slow energy",
    )
    expected_axial = _finite(
        center.get("expected_exit_axial_energy_per_charge_v"),
        "provider center expected axial energy",
    )
    projection_axial = _finite(
        projection.get("target_axial_energy_per_charge_v"),
        "provider projection target axial energy",
    )
    if abs(expected_slow - targets["Ey"]) > 1e-9:
        raise ModelContractError("provider slow-energy targets differ")
    if abs(expected_axial - targets["Ez"]) > 1e-9 or abs(projection_axial - targets["Ez"]) > 1e-9:
        raise ModelContractError("provider axial-energy targets differ")
    return {
        "targets_per_charge_v": targets,
        "absolute_tolerances_per_charge_v": limits,
        "maximum_exit_transverse_velocity_bias_mm_per_us": velocity_bias_tolerance,
        "authority": "orthogonal_accelerator_provider_exit_energy_acceptance",
    }


def _p2_handoff_targets(
    seed: dict[str, Any], contract: dict[str, Any],
) -> tuple[float, float, float]:
    """Derive the positive-turn y and low-field angle from Stripe authority."""
    registration = contract.get("dual_stripe_l0", {}).get(
        "theory_function_coordinate_registration"
    )
    if not isinstance(registration, dict):
        raise ModelContractError("MR-TOF contract lacks the Stripe function registration")
    target_y = _finite(
        registration.get("function_y_zero_project_y_mm"),
        "Stripe function-y origin in project coordinates",
    )
    angle_degrees = _finite(
        seed.get("nominal_injection_angle_degrees"),
        "native Stripe seed nominal injection angle",
    )
    tangent_ratio = math.tan(math.radians(angle_degrees))
    if not math.isfinite(tangent_ratio) or tangent_ratio <= 0.0:
        raise ModelContractError(
            "native Stripe seed injection angle must give a finite positive vy/vz tangent"
        )
    return target_y, angle_degrees, tangent_ratio


def _accelerator_ring_voltages(
    accelerator: dict[str, Any], provider_geometry: dict[str, Any] | None,
) -> list[float]:
    """Bind the runtime ring vector to the active provider profile."""
    voltages = _vector(accelerator.get("ring_voltages_v"), None, "accelerator ring voltages")
    if provider_geometry is not None:
        ring_count = provider_geometry.get("ring_count")
        if type(ring_count) is not int or ring_count <= 0 or len(voltages) != ring_count:
            raise ModelContractError(
                "provider accelerator ring voltages differ from its profile ring count"
            )
    return voltages


def _single_center_source_state(trial: dict[str, Any]) -> tuple[ProjectPhaseSpaceState, dict[str, Any]]:
    """Derive the actual N=1 release state from the frozen source authorities."""
    if trial.get("source_particle_count") != 1:
        raise ModelContractError("single-center trial observation requires source_particle_count=1")
    position = _vector(trial.get("source_position_project_mm"), 3, "source position")
    direction = _vector(trial.get("source_direction_project"), 3, "source direction")
    direction_norm = math.sqrt(sum(value * value for value in direction))
    if direction_norm <= 0.0:
        raise ModelContractError("source direction must be nonzero")
    direction = [value / direction_norm for value in direction]
    if direction != [0.0, 1.0, 0.0]:
        raise ModelContractError(
            "single-center source direction must match the Fly2 +project-y release"
        )
    mass = _finite(trial.get("particle_mass_th"), "particle mass")
    charge = trial.get("charge_state")
    if mass <= 0.0 or not isinstance(charge, int) or isinstance(charge, bool) or charge == 0:
        raise ModelContractError("source species requires positive mass and nonzero integer charge")
    energy_per_charge = _finite(
        trial.get("source_slow_kinetic_energy_per_charge_v"),
        "source slow kinetic energy per charge",
    )
    if energy_per_charge <= 0.0:
        raise ModelContractError("source slow kinetic energy per charge must be positive")
    energy_ev = energy_per_charge * abs(charge)
    speed_m_s = math.sqrt(2.0 * energy_ev * ELEMENTARY_CHARGE_C / (mass * AMU_KG))
    velocity = tuple(value * speed_m_s / 1000.0 for value in direction)
    derived_energy_ev = kinetic_energy_ev(mass, *(value * 1000.0 for value in velocity))
    if not math.isclose(derived_energy_ev, energy_ev, rel_tol=1e-12, abs_tol=1e-12):
        raise ModelContractError("derived source velocity does not preserve source kinetic energy")
    state = ProjectPhaseSpaceState(tuple(position), velocity)
    return state, _source_release_record(
        state, mass, charge,
        _finite(trial.get("source_time_of_birth_us"), "source time of birth"),
    )


def _source_release_record(
    state: ProjectPhaseSpaceState, mass: float, charge: int, time_us: float,
) -> dict[str, Any]:
    """Serialize one authoritative release state in the existing canonical units."""
    derived_energy_ev = kinetic_energy_ev(mass, *(value * 1000.0 for value in state.velocity_mm_per_us))
    return {
        "position_mm": list(state.position_mm),
        "velocity_mm_per_us": list(state.velocity_mm_per_us),
        "time_us": time_us,
        "particle_mass_th": mass,
        "charge_state": charge,
        "kinetic_energy_ev": derived_energy_ev,
        "kinetic_energy_per_charge_v": derived_energy_ev / abs(charge),
        "direction_project": list(state.unit_direction_project),
    }


def _bunch_center_source_state(trial: dict[str, Any]) -> ProjectPhaseSpaceState | None:
    """Read the existing frozen particle-1 source in mm and mm/us."""
    frozen = trial.get("source_center_state")
    if frozen is None:
        return None
    if not isinstance(frozen, dict) or frozen.get("particle_id") != 1:
        raise ModelContractError("bunch centre state must be frozen particle 1")
    position = _vector(frozen.get("position_workbench_mm"), 3, "bunch centre position")
    direction = _vector(frozen.get("direction_workbench"), 3, "bunch centre direction")
    direction_norm = math.sqrt(sum(value * value for value in direction))
    mass = _finite(frozen.get("mass_th"), "bunch centre mass")
    energy = _finite(frozen.get("kinetic_energy_ev"), "bunch centre energy")
    charge = frozen.get("charge_e")
    if (
        direction_norm <= 0.0 or mass <= 0.0 or energy <= 0.0
        or not isinstance(charge, int) or isinstance(charge, bool) or charge == 0
    ):
        raise ModelContractError("bunch centre state is not physical")
    direction = [value / direction_norm for value in direction]
    speed_m_s = math.sqrt(2.0 * energy * ELEMENTARY_CHARGE_C / (mass * AMU_KG))
    return ProjectPhaseSpaceState(
        tuple(position), tuple(value * speed_m_s / 1000.0 for value in direction),
    )


def _static_consumed_analyzer_voltages(binding: dict[str, Any], requested: list[float],
                                      accelerator: list[float], *, pulse_requested: bool) -> list[float]:
    """Bind the record to the field actually consumed after the existing check."""
    validate_voltages(binding, requested, accelerator, pulse_requested=pulse_requested)
    return list(binding['authority']['analyzer_electrode_voltages_v'])


def _mirror_regions(resolved: dict[str, Any]) -> dict[str, list[float]]:
    """Project mirror z regions from the already resolved geometry."""
    boxes = [
        item["box"]
        for key in ("mirror_ground_shields", "mirror_electrodes", "mirror_e_closures")
        for item in resolved[key]
    ]
    return {
        "negative": [min(box[2] for box in boxes if box[5] < 0), max(box[5] for box in boxes if box[5] < 0)],
        "positive": [min(box[2] for box in boxes if box[2] > 0), max(box[5] for box in boxes if box[2] > 0)],
    }


def _seed_theory_provenance(
    seed_mirror_voltages_v: tuple[float, ...], seed_stripe_biases_v: tuple[float, ...],
    mirror_voltages_v: list[float], stripe_biases_v: list[float],
) -> dict[str, Any]:
    """Separate initializer lineage from the actual trial's theory qualification."""
    mirror_changed = tuple(mirror_voltages_v) != seed_mirror_voltages_v
    stripe_changed = tuple(stripe_biases_v) != seed_stripe_biases_v
    return {
        "seed_authority_scope": "historical_mirror_stripe_initializer_only",
        "seed_mirror_voltages_v": list(seed_mirror_voltages_v),
        "seed_stripe_biases_v": list(seed_stripe_biases_v),
        "mirror_changed_from_seed": mirror_changed,
        "stripe_changed_from_seed": stripe_changed,
        "actual_theory_qualification": (
            "not_rederived_after_mirror_or_stripe_change"
            if mirror_changed or stripe_changed else
            "seed_initializer_theory_only__finite_3d_and_numerical_qualification_pending"
        ),
    }


def selected_center_source_projection(materialization: Mapping[str, Any], observation: Mapping[str, Any]) -> dict[str, Any] | None:
    """Project only an explicitly selected frozen diagnostic centre, not a queue ID guess."""
    if materialization.get("source_cohort_role") != "controlled_diagnostic":
        return None
    selection = materialization.get("source_selection")
    center = materialization.get("source_center_state")
    if not isinstance(selection, Mapping) or not isinstance(center, Mapping):
        return None
    if (selection.get("role") != "contiguous_frozen_source_diagnostic_selection"
            or center.get("particle_id") != 1
            or 1 not in materialization.get("source_expected_particle_ids", [])):
        return None
    cohort = materialization.get("source_cohort")
    if not isinstance(cohort, Mapping):
        raise ModelContractError("selected centre lacks its source cohort authority")
    frame, clock = cohort.get("frame_id"), cohort.get("clock_basis")
    if not isinstance(frame, str) or not frame or not isinstance(clock, str) or not clock:
        raise ModelContractError("selected centre lacks frame/clock identity")
    if materialization.get("source_clock_basis") != clock:
        raise ModelContractError("selected centre clock differs from its cohort")
    state = _bunch_center_source_state(dict(materialization))
    expected = _source_release_record(
        state, center["mass_th"], center["charge_e"], _finite(center.get("tob_us"), "centre birth time"),
    )
    actual = observation.get("source_release_state")
    if not isinstance(actual, Mapping) or any(actual.get(k) != v for k, v in expected.items()):
        raise ModelContractError("selected centre release state differs from frozen source")
    return {"source_release_state": expected, "frame_id": frame, "clock_basis": clock}
