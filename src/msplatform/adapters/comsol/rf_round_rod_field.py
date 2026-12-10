"""Launch the existing 2D round-rod COMSOL task through the managed session."""
from contextlib import ExitStack
from pathlib import Path
from msplatform.adapters.comsol.native_execution import (
    declare_launcher_diagnostics, freeze_native_sources, matlab_text, observe_private_comsol_writer,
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
    runtime = session.native_work_directory() / 'round_rod'
    runtime.mkdir()
    environment = {'COMSOL_BOOTSTRAP_REPORT':str(report), 'MULTIPOLE_RESOLVED_DESIGN':str(design_path),
                   'MULTIPOLE_ROUND_ROD_SCREEN':str(contract_path), 'MULTIPOLE_ROUND_ROD_SAMPLES':str(samples_path)}
    primary = None
    try:
        with ExitStack() as nested:
            try:
                session.run_process('solve_field', executable=session.context.powershell_executable,
                    arguments=['-NoProfile','-File',str(launcher),'-HostContextJson',session.environment['MASS_SPECTROMETRY_HOST_CONTEXT_JSON'],
                        '-WorkingDirectory',str(session.run_dir),'-ComsolLauncherPath',str(session.context.tools['comsol_launcher']),
                        '-MatlabRootPath',str(session.context.tools['matlab_root']),'-TaskScript',str(task),
                        '-ReportPath',str(report),'-StartupAttempts','1','-RunId',session.run_id,'-RunDir',str(runtime),'-CompletionPath',str(completion)],
                    role='COMSOL',stage='solver',limits=limits,environment=environment,run_in_native_work=True,
                    immutable_input_records=[*sources,file_record(task,'required_evidence'),
                                             file_record(design_path,'required_evidence'),file_record(contract_path,'required_evidence')])
            finally:
                nested.enter_context(observe_private_comsol_writer(session, completion))
    except BaseException as error:
        primary = error
        raise
    finally:
        try:
            declare_launcher_diagnostics(session, bootstrap=report)
        except BaseException as error:
            if primary is None:
                raise
            primary.add_note('COMSOL diagnostic preservation failed: ' + repr(error))
    require_launcher_completion(completion,session.run_id)
    if report.read_text(encoding='utf-8-sig').splitlines().count('STATUS=PASS') != 1:
        raise ValueError('round-rod COMSOL report lacks one successful completion')
    if not Path(samples_path).is_file():
        raise ValueError('round-rod COMSOL sample output is missing')
    return report, completion
