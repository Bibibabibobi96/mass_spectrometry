"""COMSOL recorded mass-scan analysis and private frozen transport without native/managed work."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from msplatform.applications.rf_mass_filter_evaluation import analyze_comsol_scan, write_comsol_evaluation


PROJECT = Path(__file__).resolve().parents[4]/'src/msplatform/components/rf_multipole'


def recorded_scan(root: Path, *, transmitted: bool = True) -> tuple[Path, Path, list[Path]]:
    """Construct small explicit summary exports, never a native solver result claim."""
    root.mkdir(parents=True, exist_ok=True)
    mode_path = root/'mode.json'
    shutil.copyfile(PROJECT/'config/modes/quadrupole_mass_filter_reference.json', mode_path)
    mode = json.loads(mode_path.read_text())
    cases, summaries = [], []
    for mass, transmission in zip(mode['mass_scan_spec']['paired_source_masses_Th'],
                                   [0.0, 0.2, 0.92, 1.0, 0.72, 0.24, 0.04] if transmitted else [0]*7):
        summary = root/f'mass_{mass:g}.json'
        summary.write_text(json.dumps(dict(mode='mass_filter_reference', mass_Th=mass,
            particles=100, hits=round(100*transmission), transmission=transmission)), encoding='utf-8')
        summaries.append(summary)
        cases.append(dict(solver_summary=str(summary)))
    scan = root/'scan.json'
    scan.write_text(json.dumps(dict(cases=cases)), encoding='utf-8')
    return scan, mode_path, summaries


class ComsolMassFilterEvaluationTests(unittest.TestCase):
    def test_case_mode_grid_and_nonfinite_observations_keep_original_failure(self):
        with tempfile.TemporaryDirectory() as temporary:
            scan, mode, summaries = recorded_scan(Path(temporary))
            original = summaries[0].read_bytes()
            document = json.loads(original)
            for key, value, message in (('mode', 'MASS_FILTER_REFERENCE', 'case mode differs'),
                                        ('mass_Th', 1.0, 'mass cases differ'),
                                        ('transmission', float('nan'), 'finite')):
                summaries[0].write_text(json.dumps(dict(document, **{key: value})))
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, message):
                    analyze_comsol_scan(scan, mode)
                summaries[0].write_bytes(original)

    def test_report_aliases_preserve_scan_mode_and_case_exports(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            scan, mode, summaries = recorded_scan(root)
            inputs = [scan, mode, *summaries]
            before = {path: path.read_bytes() for path in inputs}
            for output in (scan, root/'unused/../scan.json', mode, summaries[0]):
                with self.subTest(output=output), self.assertRaisesRegex(ValueError, 'aliases'):
                    write_comsol_evaluation(scan, mode, output, root/'metrics.json')
            link = root/'linked.json'
            os.link(summaries[0], link)
            with self.assertRaisesRegex(ValueError, 'aliases'):
                write_comsol_evaluation(scan, mode, root/'response.csv', link)
            with self.assertRaisesRegex(ValueError, 'aliases'):
                write_comsol_evaluation(scan, mode, root/'same.json', root/'same.json')
            self.assertTrue(all(path.read_bytes() == data for path, data in before.items()))
            self.assertFalse((root/'response.csv').exists())

    def test_offcheckout_worker_preserves_functional_pass_fail_and_retired_entry_absence(self):
        repo = PROJECT.parents[3]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            package = root/'installed'
            shutil.copytree(repo/'src/msplatform', package/'msplatform', ignore=shutil.ignore_patterns('__pycache__', '*.pyc'))
            code = r'''
import os,runpy,sys
from pathlib import Path
package=Path(sys.argv[1]);author=Path(sys.argv[2]);module=sys.argv[3]
def deny(event,args):
 if event=='open' and args and isinstance(args[0],(str,bytes)) and Path(os.fsdecode(args[0])).resolve().is_relative_to(author):raise AssertionError('author source opened')
sys.addaudithook(deny);sys.path.insert(0,str(package));sys.argv=[module,*sys.argv[4:]]
runpy.run_module(module,run_name='__main__')
'''
            for passed in (True, False):
                case_root = root/str(passed)
                scan, mode, _ = recorded_scan(case_root, transmitted=passed)
                response, metrics = case_root/'response.parquet', case_root/'metrics.json'
                args = ['--scan-config', str(scan), '--mode', str(mode), '--response', str(response), '--metrics', str(metrics)]
                result = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(package), str(repo/'src'),
                    'msplatform.applications._rf_mass_filter_evaluation_worker', *args], cwd=root,
                    capture_output=True, text=True, timeout=30)
                self.assertEqual(result.returncode, 0 if passed else 1, result.stderr)
                self.assertIn('COMSOL_MASS_FILTER_FUNCTIONAL='+('PASS' if passed else 'FAIL'),
                              result.stdout if passed else result.stderr)
                self.assertEqual(json.loads(metrics.read_text())['status'], 'PASS' if passed else 'FAIL')
                self.assertTrue(response.is_file())
            negative = subprocess.run([sys.executable, '-I', '-B', '-c', code, str(package), str(repo/'src'),
                'msplatform.workflows.rf_mass_filter.evaluate_comsol', '--help'], cwd=root,
                capture_output=True, text=True, timeout=30)
            self.assertEqual(negative.returncode, 1)
            self.assertIn('No module named', negative.stderr)
