"""Published model/field data bindings and spatial reuse applicability, no execution."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Mapping

from msplatform.results.artifacts import OpenedArtifact, open_artifact
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from .model import model_geometry, require_prepared_model
from msplatform.adapters.simion.model_execution import _clock_reference


@dataclass(frozen=True)
class FieldModelSource:
    """One verified published unsolved model and its explicit immutable inputs."""
    artifact: OpenedArtifact
    model: CompiledPreparedModel
    native_assets: dict
    clock_authority_reference: dict


def data_record(artifact: OpenedArtifact, key: str) -> dict:
    """Project an already verified product location without hashing large bytes again."""
    record = artifact.data_records[key]
    return dict(record, path=str(artifact.data_locations[key]))


def load_field_model(reference: Mapping | OpenedArtifact, *, field_representation: str | None = None) -> FieldModelSource:
    """Require an actual PreparedModel, original clock pair and full raw/surface closure."""
    source = reference if isinstance(reference, OpenedArtifact) else open_artifact(reference, expected_kind='prepared_model')
    if source.kind != 'prepared_model':
        raise ValueError('field solve requires an actual prepared_model artifact')
    metadata = source.metadata
    if (metadata.get('backend') != 'simion' or metadata.get('drive_configured') is not True
            or metadata.get('geometry_materialized') is not True or metadata.get('field_status') != 'not_solved'
            or metadata.get('source_status') != 'not_requested'):
        raise ValueError('field solve requires the published unsolved, source-independent SIMION model')
    document = json.loads(source.data_path('compiled_model').read_text(encoding='utf-8-sig'))
    model = CompiledPreparedModel(json.dumps(document, allow_nan=False))
    document = require_prepared_model(model)
    role = document['geometry']['frontend_geometry'].get('role')
    if role == 'simion_oa_mr_complete_geometry':
        raise ValueError('OA–MR field solve is not supported')
    sampled = field_representation == 'assembly_sampled_basis_with_collision_geometry'
    if field_representation is not None and not sampled:
        raise ValueError('unsupported explicit field representation')
    if sampled and role != 'simion_ip_mr_complete_geometry':
        raise ValueError('sampled assembly field representation requires complete IP–MR geometry')
    if role == 'simion_ip_mr_complete_geometry' and not sampled:
        raise ValueError('IP–MR field solve requires an implemented common-field binding')
    clock = dict(contract=data_record(source, 'clock_authority'), authority=data_record(source, 'instrument_epoch'))
    clock['data_root'] = str(Path(clock['contract']['path']).parent)
    _clock_reference(document, clock)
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
        assets[domain] = dict(raw_record=data_record(source, keys['raw_geometry']),
            surface_records=[data_record(source, keys['fractional_surface'])] if 'fractional_surface' in keys else [])
        if independent_component:
            assets[domain]['witness_record'] = data_record(source, keys['surface_witnesses'])
        if 'surface_state' in keys:
            assets[domain]['state_record'] = data_record(source, keys['surface_state'])
    return FieldModelSource(source, model, assets, clock)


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


def require_downstream_reuse(reference: Mapping, expected_identity: Mapping) -> tuple[OpenedArtifact, dict]:
    """Read only a complete published field bundle with an exact spatial operator."""
    source = reference if isinstance(reference, OpenedArtifact) else open_artifact(reference, expected_kind='field_bundle')
    if source.kind != 'field_bundle':
        raise ValueError('downstream reuse requires an actual field_bundle artifact')
    metadata = source.metadata
    if (metadata.get('backend') != 'simion' or metadata.get('field_status') != 'available'
            or metadata.get('downstream_identity') != expected_identity):
        raise ValueError('published downstream fields differ from the actual model spatial operator')
    bindings = metadata.get('native_assets')
    if not isinstance(bindings, Mapping) or set(bindings) != {'flight_tube','reflectron','detector'}:
        raise ValueError('published downstream fields lack exactly three native asset roles')
    assets = {}
    for role, keys in bindings.items():
        if set(keys) != {'carrier','family'} or not isinstance(keys['family'], list):
            raise ValueError('published downstream asset binding differs')
        carrier = data_record(source, keys['carrier'])
        family = [data_record(source, key) for key in keys['family']]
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
    return source, assets


def load_reflectron_response_records(reference: Mapping | OpenedArtifact, *,
                                     expected_model_identity_sha256: str,
                                     expected_downstream_identity: Mapping,
                                     expected_grid: Mapping,
                                     expected_symmetry: str) -> list[dict]:
    """Return the verified ordered reflectron response records for compensation.

    Response IDs are the native electrode numbers and their order is contiguous
    from one. Every selected file is revalidated before its record is returned.
    Older bundles without this basis remain usable for detached-carrier tracing,
    but are rejected here rather than treated as an incomplete fitting basis.
    """
    source = reference if isinstance(reference, OpenedArtifact) else open_artifact(reference, expected_kind='field_bundle')
    if source.kind != 'field_bundle':
        raise ValueError('reflectron responses require an actual field_bundle artifact')
    metadata = source.metadata
    basis = metadata.get('reflectron_response_basis')
    fields = {'schema_version','model_identity_sha256','downstream_identity','grid','symmetry','responses'}
    if not isinstance(basis, Mapping) or set(basis) != fields or type(basis['schema_version']) is not int or basis['schema_version'] != 2:
        raise ValueError('published reflectron response basis is missing or has an unknown schema')
    if (not isinstance(expected_model_identity_sha256, str)
            or basis['model_identity_sha256'] != expected_model_identity_sha256
            or metadata.get('model_identity_sha256') != expected_model_identity_sha256):
        raise ValueError('reflectron response basis belongs to a different model')
    if (basis['downstream_identity'] != expected_downstream_identity
            or metadata.get('downstream_identity') != expected_downstream_identity):
        raise ValueError('reflectron response basis belongs to a different downstream spatial operator')
    if basis['grid'] != expected_grid or basis['symmetry'] != expected_symmetry:
        raise ValueError('reflectron response basis grid or symmetry differs')
    responses = basis['responses']
    if not isinstance(responses, list) or not responses:
        raise ValueError('reflectron response basis must contain ordered responses')
    records, keys, paths = [], set(), set()
    for expected_id, response in enumerate(responses, 1):
        if (not isinstance(response, Mapping) or set(response) != {'response_id','data_key'}
                or type(response['response_id']) is not int or response['response_id'] != expected_id
                or not isinstance(response['data_key'], str) or not response['data_key']):
            raise ValueError('reflectron response IDs, order or data bindings differ')
        key = response['data_key']
        if key in keys:
            raise ValueError('reflectron response data keys are duplicated')
        keys.add(key)
        path = source.data_path(key)
        if path.name.lower() != 'reflectron_response_'+str(expected_id)+'.pa' or path in paths:
            raise ValueError('reflectron response filename or location is duplicated or inconsistent')
        paths.add(path)
        records.append(dict(data_record(source, key), response_id=expected_id))
    return records


from msplatform.adapters.simion.rf_fields import (_mirror_oa, _field_domains, _field_contract, _domain_labels, _static_surface_mode, STATIC_WORLD_OPERATING_REPRESENTATION)


def _family_assets(artifact, geometry) -> dict:
    bindings = artifact.metadata.get('native_assets')
    if not isinstance(bindings, Mapping) or set(bindings) != set(_field_domains(geometry)):
        raise ValueError('RF FieldBundle lacks exactly its actual numerical domains')
    assets, used = {}, set()
    for name, keys in bindings.items():
        mirror = _mirror_oa(geometry)
        if set(keys) != ({'carrier', 'family', 'surface_witnesses', 'surface_state'} if mirror else {'carrier', 'family', 'surface_witnesses'}) or not isinstance(keys['family'], list):
            raise ValueError('RF field family binding is incomplete')
        labels = _domain_labels(geometry, name)
        family = [data_record(artifact, key) for key in keys['family']]
        carrier = data_record(artifact, keys['carrier'])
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
                            witness_record=data_record(artifact, keys['surface_witnesses']))
        if mirror:
            state = data_record(artifact, keys['surface_state'])
            grid = _field_domains(geometry)[name]
            native_grid = dict(grid['dimensions'], **{'d'+axis+'_mm': grid['cell_mm_xyz'][axis] for axis in 'xyz'})
            if _static_surface_mode(state, None, native_grid) != 'empty':
                raise ValueError('mirror OA requires verified empty surface')
            assets[name]['state_record'] = state
    return assets


def require_rf_reuse(reference, *, identity, geometry):
    """Follow one explicit original producer, never a search or reference chain."""
    if geometry.get('role') == 'simion_neutral_world_collision_geometry':
        raise ValueError('static world requires its standalone operating field reader')
    source = open_artifact(reference, expected_kind='field_bundle')
    def validate(artifact):
        meta = artifact.metadata
        if (meta.get('backend') != 'simion' or meta.get('field_status') != 'available'
                or meta.get('field_representation') != _field_contract(geometry)[0] or meta.get('spatial_identity') != identity):
            raise ValueError('RF reuse differs from the actual fractional spatial operator')
        return _family_assets(artifact, geometry)
    assets = validate(source)
    original_reference = source.metadata.get('family_producer_reference')
    producer = source if original_reference is None else open_artifact(original_reference, expected_kind='field_bundle')
    if 'family_producer_reference' in producer.metadata:
        raise ValueError('RF reuse requires its original producer, not a reference chain')
    if validate(producer) != assets:
        raise ValueError('RF reused family differs from its original producer')
    producer_root = Path(producer.reference['manifest']['path']).resolve().parent
    if any(not Path(record['path']).resolve().is_relative_to(producer_root)
           for row in assets.values() for record in [*row['family_records'], row['witness_record']]):
        raise ValueError('RF fractional family is not owned by its declared original producer')
    receipts = json.loads(producer.data_path('field_native_receipts').read_text(encoding='utf-8'))
    expected = {'refine_'+name for name in _field_domains(geometry)}
    if (not isinstance(receipts, list) or {row.get('operation_id') for row in receipts} != expected
            or len(receipts) != len(expected)
            or any(row.get('observation', {}).get('exit_confirmed') is not True
                   or row['observation'].get('returncode') != 0
                   or type(row['observation'].get('process_id')) is not int
                   or row['observation']['process_id'] <= 0
                   or type(row['observation'].get('process_started_at_utc_ticks')) is not int
                   or row['observation']['process_started_at_utc_ticks'] <= 0 for row in receipts)):
        raise ValueError('RF original producer lacks its successful actual Refine receipts')
    return source, producer, assets


def require_static_world_reuse(reference: Mapping, *, identity: Mapping,
                              geometry: Mapping) -> tuple[OpenedArtifact, OpenedArtifact, dict]:
    """Validate the original immutable standalone operating PA and its provenance."""
    if geometry.get('role') != 'simion_neutral_world_collision_geometry':
        raise ValueError('static standalone reuse requires neutral world geometry')
    if (not isinstance(identity, Mapping) or set(identity) != {'schema_version', 'role', 'spatial_operator',
                                                               'voltages', 'identity_sha256'}
            or type(identity['schema_version']) is not int or identity['schema_version'] != 1
            or identity['role'] != 'simion_static_world_operating_identity'
            or identity['identity_sha256'] != canonical_json_sha256(
                {key: value for key, value in identity.items() if key != 'identity_sha256'})):
        raise ValueError('static standalone operating identity is invalid')
    selected = open_artifact(reference, expected_kind='field_bundle')

    def validate(artifact):
        metadata = artifact.metadata
        if (metadata.get('backend') != 'simion' or metadata.get('field_status') != 'available'
                or metadata.get('field_representation') != STATIC_WORLD_OPERATING_REPRESENTATION
                or metadata.get('spatial_identity') != identity):
            raise ValueError('static standalone reuse differs from the operating workpoint')
        bindings = metadata.get('native_assets')
        if not isinstance(bindings, Mapping) or set(bindings) != {'world'}:
            raise ValueError('static standalone requires exactly one world asset')
        keys = bindings['world']
        if (not isinstance(keys, Mapping) or not {'operating', 'surface_witnesses'} <= set(keys)
                or set(keys) - {'operating', 'surface', 'surface_witnesses', 'surface_state'}):
            raise ValueError('static standalone asset binding is incomplete')
        operating = data_record(artifact, keys['operating'])
        surface = data_record(artifact, keys['surface']) if 'surface' in keys else None
        state = data_record(artifact, keys['surface_state']) if 'surface_state' in keys else None
        witness = data_record(artifact, keys['surface_witnesses'])
        path = Path(operating['path'])
        if path.suffix.lower() != '.pa' or (surface is not None and Path(surface['path']) != path.with_suffix('.pa-surf')):
            raise ValueError('static standalone operating PA or surface path differs')
        if state is not None:
            domain = _field_domains(geometry)['world']
            grid = dict(domain['dimensions'], **{'d'+axis+'_mm': domain['cell_mm_xyz'][axis] for axis in 'xyz'})
            mode = _static_surface_mode(state, surface, grid)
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

    assets = validate(selected)
    original = selected.metadata.get('operating_producer_reference')
    producer = selected if original is None else open_artifact(original, expected_kind='field_bundle')
    if 'operating_producer_reference' in producer.metadata or validate(producer) != assets:
        raise ValueError('static standalone must retain its exact original producer')
    root = Path(producer.reference['manifest']['path']).resolve().parent
    if any(not Path(record['path']).resolve().is_relative_to(root)
           for record in assets['world'].values()):
        raise ValueError('static standalone assets are not owned by the original producer')
    receipts = json.loads(producer.data_path('field_native_receipts').read_text(encoding='utf-8'))
    expected = {'refine_world', 'audit_family', 'export_operating', 'audit_fields'}
    if (not isinstance(receipts, list) or len(receipts) != len(expected)
            or {row.get('operation_id') for row in receipts} != expected
            or any(row.get('observation', {}).get('exit_confirmed') is not True
                   or row['observation'].get('returncode') != 0
                   or type(row['observation'].get('process_id')) is not int
                   or row['observation']['process_id'] <= 0
                   or type(row['observation'].get('process_started_at_utc_ticks')) is not int
                   or row['observation']['process_started_at_utc_ticks'] <= 0 for row in receipts)):
        raise ValueError('static operating producer lacks successful native operation receipts')
    audit = json.loads(producer.data_path('field_audit').read_text(encoding='utf-8'))
    if (audit.get('role') != 'simion_static_operating_field_audit' or audit.get('status') != 'success'
            or audit.get('checked_domains') != ['world']):
        raise ValueError('static operating producer lacks a successful cold audit')
    return selected, producer, assets
