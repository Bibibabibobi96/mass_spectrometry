"""Shared SIMION numerical box validation and exact GEM domain wrapping."""
from __future__ import annotations

import math
from msplatform.adapters.simion.gem_primitives import format_number as _fmt


def _numerical_box(bounds: dict, cells: dict) -> tuple[dict, dict]:
    if set(bounds) != {f"{axis}_{end}" for axis in "xyz" for end in ("min", "max")}:
        raise ValueError("pa_bounds_mm requires exactly x/y/z_min/max")
    box = {key: float(value) for key, value in bounds.items()}
    dimensions = {}
    for axis in "xyz":
        lower, upper = box[f"{axis}_min"], box[f"{axis}_max"]
        count = (upper - lower) / cells[axis]
        if (not all(math.isfinite(value) for value in (lower, upper)) or count <= 0
                or not math.isclose(count, round(count), rel_tol=0, abs_tol=1e-8)):
            raise ValueError("PA bounds must be finite, increasing and span whole cells")
        dimensions["n" + axis] = round(count) + 1
    return box, dimensions


def render_frontend_domain(
    body: str, *, dimensions: dict, cell_mm_xyz: dict, pa_origin_mm: dict,
) -> str:
    """Wrap one unchanged body in an already validated numerical PA domain.

    This serializer neither resolves providers nor changes component poses,
    electrodes, openings or sheets. Domain coverage is the planner's contract.
    """
    # surface=none's ordinary within expands fills beyond the physical solid.
    # Use the supported node-inside-or-on instruction for these generated bodies;
    # preserve all explicit hole operators and the original provider body.
    # https://simion.com/info/gem_geometry_file.html (SIMION 8.1.1.25+).
    body = body.replace(" within {", " within_inside_or_on {")
    return "\n".join([
        "; Provider-native bodies, direct assembly poses; geometry preparation only.",
        f"pa_define({dimensions['nx']},{dimensions['ny']},{dimensions['nz']},planar,none,electrostatic,,"
        f"{_fmt(cell_mm_xyz['x'])},{_fmt(cell_mm_xyz['y'])},{_fmt(cell_mm_xyz['z'])},surface=none)",
        "locate(" + ",".join(_fmt(-pa_origin_mm[axis]) for axis in "xyz") + ") {",
        body, "}", "",
    ])
