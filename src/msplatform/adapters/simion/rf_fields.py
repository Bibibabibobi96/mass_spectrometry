"""Compile SIMION RF/static-world field requests and validate native surface format."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Mapping

from msplatform.io.file_identity import canonical_json_sha256, guarded_file_identity
from typing import TYPE_CHECKING
if TYPE_CHECKING:
    from msplatform.backends.simion.field_closure import FieldModelSource
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.backends.simion.model import RF_PHYSICS, RF_IP_PHYSICS
from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model


REPRESENTATION = 'producer_owned_rf_fractional_family'
STATIC_WORLD_OPERATING_REPRESENTATION = 'producer_owned_static_world_standalone_operating_pa'


def _mirror_oa(geometry):
    return (geometry.get('role') == 'simion_independent_oa_geometry' and
            all(row.get('symmetry') == 'mirror_x' and row.get('surface') == 'none'
                for row in geometry['numerical_domains'].values()))


def _field_domains(geometry):
    if geometry.get('role') != 'simion_neutral_world_collision_geometry':
        return geometry['numerical_domains']
    pitch = geometry['pitch_mm']
    return {'world': {'dimensions': dict(zip(('nx','ny','nz'), geometry['dimensions'], strict=True)),
                      'cell_mm_xyz': {axis: pitch for axis in 'xyz'}}}


def _field_contract(geometry):
    """Select actual produced component semantics; utility Lua report names are legacy."""
    role = geometry.get('role')
    if role == 'simion_neutral_world_collision_geometry':
        return STATIC_WORLD_OPERATING_REPRESENTATION, 'simion_static_world_fractional_spatial_identity'
    if role == 'simion_rf_ip_geometry':
        return 'producer_owned_rf_ip_fractional_family', 'simion_rf_ip_fractional_spatial_identity'
    if role == 'simion_independent_rf_geometry':
        return REPRESENTATION, 'simion_rf_fractional_spatial_identity'
    if role == 'simion_independent_oa_geometry':
        if _mirror_oa(geometry):
            return 'producer_owned_oa_mirror_empty_surface_family', 'simion_oa_mirror_empty_surface_spatial_identity'
        return 'producer_owned_oa_fractional_family', 'simion_oa_fractional_spatial_identity'
    raise ValueError('independent field families require actual RF or OA PreparedModel geometry')


def _domain_labels(geometry, name):
    if geometry.get('role') == 'simion_neutral_world_collision_geometry':
        if name != 'world': raise ValueError('static world field requires one world domain')
        labels = [row['native_id'] for row in geometry['electrode_mapping']]
        if len(labels) != len(set(labels)) or any(type(value) is not int or value <= 0 for value in labels):
            raise ValueError('static world native labels differ')
        return sorted(labels)
    if geometry.get('role') == 'simion_rf_ip_geometry':
        if name != 'parent': raise ValueError('RF闁炽儲褰侾 field requires the parent domain')
        labels = [value for mapping in geometry['electrode_bindings'].values() for value in mapping.values()]
        if len(labels) != len(set(labels)) or any(type(value) is not int or value <= 0 for value in labels):
            raise ValueError('RF闁炽儲褰侾 physical native labels differ')
        return sorted(labels)
    return sorted(set(geometry['electrode_bindings'][name].values()))


def plan_rf_fields(model, *, numerics: Mapping, reuse_fields_reference=None) -> dict:
    """Select real domain Refine operations, retaining the explicit vendor default."""
    geometry = model_geometry(model).frontend_geometry
    _field_contract(geometry)
    if require_prepared_model(model)['physics'] != (RF_IP_PHYSICS if geometry.get('role') == 'simion_rf_ip_geometry' else RF_PHYSICS):
        raise ValueError('independent field families require the existing linear external electrostatic physics')
    names = ['world'] if geometry.get('role') == 'simion_neutral_world_collision_geometry' else list(geometry['numerical_domains']) if geometry.get('role') == 'simion_rf_ip_geometry' else list(geometry['composition_plan']['scope']['instance_ids'])
    if not isinstance(numerics, Mapping):
        raise ValueError('RF fields require explicit refinement numerics')
    policy = numerics.get('refine_policy')
    if policy == 'vendor_default':
        if set(numerics) != {'refine_policy'}:
            raise ValueError('vendor_default refinement has no convergence override')
    elif policy == 'explicit_convergence':
        values = numerics.get('convergence_v')
        if (set(numerics) != {'refine_policy', 'convergence_v'}
                or not isinstance(values, Mapping) or set(values) != set(names)
                or any(isinstance(v, bool) or not isinstance(v, (int, float))
                       or not math.isfinite(v) or v <= 0 for v in values.values())):
            raise ValueError('explicit convergence requires one positive finite value per RF domain')
    else:
        raise ValueError('RF refine_policy must be vendor_default or explicit_convergence')
    if geometry.get('role') == 'simion_neutral_world_collision_geometry':
        if geometry.get('contact_obligations'):
            raise ValueError('independent electrode field family cannot represent contacting conductor groups')
        static_world_voltage_vector(model)
        ids = (['audit_fields'] if reuse_fields_reference is not None else
               ['materialize_geometry', 'refine_world', 'audit_family', 'export_operating', 'audit_fields'])
        dependencies = ({'audit_fields': []} if reuse_fields_reference is not None else
                        {'refine_world': ['materialize_geometry'], 'audit_family': ['refine_world'],
                         'export_operating': ['audit_family'],
                         'audit_fields': ['export_operating']})
        return dict(expected_operation_ids=ids, operation_dependencies=dependencies,
                    numerical_domains=names, numerics=dict(numerics),
                    reuse_requested=reuse_fields_reference is not None)
    ids = [] if reuse_fields_reference is not None else ['materialize_geometry', *('refine_'+name for name in names)]
    dependencies = {name: ['materialize_geometry'] for name in ids[1:]}
    dependencies['audit_fields'] = ids[1:]
    ids.append('audit_fields')
    return dict(expected_operation_ids=ids, operation_dependencies=dependencies,
                numerical_domains=names, numerics=dict(numerics), reuse_requested=reuse_fields_reference is not None)


def rf_spatial_identity(source, *, numerics, tool_identity, auditor_identity) -> dict:
    """Bind the linear spatial operator, not RF phase, particle source or clock."""
    geometry = model_geometry(source.model).frontend_geometry
    records = lambda rows: [dict(bytes=r['bytes'], sha256=str(r['sha256']).upper()) for r in rows]
    result = dict(schema_version=1, role=_field_contract(geometry)[1],
        raw_geometry={name: records([row['raw_record'], *row['surface_records'], *([row['state_record']] if 'state_record' in row else [])])
                      for name, row in source.native_assets.items()},
        numerical_domains=_field_domains(geometry), electrode_bindings=(geometry['electrode_mapping'] if geometry.get('role') == 'simion_neutral_world_collision_geometry' else geometry['electrode_bindings']),
        physics=require_prepared_model(source.model)['physics'], numerics=dict(numerics),
        tool_identity=dict(tool_identity), auditor_identity=auditor_identity)
    if geometry.get('role') == 'simion_neutral_world_collision_geometry':
        result['world_domain'] = geometry['domain']
    result = json.loads(json.dumps(result, allow_nan=False))
    return dict(result, identity_sha256=canonical_json_sha256(result))


def static_world_voltage_vector(model: CompiledPreparedModel) -> list[dict[str, int | float]]:
    """Return every validated world electrode and its explicit fixed voltage."""
    document = require_prepared_model(model)
    geometry = model_geometry(model).frontend_geometry
    if geometry.get('role') != 'simion_neutral_world_collision_geometry':
        raise ValueError('static workpoint requires neutral world geometry')
    expected = set(_domain_labels(geometry, 'world'))
    result = {}
    for row in document['native_drive_rows']:
        targets = row.get('native_targets')
        voltage = row.get('voltage_v')
        if (row.get('kind') != 'static' or not isinstance(targets, list) or len(targets) != 1
                or set(targets[0]) != {'domain', 'electrode_id'} or targets[0]['domain'] != 'world'
                or type(targets[0]['electrode_id']) is not int
                or type(voltage) not in (int, float) or not math.isfinite(voltage)):
            raise ValueError('static world requires one finite voltage per world electrode')
        electrode = targets[0]['electrode_id']
        if electrode in result:
            raise ValueError('static world voltage electrode is duplicated')
        result[electrode] = voltage
    if set(result) != expected:
        raise ValueError('static world voltage vector must cover exactly the electrode mapping')
    return [{'electrode_id': electrode, 'voltage_v': result[electrode]} for electrode in sorted(result)]


def static_world_operating_identity(source: FieldModelSource, *, numerics: Mapping,
                                    tool_identity: Mapping, auditor_identity: Mapping) -> dict:
    """Bind the exact static voltage vector as well as the spatial operator."""
    spatial = rf_spatial_identity(source, numerics=numerics, tool_identity=tool_identity,
                                  auditor_identity=auditor_identity)
    result = dict(schema_version=1, role='simion_static_world_operating_identity',
                  spatial_operator=spatial, voltages=static_world_voltage_vector(source.model))
    return dict(result, identity_sha256=canonical_json_sha256(result))


def _static_surface_mode(state_record, surface_record, grid):
    """Verify an explicit producer surface state, or an older present-only asset."""
    from msplatform.io.manifest_records import verify_record
    from msplatform.adapters.simion.native_surface_state import validate_native_surface_state
    present = surface_record is not None
    if present:
        verify_record('static fractional surface', surface_record)
        if surface_record['bytes'] <= 0:
            raise ValueError('static fractional surface is empty')
    if state_record is None:
        if not present:
            raise ValueError('static surface state or fractional surface is required')
        return 'present'
    with guarded_file_identity(state_record['path'], expected_bytes=state_record['bytes'], expected_sha256=state_record['sha256']):
        state = json.loads(Path(state_record['path']).read_text(encoding='utf-8-sig'))
    return validate_native_surface_state(state, grid=grid, surface_present=present)
