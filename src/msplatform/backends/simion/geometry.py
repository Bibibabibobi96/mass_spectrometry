"""Physical body rendering and conservative envelope/contact kernels.

These primitives do not resolve a composite provider or produce an assembly plan.
"""
from __future__ import annotations

import math

from msplatform.contracts.rigid_transform import FramedPosition, RigidTransform
from msplatform.components.rf_multipole.face_sections import local_face_conductor_sections
from msplatform.adapters.simion.rf_geometry import render_physical_gem
from msplatform.adapters.simion.gem_primitives import format_number as _fmt
from msplatform.backends.simion.accelerator_renderer import render_accelerator_local_geometry

MULTIPOLE_ROTATION = ((0., 0., 1.), (1., 0., 0.), (0., 1., 0.))


def _require_domain_contains(box: dict, multipoles: list[tuple[dict, tuple]], accelerator: dict,
                             *, entrance_opening: dict | None = None) -> None:
    """Check conservative provider envelopes, without altering a physical face."""
    envelopes = []
    for multipole, translation in multipoles:
        _require_multipole_domain_contains(box, multipole, translation)
    half = float(accelerator["shield_outer_width_mm"]) / 2
    x, y = float(accelerator["axis_x_mm"]), float(accelerator["axis_y_mm"])
    if entrance_opening is None:
        envelopes.append(((x-half, y-half, float(accelerator["shield_back_z_mm"])),
                          (x+half, y+half, float(accelerator["grid2_z_mm"]))))
    else:
        port_x, port_y, port_z = entrance_opening["center_mm"]
        dy, dz = entrance_opening["width_mm"]/2, entrance_opening["height_mm"]/2
        envelopes.append(((port_x, port_y-dy, port_z-dz),
                          (port_x+float(accelerator["shield_wall_mm"]), port_y+dy, port_z+dz)))
    for lower, upper in envelopes:
        if any(lower[index] < box[f"{axis}_min"] - 1e-9 or upper[index] > box[f"{axis}_max"] + 1e-9
               for index, axis in enumerate("xyz")):
            raise ValueError("PA bounds clip a provider physical envelope")


def _require_multipole_domain_contains(box: dict, multipole: dict, translation: tuple) -> None:
    geometry = multipole["geometry_mm"]
    rods = geometry["rod_array"]["rods"]
    radius = max(math.hypot(rod["center_x_mm"], rod["center_y_mm"]) + rod["radius_mm"] for rod in rods)
    axial_min, axial_max = geometry["rod_z_min"], geometry["rod_z_max"]
    for body in geometry["enclosure_layout"]["bodies"]:
        radius = max(radius, body["outer_radius_mm"])
        axial_min = min(axial_min, body["z_min_mm"])
        axial_max = max(axial_max, body["z_max_mm"])
    tx, ty, tz = translation
    lower = (tx + axial_min, ty - radius, tz - radius)
    upper = (tx + axial_max, ty + radius, tz + radius)
    if any(lower[index] < box[f"{axis}_min"] - 1e-9 or upper[index] > box[f"{axis}_max"] + 1e-9
           for index, axis in enumerate("xyz")):
        raise ValueError("PA bounds clip a provider physical envelope")


