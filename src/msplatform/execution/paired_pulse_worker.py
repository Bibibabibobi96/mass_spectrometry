"""Private finite-pulse phase admission against active shared Store/host controls.

This owner authenticates the exact registered RunSession writer. Application
rendering inherits that capability and creates neither a Store nor a scheduler.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from msplatform.execution.native_artifact_controls import require_active_store_worker


PHASES = {'prepare', 'baseline', 'replay', 'comsol', 'comparison'}


def authenticate_phase(spec_path: Path, process_id: int, started: int | None = None) -> dict:
    """Fail closed unless this exact PS worker belongs to the active Store phase."""
    spec_path = spec_path.resolve(strict=True)
    spec = json.loads(spec_path.read_text(encoding='utf-8-sig'))
    fields={'schema_version','role_name','phase','operation_id','mode','adopt','role','stage','run_id',
            'run_directory','store_root','store_run_id','request','repository_root','simion_exe',
            'execution_budget','predecessor_manifest'}
    if (not isinstance(spec,dict) or set(spec)!=fields
            or type(spec.get('schema_version')) is not int or spec['schema_version'] != 1
            or spec.get('role_name') != 'paired_pulse_managed_phase'
            or spec.get('phase') not in PHASES
            or spec.get('operation_id') != 'pulse_' + spec['phase']
            or spec.get('mode') not in {'prepare', 'execute'}
            or type(spec.get('adopt')) is not bool):
        raise ValueError('invalid private paired pulse phase capability')
    expected_role=('GATE' if spec['phase'] in {'prepare','comparison'} or spec['adopt'] else
                   'COMSOL' if spec['phase']=='comsol' else 'SIMION')
    expected_stage=('prepare' if spec['phase']=='prepare' else 'postprocess' if expected_role=='GATE'
                    else 'solver' if spec['phase']=='comsol' else 'flight')
    if (spec['role']!=expected_role or spec['stage']!=expected_stage
            or spec['adopt'] and spec['phase'] not in {'baseline','replay','comsol'}
            or spec['mode']=='prepare' and spec['phase']!='prepare'):
        raise ValueError('paired pulse phase role or operation contract differs')
    run = Path(os.environ.get('MASS_SPECTROMETRY_RUN_DIRECTORY', '')).resolve(strict=True)
    if (not spec_path.is_relative_to(run / 'inputs') or spec.get('run_id') != run.name
            or Path(spec['run_directory']).resolve() != run):
        raise ValueError('paired pulse capability is outside its exact managed run')
    host=require_active_store_worker(Path(spec['store_root']), spec['store_run_id'],
        spec['operation_id'], process_id, started, label='paired pulse phase')
    if host['role']!=expected_role or host['stage']!=expected_stage:
        raise ValueError('paired pulse phase differs from its acquired host grant')
    return spec
