"""Attest exactly one actual PA family across a current prepared Fly partition."""
from __future__ import annotations

from pathlib import Path
import re
from typing import Any

from msplatform.contracts.rf_pa_identity import validate_pa_core_inventory
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import named_manifest_record, record_path, require_completed_terminal_publication, verify_record
from msplatform.io.rf_transport_observations import TRANSPORT_TABLE_FORMAT
from msplatform.io.strict_json import load_json_object
from msplatform.results.rf_continuation import read_rf_ancestry


def _published(path: Path, *, project: str, mode: str) -> dict:
    manifest_path = path / 'run_manifest.json'
    require_completed_terminal_publication(manifest_path)
    document = load_json_object(manifest_path)
    if (document.get('run_id'), document.get('project'), document.get('mode')) != (path.name, project, mode):
        raise ValueError('RF prepared Fly owner differs')
    if document.get('status') not in {'success', 'failed', 'interrupted'}:
        raise ValueError('RF prepared Fly owner is not terminal')
    return document


def _input(run: Path, manifest: dict, role: str) -> tuple[dict, dict]:
    record = manifest.get('inputs', {}).get(role)
    if not isinstance(record, dict):
        raise ValueError('RF prepared Fly lacks manifest-bound ' + role)
    verify_record(role, record, base_dir=run)
    return record, load_json_object(record_path(record, base_dir=run))


def _unique_outputs(run: Path, manifest: dict) -> dict[Path, dict]:
    records = {}
    for record in manifest.get('outputs', []):
        path = record_path(record, base_dir=run)
        if path in records:
            raise ValueError('RF prepared Fly owner has duplicate output records')
        records[path] = record
    return records


def _bound_identity(
    compact: Any, records, *, binding_run: Path, owner_run: Path, label: str,
) -> dict:
    """Match the producer projection to one original byte-bound Store record."""
    if (not isinstance(compact, dict) or not isinstance(compact.get('path'), str)
            or not compact['path'] or type(compact.get('bytes')) is not int or compact['bytes'] < 0
            or not isinstance(compact.get('sha256'), str)
            or re.fullmatch(r'[A-F0-9]{64}', compact['sha256']) is None):
        raise ValueError(label)
    path = record_path(compact, base_dir=binding_run)
    matches = [actual for actual in records if isinstance(actual, dict)
               and record_path(actual, base_dir=owner_run) == path]
    if (len(matches) != 1 or type(matches[0].get('bytes')) is not int
            or matches[0]['bytes'] != compact['bytes'] or matches[0].get('sha256') != compact['sha256']):
        raise ValueError(label)
    return matches[0]


