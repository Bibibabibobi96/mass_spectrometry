"""Pure candidate admission and reference logic for the MR-TOF prototype.

The only coordinate frame accepted here is the project frame: z is reflection,
y is drift, x is transverse focusing, and z=0 is the injection midplane.  This
module deliberately does not import the oa-TOF implementation: its accelerator
is a separate candidate, even though it uses the same two-uniform-field theory.
"""
from __future__ import annotations
from msplatform.components.multi_reflection_tof import physical_model as _physical_model

import json
import math
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from msplatform.contracts.machine_contracts import CandidateContractError
from msplatform.components.orthogonal_accelerator.accelerator_time_focus import (
    PhysicsContractError,
    accelerator_state,
)
from msplatform.components.orthogonal_accelerator.two_zone_geometry import (
    TwoZoneGeometryError,
    UniformRingPlaneLayout,
    derive_uniform_ring_planes,
)



@dataclass(frozen=True)
class TwoZoneFocus:
    """Ideal two-zone fields, release energy and focus distance for the MR reference."""

    field_1_v_per_mm: float
    field_2_v_per_mm: float
    energy_per_charge_v: float
    focus_after_exit_mm: float

@dataclass(frozen=True)
class TwoZonePlacement:
    """Project-frame locations of the three two-zone accelerator electrodes."""

    repeller_z_mm: float
    grid_1_z_mm: float
    exit_grid_z_mm: float
    focus_y_mm: float
    focus_z_mm: float






def resolve_trajectory_profile(
    contract: dict[str, Any], profile_id: str | None = None,
) -> dict[str, float | str]:
    """Resolve one named SIMION integration profile from the numerical contract."""
    simion = contract.get("simion")
    if not isinstance(simion, dict):
        raise CandidateContractError("simion contract is required")
    profiles = simion.get("trajectory_profiles")
    selected_id = profile_id or simion.get("default_trajectory_profile_id")
    if not isinstance(profiles, dict) or not isinstance(selected_id, str) or not selected_id:
        raise CandidateContractError(
            "simion trajectory_profiles and default_trajectory_profile_id are required"
        )
    profile = profiles.get(selected_id)
    if not isinstance(profile, dict):
        raise CandidateContractError(f"unknown SIMION trajectory profile: {selected_id}")
    if set(profile) != {"trajectory_quality", "maximum_step_us", "purpose"}:
        raise CandidateContractError(
            f"SIMION trajectory profile {selected_id} has an invalid field set"
        )
    trajectory_quality = _physical_model._number(
        profile.get("trajectory_quality"),
        f"simion.trajectory_profiles.{selected_id}.trajectory_quality",
    )
    maximum_step_us = _physical_model._number(
        profile.get("maximum_step_us"),
        f"simion.trajectory_profiles.{selected_id}.maximum_step_us",
    )
    purpose = profile.get("purpose")
    if trajectory_quality <= 0.0 or maximum_step_us <= 0.0 or not isinstance(purpose, str) or not purpose:
        raise CandidateContractError(f"SIMION trajectory profile {selected_id} is invalid")
    return {
        "profile_id": selected_id,
        "trajectory_quality": trajectory_quality,
        "maximum_step_us": maximum_step_us,
        "purpose": purpose,
    }








def load_contract(
    path: Path, *, inherited_detector_return_path: dict[str, Any] | None = None,
    inherited_mirror_power_supply_limits_v: dict[str, dict[str, float]] | None = None,
) -> dict[str, Any]:
    """Load and minimally validate one MR-TOF candidate contract.

    The two ``inherited_*`` arguments are only for rebinding an older, immutable
    physical artifact whose contract predates a non-geometric policy.  Supplied
    policy must itself be current and valid; an existing upstream policy is
    never overwritten or allowed to disagree.  Default loading remains
    fail-closed.
    """
    data = json.loads(path.read_text(encoding="utf-8"))
    return _physical_model.validate_physical_contents(data, inherited_detector_return_path=inherited_detector_return_path,
                             inherited_mirror_power_supply_limits_v=inherited_mirror_power_supply_limits_v)











def derive_two_zone_focus(
    contract: dict[str, Any], *, require_downstream_focus: bool = True,
) -> TwoZoneFocus:
    """Derive the signed ideal focus, downstream-only by default."""
    frame = contract.get("coordinate_system", {})
    if frame.get("frame_id") != "astral.xyz.reflection_z.drift_y.transverse_x.v2":
        raise CandidateContractError("MR physical model must use the documented Astral coordinate frame")
    accelerator = contract["accelerator"]
    try:
        focus = accelerator_state(
            _physical_model._number(accelerator["repeller_v"], "repeller_v"),
            _physical_model._number(accelerator["intermediate_grid_v"], "intermediate_grid_v"),
            _physical_model._number(accelerator["gap_1_mm"], "gap_1_mm"),
            _physical_model._number(accelerator["gap_2_mm"], "gap_2_mm"),
            exit_v=_physical_model._number(accelerator["exit_grid_v"], "exit_grid_v"),
            release_position_mm=_physical_model._number(
                accelerator["release_position_in_gap_1_mm"], "release_position_in_gap_1_mm"
            ),
            require_downstream_focus=require_downstream_focus,
            zero_tolerance_mm=0.0,
        )
    except PhysicsContractError as error:
        raise CandidateContractError(str(error)) from error
    result = TwoZoneFocus(
        focus.field1_v_per_mm, focus.field2_v_per_mm,
        focus.nominal_energy_per_charge_v, focus.first_order_focus_drift_mm,
    )
    expected_gain = _physical_model.derive_operating_energy_envelope(contract).net_gain_reference_center_v
    if not math.isclose(result.energy_per_charge_v, expected_gain, rel_tol=0.0, abs_tol=1e-9):
        raise CandidateContractError(
            "two-zone reference voltages must produce the declared net-gain reference centre"
        )
    return result


