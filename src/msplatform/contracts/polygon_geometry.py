"""Pure polygon membership, edge distance and strict-hole predicates."""
from __future__ import annotations

import math


def polygon_membership(point: tuple[float, float], polygon: list[list[float]]) -> tuple[bool, float]:
    """Return ray-crossing membership and distance to the nearest polygon edge."""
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


def polygon_contains(point: tuple[float, float], polygon: list[list[float]], tolerance: float) -> bool:
    """Return whether a y-z point is inside or within tolerance of a polygon."""
    inside, distance = polygon_membership(point, polygon)
    return inside or distance <= tolerance


def strict_polygon_hole(point: tuple[float, float], polygon: list[list[float]], tolerance: float) -> bool:
    """Require interior membership away from the boundary."""
    inside, distance = polygon_membership(point, polygon)
    return inside and distance > tolerance
