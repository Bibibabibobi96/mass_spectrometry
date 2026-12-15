"""Decode verified SIMION product members and enforce PA family/surface structure.

Artifact applicability and producer admission remain application-owned. These
functions consume already opened products; they do not choose a product or cache.
"""
from __future__ import annotations
import json
import math
import re
from pathlib import Path
from collections.abc import Callable, Mapping

from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import validate_file_record, verify_record
from msplatform.adapters.simion.native_surface_state import validate_native_surface_state
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.adapters.simion.prepared_model import model_geometry, require_prepared_model
from msplatform.adapters.simion.model_execution import validate_model_clock

def field_domains(geometry):
    if geometry.get('role') != 'simion_neutral_world_collision_geometry':
        return geometry['numerical_domains']
    pitch = geometry['pitch_mm']
    return {'world': {'dimensions': dict(zip(('nx','ny','nz'), geometry['dimensions'], strict=True)),
                      'cell_mm_xyz': {axis: pitch for axis in 'xyz'}}}


def require_same_standalone_sampled_field(expected, gem_paths, *, producer_manifest, refine_options,
                                          read_input, hold_output, require_parent_pa, project_authority):
    """Admit the actual closed SIMION solve, not just its requested sampling lattice."""
    geometry = read_input('resolved_geometry')
    authority = read_input('frozen_input')
    if project_authority(authority) != project_authority(expected['candidate_authority']):
        raise ValueError('Sampled field effective voltage or boundary differs')
    if geometry != expected['resolved_geometry']:
        raise ValueError('Sampled field physical geometry differs')
    if (not isinstance(refine_options, Mapping) or refine_options != expected['refine_options']
            or type(refine_options.get('convergence')) not in (float, int)
            or ('skipped_point' in refine_options and type(refine_options['skipped_point']) is not bool)):
        raise ValueError('Sampled field actual Refine options differ')
    levels, order = expected['levels'], expected['execution_order']
    if not levels or levels.keys() != gem_paths.keys() or set(order) != levels.keys() or len(order) != len(levels):
        raise ValueError('Sampled field requires every solve level')

    # Technical routing, file paths and resource ceilings do not change the
    # numerical operator. Unknown fields are compared rather than dropped.
    ignored = {'gem', 'numerical_contract_path', 'frozen_input', 'resolved_geometry', 'parent_manifest',
               'parent_pa', 'resource_budget', 'resource_limits', 'committed_new_bytes',
               'final_retained_estimate_bytes', 'capacity_basis'}

    def solve_grid(level):
        return {key: solve_grid(value) if key == 'consumer_grid' else value
                for key, value in level.items() if key not in ignored}

    # This reader admits the emitted literal CSG subset, not preprocessors
    # or references whose file contents are absent from this solve contract.
    primitives = {'pa_define', 'planar', 'x', 'electrostatic', 'surface', 'fractional', 'locate',
                  'e', 'box3d', 'extrude_yz', 'polyline', 'notin', 'notin_inside', 'notin_inside_or_on'}
    # One topological pass regardless of depth. Siblings share the parent
    # seal check, but every edge must identify its own immediate parent.
    completed = {}
    checked_parents = set()
    outputs = set()
    for label in order:
        level = levels[label]
        member = Path(gem_paths[label])
        if (member.anchor or '..' in member.parts or member.suffix != '.gem'
                or member.as_posix().casefold() in outputs):
            raise ValueError('Sampled field requires distinct relative GEM paths')
        outputs.add(member.as_posix().casefold())
        actual = read_input(label + '_plan')
        if solve_grid(actual) != solve_grid(level):
            raise ValueError('Sampled field solve grid or Refine differs: ' + label)
        parent = level.get('parent_label')
        if parent is None:
            if 'parent_manifest' in actual or 'parent_pa' in actual:
                raise ValueError('Sampled field root cannot use a parent PA: ' + label)
        else:
            if parent not in completed or 'crop' in levels[parent]:
                raise ValueError('Sampled field parent must be an earlier uncropped solve level: ' + label)
            pa = completed[parent]
            if actual.get('parent_manifest') != str(producer_manifest) or actual.get('parent_pa') != str(pa):
                raise ValueError('Sampled field parent PA differs from its canonical earlier level: ' + label)
            if parent not in checked_parents:
                require_parent_pa(pa)
                checked_parents.add(parent)
        gem = level['gem'].replace('\r\n', '\n')
        code = re.sub(r';[^\n]*', '', gem)
        tokens = set(re.findall(r'\b[a-zA-Z_]\w*\b', code.lower()))
        if re.search(r'[^a-zA-Z0-9_\s.+,{}()=\-]', code) or tokens - primitives:
            raise ValueError('Sampled field requires standalone GEM without unsealed external geometry')
        stored = hold_output(gem_paths[label]).read_bytes().decode('utf-8').replace('\r\n', '\n')
        if stored != gem:
            raise ValueError('Sampled field native geometry differs: ' + label)
        completed[label] = (producer_manifest.parent / member).with_suffix('.pa')
    return authority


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
    validate_model_clock(document, clock)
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
    from msplatform.adapters.simion.rf_fields import _field_contract, _mirror_oa, _domain_labels

    if metadata.get('field_representation') != _field_contract(geometry)[0]:
        raise ValueError('RF reuse differs from the actual fractional spatial operator')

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