def _receipt(run: Path, manifest: dict, key: str, batch: dict, case: str,
             inherited: dict[Path, str] | None) -> tuple[dict, dict]:
    index = batch['index']
    leaf = run / 'results' / f'simion_batch_completion__{case}__batch_{index:02}.json'
    matches = [record for record in manifest.get('outputs', []) if record_path(record, base_dir=run) == leaf]
    if len(matches) != 1:
        raise ValueError('RF prepared Fly requires exactly one original batch receipt: ' + key)
    record = matches[0]
    verify_record('original Fly batch receipt', record, base_dir=run)
    if inherited is not None and inherited.get(leaf) != record['sha256']:
        raise ValueError('RF inherited Fly receipt identity differs: ' + key)
    receipt = load_json_object(leaf)
    lo, hi = batch['particle_id_min'], batch['particle_id_max']
    expected = {'schema_version': 2, 'role': 'multipole_simion_completed_batch', 'case': case,
                'batch_index': index, 'particle_id_min': lo, 'particle_id_max': hi,
                'state_format': TRANSPORT_TABLE_FORMAT,
                'particle_count': hi - lo + 1}
    if any(type(receipt.get(name)) is not type(value) or receipt[name] != value for name, value in expected.items()):
        raise ValueError('RF prepared Fly lacks current field-attested receipt: ' + key)
    binding_record, binding = _input(run, manifest, 'simion_fly_pa_binding')
    if receipt.get('field_binding_sha256') != binding_record['sha256']:
        raise ValueError('RF prepared Fly receipt did not name its actual field binding: ' + key)
    if (type(binding.get('schema_version')) is not int or binding['schema_version'] != 1
            or binding.get('role') != 'rf_prepared_fly_pa_binding' or binding.get('run_id') != run.name):
        raise ValueError('RF prepared Fly field binding owner differs')
    checkpoint = binding.get('checkpoint')
    bound_checkpoint = _bound_identity(checkpoint, [*manifest.get('inputs', {}).values(), *manifest.get('outputs', [])],
        binding_run=run, owner_run=run, label='RF prepared Fly checkpoint is not bound by its original owner')
    verify_record('original Fly field checkpoint', bound_checkpoint, base_dir=run)
    checkpoint_path = record_path(bound_checkpoint, base_dir=run)
    proof = load_json_object(checkpoint_path)
    source_manifest = binding.get('source_manifest')
    field_run = run
    if source_manifest is not None:
        source_record = _bound_identity(source_manifest, [manifest.get('inputs', {}).get('simion_field_producer_manifest')],
            binding_run=run, owner_run=run, label='RF Fly field producer is not an explicit bound origin')
        verify_record('original Fly field producer', source_record, base_dir=run)
        field_run = record_path(source_record, base_dir=run).parent
    if (proof.get('role'), proof.get('status'), proof.get('producer_run_directory')) != (
            'multipole_simion_field_checkpoint', 'prepared', str(field_run)):
        raise ValueError('RF Fly field checkpoint owner differs')
    field_manifest = manifest if source_manifest is None else _published(field_run, project=manifest['project'], mode=manifest['mode'])
    if source_manifest is not None:
        _bound_identity(checkpoint, [*field_manifest.get('inputs', {}).values(), *field_manifest.get('outputs', [])],
            binding_run=run, owner_run=field_run, label='RF original field producer does not bind the selected checkpoint')
    controller = Path(proof['controller_path'])
    response_ids = proof['field_identity']['response_ids']
    if (not controller.is_relative_to(field_run) or controller.name != 'quad_monolithic.pa0'
            or not isinstance(response_ids, list) or not response_ids
            or any(type(i) is not int or i <= 0 for i in response_ids)
            or len(response_ids) != len(set(response_ids))):
        raise ValueError('RF Fly field checkpoint response namespace differs')
    inventory = validate_pa_core_inventory(binding.get('inventory'), stem='quad_monolithic', response_ids=response_ids)
    field_records = _unique_outputs(field_run, field_manifest)
    for name, identity in inventory.items():
        field = controller.with_name(name)
        actual = field_records.get(field, {})
        if str(field) not in proof['payload_paths'] or any(actual.get(k) != identity[k] for k in ('bytes', 'sha256')):
            raise ValueError('RF Fly PA inventory differs from the original field owner: ' + name)
    leaves = receipt.get('outputs')
    if not isinstance(leaves, list) or not leaves or any(not isinstance(leaf, str) or Path(leaf).is_absolute() for leaf in leaves):
        raise ValueError('RF Fly receipt has no actual output set')
    expected_paths = {run / name for name in leaves}
    if len(expected_paths) != len(leaves):
        raise ValueError('RF terminal output paths are duplicated')
    if inherited is not None and expected_paths != set(inherited) - {leaf}:
        raise ValueError('RF inherited terminal paths differ from the original batch receipt')
    if any(not path.is_relative_to(run) or '..' in path.parts for path in expected_paths):
        raise ValueError('RF terminal path escapes its original owner')
    output_by_path = _unique_outputs(run, manifest)
    for path in expected_paths:
        declared = output_by_path.get(path)
        if declared is None or (inherited is not None and inherited[path] != declared['sha256']):
            raise ValueError('RF terminal output is not bound by its original owner')
        verify_record('original Fly terminal output', declared, base_dir=run)
    return record, inventory


def _partition_units(partition: dict, case: str) -> list[tuple[str, dict]]:
    if not isinstance(case, str) or re.fullmatch(r'[a-z][a-z0-9_]*', case) is None:
        raise ValueError('RF prepared Fly case identity differs')
    batches = partition.get('batches')
    if not isinstance(batches, list) or not batches or type(partition.get('batch_count')) is not int or partition['batch_count'] != len(batches):
        raise ValueError('RF prepared Fly partition is invalid')
    keys = []
    next_id = 1
    for index, batch in enumerate(batches, 1):
        if (not isinstance(batch, dict) or any(type(batch.get(k)) is not int for k in ('index', 'particle_id_min', 'particle_id_max'))
                or batch['index'] != index or batch['particle_id_min'] != next_id or batch['particle_id_max'] < next_id):
            raise ValueError('RF prepared Fly population partition differs')
        keys.append(f'{case}.batch_{index:02}')
        next_id = batch['particle_id_max'] + 1
    if type(partition.get('particle_count')) is not int or partition['particle_count'] != next_id - 1:
        raise ValueError('RF prepared Fly population does not close')
    return list(zip(keys, batches, strict=True))


def _replay_units(plan: dict, partition: list[tuple[str, dict]]) -> dict[str, dict]:
    rows = plan.get('units')
    if (type(plan.get('schema_version')) is not int or plan['schema_version'] != 2 or not isinstance(rows, list)
            or any(not isinstance(row, dict) or row.get('action') not in {'reuse', 'replay'} for row in rows)
            or [row.get('key') for row in rows] != [key for key, _ in partition]):
        raise ValueError('RF prepared Fly replay plan does not cover the successor partition')
    return {row['key']: row for row in rows}


