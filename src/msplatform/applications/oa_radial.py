"""Inspect and reanalyze explicitly recorded radial SIMION results."""

from __future__ import annotations
from msplatform.contracts.stage_wire import require_current_stage_wire

from msplatform.results.oa_radial_history import (
    PROJECT_ID,
)

from functools import partial

import copy
import hashlib
import json
import re
import sys
from pathlib import Path
from msplatform.execution.resources import resource_path
from typing import Any
from collections.abc import Mapping

PYTHON = Path(sys.executable).resolve()

from msplatform.contracts.artifact_naming import validate_run_id
from msplatform.contracts.machine_contracts import load_json, sha256
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.retention import verify_record
from msplatform.io.manifest_records import TERMINAL_JOURNAL_NAME
from msplatform.execution.retention import file_record
from msplatform.execution.recovery import WholeUnitReplayUnit, build_whole_unit_replay_plan
from msplatform.adapters.simion.native_completion import require_one_fly_completion
from msplatform.execution.process_observation import run_observed_process
from msplatform.execution.oa_source_closure import (
    ROLE as SOURCE_CLOSURE_ROLE, SCIENCE_RELATIVE_PATHS, freeze_oa_source_closure, frozen_source_path, verify_oa_source_closure,
)
from msplatform.applications.oa_geometry_publication import package_repository_view
from msplatform.applications import oa_radial_analysis as analysis
from msplatform.execution.retention import declare_science_files

MODE_FLAGS = {
    "actual": (0, 0, 0),
    "ideal_stage1": (0, 1, 0),
    "ideal_stage2": (0, 0, 1),
    "ideal_reflectron": (0, 1, 1),
    "ideal_all": (1, 1, 1),
}
EXTRA_SOURCE_IDS = (
    "src/msplatform/applications/oa_radial.py",
    "src/msplatform/execution/oa_source_closure.py",
    "src/msplatform/components/single_reflection_oa_tof/radial_design.py",
    "src/msplatform/results/oa_radial_history.py",
    "src/msplatform/applications/oa_radial_analysis.py",
    "src/msplatform/results/oa_radial_particles.py",
    "src/msplatform/compute/oa_design.py",
    "src/msplatform/contracts/schemas/simion_batch_continuation.schema.json",
    "src/msplatform/execution/recovery.py",
    "src/msplatform/execution/resource_profile.py",
    "src/msplatform/execution/simion_dispatch.py",
)

def _write_json(path: Path, document: Any) -> None:
    write_json_atomic(path, document)

from contextlib import contextmanager

@contextmanager
def _guard_radial_stage(manifest_record, artifact_store):
    """Use the existing ready/stopped Stage proof after holding its explicit identity."""
    from msplatform.io.manifest_records import validate_file_record,record_path
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.execution.native_source_guard import guard_ready_store_evidence,guard_stopped_store_evidence
    record=validate_file_record(manifest_record,'radial Stage manifest');path=record_path(record)
    with guarded_file_identity(path,expected_bytes=record['bytes'],expected_sha256=record['sha256']):
        status=load_json(path).get('status')
        if status not in {'success','failed','interrupted'}:raise ValueError('radial Stage is not terminal')
        guard=guard_ready_store_evidence if status=='success' else guard_stopped_store_evidence
        with guard(artifact_store,record) as source:
            if source[0].get('project')!=PROJECT_ID or source[0].get('mode')!='simion_radial_compaction':
                raise ValueError('radial Stage project or mode differs')
            yield source

def _bound_radial_member(manifest,hold,path):
    from msplatform.io.file_identity import guarded_file_identity
    path=Path(path).resolve(strict=True)
    rows=[row for row in [*manifest['outputs'],*manifest['inputs'].values()] if Path(row['path']).resolve()==path]
    # Multiple identical aliases are data, never different byte authorities.
    if not rows or any(any(row.get(key)!=rows[0].get(key) for key in ('bytes','sha256')) for row in rows):
        raise ValueError('radial unit member is unbound or ambiguous')
    return rows[0],guarded_file_identity(path,expected_bytes=rows[0]['bytes'],expected_sha256=rows[0]['sha256'])

class RadialIncompleteUnit(ValueError):
    """A stopped, authentic unit lacks complete recorded Fly evidence."""

