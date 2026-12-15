"""Admit and publish an independent original two-zone OA response-bank controller."""
from __future__ import annotations

from functools import partial
from importlib.resources import files
import json
from pathlib import Path

import copy
import shutil
from contextlib import contextmanager
from msplatform.adapters.simion import oa_focus_identity,oa_focus_runtime
from msplatform.applications import oa_focus_controller_worker as native_worker
from msplatform.adapters.simion.oa_focus_identity import expected_files,identity
from msplatform.applications.oa_focus_controller_worker import _read_focus_manifest,_write_focus_manifest
from msplatform.execution.native_artifact_controls import current_native_artifact_scope,protect_native_controls
from msplatform.execution.owner import current_managed_native_store
from msplatform.io.file_identity import canonical_json_sha256,file_sha256,guarded_file_identity
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.io.manifest_records import freeze_file
from contextlib import ExitStack
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.manifest_records import file_record
from msplatform.io.strict_json import load_json_object
from msplatform.inputs.oa_focus import current_focus_runtime_records, hold_focus_source

_RESOURCES = {'builder':'build_component_focus_pa.lua', 'exporter':'export_standalone_pa.lua',
              'verifier':'verify_component_focus_pa.lua'}


def _write_json(session, path: Path, value: dict) -> Path:
    target = session.declare_file(path, 'required_evidence')
    target.write_text(json.dumps(value, indent=2, allow_nan=False)+'\n', encoding='utf8')
    return target


@contextmanager
def hold_focus_runtime_checkpoint(store, path, *, cache_key, generation_sha256, electrode_count,
                                  defer_member_verification=False, claim_id_sink=None):
    """Claim the original producer and hold its checkpoint plus every native member.

    Deferred callers retain the producer claim, but must hash every returned
    member under write exclusion before native use.
    """
    from msplatform.execution.native_source_guard import guard_ready_store_evidence
    from msplatform.inputs.oa_focus import current_focus_runtime_records
    from msplatform.io.manifest_records import record_path
    from msplatform.io.strict_json import load_json_object

    path = Path(path)
    supplied = file_record(path, 'required_evidence')
    checkpoint = load_json_object(path)
    if type(checkpoint.get('schema_version')) is not int or checkpoint['schema_version'] != 2:
        raise ValueError('current Focus runtime requires a version-2 checkpoint with member SHA-256')
    directory = checkpoint.get('directory')
    if not isinstance(directory, str) or Path(directory).parts[-2:] != ('inputs', 'focus_runtime'):
        raise ValueError('Focus runtime checkpoint lacks its original producer directory')
    origin_run = Path(directory).parent.parent
    if not origin_run.is_absolute() or not origin_run.is_relative_to(store.root / 'assets/native_stage'):
        raise ValueError('current Focus runtime requires its original same-Store producer')
    members = current_focus_runtime_records(checkpoint, owner_run=origin_run,
        cache_key=cache_key, generation_sha256=generation_sha256, electrode_count=electrode_count)
    origin = origin_run / 'results/accelerator_runtime_checkpoint.json'
    member_keys = tuple(f'focus_runtime_pa{index}' for index in range(len(members)))
    producer_record = file_record(origin_run / 'run_manifest.json', 'required_evidence')
    custody = {'deferred_inputs': member_keys} if defer_member_verification else {}
    if claim_id_sink is not None:
        custody['claim_id_sink'] = claim_id_sink
    with guard_ready_store_evidence(store, producer_record, **custody) as (manifest, hold):
        if (manifest.get('project'), manifest.get('mode')) != ('orthogonal_accelerator', 'component_focus_pa_build'):
            raise ValueError('Focus runtime checkpoint has another producer')
        outputs = [record for record in manifest['outputs'] if record_path(record) == origin]
        if (len(outputs) != 1 or outputs[0].get('retention_role') != 'required_evidence'
                or any(outputs[0].get(key) != supplied[key] for key in ('bytes', 'sha256'))):
            raise ValueError('Focus runtime checkpoint differs from its sealed producer output')
        hold(outputs, outputs_only=True)
        if load_json_object(origin) != checkpoint:
            raise ValueError('Focus runtime forwarded checkpoint differs from its original')
        recorded = [manifest['inputs'].get(key) for key in member_keys]
        for expected, actual in zip(members, recorded, strict=True):
            if (not isinstance(actual, dict) or record_path(actual) != record_path(expected)
                    or any(actual.get(key) != expected[key] for key in ('exists', 'bytes', 'sha256', 'retention_role'))):
                raise ValueError('Focus runtime member is not its original sealed producer input')
        if not defer_member_verification:
            hold(recorded)
        yield origin, tuple(recorded)

