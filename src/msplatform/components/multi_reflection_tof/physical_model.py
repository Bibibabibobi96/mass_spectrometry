"""MR physical contents and strict current author identity; one scientific authority."""
from __future__ import annotations
import copy
import math
from dataclasses import dataclass
from typing import Any
from msplatform.components.orthogonal_accelerator.accelerator_time_focus import PhysicsContractError, accelerator_state, compact_exit_focus_bound
from msplatform.contracts.machine_contracts import CandidateContractError

@dataclass(frozen=True)
class OperatingEnergyEnvelope:
    """Derived per-charge energy quantities for the coupled accelerator/analyser."""

    pre_acceleration_kinetic_energy_v: float
    net_gain_reference_center_v: float
    selected_net_gain_center_v: float
    net_gain_center_minimum_v: float
    net_gain_center_maximum_v: float
    particle_net_gain_half_range_v: float
    mirror_energy_nodes_v: tuple[float, float, float]
    mirror_b_through_d_maximum_v: float
    post_acceleration_total_energy_reference_v: float


def _number(value: Any, name: str) -> float:
    result = float(value)
    if not math.isfinite(result):
        raise CandidateContractError(f"{name} must be finite")
    return result


def derive_operating_energy_envelope(
    contract: dict[str, Any], *, selected_center_v: float | None = None,
) -> OperatingEnergyEnvelope:
    """Derive accelerator search and mirror-window energies from native inputs.

    The current mirror and Stripe theory deliberately use the selected net-gain
    reference centre as ``w0``.  The incoming 5 eV/q remains separately visible
    in total-energy bookkeeping and is not silently added to that theory axis.
    """
    energy = contract.get("accelerator_energy_contract")
    if not isinstance(energy, dict):
        raise CandidateContractError("accelerator_energy_contract is required")
    pre_energy = _number(
        energy.get("pre_acceleration_kinetic_energy_per_charge_v"),
        "pre_acceleration_kinetic_energy_per_charge_v",
    )
    reference = _number(
        energy.get("net_gain_reference_center_per_charge_v"),
        "net_gain_reference_center_per_charge_v",
    )
    center_half_range = _number(
        energy.get("net_gain_center_search_half_range_per_charge_v"),
        "net_gain_center_search_half_range_per_charge_v",
    )
    particle_half_range = _number(
        energy.get("maximum_particle_net_gain_deviation_per_charge_v"),
        "maximum_particle_net_gain_deviation_per_charge_v",
    )
    if pre_energy < 0.0 or reference <= 0.0:
        raise CandidateContractError("accelerator energies require pre-energy >= 0 and gain > 0")
    if not 0.0 < center_half_range < reference:
        raise CandidateContractError("net-gain centre search half-range must be in (0, reference)")
    if not 0.0 < particle_half_range < reference - center_half_range:
        raise CandidateContractError(
            "particle net-gain deviation must be positive and below the lowest centre"
        )
    if energy.get("mirror_and_stripe_energy_basis") != "net_acceleration_gain_reference_center":
        raise CandidateContractError(
            "mirror and Stripe energy basis must be the net-gain reference centre"
        )
    nominal = _number(contract.get("nominal", {}).get("energy_per_charge_v"), "nominal energy")
    if nominal != reference:
        raise CandidateContractError(
            "nominal mirror/Stripe energy must equal the net-gain reference centre"
        )
    selected = reference if selected_center_v is None else _number(
        selected_center_v, "selected net-gain center"
    )
    center_minimum = reference - center_half_range
    center_maximum = reference + center_half_range
    if not center_minimum <= selected <= center_maximum:
        raise CandidateContractError("selected net-gain center lies outside the declared search range")
    nodes = (selected - particle_half_range, selected, selected + particle_half_range)
    return OperatingEnergyEnvelope(
        pre_acceleration_kinetic_energy_v=pre_energy,
        net_gain_reference_center_v=reference,
        selected_net_gain_center_v=selected,
        net_gain_center_minimum_v=center_minimum,
        net_gain_center_maximum_v=center_maximum,
        particle_net_gain_half_range_v=particle_half_range,
        mirror_energy_nodes_v=nodes,
        mirror_b_through_d_maximum_v=nodes[0],
        post_acceleration_total_energy_reference_v=pre_energy + selected,
    )


