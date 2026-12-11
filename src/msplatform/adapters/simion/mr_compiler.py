"""Compile one explicit OA–MR assembly into source-free SIMION GEM specifications.

The physical OA is the selected canonical OA instance; the MR embedded OA
projection is matching authority only. This pure stage does not build, refine,
track, or establish field coverage and coupling.
"""

from __future__ import annotations
import copy
import math
from collections.abc import Mapping
from typing import Any

from msplatform.adapters.simion.model_types import CompiledSimionGeometry
from msplatform.adapters.simion.gem_primitives import polygon_bands
from msplatform.adapters.simion.mr_geometry import _analyzer_geometry_lines
from msplatform.contracts.native_grid import validate_generation_grid_pitch
from msplatform.contracts.polygon_geometry import polygon_contains, strict_polygon_hole
from msplatform.adapters.simion.physical_samples import box_sample, sample_node
from msplatform.adapters.simion.gem_domain import _numerical_box
from msplatform.contracts.transport_interface import normalize_cell_mm_xyz
from msplatform.adapters.simion.ip_geometry import render_grouped_ip_body
from msplatform.adapters.simion.ip_compiler import _ip_physical_samples
from msplatform.components.multi_reflection_tof.geometry_members import solid_bounds, analyzer_solid_sections
from msplatform.components.shape_query import shape_bounds
from msplatform.components.multi_reflection_tof.assembly_interface import (
    _component_electrodes,
    _scientific_groups,
)


