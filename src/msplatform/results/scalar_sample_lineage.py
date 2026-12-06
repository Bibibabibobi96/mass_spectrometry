"""Verify exact original sample and prepared-owner lineage without publishing or execution."""

import json
from collections.abc import Mapping
from typing import Any
from pathlib import Path
from .artifacts import OpenedArtifact, open_artifact
from msplatform.contracts.field_solution import validate_field_solution_metadata
from msplatform.io.manifest_records import record_path, require_completed_terminal_publication, validate_file_record, verify_record


def original_sample_source(item: OpenedArtifact) -> OpenedArtifact | None:
    """Verify the flattened raw producer for an explicitly derived sample."""
    meta = item.metadata
    derived = meta.get('derivation') == 'offline_from_published_raw_samples'
    reference = meta.get('original_samples_reference')
    if not derived:
        if reference is not None:
            raise ValueError('original source reference requires derived samples')
        return None
    if reference is None:
        raise ValueError('derived samples require original source reference')
    original = open_artifact(reference, expected_kind='scalar_field_samples')
    validate_original_sample_source(item, original)
    return original


def validate_original_sample_source(item, original) -> None:
    """Require the derived product to borrow the exact flattened raw records."""
    if original.producer.get('status') != 'success':
        raise ValueError('original samples producer must be successful')
    if (original.metadata.get('derivation') is not None
            or original.metadata.get('original_samples_reference') is not None):
        raise ValueError('original samples source must be flattened')
    if item.product_schema_version == 2 or original.product_schema_version == 2:
        if (item.product_schema_version != 2 or original.product_schema_version != 2
                or item.metadata.get('raw_mask_sha256') != original.metadata.get('mask_sha256')
                or original.metadata.get('scalar_grid_role') != 'raw'):
            raise ValueError('derived scalar grid original mask or schema differs')
        pairs = [('raw_grid', 'scalar_grid')]
    else:
        raw = ('sampled_field_v', 'sampled_field_valid')
        if not all(k in original.data_records for k in raw):
            if any(k in original.data_records for k in raw) or original.metadata.get('conductor_support_policy') is not None:
                raise ValueError('original samples have incomplete raw pair')
            raw = ('field_v', 'field_valid')
        pairs = [('sampled_field_v', raw[0]), ('sampled_field_valid', raw[1])]
    names = ('grid','projection','request','geometry_validation','reopen_geometry',
             'reopen_solution','report','field_solution_manifest')
    pairs += [(name, name) for name in names]
    for name in ('writer', 'writer_manifest'):
        if name in item.data_records or name in original.data_records:
            pairs.append((name, name))
    for selected, source in pairs:
        if selected not in item.data_records or source not in original.data_records:
            raise ValueError('derived sample source record missing: ' + selected)
        a, b = item.data_records[selected], original.data_records[source]
        if (any(a.get(key) != b.get(key) for key in ('bytes','sha256','retention_role'))
                or item.data_path(selected).resolve(strict=True) != original.data_path(source).resolve(strict=True)):
            raise ValueError('derived sample source record differs: ' + selected)


