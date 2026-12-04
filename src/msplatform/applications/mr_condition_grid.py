"""Calculate an ordered set of MR conditions with one parent Store reservation."""
from __future__ import annotations

from collections.abc import Callable, Mapping
from contextlib import ExitStack
from copy import deepcopy
from dataclasses import dataclass
from functools import partial
import inspect
from pathlib import Path
from typing import ContextManager

from msplatform.analysis.mr_condition_comparison import project_detector_comparison, compare_condition_grid
from msplatform.components.multi_reflection_tof.condition_grid import (
    MrConditionPoint, condition_attempt_id, condition_key, provider_key, terminal_state,
)
from msplatform.inputs.mr_condition_grid import MrConditionGridRequest, load_condition_grid
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.owner import current_managed_native_store, run_managed_stage, standalone_native_store
from msplatform.execution.inputs import resolve_python_module_sources
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.powershell_action import result as stage_result
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.results.mr_condition_records import (
    MrConditionResume, MrConditionReuse, MrConditionTerminal, MrGridReuse, MrProviderReuse,
)


@dataclass(frozen=True)
class MrConditionInvocation:
    point: MrConditionPoint
    run_id: str
    condition_input_path: Path
    context_path: Path
    composition_plan_path: Path
    local_scope_path: Path | None
    provider_reuse: MrProviderReuse | None
    condition_reuse: MrConditionReuse | None
    resume: MrConditionResume | None
    runtime_checkpoint: Mapping | None
    qualified_workpoint_run_path: str | None = None


@dataclass(frozen=True)
class MrConditionAdmissions:
    hold_initial_reuse: Callable[..., ContextManager[MrGridReuse]]
    hold_checkpoint: Callable[..., ContextManager[dict]]
    hold_provider: Callable[..., ContextManager[MrProviderReuse]]
    hold_condition: Callable[..., ContextManager[MrConditionTerminal]]
    hold_resume: Callable[..., ContextManager[MrConditionResume | None]]


def _sources(request, condition_owner, admission):
    paths = dict(author=Path(request.input_path).resolve(strict=True),
        context=Path(request.context_path).resolve(strict=True),
        composition_plan=Path(request.composition_plan_path).resolve(strict=True))
    for name in ('local_scope_path','provider_reuse_map_path','condition_reuse_map_path'):
        value = getattr(request,name)
        if value is not None:
            paths[name.removesuffix('_path')] = Path(value).resolve(strict=True)
    code = resolve_python_module_sources(('msplatform.applications.mr_condition_grid',
        'msplatform.applications.mr_condition_execution',
        'msplatform.inputs.mr_condition_grid','msplatform.components.multi_reflection_tof.condition_grid',
        'msplatform.analysis.mr_condition_comparison', 'msplatform.results.mr_workpoint_checkpoint',
        'msplatform.results.mr_condition_records'))
    for name,path in code.items():
        paths['code:'+name] = path
    paths['schema'] = Path(__file__).parents[1]/'contracts/schemas/mr_condition_grid_input.schema.json'
    for name,callback in [('condition_owner',condition_owner), *vars(admission).items()]:
        if not callable(callback):
            raise TypeError('Every MR condition owner/admission must be an explicit callable')
        target = callback.func if isinstance(callback,partial) else callback
        source = inspect.getsourcefile(inspect.unwrap(target))
        if source is None:
            raise ValueError('MR condition admission requires its actual source implementation')
        paths['callback:'+name] = Path(source).resolve(strict=True)
    unique = {}
    seen = set()
    for name,path in paths.items():
        path = Path(path).resolve(strict=True)
        if path not in seen:
            seen.add(path)
            unique[name] = file_record(path,'required_evidence')
    return unique


def _provider_value(provider):
    if not isinstance(provider,MrProviderReuse):
        raise TypeError('MR provider admission must return MrProviderReuse')
    return dict(K=provider.K,manifest=dict(provider.manifest),runtime_receipt=dict(provider.runtime_receipt),
        release_slow_energy_per_charge_v=provider.release_slow_energy_per_charge_v,
        required_source_y_offset_mm=provider.required_source_y_offset_mm,
        runtime_checkpoint=None if provider.runtime_checkpoint is None else dict(provider.runtime_checkpoint))


