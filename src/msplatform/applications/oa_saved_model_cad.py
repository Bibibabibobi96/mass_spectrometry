"""Publish native CAD from one protected, completed original OA COMSOL solution."""
from __future__ import annotations

from contextlib import nullcontext
from datetime import datetime
from functools import partial
from importlib.resources import files
import json
from pathlib import Path
from uuid import uuid4

from msplatform.adapters.comsol.native_execution import declare_runtime_files
from msplatform.adapters.comsol.oa_two_zone_model import validate_sealed_saved_context
from msplatform.adapters.solidworks.saved_comsol_model import SavedModelCadExportRequest, export_saved_model
from msplatform.execution.completion import no_particle_batch_completion_api, require_stopped_comsol_writer
from msplatform.execution.inputs import enumerate_python_sources, freeze_python_package
from msplatform.execution.native_source_guard import guard_native_source
from msplatform.execution.owner import current_managed_native_store, run_managed_stage, standalone_native_store
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.manifest_records import file_record
from msplatform.results.artifacts import OpenedArtifact, open_artifact


def export_saved_oa_model(source, *, context, artifact_store=None):
    """Consume a sealed product; CAD failure never rewrites or invalidates it."""
    reference=source.reference if isinstance(source,OpenedArtifact) else source
    admitted=open_artifact(reference,expected_kind='oa_two_zone_saved_model')
    _require_synced_source(admitted)
    stage,authority=read_stage_policy(context,'export_saved_oa_cad',
        required_roles=('solver_native_binary','required_evidence'))
    if stage.get('runtime'):
        raise ValueError('saved OA CAD export has no alternate runtime mode')
    active=current_managed_native_store()
    store=artifact_store if artifact_store is not None else active['store'] if active else None
    if store is None:
        raise ValueError('saved OA CAD requires an explicit ArtifactStore or protected parent scope')
    budget=stage['limits']['transient_run_directory_bytes']
    scope=nullcontext(active) if active else standalone_native_store(store,
        task_key='saved-oa-cad:'+uuid4().hex,budget=budget)
    with scope as owner:
        with guard_native_source(reference,expected_kind='oa_two_zone_saved_model',
                expected_artifact_root=store.root,artifact_store=store) as model:
            _require_synced_source(model)
            saved=validate_sealed_saved_context(model.data_path('model'),model.data_path('saved_context'),
                model.data_path('resolved_contract'),model.data_path('source'),writer_stopped=True)
            if saved['model_save_state']!='gui_update_complete':
                raise ValueError('saved OA CAD requires the completed GUI same-path saved context')
            result=run_managed_stage(context,
                descriptor=dict(project='single_reflection_oa_tof_mass_analyzer',mode='saved_model_cad',
                    software=['COMSOL','MATLAB','SolidWorks 2022']),
                run_id=datetime.now().strftime('%Y%m%d_%H%M%S')+'__build__cross__saved-oa-cad-'+uuid4().hex[:12],
                payload=dict(action='export_saved_oa_cad',source_model_reference=model.reference,stage_policy=stage),
                committed_new_bytes=budget,commitment_inputs=[authority],retention=stage['artifact_retention'],
                source_references=[dict(manifest_record=model.reference['manifest'])],
                expected_operation_ids=('export_cad',),operation_dependencies={},
                action=partial(execute_saved_oa_cad,source_reference=model.reference,
                    source_model=dict(model.data_records['model'],path=str(model.data_path('model'))),
                    source_context=dict(model.data_records['saved_context'],path=str(model.data_path('saved_context'))),
                    limits=stage['limits']),action_record=file_record(Path(__file__).resolve(),'required_evidence'),
                completion_api=no_particle_batch_completion_api,use_short_execution_path=True)
            if not active:
                owner['reported_status']=result['status']
    return open_artifact(dict(manifest=result['manifest'],product_id='cad'),expected_kind='solidworks_saved_model_cad')


def _require_synced_source(model):
    if (model.producer['status']!='success' or model.metadata['sync_status']!='complete'
            or model.metadata['model_save_state']!='gui_update_complete'):
        raise ValueError('saved OA CAD requires a successful saved model with completed cold synchronization')