def derive_two_zone_placement(contract: dict[str, Any]) -> TwoZonePlacement:
    """Place the -z accelerator so its first time focus lies on the z=0 plane.

    The focus plane constrains only z.  Its y coordinate is an independently
    configurable MR assembly coordinate and must not be silently collapsed to
    the provider-local origin.  Full geometry resolution separately gates the
    resulting accelerator-to-Prism2 and accelerator-to-Stripe clearances.
    """
    accelerator = contract["accelerator"]
    if accelerator.get("axis") != "z_negative":
        raise CandidateContractError("the two-zone Candidate accelerator must accelerate along -z")
    focus_position = accelerator.get("focus_project_position_mm")
    if not isinstance(focus_position, list) or len(focus_position) != 3:
        raise CandidateContractError("focus_project_position_mm must be a three-coordinate project point")
    focus_x = _physical_model._number(focus_position[0], "focus_project_position_mm[0]")
    focus_z = _physical_model._number(focus_position[2], "focus_project_position_mm[2]")
    anchor = accelerator.get("focus_y_anchor")
    if (
        not isinstance(anchor, dict)
        or anchor.get("method") != "configurable_project_y_with_resolved_clearance_gate"
    ):
        raise CandidateContractError("accelerator focus y must use the configurable clearance-gated MR pose")
    focus_y = _physical_model._number(anchor.get("project_y_mm"), "accelerator focus project y")
    if abs(focus_x) > 1e-12 or abs(focus_z) > 1e-12 or accelerator.get("focus_plane_constraint") != "z=0":
        raise CandidateContractError(
            "first time focus must lie on the x=0, z=0 central injection plane"
        )
    focus = derive_two_zone_focus(contract)
    gap_1 = _physical_model._number(accelerator["gap_1_mm"], "gap_1_mm")
    gap_2 = _physical_model._number(accelerator["gap_2_mm"], "gap_2_mm")
    # Ions leave the exit grid toward -z.  The upstream repeller/grid planes
    # therefore lie on +z, and the positive post-exit focal distance ends at z=0.
    exit_grid = focus_z + focus.focus_after_exit_mm
    grid_1 = exit_grid + gap_2
    repeller = grid_1 + gap_1
    return TwoZonePlacement(repeller, grid_1, exit_grid, focus_y, focus_z)


def derive_stage_2_ring_layout(
    contract: dict[str, Any], *, placement_contract: dict[str, Any] | None = None,
) -> UniformRingPlaneLayout:
    """Return the physical second-zone ring planes in project ``z`` order.

    The long second field region extends from grid1 toward the lower-``z``
    exit grid.  Ring count and thickness are project inputs; their equal pitch
    is solver-neutral shared geometry derived from the two endpoint planes.
    """
    layout_contract = contract if placement_contract is None else placement_contract
    accelerator = layout_contract.get("accelerator")
    if not isinstance(accelerator, dict):
        raise CandidateContractError("stage-2 rings require an accelerator contract")
    rings = accelerator.get("stage_2_rings")
    if not isinstance(rings, dict):
        raise CandidateContractError("accelerator.stage_2_rings is required")
    count = rings.get("count")
    if isinstance(count, bool) or not isinstance(count, int) or count <= 0:
        raise CandidateContractError("accelerator.stage_2_rings.count must be a positive integer")
    if rings.get("outer_frame") != "inherits_declared_repeller_and_grid_frame" or rings.get("beam_aperture") != "inherits_declared_accelerator_aperture":
        raise CandidateContractError("stage-2 rings must inherit the declared accelerator frame and aperture")
    if rings.get("voltage_rule") != "linear_interpolation_from_grid1_to_exit":
        raise CandidateContractError("stage-2 ring voltage rule must interpolate the two field endpoints")
    placement = derive_two_zone_placement(layout_contract)
    try:
        return derive_uniform_ring_planes(
            placement.grid_1_z_mm,
            placement.exit_grid_z_mm,
            count,
            ring_thickness_mm=_physical_model._number(rings.get("thickness_z_mm"), "accelerator.stage_2_rings.thickness_z_mm"),
        )
    except TwoZoneGeometryError as error:
        raise CandidateContractError(str(error)) from error


def derive_stage_2_ring_voltages(
    contract: dict[str, Any], *, placement_contract: dict[str, Any] | None = None,
) -> tuple[float, ...]:
    """Linearly interpolate stage-2 ring voltages from grid1 to the exit grid."""
    accelerator = contract["accelerator"]
    layout = derive_stage_2_ring_layout(
        contract, placement_contract=placement_contract,
    )
    grid_1 = _physical_model._number(accelerator["intermediate_grid_v"], "intermediate_grid_v")
    exit_grid = _physical_model._number(accelerator["exit_grid_v"], "exit_grid_v")
    return tuple(
        grid_1 + (exit_grid - grid_1) * index / (len(layout.centers_mm) + 1)
        for index in range(1, len(layout.centers_mm) + 1)
    )
