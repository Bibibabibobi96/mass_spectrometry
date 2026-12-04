from __future__ import annotations

import json
import importlib.util
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest

import numpy as np

from msplatform.assembly.models.oa_tof.axial_ideal import predict_times_us
from msplatform.analysis.oa_cross_solver import comparison_metrics
from msplatform.applications.oa_longitudinal_theory import validate_longitudinal_prediction


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src/msplatform/components/single_reflection_oa_tof"


class LongitudinalPredictionValidationTests(unittest.TestCase):
    def test_public_file_report_and_cli_preserve_sources_and_both_theory_methods(self):
        # Analytic arrays author this software fixture; no native results are claimed.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            baseline = root/'baseline.json'; baseline.write_text(json.dumps(self.baseline), encoding='utf8')
            center = self.baseline['particle_source']['center_z_mm']
            positions = center + np.asarray([-.4, 0., .4])
            _, _, times = predict_times_us(self.baseline, 524., positions)
            left, right = root/'comsol.csv', root/'simion.csv'
            payload = 'Z0Mm,TofUs\n' + ''.join(f'{z:.17g},{t:.17g}\n' for z, t in zip(positions, times+.001))
            left.write_text(payload, encoding='utf8'); right.write_text(payload, encoding='utf8')
            before = {path: path.read_bytes() for path in (baseline, left, right)}
            report = validate_longitudinal_prediction(baseline, left, right, output=root/'library.json')
            self.assertEqual(report['schema_version'], 1)
            self.assertEqual(report['datasets']['comsol']['particle_count'], 3)
            self.assertAlmostEqual(report['datasets']['comsol']['new_coupled_release_to_detector_theory']
                                   ['bias_actual_minus_prediction_ns'], 1., places=6)
            command = [sys.executable, '-I', '-B', '-m', 'msplatform.cli', 'oa-longitudinal-prediction',
                '--baseline', str(baseline), '--comsol-csv', str(left), '--simion-csv', str(right)]
            result = subprocess.run(command+['--output', str(root/'cli.json')], cwd=root,
                capture_output=True, timeout=30, check=False)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertEqual(json.loads(result.stdout), report)
            self.assertEqual((root/'cli.json').read_bytes(), (root/'library.json').read_bytes())
            existing = root/'cli.json'
            original_receipt = existing.read_bytes()
            old_outputs = set(root.iterdir())
            rerun = subprocess.run(command+['--output', str(existing)], cwd=root,
                capture_output=True, timeout=30, check=False)
            self.assertEqual(rerun.returncode, 2, rerun.stdout+rerun.stderr)
            self.assertEqual(existing.read_bytes(), original_receipt)
            self.assertEqual(set(root.iterdir()), old_outputs)
            for source in (baseline, left, right):
                alias = root/('alias-'+source.name); alias.hardlink_to(source)
                with self.assertRaisesRegex(ValueError, 'aliases an original input'):
                    validate_longitudinal_prediction(baseline, left, right, output=alias)
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            left.write_text('Z0Mm,TofUs\n', encoding='utf8')
            with self.assertRaisesRegex(ValueError, 'empty'):
                validate_longitudinal_prediction(baseline, left, right, output=root/'refused.json')
            self.assertFalse((root/'refused.json').exists())

    def test_old_prediction_module_has_no_import_or_executable_entry(self):
        retired = 'msplatform.workflows.oa_tof_design.validate_longitudinal_prediction'
        self.assertIsNone(importlib.util.find_spec(retired))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.run([sys.executable, '-I', '-B', '-m', retired],
                cwd=root, capture_output=True, timeout=20, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'No module named '+retired.encode(), result.stderr)
            self.assertEqual(list(root.iterdir()), [])

    def setUp(self) -> None:
        self.baseline = json.loads(
            (PROJECT_ROOT / "config" / "baseline.json").read_text(encoding="utf-8")
        )

    def test_coupled_prediction_differs_from_local_reference_away_from_center(self) -> None:
        source = self.baseline["particle_source"]
        z = np.asarray(
            [source["center_z_mm"] - 0.4, source["center_z_mm"], source["center_z_mm"] + 0.4]
        )
        _, old, coupled = predict_times_us(self.baseline, 524.0, z)
        self.assertAlmostEqual(old[1], coupled[1], places=12)
        self.assertGreater(abs(old[0] - coupled[0]), 1.0e-4)
        self.assertGreater(abs(old[2] - coupled[2]), 1.0e-4)

    def test_identical_prediction_has_zero_error(self) -> None:
        values = np.asarray([1.0, 2.0, 4.0, 8.0])
        metrics = comparison_metrics(values, values.copy())
        self.assertEqual(metrics["absolute_rmse_ns"], 0.0)
        self.assertEqual(metrics["centered_rmse_ns"], 0.0)
        self.assertAlmostEqual(metrics["particlewise_correlation"], 1.0)



if __name__ == "__main__":
    unittest.main()