def _publish_runtime_projection(session, *, result: dict, plan: dict, plan_bytes: bytes,
                      resources: dict, reused_runtime: dict | None = None) -> list[Path]:
    """Expose the original small PA/run-time contract over Store evidence."""
    if 'legacy_cache_key' not in result or 'generation_sha256' not in result:
        raise ValueError('focus runtime projection requires a Store response-bank manifest')
    if reused_runtime is None:
        with materialize_focus_runtime(session, asset_id=result['asset_id'], plan=plan,
                                       resources=resources) as runtime:
            controller = session.canonical_path(Path(runtime['controller']['path']))
            snapshot = dict(
                schema_version=2, role='orthogonal_accelerator_shared_runtime_checkpoint', status='prepared',
                cache_key=result['legacy_cache_key'], generation_sha256=result['generation_sha256'],
                directory=str(controller.parent), members=[dict(name=Path(record['path']).name,
                    bytes=record['bytes'], sha256=record['sha256']) for record in runtime['members']],
                controller_refine='solutions={0}', response_refine_performed=False,
                published_native_members_opened=False)
            records = current_focus_runtime_records(snapshot, owner_run=session.artifact_run_dir,
                cache_key=result['legacy_cache_key'], generation_sha256=result['generation_sha256'],
                electrode_count=plan['electrode_count'])
            if controller != Path(records[0]['path']):
                raise ValueError('Focus runtime controller is not its exact first prepared member')
            checkpoint = _write_json(session, session.result_dir/'accelerator_runtime_checkpoint.json', snapshot)
    else:
        scope = current_managed_native_store()
        if scope is None or scope['store'].root != session.artifact_root:
            raise ValueError('Focus runtime reuse requires its selected Store')
        if (reused_runtime['cache_key'], reused_runtime['generation_sha256']) != (
                result['legacy_cache_key'], result['generation_sha256']):
            raise ValueError('Focus runtime checkpoint differs from the selected Store field')
        original = reused_runtime['path']
        controller = Path(reused_runtime['members'][0]['path'])
        checkpoint = session.declare_file(session.result_dir/'accelerator_runtime_checkpoint.json', 'required_evidence')
        freeze_file(original, checkpoint, retention_role='required_evidence')
        from msplatform.execution.native_source_guard import store_manifest_asset
        scope['required_source_assets'].add(store_manifest_asset(scope['store'], original.parent.parent / 'run_manifest.json'))
    plan_output = session.declare_file(session.result_dir/'component_focus_pa_plan.json', 'required_evidence')
    plan_output.write_bytes(plan_bytes)
    store_manifest = file_record(Path(result['asset_directory'])/'focus_manifest.json', 'required_evidence')
    pa_result = _write_json(session, session.result_dir/'component_focus_pa_result.json', dict(
        schema_version=1, role='orthogonal_accelerator_component_focus_pa_result', status='published',
        action_required='complete', disposition=result['cache_disposition'], cache_key=result['legacy_cache_key'],
        generation_sha256=result['generation_sha256'], generation_directory=result['asset_directory'],
        store_asset_id=result['asset_id'], store_root=str(session.artifact_root),
        store_response_bank_manifest=store_manifest, runtime_checkpoint_path=str(session.canonical_path(checkpoint)),
        runtime_controller_path=str(controller)))
    return [plan_output, pa_result, checkpoint]


