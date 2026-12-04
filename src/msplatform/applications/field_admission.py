"""Admit actual published field models, producer-owned solves and reusable audits.

This owner validates applicability, original producer/receipt evidence and Store
claims. Native prepared-model/PA member decoding remains with SIMION adapters.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
from typing import Mapping
from msplatform.results.artifacts import OpenedArtifact, open_artifact
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.io.file_identity import canonical_json_sha256
from msplatform.adapters.simion import field_binding as _native
from msplatform.adapters.simion.rf_fields import (_field_domains, _field_contract, STATIC_WORLD_OPERATING_REPRESENTATION)

@dataclass(frozen=True)
class FieldModelSource:
    """One verified published unsolved model and its explicit immutable inputs."""
    artifact: OpenedArtifact
    model: CompiledPreparedModel
    native_assets: dict
    clock_authority_reference: dict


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
    model, document = _native.decode_field_model(source.data_path('compiled_model'))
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
    clock = _native.prepared_clock_binding(document, source.data_record('clock_authority'),
                                            source.data_record('instrument_epoch'))
    assets = _native.prepared_native_assets(metadata, model, member_record=source.data_record, sampled=sampled)
    return FieldModelSource(source, model, assets, clock)


def require_downstream_reuse(reference: Mapping, expected_identity: Mapping) -> tuple[OpenedArtifact, dict]:
    """Read only a complete published field bundle with an exact spatial operator."""
    source = reference if isinstance(reference, OpenedArtifact) else open_artifact(reference, expected_kind='field_bundle')
    if source.kind != 'field_bundle':
        raise ValueError('downstream reuse requires an actual field_bundle artifact')
    metadata = source.metadata
    if (metadata.get('backend') != 'simion' or metadata.get('field_status') != 'available'
            or metadata.get('downstream_identity') != expected_identity):
        raise ValueError('published downstream fields differ from the actual model spatial operator')
    return source, _native.downstream_assets(metadata, source.data_record)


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
        records.append(_native.reflectron_response_record(source.data_record(key), path, expected_id, paths))
    return records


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
        return _native.rf_family_assets(meta, geometry, artifact.data_record)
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
        return _native.static_world_assets(metadata, geometry, artifact.data_record)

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
