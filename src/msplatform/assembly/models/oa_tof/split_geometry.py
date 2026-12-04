"""Admit canonical independent OA/TOF and RF mechanical facts before encoding."""
from __future__ import annotations
import copy
from collections.abc import Mapping
from msplatform.assembly.model import Assembly
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.assembly.models.oa_tof.frontend import split_frontend_instances
from msplatform.assembly.models.oa_tof.mechanical_contacts import multipole_face_sections, require_separate_face_conductors
from msplatform.components.catalog import resolved_multipole_connection_facts
from msplatform.components.registry import component_descriptor
from msplatform.contracts.rigid_transform import RigidTransform, relative_transform
from msplatform.contracts.split_geometry import SplitGeometryFacts


def _rf_chain(plan, rf, oa):
    selected = set(rf) | {oa}
    edges = [edge for edge in plan['composition']['connections']
             if edge['upstream']['instance_id'] in selected and edge['downstream']['instance_id'] in selected]
    if len(edges) != len(rf):
        raise ValueError('split RF requires one complete monolithic mechanical chain to OA')
    outgoing, incoming = {}, set()
    for edge in edges:
        up, down = edge['upstream'], edge['downstream']
        target = down['instance_id']
        if (up['instance_id'] not in rf or up['port_id'] != 'mechanical_exit'
                or target not in selected or down['port_id'] != ('side_entry' if target == oa else 'mechanical_entrance')
                or edge['coupling_mode'] != 'monolithic_joint_solve' or edge['gap_mm'] < 0
                or up['instance_id'] in outgoing or target in incoming):
            raise ValueError('split RF requires a nonbranching monolithic mechanical chain to OA')
        outgoing[up['instance_id']] = edge
        incoming.add(target)
    heads = set(rf) - incoming
    if len(heads) != 1:
        raise ValueError('split RF chain must have exactly one upstream head')
    order, current = [], heads.pop()
    while current != oa and current not in order:
        order.append(current)
        current = outgoing[current]['downstream']['instance_id']
    if current != oa or set(order) != set(rf):
        raise ValueError('split RF chain must terminate at its actual OA side entry')
    return tuple(order), outgoing


def admit_split_geometry_facts(assembly) -> SplitGeometryFacts:
    if isinstance(assembly, Assembly):
        plan = assembly.composition_plan
        assembly = dict(composition_plan=plan, components_resolved={name:assembly.components_resolved[name] for name in plan["scope"]["instance_ids"]})
    if not isinstance(assembly, Mapping) or set(assembly) != {"composition_plan", "components_resolved"}:
        raise ValueError("split geometry requires plan and resolved components")
    plan = copy.deepcopy(assembly["composition_plan"])
    if {k:v for k,v in plan.items() if k != "input_files"} != compile_assembly_layout(plan["composition"],plan["components"],local_scope=plan.get("local_scope")):
        raise ValueError("split composition plan differs from canonical layout")
    rf, oa, tof = split_frontend_instances(plan)
    components = copy.deepcopy(assembly["components_resolved"])
    if not isinstance(components, Mapping) or set(components) != {oa,tof,*rf}:
        raise ValueError("split provider snapshots must exactly cover the selected components")
    oa_design = components[oa]
    if oa_design.get("role") != "instrument_sectioned_accelerator_mechanics_projection":
        raise ValueError("split OA requires the validated instrument mechanical projection")
    source = dict(schema_version=oa_design["source_schema_version"],role=oa_design["source_role"],producer=oa_design["producer"],frame_id="oatof_global",geometry=copy.deepcopy(oa_design["geometry"]))
    oa_provider = component_descriptor(plan["components"][oa]["component_id"])
    tof_provider = component_descriptor(plan["components"][tof]["component_id"])
    for name, actual in ((oa, oa_provider.resolve({"instrument_geometry": source}, None)),
                         (tof, tof_provider.resolve(components[tof], None))):
        if actual != (components[name], plan["components"][name]):
            raise ValueError(f"{name}: resolved component differs from its mechanical interface")
    members = tuple(oa_provider.members(oa_design, plan["components"][oa]))
    poses = {row["instance_id"]:row["transform"] for row in plan["composition"]["instances"]}
    relatives, topologies, bounds, drives, opening = {}, {}, {}, {}, None
    if rf:
        rf, chain = _rf_chain(plan, rf, oa)
        relatives = {name: relative_transform(RigidTransform.from_contract(poses[name]),
                                               RigidTransform.from_contract(poses[oa])) for name in rf}
        port = plan["components"][oa]["ports"]["side_entry"]
        opening = dict(center_mm=port["center_mm"], width_mm=port["cross_section"]["width_mm"],
                       height_mm=port["cross_section"]["height_mm"])
        contacts = {name: edge["downstream"]["instance_id"] for name, edge in chain.items() if edge["gap_mm"] == 0}
        candidates = set(contacts.values())
        surfaces = {}
        for name in rf:
            sides = tuple(side for side, selected in (("entrance", candidates), ("exit", contacts)) if name in selected)
            facts = resolved_multipole_connection_facts(components[name], plan["components"][name], sides=sides)
            topologies[name], bounds[name], drives[name] = facts["topology"], facts["bounds"], facts["drive"]
            surfaces[name] = {side: multipole_face_sections(sections, relatives[name])
                              for side, sections in facts["faces"].items()}
        for name, target in contacts.items():
            entrance = None if target == oa else surfaces[target]["entrance"]
            require_separate_face_conductors(name, surfaces[name]["exit"], target, entrance, oa_design["geometry"], opening)
    return SplitGeometryFacts(dict(plan=plan, components=components, rf=rf, oa=oa, tof=tof, members=members,
                                   poses=poses, relatives=relatives, rf_topologies=topologies, rf_bounds=bounds,
                                   opening=opening, rf_drives=drives))


def split_geometry_facts_if_selected(assembly):
    """Admit this physical family only; other existing capability scopes need no facts."""
    if not isinstance(assembly, (Assembly, Mapping)):
        return None
    plan = assembly.composition_plan if isinstance(assembly, Assembly) else assembly.get("composition_plan", {})
    selected = plan.get("scope", {}).get("instance_ids", [])
    projects = {plan.get("components", {}).get(name, {}).get("component_id") for name in selected}
    if {"orthogonal_accelerator", "single_reflection_tof"} <= projects:
        return admit_split_geometry_facts(assembly)
    return None
