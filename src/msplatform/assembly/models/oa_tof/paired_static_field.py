"""Pure OA-only common-BVP scope, voltage, grid and vacuum-point checks."""
from __future__ import annotations

import math
from typing import Any


def _finite(value: object, label: str, *, positive: bool = False) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(f"{label} must be finite numeric")
    result = float(value)
    if positive and result <= 0:
        raise ValueError(f"{label} must be positive")
    return result


def _box(value: object) -> dict[str, float]:
    if not isinstance(value, dict) or set(value) != {f"{axis}_{side}" for axis in "xyz" for side in ("min", "max")}:
        raise ValueError("pa_bounds_mm requires exactly x/y/z min/max")
    result = {key: _finite(number, f"pa_bounds_mm.{key}") for key, number in value.items()}
    if any(result[f"{axis}_min"] >= result[f"{axis}_max"] for axis in "xyz"):
        raise ValueError("pa_bounds_mm requires increasing limits")
    return result


def _pitch(value: object) -> dict[str, float]:
    if not isinstance(value, dict) or set(value) != set("xyz"):
        raise ValueError("cell_mm_xyz requires x, y, and z")
    return {axis: _finite(value[axis], f"cell_mm_xyz.{axis}", positive=True) for axis in "xyz"}


def _local_electrodes(frontend: dict[str, Any]) -> tuple[str, dict[str, Any]]:
    plan = frontend.get("composition_plan")
    if not isinstance(plan, dict):
        raise ValueError("frontend geometry lacks composition_plan")
    scope = plan.get("scope")
    components = plan.get("components")
    if not isinstance(scope, dict) or not isinstance(components, dict):
        raise ValueError("frontend geometry composition plan is incomplete")
    instance_ids = scope.get("instance_ids")
    if not isinstance(instance_ids, list):
        raise ValueError("frontend geometry scope lacks instance IDs")
    candidates = [
        instance_id
        for instance_id in instance_ids
        if isinstance(instance_id, str)
        and isinstance(components.get(instance_id), dict)
        and components[instance_id].get("component_id") == "single_reflection_oa_tof_mass_analyzer"
    ]
    if len(candidates) != 1:
        raise ValueError("OA-only comparison requires exactly one oaTOF instance in scope")
    oatof_id = candidates[0]
    bindings = frontend.get("electrode_bindings")
    if not isinstance(bindings, dict) or oatof_id not in bindings or not isinstance(bindings[oatof_id], dict):
        raise ValueError("frontend geometry lacks oaTOF electrode bindings")
    return oatof_id, bindings[oatof_id]


def _on_voltages(electrical: dict[str, Any], bindings: dict[str, Any]) -> dict[str, float]:
    fixed = {
        "common_ground": "shield",
        "accelerator_repeller": "repeller",
        "accelerator_intermediate_grid_1": "grid1",
        "accelerator_intermediate_grid_2": "intermediate2",
        "accelerator_exit_grid": "grid2",
    }
    ring_groups = sorted(key for key in bindings if key.startswith("accelerator_ring_"))
    if any(key not in bindings for key in fixed) or len(bindings) != len(fixed) + len(ring_groups):
        raise ValueError("OA-only comparison requires the exact three-zone OA electrode bindings")
    values = electrical["operating_voltages_v"]
    ids: dict[str, float] = {
        str(bindings[group]): float(values[role]) for group, role in fixed.items()
    }
    ring_values = values["rings"]
    if len(ring_groups) != len(ring_values):
        raise ValueError("OA ring binding differs from provider ON voltage projection")
    ids.update({str(bindings[group]): float(voltage)
                for group, voltage in zip(ring_groups, ring_values, strict=True)})
    if len(ids) != len(fixed) + len(ring_groups) or any(not math.isfinite(value) for value in ids.values()):
        raise ValueError("OA static ON electrode table is invalid")
    return ids