def _attest_units(partition: list[tuple[str, dict]], units: dict[str, dict],
                  ancestors: dict[Path, dict], case: str, *, local_owner: tuple[Path, dict] | None = None) -> dict:
    common = None
    facts = []
    reused = 0
    for key, batch in partition:
        inherited = None
        unit = units.get(key, {})
        if unit.get('action') == 'reuse':
            reused += 1
            outputs = unit.get('terminal_outputs')
            if not isinstance(outputs, list) or not outputs:
                raise ValueError('RF inherited terminal outputs are missing: ' + key)
            inherited = {Path(record['path']).resolve(strict=True): record['sha256'] for record in outputs}
            if len(inherited) != len(outputs):
                raise ValueError('RF inherited terminal paths are duplicated: ' + key)
            candidates = [(path, source) for path, source in ancestors.items()
                          if all(item.is_relative_to(path) for item in inherited)]
            if len(candidates) != 1:
                raise ValueError('RF inherited Fly owner is outside protected lineage: ' + key)
            owner, original = candidates[0]
        elif local_owner is None:
            continue
        else:
            owner, original = local_owner
        record, inventory = _receipt(owner, original, key, batch, case, inherited)
        if common is not None and common != inventory:
            raise ValueError('RF prepared Fly contains mixed field families')
        common = inventory
        facts.append({'key': key, 'producer_run_id': owner.name, 'receipt_sha256': record['sha256'],
                      'producer_manifest_sha256': file_sha256(owner / 'run_manifest.json')})
    return {'inventory': common, 'unit_origins': facts, 'reused_fly_batches': reused}


def attest_prelaunch_reused_pa_family(predecessor_manifest: dict, *, partition: dict, replay: dict,
                                     project: str, mode: str, case: str) -> dict:
    """Verify only reused units, before a successor publishes any local receipts.

    The caller holds its existing continuation evidence guard during selection
    and launch. This reader independently verifies original closed evidence
    without copying it, inspecting PA payload bytes, or qualifying pending units.
    """
    verify_record('RF prelaunch predecessor manifest', predecessor_manifest)
    predecessor_path = record_path(predecessor_manifest)
    predecessor = predecessor_path.parent
    if predecessor_path.name != 'run_manifest.json':
        raise ValueError('RF prelaunch requires an exact predecessor manifest')
    chain = read_rf_ancestry(predecessor, project, mode, record_verifier=verify_record)
    ancestors = {path: _published(path, project=project, mode=mode) for path in chain}
    source = ancestors[predecessor]
    verify_record('RF prelaunch predecessor configuration', source['run_config'], base_dir=predecessor)
    config = record_path(source['run_config'], base_dir=predecessor)
    if config != predecessor / 'run_config.json':
        raise ValueError('RF prelaunch predecessor configuration is not its original run config')
    expected = {'run_dir': str(predecessor), 'run_id': predecessor.name,
                'manifest_sha256': predecessor_manifest['sha256'],
                'run_config_sha256': source['run_config']['sha256']}
    if replay.get('predecessor') != expected:
        raise ValueError('RF prelaunch replay predecessor identity differs')
    _, original_partition = _input(predecessor, source, 'simion_execution_batch_plan')
    if partition != original_partition:
        raise ValueError('RF prelaunch replay partition differs from its guarded predecessor')
    ordered = _partition_units(partition, case)
    units = _replay_units(replay, ordered)
    for action, count_key in (('reuse', 'reusable_unit_count'), ('replay', 'replay_unit_count')):
        count = replay.get(count_key)
        if type(count) is not int or count != sum(unit['action'] == action for unit in units.values()):
            raise ValueError('RF prelaunch replay unit census differs')
    return _attest_units(ordered, units, ancestors, case)


def attest_prepared_pa_family(successor_manifest: dict, *, project: str, mode: str, case: str,
                              transport_summary: dict | None = None) -> dict:
    """Verify real original receipts against the exact published successor partition.

    Do not open PA payloads here: their path-free inventory is written by the Fly
    owner while it has protected the selected native workbench field family.
    A continuation may be usable as data without this scientific qualification.
    """
    manifest_path = record_path(successor_manifest)
    if manifest_path.name != 'run_manifest.json':
        raise ValueError('RF prepared Fly requires an exact successor manifest')
    verify_record('RF successor manifest', successor_manifest)
    run = manifest_path.parent
    manifest = _published(run, project=project, mode=mode)
    if manifest['status'] != 'success':
        raise ValueError('RF prepared Fly qualification requires a successful successor')
    if transport_summary is not None:
        original = named_manifest_record(manifest.get('outputs', []), 'summary.json')
        if any(original.get(key) != transport_summary.get(key) for key in ('sha256', 'bytes')):
            raise ValueError('RF transport summary differs from its original Fly owner')
    _, partition = _input(run, manifest, 'simion_execution_batch_plan')
    ordered = _partition_units(partition, case)
    has_plan = 'continuation_plan' in manifest.get('inputs', {})
    has_parent = 'continuation_predecessor_manifest' in manifest.get('inputs', {})
    if has_plan != has_parent:
        raise ValueError('RF prepared Fly continuation provenance is incomplete')
    units: dict[str, dict[str, Any]] = {}
    ancestors: dict[Path, dict] = {}
    if has_plan:
        _, plan = _input(run, manifest, 'continuation_plan')
        units = _replay_units(plan, ordered)
        chain = read_rf_ancestry(run, project, mode, record_verifier=verify_record)
        ancestors = {path: _published(path, project=project, mode=mode) for path in chain[1:]}
    return _attest_units(ordered, units, ancestors, case, local_owner=(run, manifest))
