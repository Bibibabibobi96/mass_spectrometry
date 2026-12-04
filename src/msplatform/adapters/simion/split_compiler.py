"""SIMION projection of explicitly independent OA and single-reflection TOF."""
from __future__ import annotations

import copy
import math
from collections.abc import Mapping

from msplatform.io.file_identity import canonical_json_sha256
from msplatform.contracts.split_geometry import SplitGeometryFacts
from msplatform.adapters.simion.model_types import CompiledSimionGeometry
from msplatform.adapters.simion.downstream import compile_downstream_specs, split_downstream_targets
from msplatform.adapters.simion.gem_domain import _numerical_box, render_frontend_domain
from msplatform.contracts.transport_interface import normalize_cell_mm_xyz
from .oa_compiler import _samples
from msplatform.adapters.simion.accelerator_renderer import render_accelerator_local_geometry
from msplatform.adapters.simion.rf_electrode_mapping import SIMION_MAX_ADJUSTABLE_ELECTRODE_ID
from msplatform.adapters.simion.tof_geometry import resolve_split_physical_geometry


def _fixed_domains(authors):
    if not isinstance(authors, Mapping) or not {'parent'} <= set(authors) <= {'parent', 'entrance_refinement'}:
        raise ValueError('split domains require parent and optional entrance_refinement')
    domains = {}
    for name in ('parent', 'entrance_refinement'):
        if name not in authors:
            continue
        author = authors[name]
        required = {'cell_mm_xyz', 'pa_bounds_mm'} | ({'guard_cells'} if name != 'parent' else set())
        if not isinstance(author, Mapping) or set(author) != required:
            raise ValueError(name + ': explicit cells, bounds and fine guard_cells required')
        cells = normalize_cell_mm_xyz(author['cell_mm_xyz'])
        bounds, dimensions = _numerical_box(author['pa_bounds_mm'], cells)
        domain = dict(dimensions=dimensions, cell_mm_xyz=cells,
            instance_origin_mm={axis: bounds[axis+'_min'] for axis in 'xyz'}, bounds_mm=bounds)
        if name != 'parent':
            parent = domains['parent']['bounds_mm']
            if any(bounds[a+'_min'] < parent[a+'_min'] or bounds[a+'_max'] > parent[a+'_max'] for a in 'xyz'):
                raise ValueError('entrance_refinement bounds must lie within parent')
            guard = author['guard_cells']
            if type(guard) is not int or guard < 1:
                raise ValueError('entrance_refinement guard_cells must be a positive integer')
            active = {a+'_'+end: bounds[a+'_'+end]+sign*guard*cells[a]
                      for a in 'xyz' for end,sign in (('min',1),('max',-1))}
            if any(active[a+'_min'] >= active[a+'_max'] for a in 'xyz'):
                raise ValueError('entrance_refinement guard leaves no active interior')
            domain.update(guard_cells=guard, active_bounds_mm=active)
        domains[name] = domain
    return domains


def _patch_oa_samples(members, mapping, domain):
    """Reselect actual square OA material intersecting a fixed active box."""
    from itertools import product
    from msplatform.components.shape_query import oa_witness_extent, oa_witness_contains
    from .oa_compiler import _lattice_witness
    guard, active = domain['guard_cells'], domain['active_bounds_mm']
    interior = dict(domain, dimensions={key: value-2*guard for key,value in domain['dimensions'].items()},
                    instance_origin_mm={a: active[a+'_min'] for a in 'xyz'})
    samples = []
    for member in members:
        shape = member['shape']
        bounds = oa_witness_extent(shape)
        clipped = [(max(lo,active[a+'_min']),min(hi,active[a+'_max']))
                   for a,(lo,hi) in zip('xyz',bounds,strict=True)]
        if any(lo>hi for lo,hi in clipped):
            continue
        cuts = [set(pair) for pair in clipped]
        def collect(part):
            if part['kind'] == 'difference':
                collect(part['base'])
                for tool in part['tools']: collect(tool)
            elif part['kind'] == 'union':
                for child in part['parts']: collect(child)
            elif part['kind'] == 'box':
                for axis,pair in enumerate(oa_witness_extent(part)):
                    cuts[axis].update(v for v in pair if clipped[axis][0]<=v<=clipped[axis][1])
            else:
                raise ValueError('fixed entrance refinement currently requires square OA members')
        collect(shape)
        candidates = []
        for values in cuts:
            values = sorted(values)
            candidates.append(values if len(values)==1 else [(a+b)/2 for a,b in zip(values,values[1:])])
        if not any(oa_witness_contains(shape,point) for point in product(*candidates)):
            continue
        witness = _lattice_witness(shape,interior)
        if witness is None:
            raise ValueError('intersecting OA member has no represented metal/sheet node: '+member['member_id'])
        samples.append(dict(label=member['member_id'],electrode_id=mapping[member['electrode_group_id']],
                            gu=[value+guard for value in witness]))
    return samples


