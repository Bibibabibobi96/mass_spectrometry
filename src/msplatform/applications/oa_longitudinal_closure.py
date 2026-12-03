"""Publish the OA longitudinal closure of explicitly recorded field and arrival data."""
from __future__ import annotations

import json
from pathlib import Path
import sys

import pandas as pd

from msplatform.analysis.oa_longitudinal_closure import analyze_longitudinal_axis_frames
from msplatform.execution.owner import publish_recorded_analysis
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.inputs.oa_longitudinal_closure import OaLongitudinalClosureRequest
from msplatform.io.manifest_records import file_record, guarded_input_records


def _read_longitudinal_axes(comsol_path: Path, simion_path: Path, verify_inputs) -> dict[str, dict]:
    comsol = pd.read_csv(comsol_path, float_precision="round_trip")
    verify_inputs()
    simion = pd.read_csv(simion_path, float_precision="round_trip")
    verify_inputs()
    return analyze_longitudinal_axis_frames(comsol, simion)


def analyze_axis_profiles(comsol_path: Path, simion_path: Path) -> dict[str, dict]:
    """Read explicit recorded axis samples for the original longitudinal diagnostic."""
    records = [file_record(path, 'required_evidence') for path in (comsol_path, simion_path)]
    with guarded_input_records(records) as verify_inputs:
        return _read_longitudinal_axes(comsol_path, simion_path, verify_inputs)


def calculate_longitudinal_closure(request, *, artifact_store, budget_bytes: int) -> dict:
    """Publish the independent OA axis/mapping closure from explicit saved data."""
    from msplatform.analysis import oa_longitudinal_closure as closure_analysis
    from msplatform.inputs import oa_longitudinal_closure as closure_input

    if not isinstance(request, OaLongitudinalClosureRequest):
        raise TypeError('expected OaLongitudinalClosureRequest')
    inputs = {name: file_record(path.resolve(strict=True), 'required_evidence') for name, path in (
        ('comsol_axis', request.comsol_axis), ('simion_axis', request.simion_axis),
        ('comparison', request.comparison))}
    code = [file_record(Path(module.__file__).resolve(strict=True), 'required_evidence')
            for module in (sys.modules[__name__], closure_analysis, closure_input)]

    def build(work):
        comparison = json.loads(Path(inputs['comparison']['path']).read_text(encoding='utf-8'))
        mapping = comparison['comparison']['paired_tof_difference']['source_mapping']
        axis = _read_longitudinal_axes(Path(inputs['comsol_axis']['path']),
                                       Path(inputs['simion_axis']['path']), lambda: None)
        source = axis['accelerator_source']
        result = {
            'schema_version': 1,
            'status': 'PASS',
            'axis_profiles': axis,
            'paired_tof_difference_source_mapping': mapping,
            'closure': {
                'source_comsol_gradient_rms_fraction_of_cross_solver_rms': source[
                    'comsol_gradient_rms_fraction_of_cross_solver_rms'],
                'tof_delta_variance_explained_by_z_quadratic': mapping['z_quadratic_r_squared'],
                'tof_delta_full_minus_z_quadratic_r_squared': (
                    mapping['z2_energy_xy_r_squared'] - mapping['z_quadratic_r_squared']),
            },
        }
        write_json_atomic(work/'results/longitudinal_closure.json',
                          json.loads(json.dumps(result, sort_keys=True)), allow_nan=False)
        return result

    result, run_id, published = publish_recorded_analysis(
        artifact_store, budget_bytes=budget_bytes,
        request={'schema_version': 1, 'role': 'oa_longitudinal_closure_request',
                 'inputs': inputs, 'code': code}, build=build)
    return {'status': result['status'], 'store_run_id': run_id, 'store_run_path': str(published),
            'report': file_record(published/'results/longitudinal_closure.json', 'required_evidence')}
