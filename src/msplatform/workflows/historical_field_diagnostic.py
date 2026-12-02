"""Analyze a sealed historical field sweep without its former run owner."""
from __future__ import annotations

import csv
from contextlib import ExitStack, contextmanager
import json
from pathlib import Path
import shutil

from msplatform.backends.simion.field_intervention import analyze_field_intervention, resolve_field_selector
from msplatform.execution.native_source_guard import guard_historical_run
from msplatform.execution.owner import store_growth_accountant
from msplatform.io.manifest_records import file_record, verify_record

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


def analyze_recorded_field_sweep(*, source_manifest: Path, artifact_store, budget_bytes: int,
                                 detector_radius_mm: float = 40.0) -> dict:
    """Publish one read-only analysis of a successful v1 diagnostic sweep.

    Cases, source population and logs come exclusively from the original
    manifest. Failed/interrupted histories are deliberately not admitted as
    complete sweeps. No vendor process, old lifecycle owner or resampling runs.
    """
    if type(budget_bytes) is not int or budget_bytes <= 0:
        raise ValueError('budget_bytes must be a positive integer')
    manifest = file_record(Path(source_manifest).resolve(strict=True), 'required_evidence')
    with _guard_field_source(manifest, _MODE) as source:
        count = source.config.get('particle_count')
        seed = source.config.get('seed')
        if type(count) is not int or count < 1 or type(seed) is not int:
            raise ValueError('historical diagnostic count or seed differs')
        config_record = source.input('case_config')
        config = json.loads(Path(config_record['path']).read_text(encoding='utf-8-sig'))
        cases = config.get('cases')
        if not isinstance(cases, list) or not cases:
            raise ValueError('historical diagnostic cases are missing')
        ids = []
        for case in cases:
            if not isinstance(case, dict):
                raise ValueError('historical diagnostic case is malformed')
            name = case.get('id')
            if (not isinstance(name, str) or not name.isascii()
                    or not name.replace('_', '').isalnum() or name in ids):
                raise ValueError('historical diagnostic case identity differs')
            resolve_field_selector(case.get('selector'))
            ids.append(name)
        records = {'case_config.json': config_record,
                   'source_run_manifest.json': manifest,
                   'source_run_config.json': dict(source.manifest['run_config'],
                                                  path=str(source.root/'run_config.json')),
                   'source.ion': source.output(f'simion/oatof_N{count}.ion')}
        layout = source.config.get('case_log_layout')
        if 'case_log_layout' not in source.config:
            records.update({f'logs/{name}.log': source.output(f'logs/{name}.log') for name in ids})
        elif layout == 'run_session_operations_v1':
            records.update({f'logs/{name}.log': source.output(f'logs/operation_{ordinal:04d}.stdout.log')
                            for ordinal, name in enumerate(ids, start=1)})
        else:
            raise ValueError('historical field sweep case log layout differs')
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
                    rows = []
                    for case in cases:
                        frame, metrics = analyze_field_intervention(case=case,
                            log=frozen[f'logs/{case["id"]}.log'], particle_table=frozen['source.ion'],
                            particle_count=count, detector_radius_mm=detector_radius_mm)
                        result_path = work/'results'/f'{case["id"]}_particles.csv'
                        result_path.parent.mkdir(parents=True, exist_ok=True)
                        frame.to_csv(result_path, index=False)
                        rows.append(dict(case_id=case['id'], selector=case['selector'],
                            detected=metrics['Hit'], mean_tof_us=metrics['MeanTofUs'],
                            tof_std_ns=metrics['StdTofNs'], landing_max_mm=metrics['MaxHitRadiusMm'],
                            solve_seconds=None, particle_csv=f'results/{case["id"]}_particles.csv'))
                        account(work)
                    summary = dict(schema_version=1, status='success',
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



def analyze_recorded_ideal_field_matrix(*, source_manifest: Path, artifact_store, budget_bytes: int,
                                        detector_radius_mm: float = 40.0) -> dict:
    """Publish the original 24-case matrix from one sealed successful source."""
    from msplatform.analysis.detector_census import analyze_detector_census
    from msplatform.adapters.simion.detector_census import read_detector_census
    from msplatform.contracts.field_intervention import IDEAL_MATRIX_CASES, IDEAL_MATRIX_DISTRIBUTIONS
    if type(budget_bytes) is not int or budget_bytes <= 0:
        raise ValueError('budget_bytes must be a positive integer')
    manifest = file_record(Path(source_manifest).resolve(strict=True), 'required_evidence')
    with _guard_field_source(manifest, 'simion_ideal_field_matrix') as source:
        count, seed = source.config.get('particles'), source.config.get('seed')
        if type(count) is not int or count < 1 or type(seed) is not int:
            raise ValueError('historical ideal-field matrix count or seed differs')
        records = {'source_run_manifest.json': manifest,
                   'source_run_config.json': dict(source.manifest['run_config'],
                                                  path=str(source.root/'run_config.json'))}
        for distribution, *_ in IDEAL_MATRIX_DISTRIBUTIONS:
            records[f'ions_{distribution}.ion'] = source.output(f'simion/ions_{distribution}_N{count}.ion')
        for distribution, mode, _ in IDEAL_MATRIX_CASES:
            records[f'logs/{distribution}__{mode}.log'] = source.output(f'logs/{distribution}__{mode}.log')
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
                    rows = []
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
                        result = work/'results'/f'{stem}_particles.csv'
                        result.parent.mkdir(parents=True, exist_ok=True)
                        frame.to_csv(result, index=False)
                        rows.append(metrics)
                        account(work)
                    summary_csv = work/'results/ideal_field_matrix_summary.csv'
                    with summary_csv.open('w', encoding='utf8', newline='') as stream:
                        writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                        writer.writeheader()
                        writer.writerows(rows)
                    summary = dict(schema_version=1, role='oa_tof_ideal_field_matrix_summary',
                        status='success', cases=len(rows), results='results/ideal_field_matrix_summary.csv',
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


def main() -> None:
    import argparse
    from msplatform.storage import ArtifactStore
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--source-manifest', required=True, type=Path)
    parser.add_argument('--store-root', required=True, type=Path)
    parser.add_argument('--budget-bytes', required=True, type=int)
    parser.add_argument('--matrix', action='store_true')
    parser.add_argument('--detector-radius-mm', type=float, default=40.0)
    args = parser.parse_args()
    function = analyze_recorded_ideal_field_matrix if args.matrix else analyze_recorded_field_sweep
    result = function(source_manifest=args.source_manifest, artifact_store=ArtifactStore(args.store_root),
                      budget_bytes=args.budget_bytes, detector_radius_mm=args.detector_radius_mm)
    print(f"HISTORICAL_FIELD_DIAGNOSTIC=PASS CASES={result['cases']} STORE_RUN_ID={result['store_run_id']}")


if __name__ == '__main__':
    main()
