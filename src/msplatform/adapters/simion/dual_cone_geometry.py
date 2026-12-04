"""Compile the resolved dual-cone geometry to one monolithic SIMION GEM."""

from __future__ import annotations

import math
from pathlib import Path
from typing import Any

from msplatform.adapters.simion.rf_geometry import render_grouped_rod_array_gem
from msplatform.adapters.simion import dual_cone_grid


ELECTRODE_IDS = (1, 2, 3, 11, 12, 21, 22)




def _number(value: float) -> str:
    number = float(value)
    if not math.isfinite(number):
        raise ValueError("GEM values must be finite")
    return format(number, ".15g")


def _cone_electrode(cone: dict[str, Any], electrode_id: int, radius: float) -> str:
    from msplatform.components.dual_cone_tandem_quadrupole.geometry_members import cone_shell_profile

    (z0, outer0), (outer_z1, _), (inner_z1, _), (_, inner0) = cone_shell_profile(cone, radius)
    return (
        f"  e({electrode_id}) {{ rotate_y(-90) {{ revolve_xy() {{ polyline("
        f"{_number(z0)},{_number(outer0)},{_number(outer_z1)},{_number(radius)},"
        f"{_number(inner_z1)},{_number(radius)},{_number(z0)},{_number(inner0)}) }} }} }}"
    )


def _aperture_plate_electrode(plate: dict[str, Any], electrode_id: int) -> str:
    z0 = float(plate["upstream_face_z_mm"])
    thickness = float(plate["thickness_mm"])
    radius = float(plate["outer_radius_mm"])
    aperture = float(plate["aperture_radius_mm"])
    return "\n".join(
        [
            f"  e({electrode_id}) {{ fill {{",
            f"    within {{ cylinder(0,0,{_number(z0)},{_number(radius)},{_number(radius)},{_number(thickness)}) }}",
            f"    notin_inside {{ cylinder(0,0,{_number(z0)},{_number(aperture)},{_number(aperture)},{_number(thickness)}) }}",
            "  } }",
        ]
    )




def compile_geometry_grid(resolved, numerics):
    """Resolve the existing Component metal envelope for native compilation."""
    from msplatform.components.dual_cone_tandem_quadrupole.geometry_members import conservative_flat_rod_bounds
    return dual_cone_grid.geometry_grid(resolved, numerics,
        metal_bounds=conservative_flat_rod_bounds(resolved))


def render_gem(resolved: dict[str, Any], numerics: dict[str, Any]) -> str:
    grid = compile_geometry_grid(resolved, numerics)
    mmgu = grid["dx_mm"]
    transverse_span = (grid["nx"] - 1) * mmgu
    transverse_y_span = (grid["ny"] - 1) * mmgu
    axial_span = (grid["nz"] - 1) * mmgu
    geometry = resolved["geometry_mm"]
    radius = float(geometry["low_pressure_enclosure"]["radius_mm"])
    offset_x, offset_y, offset_z = dual_cone_grid.device_to_workbench_offsets(numerics)
    lines = [
        "; Generated from config/resolved_geometry.json; do not edit.",
        "; Device-to-array map is governed by config/simion_solver_numerics.json.",
        "; C0 limitation: stage-1 upstream faces are flat at the minimum resolved z.",
        "; The cone-following cut remains blocked pending a governed project CSG mask.",
        f"# local mmgu = {_number(mmgu)}",
        f"pa_define($({_number(transverse_span)}/mmgu+1),$({_number(transverse_y_span)}/mmgu+1),$({_number(axial_span)}/mmgu+1),"
        "planar,non-mirror,electric,,$(mmgu),surface=fractional)",
        "",
        f"locate({_number(offset_x)},{_number(offset_y)},{_number(offset_z)}) {{",
        _cone_electrode(geometry["first_cone"], 1, radius),
        _cone_electrode(geometry["second_cone"], 2, radius),
        render_grouped_rod_array_gem(
            geometry["stage_1_elliptical_quadrupole"]["rod_array"],
            electrode_group_ids={1: 11, 2: 12},
        ).rstrip(),
        render_grouped_rod_array_gem(
            geometry["stage_2_round_quadrupole"]["rod_array"],
            electrode_group_ids={1: 21, 2: 22},
        ).rstrip(),
        _aperture_plate_electrode(geometry["downstream_aperture_plate"], 3),
        "}",
        "",
    ]
    return "\n".join(lines)


def native_geometry_specification(resolved, numerics, solver):
    """One actual raw-geometry/witness request for fresh and saved stages."""
    solver = Path(solver)
    raw = solver / "dual_cone_tandem.pa#"
    grid = compile_geometry_grid(resolved, numerics)
    offsets = numerics["workbench"]["coordinate_mapping"]["device_to_workbench_offset_mm"]
    return dict(
        schema_version=1,
        role="simion_frontend_raw_geometry",
        domain_id="dual_cone",
        gem=str(solver / "dual_cone_tandem.gem"),
        output=str(raw),
        grid=grid,
        physical_samples=[
            dict(
                gu=[round(offsets["x"] / grid["dx_mm"]), round(offsets["y"] / grid["dy_mm"]), 1],
                metal=False,
                label="upstream_axis_vacuum",
            )
        ],
        electrode_witness_ids=list(ELECTRODE_IDS),
        fractional_surface=str(raw.with_suffix(".pa-surf")),
        surface_witnesses=str(solver / "dual_cone_surface.csv"),
    )


def device_placement(resolved, numerics, placement=None):
    """Resolve one proper device-to-world pose; omission reads legacy translation.

    The numerical offset embeds the local device in its PA grid. It remains
    independent of an explicitly requested world placement.
    """
    from msplatform.contracts.rigid_transform import RigidTransform

    local = resolved["coordinate_frame"]["frame_id"]
    if placement is None:
        return RigidTransform(local, "dual_cone_workbench",
                              ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
                              dual_cone_grid.device_to_workbench_offsets(numerics))
    value = placement if isinstance(placement, RigidTransform) else RigidTransform.from_contract(placement)
    if value.from_frame_id != local:
        raise ValueError("dual-cone placement source frame differs from the resolved device")
    return value



def native_instance_pose(resolved, numerics, placement=None):
    """Compose the already embedded array frame into the requested world frame."""
    from msplatform.contracts.rigid_transform import RigidTransform
    from msplatform.adapters.simion.iob_placement import rigid_iob_placement

    world = device_placement(resolved, numerics, placement)
    embedded = RigidTransform(world.from_frame_id, world.from_frame_id + ".simion_array",
                              ((1, 0, 0), (0, 1, 0), (0, 0, 1)),
                              dual_cone_grid.device_to_workbench_offsets(numerics))
    array_to_world = embedded.inverse().then(world)
    native = rigid_iob_placement(array_to_world.to_contract())
    return array_to_world.to_contract(), {key: value for key, value in native.items() if key not in {"ox", "oy", "oz"}}
