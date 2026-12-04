"""Read an authenticated current OA/TOF private runtime and its complete native closure.

This reader never rebuilds a missing family, selects archived Formal assets or
claims that a saved IOB is relocatable. Callers hold the Store source guard and
all returned file records while copying or reading native payloads.
"""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path
import re
from typing import Any

from msplatform.io.manifest_records import validate_file_record, verify_record
from msplatform.results.artifacts import OpenedArtifact, open_artifact
from msplatform.results.simion_layout_registration import (
    OA_LAYOUT_KIND, layout_bundle_names, validate_layout_registration,
)


@dataclass(frozen=True)
class TwoZoneRuntimeSource:
    source: OpenedArtifact
    contract: dict[str, Any]
    component_plan: dict[str, Any]
    receipt: dict[str, Any]
    runtime_root: Path
    runtime_files: dict[str, dict[str, Any]]
    text_files: dict[str, dict[str, Any]]
    template_files: dict[str, dict[str, Any]]
    records: dict[str, dict[str, Any]]


def read_two_zone_runtime(reference, *, ready_family_validator=None) -> TwoZoneRuntimeSource:
    """Require the actual completed current product, PA family and source physics."""
    source = open_artifact(reference, expected_kind='oa_two_zone_simion_evaluation')
    manifest = json.loads(source.manifest_location.read_text(encoding='utf-8-sig'))
    owner = source.manifest_location.parent.resolve()
    sealed = {}
    for value in [*manifest.get('inputs', {}).values(), *manifest.get('outputs', [])]:
        if not isinstance(value, dict) or not isinstance(value.get('path'), str):
            continue
        record = validate_file_record(value, 'two-zone manifest member')
        path = Path(record['path'])
        path = (owner / path).resolve() if not path.is_absolute() else path.resolve()
        if path in sealed and any(record[key] != sealed[path][key] for key in ('bytes', 'sha256')):
            raise ValueError('two-zone manifest has conflicting member identities')
        sealed[path] = dict(record, path=str(path))
    records = {}

    def member(path, label):
        path = Path(path).resolve()
        if not path.is_relative_to(owner) or path not in sealed:
            raise ValueError('current two-zone runtime member is not sealed by its owner: ' + label)
        record = sealed[path]
        if str(path) not in records:
            verify_record('current two-zone ' + label, record)
            records[str(path)] = record
        return dict(record)

    def read(name):
        path = source.data_path(name)
        member(path, name)
        return json.loads(path.read_text(encoding='utf-8-sig'))

    contract, plan, receipt = read('resolved_contract'), read('component_pa_plan'), read('native_runtime_receipt')
    if build_record := receipt.get('source_build_receipt'):
        build_record = validate_file_record(build_record, 'original private build receipt')
        sealed_build = member(build_record['path'], 'original private build receipt')
        if any(build_record[key] != sealed_build[key] for key in ('bytes', 'sha256')):
            raise ValueError('publication receipt differs from its manifest-bound private build receipt')
        original = json.loads(Path(build_record['path']).read_text(encoding='utf-8-sig'))
        current = dict(receipt)
        current.pop('source_build_receipt')
        original_rows = original.get('components')
        current_rows = current.get('components')
        if not isinstance(original_rows, list) or not isinstance(current_rows, list) or len(original_rows) != len(current_rows):
            raise ValueError('publication component set differs from its private build receipt')
        from copy import deepcopy
        projected = deepcopy(original)
        for before, after in zip(projected['components'], current_rows, strict=True):
            if before.get('source') != 'private_pending_standalone_responses':
                continue
            if after.get('source') != 'published_standalone_responses' or ready_family_validator is None:
                raise ValueError('private PA generation lacks its verified ready owner')
            planned = [item for item in plan.get('components', []) if item.get('role') == before.get('role')]
            if len(planned) != 1:
                raise ValueError('publication family does not match exactly one component plan')
            ready_family_validator(before, after, planned[0])
            before['source'] = after['source']
            before['asset']['generation_directory'] = after['asset']['generation_directory']
        if projected != current:
            raise ValueError('publication receipt changes the original private build facts')
    baseline = source.data_records['baseline']
    if str(contract.get('inputs', {}).get('baseline_sha256', '')).upper() != baseline['sha256'].upper():
        raise ValueError('current runtime resolved geometry differs from its sealed baseline')
    iob = source.data_records['native_iob']
    runtime_root = source.data_path('native_iob').parent.resolve()
    if (type(receipt.get('schema_version')) is not int or receipt['schema_version'] != 1
            or receipt.get('role') != 'oatof_simion_private_runtime' or receipt.get('status') != 'verified'
            or receipt.get('run_id') != manifest.get('run_id')
            or Path(receipt.get('output_directory', '')).resolve() != runtime_root
            or receipt.get('canonical_iob_verified') is not True
            or receipt.get('execution_alias_removed') is not True
            or receipt.get('published_native_members_opened') is not False
            or str(receipt.get('component_plan_sha256', '')).upper() != source.data_records['component_pa_plan']['sha256'].upper()
            or not isinstance(receipt.get('iob'), dict)
            or any(receipt['iob'].get(key) != iob[key] for key in ('path', 'bytes', 'sha256'))):
        raise ValueError('current two-zone private runtime receipt differs')
    member(source.data_path('native_iob'), 'native_iob')
    source_ion = source.data_records['source']
    if (not isinstance(receipt.get('source_ion'), dict)
            or any(receipt['source_ion'].get(key) != source_ion[key] for key in ('bytes', 'sha256'))):
        raise ValueError('current runtime particle source differs from its product')
    inventory = receipt.get('files')
    if not isinstance(inventory, list) or not inventory:
        raise ValueError('current runtime requires its complete private PA inventory')
    runtime_files = {}
    for value in inventory:
        row = validate_file_record(value, 'private PA member')
        path = Path(row['path']).resolve()
        if not path.is_relative_to(runtime_root) or not re.search(r'\.pa(?:\d+|#|-surf)?$', path.name):
            raise ValueError('current runtime PA member is outside its native directory')
        relative = path.relative_to(runtime_root).as_posix()
        actual = member(path, relative)
        if relative in runtime_files or any(actual[key] != row[key] for key in ('bytes', 'sha256')):
            raise ValueError('current runtime PA inventory repeats or changes a sealed member')
        runtime_files[relative] = actual
    actual_paths = {path.resolve() for path in runtime_root.rglob('*')
                    if path.is_file() and re.search(r'\.pa(?:\d+|#|-surf)?$', path.name)}
    if actual_paths != {Path(row['path']) for row in runtime_files.values()}:
        raise ValueError('current runtime PA receipt does not describe the complete native family')
    components = plan.get('components')
    receipts = receipt.get('components')
    roles = ('accelerator', 'reflectron', 'flight_tube', 'detector')
    if (plan.get('role') != 'oatof_simion_component_pa_plan' or type(plan.get('schema_version')) is not int
            or plan['schema_version'] != 1 or not isinstance(components, list) or not isinstance(receipts, list)
            or len(components) != 4 or len(receipts) != 4
            or {row.get('role') for row in components} != set(roles)
            or {row.get('role') for row in receipts} != set(roles)):
        raise ValueError('current runtime requires the same four declared component families')
    executable_sha = receipt.get('simion_executable_sha256')
    if not isinstance(executable_sha, str) or re.fullmatch(r'[0-9a-fA-F]{64}', executable_sha) is None:
        raise ValueError('current runtime executable identity differs')
    for component in components:
        identity = component.get('identity', {}).get('simion_identity', {})
        if (identity.get('release') != 'SIMION 2020'
                or str(identity.get('executable_sha256', '')).upper() != executable_sha.upper()):
            raise ValueError('current runtime component executable identity differs')
        role, stem = component['role'], component['stem']
        controller = stem + '.pa0'
        if controller not in runtime_files:
            raise ValueError('current runtime controller is missing: ' + controller)
        declared = next(row for row in receipts if row['role'] == role)
        if Path(declared.get('controller_path', '')).resolve() != Path(runtime_files[controller]['path']):
            raise ValueError('current runtime component controller differs')
        if role in ('accelerator', 'reflectron'):
            rings = contract['rings']
            values = [rings['accelerator_count']] if role == 'accelerator' else [rings['stage1_count'], rings['stage2_count']]
            if any(type(value) is not int or value < 1 for value in values):
                raise ValueError('current runtime electrode count is invalid')
            highest = 4 + sum(values)
            ids = list(range(1, highest + 1))
            if (component.get('response_ids') != ids
                    or component.get('identity', {}).get('basis_namespace', {}).get('electrode_ids') != ids
                    or any(stem + suffix not in runtime_files for suffix in ['.pa#', *('.pa'+str(index) for index in ids)])):
                raise ValueError('current runtime response family differs from its resolved geometry')
    text_files = {name: member(runtime_root/name, name) for name in (
        'oatof_resolved.lua', 'oatof_ideal_grounded.lua', 'oatof_ideal_grounded.fly2', 'oatof_ideal_grounded.con')}
    registration = read('template_registration')
    product = registration.get('products', {}).get('layout', {})
    validate_layout_registration(product, registration.get('status'))
    if product['metadata']['layout_kind'] != OA_LAYOUT_KIND:
        raise ValueError('current runtime GUI seed is not the OA four-slot product')
    template_root = source.data_path('template_iob').parent
    template_files = {}
    for key, name in layout_bundle_names(OA_LAYOUT_KIND).items():
        actual = member(template_root/name, 'template/' + name)
        expected = product['data'][key]
        if any(actual[field] != expected[field] for field in ('bytes', 'sha256')):
            raise ValueError('current runtime GUI seed differs from its registered source')
        template_files[name] = actual
    for name in source.data_records:
        member(source.data_path(name), name)
    return TwoZoneRuntimeSource(source, contract, plan, receipt, runtime_root,
        runtime_files, text_files, template_files, records)
