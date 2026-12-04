"""COMSOL same-mesh source export and completed scalar-window format checks."""
from __future__ import annotations
from pathlib import Path
from typing import Any, Callable
from msplatform.adapters.comsol.resources import native_resource_text

def _sealed_export_plan(manifest: Path, grid: dict[str, Any], model: Path,
                        dataset: dict[str, Any], *, record: Callable, read: Callable) -> tuple[Path, dict[str, Any]]:
    """Bind one sealed export's exact grid and stored model/solution, without PA I/O."""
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
    return path, plan


def _window_completed(local: Path, window: dict[str, Any], plan: dict[str, Any],
                      authority: dict[str, Any], geometry: dict[str, Any], *, read: Callable) -> bool:
    """Require the corridor window's frozen identity and complete scalar export."""
    required = ("result.json", "field_v.pa", "field_valid.pa", "frozen_input.json",
                "resolved_geometry.json", "plan.json")
    if not all((local / name).is_file() for name in required):
        return False
    result, frozen = read(local / "result.json"), read(local / "plan.json")
    grid = window["export_grid"]
    return (result.get("status") == "success" and result.get("field_units") == "V"
            and result.get("active_mesh_tag") == plan["active_mesh_tag"]
            and all(result.get(k) == grid[k] for k in
                    ("origin_mm", "pitch_mm", "dimensions", "dataset_tag", "solution_tag"))
            and all(frozen.get(k) == v for k, v in grid.items())
            and frozen.get("source_mph") == plan["source_mph"]
            and frozen.get("active_mesh_tag") == plan["active_mesh_tag"]
            and frozen.get("active_box_mm") == window["active_box_mm"]
            and read(local / "frozen_input.json") == authority
            and read(local / "resolved_geometry.json") == geometry)


TASK_SOURCE = native_resource_text("solve_mr_corridor_field.m")
