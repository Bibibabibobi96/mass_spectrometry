"""Compose original two-zone COMSOL calculation, analysis and saved-product publication."""
from __future__ import annotations

import copy
from contextlib import nullcontext
from datetime import datetime
from functools import partial
from importlib.resources import files
import json
from pathlib import Path
from uuid import uuid4

from msplatform.adapters.comsol.native_execution import observe_private_comsol_writer, require_launcher_completion
from msplatform.adapters.comsol.oa_two_zone_model import (
    launch_native_model, validate_saved_context, _report_value)
from msplatform.adapters.comsol.tool_paths import comsol_tool_paths
from msplatform.components.single_reflection_oa_tof.particle_source import validate_particle_source
from msplatform.execution.completion import no_particle_batch_completion_api, require_stopped_comsol_writer
from msplatform.execution.inputs import enumerate_python_sources, freeze_python_package
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.io.executable_files import missing_executable_files
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, freeze_file, verify_record
from msplatform.results.artifacts import open_artifact
from msplatform.results.oa_saved_detector_cohort import read_detector_handoff, write_detector_handoff


def validate_request(request):
    """Admit the original exact source, not a resampled or three-zone substitute."""
    contract = copy.deepcopy(dict(request.resolved_contract))
    analysis = copy.deepcopy(dict(request.analysis_contract))
    if 'accelerator_topology' in contract or type(request.particle_source_seed) is not int:
        raise ValueError('two-zone COMSOL requires its original N100 resolved model and explicit seed')
    source, target = contract['particle_source'], contract['validation_target']
    if target['charge_state'] != 1:
        raise ValueError('original two-zone COMSOL source requires charge_state=1')
    for label, record in (('source', request.particle_source_record),
                          ('validation', request.particle_source_validation_record)):
        verify_record('two-zone '+label, dict(record))
    validation = validate_particle_source(
        source_path=Path(request.particle_source_record['path']), particle_count=100,
        mass_amu=target['mass_amu'], charge=1,
        energy_mean_ev=target['initial_energy_mean_ev'], energy_std_ev=target['initial_energy_sigma_ev'],
        half_width_xyz_mm=tuple(source[f'size_{axis}_mm']/2 for axis in 'xyz'),
        center_xyz_mm=tuple(source[f'center_{axis}_mm'] for axis in 'xyz'), seed=request.particle_source_seed)
    supplied = json.loads(Path(request.particle_source_validation_record['path']).read_text(encoding='utf-8-sig'))
    for key in ('schema_version', 'role', 'status', 'source_sha256', 'generator_sha256', 'particle_count',
                'mass_amu', 'charge', 'energy_mean_ev', 'energy_std_ev', 'half_width_xyz_mm',
                'center_xyz_mm', 'seed', 'serialization'):
        if supplied.get(key) != validation[key]:
            raise ValueError('two-zone source validation differs from the actual source: '+key)
    return contract, analysis


def solve_two_zone_model(request, *, context, artifact_store=None):
    """One independent field+particle calculation; no CAD, SIMION or Candidate graph."""
    contract, analysis = validate_request(request)
    stage, authority = read_stage_policy(context, 'solve_oa_two_zone',
        required_roles=('solver_native_binary', 'required_evidence'))
    if stage.get('runtime'):
        raise ValueError('two-zone calculation has no extra execution mode')
    missing = missing_executable_files(comsol_tool_paths(context.tools))
    if missing:
        raise ValueError('OA two-zone COMSOL requires explicit tool: ' + ', '.join(missing))
    result = run_managed_stage(context, artifact_store=artifact_store,
        descriptor=dict(project='single_reflection_oa_tof_mass_analyzer', mode='oa_two_zone_comsol',
                        software=['COMSOL', 'MATLAB']),
        run_id=datetime.now().strftime('%Y%m%d_%H%M%S')+'__sim__comsol__oa-two-zone-'+uuid4().hex[:12],
        payload=dict(action='solve_oa_two_zone', resolved_contract=contract, analysis_contract=analysis,
                     particle_source_seed=request.particle_source_seed, stage_policy=stage),
        committed_new_bytes=stage['limits']['transient_run_directory_bytes'],
        commitment_inputs=[authority,dict(request.particle_source_record),dict(request.particle_source_validation_record)],
        retention=stage['artifact_retention'], expected_operation_ids=('solve_model', 'analyze_detector', 'verify_model'),
        operation_dependencies={'analyze_detector': ('solve_model',), 'verify_model': ('analyze_detector',)},
        action=partial(execute_two_zone_model, contract=contract, analysis=analysis,
            source_record=copy.deepcopy(dict(request.particle_source_record)),
            validation_record=copy.deepcopy(dict(request.particle_source_validation_record)), limits=stage['limits']),
        action_record=file_record(Path(__file__).resolve(), 'required_evidence'),
        use_short_execution_path=True, completion_api=no_particle_batch_completion_api)
    return open_artifact({'manifest': result['manifest'], 'product_id': 'saved_model'}, expected_kind='oa_two_zone_saved_model')


