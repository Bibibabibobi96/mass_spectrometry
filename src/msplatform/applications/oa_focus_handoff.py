"""Publish the independently useful accepted OA-to-MR scientific handoff."""
from __future__ import annotations

from contextlib import ExitStack
from functools import partial
import json
from pathlib import Path

from msplatform.applications.oa_focus_flight import _admit,_bound,_flight_analysis
from msplatform.inputs.oa_focus import hold_focus_source
from msplatform.applications.oa_mr_runtime import _store_response_bank_record,_private_runtime_record
from msplatform.assembly.models.oa_mr import project_accepted_focus_to_mr,FocusHandoffError
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.native_source_guard import guard_store_manifests, store_manifest_asset
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.manifest_records import file_record, record_path


def _read(path):
    return json.loads(path.read_text(encoding='utf-8-sig'))


def _record(path):
    record=file_record(path)
    return {key:record[key] for key in ('path','bytes','sha256')}


def _execute(session, *, value, source_records, implementation_records):
    for index,record in enumerate([*source_records,*implementation_records]):
        target=session.declare_file(session.input_dir/'handoff_sources'/f'{index}_{Path(record["path"]).name}','required_evidence')
        frozen=freeze_file(Path(record['path']),target,retention_role='required_evidence')
        if any(frozen[key]!=record[key] for key in ('bytes','sha256')):
            raise FocusHandoffError('Frozen OA-MR handoff source differs from its admitted identity')
        session.add_input('handoff_source_'+str(index),frozen)
    receipt=session.declare_file(session.result_dir/'mrtof_runtime_receipt.json','required_evidence')
    write_json_atomic(receipt,value)
    summary_path=session.declare_file(session.artifact_run_dir/'summary.json','required_evidence')
    summary=dict(schema_version=1,role='orthogonal_accelerator_focus_mr_handoff',status='published',
        qualification=value['qualification'],runtime_receipt=_record(receipt))
    write_json_atomic(summary_path,summary)
    outputs=[receipt,summary_path]
    return dict(status='success',summary=summary,output_paths=outputs,required_output_paths=outputs,
        retention_preserve_paths=[],manifest_extra_fields={})


def publish_focus_handoff(request, *, context, artifact_store, run_id):
    # This deterministic scientific publication uses the existing enrolled
    # scientific publication envelope; it launches no native process.
    stage,policy=read_stage_policy(context,'oa_focus_handoff')
    for record in (request.pa_build_manifest,request.accepted_flight_manifest):
        if store_manifest_asset(artifact_store,record_path(record)) is None:
            raise FocusHandoffError('OA-MR handoff requires current Store-owned PA and accepted-flight sources')
    with guard_store_manifests(artifact_store,[request.pa_build_manifest,request.accepted_flight_manifest]),ExitStack() as stack:
        parent,controller,campaign,release,records=_admit(stack,request)
        plan_record=next(r for r in records if Path(r['path']).name=='component_focus_pa_plan.json')
        flight,analysis_path=_flight_analysis(stack,request.accepted_flight_manifest,
            campaign_record=request.campaign,release_record=request.release_spec,plan_record=plan_record,
            pa_manifest_record=request.pa_build_manifest)
        plan=_read(Path(plan_record['path']));analysis=_read(analysis_path)
        projection=project_accepted_focus_to_mr(_read(campaign),plan,analysis)
        result_path=_bound(stack,_read(parent),parent.parent,parent.parent/'results/component_focus_pa_result.json')
        result=_read(result_path)
        generation=Path(result['generation_directory']).resolve(strict=True)
        asset_id=result.get('store_asset_id')
        if (not isinstance(asset_id,str) or not asset_id or generation.name!=asset_id
                or Path(str(result.get('store_root',''))).resolve()!=artifact_store.root.resolve()
                or not isinstance(result.get('store_response_bank_manifest'),dict)):
            raise FocusHandoffError('OA-MR handoff requires the exact current Store response-bank source')
        # Both bank and its declared metadata remain claimed through publication.
        claimed=stack.enter_context(artifact_store.claim(asset_id))
        if claimed.resolve()!=generation:
            raise FocusHandoffError('OA-MR handoff response bank has another Store owner')
        hold_focus_source(stack,result['store_response_bank_manifest'])
        bank,cache_manifest=_store_response_bank_record(artifact_store,generation,result['cache_key'],
            result['generation_sha256'],plan['electrode_count'],asset_id,result['store_response_bank_manifest'])
        runtime=_private_runtime_record(result,result['cache_key'],result['generation_sha256'],plan['electrode_count'])
        if Path(runtime['controller_path']).resolve()!=controller:
            raise FocusHandoffError('OA-MR handoff selected a different private runtime')
        value=dict(schema_version=1,role='orthogonal_accelerator_mrtof_runtime_receipt',
            status='published_standalone_response_bank',qualification='provider_component_candidate_only__mr_system_flight_pending',
            accepted_flight_manifest=_record(flight),accepted_flight_analysis=_record(analysis_path),
            pa_child_manifest=_record(parent),published_cache_manifest=_record(cache_manifest),
            standalone_response_bank=bank,private_runtime_checkpoint=runtime,resolved_campaign=_record(campaign),
            provider_plan=_record(Path(plan_record['path'])),pa_family=dict(cache_key=result['cache_key'],
                generation_sha256=result['generation_sha256'],generation_directory=str(generation),
                policy='published_native_provenance__runtime_standalone_responses_only'),mrtof_projection=projection)
        from msplatform.applications import oa_mr_runtime,oa_focus_flight
        from msplatform.assembly.models import oa_mr
        implementation_records=[file_record(p) for p in (Path(__file__).resolve(),Path(oa_mr_runtime.__file__).resolve(),
            Path(oa_focus_flight.__file__).resolve(),Path(oa_mr.__file__).resolve(),
            Path(hold_focus_source.__code__.co_filename).resolve())]
        for record in implementation_records:hold_focus_source(stack,record)
        records += [file_record(flight),file_record(analysis_path),file_record(cache_manifest)]
        result=run_managed_stage(context,descriptor=dict(project='orthogonal_accelerator',
            mode='component_focus_mr_handoff',software=['Python 3.11']),run_id=run_id,
            payload=dict(scientific_handoff_only=True),committed_new_bytes=stage['limits']['transient_run_directory_bytes'],
            commitment_inputs=[policy,*records,*implementation_records],retention=stage['artifact_retention'],
            expected_operation_ids=[],operation_dependencies={},
            action=partial(_execute,value=value,source_records=records,implementation_records=implementation_records),
            action_record=file_record(Path(__file__).resolve()),use_short_execution_path=True,
            completion_api=no_particle_batch_completion_api,artifact_store=artifact_store)
        manifest=result.get('manifest')
        return dict(result,run_directory=str(Path(manifest['path']).parent)) if manifest else result
