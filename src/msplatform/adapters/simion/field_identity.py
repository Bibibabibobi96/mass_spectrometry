"""SIMION working-member naming and native geometry/cache identity projection."""
from __future__ import annotations
import json
from pathlib import Path
from typing import Mapping
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.adapters.simion.prepared_model import model_geometry

def working_point_member_id(point: dict) -> str:
    """Stable PA member name: labels identify repeated RF responses only."""
    kind = point.get('kind')
    member = point.get('working_point_id') or kind
    if not isinstance(member, str) or not member or (member != kind and kind != 'rf_reference'):
        raise ValueError('working point member identity is invalid')
    return member


def _require_sha256(value: object, label: str) -> str:
    if not isinstance(value, str) or len(value) != 64 or any(ch not in '0123456789abcdefABCDEF' for ch in value):
        raise ValueError(f'{label} must be a SHA-256')
    return value.upper()


def _member_projection(identity: dict, member: dict, *, member_id: str) -> dict:
    """Project explicit historical evidence onto one unchanged physical solve."""
    result = dict(identity)
    result['geometry'] = {key: value for key, value in identity['geometry'].items() if key != 'physical_samples'}
    result['working_points'] = [member]
    result['builder_identity'] = {key: identity['builder_identity'][key] for key in ('operating_builder', 'exporter')}
    if member['kind'] != 'rf_reference':
        result.pop('rf_reference_voltage_v', None)
    boundary = identity['boundary_policy']
    if isinstance(boundary, dict):
        filename = 'frontend.' + member_id + '.pa'
        parents = [row for row in boundary['parent_working_points'] if row['name'] == filename]
        if len(parents) != 1:
            raise ValueError('fine source does not bind its same-member parent')
        result['boundary_policy'] = dict(boundary, parent_working_points=parents)
    return result


def _domain_inputs(design: dict, domain: dict, point: dict) -> dict:
    """Bind one linear SIMION PA solve, without source or member label."""
    kind = point['kind']
    identity = dict(
        geometry=dict(dimensions=domain['dimensions'], bounds_mm=domain['bounds_mm']),
        gem=domain['gem_sha256'],
        working_points=[dict(kind=kind, electrode_voltages_v=point['electrode_voltages_v'],
                             refine_convergence_v=domain['refine_convergence_v'][kind])],
        mesh=domain['cell_mm_xyz'], grid_phase=domain['instance_origin_mm'], surface=design['surface'],
        # Keep native zero-normal and grounded zero-potential operators distinct.
        boundary_policy=domain['boundary_policy'],
    )
    if kind == 'rf_reference':
        identity['rf_reference_voltage_v'] = design.get('rf_reference_voltage_v')
    return identity


def _parent_boundary(parent_origin: dict, parent: dict) -> dict:
    record = parent['record']
    if (not isinstance(parent.get('cache_key'), str) or len(parent['cache_key']) != 64
            or type(record.get('bytes')) is not int or record['bytes'] <= 0):
        raise ValueError('fine domain requires its published same-member parent')
    _require_sha256(record.get('sha256'), 'parent PA')
    row = dict(kind=record['kind'], name=Path(record['path']).name, bytes=record['bytes'], sha256=record['sha256'])
    if record.get('working_point_id'):
        row['working_point_id'] = record['working_point_id']
    return dict(kind='parent_dirichlet', parent_cache_key=parent['cache_key'],
                parent_origin_mm=parent_origin, parent_working_points=[row])


def frontend_field_identity(design: dict, domain_id: str, *, member_id: str, parent_fields: dict | None = None) -> dict:
    domains = {row['domain_id']: row for row in design['domains']}
    point = next(point for point in design['working_points'] if working_point_member_id(point) == member_id)
    identity = _domain_inputs(design, domains[domain_id], point)
    if domain_id == 'entrance_refinement':
        identity['boundary_policy'] = _parent_boundary(domains['parent']['instance_origin_mm'], parent_fields[member_id])
    elif parent_fields is not None:
        raise ValueError('parent domain cannot depend on fine fields')
    return identity


def downstream_identity(model: CompiledPreparedModel, *, raw_assets: Mapping, convergence_v: Mapping,
                        tool_identity: Mapping, builder_identities: Mapping) -> dict:
    """Bind only actual spatial inputs; exclude source, RF phase/frequency and clock."""
    geometry = model_geometry(model, downstream_drive=True)
    roles = {'flight_tube', 'reflectron', 'detector'}
    if set(raw_assets) != roles or set(convergence_v) != roles:
        raise ValueError('downstream spatial identity requires all three physical roles')
    specs = {row['role']: row for row in geometry.downstream_specs}
    records = lambda rows: [dict(bytes=row['bytes'], sha256=str(row['sha256']).upper()) for row in rows]
    result = dict(schema_version=1, role='simion_downstream_spatial_identity',
        raw_geometry={role:records([raw_assets[role]['raw_record'], *raw_assets[role]['surface_records']]) for role in sorted(roles)},
        physical_inputs={role:dict(template_variables=specs[role]['template_variables'],
            grid={key:specs[role]['native_instance'][key] for key in ('nx','ny','nz')}) for role in sorted(roles)},
        convergence_v=dict(convergence_v), tool_identity=dict(tool_identity), builder_identities=dict(builder_identities))
    # Hash the persisted JSON meaning, never Python int-key ordering.
    result = json.loads(json.dumps(result, allow_nan=False))
    return dict(result, identity_sha256=canonical_json_sha256(result))