def _freeze_code(session, contract, analysis):
    package = Path(str(files('msplatform'))).resolve()
    selected = list(enumerate_python_sources(package.parent, package_roots=('msplatform',),
        provider_root='msplatform', resource_suffixes=('.schema.json',)))
    selected += ['msplatform/'+path.relative_to(package).as_posix()
                 for path in sorted((package/'execution/resources').glob('*'))
                 if path.is_file() and path.suffix in {'.ps1', '.json'}]
    selected += ['msplatform/'+path.relative_to(package).as_posix()
                 for directory in ('adapters/comsol/matlab', 'adapters/comsol/launcher')
                 for path in sorted((package/directory).rglob('*')) if path.is_file() and path.suffix in {'.m', '.ps1'}]
    required_analysis = {'msplatform/inputs/oa_detector_analysis.py',
        'msplatform/applications/oa_detector_analysis.py','msplatform/applications/oa_peak_analysis.py'}
    if not required_analysis <= set(selected):
        raise ValueError('two-zone frozen detector analysis source closure is incomplete')
    root = session.input_dir/'code'
    replacements = {'msplatform/components/single_reflection_oa_tof/config/'+name+'.json'
                    for name in ('resolved_geometry','analysis_contract')}
    frozen = freeze_python_package(package.parent, root,
        relative_paths=tuple(name for name in dict.fromkeys(selected) if name not in replacements))
    records = []
    for index, row in enumerate(frozen['files']):
        path = session.declare_file(Path(row['path']), 'required_evidence')
        record = file_record(path, 'required_evidence')
        session.add_input('source_'+str(index), record)
        records.append(record)
    for name, value in (('resolved_geometry', contract), ('analysis_contract', analysis)):
        path = root/'msplatform/components/single_reflection_oa_tof/config'/str(name+'.json')
        session.declare_file(path, 'required_evidence')
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(value, indent=2)+'\n', encoding='utf-8', newline='\n')
        record = file_record(path, 'required_evidence')
        session.add_input(name, record)
        records.append(record)
    return root, records



def _publish_detector_wire(session, report, wire, nominal_mass, *, completed_export):
    """Seal the stopped provider handoff and never publish a MATLAB locator."""
    expected = (wire/'comsol_detector_events_OaTwoZoneN100.csv',
                wire/'comsol_detector_events_OaTwoZoneN100.analysis_request.json')
    if completed_export:
        paths = tuple(Path(_report_value(report, key)) for key in
                      ('RAW_DETECTOR_EVENTS', 'PYTHON_ANALYSIS_REQUEST'))
    else:
        # Only the current fixed-cohort wire names are recoverable from a
        # stopped partial export that never reached the report stage.
        paths = expected
    for path, target in zip(paths, expected, strict=True):
        if path.is_symlink() or path.resolve(strict=True) != target:
            raise ValueError('fresh detector wire must bind only its private files')
    private = wire/'canonical'
    private.mkdir()
    events = private/'detector_events.parquet'
    request = private/'detector_analysis_request.json'
    write_detector_handoff(*paths, events, request)
    cohort, authority = read_detector_handoff(events, request)
    if (authority['label'] != 'OaTwoZoneN100' or authority['nominal_mass_Da'] != nominal_mass
            or completed_export and int(cohort['Hit'].sum()) != int(_report_value(report, 'DETECTED'))):
        raise ValueError('fresh detector handoff differs from its original solve identity')
    public_events = session.declare_file(session.result_dir/events.name, 'required_evidence')
    public_request = session.declare_file(session.result_dir/request.name, 'required_evidence')
    if any(path.exists() or path.is_symlink() for path in (public_events, public_request)):
        raise ValueError('fresh detector publication destinations are already occupied')
    try:
        freeze_file(events, public_events)
        freeze_file(request, public_request)
    except BaseException:
        public_events.unlink(missing_ok=True)
        public_request.unlink(missing_ok=True)
        raise
    return public_request, public_events