@contextmanager
def guard_radial_whole_unit(manifest_record, *, artifact_store):
    """Hold a complete original Fly and optional ready analysis; never promote failed native ownership."""
    from contextlib import ExitStack
    with ExitStack() as held:
        current,current_hold=held.enter_context(_guard_radial_stage(manifest_record,artifact_store))
        current_root=Path(manifest_record['path']).resolve().parent
        native_reference=manifest_record
        analysis_result=None
        if 'radial_native_source' in current:
            if current.get('status')!='success':raise ValueError('radial reanalysis is not a ready observation')
            native_reference=current['radial_native_source']
            bound=current.get('inputs',{}).get('source_native_manifest')
            if bound is None or any(bound.get(key)!=native_reference.get(key) for key in ('path','bytes','sha256')):
                raise ValueError('radial analysis does not bind its original native Stage')
            analysis_record,lock=_bound_radial_member(current,current_hold,current_root/'results/radial_reused_result.json')
            held.enter_context(lock);analysis_result=load_json(Path(analysis_record['path']))
            if (analysis_result.get('analysis_scope')!='recorded_whole_unit_reanalysis'
                    or analysis_result.get('native_fly_count')!=0):
                raise ValueError('radial observation cannot claim a new native flight')
        native,native_hold=held.enter_context(_guard_radial_stage(native_reference,artifact_store))
        if 'radial_native_source' in native:raise ValueError('radial native source must be explicit, not a chain of observations')
        root=Path(native_reference['path']).resolve().parent
        execution=load_json(Path(native['inputs']['execution_request']['path']));require_current_stage_wire(execution,'request')
        payload=execution['payload'];case_id=payload['case_id'];mode=payload.get('mode','actual')
        count,quality=payload['particle_count'],payload['trajectory_quality']
        if not isinstance(case_id,str) or not re.fullmatch(r'[a-z][a-z0-9_]*',case_id) or mode not in MODE_FLAGS:
            raise ValueError('radial whole unit has an invalid scientific identity')
        receipt=root/'cases'/case_id/'results'/f'{mode}_native.json'
        if not any(Path(row['path']).resolve()==receipt for row in native['outputs']):
            if native['status'] in {'failed','interrupted'}:raise RadialIncompleteUnit('radial native unit is incomplete; replay the entire unit')
            raise ValueError('successful radial Stage lacks its original native unit')
        record,lock=_bound_radial_member(native,native_hold,receipt);held.enter_context(lock)
        unit=load_json(receipt)
        if (unit.get('schema_version')!=1 or unit.get('role')!='oatof_radial_compaction_native_unit'
                or unit.get('case_id')!=case_id or unit.get('mode')!=mode or unit.get('run_id')!=root.name
                or unit.get('particle_count')!=count or unit.get('trajectory_quality')!=quality
                or unit.get('reused_from_receipt') is not None):
            raise ValueError('radial native unit identity differs')
        if type(unit.get('native_returncode')) is not int or unit['native_returncode']!=0 or unit.get('native_splats')!=count:
            raise RadialIncompleteUnit('radial native unit is incomplete; replay the entire unit')
        paths=[receipt,*[Path(unit[name]) for name in ('stdout','stderr','ion')]];records=[record]
        for path in paths[1:]:
            member,lock=_bound_radial_member(native,native_hold,path);held.enter_context(lock);records.append(member)
        with paths[1].open(encoding='utf-8-sig') as stream:completion=require_one_fly_completion(stream)
        if completion.splats!=count:raise ValueError('radial native completion does not cover its original cohort')
        process_path=root/'cases'/case_id/'results'/f'{mode}_process_result.json'
        process_record,lock=_bound_radial_member(native,native_hold,process_path);held.enter_context(lock)
        process=load_json(process_path)
        if (process.get('role')!='oatof_managed_flight_process_result' or process.get('schema_version')!=2
                or process.get('native_exit_confirmed') is not True or process.get('native_returncode')!=0
                or process.get('context_sha256')!=unit.get('context_sha256')
                or _managed_process_observation(process.get('managed_process_completion'))!={'exit_confirmed':True,'returncode':0}):
            raise ValueError('radial native unit lacks its stopped native and helper proof')
        if analysis_result is None and native['status']=='success':
            result_record,lock=_bound_radial_member(native,native_hold,root/'cases'/case_id/'results'/f'{mode}_summary.json')
            held.enter_context(lock);analysis_result=load_json(Path(result_record['path']))
        if analysis_result is not None and (analysis_result.get('status')!='success' or analysis_result.get('case_id')!=case_id
                or analysis_result.get('mode')!=mode):
            raise ValueError('radial observation identity differs from its original unit')
        yield dict(native_manifest=native,native_hold=native_hold,native_manifest_record=native_reference,
            native_root=root,unit=unit,unit_records=records,unit_paths=tuple(paths),
            source_execution_status=native['status'],analysis_result=analysis_result,case_id=case_id,mode=mode,
            particle_count=count,trajectory_quality=quality)

@contextmanager
def guard_radial_primary_runtime(manifest_record, *, artifact_store):
    """Hold ready actual evidence, or its ready reanalysis plus exact stopped native origin."""
    from contextlib import ExitStack
    with ExitStack() as held:
        manifest,hold=held.enter_context(_guard_radial_stage(manifest_record,artifact_store))
        root=Path(manifest_record['path']).resolve(strict=True).parent
        if 'radial_native_source' in manifest:
            unit=held.enter_context(guard_radial_whole_unit(manifest_record,artifact_store=artifact_store))
            if unit['mode']!='actual' or unit['analysis_result'] is None:
                raise ValueError('radial runtime requires its separately ready actual observation')
            facts=_radial_runtime_records(unit['native_manifest'],unit['native_hold'],unit['native_root'],unit['unit'],held,artifact_store)
            facts['actual']=unit['analysis_result']
            facts['case_identity']=unit['unit']
            facts['native_manifest_record']=unit['native_manifest_record']
            facts['source_execution_status']=unit['source_execution_status']
        else:
            if manifest.get('status')!='success':
                raise ValueError('failed radial runtime requires a separately ready whole-unit analysis')
            matches=[record for record in manifest['outputs'] if Path(record['path']).resolve()==root/'results/radial_primary_actual.json']
            if len(matches)!=1:raise ValueError('radial runtime lacks its bound actual result')
            hold(matches);actual=load_json(Path(matches[0]['path']));case_id=actual.get('case_id')
            if (actual.get('schema_version')!=1 or actual.get('role')!='oatof_radial_compaction_case_result'
                    or actual.get('status')!='success' or actual.get('mode')!='actual'
                    or actual.get('run_id')!=root.name or not isinstance(case_id,str)
                    or not re.fullmatch(r'[a-z][a-z0-9_]*',case_id)):
                raise ValueError('radial runtime lacks its successful original actual result')
            facts=_radial_runtime_records(manifest,hold,root,actual,held,artifact_store)
            facts.update(case_identity=actual,native_manifest_record=manifest_record,source_execution_status='success')
        yield facts

