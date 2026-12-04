"""Execute the selected COMSOL common-BVP operation and validate native evidence."""
from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path

from msplatform.adapters.comsol.native_execution import declare_runtime_files, freeze_native_sources, matlab_text, require_launcher_completion
from msplatform.adapters.comsol.paired_static_sample_facts import read_sample_facts
from msplatform.execution.native_artifact_controls import current_native_artifact_scope, protect_native_controls
from msplatform.io.manifest_records import file_record

_MATLAB = ('comsolstartup.m','build_and_export_paired_accelerator_field.m','oatof_build_accelerator_geometry.m',
           'build_sectioned_geometry.m','build_accelerator_grids.m','add_comsol_size_feature.m',
           'read_comsol_mesh_size_controls.m')

def run_paired_static_comsol(session, *, plan, plan_path, plan_record, points_record, limits, saved_model=None):
    """Solve fresh/prepared input or sample the admitted saved model without fallback."""
    launcher, matlab_sources = freeze_native_sources(session,_MATLAB)
    comsol_dir = session.run_dir/'comsol'; comsol_dir.mkdir(parents=True,exist_ok=True)
    prepared = saved_model is not None and saved_model['source_stage']=='prepared_saved'
    model = (session.declare_file(comsol_dir/'paired_accelerator_static.mph','solver_native_binary')
             if saved_model is None or prepared else Path(saved_model['model']['path']))
    samples = session.declare_file(comsol_dir/'comsol_field_samples.csv','required_evidence')
    native_facts = session.declare_file(comsol_dir/'comsol_field_native_facts.json','required_evidence')
    solution = (session.declare_file(comsol_dir/'comsol_field_solution.json','required_evidence')
                if saved_model is None or prepared else Path(saved_model['solution']['path']))
    task = session.declare_file(session.input_dir/'paired_comsol_task.m','required_evidence')
    task.write_text('addpath('+matlab_text(launcher.parent.parent/'matlab')+');\n'
        'build_and_export_paired_accelerator_field('+matlab_text(plan_path)+','+matlab_text(comsol_dir)+','+
        matlab_text('' if saved_model is None else saved_model['model']['path'])+
        (",'prepared_saved'" if prepared else '')+');\n',
        encoding='utf8',newline='\n')
    task_record = file_record(task,'required_evidence'); session.add_input('paired_comsol_task',task_record)
    bootstrap = session.declare_file(session.log_dir/'paired_comsol.bootstrap.log','required_evidence')
    completion = session.declare_file(session.log_dir/'paired_comsol.launcher.json','required_evidence')
    runtime = session.run_dir/'comsol_runtime'/'paired'; runtime.mkdir(parents=True,exist_ok=True)
    host = json.dumps({name:str(getattr(session.context,name)) for name in ('workspace','python_executable','host_state_path','policy_path')})
    arguments = ['-NoProfile','-File',str(launcher),'-HostContextJson',host,'-WorkingDirectory',str(session.run_dir),
        '-ComsolLauncherPath',str(session.context.tools['comsol_launcher']),'-MatlabRootPath',str(session.context.tools['matlab_root']),
        '-TaskScript',str(task),'-ReportPath',str(bootstrap),'-StartupAttempts','1','-RunId',session.run_id,
        '-RunDir',str(runtime),'-CompletionPath',str(completion)]
    try:
        with ExitStack() as controls:
            immutable=[*matlab_sources,plan_record,points_record,task_record]
            if saved_model is not None:
                immutable.extend(saved_model[name] for name in ('manifest','plan','solution','model'))
                immutable.extend(saved_model.get('source_chain',()))
                if saved_model['claim_token'] is not None:
                    scope=current_native_artifact_scope()
                    controls.enter_context(protect_native_controls(scope['store'],run_id=scope['run_id'],
                        claim_ids=(*scope['claim_ids'],saved_model['claim_token']),
                        reservation_ids=scope['reservation_ids'],work_directory=scope['work_directory']))
            session.run_process('paired_comsol',executable=session.context.powershell_executable,arguments=arguments,
                role='COMSOL',stage='solver',limits=limits,immutable_input_records=immutable)
    except BaseException as failure:
        # Preserve actual files as failure evidence only; a later consumer
        # must prove writer exit, source identity and native facts.
        if saved_model is None or prepared:
            present=[path for path in (model,solution) if path.is_file()]
            failure.failure_output_paths=[*getattr(failure,'failure_output_paths',()),*present]
        raise
    finally:
        declare_runtime_files(session,runtime,bootstrap=bootstrap)
    require_launcher_completion(completion,session.run_id)
    if 'STATUS=PASS' not in bootstrap.read_text(encoding='utf-8-sig'):
        raise ValueError('paired COMSOL bootstrap did not pass')
    data=read_sample_facts(native_facts)
    solved=json.loads(solution.read_text(encoding='utf-8-sig'))
    if (data.get('coordinate_unit')!='mm' or data.get('field_unit') != ['V/m']*3
            or data.get('point_count') != plan['sample_points']['count']
            or Path(data.get('plan_path','')).resolve()!=plan_path.resolve()
            or Path(data.get('model_path','')).resolve()!=model.resolve()
            or Path(data.get('sample_path','')).resolve()!=samples.resolve()
            or solved.get('role')!='oatof_paired_accelerator_static_field_solution'
            or solved.get('schema_version') != 1 or solved.get('solution_tag') != 'sol1'
            or ((saved_model is None or prepared) and solved.get('study_tag') != 'std1')
            or ((saved_model is None or prepared) and Path(solved.get('plan_path','')).resolve()!=plan_path.resolve())
            or ((saved_model is None or prepared) and Path(solved.get('model_path','')).resolve()!=model.resolve())
            or solved.get('status')!='solved_saved' or solved.get('solution_present') is not True
            or ((saved_model is None or prepared) and (solved.get('mesh_complete') is not True
                or type(solved.get('tetrahedra')) is not int or solved['tetrahedra'] <= 0))):
        raise ValueError('paired COMSOL native facts differ')
    return samples, native_facts, model, solution
