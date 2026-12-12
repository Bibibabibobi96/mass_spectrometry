"""Resolve one explicit orthogonal-accelerator/MR mechanical assembly pose."""
from __future__ import annotations
import copy
import math
from functools import partial
from msplatform.assembly.resolve_assembly import compile_assembly_layout, derive_assembly_scope
from msplatform.contracts.rigid_transform import FramedPosition, RigidTransform, relative_transform
from msplatform.contracts.machine_contracts import ModelContractError

def _validate_oa_mr_mechanics(oa, mr, components, poses, *, oa_members, sources=None):
    upstream_members = oa_members(components[oa])
    if upstream_members != oa_members(components[mr]["accelerator_component_geometry"]):
        raise ValueError("selected canonical OA mechanics differ from MR matching authority")
    expected = sources[mr].get("accelerator_to_mr") if sources is not None else None
    if expected is not None:
        relative = relative_transform(
            RigidTransform.from_contract(poses[oa]), RigidTransform.from_contract(poses[mr]))
        declared = RigidTransform.from_contract(expected)
        if (relative.from_frame_id != declared.from_frame_id or relative.to_frame_id != declared.to_frame_id
                or any(not math.isclose(a, b, rel_tol=0, abs_tol=1e-12) for left, right in
                       zip(relative.rotation, declared.rotation, strict=True) for a, b in zip(left, right, strict=True))
                or any(not math.isclose(a, b, rel_tol=0, abs_tol=1e-12) for a, b in
                       zip(relative.translation_mm, declared.translation_mm, strict=True))):
            raise ValueError("MR frozen OA relative pose differs from actual assembly")
    return upstream_members


def validate_selected_oa_mr_connections(plan, components, sources, poses):
    """Check only actual selected OA-to-MR mechanical connections."""
    selected = set(plan["scope"]["instance_ids"])
    selected_edges = set(plan["scope"]["connection_ids"])
    interfaces = plan["components"]
    links = {}
    for edge in plan["composition"]["connections"]:
        if edge["connection_id"] not in selected_edges:
            continue
        source, target = edge["upstream"], edge["downstream"]
        oa, mr = source["instance_id"], target["instance_id"]
        if (oa in selected and mr in selected and source["port_id"] == "axial_exit"
                and target["port_id"] == "accelerator_entry"
                and interfaces[oa]["component_id"] == "orthogonal_accelerator"
                and interfaces[mr]["component_id"] == "multi_reflection_tof"):
            if mr in links:
                raise ValueError("MR accelerator connection is ambiguous")
            links[mr] = oa
    if links:
        from msplatform.components.registry import component_descriptor
        member_provider = component_descriptor("orthogonal_accelerator").members
        for mr, oa in links.items():
            _validate_oa_mr_mechanics(oa, mr, components, poses,
                oa_members=partial(member_provider, interface=interfaces[oa]), sources=sources)


def resolve_mr_assembly_geometry(plan, components, *, oa_members, sources=None):
    """Admit the selected OA or IP chain, actual mating ports and physical poses."""
    selected = plan["scope"]["instance_ids"]
    groups = {name: plan["components"][name]["component_id"] for name in selected}
    oa = [
        name for name, project in groups.items() if project == "orthogonal_accelerator"
    ]
    ip = [name for name, project in groups.items() if project == 'ion_processor']
    rf = [name for name, project in groups.items() if project == 'rf_multipole_ion_optics']
    mr = [
        name
        for name, project in groups.items()
        if project == "multi_reflection_tof"
    ]
    if (len(mr) != 1 or not ((len(selected),len(oa),len(ip),len(rf))
                              in ((2,1,0,0),(2,0,1,0),(3,0,1,1)))):
        raise ValueError(
            "OA–MR geometry requires exactly one canonical OA and one complete MR; mixed IP is unsupported"
        )
    is_ip = bool(ip)
    upstream_id, mr_id = (ip if is_ip else oa)[0], mr[0]
    edges = [
        e
        for e in plan["composition"]["connections"]
        if e["connection_id"] in plan["scope"]["connection_ids"]
        and e["upstream"] == {"instance_id": upstream_id, "port_id": "extraction_exit" if is_ip else "axial_exit"}
        and e["downstream"] == {"instance_id": mr_id, "port_id": "accelerator_entry"}
    ]
    if len(edges) != 1:
        raise ValueError(
            "exactly one selected OA axial-exit to MR entry connection required"
        )
    if rf:
        rf_edges = [e for e in plan['composition']['connections']
                    if e['connection_id'] in plan['scope']['connection_ids']
                    and e['upstream'] == {'instance_id':rf[0],'port_id':'mechanical_exit'}
                    and e['downstream'] == {'instance_id':upstream_id,'port_id':'guide_inlet'}]
        if len(rf_edges) != 1:
            raise ValueError('exactly one selected RF mechanical-exit to IP inlet connection required')
    if is_ip:
        selected_edges = [e for e in plan['composition']['connections'] if e['connection_id'] in plan['scope']['connection_ids']]
        if (len(selected_edges) != (2 if rf else 1)
                or any(e['coupling_mode'] != 'monolithic_joint_solve' for e in selected_edges)):
            raise ValueError('IP–MR geometry requires exactly the selected continuous mechanical connections')
    poses = {
        item["instance_id"]: copy.deepcopy(item["transform"])
        for item in plan["composition"]["instances"]
        if item["instance_id"] in selected
    }
    upstream_members = None
    if not is_ip:
        upstream_members = _validate_oa_mr_mechanics(
            upstream_id, mr_id, components, poses, oa_members=oa_members, sources=sources)
    return upstream_id, mr_id, rf[0] if rf else None, is_ip, poses, upstream_members


