"""Unit-preserving SIMION legacy-GEM primitive serialization.

No device dimensions, voltages, coordinate transforms or mesh choices are made.
Callers provide all finite numeric dimensions in the same length unit (normally
resolved millimetres), including zero thickness for ideal sheet primitives.
"""
from __future__ import annotations

from math import isfinite


def format_number(value: float) -> str:
    """Retain the migrated 12-significant-digit GEM serialization convention."""
    number = float(value)
    if not isfinite(number):
        raise ValueError("GEM primitive coordinates must be finite")
    return format(number, ".12g")


def centered_box3d(
    cx: float, cy: float, cz: float, sx: float, sy: float, sz: float
) -> str:
    """Serialize the supplied center and full spans; zero span denotes a sheet."""
    return (
        f"centered_box3D({format_number(cx)},{format_number(cy)},{format_number(cz)},"
        f"{format_number(sx)},{format_number(sy)},{format_number(sz)})"
    )


def cylinder_z(cx: float, cy: float, cz: float, radius: float, length: float) -> str:
    """Return a z-axis cylinder primitive in millimetres; zero length is allowed."""

    return (
        f"locate({format_number(cx)},{format_number(cy)},{format_number(cz)}) {{ "
        f"cylinder(0,0,0,{format_number(radius)},,{format_number(length)}) }}"
    )


def cylinder_x(x_min: float, x_max: float, cy: float, cz: float, radius: float) -> str:
    """Serialize the legacy -Z cylinder rotated to occupy [x_min, x_max]."""
    f = format_number
    return (f"locate({f(x_max)},{f(cy)},{f(cz)},1,90) {{ cylinder(0,0,0,"
            f"{f(radius)},,{f(x_max-x_min)}) }}")


def grounded_pa_face_lines(box: dict) -> list[str]:
    """Serialize the six explicitly declared grounded numerical faces."""
    lines = []
    for axis in range(3):
        for side in ("min", "max"):
            low = [box[a + "_min"] for a in "xyz"]
            high = [box[a + "_max"] for a in "xyz"]
            low[axis] = high[axis] = box["xyz"[axis] + "_" + side]
            lines.append("    fill { within { " + centered_box3d(*[(a + b) / 2 for a, b in zip(low, high)], *[b - a for a, b in zip(low, high)]) + " } }")
    return lines


def _polyline(points: list[list[float]]) -> str:
    # SIMION's legacy ``polyline`` fill is not implicitly closed for a
    # three-vertex region.  Closing every region is harmless for the Stripe
    # quadrilaterals and is essential for the triangular prism faces.
    closed = points if points and points[0] == points[-1] else [*points, points[0]]
    return "polyline(" + ",".join(format_number(value) for point in closed for value in point) + ")"


def polygon_bands(points: list[list[float]]) -> list[list[list[float]]]:
    """Split a sampled two-edge polygon into GEM-simple shared-edge strips.

    SIMION 2020 legacy GEM rejects a single expression with hundreds of
    polyline vertices.  Resolved Stripe/Ion-Foil shapes are ordered as one
    lower edge followed by the reversed upper edge, so adjacent quadrilaterals
    are an exactly equivalent union at the frozen sampling nodes.
    """
    if len(points) < 4 or len(points) % 2:
        return [points]
    half = len(points) // 2
    lower, upper = points[:half], list(reversed(points[half:]))
    if any(lower[index][0] >= lower[index + 1][0] or upper[index][0] >= upper[index + 1][0] for index in range(half - 1)):
        return [points]
    return [[lower[index], lower[index + 1], upper[index + 1], upper[index]] for index in range(half - 1)]


def extrude_polygon_bands(x: list[float], polygon: list[list[float]]) -> list[str]:
    """Return one native ``extrude_yz`` term per simple polygon band."""
    return [
        f"extrude_yz({format_number(x[0])},{format_number(x[1])}) {{ {_polyline(band)} }}"
        for band in polygon_bands(polygon)
    ]
