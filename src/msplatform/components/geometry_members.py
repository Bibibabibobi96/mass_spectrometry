"""Provider-owned physical members and their explicitly supplied instance poses."""
from __future__ import annotations

import copy

from msplatform.components.catalog import _from_provider
from msplatform.components.registry import component_descriptor, provider_descriptor
from msplatform.contracts.rigid_transform import RigidTransform


def project_provider_members(instance, interface, resolved, source, pose):
    """Project one admitted provider; whole-Assembly traversal has a separate owner."""
    result = []
    descriptor = component_descriptor(interface['component_id'])
    _from_provider(descriptor.provider_id, resolved, interface, source_design=source)
    member_source = copy.deepcopy(resolved)
    member_interface = copy.deepcopy(interface)
    members = tuple(descriptor.members(member_source, member_interface))
    if member_source != resolved or member_interface != interface:
        raise ValueError('provider member projection mutated its source')
    transform = RigidTransform.from_contract(pose)
    if transform.from_frame_id != interface['local_frame_id']:
        raise ValueError('CAD source frame differs from interface')
    identities = set()
    for member in members:
        if member['member_id'] in identities:
            raise ValueError('duplicate physical member identity')
        identities.add(member['member_id'])
        if member['local_frame_id'] != transform.from_frame_id:
            raise ValueError('member frame differs from its actual pose')
        if member['representation_role'] not in {'physical_solid', 'ideal_surface'}:
            raise ValueError('unknown physical representation')
        for ref in member['source_refs']:
            value = resolved
            for token in ref.split('/')[1:]:
                value = value[int(token)] if isinstance(value, (list, tuple)) else value[token]
        result.append(dict(copy.deepcopy(member), instance_id=instance, transform=copy.deepcopy(pose)))
    return result


def component_geometry_members(component):
    """Project a validated Component in its original local frame."""
    from msplatform.components.model import ResolvedComponent
    if not isinstance(component, ResolvedComponent):
        raise ValueError("resolved Component required")
    interface = component.assembly_interface
    instance = provider_descriptor(component.provider_id).component_id
    if interface.get("component_id") != instance:
        raise ValueError("Component interface differs from its registered identity")
    pose = RigidTransform.identity(interface["local_frame_id"]).to_contract()
    return project_provider_members(instance, interface, component.resolved_design, component.source_design, pose)
