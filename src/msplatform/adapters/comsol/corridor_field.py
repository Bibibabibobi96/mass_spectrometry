"""COMSOL same-mesh source export and completed scalar-window format checks."""
from __future__ import annotations
from pathlib import Path
from typing import Any, Callable
from msplatform.adapters.comsol.resources import native_resource_text

def read_sealed_export_grid(manifest: Path, grid: dict[str, Any], model: Path,
                        dataset: dict[str, Any], *, record: Callable, read: Callable) -> tuple[Path, dict[str, Any]]:
    """Read only the sealed COMSOL grid facts, without reopening the MPH."""
    records = [r for r in read(manifest)["inputs"].values()
               if Path(r["path"]).name in {"plan.json", "diagnostic_plan.json"}]
    if len(records) != 1:
        raise ValueError("scalar export must bind exactly one sealed export plan")
    path = Path(records[0]["path"])
    record(manifest, path)
    plan = read(path)
    if Path(plan["source_mph"]).resolve() != model.resolve():
        raise ValueError("source field and source scalar binding do not share the same MPH")
    if any(plan[k] != grid[k] for k in ("origin_mm", "pitch_mm", "dimensions")):
        raise ValueError("source scalar binding and sealed export plan grids differ")
    if any(plan[k] != dataset[k] for k in ("dataset_tag", "solution_tag")):
        raise ValueError("source scalar export and stored solution dataset differ")
    fields = ("origin_mm", "maximum_mm", "pitch_mm", "dimensions", "point_count", "block_points", "dataset_tag", "solution_tag")
    export = {key: plan[key] for key in fields}
    if "active_mesh_tag" in plan:
        export["active_mesh_tag"] = plan["active_mesh_tag"]
    return path, export


def read_completed_window(local: Path, window: dict[str, Any], plan: dict[str, Any],
                      authority: dict[str, Any], geometry: dict[str, Any], *, read: Callable) -> dict[str, Any]:
    """Return the native window receipt only when it matches the frozen inputs."""
    required = ("result.json", "frozen_input.json",
                "resolved_geometry.json", "plan.json")
    if not all((local / name).is_file() for name in required):
        raise ValueError("corridor window receipt differs from the frozen authority: " + window["name"])
    result, frozen = read(local / "result.json"), read(local / "plan.json")
    grid = window["export_grid"]
    if not (result.get("status") == "success" and result.get("field_units") == "V"
            and result.get("active_mesh_tag") == plan["active_mesh_tag"]
            and all(result.get(k) == grid[k] for k in
                    ("origin_mm", "pitch_mm", "dimensions", "dataset_tag", "solution_tag"))
            and all(frozen.get(k) == v for k, v in grid.items())
            and frozen.get("source_mph") == plan["source_mph"]
            and frozen.get("active_mesh_tag") == plan["active_mesh_tag"]
            and frozen.get("active_box_mm") == window["active_box_mm"]
            and read(local / "frozen_input.json") == authority
            and read(local / "resolved_geometry.json") == geometry):
        raise ValueError("corridor window receipt differs from the frozen authority: " + window["name"])
    return result


TASK_SOURCE = native_resource_text("solve_mr_corridor_field.m")


def stage_completed_scalar(destination, *, wire_root, grid, result, frame_id, active_mesh_tag):
    """Stage an exact filled grid after the owning application's stop check."""
    from msplatform.adapters.comsol.scalar_wire import scalar_wire_blocks
    from msplatform.io.cartesian_scalar_grid import (
        CARTESIAN_SCALAR_GRID_FORMAT, MAX_BLOCK_POINTS, write_cartesian_scalar_grid,
    )
    from msplatform.io.manifest_records import file_record

    count = grid["point_count"]
    if (result.get("status") != "success" or result.get("field_units") != "V"
            or result.get("field_qualification") is not False
            or result.get("active_mesh_tag") != active_mesh_tag
            or result.get("points") != count
            or any(result.get(key) != grid[key] for key in (
                "dimensions", "origin_mm", "pitch_mm", "dataset_tag", "solution_tag"))):
        raise ValueError("COMSOL corridor scalar report differs from the frozen grid")
    census = [result.get(key) for key in ("fem_valid", "strict_conductor_filled", "remaining_invalid")]
    if any(type(n) is not int or n < 0 for n in census) or sum(census) != count:
        raise ValueError("COMSOL corridor scalar report census differs")
    wires = [wire_root / name for name in ("potential.f64", "validity.f64")]
    if any(path.is_symlink() or not path.is_file() for path in wires):
        raise ValueError("COMSOL corridor scalar wire is missing or not a local file")
    potential, validity = (file_record(path, "required_evidence") for path in wires)
    blocks = scalar_wire_blocks(potential, validity, count=count, prefix_bytes=0, expected_valid_count=sum(census[:2]))
    mask = write_cartesian_scalar_grid(destination, grid=dict(grid, frame_id=frame_id), sample_role="filled",
                                      blocks=blocks, block_points=MAX_BLOCK_POINTS)
    return dict(scalar_grid_format=CARTESIAN_SCALAR_GRID_FORMAT, scalar_grid_role="filled", mask_sha256=mask)
