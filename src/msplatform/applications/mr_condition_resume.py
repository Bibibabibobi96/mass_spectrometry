"""Hold one current stopped MR condition's exact audit-root continuation inputs.

This admission launches nothing and reconstructs no research/controller state.
Historical checkpoints and staged trial roots remain data, never this resume API.
"""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import ExitStack, contextmanager
from pathlib import Path

from msplatform.results.mr_condition_records import MrConditionResume
from msplatform.components.multi_reflection_tof.condition_grid import MrConditionPoint
from msplatform.components.multi_reflection_tof.physical_model import validate_physical_model
from msplatform.results.mr_prism_records import read_prism_records
from msplatform.applications.mr_condition_sources import (
    absolute_stage_record as _absolute, same_stage_record as _same_record,
    stage_output as _output, enter_native_stage as _hold_stage,
    registered_native_manifest_record as _catalog_manifest_record,
)
from msplatform.results.mr_workpoint_checkpoint import (
    load_checkpoint_object, read_lineage_entries, require_successful_child,
)


def _read(path):
    return load_checkpoint_object(Path(path), 'condition resume evidence')


def _same_path(value, path, base):
    if isinstance(value, Mapping):
        value = value.get('path')
    if not isinstance(value, str) or not value:
        raise ValueError('Resume configuration lacks its explicit bound path')
    candidate = Path(value)
    if not candidate.is_absolute():
        candidate = base / candidate
    if candidate.resolve(strict=True) != Path(path).resolve(strict=True):
        raise ValueError('Resume configuration path differs from its manifest-bound record')


def _input(manifest, hold, config, key, root):
    record = manifest.get('inputs', {}).get(key)
    if not isinstance(record, Mapping):
        raise ValueError('Resume source lacks manifest-bound input ' + key)
    hold([record])
    value = _absolute(record, root)
    _same_path(config.get('inputs', {}).get(key), value['path'], root)
    return value, _read(value['path'])


def _coordinates(document, point, *, model=False):
    if model:
        validate_physical_model(document)
        k = document['nominal']['target_drift_period_ratio']
        y = document['accelerator']['focus_y_anchor']['project_y_mm']
    else:
        if document.get('schema_version') != 1 or document.get('role') != 'mr_condition_input':
            raise ValueError('Resume condition input has an unsupported identity')
        k, y = document.get('K'), document.get('accelerator_y')
    if k != point.K or y != point.accelerator_y:
        raise ValueError('Previous condition resume differs from requested K/y')