def _radial_runtime_records(manifest,hold,root,actual,held,artifact_store):
    from msplatform.applications.pa_family_store import validate_ready_pa_publication
    def output(path):
        matches=[record for record in manifest['outputs'] if Path(record['path']).resolve()==path]
        if len(matches)!=1:raise ValueError('radial runtime member is not uniquely bound by its original Stage')
        hold(matches)
        return matches[0]
    case_id=actual['case_id']
    published_record = output(root/'results/simion_runtime_published_receipt.json')
    pending_record = output(root/'simion/simion_runtime_receipt.json')
    published, pending = (load_json(Path(record['path'])) for record in (published_record,pending_record))
    for runtime in (pending,published):
        if (runtime.get('schema_version') != 1 or runtime.get('role') != 'oatof_simion_private_runtime'
                or runtime.get('status') != 'verified' or runtime.get('run_id') != root.name
                or runtime.get('context_sha256') != actual.get('context_sha256')
                or Path(runtime.get('output_directory','')).resolve() != root/'simion'
                or runtime.get('canonical_iob_verified') is not True
                or runtime.get('execution_alias_removed') is not True
                or runtime.get('published_native_members_opened') is not False):
            raise ValueError('radial runtime differs from its original private actual Stage')
    source_receipt = published.get('source_build_receipt',{})
    if any(source_receipt.get(key) != pending_record.get(key) for key in ('path','bytes','sha256')):
        raise ValueError('radial published runtime does not bind its stopped build receipt')
    plan_path = root/'inputs'/f'component_plan_{case_id}.json'
    plans = [record for record in manifest['inputs'].values() if Path(record['path']).resolve() == plan_path]
    if len(plans) != 1:
        raise ValueError('radial runtime lacks its unique original component plan')
    hold(plans)
    plan = load_json(plan_path)
    if any(runtime.get('component_plan_sha256') != plans[0]['sha256'] for runtime in (pending,published)):
        raise ValueError('radial runtime component plan identity differs')
    if pending.get('files') != published.get('files') or pending.get('iob') != published.get('iob'):
        raise ValueError('radial runtime payload changed during parent publication')
    runtime_records = []
    for record in [*published['files'],published['iob']]:
        path = Path(record['path']).resolve(strict=True)
        if not path.is_relative_to(root/'simion'):
            raise ValueError('radial private native member escapes its original runtime')
        known = output(path)
        if any(str(record.get(key)).upper() != str(known.get(key)).upper() for key in ('bytes','sha256')):
            raise ValueError('radial private native member differs from the original sealed Stage')
        runtime_records.append(known)
    execution_record = manifest.get('inputs',{}).get('execution_request')
    if not isinstance(execution_record,Mapping):
        raise ValueError('radial runtime lacks its original execution request')
    payload = load_json(Path(execution_record['path']))['payload']
    if (payload.get('case_id') != case_id or type(payload.get('particle_count')) is not int
            or payload['particle_count'] < 1 or type(payload.get('trajectory_quality')) is not int
            or payload['trajectory_quality'] < 1):
        raise ValueError('radial runtime source or numerical profile differs')
    ion_record = output(root/'simion'/f"oatof_comsol_524amu_gaussian_N{payload['particle_count']}.ion")
    runtime_records.append(ion_record)
    runtime_records.extend(output(root/'simion'/name) for name in
        ('oatof_ideal_grounded.lua','oatof_resolved.lua','oatof_ideal_grounded.fly2','oatof_ideal_grounded.con'))
    for component in plan['components']:
        if not component['cacheable']:
            continue
        before = [row for row in pending['components'] if row.get('role') == component['role']]
        after = [row for row in published['components'] if row.get('role') == component['role']]
        if (len(before) != 1 or len(after) != 1
                or before[0].get('source') not in {'private_pending_standalone_responses','published_standalone_responses'}
                or after[0].get('source') != 'published_standalone_responses'):
            raise ValueError('radial runtime PA family publication is incomplete or ambiguous')
        validate_ready_pa_publication(artifact_store,held,before[0],after[0],component)
    return dict(run_root=root,actual=actual,runtime_record=published_record,
               runtime=published,component_plan=plan,native_members=runtime_records,
               particle_count=payload['particle_count'],trajectory_quality=payload['trajectory_quality'])

def _freeze_radial_source_closure(session):
    """Admit the selected OA dependency and freeze the exact admitted bytes."""
    from msplatform.components.orthogonal_accelerator.component_contract import load_accelerator_dependency
    from msplatform.io.manifest_records import guarded_input_records
    root=session.artifact_run_dir
    dependency_id='src/msplatform/components/single_reflection_oa_tof/config/accelerator_dependency.json'
    provider_id='src/msplatform/components/orthogonal_accelerator/component_contract.json'
    with package_repository_view(SCIENCE_RELATIVE_PATHS) as science_root:
        records={name:file_record(science_root/name,'required_evidence') for name in (dependency_id,provider_id)}
        with guarded_input_records(records.values()) as verify:
            load_accelerator_dependency(science_root,science_root/dependency_id,
                consumer_project_id=PROJECT_ID,required_variant='two_zone',validate_implementation_sources=False)
            closure=freeze_oa_source_closure(root/'inputs/code',root.parent.parent,session.context.python_executable,
                science_root=science_root,extra_source_ids=EXTRA_SOURCE_IDS)
            verify()
            frozen={row['source_id']:row for row in closure['sources']}
            for name,record in records.items():
                if name not in frozen or (frozen[name]['bytes'],frozen[name]['source_sha256']) != (record['bytes'],record['sha256']):
                    raise ValueError('radial frozen accelerator source differs from admitted identity: '+name)
            return closure

