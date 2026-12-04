"""Read the exact current paired-static producer and its canonical PA reference."""
from __future__ import annotations

import json
from pathlib import Path

from msplatform.io.manifest_records import record_path, validate_file_record, verify_record, require_completed_terminal_publication


def read_current_paired_static_field_source(manifest_record):
    """Read small seals only; the application must claim assets before native use.

    This tranche requires the directly published solved model. Sampling-only
    or borrowed producers require an explicit original owner, never ancestry
    guessing or a historical cache-generation fallback.
    """
    record=validate_file_record(manifest_record,'current paired-static manifest')
    path=record_path(record).resolve(strict=True)
    if path.name!='run_manifest.json' or not path.is_absolute():
        raise ValueError('current paired-static run manifest required')
    verify_record('current paired-static manifest',record)
    require_completed_terminal_publication(path)
    manifest=json.loads(path.read_text(encoding='utf-8-sig'));root=path.parent
    if (type(manifest.get('schema_version')) is not int or manifest['schema_version']!=2
            or manifest.get('role')!='simulation_run_manifest' or manifest.get('status')!='success'
            or manifest.get('project')!='instrument_assembly' or manifest.get('mode')!='paired_accelerator_static_field'
            or manifest.get('run_id')!=root.name):
        raise ValueError('successful current paired-static producer required')
    rows=[*manifest.get('inputs',{}).values(),*manifest.get('outputs',[])]
    def selected(relative,*,output=False,verify=True):
        target=(root/relative).resolve()
        members=manifest.get('outputs',[]) if output else rows
        matches=[row for row in members if record_path(row,base_dir=root)==target]
        if not matches or any((row['bytes'],row['sha256'])!=(matches[0]['bytes'],matches[0]['sha256']) for row in matches):
            raise ValueError('current static producer lacks exact '+relative)
        value=dict(validate_file_record(matches[0],relative),path=str(target))
        if verify:verify_record(relative,value)
        return value
    plan=selected('inputs/bvp/paired_accelerator_static_field_plan.json')
    # No borrowed/source-only shape is interpreted as a new solved owner.
    try:
        solution=selected('comsol/comsol_field_solution.json',output=True)
        model=selected('comsol/paired_accelerator_static.mph',output=True,verify=False)
    except ValueError as failure:
        raise ValueError('pulse requires the explicit current solved-own-model producer; borrowed/sample-only static parents are not admitted') from failure
    receipt=selected('results/paired_simion.json',output=True)
    data=json.loads(Path(receipt['path']).read_text(encoding='utf-8-sig'))
    if (type(data.get('schema_version')) is not int or data['schema_version']!=1
            or data.get('role')!='paired_static_simion_worker' or data.get('status')!='success' or not isinstance(data.get('asset_id'),str) or not data['asset_id']
            or not isinstance(data.get('cache_key'),str) or not data['cache_key']):
        raise ValueError('current static SIMION receipt lacks its actual Store field identity')
    field=validate_file_record(data.get('field_record'),'current canonical static PA')
    proof=validate_file_record(data.get('cache_verification_record'),'current static cache proof')
    if (Path(field['path']).name!='paired_static_on.pa' or field.get('retention_role')!='solver_native_binary'
            or Path(proof['path']).name!='verification.json'
            or not Path(field['path']).is_absolute() or not Path(proof['path']).is_absolute()):
        raise ValueError('current static PA/proof references differ')
    return dict(manifest=dict(record,path=str(path),source_path=str(path)),plan=plan,model=model,solution=solution,
        source_stage='solved_saved',simion_receipt=receipt,simion_field=data,
        field_record=field,cache_verification_record=proof,asset_id=data['asset_id'],cache_key=data['cache_key'])
