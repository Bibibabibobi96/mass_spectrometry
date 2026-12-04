"""Admit exact scalar sample and collision-world products for an original-birth tracing action."""
from __future__ import annotations
from collections.abc import Mapping
from pathlib import Path
from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model

def resolve_scalar_basis(source, model, plan, selection):
    """Admit selected scalar products against the source-free assembly model."""
    import json
    if not isinstance(selection, Mapping) or not {'geometry_artifact', 'samples'} <= set(selection) or set(selection) - {'geometry_artifact', 'samples', 'refinement_windows'}:
        raise ValueError('scalar basis requires explicit geometry_artifact and samples')
    if plan['propagation']['scope'] != 'continuous_assembly' or not plan['rows']:
        raise ValueError('scalar basis requires a nonempty continuous original-birth flight')
    geometry = model_geometry(model, downstream_drive=True).frontend_geometry
    if geometry.get('role') == 'simion_split_oa_tof_geometry':
        from msplatform.assembly.models.oa_tof.frontend import split_frontend_instances
        from msplatform.applications.split_scalar_fields import resolve_split_scalar_basis
        rf_instances, _, _ = split_frontend_instances(geometry['composition_plan'])
        if rf_instances:
            raise ValueError('split scalar field currently supports only OA and TOF without RF')
        if 'native_field_observation' in plan['observations']:
            raise ValueError('split scalar field observations are not yet supported')
        binding = resolve_split_scalar_basis(model=model, geometry_artifact=selection['geometry_artifact'],
                                             samples=selection['samples'], refinement_windows=selection.get('refinement_windows'))
        from msplatform.adapters.simion.split_scalar_workbench import WORLD_REPRESENTATION, WORLD_SLOTS, project_split_scalar_world
        from msplatform.applications.split_scalar_fields import _admit_world
        metadata = source.metadata
        if (metadata.get('field_representation') != WORLD_REPRESENTATION or metadata.get('world_slots') != WORLD_SLOTS
                or metadata.get('background_native_cold_reopen') is not True or metadata.get('background_priority_observed') is not True):
            raise ValueError('split scalar tracing requires a verified world background PA and workbench binding')
        original, bound_model, checked, carriers = _admit_world(metadata['collision_source_reference'], selection)
        if require_prepared_model(bound_model) != require_prepared_model(model) or checked != binding:
            raise ValueError('world collision source or scalar binding differs from tracing')
        projection = json.loads(source.data_path('world_binding').read_text(encoding='utf-8-sig'))
        background = source.data_path('background')
        if Path(projection['slots'][0]['path']).resolve() != background.resolve():
            raise ValueError('world background binding differs from its published file')
        expected = project_split_scalar_world(model, binding, carriers=carriers, background_path=Path(projection['slots'][0]['path']))
        expected['collision_source_reference'] = original.reference
        if projection != expected or metadata.get('world_background_grid') != projection['grid']:
            raise ValueError('world workbench binding differs from its verified source inputs')
        source.data_path('workbench')
        source.data_path('zero_particle_format_control')
        plan['flight']['detector_instance'] = WORLD_SLOTS['detector']
        return dict(binding, world_projection=projection, collision_source_reference=original.reference)
    from msplatform.applications.pulsed_scalar_fields import resolve_carrier_rf_pulse_scalar_basis
    design = json.loads(source.data_path('field_design').read_text(encoding='utf-8-sig'))
    return resolve_carrier_rf_pulse_scalar_basis(model=model, geometry=geometry, field_design=design, flight=plan['flight'],
                                    geometry_artifact=selection['geometry_artifact'], samples=selection['samples'],
                                    refinement_windows=selection.get('refinement_windows'))
