"""Held current MR condition evidence; historical readers remain separate."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from collections.abc import Iterator, Mapping
import json
from pathlib import Path

from msplatform.applications.mr_condition_sources import (
    enter_native_stage, registered_native_manifest_record,
    hold_provider,
)
from msplatform.results.mr_condition_records import (
    MrConditionTerminal, MrProviderReuse, MrConditionReuse, MrGridReuse,
)
from msplatform.components.multi_reflection_tof.fixed_mirror_stripe_operating_point import (
    FixedMirrorStripeOperatingPoint, decode_fixed_mirror_stripe_operating_point,
)
from msplatform.components.multi_reflection_tof.fixed_grid_mirror_stripe_handoff import load_fixed_grid_mirror_point
from msplatform.components.multi_reflection_tof.operating_authority import finite
from msplatform.execution.native_source_guard import guard_ready_store_evidence, registered_store_stage
from msplatform.inputs.mr_physical_model import read_current_physical_model
from msplatform.io.manifest_records import guarded_input_records, named_manifest_record, record_path
from msplatform.io.strict_json import load_json_object


@contextmanager
def hold_reusable_stripe(store, point, stripe_manifest_record) -> Iterator[FixedMirrorStripeOperatingPoint]:
    """Yield the existing selected Stripe type from one registered ready source.

    This is current execution admission, not an upgrade of a historical file or
    external author. The frozen parent mirror facts keep the original reader.
    """
    path, _, registered = registered_store_stage(store, stripe_manifest_record)
    if registered[1] != 'ready':
        raise ValueError('Reusable Stripe requires a ready publication in the selected Store')
    with ExitStack() as held:
        manifest, hold = held.enter_context(guard_ready_store_evidence(store, stripe_manifest_record))
        if (manifest.get('project') != 'multi_reflection_tof'
                or manifest.get('mode') != 'dual_stripe_fixed_grid_native_downstream_seed'
                or manifest.get('status') != 'success'
                or manifest.get('run_id') != path.parent.name):
            raise ValueError('Reusable Stripe source has a different project, role or run identity')
        parent_record = named_manifest_record(manifest['inputs'], 'parent_fixed_grid_run_manifest.json', 'fixed-grid parent')
        contract_record = named_manifest_record(manifest['inputs'], 'simion_candidate_two_zone.json', 'downstream contract')
        summary_record = named_manifest_record(manifest['outputs'], 'summary.json', 'Stripe summary')
        hold([parent_record, contract_record, summary_record])
        summary_path = record_path(summary_record, base_dir=path.parent)
        if summary_path.resolve() != path.parent/'summary.json':
            raise ValueError('Reusable Stripe summary is not the canonical current output')
        summary = load_json_object(summary_path)
        if (summary.get('status') != 'success' or summary.get('run_id') != manifest['run_id']
                or summary.get('scientific_status') != 'fixed_grid_native_mirror_exact_K_slow_energy_and_spatial_return_inverse_complete'):
            raise ValueError('Reusable Stripe lacks its explicit completed current scientific status')
        contract_path = record_path(contract_record, base_dir=path.parent)
        current = read_current_physical_model(contract_path)
        document = current.document
        if (finite(document['nominal']['target_drift_period_ratio'], 'contract K') != finite(point.K, 'condition K')
                or finite(document['accelerator']['focus_y_anchor']['project_y_mm'], 'contract accelerator y')
                    != finite(point.accelerator_y, 'condition accelerator y')):
            raise ValueError('Reusable Stripe frozen K/y differs from the requested condition')
        parent_path = record_path(parent_record, base_dir=path.parent)
        parent_manifest = load_json_object(parent_path)
        # Hold only the original reader's consumed small mirror facts, never PA.
        names = ('fixed_grid_voltage_point.json', 'mirror_real_field_period_comparison.json',
                 'native_transverse_l1.json', 'native_transverse_l1_probe_contract.json')
        mirror_records = [parent_manifest['run_config'],
            *(named_manifest_record(parent_manifest['outputs'], name, 'fixed-grid mirror fact') for name in names)]
        selected = {record_path(record, base_dir=parent_path.parent).resolve():
                    dict(record, path=str(record_path(record, base_dir=parent_path.parent).resolve()))
                    for record in mirror_records}
        held.enter_context(guarded_input_records(selected.values()))
        point_record = named_manifest_record(parent_manifest['outputs'], names[0], 'fixed-grid mirror point')
        fixed_sha = str(load_json_object(record_path(point_record, base_dir=parent_path.parent))
                        .get('source_contract_sha256', '')).upper()
        if fixed_sha != current.source_record['sha256'].upper():
            fixed_path = record_path(parent_manifest['run_config'], base_dir=parent_path.parent).parent/'inputs/simion_candidate_two_zone.json'
            fixed_records = [record for record in parent_manifest.get('inputs', {}).values()
                if record_path(record, base_dir=parent_path.parent).resolve() == fixed_path.resolve()]
            if len(fixed_records) != 1 or str(fixed_records[0].get('sha256', '')).upper() != fixed_sha:
                raise ValueError('Frozen mirror contract is not its exact manifest-bound source')
            held.enter_context(guarded_input_records((dict(fixed_records[0], path=str(fixed_path)),)))
        mirror = load_fixed_grid_mirror_point(parent_path, contract_path,
            downstream_record=dict(contract_record, path=str(contract_path)))
        selected_point = decode_fixed_mirror_stripe_operating_point(manifest,parent_manifest,summary,mirror,
            parent_manifest_sha256=parent_record['sha256'],scientific_status=summary['scientific_status'])
        if selected_point.target_period_ratio != point.K:
            raise ValueError('Reusable Stripe selected seed belongs to a different K')
        yield selected_point


def _point(document, point):
    if (document.get('schema_version') != 1
            or document.get('role') != 'mr_condition_input'
            or finite(document.get('K'), 'condition K') != finite(point.K, 'requested K')
            or finite(document.get('accelerator_y'), 'condition y') != finite(point.accelerator_y, 'requested y')):
        raise ValueError('Frozen condition input differs from its requested K/y')


def _input(held, manifest, config, hold, key, root):
    record = manifest.get('inputs', {}).get(key)
    if not isinstance(record, Mapping):
        raise ValueError('Current condition lacks its manifest-bound input: '+key)
    hold([record])
    target = record_path(record, base_dir=root).resolve(strict=True)
    configured = config.get('inputs', {}).get(key)
    if isinstance(configured, Mapping):configured = configured.get('path')
    if not isinstance(configured, str) or not configured:
        raise ValueError('Current condition lacks its configured input: '+key)
    original = Path(configured)
    if not original.is_absolute():original = root/original
    if original.resolve(strict=True) != target:
        raise ValueError('Condition configured input differs from its bound record')
    return record, load_json_object(target)


def _provider_from_summary(held, store, point, summary):
    record = registered_native_manifest_record(store, summary.get('provider_run_manifest'))
    # The receipt is selected from the provider's sealed output, never freshly
    # hashed from the condition summary's string path.
    path, _, row = registered_store_stage(store, record)
    sealed = json.loads(row[3]);asset = path.parents[2]
    receipt_path = Path(str(summary.get('provider_runtime_receipt', ''))).resolve(strict=True)
    if not receipt_path.is_relative_to(asset):
        raise ValueError('Condition provider receipt escapes its selected producer')
    member = sealed.get(receipt_path.relative_to(asset).as_posix())
    if not isinstance(member, Mapping):
        raise ValueError('Condition provider receipt is absent from its immutable seal')
    receipt = dict(member,path=str(receipt_path),exists=True,retention_role='required_evidence')
    entry = MrProviderReuse(point.K,record,receipt,
        finite(summary.get('provider_release_slow_energy_per_charge_v'),'provider slow energy'),
        finite(summary.get('provider_required_source_y_offset_mm'),'provider source y offset'))
    return held.enter_context(hold_provider(store,point,entry))


def _read_optional_diagnostic(held, store, value):
    # Match the original comparison: absent/missing diagnostic remains None.
    if value is None or value == '':return None
    if not isinstance(value,str):raise ValueError('Comparison diagnostic must be an explicit path')
    path=Path(value)
    if not path.is_file():return None
    path=path.resolve(strict=True)
    try:parts=path.relative_to(store.root).parts
    except ValueError as error:raise ValueError('Comparison diagnostic belongs to a different Store') from error
    if len(parts)<8 or parts[:2]!=('assets','native_stage') or parts[4]!='runs':
        raise ValueError('Comparison diagnostic has no registered source stage')
    manifest_path=store.root.joinpath(*parts[:6],'run_manifest.json')
    record=registered_native_manifest_record(store,str(manifest_path))
    _, manifest, _, _, hold=enter_native_stage(held,store,record,ready=True)
    matches=[item for item in manifest['outputs'] if record_path(item,base_dir=manifest_path.parent).resolve()==path]
    if len(matches)!=1:raise ValueError('Comparison diagnostic is not its unique manifest-bound output')
    hold(matches,outputs_only=True)
    return load_json_object(path)


def _comparison(held, store, condition, candidate=None):
    def packet(label,phase):
        samples=[] if candidate is None else (candidate.get('comparison') or {}).get('samples',[])
        matches=[sample for sample in samples if sample.get('label')==label]
        if len(matches)!=1:return None
        sample=matches[0]
        return dict(sample=sample,collection=(candidate.get('collection') or {}).get(phase),
            focus_diagnostic=_read_optional_diagnostic(held,store,sample.get('focus_diagnostic_path')),
            diagnostic=_read_optional_diagnostic(held,store,sample.get('diagnostic_path')),
            peak_contract_identity=json.dumps(sample['peak_analysis_contract'],ensure_ascii=False,separators=(',',':'))
                if 'peak_analysis_contract' in sample else None)
    physical=condition.get('physical_nonqualification')
    row=dict(terminal_stage=physical.get('stage') if isinstance(physical,Mapping) else
             ('workpoint_assessment' if candidate is not None else 'condition'),
        assessment_run_manifest=condition.get('assessment_run_manifest'),
        detector_plane_focus=dict(convergence_status=None if candidate is None else candidate.get('detector_plane_focus',{}).get('status'),
            te1_coordinate=None),
        center_gate=dict(baseline_passed=None,focused_passed=None,satisfied=None))
    focused=packet('root','focused')
    if candidate is not None:
        gates=candidate.get('center_workpoint',{})
        row['center_gate']=dict(baseline_passed=(gates.get('baseline') or {}).get('passed'),
            focused_passed=(gates.get('focused') or {}).get('passed'),satisfied=gates.get('satisfied'))
        if focused is not None:row['detector_plane_focus']['te1_coordinate']=focused['sample'].get('te1_coordinate')
    return dict(row=row,baseline=packet('baseline','baseline'),focused=focused)


@contextmanager
def hold_condition(store, point, manifest_record, expected_run_id) -> Iterator[MrConditionTerminal]:
    """Hold one exact current condition terminal; warnings remain observations."""
    with ExitStack() as held:
        record,manifest,config,summary,hold=enter_native_stage(held,store,manifest_record,
            mode='mr_condition')
        if manifest.get('project')!='multi_reflection_tof' or manifest.get('run_id')!=expected_run_id:
            raise ValueError('Condition terminal belongs to a different run/project')
        _,condition=_input(held,manifest,config,hold,'condition',Path(record['path']).parent)
        _point(condition,point)
        if summary.get('schema_version')!=1 or summary.get('role')!='mr_condition_summary':
            raise ValueError('Condition terminal summary has an unsupported scientific role')
        if manifest['status']!='success':
            yield MrConditionTerminal(expected_run_id,record,manifest['status'],None,None)
            return
        outcome=summary.get('workflow_outcome')
        if (finite(summary.get('K'),'summary K')!=point.K
                or finite(summary.get('accelerator_y_mm'),'summary y')!=point.accelerator_y
                or not isinstance(outcome,str) or not (outcome=='within_tolerance' or outcome.startswith('warning_'))):
            raise ValueError('Condition terminal summary differs from its K/y or supported outcome')
        provider=_provider_from_summary(held,store,point,summary)
        candidate=None;workpoint=None
        if summary.get('assessment_run_manifest'):
            selected=registered_native_manifest_record(store,summary['assessment_run_manifest'])
            _,assessment_manifest,_,candidate,_=enter_native_stage(held,store,selected,
                mode='mr_workpoint_assessment',ready=True)
            if (assessment_manifest.get('project')!='multi_reflection_tof'
                    or candidate.get('schema_version')!=1
                    or candidate.get('role')!='mrtof_workpoint_assessment_summary'
                    or candidate.get('workflow_outcome')!=outcome):
                raise ValueError('Condition and its selected evaluation outcome differ')
            workpoint=_evaluation_workpoint(held,store,point,candidate,provider)
        yield MrConditionTerminal(expected_run_id,record,'success',outcome,provider,
            _comparison(held,store,summary,candidate),workpoint)


def _evaluation_workpoint(held,store,point,summary,provider):
    record=registered_native_manifest_record(store,summary.get('workpoint_run_manifest'))
    record,manifest,config,_,hold=enter_native_stage(held,store,record,
        mode='downstream_fixed_grid_workpoint_iteration',ready=True)
    if manifest.get('project')!='multi_reflection_tof':raise ValueError('Evaluation workpoint project differs')
    contract_record,contract=_input(held,manifest,config,hold,'contract',Path(record['path']).parent)
    contract=read_current_physical_model(record_path(contract_record)).document
    if (finite(contract['nominal']['target_drift_period_ratio'],'workpoint K')!=point.K
            or finite(contract['accelerator']['focus_y_anchor']['project_y_mm'],'workpoint y')!=point.accelerator_y):
        raise ValueError('Evaluation workpoint differs from the selected K/y')
    recovery=config.get('parameters',{}).get('native_recovery_problem',{})
    receipt=recovery.get('accelerator_provider_receipt')
    if (not isinstance(receipt,str) or Path(receipt).resolve(strict=True)!=record_path(provider.runtime_receipt).resolve(strict=True)
            or abs(finite(recovery.get('source_y_offset_mm'),'workpoint source offset')-provider.required_source_y_offset_mm)>1e-12):
        raise ValueError('Evaluation workpoint provider receipt or source offset differs')
    return str(Path(record['path']).parent)


@contextmanager
def hold_initial_reuse(store, request, points) -> Iterator[MrGridReuse]:
    """Admit explicit v2 FileRecord maps; old path-only maps are not authors."""
    with ExitStack() as held:
        providers=[];by_k={};conditions={};requested={(p.K,p.accelerator_y):p for p in points}
        def read_map(path,role,key):
            path=Path(path).resolve(strict=True)
            # Author maps are already selected/frozen by the grid owner. Hold
            # those exact bytes here as well through downstream consumption.
            from msplatform.io.manifest_records import file_record
            held.enter_context(guarded_input_records((file_record(path,'required_evidence'),)))
            doc=load_json_object(path)
            if (set(doc)!={'schema_version','role',key} or type(doc['schema_version']) is not int
                    or doc['schema_version']!=2 or doc['role']!=role or not isinstance(doc[key],list)):
                raise ValueError('Initial reuse requires its exact current v2 FileRecord map')
            return doc[key]
        if request.provider_reuse_map_path is not None:
            for item in read_map(request.provider_reuse_map_path,'mr_condition_provider_reuse_map','providers'):
                if not isinstance(item,Mapping) or set(item) not in (
                        {'K','manifest','runtime_receipt','release_slow_energy_per_charge_v','required_source_y_offset_mm'},
                        {'K','manifest','runtime_receipt','release_slow_energy_per_charge_v','required_source_y_offset_mm','runtime_checkpoint'}):
                    raise ValueError('Provider reuse requires exact typed provider fields')
                k=finite(item['K'],'provider K')
                if k in by_k or k not in {p.K for p in points}:raise ValueError('Provider reuse repeats or selects an unrequested K')
                point=next(p for p in points if p.K==k)
                provider=held.enter_context(hold_provider(store,point,MrProviderReuse(**item)))
                by_k[k]=provider;providers.append(provider)
        if request.condition_reuse_map_path is not None:
            for item in read_map(request.condition_reuse_map_path,'mr_condition_reuse_map','conditions'):
                required={'K','accelerator_y','stripe_run_manifest','continuation_run_manifest'}
                if not isinstance(item,Mapping) or set(item) not in (required,required|{'evaluation_run_manifest'}):
                    raise ValueError('Condition reuse requires exact selected stage FileRecords')
                key=(finite(item['K'],'reuse K'),finite(item['accelerator_y'],'reuse y'))
                if key not in requested or key in conditions:raise ValueError('Condition reuse repeats or selects an unrequested K/y')
                point=requested[key]
                stripe=held.enter_context(hold_reusable_stripe(store,point,item['stripe_run_manifest']))
                _hold_continuation(held,store,point,item['continuation_run_manifest'],stripe)
                if point.K in by_k and abs(stripe.slow_energy_per_charge_v-by_k[point.K].release_slow_energy_per_charge_v)>1e-12:
                    raise ValueError('Reused Stripe and provider slow energies differ')
                if 'evaluation_run_manifest' in item and item['evaluation_run_manifest'] is None:
                    raise ValueError('Explicit evaluation reuse must contain its FileRecord')
                evaluation=item.get('evaluation_run_manifest')
                if evaluation is not None:
                    if point.K not in by_k:raise ValueError('Evaluation reuse requires its explicit exact provider selection')
                    _,manifest,_,summary,_=enter_native_stage(held,store,evaluation,mode='mr_workpoint_assessment',ready=True)
                    outcome=summary.get('workflow_outcome')
                    if (manifest.get('project')!='multi_reflection_tof' or summary.get('role')!='mrtof_workpoint_assessment_summary'
                            or not isinstance(outcome,str) or not (outcome=='within_tolerance' or (outcome.startswith('warning_') and outcome.endswith('__continue_parameter_scan')))):
                        raise ValueError('Evaluation reuse lacks a supported terminal outcome')
                    _evaluation_workpoint(held,store,point,summary,by_k[point.K])
                conditions[key]=MrConditionReuse(item['stripe_run_manifest'],item['continuation_run_manifest'],evaluation)
        yield MrGridReuse(tuple(providers),conditions)


def _hold_continuation(held,store,point,record,stripe):
    from msplatform.results.mr_prism_records import read_prism_records
    _,manifest,_,summary,hold=enter_native_stage(held,store,record,
        mode='two_prism_segmented_voltage_branch_continuation',ready=True)
    if manifest.get('project')!='multi_reflection_tof':raise ValueError('Continuation project differs')
    identity=read_prism_records(record_path(record),require_current=True)
    hold([manifest['inputs']['physical_model']])
    model=read_current_physical_model(record_path(identity['model_record'])).document
    if (model['nominal']['target_drift_period_ratio']!=point.K
            or model['accelerator']['focus_y_anchor']['project_y_mm']!=point.accelerator_y):
        raise ValueError('Reused continuation model differs from its selected K/y')
    validate_continuation_selection(summary,point,stripe.stripe_run_id)


def validate_continuation_selection(summary,point,stripe_run_id):
    """Apply the actual native condition's one-root K/y/Stripe selection proof."""
    pair=summary.get('inputs',{}).get('accelerator_exit_source_receipt',{}).get('pair_identity',{})
    root=summary.get('continuation',{})
    if (root.get('joint_root_tolerance_reached') is not True
            or not isinstance(root.get('joint_root_candidates'),list) or len(root['joint_root_candidates'])!=1
            or pair.get('target_drift_period_ratio')!=point.K or pair.get('accelerator_y_anchor_mm')!=point.accelerator_y
            or summary.get('inputs',{}).get('stripe_seed',{}).get('source_stripe_run_id')!=stripe_run_id):
        raise ValueError('Reused continuation lacks its unique selected same-Stripe K/y root')
