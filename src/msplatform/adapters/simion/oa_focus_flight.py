"""Execute the existing original-birth OA focus flight technical action."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping

from msplatform.adapters.simion.resources import native_resource_path
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.manifest_records import file_record


def native_resource() -> Path:
    return native_resource_path('component_focus_flight_action.ps1').resolve(strict=True)


def fly(session, *, script: Path, arguments: Mapping[str, Any],
                       limits: Mapping[str, Any], source_records: list[dict], role: str, launcher_record: dict) -> None:
    frozen = freeze_file(script, session.input_dir/'component_focus_flight_action.ps1', retention_role='required_evidence')
    if any(frozen[key] != launcher_record[key] for key in ('bytes', 'sha256')):
        raise ValueError('Frozen focus launcher differs from admitted source')
    session.add_input('focus_flight_launcher', frozen)
    transport = session.declare_file(session.input_dir/'action_transport.json', 'required_evidence')
    write_json_atomic(transport, dict(schema_version=1, role='oa_focus_store_action_transport',
        package=dict(run_dir=str(session.run_dir), artifact_run_dir=str(session.artifact_run_dir),
            input_dir=str(session.input_dir), result_dir=str(session.result_dir), log_dir=str(session.log_dir),
            run_config=str(session.run_config), summary=str(session.run_dir/'summary.json'))))
    session.add_input('action_transport', file_record(transport, 'required_evidence'))
    argv = ['-NoProfile', '-NonInteractive', '-File', str(script), '-PackagePath', str(transport)]
    for name, value in arguments.items():
        if value is None or value is False:
            continue
        argv.append('-'+name)
        if value is True:
            continue
        values = value if isinstance(value, (list, tuple)) else (value,)
        argv.extend(str(item) for item in values)
    session.run_process('action', executable=session.context.powershell_executable, arguments=argv,
        role=role, stage='oa_focus_'+role.lower(), limits=limits,
        immutable_input_records=[file_record(script, 'required_evidence'),
            file_record(transport, 'required_evidence'), frozen, *source_records])
