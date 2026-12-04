"""Project-local CSG bounds, convex sections and preparation-time containment.

The author representation stores vertices only, never a second list of planes.
Halfspaces are derived with SciPy ConvexHull (installed 1.17.1; official API:
https://docs.scipy.org/doc/scipy/reference/generated/scipy.spatial.ConvexHull.html,
reviewed 2026-10-20). Its triangulated coplanar facets are merged for GEM use.
These operations are geometry preparation tools, not per-ion runtime callbacks.
"""
from __future__ import annotations

from itertools import combinations
import math
from typing import Any

import numpy as np
from scipy.spatial import ConvexHull

from msplatform.components.shape_query import _convex_hull, _number, _roundoff_mm, _vector, shape_bounds


def convex_planes(shape: dict[str, Any]) -> list[list[float]]:
    """Return unique outward normalized [nx,ny,nz,d] halfspaces.

    The solid satisfies n·p+d <= 0, with p/d in mm and unitless unit normals.
    Triangulation duplicates are merged using floating-point roundoff only;
    the returned planes must be frozen once during geometry preparation.
    """
    hull = _convex_hull(shape)
    tolerance_mm = _roundoff_mm(hull.points)
    tolerance_normal = 64 * np.finfo(float).eps
    planes: list[np.ndarray] = []
    for equation in hull.equations:
        plane = equation / np.linalg.norm(equation[:3])
        if not any(np.max(np.abs(plane[:3] - old[:3])) <= tolerance_normal and
                   abs(plane[3] - old[3]) <= tolerance_mm for old in planes):
            planes.append(plane)
    return sorted((plane.tolist() for plane in planes), key=tuple)


def convex_section(shape: dict[str, Any], localaxis: int, value: float) -> list[list[float]]:
    """Intersect a convex solid with xyz[localaxis]=value in mm.

    Return xyz polygon vertices counterclockwise in the remaining increasing
    axis order. A tangent point/edge returns one/two vertices; an absent
    intersection returns []. No area is invented for a zero-area section.
    """
    if isinstance(localaxis, bool) or not isinstance(localaxis, int) or localaxis not in (0, 1, 2):
        raise ValueError("localaxis must be the integer 0, 1 or 2")
    value = _number(value, "section value")
    hull = _convex_hull(shape)
    vertices = hull.points
    if value < vertices[:, localaxis].min() or value > vertices[:, localaxis].max():
        return []
    tolerance = _roundoff_mm(vertices)
    candidates = [vertex.copy() for vertex in vertices if abs(vertex[localaxis] - value) <= tolerance]
    edges = {tuple(sorted(edge)) for facet in hull.simplices for edge in combinations(facet, 2)}
    for first, second in edges:
        a, b = vertices[first], vertices[second]
        da, db = a[localaxis] - value, b[localaxis] - value
        if (da < 0 < db) or (db < 0 < da):
            candidates.append(a + (-da / (db - da)) * (b - a))
    unique: list[np.ndarray] = []
    for point in candidates:
        point[localaxis] = value
        if not any(np.max(np.abs(point - old)) <= tolerance for old in unique):
            unique.append(point)
    if len(unique) <= 2:
        return sorted((point.tolist() for point in unique), key=tuple)
    points = np.array(unique)
    axes = [axis for axis in range(3) if axis != localaxis]
    projected = points[:, axes]
    centered = projected - projected.mean(axis=0)
    singular_values = np.linalg.svd(centered, compute_uv=False)
    if singular_values[-1] <= tolerance:
        direction = np.linalg.svd(centered, full_matrices=False)[2][0]
        coordinates = centered @ direction
        return points[[int(coordinates.argmin()), int(coordinates.argmax())]].tolist()
    return points[ConvexHull(projected).vertices].tolist()


def contains_shape(shape: dict[str, Any], point: list[float] | tuple[float, float, float]) -> bool:
    """Return boundary-inclusive preparation-time solid containment in local mm.

    Convex predicate roundoff is 64 eps times coordinate scale; this is not a
    physical aperture margin. Do not call hull construction in an ion callback.
    """
    position = _vector(point, "point")
    lower, upper = shape_bounds(shape)
    kind = shape["shape"]
    if kind == "box":
        return all(a <= p <= b for a, p, b in zip(lower, position, upper))
    if kind == "cylinder_x":
        return (lower[0] <= position[0] <= upper[0] and
                math.hypot(position[1] - shape["center_y_mm"], position[2] - shape["center_z_mm"]) <= shape["radius_mm"])
    tolerance = _roundoff_mm(np.array([lower, upper, position]))
    return all(float(np.dot(plane[:3], position)) + plane[3] <= tolerance for plane in convex_planes(shape))


def contains_electrode(electrode: dict, point: list[float]) -> bool:
    return any(contains_shape(shape, point) for shape in electrode["solids"]) and not any(
        contains_shape_interior(shape, point) for shape in electrode["cutouts"])


def contains_shape_interior(shape: dict, point: list[float]) -> bool:
    low, high = shape_bounds(shape)
    if any(not a < p < b for a, p, b in zip(low, point, high, strict=True)):
        return False
    if shape["shape"] == "box":
        return True
    if shape["shape"] == "cylinder_x":
        return math.hypot(point[1] - shape["center_y_mm"], point[2] - shape["center_z_mm"]) < shape["radius_mm"]
    return all(sum(plane[i] * point[i] for i in range(3)) + plane[3] < 0 for plane in convex_planes(shape))
