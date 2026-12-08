"""Evaluate the three fixed ideal interventions against one admitted OA native cohort."""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
import hashlib
import json
from pathlib import Path
import re
import time

from msplatform.analysis.oa_focus_contrast import compare_legacy_focus_analyses
from msplatform.applications.oa_focus_flight import (
    _admit, _bound, _flight_analysis, flight_context_before_deadline,
)
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.native_source_guard import guard_store_manifests
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import file_record
from msplatform.inputs.oa_focus import hold_focus_source

_MODES=('zone1_ideal','zone2_ideal','full_ideal')


def _read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def reduce(native: Path, zone1: Path, zone2: Path, full: Path) -> dict:
    """Read explicit authenticated analyses for the retained diagnostic reduction."""
    return compare_legacy_focus_analyses(dict(zip(('native',*_MODES),map(_read,(native,zone1,zone2,full)))))


def _birth_projection(stack, manifest_path):
    manifest=_read(manifest_path)
    projection=_bound(stack,manifest,manifest_path.parent,manifest_path.parent/'results/source_projection.json')
    value=_read(projection)
    if (value.get('role')!='orthogonal_accelerator_component_focus_simion_projection'
            or value.get('status')!='materialized' or value.get('particle_count')!=100):
        raise ValueError('Focus contrast requires the actual original N=100 source projection')
    return {key:value[key] for key in ('mapping','provider_plan_sha256','particle_count','release_state_table_sha256')}


def _write(session,path,value):
    session.declare_file(path,'required_evidence')
    write_json_atomic(path,value)
    return path


def _execute_contrast(session, *, request, parent, controller, campaign, release, initial_manifest,
        initial_analysis, original_birth, plan_record, artifact_store, evaluate, run_prefix,
        wall_clock_seconds, implementation_records):
    outputs=[];children={};analyses={'native':_read(initial_analysis)}
    deadline=time.monotonic()+wall_clock_seconds
    try:
        for name,source in (('campaign.json',campaign),('release_spec.json',release),
                            ('native_focus_analysis.json',initial_analysis)):
            target=session.declare_file(session.input_dir/name,'required_evidence')
            record=freeze_file(source,target,retention_role='required_evidence')
            session.add_input('contrast_'+name,record)
        request_path=_write(session,session.input_dir/'focus_field_contrast_request.json',dict(
            pa_build_manifest=request.pa_build_manifest,runtime_controller=str(controller),
            campaign=request.campaign,release_spec=request.release_spec,native_flight_manifest=request.native_flight_manifest))
        session.add_input('focus_field_contrast_request',file_record(request_path))
        session.add_input('native_flight_manifest',file_record(initial_manifest))
        for record in implementation_records:
            target=session.declare_file(session.input_dir/'code'/Path(record['path']).name,'required_evidence')
            frozen=freeze_file(Path(record['path']),target,retention_role='required_evidence')
            if any(frozen[key]!=record[key] for key in ('bytes','sha256')):
                raise ValueError('Frozen focus contrast implementation differs from admitted source')
            session.add_input('contrast_code_'+target.name,frozen)
        stamp=run_prefix.split('__',1)[0]
        if not re.fullmatch(r'\d{8}_\d{6}',stamp):
            raise ValueError('RootRunId does not begin with a valid artifact timestamp.')
        token=hashlib.sha256(run_prefix.encode('utf8')).hexdigest()[:8]
        from msplatform.inputs.oa_focus_request import FocusFlightRequest
        for index,mode in enumerate(_MODES):
            child_id=stamp+'__sim__simion__oa-field-'+mode.replace('_','-')+'-'+token+'__r01'
            child_context=flight_context_before_deadline(session,index=index,deadline=deadline)
            result=evaluate(FocusFlightRequest(request.pa_build_manifest,controller,
                file_record(campaign),file_record(release),field_mode=mode),
                context=child_context,artifact_store=artifact_store,run_id=child_id)
            with guard_store_manifests(artifact_store,[result['manifest']]),ExitStack() as stack:
                manifest,analysis=_flight_analysis(stack,result['manifest'],campaign_record=request.campaign,
                    release_record=request.release_spec,plan_record=plan_record,
                    pa_manifest_record=request.pa_build_manifest,expected_field_mode=mode)
                if _birth_projection(stack,manifest)!=original_birth:
                    raise ValueError('Focus contrast interventions do not share the actual original birth and PA projection')
                analyses[mode]=_read(analysis)
                children[mode]=file_sha256(manifest)
                session.add_input('contrast_manifest_'+mode,result['manifest'])
        contrast=_write(session,session.result_dir/'two_zone_ideal_field_contrast.json',
            compare_legacy_focus_analyses(analyses))
        outputs.append(contrast)
        summary=dict(schema_version=1,role='orthogonal_accelerator_component_focus_field_contrast',
            status='diagnostic',native_analysis_sha256=file_sha256(initial_analysis),
            child_manifest_sha256=children,contrast_sha256=file_sha256(contrast))
        outputs.append(_write(session,session.artifact_run_dir/'summary.json',summary))
        return dict(status='success',summary=summary,output_paths=outputs,required_output_paths=outputs,
            retention_preserve_paths=[],manifest_extra_fields={})
    except BaseException as failure:
        try:
            outputs.append(_write(session,session.result_dir/'field_contrast_partial.json',dict(
                schema_version=1,role='oa_focus_field_contrast_partial',status='failed',
                completed_field_modes=list(children),child_manifest_sha256=children,error=str(failure))))
            outputs.append(_write(session,session.artifact_run_dir/'summary.json',dict(
                schema_version=1,role='orthogonal_accelerator_component_focus_field_contrast',status='failed',
                child_manifest_sha256=children,error=str(failure))))
        except BaseException as publication_failure:
            failure.add_note('Focus contrast partial-evidence publication failed: '+str(publication_failure))
        failure.failure_output_paths=outputs
        raise