def derive_mirror_voltage_bounds(
    contract: dict[str, Any], *, selected_center_v: float | None = None,
) -> tuple[tuple[float, ...], tuple[float, ...]]:
    """Resolve B--E bounds as hardware-supply/physics intersections."""
    energy = derive_operating_energy_envelope(contract, selected_center_v=selected_center_v)
    envelope = contract["mirror"]["theory_requirements"]["voltage_envelope_v"]
    keys = ("B", "C", "D", "E")
    expected_cap = "minimum_particle_net_acceleration_gain_per_charge_v"
    if any(envelope[key].get("maximum_inclusive_v") != expected_cap for key in keys[:3]):
        raise CandidateContractError("mirror B--D maxima must reference the minimum particle net gain")
    if envelope["E"].get("minimum_exclusive_v") != "maximum_mirror_energy_per_charge_v":
        raise CandidateContractError("mirror E minimum must reference the maximum mirror energy")
    supply_bounds = []
    for key in keys:
        limits = envelope[key].get("power_supply_limits_v")
        if not isinstance(limits, dict):
            raise CandidateContractError(f"mirror {key} power-supply limits are required")
        supply_low = _number(limits.get("minimum_inclusive_v"), f"mirror {key} supply minimum")
        supply_high = _number(limits.get("maximum_inclusive_v"), f"mirror {key} supply maximum")
        if supply_low >= supply_high:
            raise CandidateContractError(f"mirror {key} power-supply limits are empty")
        supply_bounds.append((supply_low, supply_high))
    lower = tuple(
        max(math.nextafter(max(energy.mirror_energy_nodes_v), math.inf), supply_low)
        if key == "E" else supply_low
        for key, (supply_low, _supply_high) in zip(keys, supply_bounds, strict=True)
    )
    upper = tuple(
        supply_high if key == "E" else min(energy.mirror_b_through_d_maximum_v, supply_high)
        for key, (_supply_low, supply_high) in zip(keys, supply_bounds, strict=True)
    )
    if any(low >= high for low, high in zip(lower, upper, strict=True)):
        raise CandidateContractError("resolved mirror voltage envelope is empty")
    return lower, upper


def mirror_power_supply_limits(contract: dict[str, Any]) -> dict[str, dict[str, float]]:
    """Return the current per-electrode supply policy for legacy artifact rebinding."""
    envelope = contract["mirror"]["theory_requirements"]["voltage_envelope_v"]
    result: dict[str, dict[str, float]] = {}
    for key in ("B", "C", "D", "E"):
        limits = envelope[key].get("power_supply_limits_v")
        if not isinstance(limits, dict):
            raise CandidateContractError(f"mirror {key} power-supply limits are required")
        result[key] = {
            "minimum_inclusive_v": _number(
                limits.get("minimum_inclusive_v"), f"mirror {key} supply minimum",
            ),
            "maximum_inclusive_v": _number(
                limits.get("maximum_inclusive_v"), f"mirror {key} supply maximum",
            ),
        }
    return result


