"""Ion processor geometry projection and explicit voltage seed."""
from __future__ import annotations

import itertools

import numpy as np

from msplatform.components.ion_processor.convex_geometry import convex_planes

from msplatform.assembly.geometry_primitives import _finite, _point


def transform_shape(shape: dict, rotation: list, translation: list) -> dict:
    """Preserve boxes, convex vertices and circular holes in an axis-permutation pose."""
    if any(sorted(abs(v) for v in row) != [0, 0, 1] for row in rotation):
        raise ValueError("assembly CSG requires axis permutation rotation")
    if shape["shape"] == "convex_polyhedron":
        from msplatform.components.shape_query import shape_bounds

        shape_bounds(shape)
        return {"shape": "convex_polyhedron",
                "vertices_mm": [_point(vertex, rotation, translation) for vertex in shape["vertices_mm"]]}
    if shape["shape"] == "box":
        vertices = [
            _point(list(p), rotation, translation) for p in itertools.product(*zip(shape["min_mm"], shape["max_mm"]))
        ]
        return {
            "shape": "box",
            "min_mm": [min(p[a] for p in vertices) for a in range(3)],
            "max_mm": [max(p[a] for p in vertices) for a in range(3)],
        }
    if shape["shape"] != "cylinder_x":
        raise ValueError("unsupported provider primitive")
    ends = [
        _point([x, shape["center_y_mm"], shape["center_z_mm"]], rotation, translation)
        for x in (shape["x_min_mm"], shape["x_max_mm"])
    ]
    return {"shape": "cylinder3d", "endpoints_mm": ends, "radius_mm": shape["radius_mm"]}


def _transform_projection(projection: dict, rotation: list, translation: list) -> list:
    return [
        {
            "namespace": "ion_processor",
            "electrode_id": e["electrode_id"],
            "assembly_id": 100 + e["electrode_id"],
            "name": e["name"],
            **{k: [transform_shape(s, rotation, translation) for s in e[k]] for k in ("solids", "cutouts")},
        }
        for e in projection["electrodes"]
    ]


def derive_lift_seed(source: dict, request: dict) -> float:
    """Apply the explicit voltage policy without rescaling measured trajectories."""
    lift = _finite(source["native_operating_point"]["lift_v"])
    target = _finite(request["target"]["axial_energy_per_charge_v"])
    measured = _finite(request["current_measured_baseline"]["directional_energy"]["z"]["mean"])
    policy = request["policies"]["energy_adjustment"]
    if policy == "provider_voltage_and_geometry":
        result = lift + target - measured
    elif policy == "preserve_measured_workpoint":
        result = lift
    else:
        raise ValueError("unsupported IP energy adjustment policy")
    if min(lift, target, measured, result) <= 0:
        raise ValueError("positive lift and axial energies required")
    return result


def transformed_shape_bounds(shape: dict) -> list:
    if shape["shape"] == "convex_polyhedron":
        from msplatform.components.shape_query import shape_bounds

        lower, upper = shape_bounds(shape)
        return lower + upper
    if shape["shape"] == "box":
        return shape["min_mm"] + shape["max_mm"]
    ends, r = shape["endpoints_mm"], shape["radius_mm"]
    return [min(p[a] for p in ends) - (r if ends[0][a] == ends[1][a] else 0) for a in range(3)] + [
        max(p[a] for p in ends) + (r if ends[0][a] == ends[1][a] else 0) for a in range(3)
    ]


def transformed_shape_mask(shape: dict, xyz: list[np.ndarray]) -> np.ndarray:
    """Evaluate actual primitives at supplied coordinates, not their AABBs."""
    if shape["shape"] == "box":
        return np.logical_and.reduce([(p >= lo) & (p <= hi) for p, lo, hi in zip(xyz, shape["min_mm"], shape["max_mm"])])
    if shape["shape"] == "convex_polyhedron":
        mask = np.ones(xyz[0].shape, bool)
        for plane in convex_planes(shape):
            mask &= sum(plane[a]*xyz[a] for a in range(3))+plane[3] <= 0
        return mask
    if shape["shape"] != "cylinder3d":
        raise ValueError("unsupported assembled CSG primitive")
    a, b = np.asarray(shape["endpoints_mm"], float)
    direction = b-a
    length2 = float(direction@direction)
    if length2 <= 0:
        raise ValueError("degenerate cylinder")
    fraction = sum((xyz[k]-a[k])*direction[k] for k in range(3))/length2
    radial2 = sum((xyz[k]-a[k]-fraction*direction[k])**2 for k in range(3))
    return (fraction >= 0) & (fraction <= 1) & (radial2 <= shape["radius_mm"]**2)


def transformed_electrode_mask(electrodes: list[dict], xyz: list[np.ndarray]) -> np.ndarray:
    """Union transformed electrode solids after their own cutouts, in mm."""
    metal = np.zeros(xyz[0].shape, bool)
    for electrode in electrodes:
        body = np.zeros_like(metal)
        for solid in electrode["solids"]:
            body |= transformed_shape_mask(solid, xyz)
        for cut in electrode["cutouts"]:
            body &= ~transformed_shape_mask(cut, xyz)
        metal |= body
    return metal
