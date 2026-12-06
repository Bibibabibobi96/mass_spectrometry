"""Sample one explicit saved OA field and publish its existing reference analysis."""
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime
from functools import partial
import json
from pathlib import Path
from uuid import uuid4

from msplatform.adapters.comsol.native_execution import freeze_native_sources
from msplatform.adapters.comsol.oa_transverse_sampling import sample_saved_field, sampling_points, EXPORTER
from msplatform.adapters.comsol.oa_two_zone_model import validate_sealed_saved_context
from msplatform.adapters.comsol.tool_paths import comsol_tool_paths
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.native_source_guard import guard_native_source
from msplatform.execution.owner import current_managed_native_store, run_managed_stage, standalone_native_store
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.inputs.oa_saved_transverse_field import OaSavedTransverseFieldRequest
from msplatform.io.executable_files import missing_executable_files
from msplatform.io.manifest_records import file_record, freeze_file, guarded_input_records


def sample_saved_transverse_field(request: OaSavedTransverseFieldRequest, *, context, artifact_store):
    """One read-only native query; no solve, particle trace or historical selector."""
    if not isinstance(request,OaSavedTransverseFieldRequest):
        raise TypeError('saved OA transverse sampling requires its typed request')
    stage,authority=read_stage_policy(context,'sample_oa_transverse_field',required_roles=('required_evidence',))
    if stage.get('runtime'):
        raise ValueError('saved OA transverse sampling has no alternate runtime')
    active=current_managed_native_store()
    if artifact_store is None or active and active['store'].root!=artifact_store.root:
        raise ValueError('saved OA transverse sampling requires its explicit owning ArtifactStore')
    missing=missing_executable_files(comsol_tool_paths(context.tools))
    if missing:
        raise ValueError('saved OA transverse sampling requires explicit tool: '+', '.join(missing))
    budget=stage['limits']['transient_run_directory_bytes']
    scope=nullcontext(active) if active else standalone_native_store(artifact_store,task_key='oa-transverse:'+uuid4().hex,budget=budget)
    with scope as owner:
        with guard_native_source(request.saved_model_reference,expected_kind='oa_two_zone_saved_model',
                expected_artifact_root=artifact_store.root,artifact_store=artifact_store) as source:
            admit_saved_source(source)
            result=run_managed_stage(context,
                descriptor=dict(project='single_reflection_oa_tof_mass_analyzer',mode='oa_saved_transverse_sampling',software=['COMSOL','MATLAB','Python']),
                run_id=datetime.now().strftime('%Y%m%d_%H%M%S')+'__analysis__comsol__oa-transverse-'+uuid4().hex[:12],
                payload=dict(action='sample_oa_transverse_field',source_model_reference=source.reference,stage_policy=stage),
                committed_new_bytes=budget,commitment_inputs=[authority],retention=stage['artifact_retention'],
                source_references=[dict(manifest_record=source.reference['manifest'])],
                expected_operation_ids=('sample_transverse',),operation_dependencies={},
                action=partial(execute_sampling,source_reference=source.reference,limits=stage['limits']),
                action_record=file_record(Path(__file__),'required_evidence'),completion_api=no_particle_batch_completion_api,
                use_short_execution_path=True)
            if not active:owner['reported_status']=result['status']
    return result


def admit_saved_source(source):
    """Reuse current product/save identity, then admit only the original static family."""
    if (source.producer['status']!='success' or source.metadata['sync_status']!='complete'
            or source.metadata['model_save_state']!='gui_update_complete'):
        raise ValueError('transverse sampling requires a successful cold-synchronized current saved OA model')
    validate_sealed_saved_context(source.data_path('model'),source.data_path('saved_context'),
        source.data_path('resolved_contract'),source.data_path('source'),writer_stopped=True)
    contract=json.loads(source.data_path('resolved_contract').read_text(encoding='utf-8-sig'))
    if (type(contract.get('schema_version')) is not int or contract['schema_version']!=1 or contract.get('role')!='oa_tof_resolved_contract_do_not_edit'
            or 'accelerator_geometry' in contract):
        raise ValueError('transverse sampling requires the original two-zone resolved model family')
    sampling_points(contract)
    return contract


