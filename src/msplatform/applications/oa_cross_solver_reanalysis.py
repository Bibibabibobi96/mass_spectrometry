"""Publish offline OA exported-data comparisons with the common Store lifecycle."""
from __future__ import annotations

from contextlib import ExitStack
import json
from pathlib import Path
import shutil

from msplatform.execution.native_source_guard import guard_historical_run, guard_store_manifests
from msplatform.execution.owner import store_growth_accountant
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, verify_record, guarded_input_records
from msplatform.results.oa_cross_solver_history import PROJECT, MODE, FORMAL_MODE, select_exported_history
from msplatform.storage import ArtifactStore
from msplatform.applications.vector_field_samples import compare_vector_sample_files
from importlib.resources import files
import pandas as pd
import numpy as np
from msplatform.analysis.oa_cross_solver import compute_axis_field_comparison, compute_trajectory_comparison
from msplatform.adapters.simion.trajectory_log import parse_simion_log
from msplatform.results.paired_source_mapping import FILENAME as PAIRED_FILENAME, read_paired_source_mapping
from msplatform.visualization.oa_cross_solver import plot_axis_field_comparison, plot_trajectory_comparison
from msplatform.inputs.oa_export_comparison import OaAxisFieldComparisonRequest, OaTrajectoryComparisonRequest
from msplatform.results.oa_export_comparison import AXIS_KIND, TRAJECTORY_KIND, write_comparison_samples
from msplatform.execution.recorded_file_removal import write_json_atomic

DEFAULT_CONTRACT = Path(str(files("msplatform.components.single_reflection_oa_tof"))) / "config/resolved_geometry.json"




def _axis_data(paths, verify):
    geometry = json.loads(paths['resolved_geometry.json'].read_text(encoding='utf-8'))['geometry_mm']
    verify()
    comsol = pd.read_csv(paths['comsol_axis_field.csv'], float_precision='round_trip')
    verify()
    simion = pd.read_csv(paths['simion_axis_field.csv'], float_precision='round_trip')
    verify()
    frame, metrics = compute_axis_field_comparison(comsol, simion, geometry)
    verify()
    return frame, {'status': 'PASS', 'regions': metrics}, frame


def _trajectory_data(paths, reference, particle_ids, verify):
    geometry = json.loads(paths['resolved_geometry.json'].read_text(encoding='utf-8'))['geometry_mm']
    verify()
    comsol = pd.read_csv(paths['comsol_selected_trajectories.csv'])
    verify()
    simion = parse_simion_log(paths['simion_stdout.log'], set(particle_ids))
    verify()
    if reference.get('format') == 'historical_formal_source_mapping_csv_v1':
        arrivals = pd.read_csv(paths['particle_pairing/source_mapping_particles.csv'], float_precision='round_trip')
        expected = ['particle_id', 'initial_x_mm', 'initial_y_mm', 'initial_z_mm', 'initial_energy_eV',
                    'COMSOL_tof_us', 'SIMION_tof_us', 'SIMION_minus_COMSOL_tof_ns']
        if list(arrivals.columns) != expected or arrivals.empty or arrivals['particle_id'].duplicated().any():
            raise ValueError('historical formal paired observation schema differs')
        values = arrivals.to_numpy(dtype=float)
        if not np.isfinite(values).all() or (arrivals.particle_id <= 0).any() or (arrivals.particle_id != arrivals.particle_id.astype('int64')).any() or not set(particle_ids) <= set(arrivals.particle_id):
            raise ValueError('historical formal paired observation population differs')
        arrivals = arrivals.set_index('particle_id')
    else:
        arrivals = read_paired_source_mapping(paths['particle_pairing/comparison_metrics.json'].parent,
            reference, expected_labels=('COMSOL', 'SIMION')).to_pandas().set_index('particle_id')
    verify()
    metrics, frame, plot_data = compute_trajectory_comparison(comsol, simion, arrivals,
        arrivals_reference=reference, particle_ids=particle_ids, geometry=geometry)
    verify()
    return frame, metrics, plot_data


