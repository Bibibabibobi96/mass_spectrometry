"""Validate one direct local-to-assembly pose per provider component.

No pose is inferred from a neighbouring component. Ports are transformed once
into the declared assembly frame; connection checks compare those world surfaces.
"""
from __future__ import annotations

import copy
from collections.abc import Mapping
import math
from typing import Any

from msplatform.contracts import machine_contracts
from msplatform.contracts.machine_contracts import ContractError, validate_schema
from msplatform.contracts.rigid_transform import FramedPosition, FramedVector, RigidTransform
from .containment import check_containments, validate_envelopes, validate_layout_connectivity


def _finite(value: Any) -> None:
    if isinstance(value, dict):
        for item in value.values():
            _finite(item)
    elif isinstance(value, list):
        for item in value:
            _finite(item)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ContractError("assembly input must contain finite numbers")


def validate_component_geometry_interface(interface: dict) -> int:
    """Validate an explicitly versioned provider interface, without conversion."""
    if not isinstance(interface, dict) or type(interface.get("schema_version")) is not int:
        raise ContractError("component interface requires an explicit integer schema version")
    version = interface["schema_version"]
    schemas = {1: "component_geometry_interface.schema.json", 2: "component_geometry_interface_v2.schema.json",
               3: "component_geometry_interface_v3.schema.json", 4: "component_geometry_interface_v4.schema.json",
               5: "component_geometry_interface_v5.schema.json"}
    if version not in schemas:
        raise ContractError("unsupported component interface version")
    validate_schema(interface, schemas[version])
    _finite(interface)
    if version == 4 or (version == 5 and "material_bounds_mm" in interface):
        validate_envelopes(interface)
    key = "electrode_group_id" if version >= 3 else "component_electrode_id"
    ids = [row[key] for row in interface["component_electrodes"]]
    if len(ids) != len(set(ids)):
        raise ContractError("component physical electrode identities are not unique")
    return version


def _dot(left: list | tuple, right: list | tuple) -> float:
    return sum(a * b for a, b in zip(left, right, strict=True))


def _port_in_assembly(interface: dict, pose: RigidTransform, port_id: str) -> tuple:
    if port_id not in interface["ports"]:
        raise ContractError(f"component omits mechanical port: {port_id}")
    port = interface["ports"][port_id]
    normal = port["outward_normal"]
    # Unit-vector validity uses the shared plane/rotation roundoff scale; it
    # cannot be disabled by increasing a physical mating tolerance.
    if not math.isclose(_dot(normal, normal), 1, rel_tol=0, abs_tol=1e-12):
        raise ContractError("component port normal must be a unit vector")
    section = port["cross_section"]
    if section["shape"] == "rectangle":
        width, height = section["width_axis"], section["height_axis"]
        if any(abs(value) > 1e-12 for value in (
            _dot(width, width) - 1, _dot(height, height) - 1,
            _dot(width, height), _dot(width, normal), _dot(height, normal),
        )):
            raise ContractError("component cross-section axes must be orthonormal in the port plane")
    center = pose.transform_position(FramedPosition(pose.from_frame_id, port["center_mm"]))
    direction = pose.transform_vector(FramedVector(pose.from_frame_id, normal))
    return center.coordinates_mm, direction.components