def execute_sampling(session, *, source_reference, limits):
    """Use the common native stage, sole MATLAB query, and existing sample analysis."""
    from msplatform.analysis import oa_accelerator_field as field_analysis
    from msplatform.applications import oa_accelerator_field as analyze_output
    from msplatform.results import oa_transverse_field as field_result

    if session.expected_operation_ids!=('sample_transverse',):
        raise ValueError('saved transverse sampling requires exactly one native query operation')
    store=current_managed_native_store()['store']
    with guard_native_source(source_reference,expected_kind='oa_two_zone_saved_model',
            expected_artifact_root=store.root,artifact_store=store) as source:
        admit_saved_source(source)
        original={name:dict(source.data_records[name],path=str(source.data_path(name)))
                  for name in ('model','saved_context','resolved_contract','source','sync_report')}
        for name,record in original.items():session.add_input('source_'+name,record)
        contract=session.declare_file(session.input_dir/'resolved_contract.json','required_evidence')
        contract.parent.mkdir(parents=True,exist_ok=True)
        freeze_file(original['resolved_contract']['path'],contract)
        session.add_input('sampling_contract',file_record(contract,'required_evidence'))
        launcher,records=freeze_native_sources(session,(EXPORTER,'load_oatof_contract.m','comsolstartup.m'))
        matlab=launcher.parent.parent/'matlab'
        code_records=[];frozen_analysis=[]
        for module in (analyze_output, field_analysis, field_result):
            live=Path(module.__file__).resolve()
            target=session.declare_file(session.input_dir/'analysis_sources'/live.parent.name/live.name,'required_evidence')
            target.parent.mkdir(parents=True,exist_ok=True);freeze_file(live,target)
            record=file_record(target,'required_evidence');session.add_input('analysis_'+live.parent.name,record)
            frozen_analysis.append(record)
            code_records.append(dict(record,path=str(live)))
        rows,receipt,proof=sample_saved_field(session,model_record=original['model'],contract_path=contract,
            matlab=matlab,launcher=launcher,sources=[*records,*original.values(),*frozen_analysis],limits=limits)
        samples=session.declare_file(session.run_dir/'results'/field_result.SAMPLE_FILENAME,'required_evidence')
        sample_record=field_result.write_transverse_samples(samples,rows)
        with guarded_input_records([*code_records,*frozen_analysis]):
            report=analyze_output._write_transverse_field(samples,contract,output_dir=session.run_dir/'results',
                                                         sample_record=sample_record)
        # Existing analysis inputs are preserved as references after Store relocation.
        for record in report['inputs'].values():
            record['path']=str(session.canonical_path(Path(record['path'])))
        metrics=session.run_dir/'results'/field_result.REPORT_FILENAME
        metrics.write_text(json.dumps(report,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')
        for name in (field_result.CURVE_FILENAME,field_result.REPORT_FILENAME,'transverse_field_uniformity.png'):
            session.declare_file(session.run_dir/'results'/name,'required_evidence')
        outputs=[str(path) for path in session.run_dir.rglob('*') if path.is_file()
                 and path.name not in {'run_config.json','run_manifest.json','execution_completion.json'}]
        summary=dict(source_model_reference=source_reference,native_field_solve_count=0,native_particle_solve_count=0,
            sampling_receipt=file_record(receipt,'required_evidence',recorded_path=session.canonical_path(receipt)),
            samples=dict(sample_record,path=str(session.canonical_path(samples))),
            metrics=file_record(metrics,'required_evidence',recorded_path=session.canonical_path(metrics)),
            scientific_qualification='not_granted',sample_count=proof['row_count'])
        return dict(status='success',summary=summary,output_paths=outputs,
            required_output_paths=[str(samples),str(receipt),str(metrics)],retention_preserve_paths=[])
