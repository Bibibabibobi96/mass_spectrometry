"""Ion processor transformed geometry bounds and masks."""
from __future__ import annotations

import numpy as np

from msplatform.components.ion_processor.convex_geometry import convex_planes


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