def _oa_mr_connection(plan):
    components = plan["components"]
    selected = set(plan["scope"]["instance_ids"])
    edges = [
        edge for edge in plan["composition"]["connections"]
        if edge["connection_id"] in plan["scope"]["connection_ids"]
        and edge["upstream"]["instance_id"] in selected
        and edge["downstream"]["instance_id"] in selected
        and components[edge["upstream"]["instance_id"]]["component_id"] == "orthogonal_accelerator"
        and edge["upstream"]["port_id"] == "axial_exit"
        and components[edge["downstream"]["instance_id"]]["component_id"] == "multi_reflection_tof"
        and edge["downstream"]["port_id"] == "accelerator_entry"
    ]
    if len(edges) != 1:
        raise ModelContractError("composition scope requires one OA axial-exit to MR entry connection")
    return edges[0]

def place_measured_oa_mount(source, pose):
    """Recompile a complete OA–MR parent after a measured translation."""
    # The direct provider consumes a full parent plan, never a pre-clipped scope.
    if source.get("local_scope") is not None:
        raise ModelContractError("measured OA mount requires a full parent assembly")
    composition = copy.deepcopy(source["composition"])
    edge_id = _oa_mr_connection(source)["connection_id"]
    edge = next(edge for edge in composition["connections"] if edge["connection_id"] == edge_id)
    mount = next(member for member in composition["instances"]
                 if member["instance_id"] == edge["upstream"]["instance_id"])
    original = RigidTransform.from_contract(mount["transform"])
    measured = RigidTransform.from_contract(pose)
    if (measured.from_frame_id, measured.to_frame_id, measured.rotation) != (
            original.from_frame_id, original.to_frame_id, original.rotation):
        raise ModelContractError("OA focusing must preserve its authored mount frames and orientation")
    mount["transform"] = measured.to_contract()
    check = next(check for check in source["connection_checks"] if check["connection_id"] == edge_id)
    normal = check["upstream_outward_normal"]
    separation = [down - up - (after - before)
                  for down, up, after, before in zip(check["downstream_center_mm"],
                      check["upstream_center_mm"], measured.translation_mm, original.translation_mm, strict=True)]
    edge["gap_mm"] = sum(delta * axis for delta, axis in zip(separation, normal, strict=True))
    edge["transverse_offset_mm"] = [delta - edge["gap_mm"] * axis
                                     for delta, axis in zip(separation, normal, strict=True)]
    return compile_assembly_layout(composition, source["components"])


