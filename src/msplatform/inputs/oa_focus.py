"""Read exact explicit OA author records while their original files remain guarded."""
from __future__ import annotations

from contextlib import contextmanager,ExitStack
import json
from pathlib import Path

from msplatform.components.orthogonal_accelerator.focus_design import FocusDesignError
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record,record_path,validate_file_record,verify_record


def hold_focus_source(stack, record):
    """Hold an exact absolute file record through the caller’s existing source scope."""
    record = validate_file_record(record, 'OA focus flight source')
    if not Path(record['path']).is_absolute():
        raise ValueError('OA focus source identity requires an absolute recorded path')
    path = record_path(record).resolve(strict=True)
    verify_record('OA focus flight source', record)
    stack.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'], expected_sha256=record['sha256']))
    return path


@contextmanager
def _capture(paths):
    with ExitStack() as stack:
        records={name:file_record(Path(path).resolve(strict=True)) for name,path in paths.items()}
        for record in records.values():
            stack.enter_context(guarded_file_identity(Path(record['path']),expected_bytes=record['bytes'],expected_sha256=record['sha256']))
        try:
            documents={name:json.loads(Path(record['path']).read_text(encoding='utf-8-sig')) for name,record in records.items()}
        except (OSError,json.JSONDecodeError) as error:
            raise FocusDesignError('OA focus author input is unreadable') from error
        if any(not isinstance(value,dict) for value in documents.values()):
            raise FocusDesignError('OA focus author input must be a JSON object')
        yield {**documents,**{name+'_record':record for name,record in records.items()}}
        for record in records.values():verify_record('focus original author',record)


def capture_focus_author(campaign_path,contract_path):
    return _capture(dict(campaign=campaign_path,component_contract=contract_path))


def capture_focus_design_inputs(request_path,release_path,contract_path):
    return _capture(dict(request=request_path,release=release_path,component_contract=contract_path))


def capture_focus_campaign(campaign_path):
    return _capture(dict(campaign=campaign_path))


def current_focus_runtime_records(checkpoint, *, owner_run, cache_key, generation_sha256, electrode_count):
    """Interpret the current checkpoint only; historical size-only JSON is not flight input."""
    if type(checkpoint.get('schema_version')) is not int or checkpoint['schema_version'] != 2:
        raise ValueError('current Focus runtime requires a version-2 checkpoint with member SHA-256')
    directory = Path(owner_run) / 'inputs/focus_runtime'
    if (not directory.is_absolute() or directory.resolve(strict=True) != directory
            or checkpoint.get('directory') != str(directory)
            or checkpoint.get('role') != 'orthogonal_accelerator_shared_runtime_checkpoint'
            or checkpoint.get('status') != 'prepared' or checkpoint.get('cache_key') != cache_key
            or checkpoint.get('generation_sha256') != generation_sha256
            or checkpoint.get('controller_refine') != 'solutions={0}'
            or checkpoint.get('response_refine_performed') is not False
            or checkpoint.get('published_native_members_opened') is not False):
        raise ValueError('Focus runtime checkpoint identity differs from its producer')
    if type(electrode_count) is not int or electrode_count < 1:
        raise ValueError('Focus runtime requires a positive electrode count')
    names = [f'orthogonal_accelerator_focus.pa{index}' for index in range(electrode_count + 1)]
    members = checkpoint.get('members')
    if (not isinstance(members, list) or len(members) != len(names)
            or {path.name for path in directory.iterdir()} != set(names)):
        raise ValueError('Focus runtime checkpoint inventory differs')
    records = []
    for item, name in zip(members, names, strict=True):
        path = directory / name
        if (not isinstance(item, dict) or set(item) != {'name', 'bytes', 'sha256'} or item['name'] != name
                or path.resolve(strict=True) != path or not path.is_file()):
            raise ValueError('Focus runtime checkpoint member differs')
        records.append(validate_file_record(dict(path=str(path), exists=True, bytes=item['bytes'],
            sha256=item['sha256'], retention_role='solver_native_binary'), 'Focus runtime member'))
    return tuple(records)
