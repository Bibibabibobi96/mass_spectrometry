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
from msplatform.adapters.simion.rf_fields import (_field_contract, STATIC_WORLD_OPERATING_REPRESENTATION)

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


def registered_field_paths(artifact_store, selected: Mapping) -> dict[str, Path]:
    """Resolve explicit pins only against current writer seals before the consumer holds them."""
    from msplatform.execution.native_source_guard import registered_native_manifest_record
    from msplatform.io.manifest_records import same_stage_record, validate_file_record
    field_manifests = {}
    for phase, source in selected.items():
        record = validate_file_record(source, 'pinned transport field')
        registered = registered_native_manifest_record(artifact_store, record['path'])
        if not same_stage_record(record, registered):
            raise ValueError('Pinned transport field differs from its Store seal')
        field_manifests[phase] = Path(registered['path'])
    return field_manifests


def same_guarded_field_inputs(producer: Mapping, consumer: Mapping, *, relocated_records) -> bool:
    """Compare held field requests, allowing relocation only of named sealed files."""
    from msplatform.io.manifest_records import validate_file_record

    def identity(request):
        result = dict(request)
        for key in relocated_records:
            row = validate_file_record(request[key], key)
            del row['path']
            result[key] = row
        return canonical_json_sha256(result)

    return identity(producer) == identity(consumer)


def hold_sampled_simion_field_member(held, store, manifest_record, descriptor_record, *,
                                    project: str, mode: str, descriptor_path: str,
                                    expected: Mapping, gem_paths: Mapping,
                                    project_authority, boundary_builder: Path | None = None):
    """Admit one explicitly selected solved field's inputs without reading its native field arrays."""
    from msplatform.execution.native_source_guard import (
        guard_ready_store_evidence, read_canonical_stage_configuration, registered_store_stage,
    )
    from msplatform.io.manifest_records import (
        file_record, guarded_input_records, owned_portable_file, record_path, same_stage_record, validate_file_record,
    )
    from msplatform.io.strict_json import load_json_object

    path, _, registration = registered_store_stage(store, manifest_record)
    root = path.parent
    # Defer this explicitly consumed input only until the selector validates it
    # below. The common guard still proves terminal writers and host releases.
    manifest, hold = held.enter_context(
        guard_ready_store_evidence(store, manifest_record, deferred_inputs=('frozen_input',)))
    inputs = manifest['inputs']
    if (manifest.get('schema_version') != 2 or manifest.get('role') != 'simulation_run_manifest'
            or manifest.get('run_id') != root.name or manifest.get('project') != project or manifest.get('mode') != mode):
        raise ValueError('Sampled field member producer differs from its registered stage')
    config, _ = read_canonical_stage_configuration(manifest, root)
    asset = store.root / registration[0]
    seal = json.loads(registration[3])

    def read_input(name):
        relative = f'inputs/{name}.json'
        selected = owned_portable_file(root, relative, label='sampled field input')
        record = inputs.get(name)
        if record is None or record_path(record, base_dir=root) != selected:
            raise ValueError('Sampled field member seal differs: ' + relative)
        hold([record])
        return load_json_object(selected)

    def output(selected):
        rows = [row for row in manifest['outputs'] if record_path(row, base_dir=root) == selected]
        if len(rows) != 1:
            raise ValueError('Sampled field requires one original sealed output: ' + str(selected))
        return rows[0]

    def hold_output(relative, reference=None):
        selected = owned_portable_file(root, relative, label='sampled field output')
        record = output(selected)
        if reference is not None and not same_stage_record(record, reference, root):
            raise ValueError('Sampled field member seal differs: ' + relative)
        hold([record], outputs_only=True)
        return selected

    builder_verified = False

    def require_parent_pa(selected):
        nonlocal builder_verified
        # A sampled table consumes the proof of the historical parent, not its
        # native PA bytes. The original asset remains claimed through this read.
        record = validate_file_record(output(selected), 'sampled field parent PA')
        saved = seal.get(selected.relative_to(asset).as_posix())
        if (saved is None or record.get('retention_role') != 'solver_native_binary'
                or saved['bytes'] != record['bytes'] or saved['sha256'].lower() != record['sha256'].lower()):
            raise ValueError('Sampled field parent PA differs from its original Store seal')
        if not builder_verified:
            if boundary_builder is None:
                raise ValueError('Sampled field requires its actual boundary extraction program')
            actual = inputs.get('builder')
            original_builder = owned_portable_file(root, 'inputs/builder.lua', label='sampled field boundary program')
            wanted = file_record(boundary_builder)
            held.enter_context(guarded_input_records([wanted]))
            if (actual is None or record_path(actual, base_dir=root) != original_builder
                    or actual['bytes'] != wanted['bytes'] or actual['sha256'].lower() != wanted['sha256'].lower()):
                raise ValueError('Sampled field boundary extraction program differs')
            hold([actual])
            builder_verified = True

    descriptor = load_json_object(hold_output(descriptor_path, descriptor_record))
    authority = _native.require_same_standalone_sampled_field(expected, gem_paths,
        producer_manifest=path, refine_options=config.get('parameters', {}).get('refine_options'),
        read_input=read_input, hold_output=hold_output, require_parent_pa=require_parent_pa,
        project_authority=project_authority)
    return root, descriptor, authority


def require_sampled_field_coverage(produced: Mapping, requested: Mapping, *,
                                   producer_request: Mapping, consumer_request: Mapping,
                                   units: Mapping, expected_units: Mapping):
    """Prove independent sample applicability; each run's own source remains provenance."""
    from msplatform.io.manifest_records import same_stage_record

    if (not same_stage_record(produced.get('source_request'), producer_request)
            or not same_stage_record(requested.get('source_request'), consumer_request)):
        raise ValueError('Sampled field has a different sampling source')
    if (not expected_units or units != expected_units
            or {k: v for k, v in produced.items() if k != 'source_request'}
            != {k: v for k, v in requested.items() if k != 'source_request'}):
        raise ValueError('Sampled field sampling contract differs')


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
    expected = {'refine_'+name for name in _native.field_domains(geometry)}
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
