"""Decode verified SIMION product members and enforce PA family/surface structure.

Artifact applicability and producer admission remain application-owned. These
functions consume already opened products; they do not choose a product or cache.
"""
from __future__ import annotations
import json
import math
from pathlib import Path
from collections.abc import Callable, Mapping

from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import validate_file_record, verify_record
from msplatform.adapters.simion.native_surface_state import validate_native_surface_state
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model
from msplatform.adapters.simion.model_execution import _clock_reference

def field_domains(geometry):
    if geometry.get('role') != 'simion_neutral_world_collision_geometry':
        return geometry['numerical_domains']
    pitch = geometry['pitch_mm']
    return {'world': {'dimensions': dict(zip(('nx','ny','nz'), geometry['dimensions'], strict=True)),
                      'cell_mm_xyz': {axis: pitch for axis in 'xyz'}}}


def native_scalar_runtime_inputs(scalar_fields):
    """Return guarded native files, resident nodes and the largest temporary response load."""
    field_levels = tuple(level for phase in scalar_fields for level in (phase, *phase['refinement_windows']))
    field_nodes = sum(math.prod(level['grid']['dimensions']) for level in field_levels)
    field_records = tuple(level['records'][key] for level in field_levels for key in ('scalar_pa', 'surface')
                          if level['records'][key] is not None)
    if any(Path(level['sources'][key]) != Path(level['records'][key]['path'])
           for level in field_levels for key in ('scalar_pa', 'surface') if level['sources'][key] is not None):
        raise ValueError('Scalar fields must use exactly the guarded native files.')
    adjust_source_bytes = 0
    for level in field_levels:
        voltages = level.get('fast_adjust_voltages_v')
        boundary = level.get('fast_adjust_boundary_record')
        if voltages is None:
            if boundary is not None:
                raise ValueError('Native boundary reference requires Fast Adjust voltages.')
            continue
        controller = Path(level['sources']['scalar_pa'])
        members = [validate_file_record(record, 'native scalar response member')
                   for record in level.get('fast_adjust_members', ())]
        if [Path(record['path']) for record in members] != [
                controller.with_suffix(f'.pa{index}') for index in range(1, len(voltages) + 1)]:
            raise ValueError('Native scalar Fast Adjust requires its exact ordered response members.')
        field_records += tuple(members)
        if boundary is not None:
            boundary = validate_file_record(boundary, 'native boundary reference')
            field_records += (boundary,)
        adjust_source_bytes = max(adjust_source_bytes, sum(record['bytes'] for record in members),
                                  boundary['bytes'] if boundary is not None else 0)
    return field_records, field_nodes, adjust_source_bytes


def read_native_surface_mode(state_record, surface_record, grid):
    """Verify an explicit producer surface state, or an older present-only asset."""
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

def decode_field_model(path: Path) -> tuple[CompiledPreparedModel, dict]:
    """Decode the actual compiled prepared-model member, without selecting applicability."""
    document = json.loads(path.read_text(encoding='utf-8-sig'))
    model = CompiledPreparedModel(json.dumps(document, allow_nan=False))
    document = require_prepared_model(model)
    return model, document


def prepared_clock_binding(document: Mapping, contract: dict, authority: dict) -> dict:
    """Decode and validate the model's original clock pair."""
    clock = dict(contract=contract, authority=authority)
    clock['data_root'] = str(Path(clock['contract']['path']).parent)
    _clock_reference(document, clock)
    return clock


