"""Saved OA static-ON query transport and exact original sampling-grid receipt."""
from __future__ import annotations

import csv
import json
import math
from pathlib import Path

from msplatform.adapters.comsol.native_execution import declare_runtime_files, matlab_text, observe_private_comsol_writer
from msplatform.execution.completion import require_stopped_comsol_writer
from msplatform.io.manifest_records import file_record, guarded_input_records

EXPORTER = 'export_accelerator_transverse_field_uniformity.m'
COLUMNS = ('x_mm','y_mm','z_mm','region','Ex_V_per_m','Ey_V_per_m','Ez_V_per_m','potential_V')


def sampling_points(contract: dict) -> list[tuple]:
    """Retain the original signed transverse grid and two axial stage grids."""
    import numpy as np
    g = contract['geometry_mm']
    axis = contract['coordinate_convention']['accelerator_axis_x']
    if ('accelerator_topology' in contract or 'accelerator_geometry' in contract or not all(type(value) in (int,float) and math.isfinite(value)
            for value in (axis,g['accelerator_repeller_z'],g['accelerator_grid1_z'],g['accelerator_grid2_z']))
            or not g['accelerator_repeller_z']+.1 < g['accelerator_grid1_z']-.1
            or not g['accelerator_grid1_z']+.1 < g['accelerator_grid2_z']-.1):
        raise ValueError('transverse sampling requires the exact two-zone saved-model geometry')
    positive = [*(index*.25 for index in range(15)),3.6]
    offsets = [-value for value in reversed(positive[1:])]+positive
    axial = [(float(z),'stage1') for z in np.linspace(g['accelerator_repeller_z']+.1,g['accelerator_grid1_z']-.1,29)]
    axial += [(float(z),'stage2') for z in np.linspace(g['accelerator_grid1_z']+.1,g['accelerator_grid2_z']-.1,69)]
    return [(axis,y,z,region) for y in offsets for z,region in axial]


def validate_export(samples: Path, receipt: Path, contract: dict, *, with_rows: bool = False):
    """Validate the actual query output, not a substitute saved-field claim."""
    proof=json.loads(receipt.read_text(encoding='utf-8-sig'))
    fixed=dict(schema_version=1,role='oa_saved_static_on_transverse_query',dataset='dset1',solution='sol1',
        geometry_unit='mm',field_unit='V/m',potential_unit='V',static_on_verified=True,geometry_verified=True,
        field_solve_count=0,particle_solve_count=0,y_count=31,z_count=98,row_count=3038)
    if any(type(proof.get(key)) is not type(value) or proof[key]!=value for key,value in fixed.items()):
        raise ValueError('saved OA transverse native identity/receipt differs')
    rows = _validated_rows(samples, contract)
    return (proof, rows) if with_rows else proof


def _validated_rows(samples, contract):
    with samples.open(encoding='utf-8-sig', newline='') as stream:
        reader = csv.DictReader(stream)
        if tuple(reader.fieldnames or ()) != COLUMNS:
            raise ValueError('saved OA transverse sample columns differ')
        rows = list(reader)
    expected = sampling_points(contract)
    if len(rows) != len(expected):
        raise ValueError('saved OA transverse sampling population differs')
    result = []
    for row, (x, y, z, region) in zip(rows, expected, strict=True):
        if None in row or None in row.values():
            raise ValueError('saved OA transverse sample row width differs')
        typed = {key: (row[key] if key == 'region' else float(row[key])) for key in COLUMNS}
        if (any(not math.isfinite(value) for key, value in typed.items() if key != 'region')
                or typed['region'] != region
                or any(abs(typed[key]-target)>32*math.ulp(max(1., abs(target)))
                       for key, target in zip(COLUMNS[:3], (x, y, z), strict=True))):
            raise ValueError('saved OA transverse coordinates/units/finite samples differ')
        result.append(typed)
    return result


def sample_saved_field(session, *, model_record, contract_path, matlab, launcher, sources, limits):
    """One read-only MATLAB action through the common launcher and RunSession."""
    samples=session.native_work_directory()/'accelerator_transverse_field_samples.native.csv'
    receipt=session.declare_file(session.run_dir/'results/transverse_sampling_receipt.json','required_evidence')
    receipt.parent.mkdir(parents=True,exist_ok=True)
    report=session.declare_file(session.log_dir/'transverse_sampling.txt','required_evidence')
    completion=session.declare_file(session.log_dir/'transverse_sampling.launcher.json','required_evidence')
    task=session.declare_file(session.input_dir/'sample_transverse.m','required_evidence')
    samples.parent.mkdir(parents=True,exist_ok=True)
    task.write_text('addpath('+matlab_text(matlab)+');\nexport_accelerator_transverse_field_uniformity('+','.join(map(matlab_text,
        (model_record['path'],contract_path,samples,report,receipt)))+');\n',encoding='utf-8',newline='\n')
    runtime=session.run_dir/'comsol_runtime/sample_transverse';runtime.mkdir(parents=True,exist_ok=True)
    try:
        with observe_private_comsol_writer(session, completion):
            session.run_process('sample_transverse',executable=session.context.powershell_executable,
            arguments=['-NoProfile','-File',str(launcher),'-HostContextJson',json.dumps({key:str(getattr(session.context,key))
                for key in ('workspace','python_executable','host_state_path','policy_path')}),
                '-WorkingDirectory',str(session.run_dir),'-ComsolLauncherPath',str(session.context.tools['comsol_launcher']),
                '-MatlabRootPath',str(session.context.tools['matlab_root']),'-TaskScript',str(task),'-ReportPath',str(report),
            '-StartupAttempts','1',
                '-RunId',session.run_id,'-RunDir',str(runtime),'-CompletionPath',str(completion)],
            role='COMSOL',stage='solver',limits=limits,environment={'COMSOL_BOOTSTRAP_REPORT':str(report)},
            immutable_input_records=[*sources,model_record,file_record(contract_path),file_record(task)])
    finally:
        declare_runtime_files(session,runtime,bootstrap=report)
    require_stopped_comsol_writer(completion,session.run_id)
    with guarded_input_records([file_record(samples, 'required_evidence'), file_record(receipt, 'required_evidence')]):
        proof, rows = validate_export(samples,receipt,json.loads(contract_path.read_text(encoding='utf-8')), with_rows=True)
    return rows,receipt,proof
