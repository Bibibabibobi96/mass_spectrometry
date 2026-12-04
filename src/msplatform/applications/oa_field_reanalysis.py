"""Publish explicit read-only OA field reanalysis with the common ArtifactStore lifecycle."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import shutil

from msplatform.adapters.simion.field_intervention import analyze_field_intervention
from msplatform.results.oa_field_history import select_sweep_history, select_matrix_history
from msplatform.execution.native_source_guard import guard_historical_run
from msplatform.execution.owner import store_growth_accountant
from msplatform.io.manifest_records import verify_record
from msplatform.results.oa_field_diagnostic_tables import write_particle_table, write_matrix_table

_PROJECT = 'single_reflection_oa_tof_mass_analyzer'
_MODE = 'simion_field_idealization_sweep'


@contextmanager
def _guard_field_source(manifest, mode):
    path = Path(manifest['path']).resolve(strict=True)
    with ExitStack() as guards:
        for candidate in path.parents:
            try:
                relative = path.relative_to(candidate)
            except ValueError:
                continue
            if relative.parts[:2] == ('assets', 'native_stage'):
                from msplatform.storage import ArtifactStore
                from msplatform.execution.native_source_guard import guard_store_manifests
                guards.enter_context(guard_store_manifests(ArtifactStore(candidate), [manifest]))
                break
        with guard_historical_run(manifest, expected_project=_PROJECT, expected_mode=mode) as source:
            yield source


def reanalyze_sweep(request, *, artifact_store, budget_bytes: int) -> dict:
    """Publish one read-only analysis of a successful v1 diagnostic sweep.

    Cases, source population and logs come exclusively from the original
    manifest. Failed/interrupted histories are deliberately not admitted as
    complete sweeps. No vendor process, old lifecycle owner or resampling runs.
    """
    if type(budget_bytes) is not int or budget_bytes <= 0:
        raise ValueError('budget_bytes must be a positive integer')
    manifest = dict(request.source_manifest)
    detector_radius_mm = request.detector_radius_mm
    with _guard_field_source(manifest, _MODE) as source:
        count, seed, cases, records = select_sweep_history(source, manifest)
        run_id, work = artifact_store.begin_run()
        with artifact_store.run_writer(run_id):
            try:
                with artifact_store.reserve(budget_bytes) as reservation:
                    artifact_store.mark_running(run_id)
                    account = store_growth_accountant(artifact_store, reservation, budget_bytes, work)
                    frozen = {}
                    for name, record in records.items():
                        target = work/'inputs'/name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(record['path'], target)
                        frozen_record = dict(record, path=str(target))
                        verify_record('frozen diagnostic input', frozen_record)
                        frozen[name] = target
                    account(work)
                    rows, tables = [], {}
                    for case in cases:
                        frame, metrics = analyze_field_intervention(case=case,
                            log=frozen[f'logs/{case["id"]}.log'], particle_table=frozen['source.ion'],
                            particle_count=count, detector_radius_mm=detector_radius_mm)
                        result_path = work/'results'/f'{case["id"]}_particles.parquet'
                        result_path.parent.mkdir(parents=True, exist_ok=True)
                        tables['particles:'+case['id']] = dict(write_particle_table(result_path, frame),
                            path=f'results/{case["id"]}_particles.parquet')
                        rows.append(dict(case_id=case['id'], selector=case['selector'],
                            detected=metrics['Hit'], mean_tof_us=metrics['MeanTofUs'],
                            tof_std_ns=metrics['StdTofNs'], landing_max_mm=metrics['MaxHitRadiusMm'],
                            solve_seconds=None, particle_table='particles:'+case["id"]))
                        account(work)
                    summary = dict(schema_version=2, role='oa_tof_field_sweep_summary', status='success', tables=tables,
                        particle_count=count, seed=seed, detector_radius_mm=detector_radius_mm,
                        source_run_id=source.config['run_id'], source_manifest=manifest,
                        purpose='method feasibility, not precision agreement', cases=rows,
                        capability_boundary='SIMION regional Ez interventions only; no independent global Ex/Ey')
                    (work/'summary.json').write_text(json.dumps(summary, indent=2, allow_nan=False)+'\n', encoding='utf8')
                    account(work)
                    _, published = artifact_store.publish_run(work, run_id=run_id)
                return dict(store_run_id=run_id, store_run_path=str(published), cases=len(rows))
            except BaseException as failure:
                status = artifact_store.run_status(run_id)['execution_status']
                if status == 'running':
                    artifact_store.finish_run(run_id, 'failed', reason=str(failure))
                elif status == 'queued':
                    artifact_store.set_queued_reason(run_id, str(failure))
                failure.add_note('Store run_id: ' + run_id)
                raise



def reanalyze_matrix(request, *, artifact_store, budget_bytes: int) -> dict:
    """Publish the original 24-case matrix from one sealed successful source."""
    from msplatform.analysis.detector_census import analyze_detector_census
    from msplatform.adapters.simion.detector_census import read_detector_census
    from msplatform.contracts.field_intervention import IDEAL_MATRIX_CASES
    if type(budget_bytes) is not int or budget_bytes <= 0:
        raise ValueError('budget_bytes must be a positive integer')
    manifest = dict(request.source_manifest)
    detector_radius_mm = request.detector_radius_mm
    with _guard_field_source(manifest, 'simion_ideal_field_matrix') as source:
        count, seed, records = select_matrix_history(source, manifest)
        run_id, work = artifact_store.begin_run()
        with artifact_store.run_writer(run_id):
            try:
                with artifact_store.reserve(budget_bytes) as reservation:
                    artifact_store.mark_running(run_id)
                    account = store_growth_accountant(artifact_store, reservation, budget_bytes, work)
                    frozen = {}
                    for name, record in records.items():
                        target = work/'inputs'/name
                        target.parent.mkdir(parents=True, exist_ok=True)
                        shutil.copyfile(record['path'], target)
                        verify_record('frozen ideal-field matrix input', dict(record, path=str(target)))
                        frozen[name] = target
                    account(work)
                    rows, tables = [], {}
                    for distribution, mode, _ in IDEAL_MATRIX_CASES:
                        stem = f'{distribution}__{mode}'
                        initial, crossings = read_detector_census(
                            frozen[f'logs/{stem}.log'], frozen[f'ions_{distribution}.ion'],
                            allow_incomplete_census=False)
                        frame, metrics = analyze_detector_census(
                            initial, crossings, log_path=frozen[f'logs/{stem}.log'],
                            ion_path=frozen[f'ions_{distribution}.ion'],
                            mode=mode, distribution=distribution,
                            detector_radius_mm=detector_radius_mm, allow_incomplete_census=False)
                        if metrics['Emitted'] != count:
                            raise ValueError('Diagnostic source particle count differs from its frozen run control.')
                        result = work/'results'/f'{stem}_particles.parquet'
                        result.parent.mkdir(parents=True, exist_ok=True)
                        tables['particles:'+stem] = dict(write_particle_table(result, frame),
                            path=f'results/{stem}_particles.parquet')
                        rows.append(metrics)
                        account(work)
                    matrix_path = work/'results/ideal_field_matrix_summary.parquet'
                    tables['matrix'] = dict(write_matrix_table(matrix_path, rows),
                        path='results/ideal_field_matrix_summary.parquet')
                    summary = dict(schema_version=2, role='oa_tof_ideal_field_matrix_summary',
                        status='success', cases=len(rows), tables=tables,
                        source_run_id=source.config['run_id'], source_manifest=manifest,
                        particle_count=count, seed=seed, analysis_only=True)
                    (work/'summary.json').write_text(json.dumps(summary, indent=2, allow_nan=False)+'\n', encoding='utf8')
                    account(work)
                    _, published = artifact_store.publish_run(work, run_id=run_id)
                return dict(store_run_id=run_id, store_run_path=str(published), cases=len(rows))
            except BaseException as failure:
                status = artifact_store.run_status(run_id)['execution_status']
                if status == 'running':
                    artifact_store.finish_run(run_id, 'failed', reason=str(failure))
                elif status == 'queued':
                    artifact_store.set_queued_reason(run_id, str(failure))
                failure.add_note('Store run_id: ' + run_id)
                raise
