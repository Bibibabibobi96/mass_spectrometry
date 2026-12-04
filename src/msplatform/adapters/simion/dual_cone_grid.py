"""Project resolved dual-cone geometry into explicit SIMION grid coordinates."""
from __future__ import annotations
import math
from typing import Any

def device_to_workbench_offsets(numerics: dict[str, Any]) -> tuple[float, float, float]:
    """Return the governed device-to-workbench translation in x, y, z order."""
    record = numerics["workbench"]["coordinate_mapping"]["device_to_workbench_offset_mm"]
    offsets = tuple(float(record[axis]) for axis in "xyz")
    if not all(math.isfinite(value) for value in offsets):
        raise ValueError("SIMION coordinate offsets must be finite")
    return offsets

def geometry_grid(resolved: dict[str, Any], numerics: dict[str, Any]) -> dict[str, Any]:
    if resolved.get("role") != "dual_cone_tandem_quadrupole_resolved_geometry":
        raise ValueError("resolved geometry role differs")
    if numerics.get("role") != "dual_cone_simion_solver_numerics":
        raise ValueError("SIMION numerics role differs")
    cell = numerics["pa"]["cell_mm_xyz"]
    if len({float(cell[axis]) for axis in "xyz"}) != 1:
        raise ValueError("the first GEM compiler requires isotropic SIMION cells")
    mmgu = float(cell["x"])
    if not math.isfinite(mmgu) or mmgu <= 0:
        raise ValueError("SIMION cell size must be positive and finite")
    counts = numerics["pa"]["grid_points_xyz"]
    if not isinstance(counts, dict) or set(counts) != set("xyz") or any(
        type(counts[axis]) is not int or counts[axis] < 3 for axis in "xyz"
    ):
        raise ValueError("PA grid_points_xyz must contain integer counts of at least three")
    offsets = device_to_workbench_offsets(numerics)
    spans = tuple((counts[axis] - 1) * mmgu for axis in "xyz")
    geometry = resolved["geometry_mm"]
    radius = float(geometry["low_pressure_enclosure"]["radius_mm"])
    bounds = []
    for name in ("first_cone", "second_cone"):
        cone = geometry[name]
        bounds.append(((-radius, radius), (-radius, radius),
                       (float(cone["aperture_reference_z_mm"]),
                        float(cone["theoretical_base_z_at_enclosure_radius_mm"]))))
    plate = geometry["downstream_aperture_plate"]
    pr = float(plate["outer_radius_mm"])
    bounds.append(((-pr, pr), (-pr, pr),
                   (float(plate["upstream_face_z_mm"]), float(plate["downstream_face_z_mm"]))))
    for name in ("stage_1_elliptical_quadrupole", "stage_2_round_quadrupole"):
        for rod in geometry[name]["rod_array"]["rods"]:
            if "radius_mm" in rod:
                ex = ey = float(rod["radius_mm"])
            else:
                a, b, angle = (float(rod[key]) for key in
                               ("semi_major_axis_mm", "semi_minor_axis_mm", "major_axis_angle_rad"))
                ex = math.hypot(a * math.cos(angle), b * math.sin(angle))
                ey = math.hypot(a * math.sin(angle), b * math.cos(angle))
            x, y = float(rod["center_x_mm"]), float(rod["center_y_mm"])
            bounds.append(((x-ex, x+ex), (y-ey, y+ey),
                           (float(rod["z_min_mm"]), float(rod["z_max_mm"]))))
    for body in bounds:
        for (lo, hi), offset, span in zip(body, offsets, spans, strict=True):
            if not all(math.isfinite(v) for v in (lo, hi, span)) or lo > hi or lo+offset < 0 or hi+offset > span:
                raise ValueError("declared metal geometry lies outside the explicit PA grid")
    return {"nx": counts["x"], "ny": counts["y"], "nz": counts["z"],
            "dx_mm": mmgu, "dy_mm": mmgu, "dz_mm": mmgu}