def execute_two_zone_model(session, *, contract, analysis, source_record, validation_record, limits):
    """Freeze actual sources, solve/save once, analyze, then cold-check without a solve."""
    if session.expected_operation_ids != ('solve_model', 'analyze_detector', 'verify_model'):
        raise ValueError('two-zone calculation requires its original solve/analysis/sync order')
    code, sources = _freeze_code(session, contract, analysis)
    matlab = code/'msplatform/adapters/comsol/matlab'
    launcher = code/'msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1'
    contract_path = code/'msplatform/components/single_reflection_oa_tof/config/resolved_geometry.json'
    source = session.declare_file(session.input_dir/'source.ion', 'required_evidence')
    source_validation = session.declare_file(session.input_dir/'source.validation.json', 'required_evidence')
    for name, record, target in (('particle_source', source_record, source),
                                 ('particle_source_validation', validation_record, source_validation)):
        with guarded_file_identity(record['path'], expected_bytes=record['bytes'], expected_sha256=record['sha256']):
            freeze_file(Path(record['path']), target)
        session.add_input(name, file_record(target, 'required_evidence'))
    model = session.declare_file(session.run_dir/'comsol/oa_two_zone.mph', 'solver_native_binary')
    saved = session.declare_file(Path(str(model)+'.postprocess.json'), 'required_evidence')
    model.parent.mkdir(parents=True, exist_ok=True)
    host = json.dumps({name: str(getattr(session.context,name)) for name in
        ('workspace','python_executable','host_state_path','policy_path')})
    reports = {}
    failure = None
    native_context = None
    native_model_record = None
    statuses = dict(export_status='not_run', analysis_status='not_run', sync_status='not_run')
    request_path = events_path = None
    wire = session.native_work_directory()
    for operation in ('solve_model', 'analyze_detector', 'verify_model'):
        if operation == 'analyze_detector':
            task = session.declare_file(session.input_dir/'analyze_detector.py', 'required_evidence')
            task.write_text("import sys\nfrom pathlib import Path\nroot=Path(sys.argv[1]).resolve()\nsys.path[:0]=[str(root)]\n"
                "from msplatform.applications.oa_detector_analysis import analyze_detector_handoff\n"
                "def require_frozen_package():\n"
                "    assert all(Path(v.__file__).resolve().is_relative_to(root) for n,v in tuple(sys.modules.items()) "
                "if (n=='msplatform' or n.startswith('msplatform.')) and getattr(v,'__file__',None))\n"
                "require_frozen_package()\n"
                "analyze_detector_handoff(*(Path(arg) for arg in sys.argv[2:]))\n"
                "require_frozen_package()\n",
                encoding='utf-8', newline='\n')
            try:
                session.run_process(operation, executable=session.context.python_executable,
                    arguments=['-I','-B',str(task),str(code),str(request_path),str(events_path),str(session.result_dir/'analysis')], role='GATE', stage='analysis', limits=limits,
                    immutable_input_records=[*sources, file_record(task,'required_evidence'),
                                             file_record(request_path,'required_evidence'),
                                             file_record(events_path,'required_evidence')])
            except BaseException as error:
                failure = error
                statuses['analysis_status'] = 'failed'
                break
            statuses['analysis_status'] = 'complete'
            continue
        report=session.log_dir/(operation+'.txt')
        completion=session.log_dir/(operation+'.launcher.json')
        try:
            observation = observe_private_comsol_writer(session, completion) if operation == 'solve_model' else nullcontext()
            with observation:
                launch_native_model(session,operation=operation,matlab=matlab,launcher=launcher,
                    contract_path=contract_path,source=source,model=model,host=host,limits=limits,
                    sources=sources,model_record=native_model_record,
                    detector_wire=wire if operation == 'solve_model' else None)
        except BaseException as error:
            failure=error
        reports[operation] = report
        if operation == 'solve_model':
            # Nothing may remove or consume a wire while its writer is unproven.
            require_stopped_comsol_writer(completion, session.run_id)
            if not session.writers_stopped:
                raise ValueError('fresh detector writer remains unconfirmed')
            try:
                native_context = validate_saved_context(model,saved,contract_path,source,writer_stopped=session.writers_stopped)
                native_model_record = file_record(model,'solver_native_binary')
                if failure is None:
                    require_launcher_completion(completion,session.run_id)
                    if native_context['model_save_state']!='gui_update_complete':
                        raise ValueError('successful two-zone export lacks the completed GUI same-path save')
                    if 'STATUS=PASS' not in report.read_text(encoding='utf-8-sig'):
                        raise ValueError('two-zone native report is not PASS: '+operation)
                    request_path, events_path = _publish_detector_wire(session, report, wire,
                        contract['validation_target']['mass_amu'], completed_export=True)
                else:
                    try:
                        _publish_detector_wire(session, report, wire,
                            contract['validation_target']['mass_amu'], completed_export=False)
                    except (ValueError, OSError, AssertionError) as incomplete:
                        failure.add_note('Stopped detector evidence could not be recovered: ' + str(incomplete))
            except (ValueError, OSError, AssertionError) as error:
                if native_model_record is None:
                    raise
                failure = error
            statuses['export_status'] = 'failed' if failure is not None else 'complete'
            if failure is not None:
                break
            continue
        verify_record('two-zone saved model unchanged by cold sync',native_model_record)
        if failure is not None:
            statuses['sync_status'] = 'failed'
            break
        require_launcher_completion(completion,session.run_id)
        if 'STATUS=PASS' not in report.read_text(encoding='utf-8-sig'):
            failure = ValueError('two-zone native report is not PASS: '+operation)
            statuses['sync_status'] = 'failed'
            break
        statuses['sync_status'] = 'complete'
    _canonicalize_native_json(session, saved)
    metadata = dict(field_solver='comsol',particle_tracer='comsol',accelerator_variant='two_zone',particle_count=100,
        solution_tag='sol2',dataset_tag='pdset1',native_particle_solve_count=1,
        model_save_state=native_context['model_save_state'], **statuses,
        scientific_qualification='not_granted')
    data = dict(model=native_model_record,saved_context=file_record(saved,'required_evidence'),
        resolved_contract=file_record(contract_path,'required_evidence'),source=file_record(source,'required_evidence'),
        source_validation=file_record(source_validation,'required_evidence'),
        analysis_contract=file_record(code/'msplatform/components/single_reflection_oa_tof/config/analysis_contract.json','required_evidence'),
        build_report=file_record(reports['solve_model'],'required_evidence'),
        build_completion=file_record(session.log_dir/'solve_model.launcher.json','required_evidence'))
    if statuses['export_status'] == 'complete':
        data.update(detector_events=file_record(events_path,'required_evidence'),
                    analysis_request=file_record(request_path,'required_evidence'))
        if statuses['analysis_status'] == 'complete':
            data['analysis_receipt']=file_record(session.result_dir/'analysis/analysis_receipt.json','required_evidence')
        if statuses['sync_status'] == 'complete':
            data['sync_report']=file_record(reports['verify_model'],'required_evidence')
    data={name:dict(record,path=str(session.canonical_path(record['path']))) for name,record in data.items()}
    outputs=[]
    for path in session.run_dir.rglob('*'):
        if path.is_file() and path.name not in {'run_manifest.json','run_config.json','execution_completion.json'}:
            session.declare_file(path,'solver_native_binary' if path.suffix=='.mph' else 'required_evidence')
            outputs.append(str(path))
    return dict(status='failed' if failure else 'success',summary=dict(metadata,error=str(failure) if failure else None),
        output_paths=outputs,required_output_paths=[row['path'] for row in data.values()],retention_preserve_paths=[],
        manifest_extra_fields={'products':{'saved_model':dict(schema_version=2,kind='oa_two_zone_saved_model',
            status='complete',metadata=metadata,data=data)}})


def _canonicalize_native_json(session, saved):
    """Normalize only stopped native output JSON; never rewrite MPH or frozen code."""
    from msplatform.execution.run_paths import project_run_path
    def convert(value):
        if isinstance(value,str):
            return project_run_path(value,session.run_dir,session.artifact_run_dir)
        if isinstance(value,list):
            return [convert(item) for item in value]
        if isinstance(value,dict):
            return {key:convert(item) for key,item in value.items()}
        return value
    value=json.loads(saved.read_text(encoding='utf-8-sig'))
    converted=convert(value)
    if converted!=value:
        saved.write_text(json.dumps(converted,indent=2,allow_nan=False)+'\n',encoding='utf-8',newline='\n')