def prepared_native_assets(metadata: Mapping, model: CompiledPreparedModel, *,
                           member_record: Callable[[str], dict], sampled: bool) -> dict:
    """Decode exact geometry-bound native members from the verified product."""
    geometry = model_geometry(model).frontend_geometry
    independent_component = geometry.get('role') in {'simion_independent_rf_geometry', 'simion_independent_oa_geometry', 'simion_rf_ip_geometry', 'simion_neutral_world_collision_geometry', 'simion_neutral_multi_domain_collision_geometry'} or sampled
    expected = (set(geometry['domain_order']) if geometry.get('role') == 'simion_neutral_multi_domain_collision_geometry' else {'world'} if geometry.get('role') == 'simion_neutral_world_collision_geometry' else set(geometry['numerical_domains']) if independent_component else
                {'flight_tube', 'reflectron', 'detector', *geometry['numerical_domains']})
    bindings = metadata.get('native_assets')
    if not isinstance(bindings, Mapping) or set(bindings) != expected:
        raise ValueError('prepared model native domains differ from its actual geometry')
    assets, consumed = {}, set()
    for domain, keys in bindings.items():
        fields = ({'raw_geometry', 'fractional_surface', 'surface_witnesses'} if independent_component else
                  {'raw_geometry', 'fractional_surface'} if domain in {'flight_tube', 'detector'} else {'raw_geometry'})
        mirror_oa = (geometry.get('role') == 'simion_independent_oa_geometry' and
                     geometry['numerical_domains'][domain].get('symmetry') == 'mirror_x' and
                     geometry['numerical_domains'][domain].get('surface') == 'none')
        if mirror_oa and set(keys) != (fields - {'fractional_surface'}) | {'surface_state'}:
            raise ValueError('mirror OA requires empty-surface state without a fractional companion')
        if (sampled or mirror_oa or geometry.get('role') in {'simion_neutral_world_collision_geometry','simion_neutral_multi_domain_collision_geometry'}) and 'surface_state' in keys:
            fields = (fields | {'surface_state'}) if 'fractional_surface' in keys else ((fields - {'fractional_surface'}) | {'surface_state'})
        if set(keys) != fields or any(key in consumed for key in keys.values()):
            raise ValueError('prepared model native closure is incomplete or ambiguous')
        consumed.update(keys.values())
        assets[domain] = dict(raw_record=member_record(keys['raw_geometry']),
            surface_records=[member_record(keys['fractional_surface'])] if 'fractional_surface' in keys else [])
        if independent_component:
            assets[domain]['witness_record'] = member_record(keys['surface_witnesses'])
        if 'surface_state' in keys:
            assets[domain]['state_record'] = member_record(keys['surface_state'])
    return assets


def downstream_assets(metadata: Mapping, member_record: Callable[[str], dict]) -> dict:
    """Decode exact standalone/family PA closures for downstream physical roles."""
    bindings = metadata.get('native_assets')
    if not isinstance(bindings, Mapping) or set(bindings) != {'flight_tube','reflectron','detector'}:
        raise ValueError('published downstream fields lack exactly three native asset roles')
    assets = {}
    for role, keys in bindings.items():
        if set(keys) != {'carrier','family'} or not isinstance(keys['family'], list):
            raise ValueError('published downstream asset binding differs')
        carrier = member_record(keys['carrier'])
        family = [member_record(key) for key in keys['family']]
        if role == 'reflectron':
            if family or not carrier['path'].lower().endswith('.pa'):
                raise ValueError('reflectron reuse requires only a detached operating PA')
        elif metadata.get('ground_representation') == 'analytic_zero_on_native_geometry':
            if (metadata.get('ground_boundary_condition') != 'ground_dirichlet_zero_outer_homogeneous_neumann'
                    or metadata.get('ground_refine_calls') != 0 or metadata.get('ground_fly_calls') != 0
                    or not isinstance(metadata.get('ground_source_reference'), Mapping)
                    or len(family) != 1 or not carrier['path'].lower().endswith('.pa')
                    or Path(family[0]['path']) != Path(carrier['path']).with_suffix('.pa-surf')):
                raise ValueError('analytic ground requires its detached carrier and same-stem surface')
        else:
            if (len(family) != 4 or len({row['path'] for row in family}) != 4
                    or carrier not in family or any(Path(row['path']).parent != Path(carrier['path']).parent for row in family)
                    or {Path(row['path']).suffix.lower() for row in family} != {'.pa#','.pa0','.pa1','.pa-surf'}):
                raise ValueError('grounded downstream native family is incomplete or ambiguous')
        assets[role] = dict(carrier_record=carrier, family_records=family)
    return assets