def _recorded_mode_action(session, *, source_manifest, mode, artifact_store):
    """Use one current private cwd and the original sealed IOB/PA; never rebuild."""
    with guard_radial_primary_runtime(source_manifest,artifact_store=artifact_store) as source:
        root=session.artifact_run_dir
        # Current implementation is frozen independently; an old donor's code is never executed.
        closure=_freeze_radial_source_closure(session)
        closure_path=root/'inputs/execution_source_closure.json';_write_json(closure_path,closure)
        implementation=[file_record(Path(frozen_source_path(closure,row['source_id'])),'required_evidence') for row in closure['sources']]
        implementation.append(file_record(closure_path,'required_evidence'))
        for index,record in enumerate(implementation):session.add_input('radial_implementation_'+str(index),record)
        config=load_json(session.run_config);config['context_sha256']=source['case_identity']['context_sha256']
        config['inputs']['execution_source_closure']=str(closure_path);_write_json(session.run_config,config)
        (root/'simion').mkdir()
        code=Path(closure['code_root'])
        bootstrap="""
from pathlib import Path
import sys
code=Path(sys.argv[1]).resolve();sys.path[:0]=[str(code/'src'),str(code)]
from msplatform.applications.oa_radial import _execute_recorded_radial_mode
_execute_recorded_radial_mode(Path(sys.argv[2]))
"""
        session.run_process('simion_flight',executable=session.context.python_executable,
            arguments=['-I','-B','-c',bootstrap,str(code),str(session.run_config)],
            role='SIMION',stage='flight',limits=None,
            immutable_input_records=[*implementation,source_manifest,source['runtime_record'],*source['native_members']])
        case_id=source['actual']['case_id']
        result_path=root/'cases'/case_id/'results'/f'{mode}_summary.json'
        result=load_json(result_path)
        if (result.get('run_id') != session.run_id or result.get('case_id') != case_id
                or result.get('mode') != mode or result.get('status') != 'success'
                or result.get('context_sha256') != source['case_identity']['context_sha256']):
            raise ValueError('recorded radial diagnostic result differs from its request')
        from msplatform.results.oa_radial_particles import open_particles
        with open_particles(file_record(result_path)) as (_, batches):
            for _ in batches:
                pass
        declare_science_files(session)
        inputs={Path(path).resolve() for path in load_json(session.run_config)['inputs'].values()}
        outputs=[path for path in root.rglob('*') if path.is_file() and path.resolve() not in inputs
                 and path.name not in {'run_config.json','run_manifest.json',TERMINAL_JOURNAL_NAME}]
        return dict(status='success',summary=result,output_paths=outputs,required_output_paths=[result_path,Path(result["particle_table"]["path"])],
                    retention_preserve_paths=[],manifest_extra_fields={})

def _execute_recorded_radial_mode(config_path):
    """Frozen diagnostic using an explicit ready source, not a new particle release."""
    from msplatform.storage.store import ArtifactStore
    root=config_path.resolve(strict=True).parent
    request=load_json(root/'inputs/execution_request.json');require_current_stage_wire(request,'request')
    config=load_json(config_path);closure=load_json(Path(config['inputs']['execution_source_closure']))
    if ((closure.get('schema_version'),closure.get('role')) != (3,SOURCE_CLOSURE_ROLE)
            or Path(__file__).resolve()!=Path(frozen_source_path(closure,EXTRA_SOURCE_IDS[0])).resolve()
            or request['stage'].get('run_id') != root.name or request['stage'].get('project') != PROJECT_ID
            or request['stage'].get('mode') != 'simion_radial_compaction'
            or request.get('expected_operation_ids') != ['simion_flight']
            or config.get('run_id') != root.name or config.get('project') != PROJECT_ID
            or Path(closure['runtime']['python_executable']).resolve()!=Path(sys.executable).resolve()):
        raise ValueError('recorded radial flight differs from its current frozen Stage')
    verify_oa_source_closure(closure)
    payload=request['payload'];mode=payload['mode']
    if mode not in MODE_FLAGS or mode=='actual':raise ValueError('recorded radial mode is not an explicit ideal-field diagnostic')
    executable=payload['simion_executable'];verify_record('recorded radial executable',executable)
    store=ArtifactStore(Path(payload['artifact_store_root']))
    with guard_radial_primary_runtime(payload['source_manifest'],artifact_store=store) as source:
        if source['runtime']['simion_executable_sha256']!=executable['sha256']:
            raise ValueError('recorded radial flight changes its original executable')
        case_id=source['actual']['case_id'];case_root=root/'cases'/case_id
        (case_root/'logs').mkdir(parents=True);(case_root/'results').mkdir()
        case=dict(case_id=case_id,case_root=case_root,simion_dir=source['run_root']/'simion',
            flight_work_directory=root/'simion',run_id=root.name,
            context_sha256=source['case_identity']['context_sha256'],
            runtime_receipt=source['runtime_record']['path'],source_runtime={
                'manifest':payload['source_manifest'],'receipt':source['runtime_record']},
            resolved_path=source['run_root']/'cases'/case_id/'contracts/candidate_resolved_geometry.json',
            store_capacity_session_path=str(root/'logs/capacity_session.json'))
        _fly(case,mode,Path(executable['path']),source['particle_count'],source['trajectory_quality'])