def compile_split_geometry(facts: SplitGeometryFacts, *, numerics):
    """Encode explicitly admitted split physical facts; no provider dispatch."""
    if not isinstance(facts, SplitGeometryFacts):
        raise ValueError("split renderer requires upstream admitted physical facts")
    data = facts.document
    plan, components = data["plan"], data["components"]
    rf, oa, tof = data["rf"], data["oa"], data["tof"]
    oa_design, poses = components[oa], data["poses"]
    if any(poses[oa][key] != poses[tof][key] for key in ("rotation", "translation_mm")):
        raise ValueError("split OA and TOF require the same validated native pose")
    required = {"frontend_domains", "geometry_build", "detector_marker"}
    if not isinstance(numerics, Mapping) or not required <= set(numerics) or set(numerics) - required - {"electrode_group_native_ids"}:
        raise ValueError("split numerical inputs differ")
    domains = _fixed_domains(numerics['frontend_domains'])
    domain = domains['parent']
    cell, box = domain['cell_mm_xyz'], domain['bounds_mm']
    if 'entrance_refinement' in domains and not rf:
        raise ValueError('OA-only scope cannot use multipole entrance_refinement')
    members = data["members"]
    groups = list(dict.fromkeys(row["electrode_group_id"] for row in members))
    requested = numerics.get("electrode_group_native_ids")
    if requested is not None and (not isinstance(requested, Mapping) or set(requested) != {oa, *rf}):
        raise ValueError("split native frontend mapping must cover the OA instance")
    mapping = dict(zip(groups, range(1, len(groups) + 1), strict=True)) if requested is None else requested[oa]
    if (not isinstance(mapping, Mapping) or set(mapping) != set(groups)
            or any(type(value) is not int or not 1 <= value <= SIMION_MAX_ADJUSTABLE_ELECTRODE_ID for value in mapping.values())
            or len(set(mapping.values())) != len(mapping)):
        raise ValueError("split OA native labels must uniquely cover actual electrode groups")
    rf_bindings, rf_body = {}, []
    rf_samples = {name: [] for name in domains}
    if rf:
        from msplatform.adapters.simion.rf_geometry import RF_Z_TO_FRONTEND_X_ROTATION
        from msplatform.contracts.transport_interface import require_box_contains
        from msplatform.adapters.simion.rf_electrode_mapping import bind_admitted_electrode_groups
        from msplatform.adapters.simion.rf_geometry import render_physical_gem
        from msplatform.adapters.simion.gem_primitives import format_number
        relatives, opening = data["relatives"], data["opening"]
        for name in rf:
            relative = relatives[name]
            if relative.rotation != RF_Z_TO_FRONTEND_X_ROTATION:
                raise ValueError('split RF requires the validated native axis rotation')
            for domain_name, current_domain in domains.items():
                bounds = current_domain.get('active_bounds_mm', current_domain['bounds_mm'])
                local_low, local_high = data["rf_bounds"][name]
                tx, ty, tz = relative.translation_mm
                require_box_contains(bounds, (tx+local_low[2], ty+local_low[0], tz+local_low[1]),
                                     (tx+local_high[2], ty+local_high[0], tz+local_high[1]))
            topology = data["rf_topologies"][name]
            if requested is None:
                next_id = max([*mapping.values(), *(v for values in rf_bindings.values() for v in values.values())]) + 1
                native = {row["electrode_group_id"]: next_id + i for i, row in enumerate(topology)}
            else:
                native = requested[name]
            native = bind_admitted_electrode_groups(topology, native)
            if set(native.values()) & {*mapping.values(), *(v for values in rf_bindings.values() for v in values.values())}:
                raise ValueError("RF and OA native labels overlap in their shared field domain")
            rf_bindings[name] = native
            from .physical_samples import standalone_rf_samples
            translation = relative.translation_mm
            for domain_name, sample_domain in domains.items():
                axes = (("x", "y", 1), ("y", "z", 2), ("z", "x", 0))
                local_origin = {local: sample_domain["instance_origin_mm"][world] - translation[index]
                                for local, world, index in axes}
                local_cell = {local: sample_domain["cell_mm_xyz"][world] for local, world, _ in axes}
                local_dimensions = {"n" + local: sample_domain["dimensions"]["n" + world] for local, world, _ in axes}
                local_bounds = {local + "_" + edge: sample_domain["bounds_mm"][world + "_" + edge] - translation[index]
                                for local, world, index in axes for edge in ("min", "max")}
                local_domain = dict(instance_origin_mm=local_origin, cell_mm_xyz=local_cell,
                                    dimensions=local_dimensions, bounds_mm=local_bounds)
                for sample in standalone_rf_samples(components[name], native, local_domain, admitted_topology=topology):
                    if sample.get("metal"):
                        sample["gu"] = [sample["gu"][2], sample["gu"][0], sample["gu"][1]]
                        sample["label"] = name + ":" + sample["label"]
                        rf_samples[domain_name].append(sample)
            native_body = render_physical_gem(components[name], {"x": cell["y"], "y": cell["z"], "z": cell["x"]}, electrode_group_native_ids=native, admitted_topology=topology)
            rf_body.extend(["  locate(" + ",".join(format_number(v) for v in relative.translation_mm) + ",1,90,90,0) {", native_body.rstrip(), "  }"])
    from msplatform.components.shape_query import oa_witness_extent
    for member in members:
        for axis, (lo, hi) in zip("xyz", oa_witness_extent(member["shape"]), strict=True):
            lower, upper = box[axis + "_min"], box[axis + "_max"]
            # Same 32-ULP coordinate policy as components.shape_query's
            # ideal-plane comparison: this admits rounding, not physical gaps.
            tolerance = 32 * math.ulp(max(1., abs(lo), abs(hi), abs(lower), abs(upper)))
            if lo < lower - tolerance or hi > upper + tolerance:
                raise ValueError("split parent domain omits OA material")
    electrodes = {"grounded_shield_id": mapping["grounded_shield"],
        "accelerator_repeller_id": mapping["repeller"], "accelerator_grid1_id": mapping["intermediate_grid_1"],
        "accelerator_intermediate2_id": mapping["intermediate_grid_2"], "accelerator_grid2_id": mapping["exit_grid"],
        "accelerator_ring_ids": [mapping[f"ring_{index:04d}"] for index in range(1, len(oa_design["ring_z_mm"]) + 1)]}
    body = "\n".join([*rf_body, *render_accelerator_local_geometry(oa_design["geometry"], cell_x_mm=cell["x"],
        cell_z_mm=cell["z"], electrodes=electrodes, render_intermediate2_sheet=True)])
    if 'entrance_refinement' in domains:
        active = domains['entrance_refinement']['active_bounds_mm']
        center = opening['center_mm']
        low = [center[0], center[1]-opening['width_mm']/2, center[2]-opening['height_mm']/2]
        high = [center[0]+oa_design['geometry']['shield_wall_mm'], center[1]+opening['width_mm']/2, center[2]+opening['height_mm']/2]
        if any(lo<active[a+'_min'] or hi>active[a+'_max'] for a,lo,hi in zip('xyz',low,high,strict=True)):
            raise ValueError('fixed entrance active box must contain the actual OA mechanical opening')
    gems = {name: render_frontend_domain(body, dimensions=d['dimensions'],cell_mm_xyz=d['cell_mm_xyz'],
                pa_origin_mm=d['instance_origin_mm']) for name,d in domains.items()}
    view = copy.deepcopy(components[tof])
    view.update(simion_geometry_build=copy.deepcopy(numerics["geometry_build"]),
                simion_detector_marker=copy.deepcopy(numerics["detector_marker"]))
    specs = compile_downstream_specs(view, split=True)
    face = resolve_split_physical_geometry(view)["detector_active_face"]
    surface = dict(instance_id=tof, surface_id="detector_active_face",
        local_frame_id=plan["components"][tof]["local_frame_id"],
        native_frame_id=plan["components"][oa]["local_frame_id"],
        local={key: copy.deepcopy(face[key]) for key in ("center_mm", "normal", "radius_mm")},
        native={key: copy.deepcopy(face[key]) for key in ("center_mm", "normal", "radius_mm")})
    identities = {name: dict(resolved_content_sha256=canonical_json_sha256(components[name]).lower(),
                             component_interface_sha256=canonical_json_sha256(plan["components"][name]).lower()) for name in (oa, tof, *rf)}
    geometry = dict(role="simion_split_oa_tof_geometry", composition_plan=plan,
        native_frame_id=plan["components"][oa]["local_frame_id"], oa_instance_id=oa, tof_instance_id=tof,
        numerical_domains=domains, accelerator_projection=copy.deepcopy(oa_design["geometry"]),
        electrode_bindings={oa: dict(mapping), **rf_bindings},
        downstream_targets=split_downstream_targets(view), detector_active_face=surface,
        downstream_pa_instances=[dict(copy.deepcopy(spec["native_instance"]),
            grid_numerics=copy.deepcopy(numerics["geometry_build"][spec["role"]])) for spec in specs],
        downstream_build_contract=view, raw_physical_samples={name: [*(_samples(members,mapping,d) if name=='parent' else _patch_oa_samples(members,mapping,d)),
                                               *rf_samples[name]] for name,d in domains.items()})
    if len(rf)>1:
        geometry['rf_instance_order'] = sorted(rf,key=lambda name:tuple(sorted(rf_bindings[name].values())))
    return CompiledSimionGeometry(gems, geometry, specs, identities, copy.deepcopy(dict(components)))
