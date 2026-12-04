"""Physical detector placement shared by Assembly tracer adapters."""
from msplatform.contracts.rigid_transform import RigidTransform


def resolve_detector_surface(assembly, members):
    """Resolve the physical detector disk in the frozen Assembly frame."""
    from msplatform.components.catalog import downstream_detector_active_face
    from msplatform.contracts.rigid_transform import FramedPosition, FramedVector
    from msplatform.io.file_identity import canonical_json_sha256

    layout = assembly.composition_plan
    names = [name for name in layout['scope']['instance_ids']
             if layout['components'][name]['component_id'] == 'single_reflection_tof']
    if not names:
        return None
    if len(names) != 1:
        raise ValueError('detector observation requires exactly one selected TOF component')
    name = names[0]
    design = assembly.components_resolved[name]
    face = downstream_detector_active_face(design)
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
    center = pose.transform_position(FramedPosition(frame, tuple(face['center_mm']))).coordinates_mm
    normal = pose.transform_vector(FramedVector(frame, tuple(face['normal']))).components
    return {'surface_id': 'detector_active_face', 'instance_id': name, 'member_id': 'detector',
            'frame_id': pose.to_frame_id, 'center_mm': list(center), 'normal': list(normal),
            'radius_mm': face['radius_mm'], 'component_resolved_sha256': canonical_json_sha256(design),
            'component_interface_sha256': canonical_json_sha256(layout['components'][name])}