@contextmanager
def hold_resume(store, point: MrConditionPoint, prior_condition_dict: Mapping):
    """Yield the original legal audit-root resume, held through its new consumer."""
    if not isinstance(point, MrConditionPoint) or not isinstance(prior_condition_dict, Mapping):
        raise TypeError('Condition resume requires its typed point and prior current condition row')
    original = prior_condition_dict.get('run_manifest')
    if original is None:
        yield None
        return
    if prior_condition_dict.get('K') != point.K or prior_condition_dict.get('accelerator_y') != point.accelerator_y:
        raise ValueError('Prior condition row differs from requested K/y')
    with ExitStack() as stack:
        condition_record, condition, config, summary, condition_hold = _hold_stage(
            stack, store, original, mode='mr_condition', ready=False)
        if condition.get('project') != 'multi_reflection_tof':
            raise ValueError('Resume condition source belongs to a different project')
        if summary.get('scientific_status') not in ('checkpoint','interrupted'):
            yield None
            return
        if summary.get('schema_version') != 1 or summary.get('role') != 'mr_condition_summary':
            raise ValueError('Resume condition scientific summary identity differs')
        _, condition_input = _input(condition, condition_hold, config, 'condition', Path(condition_record['path']).parent)
        _coordinates(condition_input, point)
        contract_record, condition_contract = _input(condition, condition_hold, config, 'condition_contract', Path(condition_record['path']).parent)
        _coordinates(condition_contract, point, model=True)
        _, handoff = _input(condition, condition_hold, config, 'condition_workpoint_handoff', Path(condition_record['path']).parent)
        if (handoff.get('schema_version') != 1 or handoff.get('role') != 'mrtof_native_condition_workpoint_handoff'
                or not isinstance(handoff.get('workpoint_arguments'), Mapping)):
            raise ValueError('Condition resume handoff identity differs')
        _same_path(handoff.get('conditionContract'), contract_record['path'], Path(condition_record['path']).parent)
        if not _same_record(summary.get('workpoint_manifest'), handoff.get('workpoint_manifest')):
            raise ValueError('Condition summary and handoff do not bind the same workpoint')
        parent_record, parent, parent_config, parent_summary, parent_hold = _hold_stage(
            stack, store, handoff['workpoint_manifest'], mode='downstream_fixed_grid_workpoint_iteration')
        parent_root = Path(parent_record['path']).parent
        if (parent.get('project') != 'multi_reflection_tof'
                or parent.get('run_id') != handoff['workpoint_arguments'].get('RunId')
                or parent_summary.get('schema_version') != 1
                or parent_summary.get('role') != 'mrtof_downstream_workpoint_iteration_summary'
                or parent_summary.get('scientific_status') != 'checkpoint'
                or parent_summary.get('resume_requires_new_run_id') is not True):
            raise ValueError('Condition workpoint is not an explicitly stopped current checkpoint')
        _same_path(handoff.get('workpoint_run_directory'), parent_root, parent_root)
        if summary.get('scientific_status') == 'interrupted' and parent_summary.get('external_interruption') is not True:
            raise ValueError('Condition interruption is not backed by its workpoint interruption')
        _, contract = _input(parent, parent_hold, parent_config, 'contract', parent_root)
        _coordinates(contract, point, model=True)
        _, lineage = _output(stack, parent, parent_hold, 'iteration_lineage.json')
        if lineage.get('schema_version') != 1 or lineage.get('role') != 'mrtof_downstream_workpoint_iteration_lineage':
            raise ValueError('Current condition resume requires its exact current lineage')
        entries = read_lineage_entries(lineage, base_dir=parent_root)
        if not entries.manifests:
            yield None
            return
        root_reference = lineage.get('root_workpoint_manifest')
        if not isinstance(root_reference, Mapping) or set(root_reference) != {'path','bytes','sha256'}:
            raise ValueError('Current lineage requires its exact recorded root identity')
        # The current lineage v1 root is a frozen path/bytes/SHA reference, not
        # an execution receipt. The Store guard below establishes actual ready.
        root_record, root, root_config, root_summary, root_hold = _hold_stage(
            stack, store, _absolute(dict(root_reference, exists=True), parent_root), ready=True)
        if root.get('project') != 'multi_reflection_tof' or root.get('mode') != 'downstream_fixed_grid_workpoint':
            raise ValueError('Staged trial-root continuation needs its separate current consumer; it is not an audit-root resume')
        if root_record['path'] in (condition_record['path'], parent_record['path']):
            raise ValueError('Workpoint lineage requires a separate successful audit root')
        _, root_contract = _input(root, root_hold, root_config, 'contract.json', Path(root_record['path']).parent)
        _coordinates(root_contract, point, model=True)
        if root_summary.get('target_drift_period_ratio') != point.K:
            raise ValueError('Workpoint root target K differs')
        known = {Path(root_record['path'])}
        known_ids = {root['run_id']}
        latest = None
        for index, child_path in entries.manifests.items():
            item = lineage['children'][index-1]
            source = dict(path=str(child_path.resolve()), exists=True, bytes=child_path.stat().st_size,
                          sha256=item['child_manifest_sha256'], retention_role='required_evidence')
            child_record, child, _, _, _ = _hold_stage(stack, store, source, mode='oa_mr')
            if child.get('project') != 'instrument_assembly' or child.get('run_id') != entries.run_ids[index]:
                raise ValueError('Workpoint child differs from its complete lineage identity')
            causal_parent = Path(str(item.get('parent_manifest', '')))
            if not causal_parent.is_absolute():
                causal_parent = parent_root / causal_parent
            if causal_parent.resolve(strict=True) not in known or child_path.resolve() in known or child['run_id'] in known_ids:
                raise ValueError('Workpoint child lineage is not a continuous acyclic retained-parent graph')
            if index in entries.decisions:
                matches = [record for record in parent['outputs'] if Path(record['path']).resolve() == entries.decisions[index].resolve()]
                if len(matches) != 1:
                    raise ValueError('Workpoint lineage decision is not manifest-bound')
                parent_hold(matches, outputs_only=True)
            known.add(child_path.resolve()); known_ids.add(child['run_id'])
            if child['status'] == 'success':
                require_successful_child(child_path)
                latest = child_record
        if latest is None:
            yield None
            return
        stripe_record = _catalog_manifest_record(store, handoff.get('stripeManifest'))
        continuation_record = _catalog_manifest_record(store, handoff.get('continuationManifest'))
        # The handoff contains exact historical paths; only the registered
        # immutable catalogue can supply their bytes/SHA identity.
        _hold_stage(stack, store, stripe_record,
            mode='dual_stripe_fixed_grid_native_downstream_seed', ready=True)
        from msplatform.applications.mr_condition_terminal import hold_reusable_stripe, validate_continuation_selection
        stripe = stack.enter_context(hold_reusable_stripe(store, point, stripe_record))
        _, continuation, _, continuation_summary, continuation_hold = _hold_stage(stack, store, continuation_record,
            mode='two_prism_segmented_voltage_branch_continuation', ready=True)
        if continuation.get('project') != 'multi_reflection_tof':
            raise ValueError('Continuation resume source belongs to a different project')
        identity = read_prism_records(Path(continuation_record['path']), require_current=True)
        continuation_hold([continuation['inputs']['physical_model']])
        model = _read(identity['model_record']['path']); _coordinates(model, point, model=True)
        validate_continuation_selection(continuation_summary,point,stripe.stripe_run_id)
        yield MrConditionResume(root_record, parent_record, latest, stripe_record, continuation_record)