def execute_saved_oa_cad(session, *, source_reference, source_model, source_context, limits):
    """Freeze the actual shared exporter and inject the existing RunSession action."""
    if session.expected_operation_ids!=('export_cad',):
        raise ValueError('saved-model CAD requires exactly its export operation')
    package=Path(str(files('msplatform'))).resolve()
    selected=list(enumerate_python_sources(package.parent,package_roots=('msplatform',),
        provider_root='msplatform',resource_suffixes=('.schema.json',)))
    selected += ['msplatform/'+path.relative_to(package).as_posix()
        for directory in ('execution/resources','adapters/comsol/matlab','adapters/comsol/launcher','adapters/solidworks/resources')
        for path in sorted((package/directory).rglob('*')) if path.is_file() and path.suffix in {'.m','.ps1','.json'}]
    root=session.input_dir/'code'
    frozen=freeze_python_package(package.parent,root/'src',relative_paths=tuple(dict.fromkeys(selected)))
    source_records={}
    for index,row in enumerate(frozen['files']):
        record=file_record(session.declare_file(Path(row['path']),'required_evidence'),'required_evidence')
        session.add_input('source_'+str(index),record)
        source_records['src/'+row['relative_path']]=record
    session.add_input('saved_model',source_model)
    session.add_input('saved_context',source_context)
    output=session.run_dir/'cad'
    completion=session.log_dir/'cad_completion.json'
    def run(command,log,receipt,role,environment):
        if role!='comsol_launcher_completion' or receipt!=completion:
            raise ValueError('saved-model CAD changed its native completion authority')
        task_record=file_record(session.input_dir/'cad_export_task.m','required_evidence')
        session.add_input('cad_export_task',task_record)
        try:
            session.run_process('export_cad',executable=session.context.powershell_executable,
                arguments=[*command[1:],'-ComsolLauncherPath',str(session.context.tools['comsol_launcher']),
                    '-MatlabRootPath',str(session.context.tools['matlab_root'])],
                role='COMSOL',stage='solver',limits=limits,environment=environment,
                immutable_input_records=[*source_records.values(),source_model,source_context,task_record])
        finally:
            declare_runtime_files(session,session.run_dir,bootstrap=session.log_dir/'cad_build.txt')
        require_stopped_comsol_writer(receipt,session.run_id)
    result=export_saved_model(SavedModelCadExportRequest(source_model,output,session.artifact_root,
            session.context.python_executable),source_root=root,source_records=source_records,
        host_context={name:str(getattr(session.context,name)) for name in
            ('workspace','python_executable','host_state_path','policy_path')},
        run_id=session.run_id,execution_directory=session.run_dir,
        task_path=session.input_dir/'cad_export_task.m',report_path=session.log_dir/'cad_build.txt',
        completion_path=completion,log_path=session.log_dir/'cad_launcher.log',run_command=run)
    report=Path(result['cad_report'])
    value=json.loads(report.read_text(encoding='utf-8-sig'))
    sw=value['solidWorks'];assembly=sw['assembly'];export=value['export'];count=assembly['componentCount']
    if (not str(sw['solidWorksRevision']).startswith('30.') or type(count) is not int or count<=0
            or sw['partCount']!=count or len(sw['parts'])!=count or len(export['partStepPaths'])!=count
            or assembly['saveErrors']!=0 or assembly['saveWarnings']!=0):
        raise ValueError('saved-model CAD report does not prove the original native save/count conditions')
    def owned(path, role='solver_native_binary'):
        path=session.canonical_path(Path(path).resolve(strict=True))
        if not path.is_relative_to(output.resolve()):
            raise ValueError('CAD report member escapes its run-owned output')
        return file_record(session.declare_file(path,role),role)
    data=dict(source_model=source_model,source_context=source_context,
        report=file_record(session.declare_file(result['report'],'required_evidence'),'required_evidence'),
        cad_report=owned(report,'required_evidence'),
        assembly=owned(assembly['sldasmPath']),step=owned(export['stepPath']),
        component_manifest=owned(export['manifestPath'],'required_evidence'))
    for index,(part,step) in enumerate(zip(sw['parts'],export['partStepPaths']),1):
        data['part_'+str(index).zfill(4)]=owned(part['sldprtPath'])
        data['part_step_'+str(index).zfill(4)]=owned(step)
    metadata=dict(source_model_reference=source_reference,cad_system='SolidWorks',cad_major_revision=30,
        component_count=count,native_field_solve_count=0,native_particle_solve_count=0,
        native_reopen_status='not_verified',scientific_qualification='not_granted')
    outputs=[]
    for path in session.run_dir.rglob('*'):
        if path.is_file() and path.name not in {'run_manifest.json','run_config.json','execution_completion.json'}:
            canonical=session.canonical_path(path)
            if str(canonical) not in session.file_roles:
                session.declare_file(path,'solver_native_binary' if path.is_relative_to(output) else 'required_evidence')
            outputs.append(str(canonical))
    return dict(status='success',summary=metadata,output_paths=outputs,
        required_output_paths=[row['path'] for row in data.values() if Path(row['path']).is_relative_to(session.artifact_run_dir)],
        retention_preserve_paths=[],manifest_extra_fields={'products':{'cad':dict(schema_version=1,
            kind='solidworks_saved_model_cad',status='complete',metadata=metadata,data=data)}})
