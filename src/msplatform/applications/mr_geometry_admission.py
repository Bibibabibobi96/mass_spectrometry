"""Admit canonical MR-connected geometry before SIMION lowering."""
from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from msplatform.adapters.simion.model_types import CompiledSimionGeometry
from msplatform.adapters.simion.mr_compiler import render_complete_mr_geometry
from msplatform.adapters.simion.oa_compiler import compile_independent_accelerators
from msplatform.adapters.simion.rf_compiler import compile_independent_multipoles
from msplatform.assembly.model import Assembly
from msplatform.assembly.resolve_assembly import compile_assembly_layout
from msplatform.components.geometry_members import assembly_geometry_members
from msplatform.components.orthogonal_accelerator.geometry_members import iter_geometry_members
from msplatform.io.file_identity import canonical_json_sha256


def compile_admitted_mr_geometry(
    assembly: Assembly, *, numerics: Mapping[str, Any]
) -> CompiledSimionGeometry:
    """Compile selected canonical OA+MR physical content with explicit local grids.

    Numerical domains have keys ``oa``, ``analyzer`` and ``detector``, each
    with ``cell_mm_xyz`` and ``pa_bounds_mm``. Optional scientific-group maps
    are explicit per selected instance. Input positions are local mm; the
    original parent composition retains both full rigid poses. Unsupported mixes,
    stale designs, unmatched physical OA, and cropped domains fail closed.
    """
    if not isinstance(assembly, Assembly):
        raise TypeError("explicit canonical Assembly required")
    assembly = Assembly(assembly.composition_plan, assembly.components)
    if (
        not isinstance(numerics, Mapping)
        or "domains" not in numerics
        or set(numerics) - {"domains", "electrode_group_native_ids"}
    ):
        raise ValueError(
            "OA–MR geometry requires explicit domains and optional mappings"
        )
    plan = assembly.composition_plan
    selected = plan["scope"]["instance_ids"]
    components = assembly.components_resolved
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
    oa_id, mr_id = (ip if is_ip else oa)[0], mr[0]
    oa_design = components[oa_id]
    mr_design = components[mr_id]
    edges = [
        e
        for e in plan["composition"]["connections"]
        if e["connection_id"] in plan["scope"]["connection_ids"]
        and e["upstream"] == {"instance_id": oa_id, "port_id": "extraction_exit" if is_ip else "axial_exit"}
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
                    and e['downstream'] == {'instance_id':oa_id,'port_id':'guide_inlet'}]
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
    if not is_ip and iter_geometry_members(oa_design) != iter_geometry_members(
        mr_design["accelerator_component_geometry"]
    ):
        raise ValueError(
            "selected canonical OA mechanics differ from MR matching authority"
        )
    domains = numerics["domains"]
    expected_domains = {'ip' if is_ip else 'oa','analyzer','detector'}
    if rf: expected_domains.add('multipole')
    if not isinstance(domains, Mapping) or set(domains) != expected_domains:
        raise ValueError("exact OA, analyzer and detector domains required")
    mappings = numerics.get("electrode_group_native_ids", {})
    if not isinstance(mappings, Mapping) or set(mappings) - set(selected):
        raise ValueError("native mappings name unselected component")
    rf_id = rf[0] if rf else None
    local_assets = {}
    local_specs = []
    if not is_ip:
        local_specs.append((
            oa_id, "oa", "OA geometry asset within selected OA–MR assembly", compile_independent_accelerators
        ))
    if rf_id is not None:
        local_specs.append((
            rf_id, "multipole", "RF geometry asset within selected RF–IP–MR assembly", compile_independent_multipoles
        ))
    for instance, domain, scope_name, render in local_specs:
        local_plan = compile_assembly_layout(
            plan["composition"], plan["components"], local_scope={
                "instance_ids": [instance],
                "research_scope": scope_name,
                "boundary_assumptions": "Geometry asset only; no field boundary or coupling is asserted",
            })
        local_numerics = {"component_domains": {instance: copy.deepcopy(domains[domain])}}
        if instance in mappings:
            local_numerics["electrode_group_native_ids"] = {instance: copy.deepcopy(mappings[instance])}
        local_assets[instance] = render(
            {"composition_plan": local_plan, "components_resolved": {instance: components[instance]}},
            numerics=local_numerics, canonical_plan=local_plan,
        )
    member_rows = assembly_geometry_members(
        dict(composition_plan=plan, components_resolved=components, components_source=assembly.components_source)
    ) if is_ip else ()
    upstream_members = ([row for row in member_rows if row["instance_id"] == oa_id]
                        if is_ip else list(iter_geometry_members(oa_design)))
    rf_members = [row for row in member_rows if row["instance_id"] == rf_id] if rf_id is not None else []
    group_roles = {
        instance: {row["electrode_group_id"]: row["role"] for row in plan["components"][instance]["component_electrodes"]}
        for instance in ([mr_id] + ([oa_id] if is_ip else []) + ([rf_id] if rf_id is not None else []))
    }
    identities = {
        name: {
            "resolved_content_sha256": canonical_json_sha256(components[name]).lower(),
            "component_interface_sha256": canonical_json_sha256(plan["components"][name]).lower(),
        }
        for name in selected
    }
    if is_ip:
        for name in selected:
            identities[name]['source_content_sha256'] = canonical_json_sha256(assembly.components[name].source_design).lower()
    return render_complete_mr_geometry(
        plan=plan, components=components, oa_id=oa_id, mr_id=mr_id, rf_id=rf_id,
        poses=poses, contract=assembly.components[mr_id].source_design["contract"],
        group_roles=group_roles, identities=identities, domains=domains, mappings=mappings,
        upstream_members=upstream_members, rf_members=rf_members,
        oa_geometry=local_assets.get(oa_id), rf_geometry=local_assets.get(rf_id),
    )