def evaluate_recorded_radial_mode(source_manifest, mode, *, run_id, context, artifact_store):
    """Submit an explicit diagnostic on a sealed original runtime; never rebuild it."""
    from msplatform.execution.owner import run_managed_stage,standalone_native_store
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.native_source_guard import store_manifest_asset
    from msplatform.execution.context import ExecutionContext
    if artifact_store is None or not isinstance(context,ExecutionContext):
        raise ValueError('recorded radial flight requires its explicit Store and execution context')
    if mode not in MODE_FLAGS or mode=='actual':raise ValueError('radial diagnostic mode is not an explicit ideal-field mode')
    validate_run_id(run_id)
    with guard_radial_primary_runtime(source_manifest,artifact_store=artifact_store) as source:
        executable=file_record(context.tools['simion'],'required_evidence')
        if executable['sha256']!=source['runtime']['simion_executable_sha256']:
            raise ValueError('radial diagnostic cannot change the original executable')
        required=[store_manifest_asset(artifact_store,Path(source_manifest['path']))]
        required.extend(artifact_store.asset_id_at_path(
            Path(row['asset']['generation_directory']).resolve(strict=True).parent.relative_to(artifact_store.root))
            for row in source['runtime']['components'] if row.get('source')=='published_standalone_responses')
        if any(value is None for value in required):raise ValueError('radial diagnostic source has no current Store owner')
        budget=load_json(resource_path('artifact_capacity_policy.json'))['light_evidence_budget_bytes']
        with standalone_native_store(artifact_store,task_key='oa-radial-diagnostic:'+run_id,budget=budget,
                required_assets=tuple(dict.fromkeys(required))) as scope:
            result=run_managed_stage(context,artifact_store=artifact_store,
                descriptor=dict(project=PROJECT_ID,mode='simion_radial_compaction',software=['SIMION 2020','Python 3.11']),
                run_id=run_id,payload=dict(mode=mode,source_manifest=dict(source_manifest),simion_executable=executable,
                    case_id=source['actual']['case_id'],particle_count=source['particle_count'],trajectory_quality=source['trajectory_quality'],
                    artifact_store_root=str(artifact_store.root)),committed_new_bytes=budget,
                commitment_inputs=[source_manifest,source['runtime_record'],*source['native_members']],
                source_references=[{'manifest_record':dict(source_manifest)}],
                retention=dict(policy_version=1,**{'class':'compact'},reason=None),
                expected_operation_ids=('simion_flight',),operation_dependencies={},
                action=partial(_recorded_mode_action,source_manifest=source_manifest,mode=mode,artifact_store=artifact_store),
                action_record=file_record(Path(__file__),'required_evidence'),use_short_execution_path=True,
                    completion_api=no_particle_batch_completion_api)
            scope['reported_status']=result['status']
        return _radial_stage_result(result, artifact_store=artifact_store)

def _freeze_current_radial_code(session):
    root=session.artifact_run_dir
    closure=_freeze_radial_source_closure(session)
    path=root/'inputs/execution_source_closure.json';_write_json(path,closure)
    records=[file_record(Path(frozen_source_path(closure,row['source_id'])),'required_evidence') for row in closure['sources']]
    records.append(file_record(path,'required_evidence'))
    for index,record in enumerate(records):session.add_input('radial_code_'+str(index),record)
    config=load_json(session.run_config);config['inputs']['execution_source_closure']=str(path);_write_json(session.run_config,config)
    return closure,records

def _radial_reanalysis_action(session, *, source_manifest, artifact_store, context_sha256):
    with guard_radial_whole_unit(source_manifest,artifact_store=artifact_store) as source:
        plan=build_whole_unit_replay_plan(predecessor_run_dir=source['native_root'],output_dir=session.input_dir/'replay',
            units=[WholeUnitReplayUnit(source['case_id']+'.'+source['mode'],source['unit_paths'],True)])
        if plan['units'][0]['action']!='reuse':raise ValueError('radial whole unit is incomplete and requires an actual replay')
        original=source['native_manifest_record']
        session.add_input('source_native_manifest',dict(original,retention_role='required_evidence'))
        closure,implementation=_freeze_current_radial_code(session)
        root=session.artifact_run_dir
        bootstrap="""
from pathlib import Path
import sys
code=Path(sys.argv[1]).resolve();sys.path[:0]=[str(code/'src'),str(code)]
from msplatform.applications.oa_radial import _execute_radial_reanalysis
_execute_radial_reanalysis(Path(sys.argv[2]))
"""
        session.run_process('radial_analysis',executable=session.context.python_executable,
            arguments=['-I','-B','-c',bootstrap,closure['code_root'],str(session.run_config)],
            role='GATE',stage='postprocess',limits=None,
            immutable_input_records=[*implementation,original,*source['unit_records']])
        result_path=root/'results/radial_reused_result.json';result=load_json(result_path)
        if (result.get('source_execution_status')!=source['source_execution_status'] or result.get('native_fly_count')!=0
                or result.get('analysis_scope')!='recorded_whole_unit_reanalysis'
                or result.get('context_sha256')!=context_sha256):
            raise ValueError('radial reanalysis cannot replace its original native provenance')
        from msplatform.results.oa_radial_particles import open_particles
        with open_particles(file_record(result_path)) as (_, batches):
            for _ in batches:
                pass
        declare_science_files(session)
        inputs={Path(path).resolve() for path in load_json(session.run_config)['inputs'].values()}
        outputs=[path for path in root.rglob('*') if path.is_file() and path.resolve() not in inputs
                 and path.name not in {'run_config.json','run_manifest.json',TERMINAL_JOURNAL_NAME}]
        return dict(status='success',summary=result,output_paths=outputs,required_output_paths=[result_path,Path(result["particle_table"]["path"])],
            retention_preserve_paths=[],manifest_extra_fields={'radial_native_source':dict(original)})

