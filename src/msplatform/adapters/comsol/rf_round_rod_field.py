"""Launch the existing 2D round-rod COMSOL task through the managed session."""
from pathlib import Path
from msplatform.adapters.comsol.native_execution import (
    declare_runtime_files, freeze_native_sources, matlab_text, observe_private_comsol_writer,
    require_launcher_completion,
)
from msplatform.io.manifest_records import file_record


def solve_screen(session, *, design_path, contract_path, samples_path, limits):
    launcher, sources = freeze_native_sources(session, ('solve_round_rod_field_screen.m',))
    matlab = launcher.parent.parent / 'matlab'
    task = session.declare_file(session.input_dir / 'round_rod_task.m', 'required_evidence')
    report = session.declare_file(session.log_dir / 'comsol_round_rod_field_screen.txt', 'required_evidence')
    completion = session.declare_file(session.log_dir / 'round_rod.launcher.json', 'required_evidence')
    script = matlab / 'solve_round_rod_field_screen.m'
    task.write_text('run('+matlab_text(script)+');\n', encoding='utf-8', newline='\n')
    runtime = session.run_dir / 'comsol_runtime' / 'round_rod'
    runtime.mkdir(parents=True, exist_ok=True)
    environment = {'COMSOL_BOOTSTRAP_REPORT':str(report), 'MULTIPOLE_RESOLVED_DESIGN':str(design_path),
                   'MULTIPOLE_ROUND_ROD_SCREEN':str(contract_path), 'MULTIPOLE_ROUND_ROD_SAMPLES':str(samples_path)}
    try:
        with observe_private_comsol_writer(session, completion):
            session.run_process('solve_field', executable=session.context.powershell_executable,
                arguments=['-NoProfile','-File',str(launcher),'-HostContextJson',session.environment['MASS_SPECTROMETRY_HOST_CONTEXT_JSON'],
                    '-WorkingDirectory',str(session.run_dir),'-ComsolLauncherPath',str(session.context.tools['comsol_launcher']),
                    '-MatlabRootPath',str(session.context.tools['matlab_root']),'-TaskScript',str(task),
                    '-ReportPath',str(report),'-RunId',session.run_id,'-RunDir',str(runtime),'-CompletionPath',str(completion)],
                role='COMSOL',stage='solver',limits=limits,environment=environment,
                immutable_input_records=[*sources,file_record(task,'required_evidence'),
                                         file_record(design_path,'required_evidence'),file_record(contract_path,'required_evidence')])
    finally:
        declare_runtime_files(session,runtime,bootstrap=report)
    require_launcher_completion(completion,session.run_id)
    if report.read_text(encoding='utf-8-sig').splitlines().count('STATUS=PASS') != 1:
        raise ValueError('round-rod COMSOL report lacks one successful completion')
    if not Path(samples_path).is_file():
        raise ValueError('round-rod COMSOL sample output is missing')
    return report, completion
