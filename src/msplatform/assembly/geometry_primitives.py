"""Solver-neutral finite scalar and affine point utilities."""
from __future__ import annotations

import math
from collections.abc import Mapping
from typing import Any


def local_bounds(shape: Mapping) -> tuple[list[float], list[float]]:
    """Return canonical shape-local axis-aligned bounds in millimetres."""
    kind = shape["kind"]
    if kind == "difference":
        return local_bounds(shape["base"])
    if kind == "union":
        boxes = [local_bounds(part) for part in shape["parts"]]
        return ([min(b[0][i] for b in boxes) for i in range(3)],
                [max(b[1][i] for b in boxes) for i in range(3)])
    if kind.startswith("ip_"):
        from msplatform.components.ion_processor.convex_geometry import shape_bounds
        return shape_bounds({"shape": kind[3:], **{k: v for k, v in shape.items() if k != "kind"}})
    if kind == "extruded_yz_polygon":
        points = shape["polygon_yz_mm"]
        return ([shape["x"][0], min(p[0] for p in points), min(p[1] for p in points)],
                [shape["x"][1], max(p[0] for p in points), max(p[1] for p in points)])
    if kind in {"box", "cylinder"}:
        center = shape["center_mm"]
        size = shape["size_mm"] if kind == "box" else [2*shape["radius_mm"], 2*shape["radius_mm"], shape["height_mm"]]
        return ([c-v/2 for c,v in zip(center,size,strict=True)], [c+v/2 for c,v in zip(center,size,strict=True)])
    radius = shape["radius_mm"] if kind == "rod" else shape["outer_radius_mm"]
    x,y = shape["center_xy_mm"]
    return ([x-radius,y-radius,shape["z_min_mm"]], [x+radius,y+radius,shape["z_max_mm"]])


def world_bounds(member: Mapping) -> tuple[list[float], list[float]]:
    """Transform local bounds through the member's explicit rigid pose."""
    lo,hi = local_bounds(member["shape"])
    pose = member["transform"]
    rotation, translation = pose["rotation"], pose["translation_mm"]
    lower, upper = [], []
    for i in range(3):
        contributions = [(rotation[i][j]*lo[j],rotation[i][j]*hi[j]) for j in range(3)]
        lower.append(translation[i]+sum(min(a,b) for a,b in contributions))
        upper.append(translation[i]+sum(max(a,b) for a,b in contributions))
    return lower,upper


def _finite(value: Any) -> float:
    import math

    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError("finite numeric assembly input required")
    return float(value)


def _point(point: list, rotation: list, translation: list) -> list:
    return [sum(a * b for a, b in zip(row, point)) + shift for row, shift in zip(rotation, translation)]


def polygon_membership(point: tuple[float, float], polygon: list[list[float]]) -> tuple[bool, float]:
    y, z = point
    inside = False
    distance = math.inf
    for start, end in zip(polygon, polygon[1:] + polygon[:1]):
        y0, z0 = float(start[0]), float(start[1])
        y1, z1 = float(end[0]), float(end[1])
        dy, dz = y1 - y0, z1 - z0
        scale = dy * dy + dz * dz
        along = 0.0 if scale == 0.0 else max(0.0, min(1.0, ((y - y0) * dy + (z - z0) * dz) / scale))
        distance = min(distance, math.hypot(y - (y0 + along * dy), z - (z0 + along * dz)))
        if (z0 > z) != (z1 > z):
            crossing_y = y0 + (z - z0) * dy / dz
            if y < crossing_y:
                inside = not inside
    return inside, distance
