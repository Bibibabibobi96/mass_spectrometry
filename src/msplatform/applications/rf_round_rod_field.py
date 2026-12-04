"""Produce the governed 2D round-rod field screen in a managed Store stage."""
from __future__ import annotations

import copy
import hashlib
from functools import partial
import json
import math
from pathlib import Path
from tempfile import TemporaryDirectory

from msplatform.adapters.comsol.rf_round_rod_field import solve_screen
from msplatform.analysis.analyze_round_rod_screen import analyze
from msplatform.applications.rf_analytic_transport import _selection
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.inputs import resolve_python_module_sources
from msplatform.io.manifest_records import freeze_file
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.inputs.rf_round_rod_field import RoundRodFieldRequest
from msplatform.io.manifest_records import file_record, guarded_input_records, verify_record
from msplatform.results.rf_round_rod_screen import SAMPLE_COLUMNS, SAMPLE_FILENAME, _validated_selected_samples, read_native_screen_csv, write_screen_samples


def _audit_full_grid(rows, contract):
    n = contract['multipole']['electrode_count']
    geom = contract['geometry_mm']; sample = contract['sampling']
    r0 = float(geom['inscribed_radius_r0']); ratios = [float(x) for x in geom['rod_radius_ratio_sweep']]
    radii = [r0 * float(x) for x in sample['radius_fraction_of_r0']]
    angles = int(sample['azimuth_samples_per_radius'])
    if not ratios or not radii or angles <= 0 or len(set(ratios)) != len(ratios) or len(set(radii)) != len(radii):
        raise ValueError('round-rod field-screen grid is invalid')
    seen = set()
    close = lambda a, b: math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-9)
    for row in rows:
        try:
            value = {name: float(row[name]) for name in SAMPLE_COLUMNS}
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError('round-rod field-screen row is invalid') from error
        if not all(math.isfinite(x) for x in value.values()):
            raise ValueError('round-rod field-screen row is not finite')
        rmatch = [i for i, x in enumerate(ratios) if close(value['rod_radius_ratio'], x)]
        smatch = [i for i, x in enumerate(radii) if close(value['sample_radius_mm'], x)]
        angle = round(value['theta_rad'] * angles / (2 * math.pi))
        if len(rmatch) != 1 or len(smatch) != 1 or not 0 <= angle < angles:
            raise ValueError('round-rod field-screen row is outside the declared grid')
        rod = ratios[rmatch[0]] * r0; center = r0 + rod
        gap = 2 * center * math.sin(math.pi / n) - 2 * rod
        expected = {'rod_radius_mm': rod, 'rod_center_radius_mm': center, 'adjacent_surface_gap_mm': gap,
                    'theta_rad': angle * 2 * math.pi / angles,
                    'x_mm': radii[smatch[0]] * math.cos(value['theta_rad']),
                    'y_mm': radii[smatch[0]] * math.sin(value['theta_rad'])}
        key = (rmatch[0], smatch[0], angle)
        if key in seen or any(not close(value[k], v) for k, v in expected.items()):
            raise ValueError('round-rod field-screen row identity or geometry differs')
        seen.add(key)
    if len(seen) != len(ratios) * len(radii) * angles:
        raise ValueError('round-rod field-screen sample grid is incomplete')