def _execute_radial_reanalysis(config_path):
    from msplatform.storage.store import ArtifactStore
    root=config_path.resolve(strict=True).parent;request=load_json(root/'inputs/execution_request.json')
    require_current_stage_wire(request,'request');config=load_json(config_path)
    closure=load_json(Path(config['inputs']['execution_source_closure']))
    if ((closure.get('schema_version'),closure.get('role'))!=(3,SOURCE_CLOSURE_ROLE)
            or Path(__file__).resolve()!=Path(frozen_source_path(closure,EXTRA_SOURCE_IDS[0])).resolve()
            or request['stage'].get('run_id')!=root.name or request.get('expected_operation_ids')!=['radial_analysis']
            or request['stage'].get('project')!=PROJECT_ID or request['stage'].get('mode')!='simion_radial_compaction'):
        raise ValueError('radial reanalysis differs from its current frozen Stage')
    verify_oa_source_closure(closure);payload=request['payload']
    store=ArtifactStore(Path(payload['artifact_store_root']))
    with guard_radial_whole_unit(payload['source_manifest'],artifact_store=store) as source:
        case_id=source['case_id'];mode=source['mode'];case_root=root/'cases'/case_id
        (case_root/'logs').mkdir(parents=True);(case_root/'results').mkdir()
        case=dict(case_id=case_id,case_root=case_root,
            run_id=root.name,context_sha256=payload['context_sha256'],
            continuation_parent_context_sha256=source['unit']['context_sha256'])
        result=_reanalyze_radial_unit(case,mode,source['unit_paths'][0],source['particle_count'],source['trajectory_quality'])
        result.update(analysis_scope='recorded_whole_unit_reanalysis',native_fly_count=0,
            source_execution_status=source['source_execution_status'],source_native_manifest=source['native_manifest_record'])
        _write_json(root/'results/radial_reused_result.json',result)

def reanalyze_radial_whole_unit(source_manifest, *, run_id, context, artifact_store, context_sha256):
    from msplatform.execution.owner import run_managed_stage,standalone_native_store
    from msplatform.execution.completion import no_particle_batch_completion_api
    from msplatform.execution.native_source_guard import store_manifest_asset
    with guard_radial_whole_unit(source_manifest,artifact_store=artifact_store) as source:
        original=source['native_manifest_record'];required=[]
        if source['source_execution_status']=='success':required=[store_manifest_asset(artifact_store,Path(original['path']))]
        budget=load_json(resource_path('artifact_capacity_policy.json'))['light_evidence_budget_bytes']
        with standalone_native_store(artifact_store,task_key='oa-radial-analysis:'+run_id,budget=budget,
                required_assets=tuple(required)) as scope:
            result=run_managed_stage(context,artifact_store=artifact_store,
                descriptor=dict(project=PROJECT_ID,mode='simion_radial_compaction',software=['Python 3.11']),run_id=run_id,
                payload=dict(source_manifest=original,context_sha256=context_sha256,
                    artifact_store_root=str(artifact_store.root)),
                committed_new_bytes=budget,commitment_inputs=[original,*source['unit_records']],
                source_references=[{'manifest_record':dict(original)}],
                retention=dict(policy_version=1,**{'class':'compact'},reason=None),
                expected_operation_ids=('radial_analysis',),operation_dependencies={},
                action=partial(_radial_reanalysis_action,source_manifest=original,artifact_store=artifact_store,context_sha256=context_sha256),
                action_record=file_record(Path(__file__),'required_evidence'),use_short_execution_path=True,
                    completion_api=no_particle_batch_completion_api)
            scope['reported_status']=result['status']
        return _radial_stage_result(result, artifact_store=artifact_store)

def _radial_stage_result(result, *, artifact_store):
    """Read the sealed scientific summary from its own Stage manifest."""
    if result['status'] != 'success':
        return result
    directory = Path(result['run_directory']).resolve(strict=True)
    with _guard_radial_stage(result['manifest'], artifact_store) as (manifest, hold):
        summary_path = (directory / 'summary.json').resolve(strict=True)
        summaries = [row for row in manifest['outputs'] if Path(row['path']).resolve() == summary_path]
        if len(summaries) != 1:
            raise ValueError('radial Stage summary is not uniquely bound to its outputs')
        hold(summaries)
        summary = load_json(summary_path)
        if (summary.get('status') != 'success' or summary.get('run_id') != manifest['run_id']
                or summary.get('writers_stopped') is not True):
            raise ValueError('radial Stage summary differs from its published run')
    return dict(result, summary=summary)

