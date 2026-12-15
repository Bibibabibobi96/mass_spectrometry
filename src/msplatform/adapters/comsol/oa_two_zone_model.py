"""Native launch, saved-solution decoding and stopped-writer receipt admission."""
from __future__ import annotations

import json
import math
from pathlib import Path
from msplatform.io.manifest_records import file_record
from .native_execution import matlab_text, run_private_comsol_process

def launch_native_model(session, *, operation, matlab, launcher, contract_path, source, model,
                        host, limits, sources, model_record=None, detector_wire=None):
    """Run only the original solve/save or read-only sync technical action."""
    if operation not in {'solve_model','verify_model'}:
        raise ValueError('unsupported original two-zone native operation')
    report = session.declare_file(session.log_dir/(operation+'.txt'),'required_evidence')
    completion = session.declare_file(session.log_dir/(operation+'.launcher.json'),'required_evidence')
    task = session.declare_file(session.input_dir/(operation+'.m'),'required_evidence')
    if operation == 'solve_model':
        artifact_root = session.artifact_root
        call = 'trace_oatof_two_zone_model('+','.join(map(matlab_text,
            (contract_path,source,artifact_root,model,report)))+');\n'
    else:
        call = "setenv('OATOF_CONTRACT_PATH',"+matlab_text(contract_path)+");\nsetenv('OATOF_COMSOL_MODEL_PATH',"+matlab_text(model)+");\nverify_oatof_comsol_sync;\n"
    task.write_text('addpath('+matlab_text(matlab)+');\n'+call,encoding='utf-8',newline='\n')
    runtime = session.native_work_directory() / operation
    runtime.mkdir()
    environment = {'COMSOL_BOOTSTRAP_REPORT':str(report)}
    if operation == 'solve_model':
        if detector_wire is None or not detector_wire.is_dir():
            raise ValueError('fresh two-zone solve requires its private detector wire directory')
        environment['MSPLATFORM_OA_DETECTOR_WIRE'] = str(detector_wire)
    run_private_comsol_process(session, operation, completion=completion, bootstrap=report,
        executable=session.context.powershell_executable,
        arguments=['-NoProfile','-File',str(launcher),'-HostContextJson',host,
            '-WorkingDirectory',str(session.run_dir),'-ComsolLauncherPath',str(session.context.tools['comsol_launcher']),
            '-MatlabRootPath',str(session.context.tools['matlab_root']),'-TaskScript',str(task),
            '-ReportPath',str(report),'-StartupAttempts','1','-RunId',session.run_id,'-RunDir',str(runtime),'-CompletionPath',str(completion)],
        role='COMSOL',stage='solver',limits=limits,environment=environment,
        immutable_input_records=[*sources,file_record(source,'required_evidence'),file_record(task,'required_evidence'),
            *([model_record] if model_record is not None else [])])
    return report,completion


def validate_saved_context(model, context_path, contract_path, source_path, *, writer_stopped):
    """Admit only the current fresh native identity and complete N100 solution."""
    value = _validate_saved_context(model, context_path, contract_path, source_path,
                                    writer_stopped=writer_stopped)
    if (type(value.get('schema_version')) is not int or value['schema_version'] != 2
            or value.get('role') != 'oa_tof_two_zone_saved_particle_solution'
            or value.get('native_mode') != 'oa_two_zone_comsol' or value.get('label') != 'OaTwoZoneN100'):
        raise ValueError('fresh two-zone native context identity differs')
    return value


def validate_sealed_saved_context(model, context_path, contract_path, source_path, *, writer_stopped):
    """Read a sealed CAD source after its application's model/context guard is held."""
    from msplatform.results.historical_comsol_source import read_sealed_two_zone_context_identity
    value = _validate_saved_context(model, context_path, contract_path, source_path,
                                    writer_stopped=writer_stopped)
    read_sealed_two_zone_context_identity(value)
    return value


def _validate_saved_context(model, context_path, contract_path, source_path, *, writer_stopped):
    """Preserve raw-save physics, exact file binding and unknown-GUI refusal."""
    if not writer_stopped or not model.is_file() or not context_path.is_file():
        raise ValueError('two-zone native save has no stopped writer and complete model/context')
    value = json.loads(context_path.read_text(encoding='utf-8-sig'))
    if ((value.get('solution_tag'), value.get('dataset_tag'),
         value.get('native_particle_solve_count'), value.get('particle_count')) != ('sol2', 'pdset1', 1, 100)
            or value.get('model_save_state') not in {'raw_complete', 'gui_update_complete'}
            or value.get('saved_model_bytes') != model.stat().st_size
            or Path(value.get('contract_path', '')).resolve() != contract_path.resolve()
            or Path(value.get('source_path', '')).resolve() != source_path.resolve()):
        raise ValueError('two-zone native save does not bind the exact complete N100 solution')
    times = value.get('solution_times_s')
    if (not isinstance(times, list) or len(times)<2
            or any(type(t) not in (int, float) or not math.isfinite(t) for t in times)
            or any(b<a for a,b in zip(times,times[1:])) or times[-1]<=times[0]):
        raise ValueError('two-zone native save times are incomplete')
    return value



def read_detector_export_report(path):
    """Read the three values that bind a completed native detector export."""
    lines = path.read_text(encoding='utf-8-sig').splitlines()
    values = {}
    for key in ('RAW_DETECTOR_EVENTS', 'PYTHON_ANALYSIS_REQUEST', 'DETECTED'):
        matches = [line[len(key)+1:].strip() for line in lines if line.startswith(key+'=')]
        if len(matches) != 1 or not matches[0]:
            raise ValueError('two-zone report lacks one '+key)
        values[key] = matches[0]
    return Path(values['RAW_DETECTOR_EVENTS']), Path(values['PYTHON_ANALYSIS_REQUEST']), int(values['DETECTED'])
