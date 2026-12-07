"""Read-only admission of the published IP–MR sampled-field tracing inputs."""
from msplatform.contracts.stage_wire import stage_wire_version

import copy
import json
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from msplatform.contracts.gas import BoxDomain
from msplatform.io.manifest_records import record_path, validate_file_record, verify_record
from msplatform.results.artifacts import OpenedArtifact, open_artifact
from msplatform.adapters.simion.model_types import CompiledPreparedModel
from msplatform.adapters.simion.ip_mr_field_transport import _priority_projection
from msplatform.applications.ip_mr_collision import compile_ip_mr_priority
from msplatform.adapters.simion.prepared_model import require_prepared_model
from msplatform.results.scalar_sample_lineage import read_metadata_product
from msplatform.results.scalar_sample_lineage import original_sample_source
from msplatform.adapters.simion.rf_tracing_program import _ip_mr_bindings


def _verified_solution_manifest(sample: OpenedArtifact, reference: Mapping[str, Any]) -> dict[str, Any]:
    if not isinstance(reference, Mapping) or reference.get('product_id') != 'solution':
        raise ValueError('sampled basis solution product identity differs')
    _, _, path = read_metadata_product(reference, 'field_solution', ())
    record = reference['manifest']
    published = sample.data_records['field_solution_manifest']
    if (any(str(record[k]).lower() != str(published[k]).lower() for k in ('bytes', 'sha256'))
            or path.resolve(strict=True) != sample.data_locations['field_solution_manifest'].resolve(strict=True)):
        raise ValueError('sampled basis solution reference differs from published sample')
    return dict(record, path=str(path))


def _verify_original_collision_producer(source: OpenedArtifact, collision_reference: Mapping[str, Any]) -> None:
    """Validate the original producer against already verified selected bytes."""
    meta = source.metadata
    collision_owner, collision_product, collision_path = read_metadata_product(collision_reference, 'field_bundle', ())
    collision_meta = collision_product['metadata']
    if (collision_owner['status'] != 'success'
            or collision_meta.get('field_representation') != 'assembly_sampled_basis_with_collision_geometry'
            or collision_meta.get('collision_producer_reference') is not None):
        raise ValueError('collision producer must be the successful original sampled field')
    if (collision_meta.get('model_identity_sha256') != meta.get('model_identity_sha256')
            or collision_meta.get('clock') != meta.get('clock')):
        raise ValueError('collision producer model or clock differs')
    excluded = {'compiled_model', 'clock_authority', 'instrument_epoch', 'sampled_basis'}
    selected = set(source.data_records) - excluded
    producer_records = collision_product['data']
    if selected != set(producer_records) - excluded:
        raise ValueError('collision producer record closure differs')
    bound = [*collision_owner['inputs'].values(), *collision_owner['outputs']]
    for key, value in producer_records.items():
        if not isinstance(key, str) or not key.strip():
            raise ValueError('collision producer data member name is invalid')
        record = validate_file_record(value, key)
        if record not in bound:
            raise ValueError('collision producer record is not bound: ' + key)
        path = record_path(record, base_dir=collision_path.parent)
        if key in excluded:
            verify_record('collision producer ' + key, dict(record, path=str(path)))
            continue
        selected_record = dict(source.data_records[key], path=str(source.data_locations[key]))
        producer_record = dict(record, path=str(path))
        selected_identity = dict(selected_record, sha256=str(selected_record['sha256']).upper())
        producer_identity = dict(producer_record, sha256=str(producer_record['sha256']).upper())
        if selected_identity != producer_identity:
            raise ValueError('collision producer record differs: ' + key)