def _observe_operation(
    command: list[str], *, cwd: Path, stdout: Path, stderr: Path,
    receipt_path: Path, operation_id: str, resource_release_id: str | None,
    warning_seconds: float | None = None,
) -> tuple[Any, int | None]:
    """Record actual process observations for the public owner's final proof check."""
    receipt = {"schema_version": 1, "role": "oatof_execution_observation",
               "operation": {"operation_id": operation_id,
                             "observation": {"exit_confirmed": False, "returncode": None},
                             "resource_release_id": resource_release_id}}
    _write_json(receipt_path, receipt)
    try:
        result, peak = run_observed_process(command, cwd=cwd, stdout=stdout, stderr=stderr,
                                            warning_seconds=warning_seconds)
    except BaseException as failure:
        receipt["operation"]["observation"] = {
            "exit_confirmed": getattr(failure, "observed_process_exit_confirmed", False) is True,
            "returncode": getattr(failure, "observed_process_returncode", None),
        }
        try:
            _write_json(receipt_path, receipt)
        except BaseException as recording_error:
            failure.add_note(f"Process observation recording failed: {recording_error}")
        raise
    receipt["operation"]["observation"] = {"exit_confirmed": True, "returncode": result.returncode}
    _write_json(receipt_path, receipt)
    return result, peak

def _managed_process_observation(receipt: Any) -> dict[str, Any]:
    """Project a recorded actual-worker proof without replacing native facts."""
    record = receipt if isinstance(receipt, dict) else {}
    code = record.get("exit_code")
    confirmed = (
        type(record.get("schema_version")) is int and record["schema_version"] == 1
        and record.get("role") == "repository_managed_python_completion"
        and all(record.get(key) is True for key in (
            "ownership_confirmed", "worker_exit_confirmed", "launcher_exit_confirmed",
            "stdout_drained", "stderr_drained",
        ))
        and all(type(record.get(key)) is int and record[key] > 0 for key in (
            "launcher_process_id", "worker_process_id", "worker_started_at_utc_ticks",
        ))
        and type(code) is int
    )
    return {"exit_confirmed": confirmed, "returncode": code if type(code) is int else None}

def _run_guarded_flight(
    case: dict[str, Any], mode: str, command: list[str], stdout: Path, stderr: Path,
) -> tuple[int, int | None, float]:
    """Consume the PA guard's separate native and actual Python worker facts."""
    run_root = case["case_root"].parents[1]
    config = load_json(run_root / "run_config.json")
    closure = load_json(Path(config["inputs"]["execution_source_closure"]))
    wrapper = frozen_source_path(closure,
        "src/msplatform/applications/resources/run_oa_flight.ps1")
    request_path = case["case_root"] / "results" / f"{mode}_flight_request.json"
    process_receipt = case["case_root"] / "results" / f"{mode}_process_result.json"
    observation_path = case["case_root"] / "results" / f"{mode}_native_operation.json"
    from msplatform.execution.run_paths import project_native_run_path
    native=lambda value:project_native_run_path(str(value))
    flight_request = {
        "schema_version": 2, "role": "oatof_managed_flight_request",
        "executable": command[0], "argv": [native(value) for value in command[1:]], "cwd": native(case.get("flight_work_directory",case["simion_dir"])),
        "stdout": native(stdout), "stderr": native(stderr), "result_receipt": native(process_receipt),
        "warning_seconds": 1800, "context_sha256": case["context_sha256"],
        "run_id": case["run_id"], "case_id": case["case_id"], "mode": mode,
    }
    if "source_runtime" in case:
        flight_request["source_runtime"] = copy.deepcopy(case["source_runtime"])
    _write_json(request_path, flight_request)
    completed, _ = _observe_operation(
        ["pwsh.exe", "-NoProfile", "-File", wrapper, "-ExecutionRequestPath", str(request_path),
         "-RuntimeReceiptPath", str(case.get("runtime_receipt", case["simion_dir"] / "simion_runtime_receipt.json")),
         "-StoreCapacitySessionPath", str(case["store_capacity_session_path"]),
         "-PythonExe", str(PYTHON), "-RepositoryRoot", str(Path(closure["code_root"]))],
        cwd=Path(closure["code_root"]), stdout=stdout.with_name(f"{mode}_owner.log"),
        stderr=stderr.with_name(f"{mode}_owner.stderr.log"), receipt_path=observation_path,
        operation_id=f"{case['case_id']}.{mode}.native", resource_release_id=case.get("_resource_release_id"),
        warning_seconds=1800,
    )
    observation = load_json(observation_path)
    observation["operation"]["observation"] = {"exit_confirmed": False, "returncode": None}
    _write_json(observation_path, observation)
    try:
        receipt = load_json(process_receipt)
        managed = receipt.get("managed_process_completion", {})
        managed_observation = _managed_process_observation(managed)
        if (
            receipt.get("schema_version") != 2 or receipt.get("role") != "oatof_managed_flight_process_result"
            or any(receipt.get(key) != value for key, value in {
                "run_id": case["run_id"], "case_id": case["case_id"], "mode": mode,
                "context_sha256": case["context_sha256"],
            }.items())
            or receipt.get("native_exit_confirmed") is not True
            or type(receipt.get("native_returncode")) is not int
            or managed_observation["exit_confirmed"] is not True
        ):
            raise ValueError("guarded Fly has no matching complete native/worker observation")
    except BaseException as failure:
        failure.observed_process_exit_confirmed = False
        raise
    observation["operation"]["observation"] = {
        "exit_confirmed": True, "returncode": receipt["native_returncode"],
    }
    _write_json(observation_path, observation)
    if completed.returncode or managed["exit_code"]:
        failure = RuntimeError(f"guarded Fly owner failed (owner={completed.returncode}, worker={managed['exit_code']}); see {stderr.with_name(f'{mode}_owner.stderr.log')}")
        failure.observed_process_exit_confirmed = True
        failure.observed_process_returncode = receipt["native_returncode"]
        raise failure
    return (receipt["native_returncode"], receipt["native_peak_working_set_bytes"],
            receipt["native_elapsed_seconds"])