def _provider_read(value):
    if not isinstance(value,dict) or set(value) != set(MrProviderReuse.__dataclass_fields__):
        raise ValueError('Current checkpoint provider fields differ')
    return MrProviderReuse(**value)


def _write(session, path, value):
    target = session.declare_file(path,'required_evidence')
    write_json_atomic(target,value,allow_nan=False)
    return target


def _checkpoint_state(state, points, request, records):
    if (not isinstance(state,dict) or type(state.get('schema_version')) is not int
            or state['schema_version'] != 2 or state.get('role') != 'mr_condition_grid_checkpoint'
            or state.get('origin') != request.origin or state.get('input_identities') != records
            or not isinstance(state.get('conditions'),list) or len(state['conditions']) != len(points)):
        raise ValueError('Only a matching authenticated current condition checkpoint can resume execution')
    for index,(point,row) in enumerate(zip(points,state['conditions'],strict=True),1):
        if (row.get('ordinal') != index or row.get('K') != point.K or row.get('accelerator_y') != point.accelerator_y
                or type(row.get('attempt_count')) is not int or row['attempt_count'] < 0
                or row.get('terminal_state') not in ('pending','success','warning','failed')):
            raise ValueError('Condition checkpoint order, identity or state differs')
    if not isinstance(state.get('provider_cache'),dict):
        raise ValueError('Condition checkpoint provider cache differs')
    return deepcopy(state)