def basis_original_owner_refs(source, *, resolve_source_manifests):
    """Protect only declared prepared owners and the captured-basis failed owner."""
    from msplatform.io.manifest_records import (validate_file_record, verify_record,
                                                require_completed_terminal_publication)
    import json

    metadata = source.metadata
    captured = (metadata.get('scope') == 'co_resident_stationary_workpoint'
                and metadata.get('identity_basis') == 'identity_captured_after_failed_python_validation')
    declared = source.data_records.get('prepared_manifest')
    if declared is None:
        if captured:
            raise ValueError('captured co-resident basis requires its prepared owner')
        return []
    prepared = validate_file_record(declared, 'prepared owner')
    current = dict(source.reference['manifest'], path=str(source.manifest_location))
    verify_record('field solution manifest', current)
    require_completed_terminal_publication(Path(current['path']))
    published = json.loads(Path(current['path']).read_text(encoding='utf-8-sig'))
    selected = published.get('products', {}).get(source.reference['product_id'], {})
    if (published.get('role') != 'simulation_run_manifest' or published.get('status') != 'success'
            or selected.get('kind') != 'field_solution' or selected.get('status') != 'complete'
            or selected.get('metadata') != metadata or selected.get('data', {}).get('prepared_manifest') != prepared
            or prepared not in [*published.get('inputs', {}).values(), *published.get('outputs', [])]):
        raise ValueError('field solution prepared owner binding differs')
    verify_record('prepared owner', prepared)
    path = Path(prepared['path'])
    if not path.is_absolute():
        raise ValueError('prepared owner manifest must be absolute')
    require_completed_terminal_publication(path)
    document = json.loads(path.read_text(encoding='utf-8-sig'))
    product = document.get('products', {}).get('model', {})
    if (document.get('role') != 'simulation_run_manifest' or document.get('status') != 'success'
            or product.get('kind') != 'prepared_model' or product.get('status') != 'complete'
            or product.get('metadata', {}).get('backend') != 'comsol'):
        raise ValueError('prepared owner product differs')
    if not captured:
        return [prepared]
    current, failed = resolve_source_manifests(source)
    if failed is None:
        raise ValueError('captured co-resident basis requires its failed original owner')
    recovered = json.loads(Path(current['path']).read_text(encoding='utf-8-sig'))
    request = recovered['inputs']['execution_request']
    verify_record('captured recovery request', request)
    request_doc = json.loads(Path(request['path']).read_text(encoding='utf-8-sig'))
    references = request_doc.get('capacity', {}).get('source_references', [])
    if (not isinstance(references, list)
            or sum(item.get('manifest_record') == prepared for item in references) != 1):
        raise ValueError('captured recovery does not bind its prepared owner')
    return [failed, prepared]


def read_json_object(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding='utf-8-sig'))
    if not isinstance(value, dict):
        raise ValueError('expected JSON object')
    return value

def read_metadata_product(reference: Mapping[str, Any] | OpenedArtifact, kind: str, names: tuple[str, ...]) -> tuple[dict[str, Any], dict[str, Any], Path]:
    """Verify only consumed metadata records; native MPH is not read or claimed."""
    if isinstance(reference, OpenedArtifact):
        manifest = dict(reference.reference['manifest'], path=str(reference.manifest_location))
        product_id = reference.product_id
    else:
        if not isinstance(reference, Mapping) or set(reference) != {'manifest', 'product_id'}:
            raise ValueError('explicit published product reference required')
        manifest = validate_file_record(reference['manifest'], 'producer manifest')
        product_id = reference['product_id']
    manifest = validate_file_record(manifest, 'producer manifest')
    if not Path(manifest['path']).is_absolute(): raise ValueError('absolute manifest required')
    path = record_path(manifest)
    verify_record('producer manifest', manifest)
    require_completed_terminal_publication(path)
    owner = read_json_object(path)
    product = owner['products'][product_id]
    if (type(owner.get('schema_version')) is not int or owner['schema_version'] not in (1, 2)
            or owner.get('role') != 'simulation_run_manifest' or owner.get('status') != 'success'
            or owner.get('lifecycle_state') == 'provisional' or type(product.get('schema_version')) is not int
            or product['schema_version'] not in ((1, 2) if kind in {'field_solution', 'scalar_field_samples'} else (1,))
            or product.get('kind') != kind or product.get('status') != 'complete'
            or not isinstance(product.get('metadata'), dict) or not isinstance(product.get('data'), dict) or not product['data']):
        raise ValueError('successful complete published product required')
    if kind == 'field_solution':
        validate_field_solution_metadata(product['schema_version'], product['metadata'], require_solver=False)
    bound = [*owner['inputs'].values(), *owner['outputs']]
    for name in names:
        record = validate_file_record(product['data'][name], name)
        if record not in bound: raise ValueError('product record not bound by producer: ' + name)
        verify_record(name, record, base_dir=path.parent)
    return owner, product, path
