"""Capture the selected ideal-field point and its committed inputs."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from pathlib import Path

from msplatform.contracts.machine_contracts import load_json
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import (
    file_record, record_path, require_completed_terminal_publication, verify_record,
)


@contextmanager
def capture_ideal_selection(configuration_path: Path, run_manifest_path: Path, selected_result_path: Path):
    """Hold explicit successful theory evidence and each selected member before parsing."""
    with ExitStack() as held:
        manifest_record=file_record(run_manifest_path.resolve())
        supplied=file_record(configuration_path.resolve())
        for record in (manifest_record,supplied):
            held.enter_context(guarded_file_identity(Path(record['path']),expected_bytes=record['bytes'],expected_sha256=record['sha256']))
        require_completed_terminal_publication(run_manifest_path)
        manifest=load_json(run_manifest_path)
        if (manifest.get('role')!='simulation_run_manifest' or manifest.get('status')!='success'
                or manifest.get('project')!='single_reflection_oa_tof_mass_analyzer' or manifest.get('mode')!='ideal_acceptance_theory'):
            raise ValueError('parent must be a successful ideal_acceptance_theory run')
        parent=run_manifest_path.resolve().parent
        paths={}
        records={}
        for name in ('experiment','reference_config'):
            record=manifest.get('inputs',{}).get(name)
            if not isinstance(record,dict):
                raise ValueError('parent manifest input is missing: '+name)
            path=record_path(record,base_dir=parent)
            try:
                held.enter_context(guarded_file_identity(path,expected_bytes=record['bytes'],expected_sha256=record['sha256']))
            except ValueError as error:
                raise ValueError(f'parent {name}: {error}') from error
            verify_record(name,record,base_dir=parent)
            paths[name]=path;records[name]=file_record(path)
        verify_record('supplied configuration',dict(manifest['inputs']['experiment'],path=str(configuration_path.resolve())))
        selected_records=[record for record in manifest.get('outputs',[])
            if record_path(record,base_dir=parent)==selected_result_path.resolve()]
        if len(selected_records)!=1:
            raise ValueError('parent manifest must bind exactly one selected result')
        selected_record=selected_records[0]
        held.enter_context(guarded_file_identity(selected_result_path,expected_bytes=selected_record['bytes'],expected_sha256=selected_record['sha256']))
        verify_record('selected result',selected_record,base_dir=parent)
        compact=lambda record:{key:record[key] for key in ('path','bytes','sha256')}
        yield (load_json(paths['experiment']),load_json(paths['reference_config']),load_json(selected_result_path),
            compact(records['experiment']),compact(manifest_record),compact(file_record(selected_result_path.resolve())))