def rf_family_assets(metadata: Mapping, geometry: Mapping, member_record: Callable[[str], dict]) -> dict:
    from msplatform.adapters.simion.rf_fields import _mirror_oa, _domain_labels

    bindings = metadata.get('native_assets')
    if not isinstance(bindings, Mapping) or set(bindings) != set(field_domains(geometry)):
        raise ValueError('RF FieldBundle lacks exactly its actual numerical domains')
    assets, used = {}, set()
    for name, keys in bindings.items():
        mirror = _mirror_oa(geometry)
        if set(keys) != ({'carrier', 'family', 'surface_witnesses', 'surface_state'} if mirror else {'carrier', 'family', 'surface_witnesses'}) or not isinstance(keys['family'], list):
            raise ValueError('RF field family binding is incomplete')
        labels = _domain_labels(geometry, name)
        family = [member_record(key) for key in keys['family']]
        carrier = member_record(keys['carrier'])
        paths = [Path(row['path']) for row in family]
        if (len(paths) != len(set(paths)) or used.intersection(paths) or carrier not in family
                or Path(carrier['path']).suffix.lower() != '.pa0'):
            raise ValueError('RF family carrier or member identity is ambiguous')
        used.update(paths)
        stem = Path(carrier['path']).with_suffix('')
        expected = {str(stem)+suffix for suffix in ['.pa#', '.pa0', *([] if mirror else ['.pa-surf']), *('.pa'+str(eid) for eid in labels)]}
        if {str(path) for path in paths} != expected:
            raise ValueError('RF family lacks its exact same-producer fractional closure')
        assets[name] = dict(carrier_record=carrier, family_records=family,
                            witness_record=member_record(keys['surface_witnesses']))
        if mirror:
            state = member_record(keys['surface_state'])
            grid = field_domains(geometry)[name]
            native_grid = dict(grid['dimensions'], **{'d'+axis+'_mm': grid['cell_mm_xyz'][axis] for axis in 'xyz'})
            if read_native_surface_mode(state, None, native_grid) != 'empty':
                raise ValueError('mirror OA requires verified empty surface')
            assets[name]['state_record'] = state
    return assets


def static_world_assets(metadata: Mapping, geometry: Mapping, member_record: Callable[[str], dict]) -> dict:
    """Decode exact static carrier, surface state and witness member bindings."""
    bindings = metadata.get('native_assets')
    if not isinstance(bindings, Mapping) or set(bindings) != {'world'}:
        raise ValueError('static standalone requires exactly one world asset')
    keys = bindings['world']
    if (not isinstance(keys, Mapping) or not {'operating', 'surface_witnesses'} <= set(keys)
            or set(keys) - {'operating', 'surface', 'surface_witnesses', 'surface_state'}):
        raise ValueError('static standalone asset binding is incomplete')
    operating = member_record(keys['operating'])
    surface = member_record(keys['surface']) if 'surface' in keys else None
    state = member_record(keys['surface_state']) if 'surface_state' in keys else None
    witness = member_record(keys['surface_witnesses'])
    path = Path(operating['path'])
    if path.suffix.lower() != '.pa' or (surface is not None and Path(surface['path']) != path.with_suffix('.pa-surf')):
        raise ValueError('static standalone operating PA or surface path differs')
    if state is not None:
        domain = field_domains(geometry)['world']
        grid = dict(domain['dimensions'], **{'d'+axis+'_mm': domain['cell_mm_xyz'][axis] for axis in 'xyz'})
        mode = read_native_surface_mode(state, surface, grid)
        if mode=='empty' and path.with_suffix('.pa-surf').exists():
            raise ValueError('empty static surface unexpectedly has a companion')
    elif surface is None:
        raise ValueError('static surface state or fractional surface is required')
    records = [operating, witness, *([surface] if surface is not None else []), *([state] if state is not None else [])]
    if len({str(Path(record['path']).resolve()) for record in records}) != len(records):
        raise ValueError('static standalone asset paths must be distinct')
    result = dict(carrier_record=operating, witness_record=witness)
    if surface is not None: result['surface_record'] = surface
    if state is not None: result['state_record'] = state
    return {'world': result}


def reflectron_response_record(record: Mapping, path: Path, expected_id: int, paths: set[Path]) -> dict:
    """Read the next declared native response filename and immutable data record."""
    if path.name.lower() != 'reflectron_response_'+str(expected_id)+'.pa' or path in paths:
        raise ValueError('reflectron response filename or location is duplicated or inconsistent')
    paths.add(path)
    return dict(record, response_id=expected_id)