def _check_connection(edge: dict, interfaces: dict, poses: dict, composition: dict) -> dict:
    upstream, downstream = edge["upstream"], edge["downstream"]
    first, second = upstream["instance_id"], downstream["instance_id"]
    if first == second or first not in poses or second not in poses:
        raise ContractError("assembly connection must select two distinct known instances")
    up_center, up_normal = _port_in_assembly(interfaces[first], poses[first], upstream["port_id"])
    down_center, down_normal = _port_in_assembly(interfaces[second], poses[second], downstream["port_id"])
    if math.dist(up_normal, tuple(-value for value in down_normal)) > 2 * math.sin(composition["angular_tolerance_rad"] / 2):
        raise ContractError(
            f"{edge['connection_id']}: assembly mating surface normals are not opposed; "
            f"{first}.{upstream['port_id']}={up_normal}, {second}.{downstream['port_id']}={down_normal}"
        )
    # Axial gap and intentional transverse separation are independent.
    offset = edge.get("transverse_offset_mm", (0.0, 0.0, 0.0))
    if abs(_dot(offset, up_normal)) > 1e-12 * max(1.0, math.hypot(*offset)):
        raise ContractError(f"{edge['connection_id']}: transverse offset must lie in the upstream face plane")
    expected_down = tuple(center + edge["gap_mm"] * normal + shifted
                          for center, normal, shifted in zip(up_center, up_normal, offset, strict=True))
    if math.dist(expected_down, down_center) > composition["position_tolerance_mm"]:
        raise ContractError(
            f"{edge['connection_id']}: assembly mating faces differ from the declared gap or alignment; "
            f"{first}.{upstream['port_id']}={up_center}, outward_normal={up_normal}, "
            f"gap_mm={edge['gap_mm']}, expected {second}.{downstream['port_id']}={expected_down}, "
            f"actual={down_center} in {composition['assembly_frame_id']}"
        )
    return {
        "connection_id": edge["connection_id"],
        "upstream_center_mm": list(up_center),
        "downstream_center_mm": list(down_center),
        "upstream_outward_normal": list(up_normal),
        "downstream_outward_normal": list(down_normal),
        "gap_mm": _dot(tuple(b - a for a, b in zip(up_center, down_center, strict=True)), up_normal),
    }


def _layout_facts(
    composition: dict, components: dict[str, dict], *, enclosure_layout: bool,
    local_scope: dict | None = None, historical: bool = False,
) -> dict[str, Any]:
    """Compute geometry facts shared by current construction and sealed old reads."""
    _finite(composition)
    _finite(components)
    instances = {item["instance_id"]: item for item in composition["instances"]}
    if len(instances) != len(composition["instances"]):
        raise ContractError("duplicate assembly instance_id")
    if set(components) != set(instances):
        raise ContractError(
            "assembly provider outputs differ from composition instances: "
            f"missing={sorted(instances.keys() - components.keys())}, "
            f"unexpected={sorted(components.keys() - instances.keys())}"
        )
    poses = {}
    versions = {validate_component_geometry_interface(interface) for interface in components.values()}
    if not historical:
        if versions != {5}:
            raise ContractError("current assembly requires component interfaces version 5")
    elif enclosure_layout:
        if not versions <= {3, 4}:
            raise ContractError("enclosure layout requires group-identity interfaces version3/4")
    elif len(versions) != 1 or next(iter(versions)) not in (1, 2, 3):
        raise ContractError("assembly requires one explicit supported component interface version")
    for instance_id, item in instances.items():
        interface = components[instance_id]
        identity_key = "project_id" if historical else "component_id"
        if interface[identity_key] != item[identity_key]:
            raise ContractError(
                f"{instance_id}: composition component={item[identity_key]}, "
                f"provider component={interface[identity_key]}"
            )
        try:
            pose = RigidTransform.from_contract(item["transform"])
        except ValueError as exc:
            raise ContractError(f"invalid assembly rigid transform: {exc}") from exc
        if pose.from_frame_id != interface["local_frame_id"] or pose.to_frame_id != composition["assembly_frame_id"]:
            raise ContractError("assembly pose must map the provider local frame directly to the assembly frame")
        poses[instance_id] = pose
    seen = set()
    checks = []
    for edge in sorted(composition["connections"], key=lambda item: item["connection_id"]):
        if edge["connection_id"] in seen:
            raise ContractError("duplicate assembly connection_id")
        seen.add(edge["connection_id"])
        checks.append(_check_connection(edge, components, poses, composition))
    containment_checks = check_containments(composition, components, poses) if enclosure_layout else []
    if enclosure_layout and (historical or composition["containments"]):
        validate_layout_connectivity(composition)
    selected = list(instances)
    if local_scope is not None:
        if (not isinstance(local_scope, dict)
                or not isinstance(local_scope.get("instance_ids"), list)
                or not all(isinstance(item, str) for item in local_scope["instance_ids"])):
            raise ContractError("local_scope.instance_ids must be an explicit list of instance IDs")
        requested = local_scope["instance_ids"]
        if not requested or len(requested) != len(set(requested)):
            raise ContractError("local_scope.instance_ids must be nonempty and unique")
        unknown = set(requested) - instances.keys()
        if unknown:
            raise ContractError(f"local_scope selects unknown instances: {sorted(unknown)}")
        selected = [instance_id for instance_id in instances if instance_id in requested]
    selected_ids = set(selected)
    internal, boundary = [], []
    for edge in sorted(composition["connections"], key=lambda item: item["connection_id"]):
        included = sum(endpoint["instance_id"] in selected_ids
                       for endpoint in (edge["upstream"], edge["downstream"]))
        if included == 2:
            internal.append(edge["connection_id"])
        elif included == 1:
            boundary.append(edge["connection_id"])
    plan = {
        "role": "integration_composition_plan_do_not_edit" if historical else "assembly_composition_plan",
        ("integration_id" if historical else "assembly_definition_id"):
            composition["integration_id" if historical else "assembly_definition_id"],
        "stage": "layout_only",
        "assembly_frame_id": composition["assembly_frame_id"],
        "components": copy.deepcopy(components),
        "connection_checks": checks,
        "scope": {"kind": "full" if local_scope is None else "local",
                  "instance_ids": selected, "connection_ids": internal,
                  "boundary_connection_ids": boundary},
    }
    if enclosure_layout:
        plan["containment_checks"] = containment_checks
        plan["scope"]["containment_ids"] = []
        plan["scope"]["boundary_containment_ids"] = []
        for relation in sorted(composition["containments"], key=lambda row: row["relation_id"]):
            included = sum(relation[key] in selected_ids for key in ("container_instance_id", "contained_instance_id"))
            if included:
                key = "containment_ids" if included == 2 else "boundary_containment_ids"
                plan["scope"][key].append(relation["relation_id"])
    if local_scope is not None:
        plan["local_scope"] = copy.deepcopy(local_scope)
    return plan