def compare_field_profiles(request: OaAxisFieldComparisonRequest, *, artifact_store, budget_bytes: int) -> dict:
    """Publish the independently selected axis comparison through the sole Store writer."""
    if type(request) is not OaAxisFieldComparisonRequest:
        raise TypeError('expected OaAxisFieldComparisonRequest; direct output directories are retired')
    records = {'comsol_axis_field.csv': request.comsol, 'simion_axis_field.csv': request.simion,
        'resolved_geometry.json': request.contract}
    _budget(budget_bytes)
    with guarded_input_records(records.values()) as verify:
        paths = {name: Path(record['path']) for name, record in records.items()}
        axis = _axis_data(paths, verify)
        return _publish_comparisons(artifact_store, budget_bytes, records, axis=axis)


def compare_particle_trajectories(request: OaTrajectoryComparisonRequest, *, artifact_store, budget_bytes: int) -> dict:
    """Publish the independent same-source paired trajectory comparison; no native run."""
    if type(request) is not OaTrajectoryComparisonRequest:
        raise TypeError('expected OaTrajectoryComparisonRequest; direct output directories are retired')
    records = {'comsol_selected_trajectories.csv': request.comsol, 'simion_stdout.log': request.simion,
        'resolved_geometry.json': request.contract, 'particle_pairing/comparison_metrics.json': request.arrivals_report}
    _budget(budget_bytes)
    with ExitStack() as held:
        verify = held.enter_context(guarded_input_records(records.values()))
        report = json.loads(Path(request.arrivals_report['path']).read_text(encoding='utf-8-sig'))
        verify()
        reference = report['source_mapping_product']
        paired = dict(reference, path=str(Path(request.arrivals_report['path']).parent/PAIRED_FILENAME))
        verify_paired = held.enter_context(guarded_input_records((paired,)))
        records['particle_pairing/'+PAIRED_FILENAME] = paired
        paths = {name: Path(record['path']) for name, record in records.items()}
        def verify_all():
            verify(); verify_paired()
        trajectory = _trajectory_data(paths, reference, request.particle_ids, verify_all)
        return _publish_comparisons(artifact_store, budget_bytes, records,
            trajectory=trajectory, particle_ids=request.particle_ids)


def reanalyze_exports(request, *, artifact_store, budget_bytes):
    if type(budget_bytes) is not int or budget_bytes <= 0:
        raise ValueError('budget_bytes must be a positive integer')
    with ExitStack() as guards:
        for record in (request.diagnostic_manifest, request.flight_manifest):
            path = Path(record['path']).resolve(strict=True)
            for candidate in path.parents:
                if path.relative_to(candidate).parts[:2] == ('assets','native_stage'):
                    guards.enter_context(guard_store_manifests(ArtifactStore(candidate), [record]))
                    break
        diagnostic_path = Path(request.diagnostic_manifest['path'])
        guards.enter_context(guarded_file_identity(diagnostic_path, expected_bytes=request.diagnostic_manifest['bytes'],
            expected_sha256=request.diagnostic_manifest['sha256']))
        diagnostic_mode = json.loads(diagnostic_path.read_text(encoding='utf-8-sig')).get('mode')
        if diagnostic_mode not in (MODE, FORMAL_MODE):
            raise ValueError('recorded diagnostic mode is unsupported')
        diagnostic = guards.enter_context(guard_historical_run(request.diagnostic_manifest,
            expected_project=PROJECT, expected_mode=diagnostic_mode))
        flight_path = Path(request.flight_manifest['path'])
        guards.enter_context(guarded_file_identity(flight_path, expected_bytes=request.flight_manifest['bytes'],
            expected_sha256=request.flight_manifest['sha256']))
        flight_metadata = json.loads(flight_path.read_text(encoding='utf-8-sig'))
        if not isinstance(flight_metadata.get('mode'), str) or not flight_metadata['mode']:
            raise ValueError('recorded flight mode is missing')
        flight = guards.enter_context(guard_historical_run(request.flight_manifest,
            expected_project=PROJECT, expected_mode=flight_metadata['mode']))
        records, arrivals = select_exported_history(diagnostic, flight,
            flight_manifest=request.flight_manifest, particle_ids=request.particle_ids)
        # The old source contract lives outside the diagnostic run. Only this
        # exact manifest-bound JSON is admitted; there is no Formal lookup.
        contract = records['resolved_geometry.json']
        guards.enter_context(guarded_file_identity(Path(contract['path']), expected_bytes=contract['bytes'],
            expected_sha256=contract['sha256']))
        with guarded_input_records(records.values()) as verify:
            paths = {name: Path(record['path']) for name, record in records.items()}
            axis = _axis_data(paths, verify)
            trajectory = _trajectory_data(paths, arrivals, request.particle_ids, verify)
            return _publish_comparisons(artifact_store, budget_bytes, records, axis=axis, trajectory=trajectory,
                vector=True, particle_ids=request.particle_ids,
                source_diagnostic=request.diagnostic_manifest, source_flight=request.flight_manifest)