def _validate_grid_dimensions(box: dict[str, float], pitch: dict[str, float]) -> None:
    """Require a realizable common PA box without creating a PA."""
    for axis in "xyz":
        cells = (box[f"{axis}_max"] - box[f"{axis}_min"]) / pitch[axis]
        if cells < 2 or not math.isclose(cells, round(cells), rel_tol=0.0, abs_tol=1e-9):
            raise ValueError(f"pa_bounds_mm.{axis} span must be an integral count of at least two cells")


def _validate_box_covers_provider(
    box: dict[str, float],
    geometry: dict[str, Any],
    metal_clearance_mm: float,
) -> None:
    """Keep the declared common numerical domain outside the real OA envelope."""
    axis_x = float(geometry["axis_x_mm"])
    outer_half = float(geometry["shield_outer_width_mm"]) / 2.0
    required = {
        "x_min": axis_x - outer_half - metal_clearance_mm,
        "x_max": axis_x + outer_half + metal_clearance_mm,
        "y_min": -outer_half - metal_clearance_mm,
        "y_max": outer_half + metal_clearance_mm,
        "z_min": float(geometry["shield_back_z_mm"]) - metal_clearance_mm,
        "z_max": float(geometry["grid2_z_mm"]) + metal_clearance_mm,
    }
    for key, boundary in required.items():
        if key.endswith("min") and box[key] > boundary:
            raise ValueError(f"pa_bounds_mm clips the OA provider at {key}")
        if key.endswith("max") and box[key] < boundary:
            raise ValueError(f"pa_bounds_mm clips the OA provider at {key}")


def _validate_points(
    points: object, *, box: dict[str, float], geometry: dict[str, Any], policy: dict[str, float]
) -> list[dict[str, float | int]]:
    if not isinstance(points, list) or not points:
        raise ValueError("sample_points requires at least one point")
    sheet_z = [geometry["grid1_z_mm"], geometry["intermediate2_z_mm"], geometry["grid2_z_mm"]]
    axis_x, bore_half = float(geometry["axis_x_mm"]), float(geometry["bore_width_mm"]) / 2
    inner_half = float(geometry["shield_inner_width_mm"]) / 2
    metal, sheet = policy["metal_clearance_mm"], policy["sheet_clearance_mm"]
    result: list[dict[str, float | int]] = []
    ids: set[int] = set()
    for row in points:
        if not isinstance(row, dict) or set(row) != {"point_id", "x_mm", "y_mm", "z_mm"}:
            raise ValueError("each sample point requires point_id, x_mm, y_mm, z_mm")
        point_id = row["point_id"]
        if type(point_id) is not int or point_id < 0 or point_id in ids:
            raise ValueError("sample point IDs must be unique nonnegative integers")
        ids.add(point_id)
        point = {axis: _finite(row[f"{axis}_mm"], f"sample point {point_id} {axis}") for axis in "xyz"}
        if any(
            point[axis] <= box[f"{axis}_min"] + metal or point[axis] >= box[f"{axis}_max"] - metal for axis in "xyz"
        ):
            raise ValueError(f"sample point {point_id} is not inside the common numerical box with metal clearance")
        if not geometry["repeller_front_z_mm"] + metal < point["z"] < geometry["grid2_z_mm"] - sheet:
            raise ValueError(f"sample point {point_id} is outside the open bore between repeller and exit")
        # Restrict to the open axial bore.  This is intentionally conservative:
        # it proves common vacuum without inventing a separate solid classifier.
        if abs(point["x"] - axis_x) >= bore_half - metal or abs(point["y"]) >= bore_half - metal:
            raise ValueError(f"sample point {point_id} is not in the OA bore vacuum with metal clearance")
        if abs(point["x"] - axis_x) >= inner_half - metal or abs(point["y"]) >= inner_half - metal:
            raise ValueError(f"sample point {point_id} is too close to the OA shield")
        if any(abs(point["z"] - plane) <= sheet for plane in sheet_z):
            raise ValueError(f"sample point {point_id} is too close to an ideal grid sheet")
        result.append({"point_id": point_id, **{f"{axis}_mm": point[axis] for axis in "xyz"}})
    return sorted(result, key=lambda row: int(row["point_id"]))
