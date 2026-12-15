"""Claim, reuse and publish one paired-static SIMION field using the common Store."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import shutil

from msplatform.adapters.simion.pa_identity import canonical_pa_family_cache_key
from msplatform.adapters.simion.paired_static_identity import paired_static_pa_identity
from msplatform.applications import paired_static_worker
from msplatform.adapters.simion.paired_static_sample_facts import validate_native_facts
from msplatform.adapters.simion.paired_static_projection import render_simion_sample_task
from msplatform.analysis.paired_static_samples import validate_samples
from msplatform.execution.native_artifact_controls import current_native_artifact_scope, protect_native_controls
from msplatform.execution.owner import current_managed_native_store
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.run_paths import project_run_path
from msplatform.io.file_identity import file_sha256
from msplatform.io import paired_field_samples
from msplatform.io.manifest_records import file_record, record_path, verify_record
from msplatform.results.paired_static_cache import valid_cache_evidence

def run_paired_static_simion(session, *, operation_id: str, plan_record: dict, gem_record: dict,
                             points_record: dict, resources: dict, limits: dict) -> dict:
    """Run/reuse the original OA PA and sample one exact shared-point inventory."""
    scope, controls = current_managed_native_store(), current_native_artifact_scope()
    if scope is None or controls is None or scope['store'] is not controls['store']:
        raise ValueError('paired static SIMION requires its protected Store parent')
    if operation_id not in session.expected_operation_ids or not operation_id.replace('_','').isalnum():
        raise ValueError('paired static operation must be declared')
    if set(resources) != {'builder','exporter','sampler'}:
        raise ValueError('paired static builder/exporter/sampler are required')
    for name, record in (('plan',plan_record),('gem',gem_record),('points',points_record)):
        verify_record('paired static '+name, record)
    plan = json.loads(Path(plan_record['path']).read_text(encoding='utf-8-sig'))
    if plan.get('role') != 'oatof_paired_accelerator_static_field_plan':
        raise ValueError('paired static plan identity differs')
    bound_gem = plan.get('native_geometry_compilation', {}).get('gem_record')
    if (not isinstance(bound_gem, dict)
            or record_path(bound_gem, base_dir=Path(plan_record['path']).parent) != Path(gem_record['path']).resolve()
            or bound_gem.get('bytes') != gem_record.get('bytes')
            or str(bound_gem.get('sha256', '')).upper() != str(gem_record.get('sha256', '')).upper()):
        raise ValueError('paired static GEM differs from the prepared plan')
    if Path(plan['sample_points']['path']).resolve() != Path(points_record['path']).resolve():
        raise ValueError('paired static points differ from prepared plan')
    resources = {name:Path(value) for name,value in resources.items()}
    simion = file_record(session.context.tools['simion'],'required_evidence')
    science = paired_static_pa_identity(plan, gem_sha256=gem_record['sha256'], simion_bytes=simion['bytes'],
        simion_sha256=simion['sha256'], builder_sha256={
            'build_dirichlet_patch_operating_pa.lua':file_sha256(resources['builder']),
            'export_detached_standalone_pa.lua':file_sha256(resources['exporter'])})
    key = canonical_pa_family_cache_key(science)
    store, lifetime = scope['store'], scope['lifetime']; store_key = 'paired-oa-static-v2:'+key
    candidate = lifetime.enter_context(store.claim_or_produce(store_key)); token = None
    if candidate:
        asset_id, asset_dir = candidate
        token, protected = lifetime.enter_context(store.claim_token(asset_id))
        if protected != asset_dir: raise ValueError('paired static cache claim differs')
        try:
            metadata = json.loads((asset_dir/'identity.json').read_text(encoding='utf8'))
            proof = json.loads((asset_dir/'sample.process.json').read_text(encoding='utf8'))
            hit = (metadata == {'cache_key':key,'identity':science} and (asset_dir/'paired_static_on.pa').is_file()
                   and proof.get('observation',{}).get('exit_code') == 0
                   and 'PAIRED_FIELD_EXPORT=PASS' in (asset_dir/'sample.stdout.log').read_text(encoding='utf8')
                   and valid_cache_evidence(asset_dir, validate_native_facts=validate_native_facts, allow_legacy=False))
        except (OSError, ValueError): hit = False
    else: hit = False
    if candidate is not None and not hit:
        raise ValueError('Sealed PA identity or verification evidence differs')
    disposition = 'hit' if hit else 'miss'
    logs = session.log_dir/operation_id; scratch = logs/'native'; scratch.mkdir(parents=True,exist_ok=True)
    cached = None
    if hit:
        cached = file_record(asset_dir/'paired_static_on.pa','solver_native_binary')
        shutil.copyfile(cached['path'], scratch/'paired_static_on.pa')
        cached = dict(cached, path=str(scratch/'paired_static_on.pa'))
        verify_record('private paired static PA', cached)
        session.declare_file(cached['path'],'solver_native_binary')
    def project(record):
        return dict(record,path=project_run_path(record['path'],str(session.artifact_run_dir),str(session.run_dir)))
    native_resources = {name:project_run_path(str(path),str(session.artifact_run_dir),str(session.run_dir)) for name,path in resources.items()}
    samples = session.declare_file(session.result_dir/'simion_field_samples.parquet','required_evidence')
    facts = session.declare_file(logs/'simion_field_native_facts.txt','required_evidence')
    receipt = session.declare_file(session.result_dir/(operation_id+'.json'),'required_evidence')
    request_path = session.declare_file(session.input_dir/(operation_id+'.json'),'required_evidence')
    context = {name:str(getattr(session.context,name)) for name in ('workspace','python_executable','powershell_executable','host_state_path','policy_path','execution_root')}
    context['tools']={name:str(path) for name,path in session.context.tools.items()}
    sources = [plan_record,gem_record,points_record,simion,*[file_record(path,'required_evidence') for path in resources.values()]]
    sources.extend(file_record(Path(module_path).resolve(strict=True), 'required_evidence') for module_path in
        (paired_static_worker.__file__, render_simion_sample_task.__code__.co_filename,
         validate_native_facts.__code__.co_filename, validate_samples.__code__.co_filename, paired_field_samples.__file__))
    if cached:
        sources.append(file_record(session.canonical_path(cached['path']),'solver_native_binary'))
    parameters = dict(plan=copy.deepcopy(plan), gem_record=project(gem_record), points_record=project(points_record),
        cached_pa=cached, resources=native_resources, disposition=disposition, run_directory=str(session.artifact_run_dir),
        log_directory=str(logs), execution_directory=str(scratch), receipt_path=str(receipt),
        samples_path=project_run_path(str(samples),str(session.artifact_run_dir),str(session.run_dir)),
        facts_path=project_run_path(str(facts),str(session.artifact_run_dir),str(session.run_dir)), limits=limits)
    write_json_atomic(request_path,dict(schema_version=1,context=context,parameters=parameters,inputs=sources))
    request_record=file_record(request_path,'required_evidence');session.add_input(operation_id+'_request',request_record)
    try:
        with protect_native_controls(store,run_id=controls['run_id'],
                claim_ids=(*controls['claim_ids'],*([token] if token else [])),
                reservation_ids=controls['reservation_ids'],work_directory=controls['work_directory']):
            session.run_process(operation_id,executable=session.context.python_executable,
                arguments=['-I','-B','-m',paired_static_worker.__name__,str(request_path)],role='SIMION',stage='pa_refine',
                limits=limits,immutable_input_records=[request_record,*sources])
        report=json.loads(receipt.read_text(encoding='utf8'))
        if report.get('status')!='success' or report.get('request')!=request_record:
            raise ValueError('paired static worker receipt differs')
        scope['account'](session._store_stage_directory)
        if not hit:
            work=store.new_work()
            try:
                shutil.copyfile(scratch/'paired_static_on.pa',work/'paired_static_on.pa')
                scope['account'](work)
                for name in ('sample.process.json','sample.stdout.log'):
                    shutil.copyfile(scratch/name,work/name)
                    scope['account'](work)
                points = paired_field_samples.read_planned_field_points(plan, Path(points_record['path']))
                paired_field_samples.write_paired_field_points(work/'verification_points.parquet', points,
                    coordinate_frame=plan['coordinate_frame'])
                for origin, name in ((Path(samples),'verification_samples.parquet'),(Path(facts),'verification_facts.txt'),
                                     (scratch/'sample.lua','verification_task.lua')):
                    shutil.copyfile(origin,work/name)
                    scope['account'](work)
                proof = dict(schema_version=2, role='paired_static_pa_sample_verification', coordinate_frame=plan['coordinate_frame'],
                    pa_sha256=file_sha256(work/'paired_static_on.pa'),
                    points_sha256=file_sha256(work/'verification_points.parquet'),
                    samples_sha256=file_sha256(work/'verification_samples.parquet'),
                    facts_sha256=file_sha256(work/'verification_facts.txt'),
                    task_sha256=file_sha256(work/'verification_task.lua'),
                    sampler_sha256=file_sha256(resources['sampler']), point_count=plan['sample_points']['count'])
                (work/'verification.json').write_text(json.dumps(proof,sort_keys=True)+'\n',encoding='utf8')
                (work/'identity.json').write_text(json.dumps({'cache_key':key,'identity':science},sort_keys=True)+'\n',encoding='utf8')
                if not valid_cache_evidence(work, validate_native_facts=validate_native_facts, allow_legacy=False):
                    raise ValueError('paired static cache proof does not close')
                scope['account'](work)
                asset_id,asset_dir=lifetime.enter_context(store.put_asset_claimed('paired_oa_static_pa',store_key,work))
            except BaseException:
                if work.exists(): store.discard_work(work)
                raise
        verification_path = asset_dir / 'verification.json'
        verification_record = file_record(verification_path, 'required_evidence')
        verification = json.loads(verification_path.read_text(encoding='utf-8'))
        verify_record('paired static cache verification', verification_record)
        field_path = (asset_dir / 'paired_static_on.pa').resolve(strict=True)
        field_record = dict(path=str(field_path), exists=True, bytes=field_path.stat().st_size,
                            sha256=verification['pa_sha256'], retention_role='solver_native_binary')
        report.update(cache_key=key,cache_disposition=disposition,asset_id=asset_id,
                      field_record=field_record,cache_verification_record=verification_record,
                      sample_record=file_record(samples,'required_evidence'),facts_record=file_record(facts,'required_evidence'))
        write_json_atomic(receipt,report)
        return report
    finally:
        for path in session.canonical_path(logs).rglob('*'):
            if path.is_file():
                session.declare_file(path,'solver_native_binary' if '.pa' in path.name.lower() else 'required_evidence')
