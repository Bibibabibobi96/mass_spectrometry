"""Read exact explicit OA author records while their original files remain guarded."""
from __future__ import annotations

from contextlib import contextmanager,ExitStack
import json
from pathlib import Path

from msplatform.components.orthogonal_accelerator.focus_design import FocusDesignError
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record,verify_record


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
