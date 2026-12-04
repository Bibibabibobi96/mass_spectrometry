"""Validate one explicit physical pair; never manufacture an alternate assembly plan."""
from pathlib import Path
from msplatform.assembly.connection import resolve_port_connection
from msplatform.contracts.machine_contracts import ContractError
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.inputs.connection import capture_port_connection,load_connection_profile_registry,_hold_record
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.strict_json import parse_json_object
from msplatform.results.connection import read_port_connection_validation
from contextlib import ExitStack


def validate_port_pair(registry,profile_id,source_root,*,artifact_root=None):
    with capture_port_connection(registry,profile_id,source_root,artifact_root=artifact_root) as (profile,ports,records):
        return resolve_port_connection(profile,ports['upstream'],ports['downstream'],source_records=records)


def write_port_connection_validation(registry_path,profile_id,output_path,source_root,*,artifact_root=None):
    registry=load_connection_profile_registry(registry_path)
    with capture_port_connection(registry,profile_id,source_root,artifact_root=artifact_root,registry_path=registry_path) as (profile,ports,records):
        report=resolve_port_connection(profile,ports['upstream'],ports['downstream'],source_records=records)
        output=Path(output_path);write_json_atomic(output,report,allow_nan=False)
        return output


def verify_port_connection_file(report_path,*,source_root,artifact_root=None):
    path=Path(report_path)
    with ExitStack() as stack:
        stack.enter_context(guarded_file_identity(path))
        report=read_port_connection_validation(parse_json_object(path.read_bytes(),source=str(path)))
        record=report['sources'].get('profile_registry')
        if record is None:
            raise ContractError('file verification requires the selected profile registry identity')
        registry_path,_=_hold_record(stack,record,source_root=source_root,artifact_root=artifact_root,label='profile registry')
        registry=load_connection_profile_registry(registry_path)
        profile,ports,records=stack.enter_context(capture_port_connection(registry,report['selection']['connection_profile_id'],
            source_root,artifact_root=artifact_root,registry_path=registry_path))
        expected=resolve_port_connection(profile,ports['upstream'],ports['downstream'],source_records=records)
        if report!=expected:
            raise ContractError('port connection report differs from its frozen physical sources')
