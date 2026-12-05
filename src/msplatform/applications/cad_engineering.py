"""Project admitted frozen engineering geometry onto the public STEP members."""
from __future__ import annotations

from contextlib import contextmanager
from importlib.resources import files

from msplatform.applications.cad_neutral_sources import _claim_neutral_step_sources
from msplatform.contracts.rigid_transform import RigidTransform
from msplatform.io.strict_json import load_json_object


# These five curved bodies require the sealed engineering STEP rather than the
# sampled polygon approximation in the frozen parametric plan.
_MR_EXACT_BODIES = frozenset({
    's1_electrode_11',
    's1_electrode_12',
    's2_electrode_13',
    's2_electrode_14',
    'central_ion_foil_ground',
})


def _owns_frozen_mr_geometry(recorded_id: str, current_id: str) -> bool:
    """Resolve historical ownership for CAD cold reading, never execution."""
    if recorded_id == current_id:
        return True
    contract = load_json_object(files('msplatform.components.multi_reflection_tof') / 'config/project.json')
    return contract['project_id'] == current_id and any(
        record['project_id'] == recorded_id
        and record['artifact_access'] == 'read_only'
        and record['new_runs_allowed'] is False
        and record['verification_identity'] == 'recorded_project_id'
        and record['claim_policy'] == 'preserve_original_status_and_claim_limits_no_promotion'
        for record in contract['retired_project_descriptors']
    )


def _mr_members(geometry, authority, materialization, exact):
    """Consume one already matched frozen physical MR/OA run in world mm."""
    from msplatform.assembly.models.mr_cad import require_mr_cad_physical_inputs
    from msplatform.components.multi_reflection_tof.cad_parts import compile_parts

    require_mr_cad_physical_inputs(geometry, authority, materialization)
    frame = geometry['frame_id']
    pose = RigidTransform.identity(frame).to_contract()
    result = []
    def profile(item):
        return dict(kind='extruded_yz_polygon', x=item['x'], polygon_yz_mm=item['polygon_yz_mm'])
    for row in compile_parts(geometry, authority):
        key = row['name']
        surface = row['geometry_kind'] == 'reference_sheet'
        if key in exact:
            shape = dict(kind='sealed_neutral_step', source_id=key)
        elif surface:
            box = row['solids'][0]['box_mm']
            axes = tuple(zip(box[:3],box[3:],strict=True))
            shape = dict(kind='box', center_mm=[(lo+hi)/2 for lo,hi in axes],
                         size_mm=[hi-lo for lo,hi in axes])
        else:
            parts = [profile(item) for item in row['solids']]
            shape = parts[0] if len(parts)==1 else dict(kind='union', parts=parts)
            if row['cuts']:
                shape = dict(kind='difference', base=shape, tools=[profile(item) for item in row['cuts']])
        namespace = row['electrode_namespace']
        instance = {'accelerator':'oa','boundary':'c0'}.get(namespace,'mr')
        result.append(dict(instance_id=instance, member_id=key,
            electrode_group_id=f"{namespace}:{row['electrode_id']}", shape=shape,
            source_refs=[f"frozen_engineering_parts/{key}"], transform=pose,
            representation_role='ideal_surface' if surface else 'physical_solid',
            electrical_identity=dict(namespace=namespace, electrode_id=row['electrode_id'], voltage_v=row['voltage_v'])))
    return result


@contextmanager
def claim_frozen_cad_assembly(store, target):
    """Read the owned neutral source and its frozen geometry, not legacy paths."""
    if target.geometry_kind != 'multi_reflection_tof':
        raise ValueError('Unknown frozen engineering geometry kind')
    with _claim_neutral_step_sources(store, target.asset_id) as (descriptor, paths):
        if set(paths) != _MR_EXACT_BODIES:
            raise ValueError('Frozen MR engineering geometry is missing its exact neutral body closure')
        root = next(iter(paths.values())).parent.parent
        binding_names = ('resolved_geometry.json','frozen_input.json','assembly_materialization.json')
        if set(descriptor['bindings']) != {'inputs/'+name for name in binding_names}:
            raise ValueError('Frozen MR geometry evidences are incomplete')
        sources = tuple(load_json_object(root/descriptor['bindings']['inputs/'+name]['frozen']['path'])
                        for name in binding_names)
        if sources[0].get('frame_id') != descriptor['frame_id'] or not _owns_frozen_mr_geometry(
            sources[0].get('project_id'), target.geometry_kind
        ):
            raise ValueError('Frozen CAD geometry frame or component authority differs')
        members = _mr_members(*sources, paths)
        ids = list(dict.fromkeys(member['instance_id'] for member in members))
        snapshot = dict(cad_target='frozen_engineering', engineering_members=members,
            composition_plan=dict(components={i:dict(component_id=target.geometry_kind) for i in ids},
                                  scope=dict(instance_ids=ids), assembly_frame_id=descriptor['frame_id']),
            neutral_source=dict(asset_id=target.asset_id, source_manifest=descriptor['source_manifest'],
                bindings=descriptor['bindings'], members=descriptor['members']))
        yield snapshot, paths