def admit_ip_mr_tracing_fields(reference: Mapping[str, Any] | OpenedArtifact) -> dict[str, Any]:
    """Bind published basis, millimetre world domain and priority without Fly."""
    source = open_artifact(reference, expected_kind='field_bundle')
    meta = source.metadata
    if (meta.get('backend') != 'simion' or meta.get('field_status') != 'available'
            or meta.get('source_status') != 'not_requested'
            or meta.get('field_representation') != 'assembly_sampled_basis_with_collision_geometry'):
        raise ValueError('complete IP–MR sampled FieldBundle required')
    model = CompiledPreparedModel(source.data_path('compiled_model').read_text(encoding='utf-8-sig'))
    document = require_prepared_model(model)
    producer = json.loads(source.manifest_location.read_text(encoding='utf-8-sig'))
    request_record = producer['inputs']['execution_request']
    verify_record('sampled field execution request', request_record, base_dir=source.manifest_location.parent)
    request_path = record_path(request_record, base_dir=source.manifest_location.parent)
    request = json.loads(request_path.read_text(encoding='utf-8-sig'))
    stage_wire_version(request, 'request')
    if request['payload'].get('action') != 'solve_fields':
        raise ValueError('sampled field producer request differs')
    prepared = open_artifact(request['payload']['model'], expected_kind='prepared_model')
    for key in ('compiled_model', 'clock_authority', 'instrument_epoch'):
        original, selected = prepared.data_records[key], source.data_records[key]
        if any(str(original[k]).lower() != str(selected[k]).lower() for k in ('bytes', 'sha256')):
            raise ValueError('sampled field prepared model record differs: ' + key)
    if (meta.get('model_identity_sha256') != document['model_identity_sha256']
            or meta.get('clock') != document['drive']['clock']):
        raise ValueError('sampled FieldBundle model or clock differs')
    basis = json.loads(source.data_path('sampled_basis').read_text(encoding='utf-8-sig'))
    if basis.get('schema_version') != 2:
        raise ValueError('fresh IP–MR scalar tracing requires canonical HDF5 schema v2')
    policy = json.loads(source.data_path('collision_priority').read_text(encoding='utf-8-sig'))
    _, sample_records = _ip_mr_bindings(document, basis, native_paths=False)
    evidence = policy.get('evidence_records')
    if not isinstance(evidence, list) or len(evidence) != 3:
        raise ValueError('three collision priority evidence records required')
    projected = _priority_projection(model, basis, dict(zip(
        ('boxes_record', 'clearance_record', 'source_record'), evidence, strict=True)), priority_validator=compile_ip_mr_priority)
    if projected['verified_priority'] != policy:
        raise ValueError('published collision priority differs from verified model and evidence')
    bounds = policy['background_bounds_mm']
    world = BoxDomain(tuple(row[0] for row in bounds), tuple(row[1] for row in bounds),
                      (True, True, True), (True, True, True))
    roles = policy['roles']
    keys = ['compiled_model', 'clock_authority', 'instrument_epoch', 'sampled_basis',
            'collision_priority', 'collision_iob_spec', 'zero_particle_format_control',
            'collision_audits', 'background', 'workbench']
    for name in (roles['rf'], roles['ip'], roles['analyzer'], roles['detector']):
        keys.extend((name + '_collision', name + '_witness'))
        if name + '_surface' in source.data_records: keys.append(name + '_surface')
        if name + '_surface_state' in source.data_records: keys.append(name + '_surface_state')
        if name + '_surface' not in source.data_records and name + '_surface_state' not in source.data_records: raise ValueError('collision surface evidence missing')
    collision_reference = meta.get('collision_producer_reference')
    if collision_reference is not None:
        _verify_original_collision_producer(source, collision_reference)
    records = [dict(source.data_records[key], path=str(source.data_locations[key])) for key in keys]
    records.extend(copy.deepcopy(sample_records))
    unique = {}
    verified = {}
    for record in records:
        path = str(Path(record['path']).resolve(strict=True))
        selected = dict(record, path=path)
        identity = (selected['bytes'], str(selected['sha256']).lower())
        if path in unique and unique[path][0] != identity:
            raise ValueError('conflicting tracing input identities')
        normalized = dict(selected, sha256=str(selected['sha256']).upper())
        if normalized not in verified.get(path, []):
            verify_record('IP–MR tracing immutable input', selected)
            verified.setdefault(path, []).append(normalized)
        unique[path] = (identity, selected)
    references = [source.reference['manifest'], prepared.reference['manifest'], basis['geometry_reference']['manifest']]
    if collision_reference is not None:
        references.append(collision_reference['manifest'])
    for item in basis['bases'].values():
        for level in [item, *item.get('refinement_windows', [])]:
            sample = open_artifact(level['reference'], expected_kind='scalar_field_samples')
            solution_record = _verified_solution_manifest(sample, level['field_solution_reference'])
            for key, record in level['records'].items():
                selected = sample.data_records[key]
                if any(str(record[k]).lower() != str(selected[k]).lower() for k in ('bytes', 'sha256')):
                    raise ValueError('sampled basis record differs from published ' + key)
                if Path(record['path']).resolve(strict=True) != sample.data_locations[key].resolve(strict=True):
                    raise ValueError('sampled basis relocation is not qualified')
            references.extend((sample.reference['manifest'], solution_record))
            original = original_sample_source(sample)
            expected_original = level.get('original_samples_reference')
            if expected_original != (original.reference if original is not None else None):
                raise ValueError('sample original producer reference differs')
            if original is not None:
                references.append(original.reference['manifest'])
    return dict(source=source, collision_reference=collision_reference, prepared_reference=prepared.reference, model=model, basis=basis, priority=policy, world_domain=world,
                world_frame_id=document['native_frame_id'],
                immutable_input_records=[row[1] for row in unique.values()], source_manifests=references)


def protect_ip_mr_tracing_fields(session: Any, admission: Mapping[str, Any]) -> None:
    """Protect every published owner and register the exact borrowed field bytes."""
    from msplatform.applications.simion_model_execution import _protected_source
    source = admission['source']
    owned = [str(source.data_locations[key]) for key in source.data_records]
    from msplatform.execution.owner import current_managed_native_store
    basis = admission['basis']
    if current_managed_native_store() is None:
        _protected_source(session, source.reference['manifest'], required_paths=owned)
        if admission.get('collision_reference') is not None:
            _protected_source(session, admission['collision_reference']['manifest'])
        basis = admission['basis']
        _protected_source(session, admission['prepared_reference']['manifest'])
        _protected_source(session, basis['geometry_reference']['manifest'],
                          required_paths=[basis['geometry_execution_request']['path']])
        for item in basis['bases'].values():
            for level in [item, *item.get('refinement_windows', [])]:
                _protected_source(session, level['reference']['manifest'],
                                  required_paths=[row['path'] for row in level['records'].values()])
                _protected_source(session, level['field_solution_reference']['manifest'])
    else:
        from msplatform.applications.neutral_sampled_fields import protect_neutral_records
        products = [source.reference, admission['prepared_reference'], basis['geometry_reference']]
        if admission.get('collision_reference') is not None:
            products.append(admission['collision_reference'])
        for item in basis['bases'].values():
            for level in [item, *item.get('refinement_windows', [])]:
                products.extend((level['reference'], level['field_solution_reference']))
                if level.get('original_samples_reference') is not None:
                    products.append(level['original_samples_reference'])
        protect_neutral_records(session, products, admission['immutable_input_records'])
    for index, record in enumerate(admission['immutable_input_records']):
        verify_record('IP–MR tracing source protection', record)
        session.add_input('ip_mr_field_input_'+str(index), record)