def contrast_focus_fields(request, *, context, artifact_store, run_id, contrast_run_prefix=None):
    stage,policy=read_stage_policy(context,'oa_focus_field_contrast')
    with guard_store_manifests(artifact_store,[request.pa_build_manifest,request.native_flight_manifest]),ExitStack() as stack:
        parent,controller,campaign,release,records=_admit(stack,request)
        plan_record=next(r for r in records if Path(r['path']).name=='component_focus_pa_plan.json')
        native,analysis=_flight_analysis(stack,request.native_flight_manifest,campaign_record=request.campaign,
            release_record=request.release_spec,plan_record=plan_record,pa_manifest_record=request.pa_build_manifest)
        original_birth=_birth_projection(stack,native)
        from msplatform.analysis import oa_focus_contrast
        from msplatform.applications import oa_focus_flight
        from msplatform.inputs import oa_focus_request
        implementation_records = [
            file_record(Path(owner).resolve()) for owner in
            (__file__, oa_focus_contrast.__file__, oa_focus_flight.__file__, oa_focus_request.__file__,
             hold_focus_source.__code__.co_filename)
        ]
        for record in implementation_records:hold_focus_source(stack,record)
        records += [file_record(native),file_record(analysis),*implementation_records]
        result=run_managed_stage(context,descriptor=dict(project='orthogonal_accelerator',
            mode='component_focus_field_contrast',software=['SIMION 2020','Python 3.11']),run_id=run_id,
            payload=dict(store_managed=True,field_modes=list(_MODES)),
            committed_new_bytes=stage['limits']['transient_run_directory_bytes'],commitment_inputs=[policy,*records],
            retention=stage['artifact_retention'],expected_operation_ids=[],operation_dependencies={},
            action=partial(_execute_contrast,request=request,parent=parent,controller=controller,campaign=campaign,
                release=release,initial_manifest=native,initial_analysis=analysis,original_birth=original_birth,
                plan_record=plan_record,artifact_store=artifact_store,evaluate=oa_focus_flight.fly_focus,
                run_prefix=contrast_run_prefix or run_id,wall_clock_seconds=stage['limits']['wall_clock_seconds'],
                implementation_records=implementation_records),
            action_record=file_record(Path(__file__).resolve()),use_short_execution_path=True,
            completion_api=no_particle_batch_completion_api,artifact_store=artifact_store)
        manifest=result.get('manifest')
        return dict(result,run_directory=str(Path(manifest['path']).parent)) if manifest else result
