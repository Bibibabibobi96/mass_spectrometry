"""SIMION group/slot codecs over explicit compiled or recorded binding facts."""
from msplatform.adapters.simion.rf_electrode_mapping import SIMION_MAX_ADJUSTABLE_ELECTRODE_ID


def _electrodes(mapping: dict, ring_count: int, three_zone: bool,
                multipole_bindings: dict[str, dict[int | str, int]]) -> None:
    required = {"grounded_shield_id", "accelerator_repeller_id", "accelerator_grid1_id",
                "accelerator_grid2_id", "accelerator_ring_ids"}
    if three_zone:
        required.add("accelerator_intermediate2_id")
    if set(mapping) != required or len(mapping["accelerator_ring_ids"]) != ring_count:
        raise ValueError("accelerator electrode mapping must match all rendered planes and rings")
    values = [value for key, value in mapping.items() if key != "accelerator_ring_ids"]
    values += list(mapping["accelerator_ring_ids"])
    values += [value for binding in multipole_bindings.values() for value in binding.values()]
    if (any(type(value) is not int or not 1 <= value <= SIMION_MAX_ADJUSTABLE_ELECTRODE_ID for value in values)
            or len(values) != len(set(values))):
        raise ValueError("assembly electrical groups require distinct valid solver electrode IDs")


def frontend_electrode_maps(geometry: dict) -> tuple[dict[str, dict[int | str, int]], dict]:
    """Read the actual selected instances' native-group and OA-role mappings.

    These mappings apply to the shared body in every numerical domain. They
    neither select a physical scope nor assign voltages or component poses.
    """
    if geometry.get("role") != "simion_split_oa_tof_geometry":
        raise ValueError("current frontend projection requires independent OA + TOF geometry")
    if type(geometry['composition_plan'].get('schema_version')) is not int or geometry['composition_plan']['schema_version'] != 9:
        raise ValueError("current frontend projection requires composition plan9")
    oa, tof = geometry['oa_instance_id'], geometry['tof_instance_id']
    selected = geometry['composition_plan']['scope']['instance_ids']
    if oa == tof or oa not in selected or tof not in selected or len(selected) != len(set(selected)):
        raise ValueError("compiled frontend instance facts differ from selected scope")
    multipoles = tuple(instance for instance in selected if instance not in {oa, tof})
    bindings = geometry["electrode_bindings"]
    if set(bindings) != {oa, *multipoles}:
        raise ValueError("split frontend bindings differ from selected physical instances")
    derived_order = tuple(sorted(multipoles, key=lambda name: tuple(sorted(bindings[name].values()))))
    published_order = geometry.get('rf_instance_order')
    if published_order is not None and (not isinstance(published_order, list) or tuple(published_order) != derived_order):
        raise ValueError('published RF instance order differs from native electrode identities')
    multipoles = derived_order
    groups = bindings[oa]
    rings = sorted(group for group in groups if group.startswith("ring_"))
    required = {"grounded_shield", "repeller", "intermediate_grid_1", "intermediate_grid_2", "exit_grid", *rings}
    if set(groups) != required:
        raise ValueError("split OA groups differ from physical renderer")
    ids = {"grounded_shield_id": groups["grounded_shield"], "accelerator_repeller_id": groups["repeller"],
        "accelerator_grid1_id": groups["intermediate_grid_1"], "accelerator_intermediate2_id": groups["intermediate_grid_2"],
        "accelerator_grid2_id": groups["exit_grid"], "accelerator_ring_ids": [groups[group] for group in rings]}
    rf_maps = {instance: dict(bindings[instance]) for instance in multipoles}
    _electrodes(ids, geometry["accelerator_projection"]["ring_count"], True, rf_maps)
    return rf_maps, ids


def read_recorded_frontend_electrode_maps(geometry: dict, *, multipole_instance_ids,
                                         accelerator_instance_id, electrode_group_scope=None):
    """Decode recorded plan3–5 slots using caller-admitted instance/group facts.

    This is metadata decoding only. The caller authenticates the original record
    and validates scientific group coverage; this function creates no native plan.
    """
    plan = geometry['composition_plan']
    version = plan.get('schema_version')
    if type(version) is not int or version not in (3, 4, 5):
        raise ValueError('unsupported frontend composition plan version')
    multipoles, downstream = tuple(multipole_instance_ids), accelerator_instance_id
    selected = plan['scope']['instance_ids']
    if (len(multipoles) != len(set(multipoles)) or downstream in multipoles
            or set(selected) != {downstream, *multipoles}):
        raise ValueError('recorded frontend scope facts differ from selected instances')
    bindings = geometry.get('electrode_bindings')
    if not isinstance(bindings, dict) or set(bindings) != set(plan['scope']['instance_ids']):
        raise ValueError('electrode bindings must name exactly the selected assembly instances')
    if not isinstance(bindings[downstream], dict):
        raise ValueError('instance electrode binding must be a provider mapping')
    if version == 5:
        from msplatform.adapters.simion.tof_electrode_mapping import native_frontend_electrodes

        if {'accelerator_electrodes', 'multipole_electrode_ids'}.intersection(geometry):
            raise ValueError('canonical frontend geometry cannot contain legacy mapping aliases')
        domain = geometry['frontend_field_domain']
        record = geometry['backend_electrode_bindings']
        scope = electrode_group_scope
        if (scope is None or set(scope) != set(selected)
                or record.get('electrode_group_scope') != scope):
            raise ValueError('recorded frontend requires its exact admitted electrode group scope')
        rows = {(row['instance_id'], row['electrode_group_id']): row['native_electrode_id'] for row in record['bindings']}
        if record['backend'] != 'simion' or rows != {(instance, group): native
                for instance, mapping in bindings.items() for group, native in mapping.items()}:
            raise ValueError('frontend native maps differ from the backend binding record')
        multipole = {instance: dict(bindings[instance]) for instance in multipoles}
        if any(set(mapping) != set(scope[instance]) for instance, mapping in multipole.items()):
            raise ValueError('canonical RF map must cover exactly the provider electrode groups')
        accelerator = native_frontend_electrodes(bindings[downstream], frontend_domain=domain)
        _electrodes(accelerator, geometry['accelerator_projection']['ring_count'], True, multipole)
        return multipole, accelerator
    if {'frontend_field_domain', 'backend_electrode_bindings'}.intersection(geometry):
        raise ValueError('legacy frontend geometry cannot contain canonical binding records')
    multipole = {}
    for upstream in multipoles:
        raw = bindings.get(upstream)
        if not isinstance(raw, dict):
            raise ValueError(f'{upstream}: instance electrode binding must be a provider mapping')
        try:
            parsed = {int(key): value for key, value in raw.items()}
        except (TypeError, ValueError) as error:
            raise ValueError(f'{upstream}: native electrode IDs must be integers') from error
        if len(parsed) != len(raw):
            raise ValueError(f'{upstream}: duplicate native electrode identity')
        multipole[upstream] = parsed
    accelerator = bindings[downstream]
    projection = geometry['accelerator_projection']
    try:
        _electrodes(accelerator, projection['ring_count'], 'intermediate2_z_mm' in projection, multipole)
    except (TypeError, ValueError) as error:
        raise ValueError(f'{multipoles}/{downstream}: {error}') from error
    return multipole, accelerator