def render_frontend_body(
    multipoles: list[tuple[dict, tuple, dict[int | str, int]]], *, accelerator_projection: dict,
    cell_mm_xyz: dict, accelerator_electrodes: dict,
    render_intermediate2_sheet: bool,
    include_multipole: bool = True,
    scientific_groups: bool = False,
) -> str:
    """Render the complete physical body after the assembly pose is validated.

    Cells retain the providers' Boolean subtraction overruns, not a PA domain.
    Reuse this returned body unchanged when wrapping additional numerical domains.
    """
    cells = cell_mm_xyz
    native_cells = dict(x=cells["y"], y=cells["z"], z=cells["x"])
    native_lines = []
    if include_multipole:
        for multipole_resolved, multipole_translation_mm, multipole_electrode_ids in multipoles:
            native_body = render_physical_gem(multipole_resolved, native_cells,
                **({'electrode_group_native_ids': multipole_electrode_ids} if scientific_groups else
                   {'electrode_ids': multipole_electrode_ids}))
            native_lines.extend([
                "  locate(" + ",".join(_fmt(value) for value in multipole_translation_mm) + ",1,90,90,0) {",
                native_body.rstrip(), "  }",
            ])
    accelerator_body = render_accelerator_local_geometry(
        accelerator_projection, cell_x_mm=cells["x"], cell_z_mm=cells["z"],
        electrodes=accelerator_electrodes, render_intermediate2_sheet=render_intermediate2_sheet,
    )
    # Official locate order: rt about X, el about Z, az about Y. Ry90 Rz90
    # equals the validated single recipe rotation; no numerical origin is here.
    return "\n".join([*native_lines, *accelerator_body])


def _multipole_face_sections(resolved: dict, pose: RigidTransform, side: str) -> list[tuple]:
    """Place provider-owned face sections in the validated OA frame, in mm."""
    sections = []
    for section in local_face_conductor_sections(resolved, side=side):
        center = pose.transform_position(FramedPosition(pose.from_frame_id, section.center_mm)).coordinates_mm
        label = f'{section.role} group {section.electrode_group_id} member {section.member_ref}'
        sections.append((label, center, section.inner_radius_mm, section.outer_radius_mm, section.is_grounded))
    return sections


def _oa_ground_face_rectangles(geometry: dict, opening: dict) -> list[tuple]:
    """Finite outer side face minus the physical aperture; a cylinder has a tangent line."""
    half = geometry['shield_outer_width_mm'] / 2 if geometry['cross_section'] == 'square' else 0.
    left, right = geometry['axis_y_mm'] - half, geometry['axis_y_mm'] + half
    bottom, top = geometry['shield_back_z_mm'], geometry['grid2_z_mm']
    _, y, z = opening['center_mm']
    hole_left, hole_right = y - opening['width_mm']/2, y + opening['width_mm']/2
    hole_bottom, hole_top = z - opening['height_mm']/2, z + opening['height_mm']/2
    rectangles = [(left, right, bottom, bottom + geometry['shield_wall_mm']),
                  (left, min(right,hole_left), bottom, top),
                  (max(left,hole_right), right, bottom, top),
                  (max(left,hole_left), min(right,hole_right), bottom, min(top,hole_bottom)),
                  (max(left,hole_left), min(right,hole_right), max(bottom,hole_top), top)]
    return [rect for rect in rectangles if rect[0] <= rect[1] and rect[2] <= rect[3]]


def _require_separate_face_conductors(upstream: str, sections: list[tuple], downstream: str,
                                      target_sections: list[tuple] | None, oa: dict, opening: dict) -> None:
    """Reject actual coplanar contact of independent conductors, not a bare/gap label.

    This circular-section check is not a general collision or HV clearance certificate.
    Grounded shells may join the grounded OA shield or another grounded shell.
    """
    for label, center, inner, outer, ground in sections:
        if target_sections is not None:
            for other_label, other_center, other_inner, other_outer, other_ground in target_sections:
                distance = math.dist(center[1:], other_center[1:])
                if (not (ground and other_ground) and math.isclose(center[0], other_center[0], abs_tol=1e-9, rel_tol=0)
                        and distance <= outer + other_outer and distance + outer >= other_inner
                        and distance + other_outer >= inner):
                    raise ValueError(f'{upstream} {label} contacts {downstream} {other_label} at the mechanical face')
        elif not ground:
            for left, right, bottom, top in _oa_ground_face_rectangles(oa, opening):
                y, z = center[1:]
                nearest = math.hypot(max(left-y, 0., y-right), max(bottom-z, 0., z-top))
                farthest = max(math.hypot(y-a, z-b) for a in (left,right) for b in (bottom,top))
                if nearest <= outer and farthest >= inner:
                    raise ValueError(f'{upstream} {label} contacts {downstream} grounded shield at the mechanical face')