def _focus_action(session, *, plan, plan_bytes, campaign_bytes, contract_bytes, limits,
                  materialize_private_runtime=False, reused_runtime=None):
    runtime_source=file_record(Path(oa_focus_runtime.__file__).resolve(),'required_evidence')
    runtime_target=session.declare_file(session.input_dir/'native_code'/Path(runtime_source['path']).name,'required_evidence')
    runtime_target.parent.mkdir(parents=True, exist_ok=True)
    runtime_frozen=freeze_file(Path(runtime_source['path']),runtime_target,retention_role='required_evidence')
    if any(runtime_frozen[key]!=runtime_source[key] for key in ('bytes','sha256')):
        raise ValueError('focus runtime copy implementation changed while freezing')
    session.add_input('native_code_'+runtime_target.name,runtime_frozen)
    for name, data in (('campaign.json', campaign_bytes), ('component_contract.json', contract_bytes)):
        target = session.declare_file(session.input_dir/name, 'required_evidence')
        target.write_bytes(data)
        session.add_input(name.removesuffix('.json'), file_record(target, 'required_evidence'))
    plan_target = session.declare_file(session.input_dir/'focus_plan.json', 'required_evidence')
    plan_target.write_bytes(plan_bytes)
    session.add_input('focus_plan', file_record(plan_target, 'required_evidence'))
    resources = {}
    for role, name in _RESOURCES.items():
        source = native_resource_path(name)
        target = session.declare_file(session.input_dir/name, 'required_evidence')
        record = freeze_file(source, target, retention_role='required_evidence')
        record.pop('source_path', None)
        session.add_input('focus_'+role, record)
        resources[role] = target
    result = run_focus_controller(session, operation_id='focus_controller', plan=plan,
                                  resources=resources, limits=limits)
    output = _write_json(session, session.result_dir/'focus_controller_result.json', result)
    outputs = [output]
    summary = dict(role='oa_focus_controller_result', cache_disposition=result['cache_disposition'],
                   native_count=result['native_count'], qualification='controller_only_focus_flight_pending')
    if materialize_private_runtime:
        outputs.extend(_publish_runtime_projection(session, result=result, plan=plan, plan_bytes=plan_bytes,
                                         resources=resources, reused_runtime=reused_runtime))
        summary = dict(schema_version=1, role='orthogonal_accelerator_component_focus_pa', status='success',
            qualification='native_controller_plus_standalone_responses__focus_flight_pending',
            cache_key=result['legacy_cache_key'], generation_sha256=result['generation_sha256'],
            generation_directory=result['asset_directory'], store_asset_id=result['asset_id'], store_root=str(session.artifact_root),
            runtime_checkpoint_path=str(session.artifact_run_dir/'results/accelerator_runtime_checkpoint.json'),
            cache_policy='store_claimed_native_family__private_runtime_from_manifest_bound_standalone_responses')
    return dict(status='success', summary=summary, output_paths=outputs,
        required_output_paths=outputs, retention_preserve_paths=[], manifest_extra_fields={})