def evaluate_condition_grid(session, request: MrConditionGridRequest, *, artifact_store,
                            condition_owner: Callable, admission: MrConditionAdmissions) -> dict:
    """Evaluate the finite authored order; a failure never dispatches a successor.

    Call only within the selected existing native Store scope. Checkpoint and
    reuse callbacks own exact Store membership, terminal/stopped evidence and
    file commitments. No historical checkpoint acquires execution authority here.
    """
    if not isinstance(request,MrConditionGridRequest) or not isinstance(admission,MrConditionAdmissions):
        raise TypeError('MR grid requires its named request and explicit admissions')
    scope = current_managed_native_store()
    if scope is None or scope['store'] is not artifact_store:
        raise ValueError('MR condition grid requires the already selected same Store owner')
    records = _sources(request,condition_owner,admission)
    checkpoint = session.result_dir/'condition_grid_checkpoint.json'
    with ExitStack() as held:
        verify = held.enter_context(guarded_input_records(records.values()))
        _,points = load_condition_grid(Path(records['author']['path']))
        condition_attempt_id(request.origin,index=0,count=len(points),attempt=1)
        reuse = held.enter_context(admission.hold_initial_reuse(request,points))
        if not isinstance(reuse,MrGridReuse):
            raise TypeError('Initial MR reuse requires a typed admitted result')
        keys = {condition_key(point) for point in points}
        if any(key not in keys or not isinstance(value,MrConditionReuse) for key,value in reuse.conditions.items()):
            raise ValueError('Condition reuse contains an unrequested pair or unadmitted value')
        cache = {}
        for entry in reuse.providers:
            if not isinstance(entry,MrProviderReuse) or entry.K not in {point.K for point in points}:
                raise ValueError('Provider reuse contains an unrequested K or unadmitted value')
            key=provider_key(MrConditionPoint(entry.K,0.))
            if key in cache:
                raise ValueError('Provider reuse repeats a K')
            cache[key]=_provider_value(entry)
        if request.prior_checkpoint_record is not None:
            if (not isinstance(request.prior_checkpoint_record,Mapping)
                    or set(request.prior_checkpoint_record) != {'manifest','checkpoint'}
                    or any(not isinstance(value,Mapping) for value in request.prior_checkpoint_record.values())):
                raise ValueError('Current checkpoint requires explicit manifest and checkpoint FileRecords')
            prior = held.enter_context(admission.hold_checkpoint(request.prior_checkpoint_record,request,records))
            state = _checkpoint_state(prior,points,request,records)
            if cache and cache != state['provider_cache']:
                raise ValueError('Explicit provider reuse differs from the admitted checkpoint')
        else:
            state = dict(schema_version=2,role='mr_condition_grid_checkpoint',status='checkpoint',origin=request.origin,
                input_identities=records,provider_cache=cache,runtime_checkpoint=None,
                conditions=[dict(ordinal=index,K=point.K,accelerator_y=point.accelerator_y,attempt_count=0,
                    terminal_state='pending',run_manifest=None,workflow_outcome=None,
                    qualified_workpoint_run_path=None) for index,point in enumerate(points,1)])
        # Declare every current authored source, never an old external support tree.
        frozen = {}
        for index,(name,record) in enumerate(records.items()):
            target=session.declare_file(session.input_dir/f'grid_source_{index:03d}_{Path(record["path"]).name}',
                                        'required_evidence')
            frozen[name]=freeze_file(Path(record['path']),target,retention_role='required_evidence')
            session.add_input('condition_grid:'+name,frozen[name])
        if request.prior_checkpoint_record is not None:
            state['prior_checkpoint']=deepcopy(dict(request.prior_checkpoint_record))
            for name,record in request.prior_checkpoint_record.items():
                session.add_input('condition_grid_prior_'+name,dict(record))
        _write(session,checkpoint,state)
        packets=[]
        for index,(point,row) in enumerate(zip(points,state['conditions'],strict=True)):
            key=provider_key(point)
            with ExitStack() as current:
                if row['terminal_state'] in ('success','warning'):
                    run_id=condition_attempt_id(request.origin,index=index,count=len(points),attempt=row['attempt_count'])
                    terminal=current.enter_context(admission.hold_condition(point,row['run_manifest'],run_id))
                    if (not isinstance(terminal,MrConditionTerminal)
                            or terminal.run_id != run_id or terminal.manifest != row['run_manifest']
                            or terminal_state(terminal.status,terminal.workflow_outcome) != row['terminal_state']
                            or terminal.workflow_outcome != row['workflow_outcome'] or terminal.provider is None
                            or _provider_value(terminal.provider) != state['provider_cache'].get(key)):
                        raise ValueError('Completed condition differs from its admitted terminal evidence')
                else:
                    resume=None
                    if row['attempt_count'] and not row['qualified_workpoint_run_path']:
                        resume=current.enter_context(admission.hold_resume(point,row))
                        if resume is not None and not isinstance(resume,MrConditionResume):
                            raise TypeError('MR resume requires typed complete lineage evidence')
                    if row['terminal_state']=='failed' and not row['qualified_workpoint_run_path']:
                        raise ValueError('Condition grid remains stopped at its failed condition')
                    provider=None
                    if key in state['provider_cache']:
                        provider=current.enter_context(admission.hold_provider(point,_provider_read(state['provider_cache'][key])))
                        if not isinstance(provider,MrProviderReuse) or provider.K != point.K:
                            raise ValueError('Admitted provider belongs to a different K')
                    state['status']='checkpoint'
                    state.pop('failure',None)
                    row['attempt_count']+=1
                    run_id=condition_attempt_id(request.origin,index=index,count=len(points),attempt=row['attempt_count'])
                    row['run_manifest']=None;row['workflow_outcome']=None
                    condition_input=_write(session,session.input_dir/f'condition_{index+1:03d}.json',
                        dict(schema_version=1,role='mr_condition_input',K=point.K,accelerator_y=point.accelerator_y))
                    invocation=MrConditionInvocation(point,run_id,condition_input,Path(records['context']['path']),
                        Path(frozen['composition_plan']['path']),
                        None if 'local_scope' not in frozen else Path(frozen['local_scope']['path']),
                        provider,reuse.conditions.get(condition_key(point)),resume,state['runtime_checkpoint'],
                        row['qualified_workpoint_run_path'])
                    _write(session,checkpoint,state)
                    verify()
                    try:
                        result=condition_owner(invocation,context=session.context,artifact_store=artifact_store)
                        if not isinstance(result,Mapping) or not isinstance(result.get('manifest'),Mapping):
                            raise ValueError('Condition owner did not return its explicit Store manifest receipt')
                        _write(session,session.result_dir/f'condition_{index+1:03d}_attempt_{row["attempt_count"]:03d}.json',result)
                        row['run_manifest']=dict(result['manifest'])
                        terminal=current.enter_context(admission.hold_condition(point,result['manifest'],run_id))
                        if not isinstance(terminal,MrConditionTerminal) or terminal.run_id != run_id or terminal.manifest != result['manifest']:
                            raise ValueError('Condition receipt differs from its admitted terminal evidence')
                        row['terminal_state']=terminal_state(terminal.status,terminal.workflow_outcome)
                        row['workflow_outcome']=terminal.workflow_outcome
                        row['qualified_workpoint_run_path']=terminal.qualified_workpoint_run_path
                        if row['terminal_state'] in ('success','warning'):
                            value=_provider_value(terminal.provider)
                            if terminal.provider.K != point.K or (key in state['provider_cache'] and state['provider_cache'][key] != value):
                                raise ValueError('Condition returned a different K-specific provider')
                            state['provider_cache'][key]=value
                            state['runtime_checkpoint']=value['runtime_checkpoint']
                        _write(session,checkpoint,state)
                    except BaseException as error:
                        state['status']='interrupted' if isinstance(error,KeyboardInterrupt) else 'failed'
                        row['terminal_state']='pending' if isinstance(error,KeyboardInterrupt) else 'failed'
                        state['failure']=dict(type=type(error).__name__,reason=str(error))
                        _write(session,checkpoint,state)
                        raise
                    if row['terminal_state'] not in ('success','warning'):
                        state['status']='checkpoint' if row['terminal_state']=='pending' else 'failed'
                        _write(session,checkpoint,state)
                        return dict(status=state['status'],checkpoint=file_record(checkpoint,'required_evidence'),
                                    completed_conditions=index)
                if terminal.comparison_packet is None:
                    raise ValueError('Successful condition lacks its admitted cold comparison facts')
                packet=deepcopy(dict(terminal.comparison_packet))
                packet['row'].update(ordinal=index+1,K=point.K,accelerator_y_mm=point.accelerator_y,
                    workflow_outcome=terminal.workflow_outcome,condition_run_manifest=terminal.manifest['path'])
                packets.append(packet)
                verify()
        rows=[{**packet['row'],'baseline':project_detector_comparison(packet['baseline']),
               'focused':project_detector_comparison(packet['focused'])} for packet in packets]
        identities=[packet['focused']['peak_contract_identity'] if packet['focused'] is not None else None for packet in packets]
        comparison=compare_condition_grid(rows,identities)
        comparison_path=_write(session,session.result_dir/'condition_grid_comparison.json',comparison)
        state['status']='success'
        _write(session,checkpoint,state)
        verify()
        return dict(status='success',checkpoint=file_record(checkpoint,'required_evidence'),
                    comparison=file_record(comparison_path,'required_evidence'),completed_conditions=len(points))