def _budget(value):
    if type(value) is not int or value <= 0:
        raise ValueError('budget_bytes must be a positive integer')


def _publish_comparisons(store, budget_bytes, records, *, axis=None, trajectory=None, vector=False,
                         particle_ids=(), source_diagnostic=None, source_flight=None):
    """One Store publication for either explicit science or authenticated recorded exports."""
    run_id, work = store.begin_run()
    with store.run_writer(run_id):
        try:
            with store.reserve(budget_bytes) as reservation:
                store.mark_running(run_id)
                account = store_growth_accountant(store, reservation, budget_bytes, work)
                frozen = {}
                for name, record in records.items():
                    target = work/'inputs'/name
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(record['path'], target)
                    verify_record('frozen exported diagnostic '+name, dict(record, path=str(target)))
                    frozen[name] = file_record(target, recorded_path=Path('inputs')/name)
                account(work)
                reports = {}
                for label, computation, kind in (('axis_field', axis, AXIS_KIND),
                                                  ('selected_trajectories', trajectory, TRAJECTORY_KIND)):
                    if computation is None:continue
                    frame, metrics, plot_data = computation
                    output = work/'results'/label;output.mkdir(parents=True)
                    names = (('comsol_axis_field.csv','simion_axis_field.csv','resolved_geometry.json') if kind == AXIS_KIND else
                        ('comsol_selected_trajectories.csv','simion_stdout.log','resolved_geometry.json',
                         'particle_pairing/source_mapping_particles.csv') if 'particle_pairing/source_mapping_particles.csv' in records else
                        ('comsol_selected_trajectories.csv','simion_stdout.log','resolved_geometry.json',
                         'particle_pairing/comparison_metrics.json','particle_pairing/'+PAIRED_FILENAME))
                    selected_sources = {name: records[name] for name in names}
                    report = dict(metrics, schema_version=2,
                        role='oa_axis_field_comparison' if kind == AXIS_KIND else 'oa_trajectory_comparison',
                        comparison_product=write_comparison_samples(output,frame,kind=kind,source_records=selected_sources),
                        source_input_base='publication_root',source_inputs={name:frozen[name] for name in names})
                    if kind == AXIS_KIND:
                        name='axis_field_metrics.json';plot_axis_field_comparison(plot_data,output)
                    else:
                        name='trajectory_metrics.json';plot_trajectory_comparison(plot_data,output)
                    write_json_atomic(output/name, report, allow_nan=False)
                    reports[label] = Path('results')/label/name
                    account(work)
                if vector:
                    output=work/'results/accelerator_vector_field'
                    compare_vector_sample_files(work/'inputs/comsol_accelerator_vector_field.csv',
                        work/'inputs/simion_accelerator_vector_field.csv',output=output)
                    reports['accelerator_vector_field']=Path('results/accelerator_vector_field/accelerator_vector_field_metrics.json')
                    account(work)
                summary = dict(schema_version=2, role='oa_exported_cross_solver_reanalysis', status='success',
                    source_diagnostic=source_diagnostic, source_flight=source_flight,
                    particle_ids=list(particle_ids), native_execution=False,
                    reports={name:file_record(work/path,recorded_path=path) for name,path in reports.items()},
                    claim_limit='Read-only exported-data comparison; no native replay or scientific qualification.')
                write_json_atomic(work/'summary.json',summary,allow_nan=False)
                account(work)
                _,published=store.publish_run(work,run_id=run_id)
            return dict(store_run_id=run_id,store_run_path=str(published),particle_ids=list(particle_ids),
                reports={name:str(published/path) for name,path in reports.items()},comparison_complete=True,
                scientific_status='COMPARISON_COMPLETE' if vector else 'PASS')
        except BaseException as failure:
            status=store.run_status(run_id)['execution_status']
            if status=='running':store.finish_run(run_id,'failed',reason=str(failure))
            elif status=='queued':store.set_queued_reason(run_id,str(failure))
            failure.add_note('Store run_id: '+run_id)
            raise