def _publish_radial_unit_analysis(case, mode, native, *, elapsed, reused=None):
    results = case["case_root"] / "results"
    native_path = results / f"{mode}_native.json"
    if (results / f"{mode}_summary.json").exists() or native_path.exists():
        raise ValueError("native unit output already exists; continuation requires a new run")
    # Publish the native completion before analysis. A later analysis failure
    # can replay this whole unit only after the run manifest binds its bytes.
    try:
        _write_json(native_path, {
            **native, "run_id": case["run_id"],
            "context_sha256": case["context_sha256"],
            "reused_from_receipt": str(reused) if reused else None,
        })
    except BaseException as failure:
        failure.observed_process_exit_confirmed = True
        failure.observed_process_returncode = 0
        raise
    try:
        return analysis.analyze_flight(case, mode, Path(native["stdout"]), Path(native["ion"]),
            native["particle_count"], elapsed, reused is not None, native["resource_profile"])
    except BaseException as failure:
        # Analysis is in-process; the native unit above is already complete.
        failure.observed_process_exit_confirmed = True
        failure.observed_process_returncode = native["native_returncode"]
        raise


def _reanalyze_radial_unit(case, mode, receipt: Path, particle_count: int, trajectory_quality: int):
    native = load_json(receipt)
    if (
        native.get("case_id") != case["case_id"] or native.get("mode") != mode
        or native.get("context_sha256") != case["continuation_parent_context_sha256"]
        or type(native.get("native_returncode")) is not int or native["native_returncode"] != 0
        or native.get("role") != "oatof_radial_compaction_native_unit"
        or native.get("particle_count") != particle_count
        or native.get("native_splats") != particle_count
        or native.get("trajectory_quality") != trajectory_quality
    ):
        raise ValueError("native unit does not match the frozen flight request")
    return _publish_radial_unit_analysis(case, mode, native, elapsed=None, reused=receipt)


def _fly(case: dict[str, Any], mode: str, simion_exe: Path, particle_count: int,
          trajectory_quality: int) -> dict[str, Any]:
    accel, stage1, stage2 = MODE_FLAGS[mode]
    logs = case["case_root"] / "logs"
    results = case["case_root"] / "results"
    log = logs / f"{mode}.log"
    error = logs / f"{mode}.stderr.log"
    summary_path = results / f"{mode}_summary.json"
    native_path = results / f"{mode}_native.json"
    if summary_path.exists() or native_path.exists():
        raise ValueError("native unit output already exists; continuation requires a new run")
    ion = case["simion_dir"] / f"oatof_comsol_524amu_gaussian_N{particle_count}.ion"
    command = [
        str(simion_exe), "--default-num-particles", str(particle_count),
        "--nogui", "fly", "--trajectory-quality", str(trajectory_quality),
        "--retain-trajectories", "0", "--particles", str(ion),
        "--adjustable", f"trajectory_quality={trajectory_quality}",
        "--adjustable", f"ideal_accel_enable={accel}",
        "--adjustable", f"ideal_refl_stage1_enable={stage1}",
        "--adjustable", f"ideal_refl_stage2_enable={stage2}",
        "--adjustable", "trajectory_log_enable=1",
        str(case["simion_dir"] / "oatof_ideal_grounded.iob"),
    ]
    if log.exists() or error.exists():
        raise ValueError("partial native logs require a new run and whole-unit replay")
    resource_identity = _case_resource_identity(case, ion, particle_count, trajectory_quality)
    native_returncode, peak_working_set_bytes, elapsed = _run_guarded_flight(case, mode, command, log, error)
    try:
        if native_returncode != 0:
            raise RuntimeError(f"command failed ({native_returncode}); see {error}")
        with log.open("r", encoding="utf-8-sig") as stream:
            completion = require_one_fly_completion(stream)
        if completion.splats != particle_count:
            raise ValueError("native Fly completion does not cover the frozen particle population")
    except BaseException as failure:
        failure.observed_process_exit_confirmed = True
        failure.observed_process_returncode = native_returncode
        raise
    resource_profile = {
        "resource_identity": resource_identity,
        "per_batch_peak_working_set_bytes": peak_working_set_bytes,
    }
    native = {
        "schema_version": 1, "role": "oatof_radial_compaction_native_unit",
        "native_returncode": native_returncode,
        "native_splats": completion.splats,
        "case_id": case["case_id"], "mode": mode,
        "context_sha256": case["context_sha256"],
        "particle_count": particle_count, "trajectory_quality": trajectory_quality,
        "stdout": str(log), "stderr": str(error), "ion": str(ion),
        "flight_seconds": elapsed, "resource_profile": resource_profile,
    }
    return _publish_radial_unit_analysis(case, mode, native, elapsed=elapsed)

def _case_resource_identity(
    case: dict[str, Any], ion: Path, particle_count: int, trajectory_quality: int,
) -> dict[str, Any]:
    """Identify the complete SIMION input that determines one case's memory use."""
    input_identity = {
        "iob_sha256": sha256(case["simion_dir"] / "oatof_ideal_grounded.iob"),
        "ion_sha256": sha256(ion),
        "particle_count": particle_count,
        "trajectory_quality": trajectory_quality,
    }
    encoded = json.dumps(input_identity, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return {
        "solver": "SIMION",
        "field_kind": "electrostatic",
        "oatof_numerical_profile_id": "radial_compaction",
        "trajectory_quality_profile_id": f"explicit-{trajectory_quality}",
        "case_input_sha256": hashlib.sha256(encoded).hexdigest().upper(),
    }
