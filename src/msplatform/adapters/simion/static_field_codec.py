"""Decode SIMION static-field consumer views and collision occupancy headers."""
from __future__ import annotations
from decimal import Decimal
from pathlib import Path
from typing import Any

from msplatform.adapters.simion.resources import structural_seed_path

def validate_native_consumer_view(value: Any) -> dict[str, Any] | None:
    """Validate the storage-only centre-plane view, not a reduced field solve."""
    if value is None:
        return None
    if value != {"kind": "x_symmetry_plane", "stored_x_nodes": 5}:
        raise ValueError("unsupported native consumer_view; five-node x symmetry plane required")
    return dict(value)


def verify_collision_overlay_payload(plan: dict, pa_path: str | Path) -> None:
    """Verify the actual collision-only PA header inside existing guards."""
    from msplatform.adapters.simion.collision_pa import collision_pa_header, COLLISION_NOTREFINABLE_FLAG
    header = collision_pa_header(Path(pa_path))
    if (header.symmetry != 1 or header.raw_mirror & 7 != 1
            or not header.raw_mirror & COLLISION_NOTREFINABLE_FLAG
            or [header.nx, header.ny, header.nz] != plan["dimensions"]
            or [header.dx_mm, header.dy_mm, header.dz_mm] != plan["pitch_mm"]):
        raise ValueError("collision overlay PA grid/symmetry differs")


def collision_workbench_layout(binding: dict[str, Any]) -> dict[str, Any]:
    """Project the loader-verified IP collision topology without changing fields."""
    roles = ["global_fallback", "native_corridor", "ion_processor_collision", "detector"]
    overlay = binding.get("collision_overlay")
    if overlay is not None:
        if (overlay.get("schema_version") != 1 or overlay.get("role") != "mrtof_analyzer_collision_overlay"
                or not binding.get("source_descriptor_path")):
            raise ValueError("Collision patch requires the verified overlay descriptor")
        roles.append("analyzer_collision_patch")
    if [item["role"] for item in binding["instances"]] != roles:
        raise ValueError("IP collision instances differ from the verified four/five-role topology")
    priority = dict(schema_version=1, role="mrtof_native_corridor_iob_priority_contract",
        accelerator_provider="ion_processor",
        instances=[dict(role=role, priority_number=index) for index, role in enumerate(roles, 1)])
    if overlay is not None:
        priority["collision_overlay"] = dict(overlay, pa_path=binding["instances"][4]["pa_path"])
    return dict(roles=roles, priority=priority,
        seed=str(structural_seed_path(len(roles))))


def compile_memory_consumer_crops(contract: dict[str, Any], reference: dict[str, Any],
                                  binding: dict[str, Any]) -> dict[str, Any]:
    """Project frozen stored-x authority into in-memory views of full solved mirrors."""
    targets = contract["simion"]["numerical_profiles"]["native_static_field"]["target_layout"]["windows"]
    reference_windows = reference["field_binding"]["refinement_windows"]
    if len(targets) != len(reference_windows):
        raise ValueError("Frozen MR window policy order differs from its reference")
    available = {window["name"]: window for window in binding["refinement_windows"]}
    crops = {}
    for reference_window, target in zip(reference_windows, targets):
        if "stored_xmax_mm" not in target:
            continue
        name = reference_window["name"]
        if name not in {"positive_integer_grid_a", "negative_integer_grid_a"}:
            raise ValueError("In-memory crop is restricted to mirror field windows")
        level = available[name]
        grid = level["grid"]
        if grid["pitch_mm"][0] != target["pitch_mm"][0]:
            raise ValueError("Memory consumer x pitch differs from the frozen window policy")
        xmax, origin, pitch = (Decimal(str(value)) for value in (
            target["stored_xmax_mm"], grid["origin_mm"][0], grid["pitch_mm"][0]))
        points = (xmax-origin)/pitch
        if origin != 0 or points != points.to_integral_value():
            raise ValueError("Stored mirror x limit must align with its x-mirror grid")
        source_dimensions = list(grid["dimensions"])
        dimensions = [int(points)+1, *source_dimensions[1:]]
        if not 1 < dimensions[0] <= source_dimensions[0]:
            raise ValueError("Mirror consumer crop exceeds the source grid")
        active_xmax = max(Decimal(str(abs(value))) for value in level["active_box_mm"][0])
        if active_xmax+pitch > xmax:
            raise ValueError("Mirror consumer crop lacks the existing gradient halo")
        crops[name] = dict(source_dimensions=source_dimensions, consumer_dimensions=dimensions,
                           start_grid=[0, 0, 0], width_grid=[value-1 for value in dimensions])
    return crops


def native_projection(binding: dict[str, Any]) -> dict[str, Any]:
    def level(item):
        grid = item["grid"]
        return dict(mode="native_static_pa", scalar_pa=item["sources"]["scalar_pa"],
                    origin_mm=grid["origin_mm"], pitch_mm=grid["pitch_mm"], dimensions=grid["dimensions"], symmetry="x")
    result = level(binding)
    result.update(accelerator_provider="ion_processor", assembly_scope="full_c0_ion_processor_replacement",
                  analyzer_voltages_v=binding["authority"]["analyzer_electrode_voltages_v"],
                  collision_pa_path=binding["instances"][1]["pa_path"],
                  collision_geometry_pa_paths=[item["pa_path"] for item in binding["instances"]
                                               if item["role"] in ("ion_processor_collision", "detector")],
                  refinement_windows=[dict(level(item), name=item["name"], active_box_mm=item["active_box_mm"])
                                      for item in binding["refinement_windows"]])
    if binding.get("collision_overlay"):
        result["collision_overlay"] = collision_workbench_layout(binding)["priority"]["collision_overlay"]
    return result
