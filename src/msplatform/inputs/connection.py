"""Admit current physical pair files using explicit roots and common raw FileRecords."""
from contextlib import ExitStack,contextmanager
import copy
from pathlib import Path
from typing import Any
from msplatform.contracts.machine_contracts import ContractError,validate_schema
from msplatform.inputs.assembly import current_source_path
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record,validate_file_record,verify_record
from msplatform.io.strict_json import parse_json_object

def _pointer_value(document: Any, pointer: str) -> Any:
    value = document
    for raw_token in pointer[1:].split("/"):
        token = raw_token.replace("~1", "/").replace("~0", "~")
        try:
            if isinstance(value, list):
                value = value[int(token)]
            else:
                value = value[token]
        except (KeyError, IndexError, TypeError, ValueError) as exc:
            raise ContractError(f"authority binding pointer is missing: {pointer}") from exc
    return value

def load_connection_profile_registry(path: str | Path) -> dict[str, Any]:
    """Load and schema-validate one assembly definition's profile registry."""
    registry = parse_json_object(Path(path).read_bytes(),source=str(path))
    if type(registry.get('schema_version')) is not int or registry['schema_version']!=3:
        raise ContractError('current pair profile registry requires version 3')
    validate_schema(registry, "connection_profile_registry_v3.schema.json")
    assembly_definition_id = registry["assembly_definition_id"]
    seen: set[str] = set()
    for profile in registry["profiles"]:
        if type(profile.get("schema_version")) is not int or profile["schema_version"]!=3:
            raise ContractError("current pair profile requires version 3")
        if profile["assembly_definition_id"] != assembly_definition_id:
            raise ContractError(
                f"profile {profile['connection_profile_id']}: assembly_definition_id differs from registry"
            )
        profile_id = profile["connection_profile_id"]
        if profile_id in seen:
            raise ContractError(f"duplicate connection_profile_id: {profile_id}")
        seen.add(profile_id)
    return registry


def _hold_record(stack,record,*,source_root,artifact_root,label):
    try:
        record=validate_file_record(record,label)
        path=current_source_path(record['path'],source_root=source_root,artifact_root=artifact_root)
        verify_record(label,record,base_dir=Path(source_root))
        stack.enter_context(guarded_file_identity(path,expected_bytes=record['bytes'],expected_sha256=record['sha256']))
    except (ValueError,AssertionError) as error:
        raise ContractError('connection source SHA-256 is stale: '+str(error)) from error
    return path,record


@contextmanager
def capture_port_connection(registry,profile_id,source_root,*,artifact_root=None,registry_path=None):
    if type(registry.get('schema_version')) is not int or registry['schema_version']!=3:
        raise ContractError('current pair profile registry requires version 3')
    validate_schema(registry,'connection_profile_registry_v3.schema.json')
    matches=[p for p in registry['profiles'] if p['connection_profile_id']==profile_id]
    if len(matches)!=1:
        raise ContractError('connection_profile_id must resolve exactly once: '+profile_id)
    profile=copy.deepcopy(matches[0])
    if type(profile.get('schema_version')) is not int or profile['schema_version']!=3:
        raise ContractError('current pair profile requires version 3')
    if profile['assembly_definition_id']!=registry['assembly_definition_id']:
        raise ContractError('connection profile assembly_definition_id differs from registry')
    if 'port_contract' not in profile['upstream']:
        raise ContractError('upstream port binding is unresolved: '+profile['upstream']['port_binding'])
    with ExitStack() as stack:
        ports={};records={}
        if registry_path is not None:
            path=current_source_path(registry_path,source_root=source_root,artifact_root=artifact_root)
            record=file_record(path)
            _,record=_hold_record(stack,record,source_root=source_root,artifact_root=artifact_root,label='profile_registry')
            if parse_json_object(path.read_bytes(),source=str(path))!=registry:
                raise ContractError('connection profile registry changed during capture')
            records['profile_registry']=record
        for label in ('upstream','downstream'):
            path,record=_hold_record(stack,profile[label]['port_contract'],source_root=source_root,artifact_root=artifact_root,label=label+' port')
            port=parse_json_object(path.read_bytes(),source=str(path))
            if type(port.get('schema_version')) is not int or port['schema_version']!=4:
                raise ContractError('current component port requires version 4')
            validate_schema(port,'component_port_v4.schema.json')
            authority_path,authority=_hold_record(stack,port['authority']['source'],source_root=source_root,artifact_root=artifact_root,label=label+' authority')
            if authority_path==path:
                raise ContractError('component port cannot cite itself as physical authority')
            document=parse_json_object(authority_path.read_bytes(),source=str(authority_path))
            for binding in port['authority']['bindings']:
                if _pointer_value(port,binding['port_json_pointer'])!=_pointer_value(document,binding['source_json_pointer']):
                    raise ContractError('component port authority binding value differs: '+binding['port_json_pointer'])
            ports[label]=port;records[label+'_port']=record;records[label+'_authority']=authority
        yield profile,ports,records
