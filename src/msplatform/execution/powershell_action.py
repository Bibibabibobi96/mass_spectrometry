"""Run the existing immutable PowerShell action package on its owning session."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable, Iterable, Mapping

from msplatform.execution.processes import ProcessExecutionError
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.retention import classify_file
from msplatform.io.manifest_records import file_record
from msplatform.io.strict_json import load_json_object

def unique_records(records: Iterable[dict]) -> list[dict]:
    return list({str(Path(record['path']).resolve()): record for record in records}.values())

def append_arguments(argv: list[str], arguments: Mapping[str, Any]) -> None:
    for name, value in arguments.items():
        if value is None or value == '':
            continue
        option = '-'+name
        if isinstance(value, bool):
            if value:
                argv.append(option)
        elif isinstance(value, (list, tuple)):
            argv.append(option)
            argv.extend(str(item) for item in value)
        else:
            argv.extend([option, str(value)])

def declare_files(session, include_all: bool = False) -> list[Path]:
    root = session.artifact_run_dir
    files = [path for path in root.rglob('*') if path != root/'run_manifest.json' and path.is_file()]
    for path in files:
        if str(path) not in session.file_roles:
            session.declare_file(path, classify_file(path))
    if include_all:
        inputs = {session.canonical_path(path) for path in load_json_object(session.run_config)['inputs'].values()}
        return [path for path in files if path.resolve() not in inputs]
    return [path for path in (session.artifact_run_dir/'summary.json', *session.result_dir.rglob('*'),
            *session.log_dir.rglob('*')) if path.is_file()]

def result(session, summary: dict, status: str, include_all: bool = False) -> dict:
    outputs = declare_files(session, include_all=include_all)
    return dict(status=status, summary=summary, output_paths=outputs,
        required_output_paths=[session.artifact_run_dir/'summary.json'],
        retention_preserve_paths=[], manifest_extra_fields={})


def invoke(session, *, operation_id: str, script: Path, arguments: Mapping[str, Any],
                       limits: Mapping[str, Any], source_records: list[dict],
                       stage: str, environment: Mapping[str, str] | None = None,
                       after_process: Callable[[], None] | None = None,
                       child_owns_host_grants: bool = False) -> dict:
    package = session.declare_file(session.input_dir/(operation_id+'_package.json'), 'required_evidence')
    write_json_atomic(package, dict(run_dir=str(session.run_dir), artifact_run_dir=str(session.artifact_run_dir),
        input_dir=str(session.input_dir), result_dir=str(session.result_dir), log_dir=str(session.log_dir),
        run_config=str(session.run_config), summary=str(session.artifact_run_dir/'summary.json'),
        project_root=str(session.context.workspace), capacity_session=session.capacity_session))
    session.add_input(operation_id+'_package', file_record(package, 'required_evidence'))
    argv = ['-NoProfile', '-NonInteractive', '-File', str(script), '-PackagePath', str(package)]
    append_arguments(argv, arguments)
    records = [file_record(script, 'required_evidence'), file_record(package, 'required_evidence'), *source_records]
    grant_options = {"child_owns_host_grants": True} if child_owns_host_grants else {}
    try:
        try:
            session.run_process(operation_id, executable=session.context.powershell_executable,
                arguments=argv, role='GATE', stage=stage, limits=limits,
                environment=dict(environment or {}), immutable_input_records=unique_records(records), **grant_options)
        finally:
            if after_process is not None:
                after_process()
    except ProcessExecutionError as failure:
        summary_path = session.artifact_run_dir/'summary.json'
        if not summary_path.is_file():
            failure.failure_output_paths = declare_files(session)
            raise
        try:
            summary = load_json_object(summary_path)
        except ValueError as malformed:
            failure.add_note('PowerShell action summary is unreadable: '+str(malformed))
            failure.failure_output_paths = declare_files(session)
            raise failure from malformed
        if summary.get('status') != 'failed':
            failure.failure_output_paths = declare_files(session)
            raise
        return summary
    return load_json_object(session.artifact_run_dir/'summary.json')


def action(session, *, operation_id: str, script: Path, arguments: Mapping[str, Any],
           limits: Mapping[str, Any], source_records: list[dict], stage: str,
           include_all: bool = False, child_owns_host_grants: bool = False) -> dict:
    summary = invoke(session, operation_id=operation_id, script=script, arguments=arguments,
        limits=limits, source_records=source_records, stage=stage, child_owns_host_grants=child_owns_host_grants)
    return result(session, summary, 'failed' if summary.get('status') == 'failed' else 'success',
                  include_all=include_all)


def argument_file_records(arguments: Mapping[str, Any]) -> list[dict]:
    records = []

    def add(value):
        if isinstance(value, (list, tuple)):
            for item in value:
                add(item)
        elif isinstance(value, (str, Path)) and value:
            path = Path(value)
            if path.is_file():
                records.append(file_record(path.resolve(), 'required_evidence'))

    for value in arguments.values():
        add(value)
    return unique_records(records)