def compile_assembly_layout(
    composition: dict, components: dict[str, dict], *, local_scope: dict | None = None,
) -> dict[str, Any]:
    """Compile current composition v5 into composition plan v9."""
    validate_schema(composition, "assembly_composition_authoring.schema.json")
    enclosure_layout = True
    if composition["containments"] and any(edge["coupling_mode"] == "field_overlap" for edge in composition["connections"]):
        raise ContractError("field overlap with containment is not an admitted composition")
    plan = _layout_facts(composition, components, enclosure_layout=enclosure_layout, local_scope=local_scope)
    plan.update(schema_version=9, composition=copy.deepcopy(composition))
    machine_contracts.validate_composition_plan_contract(plan)
    return plan


def read_historical_assembly_plan(plan: dict) -> dict:
    """Validate and return exact sealed plan3–8 data without issuing current inputs.

    Callers must authenticate the containing immutable source before this read.
    This is not a constructor, author migration, or execution admission API.
    """
    if not isinstance(plan, dict) or type(plan.get("schema_version")) is not int:
        raise ContractError("historical assembly plan requires an explicit version")
    version = plan['schema_version']
    if version not in (3, 4, 5, 6, 7, 8):
        raise ContractError("historical assembly reader requires plan version 3 through 8")
    validate_schema(plan, {3: 'composition_plan.schema.json', 4: 'composition_plan_v4.schema.json',
                          5: 'composition_plan_v5.schema.json', 6: 'composition_plan_v6.schema.json',
                          7: 'composition_plan_v7.schema.json', 8: 'composition_plan_v8.schema.json'}[version])
    if version in (7, 8):
        authored = plan['composition']
        validate_schema(authored, f'assembly_composition_v{3 if version == 7 else 4}.schema.json')
        expected = _layout_facts(authored, plan['components'], enclosure_layout=version == 8,
                                 local_scope=plan.get('local_scope'), historical=True)
        expected.update(schema_version=version, composition=copy.deepcopy(authored))
    else:
        authored = plan['recipe']
        validate_schema(authored, 'assembly_recipe_v2.schema.json' if version == 6 else 'assembly_recipe.schema.json')
        expected = _layout_facts(authored, plan['components'], enclosure_layout=version == 6,
                                 local_scope=plan.get('local_scope'), historical=True)
        component_version = next(iter(plan['components'].values()))['schema_version']
        expected_version = 6 if version == 6 else {1: 3, 2: 4, 3: 5}[component_version]
        expected.update(schema_version=expected_version, recipe=copy.deepcopy(authored), recipe_id=authored['recipe_id'])
    if {key: value for key, value in plan.items() if key != 'input_files'} != expected:
        raise ContractError("historical assembly plan differs from its frozen geometry facts")
    return copy.deepcopy(plan)