def _run_condition(invocation, *, context, artifact_store, session):
    from msplatform.applications.mr_condition_execution import run_condition

    options = {}
    provider = invocation.provider_reuse
    if provider is not None:
        options['provider_reuse_path'] = _write(
            session, session.input_dir / f'{invocation.run_id}_provider.json',
            dict(role='mr_condition_provider_reference', K=provider.K,
                 manifest=dict(provider.manifest), runtime_receipt=dict(provider.runtime_receipt),
                 release_slow_energy_per_charge_v=provider.release_slow_energy_per_charge_v,
                 required_source_y_offset_mm=provider.required_source_y_offset_mm),
        )
        session.add_input(invocation.run_id + ':provider', file_record(options['provider_reuse_path'], 'required_evidence'))
    reuse = invocation.condition_reuse
    if reuse is not None:
        options['stripe_reuse_run_manifest'] = reuse.stripe_run_manifest['path']
        options['continuation_reuse_run_manifest'] = reuse.continuation_run_manifest['path']
        if reuse.evaluation_run_manifest is not None:
            options['assessment_reuse_run_manifest'] = reuse.evaluation_run_manifest['path']
    if invocation.runtime_checkpoint is not None:
        options['accelerator_runtime_checkpoint'] = invocation.runtime_checkpoint['path']
    if invocation.qualified_workpoint_run_path is not None:
        options['qualified_workpoint_run_path'] = invocation.qualified_workpoint_run_path
    resume = invocation.resume
    if resume is not None:
        options.update(workpoint_resume_initial_manifest=resume.initial_workpoint_manifest['path'],
                       workpoint_resume_parent_checkpoint=resume.parent_checkpoint['path'],
                       workpoint_resume_successful_child_manifest=resume.successful_child_manifest['path'],
                       stripe_reuse_run_manifest=resume.stripe_run_manifest['path'],
                       continuation_reuse_run_manifest=resume.continuation_run_manifest['path'])
    return run_condition(context, artifact_store=artifact_store, run_id=invocation.run_id,
                         condition_path=invocation.condition_input_path, context_path=invocation.context_path,
                         composition_plan_path=invocation.composition_plan_path,
                         local_scope_path=invocation.local_scope_path, **options)


