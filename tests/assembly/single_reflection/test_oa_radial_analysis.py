"""Cold-read current radial tables and preserve historical CSV semantics."""
import copy
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.applications import oa_radial_analysis
from msplatform.io.manifest_records import file_record
from msplatform.results.oa_radial_particles import open_particles
from tests.test_support.retirement import module_is_retired
from msplatform.results.radial_detector_csv import read_hit_tof_us
from msplatform.results.oa_radial_history import (
    ANALYSIS_ONLY_SOURCES, HISTORICAL_ANALYSIS_ONLY_SOURCES, _same_flight_dependencies,
)


class RadialOutcomeTests(unittest.TestCase):
    def test_historical_csv_retains_exact_hit_predicate_and_row_order(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'particles.csv'
            path.write_text('\ufeffHit,TofUs\ntrue,3\nTRUE,1\nTrue,2\n1,99\nyes,98\n true,97\nfalse,96\n', encoding='utf-8')
            self.assertEqual(read_hit_tof_us(path), [3., 1., 2.])

    def test_same_actual_analysis_on_fresh_and_reused_completed_native_data(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            fresh_root, reused_root = root / 'fresh', root / 'reused'
            for case_root in (fresh_root, reused_root):
                (case_root / 'results').mkdir(parents=True)
            ion, log = root / 'source.ion', root / 'native.log'
            ion.write_text('0,524,1,0,0,0,0,0,5,1,0\n' * 6, encoding='ascii')
            log.write_text(''.join(f'TRACE: detector_crossing ion={i} t={t} x=0 y=0 z=4 r={r} zmax=4\n'
                for i, t, r in ((1,9.,0.), (2,9.5,0.), (3,10.,0.), (4,10.5,0.), (5,11.,0.), (6,12.,41.))), encoding='utf-8')
            case = dict(case_root=fresh_root, case_id='case', run_id='run', context_sha256='original')
            source_bytes = {path: path.read_bytes() for path in (ion, log)}
            with patch('subprocess.Popen', side_effect=AssertionError('no process')):
                fresh = oa_radial_analysis.analyze_flight(case, 'actual', log, ion, 6, 1., False, {})
                table = Path(fresh['particle_table']['path'])
                fresh_summary = fresh_root / 'results/actual_summary.json'
                original = {path: path.read_bytes() for path in (table, fresh_summary)}
                with self.assertRaises(FileExistsError):
                    oa_radial_analysis.analyze_flight(case, 'actual', log, ion, 6, 1., True, {})
                reused = oa_radial_analysis.analyze_flight(dict(case, case_root=reused_root),
                                                           'actual', log, ion, 6, 1., True, {})
            self.assertEqual(original, {path: path.read_bytes() for path in original})
            self.assertEqual(source_bytes, {path: path.read_bytes() for path in source_bytes})
            self.assertEqual(fresh['diagnostics']['HitParticleIds'], [1,2,3,4,5])
            self.assertEqual(fresh['diagnostics']['TofTimeReference'], 'particle_birth')
            self.assertFalse(fresh['diagnostics']['ResolutionClaim'])
            self.assertEqual(fresh['canonical_peak_metrics'], reused['canonical_peak_metrics'])
            self.assertEqual(fresh['diagnostics'], reused['diagnostics'])
            self.assertTrue(reused['flight_reused_from_interrupted_run'])
            self.assertEqual(fresh['particle_table']['sha256'], reused['particle_table']['sha256'])
            self.assertEqual(list(fresh_root.rglob('*.csv')) + list(reused_root.rglob('*.csv')), [])
            reused_summary = reused_root / 'results/actual_summary.json'
            self.assertEqual(json.loads(reused_summary.read_text(encoding='utf-8')), reused)
            with open_particles(file_record(reused_summary), batch_size=2) as (_, batches):
                rows = [row for batch in batches for row in batch.to_pylist()]
            self.assertEqual([row['Ion'] for row in rows], [1,2,3,4,5,6])
            self.assertEqual([row['TofUs'] for row in rows if row['Hit']], [9.,9.5,10.,10.5,11.])

    def test_actual_sources_are_frozen_and_history_does_not_exempt_native_driver(self):
        from msplatform.applications import oa_radial
        current = {'src/msplatform/applications/oa_radial_analysis.py', 'src/msplatform/results/oa_radial_particles.py'}
        self.assertTrue(current <= set(oa_radial.EXTRA_SOURCE_IDS))
        self.assertTrue(current <= ANALYSIS_ONLY_SOURCES)
        self.assertFalse(current & HISTORICAL_ANALYSIS_ONLY_SOURCES)
        old = 'src/msplatform/workflows/oa_tof_design/radial_analysis.py'
        self.assertIn(old, HISTORICAL_ANALYSIS_ONLY_SOURCES)
        self.assertNotIn(old, oa_radial.EXTRA_SOURCE_IDS)
        self.assertNotIn(old, ANALYSIS_ONLY_SOURCES)
        driver = 'src/msplatform/applications/oa_radial.py'
        self.assertNotIn(driver, ANALYSIS_ONLY_SOURCES | HISTORICAL_ANALYSIS_ONLY_SOURCES)
        original = dict(science='original', sources={driver:'A', **{key:'A' for key in current}})
        changed = copy.deepcopy(original)
        changed['sources'].update({key:'B' for key in current})
        self.assertTrue(_same_flight_dependencies(changed, original))
        historical = dict(science='original', sources={driver:'A', old:'old exact source'})
        self.assertTrue(_same_flight_dependencies(original, historical))
        self.assertTrue(_same_flight_dependencies(historical, original))
        changed['sources'][driver]='B'
        self.assertFalse(_same_flight_dependencies(changed, original))
        self.assertTrue(module_is_retired('msplatform.workflows.oa_tof_design.radial_analysis'))


if __name__ == '__main__':
    unittest.main()
