"""Frontend physical instance selection and recorded scientific group coverage."""
from msplatform.assembly.electrode_binding import validate_electrode_bindings


def composite_frontend_instances(plan: dict) -> tuple[tuple[str, ...], str]:
    """Select all native multipoles and the one oaTOF body in scope."""
    multipoles, analyzers = [], []
    for instance_id in plan['scope']['instance_ids']:
        project = plan['components'][instance_id]['component_id']
        if project == 'single_reflection_oa_tof_mass_analyzer':
            analyzers.append(instance_id)
        elif project == 'rf_multipole_ion_optics':
            multipoles.append(instance_id)
        else:
            raise ValueError(f'{instance_id}: native single-reflection renderer/field/drive is unsupported for {project}')
    if len(analyzers) != 1:
        raise ValueError(f'native single-reflection requires one oaTOF and zero or more multipoles; '
                         f'oaTOF={analyzers}, multipoles={multipoles}')
    return tuple(multipoles), analyzers[0]


def split_frontend_instances(plan: dict) -> tuple[tuple[str, ...], str, str]:
    """Select distinct RF, OA and downstream providers from a contained composition."""
    if type(plan.get("schema_version")) is not int or plan["schema_version"] != 9:
        raise ValueError("split native frontend requires composition plan9")
    multipoles, accelerators, analyzers = [], [], []
    for instance in plan["scope"]["instance_ids"]:
        project = plan["components"][instance]["component_id"]
        if project == "rf_multipole_ion_optics":
            multipoles.append(instance)
        elif project == "orthogonal_accelerator":
            accelerators.append(instance)
        elif project == "single_reflection_tof":
            analyzers.append(instance)
        else:
            raise ValueError(f"{instance}: unsupported split native component {project}")
    if len(accelerators) != 1 or len(analyzers) != 1:
        raise ValueError("split native frontend requires exactly one OA and one independent TOF")
    return tuple(multipoles), accelerators[0], analyzers[0]


def validate_frontend_binding_coverage(plan, domain, record, multipoles, downstream):
    """Check scoped scientific groups and their frozen provider binding records."""
    scope = {instance: [row['electrode_group_id'] for row in plan['components'][instance]['component_electrodes']]
             for instance in multipoles}
    scope[downstream] = domain['electrode_group_ids']
    interfaces = {instance: plan['components'][instance] for instance in plan['scope']['instance_ids']}
    validate_electrode_bindings(interfaces, record, field_domain_id=domain['domain_id'],
        provider_inputs=record['provider_inputs'], electrode_group_scope=scope)
    return scope