def validate_physical_contents(
    data: dict[str, Any], *, inherited_detector_return_path: dict[str, Any] | None = None,
    inherited_mirror_power_supply_limits_v: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    """Validate explicit contents with the file loader's existing historical policies."""
    data = copy.deepcopy(data)
    if data.get("project_id") != "multi_reflection_tof":
        raise CandidateContractError("project_id must identify the MR-TOF project")
    authority = data.get("geometry_authority", {})
    if authority.get("model") not in {
        "theory_derived_3d",
        "manufactured_CAD_geometry__theory_optimized_operating_point",
    }:
        raise CandidateContractError(
            "geometry authority must be either a theory-derived design or a fixed manufactured "
            "mirror geometry with a theory-optimized operating point"
        )
    frame = data.get("coordinate_system", {})
    if frame.get("frame_id") != "astral.xyz.reflection_z.drift_y.transverse_x.v2":
        raise CandidateContractError("candidate must use the documented Astral coordinate frame")
    mirror = data.get("mirror", {})
    if _number(mirror.get("beam_slot_width_mm"), "beam_slot_width_mm") != 30.0:
        raise CandidateContractError("CAD mirror beam slot is a fixed 30 mm mechanical constraint")
    stripe = data.get("dual_stripe", {})
    if stripe.get("physical_electrode_count") != 4 or stripe.get("theoretical_response_count") != 2:
        raise CandidateContractError("dual stripe requires four physical electrodes and two responses")
    if _number(stripe.get("beam_slot_width_mm"), "ion_foil_beam_slot_width_mm") != 4.0:
        raise CandidateContractError("CAD Ion-Foil beam slot is a fixed 4 mm mechanical constraint")
    if _number(stripe["minimum_width_mm"], "minimum_width_mm") <= 0.0:
        raise CandidateContractError("stripe widths must remain positive")
    if _number(stripe["maximum_width_mm"], "maximum_width_mm") < _number(stripe["minimum_width_mm"], "minimum_width_mm"):
        raise CandidateContractError("maximum stripe width must be >= minimum width")
    if inherited_mirror_power_supply_limits_v is not None:
        holder = {
            "mirror": {
                "theory_requirements": {
                    "voltage_envelope_v": {
                        key: {"power_supply_limits_v": dict(value)}
                        for key, value in inherited_mirror_power_supply_limits_v.items()
                    },
                },
            },
        }
        inherited_limits = mirror_power_supply_limits(holder)
        envelope = mirror.get("theory_requirements", {}).get("voltage_envelope_v", {})
        for key, limits in inherited_limits.items():
            electrode = envelope.get(key)
            if not isinstance(electrode, dict):
                raise CandidateContractError(f"mirror {key} voltage envelope is required")
            existing = electrode.get("power_supply_limits_v")
            if existing is None:
                electrode["power_supply_limits_v"] = dict(limits)
            elif existing != limits:
                raise CandidateContractError(
                    f"mirror {key} inherited power-supply limits disagree with the artifact"
                )
    accelerator = data.get("accelerator")
    if (
        inherited_detector_return_path is not None
        and isinstance(accelerator, dict)
        and accelerator.get("detector_return_path") is None
    ):
        policy_holder = {"accelerator": {"detector_return_path": inherited_detector_return_path}}
        validate_detector_return_path(policy_holder)
        accelerator["detector_return_path"] = dict(inherited_detector_return_path)
    validate_detector_return_path(data)
    # Historical frozen geometry contracts may predate this non-geometric
    # design input. Current contracts that declare it are validated here; the
    # active project baseline is required by its tests to contain it.
    if (
        isinstance(accelerator, dict)
        and accelerator.get("design_source_acceptance") is not None
    ):
        derive_accelerator_design_source_interval(data)
        acceptance = accelerator["design_source_acceptance"]
        if (
            acceptance.get("geometry_rule")
            == "compact_exit_focus_bound_at_maximum_declared_center__native_uniform_ring_planes"
            and data.get("candidate_derivation") is None
        ):
            design = derive_compact_accelerator_acceptance_design(
                data, selected_gap2_mm=accelerator.get("gap_2_mm"))
            declared = {
                "gap_1_mm": accelerator.get("gap_1_mm"),
                "gap_2_mm": accelerator.get("gap_2_mm"),
                "repeller_v": accelerator.get("repeller_v"),
                "intermediate_grid_v": accelerator.get("intermediate_grid_v"),
                "exit_grid_v": accelerator.get("exit_grid_v"),
            }
            expected = {
                "gap_1_mm": design["gap1_mm"],
                "gap_2_mm": design["gap2_mm"],
                "repeller_v": design["reference_repeller_v"],
                "intermediate_grid_v": design["reference_intermediate_grid_v"],
                "exit_grid_v": design["reference_exit_grid_v"],
            }
            for name, expected_value in expected.items():
                actual = _number(declared[name], f"accelerator {name}")
                if not math.isclose(
                    actual, float(expected_value), rel_tol=0.0, abs_tol=1e-9
                ):
                    raise CandidateContractError(
                        f"accelerator {name} differs from its compact declared-source acceptance design"
                    )
    derive_operating_energy_envelope(data)
    derive_mirror_voltage_bounds(data)
    return data


def validate_detector_return_path(contract: dict[str, Any]) -> dict[str, Any]:
    """Validate the separate positive-z detector-return branch."""
    accelerator = contract.get("accelerator")
    if not isinstance(accelerator, dict):
        raise CandidateContractError("accelerator contract is required")
    return_path = accelerator.get("detector_return_path")
    required = {
        "status": "required_separate_from_accelerator",
        "detector_half_space": "positive_project_z",
        "detector_surface_normal": "+z",
        "required_hit_direction": "z_negative",
        "accelerator_reentry_after_safe_exit": "forbidden",
    }
    if not isinstance(return_path, dict) or any(return_path.get(key) != value for key, value in required.items()):
        raise CandidateContractError(
            "detector return must remain at z>0, hit toward -z, and forbid accelerator re-entry"
        )
    return return_path


def derive_accelerator_design_source_interval(
    contract: dict[str, Any],
) -> dict[str, float | str]:
    """Resolve the accelerator-owned finite axial source design interval.

    This is a design/acceptance input, not a sampled particle distribution and
    not part of any PA-family cache identity. Individual flights remain free
    to use narrower or otherwise different source profiles.
    """
    accelerator = contract.get("accelerator")
    if not isinstance(accelerator, dict):
        raise CandidateContractError("accelerator contract is required")
    acceptance = accelerator.get("design_source_acceptance")
    if not isinstance(acceptance, dict):
        raise CandidateContractError("accelerator design source acceptance is required")
    if acceptance.get("axis") != "z":
        raise CandidateContractError("accelerator design source acceptance must use project z")
    if (
        acceptance.get("spread_definition")
        != "symmetric_full_width_about_release_position"
    ):
        raise CandidateContractError("accelerator design source width semantics differ")
    if acceptance.get("field_cache_dependency") != "none":
        raise CandidateContractError(
            "source acceptance must not enter PA-family cache identity"
        )
    width = _number(
        acceptance.get("axial_full_width_mm"),
        "accelerator design axial full width",
    )
    gap = _number(accelerator.get("gap_1_mm"), "gap_1_mm")
    release = _number(
        accelerator.get("release_position_in_gap_1_mm"),
        "release_position_in_gap_1_mm",
    )
    if width <= 0.0:
        raise CandidateContractError(
            "accelerator design axial full width must be positive"
        )
    lower = release - width / 2.0
    upper = release + width / 2.0
    if not 0.0 < lower < upper < gap:
        raise CandidateContractError(
            "accelerator design source interval must remain strictly inside gap 1"
        )
    return {
        "axis": "z",
        "axial_full_width_mm": width,
        "release_minimum_in_gap_1_mm": lower,
        "release_maximum_in_gap_1_mm": upper,
        "spread_definition": "symmetric_full_width_about_release_position",
        "field_cache_dependency": "none",
    }


def derive_compact_accelerator_acceptance_design(
    contract: dict[str, Any], *, selected_gap2_mm: float | None = None,
) -> dict[str, float | str | bool]:
    """Derive a compact two-zone geometry for the full declared envelope.

    The highest permitted operating centre is the worst case under homogeneous
    voltage scaling.  Designing that point for the declared per-particle energy
    half-range guarantees every lower operating centre stays inside the same
    downstream mirror/Stripe energy envelope. An explicit selected gap is a
    frozen physical design; omission selects a design on the supplied mesh.
    """
    accelerator = contract.get("accelerator")
    if not isinstance(accelerator, dict):
        raise CandidateContractError("accelerator contract is required")
    interval = derive_accelerator_design_source_interval(contract)
    energy = derive_operating_energy_envelope(contract)
    gap1_minimum = _number(accelerator.get("gap_1_mm"), "gap_1_mm")
    release = _number(
        accelerator.get("release_position_in_gap_1_mm"),
        "release_position_in_gap_1_mm",
    )
    try:
        bound = compact_exit_focus_bound(
            energy.net_gain_center_maximum_v,
            energy.particle_net_gain_half_range_v,
            float(interval["axial_full_width_mm"]),
            gap1_minimum,
        )
    except PhysicsContractError as error:
        raise CandidateContractError(
            "declared accelerator source/energy envelope has no compact two-zone design"
        ) from error
    if not math.isclose(release, float(bound["gap1_mm"]) / 2.0, abs_tol=1e-12):
        raise CandidateContractError(
            "compact two-zone acceptance design requires a centered release position"
        )
    if selected_gap2_mm is None:
        simion = contract.get("simion")
        component_mesh = simion.get("component_mesh_mm_per_gu") if isinstance(simion, dict) else None
        accelerator_mesh = component_mesh.get("accelerator") if isinstance(component_mesh, dict) else None
        if not isinstance(accelerator_mesh, list) or len(accelerator_mesh) != 3:
            raise CandidateContractError("accelerator component mesh is required")
        axial_mesh = _number(accelerator_mesh[2], "accelerator axial mesh")
        if axial_mesh <= 0.0:
            raise CandidateContractError("accelerator axial mesh must be positive")
    ideal_gap2 = float(bound["gap2_mm"])
    stage_2_rings = accelerator.get("stage_2_rings")
    if not isinstance(stage_2_rings, dict):
        raise CandidateContractError("accelerator stage-2 ring contract is required")
    ring_count_raw = _number(
        stage_2_rings.get("count"), "accelerator stage-2 ring count"
    )
    ring_count = int(ring_count_raw)
    if ring_count_raw != ring_count:
        raise CandidateContractError("accelerator stage-2 ring count must be an integer")
    if ring_count < 0:
        raise CandidateContractError("accelerator stage-2 ring count must be nonnegative")
    if selected_gap2_mm is None:
        # Explicit design strategy: choose a gap on the selected axial mesh.
        gap_quantum = (ring_count + 1) * axial_mesh
        resolved_gap2 = round(
            math.floor((ideal_gap2 + 1e-12) / gap_quantum) * gap_quantum,
            12,
        )
        if resolved_gap2 <= 0.0 or ideal_gap2 - resolved_gap2 >= gap_quantum + 1e-12:
            raise CandidateContractError("accelerator compact gap cannot be resolved on its axial mesh")
    else:
        resolved_gap2 = _number(selected_gap2_mm, "selected accelerator gap_2_mm")
        if resolved_gap2 <= 0.0 or resolved_gap2 > ideal_gap2 + 1e-12:
            raise CandidateContractError("selected accelerator gap_2_mm exceeds the compact acceptance design")
    scale = (
        energy.net_gain_reference_center_v
        / energy.net_gain_center_maximum_v
    )
    exit_v = _number(accelerator.get("exit_grid_v"), "exit_grid_v")
    reference_repeller = exit_v + float(bound["repeller_relative_V"]) * scale
    reference_intermediate = (
        exit_v + float(bound["intermediate_relative_V"]) * scale
    )
    try:
        resolved_focus = accelerator_state(
            reference_repeller, reference_intermediate, float(bound["gap1_mm"]), resolved_gap2,
            exit_v=exit_v,
            release_position_mm=release,
            require_downstream_focus=True,
            zero_tolerance_mm=0.0,
        )
    except PhysicsContractError as error:
        raise CandidateContractError(
            "compact accelerator has no downstream focus" if selected_gap2_mm is not None
            else "solver-aligned compact accelerator has no downstream focus"
        ) from error
    result = {
        **bound,
        "ideal_gap2_mm": ideal_gap2,
        "gap2_mm": resolved_gap2,
        **({"gap2_solver_quantization_mm": resolved_gap2 - ideal_gap2,
            "gap2_solver_quantum_mm": gap_quantum, "axial_mesh_mm_per_gu": axial_mesh}
           if selected_gap2_mm is None else {"gap2_selection_rule": "explicit_selected_physical_gap"}),
        "resolved_compact_accelerator_length_mm": float(bound["gap1_mm"]) + resolved_gap2,
        "design_operating_center_rule": "maximum_declared_net_gain_center",
        "reference_voltage_scaling_rule": "homogeneous_about_exit_grid",
        "net_gain_center_maximum_v": energy.net_gain_center_maximum_v,
        "net_gain_reference_center_v": energy.net_gain_reference_center_v,
        "reference_repeller_v": reference_repeller,
        "reference_intermediate_grid_v": reference_intermediate,
        "reference_exit_grid_v": exit_v,
        "resolved_focus_drift_after_exit_mm": resolved_focus.first_order_focus_drift_mm,
        "reference_spatial_energy_half_range_v": (
            energy.particle_net_gain_half_range_v * scale
        ),
    }
    return result


def validate_physical_model(data: dict[str, Any]) -> dict[str, Any]:
    """Admit only the complete versioned current physical author, never an old source."""
    if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
            or data.get("schema_version") != 2 or data.get("role") != "mrtof_physical_model_input"):
        raise CandidateContractError("current MR physical model requires schema 2 and role mrtof_physical_model_input")
    required = {
        'accelerator',
        'accelerator_energy_contract',
        'coordinate_system',
        'detector',
        'downstream_fixed_grid_workpoint_profile',
        'dual_stripe',
        'dual_stripe_l0',
        'geometry_authority',
        'mirror',
        'nominal',
        'particle_source',
        'peak_analysis',
        'prism_transport',
        'prisms',
        'project_id',
        'role',
        'schema_version',
        'simion',
        'simion_geometry_release_status',
        'theory_parameter_authority',
    }
    allowed = {
        'accelerator',
        'accelerator_energy_contract',
        'coordinate_system',
        'detector',
        'downstream_fixed_grid_workpoint_profile',
        'dual_stripe',
        'dual_stripe_l0',
        'geometry_authority',
        'mirror',
        'nominal',
        'particle_source',
        'peak_analysis',
        'prism_transport',
        'prisms',
        'project_id',
        'role',
        'schema_version',
        'simion',
        'simion_geometry_release_status',
        'status',
        'theory_parameter_authority',
    }
    unknown = set(data) - allowed
    missing = required - set(data)
    if unknown or missing:
        raise CandidateContractError("current MR physical model has unknown or missing sections: "
            + ", ".join(sorted(unknown | missing)))
    if not isinstance(data.get("mirror"), dict) or data["mirror"].get("model") != "planar_five_electrode_gridless":
        raise CandidateContractError("current MR physical model requires the declared planar five-electrode gridless geometry")
    return validate_physical_contents(data)
