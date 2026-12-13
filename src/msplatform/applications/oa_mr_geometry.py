"""Project admitted OA/MR assembly interfaces into the selected native PA origin."""
from __future__ import annotations
from msplatform.assembly.models.oa_mr import resolve_oa_mr_direct_pose
from msplatform.contracts.machine_contracts import validate_composition_plan_contract
from msplatform.applications.mr_geometry_admission import resolve_mr_geometry as resolve_geometry
from msplatform.adapters.simion.two_zone_electrodes import (
    ResolvedClosedTwoZoneElectrodes, resolve_closed_two_zone_electrodes,
)
from msplatform.components.orthogonal_accelerator.assembly_interface import resolve_assembly_interface as resolve_oa_assembly_interface
from msplatform.contracts.machine_contracts import ModelContractError

def resolve_accelerator_iob_origin(contract: dict[str, object], provider_plan: dict[str, object], composition_plan: dict[str, object], *, accelerator_geometry_authority, local_scope: dict[str, object] | None=None, direct_pose: dict[str, object] | None=None, resolved_geometry: dict[str, object] | None=None, mr_source_design: dict[str, object] | None=None, electrode_projection: ResolvedClosedTwoZoneElectrodes | None = None) -> tuple[float, float, float]:
    """Mount the selected PA projection at the mechanical OA exit."""
    if (
        provider_plan.get("role") != "orthogonal_accelerator_component_focus_pa_plan"
        or provider_plan.get("status") != "derived"
    ):
        raise ModelContractError("accelerator provider plan is not a derived component PA plan")
    layout = provider_plan.get("layout")
    if not isinstance(layout, dict):
        raise ModelContractError("accelerator provider plan lacks layout")
    if direct_pose is None:
        direct_pose = resolve_oa_mr_direct_pose(provider_plan, composition_plan, local_scope=local_scope)
    exit_x, exit_y, exit_z = direct_pose["exit_project_mm"]

    resolved = resolve_geometry(contract, accelerator_geometry_authority=accelerator_geometry_authority) if resolved_geometry is None else resolved_geometry
    requirements = provider_plan.get("requirements")
    if not isinstance(requirements, dict):
        raise ModelContractError("provider plan lacks compiled two-zone requirements")
    plan = direct_pose["resolved_plan"]
    validate_composition_plan_contract(plan)
    components = plan["components"]
    oa_id = direct_pose["oa_instance_id"]
    mr_id = direct_pose["mr_instance_id"]
    component_version = components[oa_id]["schema_version"]
    if component_version != 5 or components[mr_id]["schema_version"] != component_version:
        raise ModelContractError("OA/MR placement requires matching current provider interface version 5")
    actual_oa = resolve_oa_assembly_interface(
        requirements, geometry_profile_id=layout.get("geometry_profile_id"), schema_version=component_version,
        geometry_profile=accelerator_geometry_authority["geometry_profile"],
    )
    declared_frame = components[oa_id]["local_frame_id"]
    if declared_frame == "accelerator_centered_transverse_local_z_mm":
        # Compare the legal frozen PA-coordinate interface in its own frame;
        # never relabel or mutate that original composition plan.
        for port in actual_oa["ports"].values():
            port["center_mm"][2] += float(provider_plan["numerical_domain"]["local_exit_z_mm"])
        actual_oa["local_frame_id"] = declared_frame
    elif declared_frame != "orthogonal_accelerator_exit_origin_v1":
        raise ModelContractError("unsupported OA component coordinate frame")
    from msplatform.components.multi_reflection_tof.provider import resolve_component as resolve_mr_provider
    if mr_source_design is None:
        raise ModelContractError("MR current geometry requires explicit provider source design")
    if (mr_source_design.get("accelerator_requirements") != accelerator_geometry_authority["accelerator_requirements"]
            or mr_source_design.get("geometry_profile") != accelerator_geometry_authority["geometry_profile"]):
        raise ModelContractError("MR current source design differs from selected OA authority")
    projected = resolve_mr_provider(mr_source_design,
        geometry_profile_id=accelerator_geometry_authority["geometry_profile_id"])
    if projected["resolved_design"] != resolved:
        raise ModelContractError("MR current geometry requires matching explicit provider authorities")
    actual_mr = projected["assembly_interface"]
    if (components[oa_id]["ports"]["axial_exit"] != actual_oa["ports"]["axial_exit"]
            or components[oa_id]["component_electrodes"] != actual_oa["component_electrodes"]
            or components[mr_id]["ports"]["accelerator_entry"] != actual_mr["ports"]["accelerator_entry"]
            or components[mr_id]["component_electrodes"] != actual_mr["component_electrodes"]):
        raise ModelContractError("composition component interfaces differ from the compiled OA/MR providers")
    profile_id = layout.get("geometry_profile_id")
    if profile_id != resolved["metadata"]["accelerator_component_geometry_profile_id"]:
        raise ModelContractError("accelerator provider geometry profile differs from the MR contract")
    physical_y_extent = float(layout.get("static_minimum_y_extent_mm"))
    if physical_y_extent <= 0.0:
        raise ModelContractError("accelerator provider physical y extent must be positive")
    accelerator_y_max = exit_y + physical_y_extent / 2.0
    central_shields = [item for item in resolved["prism_ground_shields"] if item.get("station") == "central_ground_left"]
    if len(central_shields) != 1:
        raise ModelContractError("accelerator pose requires exactly one Prism2 grounded shield")
    shield_y_min = min(float(point[0]) for point in central_shields[0]["outer_polygon_yz_mm"])
    required_clearance = float(contract["accelerator"]["minimum_clearance_to_central_prism_ground_shield_y_mm"])
    if shield_y_min - accelerator_y_max < required_clearance:
        raise ModelContractError("accelerator pose overlaps or approaches the Prism2 shield too closely")
    stripe_y_min = min(float(point[0]) for stripe in resolved["stripe_electrodes"] for point in stripe["polygon_yz_mm"])
    if accelerator_y_max >= stripe_y_min:
        raise ModelContractError("accelerator pose overlaps the Stripe assembly")

    if electrode_projection is None:
        electrode_projection = resolve_closed_two_zone_electrodes(
            requirements, geometry_profile_id=profile_id,
            geometry_profile=accelerator_geometry_authority["geometry_profile"])
    return (exit_x, exit_y - electrode_projection.pa_y_offset_mm,
            exit_z - electrode_projection.local_exit_z_mm)