def _grid_publication(session, *, request, artifact_store, admission):
    try:
        grid = evaluate_condition_grid(session, request, artifact_store=artifact_store,
                                       condition_owner=partial(_run_condition, session=session), admission=admission)
    except (Exception, KeyboardInterrupt) as error:
        grid = dict(status='interrupted' if isinstance(error, KeyboardInterrupt) else 'failed',
                    reason=str(error), failure_type=type(error).__name__)
        checkpoint = session.result_dir / 'condition_grid_checkpoint.json'
        if checkpoint.is_file():
            grid['checkpoint'] = file_record(checkpoint, 'required_evidence')
    status = 'interrupted' if grid['status'] == 'checkpoint' else grid['status']
    summary = dict(grid, schema_version=1, role='mr_condition_grid_summary', run_id=session.run_id,
                   status=status, scientific_status=grid['status'], writers_stopped=True)
    write_json_atomic(session.artifact_run_dir / 'summary.json', summary)
    return stage_result(session, summary, status)


def run_condition_grid(request: MrConditionGridRequest, *, context, artifact_store, run_id: str,
                       committed_new_bytes: int | None = None):
    """Publish the ordered MR conditions through the same Store as their native child runs."""
    from msplatform.applications.mr_condition_resume import hold_resume
    from msplatform.applications.mr_condition_sources import hold_checkpoint, hold_provider
    from msplatform.applications.mr_condition_terminal import hold_condition, hold_initial_reuse

    if not isinstance(request, MrConditionGridRequest):
        raise TypeError('MR grid requires its named request')
    stage, policy = read_stage_policy(context, 'mr_condition_grid')
    minimum = stage['limits']['transient_run_directory_bytes']
    budget = minimum if committed_new_bytes is None else committed_new_bytes
    if type(budget) is not int or budget < minimum:
        raise ValueError('MR grid reservation must meet its declared execution policy')
    if current_managed_native_store() is not None:
        raise ValueError('MR grid owns one parent reservation and cannot open a nested outer Run')
    admission = MrConditionAdmissions(*(partial(guard, artifact_store) for guard in
        (hold_initial_reuse, hold_checkpoint, hold_provider, hold_condition, hold_resume)))
    author = file_record(Path(request.input_path).resolve(strict=True), 'required_evidence')
    with guarded_input_records((author,)), standalone_native_store(
            artifact_store, task_key='mr-condition-grid:' + run_id, budget=budget) as scope:
        result = run_managed_stage(context, artifact_store=artifact_store, run_id=run_id,
            descriptor=dict(project='multi_reflection_tof', mode='mr_condition_grid', software=['Python 3.11', 'SIMION 2020']),
            payload=dict(store_managed=True), committed_new_bytes=budget, commitment_inputs=[policy, author],
            retention=stage['artifact_retention'], expected_operation_ids=(), operation_dependencies={},
            action=partial(_grid_publication, request=request, artifact_store=artifact_store, admission=admission),
            action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
            completion_api=no_particle_batch_completion_api)
        scope['reported_status'] = result['status']
    return dict(result, store_run_id=scope['parent_run_id'],
                store_run_path=str(scope['published_path']) if scope['published_path'] is not None else None)
