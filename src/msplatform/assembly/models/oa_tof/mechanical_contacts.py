"""Physical conductor sections and conservative RF/OA mechanical face contacts."""
import math
from msplatform.contracts.rigid_transform import FramedPosition, RigidTransform


def multipole_face_sections(source_sections, pose: RigidTransform) -> list[tuple]:
    """Place provider-owned face sections in the validated OA frame, in mm."""
    sections = []
    for section in source_sections:
        center = pose.transform_position(FramedPosition(pose.from_frame_id, section.center_mm)).coordinates_mm
        label = f'{section.role} group {section.electrode_group_id} member {section.member_ref}'
        sections.append((label, center, section.inner_radius_mm, section.outer_radius_mm, section.is_grounded))
    return sections


def oa_ground_face_rectangles(geometry: dict, opening: dict) -> list[tuple]:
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


def require_separate_face_conductors(upstream: str, sections: list[tuple], downstream: str,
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
            for left, right, bottom, top in oa_ground_face_rectangles(oa, opening):
                y, z = center[1:]
                nearest = math.hypot(max(left-y, 0., y-right), max(bottom-z, 0., z-top))
                farthest = max(math.hypot(y-a, z-b) for a in (left,right) for b in (bottom,top))
                if nearest <= outer and farthest >= inner:
                    raise ValueError(f'{upstream} {label} contacts {downstream} grounded shield at the mechanical face')
