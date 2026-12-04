"""Capture explicitly scoped current composition inputs without author migration."""
from contextlib import ExitStack,contextmanager
from pathlib import Path

from msplatform.contracts.machine_contracts import ContractError
from msplatform.io.file_identity import file_sha256,guarded_file_identity
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import parse_json_object


def current_source_path(reference,*,source_root,artifact_root=None):
    if source_root is None:
        raise ContractError('assembly file references require an explicit source_root')
    root=Path(source_root).resolve()
    artifacts=None if artifact_root is None else Path(artifact_root).resolve()
    raw=Path(reference)
    if '..' in raw.parts:
        raise ContractError('assembly source contains parent traversal: '+str(reference))
    path=(raw if raw.is_absolute() else root/raw).resolve()
    bases=[root]+([] if artifacts is None else [artifacts])
    if not any(path.is_relative_to(base) for base in bases):
        raise ContractError('assembly source is outside its explicit source and artifact roots: '+str(reference))
    if not path.is_file():
        raise ContractError('assembly source is missing: '+str(reference))
    return path


def _reference(path,*,source_root,artifact_root):
    root=Path(source_root).resolve()
    if artifact_root is not None and path.is_relative_to(Path(artifact_root).resolve()):
        return str(path)
    return path.relative_to(root).as_posix()


@contextmanager
def capture_assembly_sources(composition_path,components_path,source_root,*,local_scope_path=None,artifact_root=None,output_paths=()):
    selected=dict(composition=composition_path,components=components_path)
    if local_scope_path is not None:
        selected['local_scope']=local_scope_path
    paths={name:current_source_path(reference,source_root=source_root,artifact_root=artifact_root)
           for name,reference in selected.items()}
    identities={name:file_record(path) for name,path in paths.items()}
    with guarded_input_records(identities.values(),output_paths=output_paths):
        documents={name:parse_json_object(path.read_bytes(),source=str(path)) for name,path in paths.items()}
        records={name:dict(path=_reference(path,source_root=source_root,artifact_root=artifact_root),
                           sha256=identities[name]['sha256']) for name,path in paths.items()}
        yield documents,records


@contextmanager
def capture_recorded_assembly_sources(records,*,source_root,artifact_root=None):
    with ExitStack() as stack:
        documents={}
        for name,record in records.items():
            path=current_source_path(record['path'],source_root=source_root,artifact_root=artifact_root)
            if file_sha256(path)!=record['sha256']:
                raise ContractError('assembly '+name+' source identity is stale')
            stack.enter_context(guarded_file_identity(path,expected_bytes=path.stat().st_size,expected_sha256=record['sha256']))
            documents[name]=parse_json_object(path.read_bytes(),source=str(path))
        yield documents
