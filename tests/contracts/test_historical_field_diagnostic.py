"""Historical field sweep Store analysis from authenticated inert records."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.adapters.simion.native_completion import retention_api
from msplatform.execution.manifest_publication import publish_run_manifest
from msplatform.storage.store import ArtifactStore
from msplatform.compute.oa_field_reanalysis import (
    OaFieldSweepReanalysisRequest, OaIdealFieldMatrixReanalysisRequest,
    reanalyze_oa_field_sweep, reanalyze_oa_ideal_field_matrix,
)
from msplatform.io.manifest_records import file_record
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_ideal_field_diagnostic_runner import (
    CASES, source_fixture, sweep_source_fixture,
)


def sealed_sweep(root):
    source, _ = sweep_source_fixture(root)
    def event(index, radius):
        return f'TRACE: detector_crossing ion={index} t={index + 1} x=1 y=2 z=3 r={radius} zmax=4\n'
    (source/'logs/actual.log').write_text(event(1, 1) + event(2, 45), encoding='utf8')
    (source/'logs/ideal.log').write_text(event(1, 42) + event(2, 45), encoding='utf8')
    (source/'run_manifest.json').unlink()
    outputs = [source/'logs/actual.log', source/'logs/ideal.log', source/'simion/oatof_N2.ion']
    publish_run_manifest(source/'run_config.json', 'success', output_paths=outputs, retention_api=retention_api)
    return source


@unittest.skipUnless(__import__('os').name == 'nt', 'Windows historical OS guard required')
class HistoricalFieldDiagnosticTests(unittest.TestCase):
    def test_matrix_24_cases_use_their_own_mother_cohorts_and_store_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = source_fixture(root)
            outputs = []
            for case in CASES:
                log = source/'logs'/f'{case}.log'
                log.write_text('TRACE: detector_crossing ion=1 t=2 x=1 y=2 z=3 r=1 zmax=4\n'
                               'TRACE: detector_crossing ion=2 t=3 x=1 y=2 z=3 r=2 zmax=4\n', encoding='utf8')
                outputs.append(log)
            outputs.extend(source/'simion'/f'ions_{name}_N2.ion' for name in ('all','z_only','xy_only','energy_only'))
            (source/'run_manifest.json').unlink()
            publish_run_manifest(source/'run_config.json', 'success', output_paths=outputs, retention_api=retention_api)
            before = {path: path.read_bytes() for path in source.rglob('*') if path.is_file()}
            store = ArtifactStore(root/'matrix-store')
            result = reanalyze_oa_ideal_field_matrix(OaIdealFieldMatrixReanalysisRequest(file_record(source/'run_manifest.json')), artifact_store=store, budget_bytes=16*1024*1024)
            self.assertEqual(result['cases'], 24)
            run = store.inspect_run(result['store_run_id'])
            summary = json.loads((run/'summary.json').read_text(encoding='utf8'))
            self.assertEqual((summary['particle_count'], summary['seed']), (2, 17))
            self.assertTrue(summary['analysis_only'])
            from msplatform.results.oa_field_diagnostic_tables import open_report_table
            with open_report_table(file_record(run/'summary.json'), 'matrix') as (_, batches):
                rows = [row for batch in batches for row in batch.to_pylist()]
            self.assertEqual(len(rows), 24)
            self.assertEqual({row['Distribution'] for row in rows}, {'all','z_only','xy_only','energy_only'})
            self.assertTrue(all(row['Emitted'] == 2 and row['Hit'] == 2 for row in rows))
            with open_report_table(file_record(run/'summary.json'), 'particles:all__actual', batch_size=1) as (_, batches):
                particles = [row for batch in batches for row in batch.to_pylist()]
            self.assertEqual([row['Ion'] for row in particles], [1, 2])
            self.assertTrue(all(row['Hit'] for row in particles))
            with self.assertRaises(ValueError):
                with open_report_table(file_record(run/'summary.json'), 'missing'):
                    pass
            bad = dict(file_record(run/'summary.json'), sha256='0'*64)
            with self.assertRaises((ValueError, AssertionError)):
                with open_report_table(bad, 'matrix'):
                    pass
            self.assertFalse(list((run/'results').glob('*.csv')))
            selected = run/'results/all__actual_particles.parquet'
            selected.write_bytes(selected.read_bytes() + b'tamper')
            with self.assertRaises((ValueError, AssertionError)):
                with open_report_table(file_record(run/'summary.json'), 'particles:all__actual'):
                    pass
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            self.assertFalse([path for path in run.rglob('*') if path.suffix.lower() in ('.pa', '.pa0', '.pa1', '.pa#')])

    def test_matrix_missing_case_fails_without_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = source_fixture(root)
            (source/'logs'/f'{CASES[0]}.log').unlink()
            store = ArtifactStore(root/'matrix-store')
            with self.assertRaises((ValueError, FileNotFoundError)):
                reanalyze_oa_ideal_field_matrix(OaIdealFieldMatrixReanalysisRequest(file_record(source/'run_manifest.json')), artifact_store=store, budget_bytes=16*1024*1024)
            with store._db() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM runs').fetchone()[0], 0)

    def test_store_cold_read_same_cohort_zero_hit_and_source_immutable(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = sealed_sweep(root)
            before = {str(p.relative_to(source)): p.read_bytes() for p in source.rglob('*') if p.is_file()}
            store = ArtifactStore(root/'new-store')
            import shutil
            original = shutil.copyfile
            blocked = []
            def copy_while_guarded(origin, target, *args, **kwargs):
                if Path(origin).name == 'actual.log':
                    with self.assertRaises(PermissionError):
                        Path(origin).unlink()
                    blocked.append(True)
                return original(origin, target, *args, **kwargs)
            with patch('msplatform.applications.oa_field_reanalysis.shutil.copyfile', side_effect=copy_while_guarded):
                result = reanalyze_oa_field_sweep(OaFieldSweepReanalysisRequest(file_record(source/'run_manifest.json')), artifact_store=store, budget_bytes=4*1024*1024)
            self.assertEqual(blocked, [True])
            run = ArtifactStore(root/'new-store').inspect_run(result['store_run_id'])
            summary = json.loads((run/'summary.json').read_text(encoding='utf8'))
            self.assertNotIn('formal_eligible', summary)
            self.assertEqual([(x['case_id'], x['detected']) for x in summary['cases']], [('actual', 1), ('ideal', 0)])
            self.assertIsNone(summary['cases'][1]['mean_tof_us'])
            self.assertIsNone(summary['cases'][1]['tof_std_ns'])
            self.assertIsNone(summary['cases'][1]['solve_seconds'])
            self.assertEqual((run/'inputs/source.ion').read_bytes(), (source/'simion/oatof_N2.ion').read_bytes())
            self.assertEqual((run/'inputs/source_run_manifest.json').read_bytes(), (source/'run_manifest.json').read_bytes())
            self.assertEqual((run/'inputs/source_run_config.json').read_bytes(), (source/'run_config.json').read_bytes())
            self.assertEqual(before, {str(p.relative_to(source)): p.read_bytes() for p in source.rglob('*') if p.is_file()})
            with store._db() as db:
                self.assertEqual(db.execute('SELECT COUNT(*) FROM reservations').fetchone()[0], 0)

    def test_source_count_mismatch_is_rejected_without_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = sealed_sweep(root)
            ion = source/'simion/oatof_N2.ion'
            ion.write_text('0,524,1,0,0,0,0,0,5,1,0\n', encoding='utf8')
            for case in ('actual', 'ideal'):
                log = source/'logs'/f'{case}.log'
                log.write_text('TRACE: detector_crossing ion=1 t=2 x=1 y=2 z=3 r=1 zmax=4\n', encoding='utf8')
            (source/'run_manifest.json').unlink()
            publish_run_manifest(source/'run_config.json', 'success',
                output_paths=[source/'logs/actual.log', source/'logs/ideal.log', ion], retention_api=retention_api)
            store = ArtifactStore(root/'new-store')
            with self.assertRaisesRegex(ValueError, 'particle count differs'):
                reanalyze_oa_field_sweep(OaFieldSweepReanalysisRequest(file_record(source/'run_manifest.json')), artifact_store=store, budget_bytes=4*1024*1024)
            with store._db() as db:
                self.assertEqual(db.execute('SELECT status FROM run_execution').fetchone()[0], 'failed')
                self.assertEqual(db.execute('SELECT COUNT(*) FROM runs').fetchone()[0], 0)

    def test_budget_exhaustion_is_failed_not_published(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = sealed_sweep(root)
            before = {str(p.relative_to(source)): p.read_bytes() for p in source.rglob('*') if p.is_file()}
            store = ArtifactStore(root/'new-store')
            with self.assertRaisesRegex(ValueError, 'growth exceeds reserved budget'):
                reanalyze_oa_field_sweep(OaFieldSweepReanalysisRequest(file_record(source/'run_manifest.json')), artifact_store=store, budget_bytes=1)
            with store._db() as db:
                self.assertEqual(db.execute('SELECT status FROM run_execution').fetchone()[0], 'failed')
                self.assertEqual(db.execute('SELECT COUNT(*) FROM runs').fetchone()[0], 0)
                self.assertEqual(db.execute('SELECT COUNT(*) FROM reservations').fetchone()[0], 0)
            self.assertEqual(before, {str(p.relative_to(source)): p.read_bytes() for p in source.rglob('*') if p.is_file()})

    def test_interrupted_and_failed_render_preserve_source_without_publication(self):
        for error, status in ((KeyboardInterrupt('stop'), 'cancelled'), (RuntimeError('render failed'), 'failed')):
            with self.subTest(status=status), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = sealed_sweep(root)
                manifest = source/'run_manifest.json'
                before = {p: p.read_bytes() for p in source.rglob('*') if p.is_file()}
                store = ArtifactStore(root/'new-store')
                with patch('msplatform.applications.oa_field_reanalysis.analyze_field_intervention', side_effect=error):
                    with self.assertRaises(type(error)) as failure:
                        reanalyze_oa_field_sweep(
                            OaFieldSweepReanalysisRequest(file_record(manifest)),
                            artifact_store=store, budget_bytes=4*1024*1024,
                        )
                self.assertIs(failure.exception, error)
                self.assertTrue(any(note.startswith('Store run_id: ') for note in error.__notes__))
                with store._db() as db:
                    self.assertEqual(db.execute('SELECT status FROM run_execution').fetchone()[0], status)
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM runs').fetchone()[0], 0)
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM reservations').fetchone()[0], 0)
                self.assertEqual(before, {p: p.read_bytes() for p in before})

    def test_unsealed_or_tampered_input_never_publishes(self):
        for condition in ('failed', 'interrupted', 'tampered', 'missing'):
            with self.subTest(condition=condition), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                source = sealed_sweep(root)
                manifest = source/'run_manifest.json'
                if condition in ('failed', 'interrupted'):
                    payload = json.loads(manifest.read_text(encoding='utf8'))
                    payload['status'] = condition
                    manifest.write_text(json.dumps(payload), encoding='utf8')
                elif condition == 'tampered':
                    (source/'logs/actual.log').write_text('tampered', encoding='utf8')
                else:
                    (source/'logs/actual.log').unlink()
                before = {str(p.relative_to(source)): p.read_bytes() for p in source.rglob('*') if p.is_file()}
                store = ArtifactStore(root/'new-store')
                with self.assertRaises((ValueError, FileNotFoundError)):
                    reanalyze_oa_field_sweep(OaFieldSweepReanalysisRequest(file_record(manifest)), artifact_store=store, budget_bytes=4*1024*1024)
                self.assertEqual(before, {str(p.relative_to(source)): p.read_bytes() for p in source.rglob('*') if p.is_file()})
                with store._db() as db:
                    self.assertEqual(db.execute('SELECT COUNT(*) FROM runs').fetchone()[0], 0)