def _action(session, *, selection, contract, limits, implementation, author_record=None, author_bytes=None):
    if session.expected_operation_ids != ('solve_field',):
        raise ValueError('round-rod screen requires one declared solver operation')
    for name, source in implementation.items():
        target = session.declare_file(session.input_dir / 'implementation' / (name.replace('.', '/') + '.py'), 'required_evidence')
        target.parent.mkdir(parents=True, exist_ok=True)
        freeze_file(source, target)
        session.add_input('source_' + name, file_record(target, 'required_evidence'))
    design_path = session.declare_file(session.input_dir / 'multipole_resolved_design.json', 'required_evidence')
    contract_path = session.declare_file(session.input_dir / 'round_rod_field_screen.json', 'required_evidence')
    write_json_atomic(design_path, selection['resolved_design'])
    if author_record is None:
        write_json_atomic(contract_path, contract)
    else:
        contract_path.write_bytes(author_bytes)
        verify_record("frozen field-screen author", dict(author_record, path=str(contract_path)))
    session.add_input('resolved_design', file_record(design_path, 'required_evidence'))
    session.add_input('field_screen', file_record(contract_path, 'required_evidence'))
    samples = session.declare_file(session.result_dir / SAMPLE_FILENAME, 'required_evidence')
    metrics_path = session.declare_file(session.result_dir / 'round_rod_field_screen_metrics.json', 'required_evidence')
    with TemporaryDirectory(prefix='rrw_', dir=session.run_dir) as private:
        wire = Path(private) / 'samples.csv'
        report, completion = solve_screen(session, design_path=design_path, contract_path=contract_path,
                                          samples_path=wire, limits=limits)
        rows = read_native_screen_csv(wire)
    _audit_full_grid(rows, contract)
    _validated_selected_samples(rows, contract, selection['resolved_design'])
    metrics = analyze(rows, contract)
    write_json_atomic(metrics_path, metrics)
    product = write_screen_samples(samples, rows)
    return dict(status='success', summary=dict(project_id='rf_multipole_ion_optics',
        design_profile_id=selection['profile']['design_profile_id'], model_level='L2',
        candidate_count=len(metrics['candidates']), particle_tracing=False),
        output_paths=list(map(str, (samples, metrics_path, report, completion))),
        required_output_paths=list(map(str, (samples, metrics_path, report, completion))),
        retention_preserve_paths=[], manifest_extra_fields=product)


def solve_round_rod_field(request, *, context, artifact_store, run_id):
    """Use explicit registered design, exact current field contract, and host policy."""
    if not isinstance(request, RoundRodFieldRequest):
        raise TypeError('expected RoundRodFieldRequest')
    selection = _selection(request.design_profile_id)
    variant = selection['profile']['structural_variant_id']
    authority = selection['project_root'] / 'variants' / variant / 'config/round_rod_field_screen.json'
    records = [file_record(authority, 'required_evidence')]
    author_record = None
    if isinstance(request.field_screen, Path):
        if not request.field_screen.is_absolute():
            raise ValueError('field-screen author path must be absolute')
        author_record = file_record(request.field_screen, 'required_evidence')
        records.append(author_record)
    records.extend(file_record(p, 'required_evidence') for p in selection['paths'].values() if isinstance(p, Path))
    implementation = resolve_python_module_sources([__name__, 'msplatform.adapters.comsol.rf_round_rod_field',
        'msplatform.analysis.analyze_round_rod_screen', 'msplatform.results.rf_round_rod_screen'])
    records.extend(file_record(p, 'required_evidence') for p in implementation.values())
    with guarded_input_records(records) as verify:
        registered = json.loads(authority.read_text(encoding='utf-8-sig'))
        author_bytes = None
        if author_record is not None:
            author_bytes = Path(author_record['path']).read_bytes()
            if (len(author_bytes) != author_record['bytes'] or
                    hashlib.sha256(author_bytes).hexdigest().upper() != author_record['sha256'].upper()):
                raise ValueError('field-screen author bytes differ from the selected record')
            contract = json.loads(author_bytes.decode('utf-8-sig'))
        else:
            contract = copy.deepcopy(dict(request.field_screen))
        verify()
        if contract != registered:
            raise ValueError('field-screen contract must match the selected registered design')
        if _selection(request.design_profile_id)['resolved_design'] != selection['resolved_design']:
            raise ValueError('RF design changed during input admission')
        stage, policy_record = read_stage_policy(context, 'round_rod_field_screen',
                                                 required_roles=('required_evidence', 'solver_native_binary'))
        if stage.get('runtime'):
            raise ValueError('round-rod screen has no extra execution mode')
        verify()
        result = run_managed_stage(context, artifact_store=artifact_store,
            descriptor=dict(project='rf_multipole_ion_optics', mode='round_rod_field_screen', software=['COMSOL','MATLAB']),
            run_id=run_id, payload=dict(design_profile_id=request.design_profile_id, field_screen=contract),
            committed_new_bytes=stage['limits']['transient_run_directory_bytes'], commitment_inputs=[*records, policy_record],
            retention=stage['artifact_retention'], expected_operation_ids=('solve_field',), operation_dependencies={},
            action=partial(_action,selection=selection,contract=contract,limits=stage['limits'],implementation=implementation,author_record=author_record,author_bytes=author_bytes),
            action_record=file_record(Path(__file__),'required_evidence'), use_short_execution_path=True,
            completion_api=no_particle_batch_completion_api)
        verify()
        return result