def resolve_oa_mr_direct_pose(
    provider_plan: dict[str, object], composition_plan: dict[str, object], *,
    local_scope: dict[str, object] | None = None,
) -> dict[str, object]:
    """Resolve the one selected OA axial-exit to MR-entry direct pose.

    The complete composition plan remains the authority.  ``local_scope`` may
    narrow it, but cannot be a pre-clipped replacement for that parent plan.
    """
    domain = provider_plan.get("numerical_domain")
    if not isinstance(domain, dict):
        raise ModelContractError("accelerator provider plan lacks numerical domain")
    resolved_plan = derive_assembly_scope(composition_plan, local_scope=local_scope)
    components = resolved_plan["components"]
    selected = set(resolved_plan["scope"]["instance_ids"])
    edge = _oa_mr_connection(resolved_plan)
    oa_id, mr_id = edge["upstream"]["instance_id"], edge["downstream"]["instance_id"]
    instances = {item["instance_id"]: item for item in resolved_plan["composition"]["instances"]}
    oa_pose, mr_pose = (RigidTransform.from_contract(instances[key]["transform"]) for key in (oa_id, mr_id))
    oa_to_mr = relative_transform(oa_pose, mr_pose)
    identity = [[1, 0, 0], [0, 1, 0], [0, 0, 1]]
    # Match the public rigid-transform orthogonality roundoff scale; this is
    # representation error, not an additional physical orientation tolerance.
    if any(not math.isclose(oa_to_mr.rotation[i][j], identity[i][j], rel_tol=0, abs_tol=1e-12)
           for i in range(3) for j in range(3)):
        raise ModelContractError("current OA/MR renderer requires identity relative rotation")
    oa_translation = oa_to_mr.translation_mm
    oa_port = components[oa_id]["ports"]["axial_exit"]
    provider_exit = float(domain["local_exit_z_mm"])
    frame = components[oa_id]["local_frame_id"]
    if frame == "orthogonal_accelerator_exit_origin_v1":
        expected_center = [0.0, 0.0, 0.0]
        # The public recipe pose is mechanical; the renderer consumes the
        # frozen provider PA projection. Relative rotation is identity above.
        oa_translation = (oa_translation[0], oa_translation[1], oa_translation[2]-provider_exit)
    elif frame == "accelerator_centered_transverse_local_z_mm":
        expected_center = [0.0, 0.0, provider_exit]
    else:
        raise ModelContractError("unsupported OA component coordinate frame")
    if oa_port["center_mm"] != expected_center or oa_port["outward_normal"] != [0, 0, -1]:
        raise ModelContractError("composition OA axial exit differs from provider local exit")
    unsupported = selected - {oa_id, mr_id}
    if unsupported:
        raise ModelContractError("current OA/MR renderer cannot consume extra selected component instances")
    return {
        "oa_instance_id": oa_id,
        "mr_instance_id": mr_id,
        "oa_translation_mm": oa_translation,
        "exit_project_mm": oa_to_mr.transform_position(FramedPosition(
            oa_pose.from_frame_id, tuple(oa_port["center_mm"]))).coordinates_mm,
        "resolved_plan": resolved_plan,
    }



class FocusHandoffError(ValueError):
    """The accepted OA field/release cannot substantiate the MR handoff."""