def build_focus_controller(request, *, context, artifact_store, run_id, committed_new_bytes=None):
    """Produce one response bank, optionally its private manifest-bound runtime."""
    from msplatform.applications.oa_focus_model import prepare_focus_plan
    if type(request.materialize_private_runtime) is not bool:
        raise ValueError('focus private runtime selection must be Boolean')
    if request.runtime_checkpoint is not None and not request.materialize_private_runtime:
        raise ValueError('a supplied runtime checkpoint requires private runtime materialization')
    stage,policy=read_stage_policy(context,'oa_focus_controller')
    maximum=stage['limits']['transient_run_directory_bytes']
    budget=maximum if committed_new_bytes is None else committed_new_bytes
    if type(budget) is not int or not 0<budget<=maximum:
        raise ValueError('focus controller requires a positive Store budget within enrolled policy')
    contract_path=Path(str(files('msplatform.components.orthogonal_accelerator').joinpath('component_contract.json'))).resolve(strict=True)
    contract_record=file_record(contract_path,'required_evidence')
    with ExitStack() as stack:
        path=hold_focus_source(stack,request.campaign)
        hold_focus_source(stack,contract_record)
        checkpoint=None if request.runtime_checkpoint is None else hold_focus_source(stack,request.runtime_checkpoint)
        campaign_bytes=path.read_bytes();contract_bytes=contract_path.read_bytes()
        campaign=json.loads(campaign_bytes.decode('utf-8-sig'))
        contract=json.loads(contract_bytes.decode('utf-8-sig'))
        profile=contract['geometry_profiles'][campaign['geometry_profile_id']]
        plan=prepare_focus_plan(campaign,campaign_path=path,geometry_profile=profile,
            mesh_mm_per_gu=list(request.mesh_mm_per_gu))
        plan_bytes=(json.dumps(plan,indent=2,allow_nan=False)+'\n').encode('utf8')
        reused_runtime = None
        if checkpoint is not None:
            selected = load_json_object(checkpoint)
            cache_key = selected.get('cache_key')
            generation = selected.get('generation_sha256')
            original, members = stack.enter_context(hold_focus_runtime_checkpoint(
                artifact_store, checkpoint, cache_key=cache_key, generation_sha256=generation,
                electrode_count=plan['electrode_count']))
            reused_runtime = dict(path=original, members=members, cache_key=cache_key, generation_sha256=generation)
        records=[request.campaign,contract_record,policy]
        for source in (native_worker.__file__,oa_focus_identity.__file__,oa_focus_runtime.__file__,
                       hold_focus_source.__code__.co_filename):
            record=file_record(Path(source).resolve(),'required_evidence')
            hold_focus_source(stack,record)
            records.append(record)
        if request.runtime_checkpoint is not None:records.append(request.runtime_checkpoint)
        result=run_managed_stage(context,descriptor=dict(project='orthogonal_accelerator',
            mode='component_focus_pa_build' if request.materialize_private_runtime else 'focus_controller',software=['SIMION 2020']),
            run_id=run_id,payload=dict(focus_controller_only=True,store_response_bank=True),
            committed_new_bytes=budget,commitment_inputs=records,retention=stage['artifact_retention'],
            expected_operation_ids=['focus_controller'],operation_dependencies={},
            action=partial(_focus_action,plan=plan,plan_bytes=plan_bytes,campaign_bytes=campaign_bytes,
                contract_bytes=contract_bytes,limits=stage['limits'],materialize_private_runtime=request.materialize_private_runtime,
                reused_runtime=reused_runtime),action_record=file_record(Path(__file__).resolve(),'required_evidence'),
            artifact_store=artifact_store,completion_api=no_particle_batch_completion_api,use_short_execution_path=True)
        manifest=result.get('manifest')
        return dict(result,run_directory=str(Path(manifest['path']).parent)) if manifest else result


