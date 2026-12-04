"""Render IP neutral electrode geometry as SIMION legacy GEM.

All dimensions are supplied in native local millimetres. This module performs
serialization only; it does not solve fields or place assembled components.
"""
from __future__ import annotations

import re
import copy
from collections.abc import Mapping

from msplatform.adapters.simion.rf_electrode_mapping import SIMION_MAX_ADJUSTABLE_ELECTRODE_ID

from msplatform.components.ion_processor.convex_geometry import convex_planes
from msplatform.adapters.simion.gem_primitives import centered_box3d, format_number


def _box(lo: list[float], hi: list[float]) -> dict:
    if any(a > b for a, b in zip(lo, hi)):
        raise ValueError("negative electrode span")
    return {"shape": "box", "min_mm": lo, "max_mm": hi}


def _primitive(shape: dict) -> str:
    if shape["shape"] == "box":
        low, high = shape["min_mm"], shape["max_mm"]
        return centered_box3d(*[(a + b) / 2 for a, b in zip(low, high)],
                              *[b - a for a, b in zip(low, high)])
    if shape["shape"] == "convex_polyhedron":
        # Official SIMION 8.2 half_space: the normal points out of material.
        # Each supporting plane is intersected by the surrounding within{}.
        planes = convex_planes(shape)
        return " ".join("half_space(" + ",".join(format_number(v) for v in [*[-d*x for x in (nx,ny,nz)],nx,ny,nz]) + ")" for nx,ny,nz,d in planes)
    if shape["shape"] != "cylinder_x":
        raise ValueError("unsupported native primitive")
    # SIMION's cylinder extends in local -Z; +90 degree azimuth maps it
    # toward -X. Locate at x_max so the rod occupies [x_min,x_max].
    f = format_number
    return (f"locate({f(shape['x_max_mm'])},{f(shape['center_y_mm'])},"
            f"{f(shape['center_z_mm'])},1,90) {{ cylinder(0,0,0,"
            f"{f(shape['radius_mm'])},,{f(shape['x_max_mm']-shape['x_min_mm'])}) }}")


def render_projection_electrodes(projection: dict) -> str:
    """Render semantic native CSG electrodes only, without PA/domain or pose."""
    lines = []
    for electrode in projection["electrodes"]:
        lines.append(f"  e({electrode['electrode_id']}) {{ ; {electrode['name']}")
        for shape in electrode["solids"]:
            lines.append("    fill {")
            lines.append("      within { " + _primitive(shape) + " }")
            for cutout in electrode["cutouts"]:
                lines.append("      notin_inside { " + _primitive(cutout) + " }")
            lines.append("    }")
        lines.append("  }")
    return "\n".join(lines)


def render_gem(projection: dict) -> str:
    """Render legacy GEM from the native semantic projection; no Refine or I/O."""
    p = projection
    f = format_number
    nx, ny, nz = p["shape_gu"]
    grid = f(p["grid_mm"])
    origin = p["origin_mm"]
    lines = ["; Simplified native electrodes; Refine required; no analytical field override.",
             ("; Auxiliary surfaces: " + p["auxiliary_surface_model"] + ".") if "electrode_contours" in p else "; Auxiliary surfaces are midpoint-sampled staircase discretizations.",
             f"pa_define({nx},{ny},{nz},planar,none,electrostatic,,{grid},{grid},{grid},surface=fractional)",
             f"locate({f(-origin[0])},{f(-origin[1])},{f(-origin[2])}) {{"]
    lines.extend(render_projection_electrodes(p).splitlines())
    # These sheets explicitly define the numerical boundary condition, rather
    # than silently assuming that an unelectroded PA boundary is grounded.
    lines.append("  e(0) { ; numerical Dirichlet faces, not physical housing")
    for axis in range(3):
        for side in (0, 1):
            low, high = list(origin), list(p["maximum_mm"])
            low[axis] = high[axis] = (origin if side == 0 else p["maximum_mm"])[axis]
            lines.append("    fill { within { " + _primitive(_box(low, high)) + " } }")
    lines.extend(["  }", "}", ""])
    return "\n".join(lines)


