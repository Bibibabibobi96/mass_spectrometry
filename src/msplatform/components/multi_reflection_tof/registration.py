"""multi_reflection_tof provider-local Assembly capabilities."""
from msplatform.components.registry import ProviderDescriptor
from msplatform.contracts.machine_contracts import ContractError

def resolve(design, profile):
    from msplatform.components.multi_reflection_tof.provider import resolve_component
    result = resolve_component(design, geometry_profile_id=profile)
    return result['resolved_design'], result['assembly_interface']

def validate(source, resolved, interface):
    expected, canonical = resolve(source, interface.get('geometry_profile_id'))
    if canonical != interface or expected != resolved:
        raise ContractError('multi_reflection_tof: resolved design or interface differs from its explicit source')

def members(resolved, interface):
    from msplatform.components.multi_reflection_tof.geometry_members import iter_geometry_members
    return iter_geometry_members(resolved)

DESCRIPTOR = ProviderDescriptor('multi_reflection_tof', 'multi_reflection_tof', resolve, validate, members, ('msplatform.components.multi_reflection_tof', 'msplatform.components.orthogonal_accelerator', 'msplatform.components.ion_processor'))