def _domain(value: Mapping[str, Any], contract: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(value, Mapping) or set(value) != {"cell_mm_xyz", "pa_bounds_mm"}:
        raise ValueError("MR domain requires explicit cell_mm_xyz and pa_bounds_mm")
    cell = value["cell_mm_xyz"]
    bounds = value["pa_bounds_mm"]
    if (
        not isinstance(cell, Mapping)
        or set(cell) != set("xyz")
        or not isinstance(bounds, Mapping)
        or set(bounds)
        != {axis + suffix for axis in "xyz" for suffix in ("_min", "_max")}
    ):
        raise ValueError("MR grid requires exact xyz cell and six bounds")
    numeric = [*cell.values(), *bounds.values()]
    if any(type(x) not in (int, float) or not math.isfinite(x) for x in numeric):
        raise ValueError("MR grid inputs must be finite numbers")
    validate_generation_grid_pitch(contract, [cell[a] for a in "xyz"])
    dimensions = {}
    for axis in "xyz":
        count = (bounds[axis + "_max"] - bounds[axis + "_min"]) / cell[axis]
        if count <= 0 or not math.isclose(count, round(count), rel_tol=0, abs_tol=1e-9):
            raise ValueError("MR bounds must span positive whole grid intervals")
        dimensions["n" + axis] = round(count) + 1
    return {
        "dimensions": dimensions,
        "cell_mm_xyz": dict(cell),
        "instance_origin_mm": {a: bounds[a + "_min"] for a in "xyz"},
        "bounds_mm": dict(bounds),
    }








def _require_contained(
    members: list[dict[str, Any]], domain: Mapping[str, Any]
) -> None:
    bounds = domain["bounds_mm"]
    for member in members:
        box = member["bounds_mm"]
        if any(type(x) not in (int, float) or not math.isfinite(x) for x in box) or any(
            box[i] > box[i + 3]
            or box[i] < bounds[a + "_min"]
            or box[i + 3] > bounds[a + "_max"]
            for i, a in enumerate("xyz")
        ):
            raise ValueError(
                "MR domain does not contain complete physical member: "
                + str(member["family"])
            )


def _sample_box(values: list[float]) -> dict[str, float]:
    return {
        axis + suffix + "_mm": values[index + offset]
        for index, axis in enumerate("xyz")
        for suffix, offset in (("_min", 0), ("_max", 3))
    }


def _outside_member_bounds(
    point: list[float],
    members: list[dict[str, Any]],
    *,
    skip: tuple[str, int] | None = None,
) -> bool:
    for member in members:
        if skip == (member["family"], member["index"]):
            continue
        box = member["bounds_mm"]
        if all(box[index] <= point[index] <= box[index + 3] for index in range(3)):
            return False
    return True


def _vacuum_witness(
    domain: Mapping[str, Any], members: list[dict[str, Any]]
) -> list[int]:
    origin, pitch, dimensions = (
        domain[key] for key in ("instance_origin_mm", "cell_mm_xyz", "dimensions")
    )
    if any(dimensions["n" + axis] < 3 for axis in "xyz"):
        raise ValueError("MR vacuum witness requires an interior PA node")
    choices = [
        [1, (dimensions["n" + axis] - 1) // 2, dimensions["n" + axis] - 2]
        for axis in "xyz"
    ]
    for x in choices[0]:
        for y in choices[1]:
            for z in choices[2]:
                gu = [x, y, z]
                point = [
                    origin[axis] + gu[index] * pitch[axis]
                    for index, axis in enumerate("xyz")
                ]
                candidate, snapped = sample_node(
                    point,
                    [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
                    [0, 0, 0],
                    origin,
                    pitch,
                    dimensions,
                )
                if _outside_member_bounds(snapped, members):
                    return candidate
    raise ValueError(
        "MR asset has no conservatively proven vacuum witness on the declared grid"
    )


def _mr_samples(
    resolved: Mapping[str, Any],
    mapping: Mapping[str, int],
    domain: Mapping[str, Any],
    members: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    origin, pitch, dimensions = (
        domain[key] for key in ("instance_origin_mm", "cell_mm_xyz", "dimensions")
    )
    rotation, translation = [[1, 0, 0], [0, 1, 0], [0, 0, 1]], [0, 0, 0]
    groups = _scientific_groups(resolved, _component_electrodes(resolved))
    for index, solid in enumerate(resolved["mirror_electrodes"]):
        if "polygon_yz_mm" in solid:
            gu = _polygon_mirror_witness(solid,domain,members,index)
        else:
            try:
                gu = box_sample(
                    _sample_box(solid["box"]), _sample_box(solid["beam_slot"]),
                    rotation, translation, origin, pitch, dimensions)
            except ValueError:
                continue
        if gu is None:
            continue
        point = [origin[axis] + gu[i] * pitch[axis] for i, axis in enumerate("xyz")]
        if not _outside_member_bounds(
            point, members, skip=("mirror_electrodes", index)
        ):
            continue
        group = groups[
            next(
                i
                for i, item in enumerate(_component_electrodes(resolved))
                if item["component_electrode_id"] == solid["id"]
            )
        ]["electrode_group_id"]
        return [
            dict(
                label=f"mirror_{index}_actual_metal", gu=gu, electrode_id=mapping[group]
            ),
            dict(
                label="analyzer_proven_vacuum",
                gu=_vacuum_witness(domain, members),
                metal=False,
            ),
        ]
    raise ValueError(
        "MR analyzer has no unambiguous represented mirror witness on the declared grid"
    )


def _polygon_mirror_witness(solid: Mapping[str, Any], domain: Mapping[str, Any],
                            members: list[dict[str, Any]], index: int) -> list[int] | None:
    """Prove one grid node inside rendered polygon metal and outside every hole."""
    origin, pitch, dims = (domain[key] for key in ('instance_origin_mm','cell_mm_xyz','dimensions'))
    breaks = sorted({solid['x'][0],solid['x'][1],*(x for hole in solid['holes'] for x in hole['x']
                    if solid['x'][0] < x < solid['x'][1])})
    for band in polygon_bands(solid['polygon_yz_mm']):
        for x0,x1 in zip(breaks,breaks[1:]):
            point = [(x0+x1)/2,sum(p[0] for p in band)/len(band),sum(p[1] for p in band)/len(band)]
            try:
                gu, snapped = sample_node(point, [[1,0,0],[0,1,0],[0,0,1]], [0,0,0], origin, pitch, dims)
            except ValueError:
                continue
            if not solid['x'][0] < snapped[0] < solid['x'][1]: continue
            if not strict_polygon_hole((snapped[1],snapped[2]),solid['polygon_yz_mm'],0.): continue
            if any(hole['x'][0] <= snapped[0] <= hole['x'][1]
                   and polygon_contains((snapped[1],snapped[2]),hole['polygon_yz_mm'],0.) for hole in solid['holes']):
                continue
            if not _outside_member_bounds(snapped,members,skip=('mirror_electrodes',index)): continue
            return gu
    return None


def _detector_samples(
    solid: Mapping[str, Any], native_id: int, domain: Mapping[str, Any]
) -> list[dict[str, Any]]:
    origin, pitch, dimensions = (
        domain[key] for key in ("instance_origin_mm", "cell_mm_xyz", "dimensions")
    )
    box = solid_bounds(solid)
    gu = box_sample(
        _sample_box(box),
        None,
        [[1, 0, 0], [0, 1, 0], [0, 0, 1]],
        [0, 0, 0],
        origin,
        pitch,
        dimensions,
    )
    if gu is None:
        raise ValueError("MR detector has no represented metal witness")
    member = {"family": "detector", "index": 0, "bounds_mm": box}
    return [
        dict(label="detector_actual_metal", gu=gu, electrode_id=native_id),
        dict(
            label="detector_proven_vacuum",
            gu=_vacuum_witness(domain, [member]),
            metal=False,
        ),
    ]


def _wrap_gem(domain: Mapping[str, Any], body: list[str]) -> str:
    n = domain["dimensions"]
    cell = domain["cell_mm_xyz"]
    origin = domain["instance_origin_mm"]
    header = f"pa_define({n['nx']},{n['ny']},{n['nz']},planar,none,electrostatic,,{cell['x']:.12g},{cell['y']:.12g},{cell['z']:.12g},surface=fractional)"
    return "\n".join(
        [
            header,
            f"locate({-origin['x']:.12g},{-origin['y']:.12g},{-origin['z']:.12g}) {{",
            *body,
            "}",
            "",
        ]
    )


def _ip_asset(selected: Mapping[str, Any], electrode_groups: list[str], domain: Mapping[str, Any],
              mapping: Mapping[str, int] | None) -> tuple[str, dict, dict, list]:
    """Render the selected complete IP in its own local frame and explicit grid."""
    if not isinstance(domain, Mapping) or set(domain) != {'cell_mm_xyz', 'pa_bounds_mm'}:
        raise ValueError('IP domain requires explicit cell_mm_xyz and pa_bounds_mm')
    cells = normalize_cell_mm_xyz(domain['cell_mm_xyz'])
    box, dimensions = _numerical_box(domain['pa_bounds_mm'], cells)
    rows = selected['projection']['electrodes']
    names = [row['name'] for row in rows]
    native_ids = mapping if mapping is not None else dict(zip(names, range(1, len(names)+1), strict=True))
    body, native_map = render_grouped_ip_body(selected['projection'],
        electrode_groups=electrode_groups,
        native_ids=native_ids)
    bounds = []
    for row in rows:
        for shape in row['solids']:
            lo, hi = shape_bounds(shape)
            if any(lo[i] <= box[a+'_min'] or hi[i] >= box[a+'_max'] for i,a in enumerate('xyz')):
                raise ValueError('IP domain clips a physical solid')
            bounds.append({'family':row['name'], 'index':0, 'bounds_mm':[*lo,*hi]})
    grid = dict(dimensions=dimensions,cell_mm_xyz=cells,bounds_mm=box,
                instance_origin_mm={a:box[a+'_min'] for a in 'xyz'})
    samples = _ip_physical_samples(selected, native_map, (0,0,0), box, cells, dimensions)
    samples.append(dict(label='ip_vacuum',gu=_vacuum_witness(grid,bounds),metal=False))
    return _wrap_gem(grid, body.splitlines()), grid, native_map, samples


def render_complete_mr_geometry(*, plan, components, oa_id, mr_id, rf_id, poses, contract,
        group_roles, identities, domains, mappings, upstream_members, rf_members,
        oa_geometry, rf_geometry) -> CompiledSimionGeometry:
    """Lower preselected MR-connected geometry into SIMION assets; no Assembly calls."""
    is_ip = oa_geometry is None
    if is_ip:
        upstream_gem, upstream_grid, upstream_map, upstream_samples = _ip_asset(
            components[oa_id], list(group_roles[oa_id]), domains["ip"], mappings.get(oa_id))
    else:
        upstream_gem = oa_geometry.frontend_gems[oa_id]
        upstream_grid = oa_geometry.frontend_geometry["numerical_domains"][oa_id]
        upstream_map = oa_geometry.frontend_geometry["electrode_bindings"][oa_id]
        upstream_samples = oa_geometry.frontend_geometry["raw_physical_samples"][oa_id]
    mr_design = components[mr_id]
    analyzer = _domain(domains["analyzer"], contract)
    detector = _domain(domains["detector"], contract)
    members = analyzer_solid_sections(mr_design)
    detector_member = {
        "family": "detector",
        "index": 0,
        "part": 0,
        "bounds_mm": solid_bounds(mr_design["detector"]),
        "shape": copy.deepcopy(mr_design["detector"]),
    }
    _require_contained(members, analyzer)
    _require_contained([detector_member], detector)
    names = list(group_roles[mr_id])
    mr_map = copy.deepcopy(
        mappings.get(mr_id, dict(zip(names, range(1, len(names) + 1), strict=True)))
    )
    body = _analyzer_geometry_lines(mr_design, native_group_ids=mr_map)
    detector_group = next(name for name, role in group_roles[mr_id].items() if role == "detector")
    box = detector_member["bounds_mm"]
    detector_body = [
        "  e("
        + str(mr_map[detector_group])
        + ") { box3D("
        + ",".join(format(v, ".12g") for v in box)
        + ") }"
    ]
    assets = {
        oa_id: upstream_gem,
        mr_id + "_analyzer": _wrap_gem(analyzer, body),
        mr_id + "_detector": _wrap_gem(detector, detector_body),
    }
    if rf_id is not None:
        assets[rf_id] = rf_geometry.frontend_gems[rf_id]
    if len(assets) != (4 if rf_id is not None else 3):
        raise ValueError("asset identities collide")
    frontend = {
        "role": "simion_ip_mr_complete_geometry" if is_ip else "simion_oa_mr_complete_geometry",
        "composition_plan": plan,
        "numerical_domains": {
            oa_id: upstream_grid,
            mr_id + "_analyzer": analyzer,
            mr_id + "_detector": detector,
        },
        "asset_components": {
            oa_id: oa_id,
            mr_id + "_analyzer": mr_id,
            mr_id + "_detector": mr_id,
        },
        "asset_poses": {
            oa_id: poses[oa_id],
            mr_id + "_analyzer": poses[mr_id],
            mr_id + "_detector": poses[mr_id],
        },
        "electrode_bindings": {
            oa_id: upstream_map,
            mr_id: mr_map,
        },
        "electrode_group_roles": {mr_id: group_roles[mr_id]},
        "physical_members": {
            oa_id: upstream_members,
            mr_id: members + [detector_member],
        },
        "physical_cutouts": {
            mr_id: {
                key: copy.deepcopy(mr_design[key])
                for key in (
                    "mirror_inner_shield_slot",
                    "stripe_slot",
                    "central_ground_slots",
                )
            }
        },
        "raw_physical_samples": {
            oa_id: upstream_samples,
            mr_id + "_analyzer": _mr_samples(mr_design, mr_map, analyzer, members),
            mr_id + "_detector": _detector_samples(
                mr_design["detector"], mr_map[detector_group], detector
            ),
        },
        "raw_witness_scope": {
            "analyzer": "one represented mirror metal anchor and one conservative vacuum anchor; remaining members and native namespace unverified",
            "detector": "one represented detector metal anchor and one conservative vacuum anchor; full native namespace unverified",
            "limitations": "unrepresentable or ambiguous grid anchors are refused; no field or native qualification",
        },
        "source_status": "not_requested",
        "field_status": "not_solved",
    }
    if is_ip:
        frontend["electrode_group_roles"][oa_id] = group_roles[oa_id]
    if rf_id is not None:
        frontend['numerical_domains'][rf_id]=rf_geometry.frontend_geometry['numerical_domains'][rf_id]
        frontend['asset_components'][rf_id]=rf_id
        frontend['asset_poses'][rf_id]=poses[rf_id]
        frontend['electrode_bindings'][rf_id]=rf_geometry.frontend_geometry['electrode_bindings'][rf_id]
        frontend['electrode_group_roles'][rf_id] = group_roles[rf_id]
        frontend['physical_members'][rf_id] = rf_members
        frontend['raw_physical_samples'][rf_id]=rf_geometry.frontend_geometry['raw_physical_samples'][rf_id]
    return CompiledSimionGeometry(
        assets, frontend, (), identities, copy.deepcopy(components)
    )
