"""Compose explicit source registration with the selected dual-cone Assembly pose."""
from msplatform.contracts.rigid_transform import RigidTransform


def source_placement(source_spec, device_to_world, *, source_to_device=None):
    """Require exact source/device frame binding and preserve the declared pose."""
    world = (device_to_world if isinstance(device_to_world, RigidTransform)
             else RigidTransform.from_contract(device_to_world))
    if source_to_device is None:
        if source_spec["frame_id"] != world.from_frame_id:
            raise ValueError("source frame requires an explicit source-to-device rigid transform")
        registration = RigidTransform.identity(world.from_frame_id)
    else:
        registration = (source_to_device if isinstance(source_to_device, RigidTransform)
                        else RigidTransform.from_contract(source_to_device))
        if (registration.from_frame_id != source_spec["frame_id"]
                or registration.to_frame_id != world.from_frame_id):
            raise ValueError("source-to-device rigid transform frame binding differs")
    return registration.then(world), registration
