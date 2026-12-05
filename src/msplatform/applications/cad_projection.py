"""Resolve canonical CAD geometry, placement and display identity before writing or cold reading."""
from __future__ import annotations

from collections.abc import Mapping

from msplatform.adapters.cadquery.step import STEP_REPRESENTATIONS, _require_exchange_face, step_export_filename
from msplatform.components.cad_geometry import _validate_shape
from msplatform.components.geometry_members import assembly_geometry_members as _assembly_geometry_members


def _label_token(value: str) -> str:
    """Injectively encode a source token; dot separates tokens, not identity."""
    if not isinstance(value, str) or not value:
        raise ValueError('STEP label requires a nonempty source identity token')
    return ''.join(chr(byte) if (48 <= byte <= 57 or 65 <= byte <= 90
                    or 97 <= byte <= 122 or byte in (45, 95)) else f'%{byte:02X}'
                   for byte in value.encode('utf-8'))


def step_member_names(assembly: Mapping, members) -> dict[tuple[str, str], str]:
    """Name actual instance/member products, independently of iteration order.

    RF references supply physical rod/segment identity; electrical groups only
    qualify that label. TOF and OA source member roles carry their actual bodies.
    A compound stays one named product and retains all its physical solids.
    """
    names, used = {}, set()
    for member in members:
        instance, identity = member['instance_id'], member['member_id']
        key = (instance, identity)
        component_id = assembly['composition_plan']['components'][instance]['component_id']
        if component_id == 'rf_multipole_ion_optics':
            row = assembly['components_resolved'][instance]
            for part in identity.split('/')[1:]:
                row = row[int(part)] if isinstance(row, list) else row[part]
            if 'rod_id' in row or 'parent_rod_id' in row:
                tokens = ([f"segment_{row['segment_id']:04d}"] if 'segment_id' in row else [])
                rod = row['parent_rod_id'] if 'parent_rod_id' in row else row['rod_id']
                tokens += [f'rod_{rod:04d}', f"rf_group_{row['electrode_group']}"]
            else:
                tokens = [row['role']]
        else:
            # Canonical provider member IDs already carry the physical role.
            # Naming adds instance scope, not a second provider support catalog.
            tokens = identity.split('/')
        label = '.'.join(_label_token(value) for value in [instance, *tokens])
        if key in names or label.casefold() in used:
            raise ValueError('duplicate STEP physical member display name')
        names[key] = label
        used.add(label.casefold())
    return names


def _step_members(snapshot):
    if 'cad_target' not in snapshot:
        return _assembly_geometry_members(snapshot)
    if snapshot['cad_target'] == 'frozen_engineering':
        from msplatform.contracts.rigid_transform import RigidTransform

        rows = snapshot['engineering_members']
        parts = snapshot['neutral_source']['members']
        exact = [row for row in rows if row['shape']['kind'] == 'sealed_neutral_step']
        identity = RigidTransform.identity(snapshot['composition_plan']['assembly_frame_id']).to_contract()
        if (set(parts) != {row['member_id'] for row in exact} or len(exact) != len(parts)
                or any(row['shape'] != {'kind': 'sealed_neutral_step', 'source_id': row['member_id']}
                       or row['representation_role'] != 'physical_solid' for row in exact)
                or any(row['transform'] != identity for row in rows)):
            raise ValueError('Frozen engineering STEP requires exact body identity and undeformed world placement')
        return tuple(rows)
    if snapshot['cad_target'] != 'component':
        raise ValueError('unsupported explicit CAD target')
    from msplatform.components.model import ResolvedComponent
    from msplatform.components.geometry_members import component_geometry_members
    if set(snapshot) != {'cad_target', 'provider_id', 'composition_plan', 'components_resolved', 'components_source'}:
        raise ValueError('invalid Component STEP snapshot')
    plan = snapshot['composition_plan']
    ids = plan['scope']['instance_ids']
    if len(ids) != 1 or set(plan) != {'components', 'scope'} or set(plan['components']) != set(ids):
        raise ValueError('invalid Component STEP identity')
    instance = ids[0]
    if set(snapshot['components_resolved']) != set(ids) or set(snapshot['components_source']) != set(ids):
        raise ValueError('invalid Component STEP authority')
    component = ResolvedComponent(snapshot['provider_id'], snapshot['components_resolved'][instance],
        plan['components'][instance], source_design=snapshot['components_source'][instance])
    return component_geometry_members(component)


def resolve_step_projection(assembly: Mapping, *, representation: str, options: Mapping) -> dict:
    """Pure STEP member/name preflight; no engine import, owner or filesystem I/O.

    Physical bodies keep source semantic IDs and one local-to-Assembly transform.
    Mechanical projection excludes ideal surfaces. Explicit exchange geometry
    preserves only declared reference faces, never inferred boundaries.
    """
    if not isinstance(representation, str) or representation not in STEP_REPRESENTATIONS:
        raise ValueError('unsupported STEP representation')
    filename = step_export_filename(options)
    members=_step_members(assembly)
    for member in members:
        is_surface = member['representation_role'] == 'ideal_surface'
        if member['shape']['kind'] != 'sealed_neutral_step':
            _validate_shape(member['shape'], surface=is_surface)
        elif assembly.get('cad_target') != 'frozen_engineering':
            raise ValueError('Exact neutral bodies require a frozen engineering source')
        if is_surface and representation == 'exchange_geometry':
            _require_exchange_face(member['shape'])
    names=step_member_names(assembly,members)
    root_name = options.get('name', 'mass_spectrometry')
    if any(root_name == names[(member['instance_id'], member['member_id'])]
           for member in members if representation == 'exchange_geometry' or member['representation_role'] == 'physical_solid'):
        raise ValueError('STEP root name matches an exported physical member; choose another export name')
    if assembly.get('cad_target') != 'component' and any(root_name.casefold() == ('component.' + _label_token(member['instance_id'])).casefold()
           for member in members):
        raise ValueError('STEP root name matches a component node; choose another export name')
    if not any(member['representation_role'] == 'physical_solid' for member in members):
        raise ValueError('no actual physical solids selected')
    return dict(filename=filename, members=members, names=names, root_name=root_name,
                local_component=assembly.get('cad_target') == 'component',
                parent_instance_ids=list(assembly['composition_plan']['components']),
                selected_instance_ids=list(assembly['composition_plan']['scope']['instance_ids']),
                node_names={member['instance_id']: 'component.' + _label_token(member['instance_id'])
                            for member in members},
                representation=representation, step_options=dict(options),
                neutral_members=assembly['neutral_source']['members']
                if assembly.get('cad_target') == 'frozen_engineering' else {})