def _assembled_primitive(shape: dict) -> str:
    if shape["shape"] == "convex_polyhedron":
        return _primitive(shape)
    if shape["shape"] == "box":
        low, high = shape["min_mm"], shape["max_mm"]
        return centered_box3d(*[(a + b) / 2 for a, b in zip(low, high)], *[b - a for a, b in zip(low, high)])
    return (
        "cylinder3d("
        + ",".join(format_number(v) for p in shape["endpoints_mm"] for v in p)
        + ","
        + format_number(shape["radius_mm"])
        + ")"
    )


def render_assembled_ip_gem(
    geometry: dict,
    electrodes: list,
    voltages: list,
    analyzer_voltages: list,
    detector_voltage: float,
    plan: dict,
    *,
    analyzer_geometry_lines: list[str],
    occupancy: bool = False,
) -> str:
    """Render one complete IP/MR assembly without solving or reusing fields."""
    if not isinstance(analyzer_geometry_lines,list) or not analyzer_geometry_lines or any(not isinstance(line,str) for line in analyzer_geometry_lines):
        raise ValueError("assembled IP GEM requires explicit analyzer geometry lines")
    box = plan["box_mm"]
    lines = [
        "; Fresh IP replacement assembly; Refine required; no reused OA fields.",
        "pa_define("
        + ",".join(map(str, plan["dimensions"]))
        + ",planar,x,electrostatic,,"
        + ",".join(map(format_number, plan["pitch_mm"]))
        + ",surface=fractional)",
        "locate(" + ",".join(format_number(-v) for v in box[:3]) + ") {",
    ]
    for line in analyzer_geometry_lines:
        lines.append(
            re.sub(r"\be\((\d+)\)", lambda m: "e(" + format(analyzer_voltages[int(m[1]) - 1], ".17g") + ")", line)
        )
    for electrode, voltage in zip(electrodes, voltages):
        lines.append(
            "e(" + format(voltage, ".17g") + ") { ; namespace=ion_processor id=" + str(electrode["electrode_id"])
        )
        for solid in electrode["solids"]:
            lines.extend(["fill {", "within { " + _assembled_primitive(solid) + " }"])
            lines.extend("notin_inside { " + _assembled_primitive(hole) + " }" for hole in electrode["cutouts"])
            lines.append("}")
        lines.append("}")
    d = geometry["detector"]["box"]
    lines.append(
        "e("
        + format(detector_voltage, ".17g")
        + ") { "
        + _assembled_primitive({"shape": "box", "min_mm": d[:3], "max_mm": d[3:]})
        + " }"
    )
    if plan["boundary_mode"] == "grounded_enclosure" and not occupancy:
        for axis, side in ((0, 1), (1, 0), (1, 1), (2, 0), (2, 1)):
            face = list(box)
            face[axis] = face[axis + 3] = box[axis + 3 * side]
            lines.append("e(0) { " + _assembled_primitive({"shape": "box", "min_mm": face[:3], "max_mm": face[3:]}) + " }")
    text = "\n".join([*lines, "}", ""])
    return re.sub(r"\be\([^)]*\)", "e(1)", text) if occupancy else text


def render_grouped_ip_body(projection: Mapping, *, electrode_groups: list[str],
                           native_ids: Mapping[str, int]) -> tuple[str, dict[str, int]]:
    """Lower an admitted physical projection using explicit native electrode slots.

    The current application supplies a source-validated Assembly. This technical
    writer does not select or authorize a physical design, grid, voltage or pose.
    """
    groups = list(electrode_groups)
    if not isinstance(projection, Mapping) or [row['name'] for row in projection['electrodes']] != groups:
        raise ValueError('IP native projection differs from its supplied electrode groups')
    if not isinstance(native_ids, Mapping) or set(native_ids) != set(groups):
        raise ValueError("IP native IDs must cover all physical electrode groups")
    ids = [native_ids[group] for group in groups]
    if any(type(value) is not int or not 1 <= value <= SIMION_MAX_ADJUSTABLE_ELECTRODE_ID for value in ids) or len(set(ids)) != len(ids):
        raise ValueError("IP native IDs must be distinct valid adjustable electrodes")
    native_projection = copy.deepcopy(dict(projection))
    for row in native_projection['electrodes']:
        row['electrode_id'] = native_ids[row['name']]
    return render_projection_electrodes(native_projection), {group: native_ids[group] for group in groups}
