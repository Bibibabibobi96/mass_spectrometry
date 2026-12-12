"""Physical detector placement shared by Assembly tracer adapters."""
import math

from msplatform.contracts.rigid_transform import RigidTransform


def resolve_detector_surface(assembly, members, *, instance_id=None):
    """Resolve an authored physical face, not a native hit.

    Default selection preserves the existing single-reflection detector route.
    Other projects must explicitly select their mounted detector instance.
    """
    from msplatform.components.catalog import downstream_detector_active_face
    from msplatform.contracts.rigid_transform import FramedPosition, FramedVector
    from msplatform.io.file_identity import canonical_json_sha256

    layout = assembly.composition_plan
    scope = layout['scope']['instance_ids']
    if instance_id is None:
        names = [name for name in scope
                 if layout['components'][name]['component_id'] == 'single_reflection_tof']
        if not names:
            return None
        if len(names) != 1:
            raise ValueError('detector observation requires exactly one selected TOF component')
        name = names[0]
    else:
        if instance_id not in scope or layout['components'][instance_id]['component_id'] not in {
                'single_reflection_tof', 'multi_reflection_tof'}:
            raise ValueError('detector observation requires a selected supported detector instance')
        name = instance_id
    design = assembly.components_resolved[name]
    instances = [row for row in layout['composition']['instances'] if row['instance_id'] == name]
    detectors = [row for row in members if row['instance_id'] == name and row['member_id'] == 'detector']
    if len(instances) != 1 or len(detectors) != 1 or detectors[0]['representation_role'] != 'physical_solid':
        raise ValueError('authored detector requires one projected physical detector member')
    transform = instances[0]['transform']
    if detectors[0]['transform'] != transform:
        raise ValueError('detector geometry transform differs from the frozen Assembly')
    pose = RigidTransform.from_contract(transform)
    frame = layout['components'][name]['local_frame_id']
    if pose.from_frame_id != frame or pose.to_frame_id != layout['assembly_frame_id']:
        raise ValueError('detector frame does not match the field projection')
    if layout['components'][name]['component_id'] == 'single_reflection_tof':
        face = downstream_detector_active_face(design)
        shape = {'radius_mm': face['radius_mm']}
    else:
        detector = design['detector']
        box = detector['box']
        if (detector['normal_project'] != '+z' or type(detector['id']) is not int
                or not isinstance(box, list) or len(box) != 6
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in box)
                or any(lo >= hi for lo, hi in zip(box[:3], box[3:], strict=True))):
            raise ValueError('MR detector requires its resolved positive-z rectangular solid')
        middle = [(lo + hi) / 2 for lo, hi in zip(box[:3], box[3:], strict=True)]
        sizes = [hi - lo for lo, hi in zip(box[:3], box[3:], strict=True)]
        member = detectors[0]
        if (member['shape'] != dict(kind='box', center_mm=middle, size_mm=sizes)
                or member.get('source_refs') != ['/detector'] or member.get('local_frame_id') != frame):
            raise ValueError('MR detector solid differs from its resolved detector bounds')
        face = {'center_mm': [*middle[:2], box[5]], 'normal': [0., 0., 1.]}
        axes = [pose.transform_vector(FramedVector(frame, axis)).components for axis in
                ((1., 0., 0.), (0., 1., 0.))]
        shape = {'rectangle': {'axes': [list(axis) for axis in axes],
                               'half_widths_mm': [size / 2 for size in sizes[:2]]},
                 'electrode_id': detector['id']}
    center = pose.transform_position(FramedPosition(frame, tuple(face['center_mm']))).coordinates_mm
    normal = pose.transform_vector(FramedVector(frame, tuple(face['normal']))).components
    return {'surface_id': 'detector_active_face', 'instance_id': name, 'member_id': 'detector',
            'frame_id': pose.to_frame_id, 'center_mm': list(center), 'normal': list(normal),
            **shape, 'component_resolved_sha256': canonical_json_sha256(design),
            'component_interface_sha256': canonical_json_sha256(layout['components'][name])}


def detector_surface_contains(face, position_mm, *, plane_tolerance_mm):
    """Test geometric plane and aperture membership; this is not a hit test."""
    if (type(plane_tolerance_mm) not in (int, float) or not math.isfinite(plane_tolerance_mm)
            or plane_tolerance_mm < 0 or len(position_mm) != 3
            or any(type(value) not in (int, float) or not math.isfinite(value) for value in position_mm)):
        raise ValueError('detector probe requires finite point and plane tolerance')
    offset = [value - center for value, center in zip(position_mm, face['center_mm'], strict=True)]
    signed_normal = sum(a * b for a, b in zip(offset, face['normal'], strict=True))
    if abs(signed_normal) > plane_tolerance_mm:
        return False
    if 'rectangle' in face:
        return all(abs(sum(a * b for a, b in zip(offset, axis, strict=True))) < width
                   for axis, width in zip(face['rectangle']['axes'], face['rectangle']['half_widths_mm'], strict=True))
    return sum((delta - signed_normal * normal)**2
               for delta, normal in zip(offset, face['normal'], strict=True)) <= face['radius_mm']**2


def project_incident_detector_plane(face, transform, *, offset_mm, plane_tolerance_mm):
    """Place a non-material plane outside the active face, preserving its aperture."""
    from msplatform.contracts.rigid_transform import FramedVector, PlaneSurface

    if (type(offset_mm) not in (int, float) or not math.isfinite(offset_mm) or offset_mm <= 0.
            or type(plane_tolerance_mm) not in (int, float) or not math.isfinite(plane_tolerance_mm)
            or plane_tolerance_mm < 0.):
        raise ValueError('incident detector plane requires finite positive offset and valid plane tolerance')
    mounted = PlaneSurface(face['frame_id'], tuple(face['center_mm']), tuple(face['normal']))
    local = transform.transform_plane(mounted)
    normal = local.normal
    center = tuple(p + offset_mm*n for p, n in zip(local.center_mm, normal, strict=True))
    along = sum((p-c)*n for p, c, n in zip(center, local.center_mm, normal, strict=True))
    if not all(map(math.isfinite, center)) or along <= plane_tolerance_mm:
        raise ValueError('incident detector plane must lie distinctly in front of the active face')
    if 'rectangle' in face:
        rectangle = face['rectangle']
        axes = [transform.transform_vector(FramedVector(face['frame_id'], tuple(axis))).components
                for axis in rectangle['axes']]
        shape = dict(rectangle=dict(axes=[list(axis) for axis in axes], half_widths_mm=rectangle['half_widths_mm']))
    else:
        shape = dict(radius_mm=face['radius_mm'])
    plane = PlaneSurface(local.frame_id, center, normal)
    return plane, dict(frame_id=plane.frame_id, instance_id=face['instance_id'], surface_id='detector_incident_plane',
        center_mm=list(center), normal=list(normal), **shape, offset_mm=offset_mm,
        plane_tolerance_mm=plane_tolerance_mm)