def assembly_geometry_members(assembly: Mapping[str, Any]) -> tuple[dict, ...]:
    """Resolve complete members and retain each explicit local-to-Assembly pose."""
    from msplatform.components.geometry_members import project_provider_members
    from msplatform.components.registry import component_descriptor

    if not isinstance(assembly, Mapping) or set(assembly) != {'composition_plan', 'components_resolved', 'components_source'}:
        raise ValueError('complete Assembly snapshot with component sources required')
    plan, components = assembly['composition_plan'], assembly['components_resolved']
    sources = assembly['components_source']
    machine_contracts.validate_composition_plan_contract(plan)
    selected = plan['scope']['instance_ids']
    if not selected or set(plan['components']) != set(components) or set(sources) != set(components):
        raise ValueError('complete parent Assembly source/resolved coverage differs')
    if compile_assembly_layout(plan['composition'], plan['components'], local_scope=plan.get('local_scope')) != plan:
        raise ValueError('CAD Assembly plan differs from its canonical parent layout')
    poses = {row['instance_id']: row['transform'] for row in plan['composition']['instances']}
    result = []
    for instance in selected:
        interface = plan['components'][instance]
        resolved = components[instance]
        result.extend(project_provider_members(instance, interface, resolved, sources[instance], poses[instance]))
    for instance in selected:
        descriptor = component_descriptor(plan['components'][instance]['component_id'])
        if descriptor.validate_connections is not None:
            arguments = copy.deepcopy((plan, components, sources, poses))
            descriptor.validate_connections(instance, *arguments)
            if arguments != (plan, components, sources, poses):
                raise ValueError('provider connection validation mutated its source')
    return tuple(result)


def read_current_assembly_plan(plan: dict) -> dict:
    """Admit current embedded layout facts without reopening their author paths."""
    machine_contracts.validate_composition_plan_contract(plan)
    expected = compile_assembly_layout(plan["composition"], plan["components"], local_scope=plan.get("local_scope"))
    if "input_files" in plan:
        expected["input_files"] = plan["input_files"]
    if plan != expected:
        raise ContractError("assembly plan differs from its frozen direct inputs")
    return copy.deepcopy(plan)


def derive_assembly_scope(parent_plan: dict, *, local_scope: dict | None = None) -> dict:
    """Validate a frozen full parent and derive its explicitly selected scope.

    Embedded composition/components are the authority after freezing. Optional
    input_files records describe provenance; their mutable paths are not read.
    File identity verification belongs to the caller's freezing boundary.
    """
    machine_contracts.validate_composition_plan_contract(parent_plan)
    full = compile_assembly_layout(parent_plan["composition"], parent_plan["components"])
    if {key: value for key, value in parent_plan.items() if key != "input_files"} != full:
        raise ContractError("parent composition plan differs from its frozen full assembly inputs")
    return (compile_assembly_layout(full["composition"], full["components"], local_scope=local_scope)
            if local_scope is not None else full)