def run_focus_controller(session, *, operation_id: str, plan: dict, resources: dict, limits: dict) -> dict:
    """Build or claim an exact closed-two-zone controller and response bundle."""
    scope, controls = current_managed_native_store(), current_native_artifact_scope()
    if scope is None or controls is None or controls['store'] is not scope['store']:
        raise ValueError('focus controller requires the protected Store parent')
    if operation_id not in session.expected_operation_ids or not operation_id.replace('_','').isalnum():
        raise ValueError('focus operation must be declared')
    if set(resources) != {'builder','exporter','verifier'}:
        raise ValueError('focus builder/exporter/verifier resources are required')
    plan = copy.deepcopy(plan)
    resources = {name:Path(value) for name,value in resources.items()}
    science = identity(plan, resources['builder'], session.context.tools['simion'])
    key = canonical_json_sha256(dict(schema_version=1, science=science,
        exporter_sha256=file_sha256(resources['exporter']), verifier_sha256=file_sha256(resources['verifier'])))
    store, lifetime = scope['store'], scope['lifetime']
    cache_key = 'simion-focus-controller-v1:' + key
    candidate = lifetime.enter_context(store.claim_or_produce(cache_key))
    token = None
    if candidate:
        asset_id, asset_dir = candidate
        token, path = lifetime.enter_context(store.claim_token(asset_id))
        if path != asset_dir:
            raise ValueError('focus cache claim path differs')
        try:
            metadata = json.loads((asset_dir/'focus_identity.json').read_text(encoding='utf8'))
            proof = json.loads((asset_dir/'focus_verify.process.json').read_text(encoding='utf8'))
            marker = (asset_dir/'focus_verify.stdout.log').read_text(encoding='utf8')
            hit = (metadata == {'cache_key':key, 'identity':science}
                   and all((asset_dir/name).is_file() for name in expected_files(plan))
                   and proof.get('observation', {}).get('exit_code') == 0
                   and 'ACCELERATOR_COMPONENT_FOCUS_PA_VERIFY=PASS' in marker)
        except (OSError, ValueError):
            hit = False
    else:
        hit = False
    if candidate is not None and not hit:
        raise ValueError('Sealed PA identity or verification evidence differs')
    disposition = 'hit' if hit else 'miss'
    logs = session.log_dir/operation_id
    scratch = logs/'native'
    request_path = session.declare_file(session.input_dir/(operation_id+'.json'), 'required_evidence')
    receipt = session.declare_file(session.result_dir/(operation_id+'.json'), 'required_evidence')
    context = {name:str(getattr(session.context,name)) for name in ('workspace','python_executable','powershell_executable','host_state_path','policy_path','execution_root')}
    context['tools'] = {name:str(path) for name,path in session.context.tools.items()}
    sources = [file_record(path,'required_evidence') for path in resources.values()]
    sources.append(file_record(session.context.tools['simion'],'required_evidence'))
    for module in (native_worker,oa_focus_identity):
        source=file_record(Path(module.__file__).resolve(),'required_evidence')
        target=session.declare_file(session.input_dir/'native_code'/Path(source['path']).name,'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        frozen=freeze_file(Path(source['path']),target,retention_role='required_evidence')
        if any(frozen[key]!=source[key] for key in ('bytes','sha256')):
            raise ValueError('focus native implementation changed while freezing')
        session.add_input('native_code_'+target.name,frozen)
        sources.extend((source,frozen))
    if hit:
        sources.extend(file_record(asset_dir/name,'solver_native_binary') for name in expected_files(plan))
        sources.extend(file_record(asset_dir/name,'required_evidence') for name in
                       ('focus_identity.json','focus_verify.process.json','focus_verify.stdout.log'))
    from msplatform.execution.run_paths import project_run_path
    native_resources = {name:project_run_path(str(path), str(session.artifact_run_dir), str(session.run_dir))
                        for name,path in resources.items()}
    parameters = dict(plan=plan, resources=native_resources,
        identity=science, cache_key=key, disposition=disposition, run_directory=str(session.artifact_run_dir), log_directory=str(logs),
        execution_directory=str(scratch), receipt_path=str(receipt), limits=limits)
    write_json_atomic(request_path, dict(schema_version=1, context=context, parameters=parameters, inputs=sources))
    request_record = file_record(request_path,'required_evidence')
    session.add_input(operation_id+'_request', request_record)
    try:
        with protect_native_controls(store, run_id=controls['run_id'],
                claim_ids=(*controls['claim_ids'], *([token] if token else [])),
                reservation_ids=controls['reservation_ids'], work_directory=controls['work_directory']):
            session.run_process(operation_id, executable=session.context.python_executable,
                arguments=['-I','-B','-m',native_worker.__name__,str(request_path)], role='SIMION', stage='pa_refine',
                limits=limits, immutable_input_records=[request_record,*sources])
        report = json.loads(receipt.read_text(encoding='utf8'))
        if report.get('request') != request_record or report.get('status') != 'success':
            raise ValueError('focus worker receipt differs')
        scope['account'](session._store_stage_directory)
        if not hit:
            work = store.new_work()
            try:
                for name in expected_files(plan):
                    shutil.copyfile(scratch/name, work/name)
                    scope['account'](work)
                for name in ('focus_verify.process.json','focus_verify.stdout.log'):
                    shutil.copyfile(scratch/name, work/name)
                (work/'focus_identity.json').write_text(json.dumps({'cache_key':key, 'identity':science},sort_keys=True)+'\n', encoding='utf8')
                _write_focus_manifest(work, key, plan)
                scope['account'](work)
                asset_id, asset_dir = lifetime.enter_context(store.put_asset_claimed('simion_focus_controller', cache_key, work))
            except BaseException:
                if work.exists(): store.discard_work(work)
                raise
        scope['produced'].append(asset_id)
        report.update(cache_key=key, cache_disposition=disposition, asset_id=asset_id, asset_directory=str(asset_dir))
        if (asset_dir/'focus_manifest.json').is_file():
            response_bank = _read_focus_manifest(asset_dir, key, plan)
            report.update(legacy_cache_key=response_bank['cache_key'],
                          generation_sha256=response_bank['generation_sha256'])
        write_json_atomic(receipt, report)
        return report
    finally:
        for path in session.canonical_path(logs).rglob('*'):
            if path.is_file():
                session.declare_file(path, 'solver_native_binary' if '.pa' in path.name.lower() and path.suffix.lower() != '.json' else 'required_evidence')

@contextmanager
def materialize_focus_runtime(session, *, asset_id: str, plan: dict, resources: dict):
    """Hold and privately copy a verified focus controller through its consumer.

    This is the original mirrored/surface-none identity, not a generic OA
    FieldBundle. The enclosing Store scope remains the only lifecycle owner.
    """
    scope,controls=current_managed_native_store(),current_native_artifact_scope()
    if scope is None or controls is None or scope['store'] is not controls['store']:
        raise ValueError('focus runtime requires its managed Store parent')
    if set(resources)!={'builder','exporter','verifier'}:
        raise ValueError('focus runtime requires the exact original resources')
    store=scope['store'];science=identity(plan,Path(resources['builder']),session.context.tools['simion'])
    key=canonical_json_sha256(dict(schema_version=1,science=science,
        exporter_sha256=file_sha256(resources['exporter']),verifier_sha256=file_sha256(resources['verifier'])))
    with ExitStack() as stack:
        verified=stack.enter_context(store.claim_key('simion-focus-controller-v1:'+key, strict=True))
        if verified is None or verified[0]!=asset_id:
            raise ValueError('focus runtime asset is not the verified scientific cache identity')
        token,asset=stack.enter_context(store.claim_token(asset_id))
        if asset!=verified[1]:
            raise ValueError('focus runtime Store claim differs')
        for name in ('focus_identity.json','focus_verify.process.json','focus_verify.stdout.log'):
            stack.enter_context(guarded_file_identity(asset/name))
        metadata=json.loads((asset/'focus_identity.json').read_text(encoding='utf8'))
        proof=json.loads((asset/'focus_verify.process.json').read_text(encoding='utf8'))
        marker=(asset/'focus_verify.stdout.log').read_text(encoding='utf-8-sig')
        if (metadata!={'cache_key':key,'identity':science} or proof.get('observation',{}).get('exit_code')!=0
                or 'ACCELERATOR_COMPONENT_FOCUS_PA_VERIFY=PASS' not in marker
                or any(not (asset/name).is_file() for name in expected_files(plan))):
            raise ValueError('focus runtime controller identity or verification differs')
        family=stack.enter_context(oa_focus_runtime.copy_focus_runtime(session,source_directory=asset,
            electrode_count=plan['electrode_count'],after_copy=lambda:scope['account'](session._store_stage_directory)))
        scope['required_source_assets'].add(asset_id)
        stack.enter_context(protect_native_controls(store,run_id=controls['run_id'],
            claim_ids=(*controls['claim_ids'],token),reservation_ids=controls['reservation_ids'],
            work_directory=controls['work_directory']))
        yield dict(asset_id=asset_id,cache_key=key,controller=family['controller'],members=family['members'],
                   field_identity='mirrored_surface_none_focus_controller')