def project_accepted_focus_to_mr(campaign,plan,analysis):
    """Preserve the measured OA energy and birth geometry at the MR boundary."""
    hard_gate=analysis.get('hard_gate')
    assessment=analysis.get('exit_energy_assessment')
    if (analysis.get('schema_version')!=2 or analysis.get('role')!='orthogonal_accelerator_component_focus_analysis'
            or analysis.get('status')!='candidate_complete' or not isinstance(hard_gate,dict)
            or not all(hard_gate.get(name) is True for name in ('complete_transport_passed','exit_slow_energy_passed',
                'exit_axial_energy_passed','exit_transverse_energy_passed','exit_transverse_velocity_bias_passed'))
            or not isinstance(assessment,dict) or assessment.get('passed') is not True):
        raise FocusHandoffError('selected provider flight does not substantiate the exit-energy acceptance')
    try:
        target_energy = float(assessment["target_axial_energy_per_charge_v"])
        tolerances = assessment["tolerances"]
        center_energy = assessment["center_particle"]
        cohort_energy = assessment["cohort"]
        required_numbers = (
            target_energy,
            float(tolerances["maximum_exit_slow_energy_error_per_charge_v"]),
            float(tolerances["maximum_exit_axial_energy_error_per_charge_v"]),
            float(tolerances["maximum_exit_transverse_energy_error_per_charge_v"]),
            float(tolerances["maximum_exit_transverse_velocity_bias_mm_per_us"]),
            float(center_energy["measured_exit_slow_energy_per_charge_v"]),
            float(center_energy["slow_energy_residual_per_charge_v"]),
            float(center_energy["measured_exit_axial_energy_per_charge_v"]),
            float(center_energy["axial_energy_residual_per_charge_v"]),
            float(center_energy["measured_exit_transverse_energy_per_charge_v"]),
            float(center_energy["transverse_energy_residual_per_charge_v"]),
            float(center_energy["delta_x_mm"]),
            float(center_energy["delta_vx_mm_per_us"]),
            float(cohort_energy["maximum_absolute_slow_energy_residual_per_charge_v"]),
            float(cohort_energy["maximum_absolute_axial_energy_residual_per_charge_v"]),
            float(cohort_energy["maximum_absolute_transverse_energy_residual_per_charge_v"]),
            float(cohort_energy["mean_delta_x_mm"]),
            float(cohort_energy["mean_delta_vx_mm_per_us"]),
        )
    except (KeyError, TypeError, ValueError) as error:
        raise FocusHandoffError("provider exit-energy assessment is incomplete") from error
    if not all(math.isfinite(value) for value in required_numbers):
        raise FocusHandoffError("provider exit-energy assessment contains a non-finite value")
    if (center_energy.get("slow_energy_passed") is not True
            or center_energy.get("axial_energy_passed") is not True
            or center_energy.get("transverse_energy_passed") is not True
            or center_energy.get("transverse_velocity_bias_passed") is not True
            or cohort_energy.get("slow_energy_passed") is not True
            or cohort_energy.get("axial_energy_passed") is not True
            or cohort_energy.get("transverse_energy_passed") is not True
            or cohort_energy.get("transverse_velocity_bias_passed") is not True):
        raise FocusHandoffError("provider exit-energy assessment does not pass its center and cohort gates")
    point = campaign.get("operating_point", {})
    voltages = point.get("electrode_voltages_v")
    layout = plan.get("layout", {})
    try:
        electrode_count = 4 + int(layout["ring_count"])
    except (KeyError, TypeError, ValueError) as error:
        raise FocusHandoffError("provider plan lacks its ring count") from error
    if plan.get("electrode_count") != electrode_count:
        raise FocusHandoffError("provider plan electrode count differs from its profile layout")
    if not isinstance(voltages, list) or len(voltages) != electrode_count:
        raise FocusHandoffError("provider campaign voltage count differs from its profile layout")
    try:
        endpoint = [float(value) for value in voltages[1:4]]
        rings = [float(value) for value in voltages[4:]]
        gap_1, gap_2 = float(layout["gap_1_mm"]), float(layout["gap_2_mm"])
        release = float(plan["theory_seed"]["release_position_from_repeller_mm"])
        aperture_y = float(layout["aperture_height_y_mm"])
        theory_seed = plan["theory_seed"]
        target = float(theory_seed["nominal_energy_per_charge_v"] if "nominal_energy_per_charge_v" in theory_seed
                       else campaign["operating_point"]["final_energy_per_charge_v"])
        correction = float(point["finite_3d_gain_correction_v"])
        instance_center_y = float(point["instance_center_y_mm"])
        release_spec = campaign["release_spec"]
        release_center_y = float(release_spec["geometry"]["center_mm"][1])
        species = release_spec["species"]
        sampling = release_spec["sampling"]
        charge = float(species["charge_state"])
        slow_center = float(sampling["kinetic_energy"]["center_ev"]) / abs(charge)
        slow_width = float(sampling["kinetic_energy"]["full_width_ev"]) / abs(charge)
        mass = float(species["mass_amu"])
        direction = [float(value) for value in sampling["nominal_direction"]]
        geometry = release_spec["geometry"]
        release_geometry = {
            "shape": geometry["shape"], "center_mm": [float(value) for value in geometry["center_mm"]],
            "axis": geometry["axis"], "radius_mm": float(geometry["radius_mm"]),
            "height_mm": float(geometry["height_mm"]),
        }
        angular_width = float(sampling["angular_full_width_deg"])
    except (KeyError, TypeError, ValueError) as error:
        raise FocusHandoffError("provider plan lacks the MR runtime projection") from error
    if (charge == 0.0 or mass <= 0.0 or slow_width < 0.0 or len(direction) != 3
            or not all(math.isfinite(value) for value in (
                correction, instance_center_y, release_center_y, slow_center, slow_width, mass, charge,
                angular_width, release_geometry["radius_mm"], release_geometry["height_mm"],
                *direction, *release_geometry["center_mm"],
            ))):
        raise FocusHandoffError("accepted provider release is invalid")
    if not math.isclose(target, target_energy, rel_tol=0.0, abs_tol=1.0e-12):
        raise FocusHandoffError("provider exit-energy target differs from the runtime projection")
    return {
            "energy_per_charge_v": target + correction,
            "target_axial_energy_per_charge_v": target,
            "finite_3d_gain_correction_v": correction,
            "required_source_y_offset_from_accelerator_axis_mm": release_center_y - instance_center_y,
            "accepted_release": {
                "slow_energy_center_per_charge_v": slow_center,
                "slow_energy_full_width_per_charge_v": slow_width,
                "mass_th": mass,
                "charge_e": charge,
                "nominal_direction": direction,
                "angular_full_width_deg": angular_width,
                "geometry": release_geometry,
            },
            "provider_exit_energy_acceptance": assessment,
            "endpoint_voltages_v": endpoint,
            "ring_voltages_v": rings,
            "geometry": {"acceleration_direction": "-z", "gap_1_mm": gap_1, "gap_2_mm": gap_2,
                         "ring_count": electrode_count - 4,
                         "repeller_to_exit_mm": gap_1 + gap_2,
                         "release_position_in_gap_1_mm": release,
                         "aperture_height_y_mm": aperture_y,
                         "geometry_profile_id": plan.get("geometry_profile_id")},
        }
