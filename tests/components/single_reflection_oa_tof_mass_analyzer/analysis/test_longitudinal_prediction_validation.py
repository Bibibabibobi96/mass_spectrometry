from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path
import unittest

import numpy as np

from tests.test_support.retirement import module_is_retired

from msplatform.assembly.models.oa_tof.accelerator_reflectron import predict_times_us
from msplatform.analysis.oa_cross_solver import comparison_metrics


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src/msplatform/components/single_reflection_oa_tof"


class LongitudinalPredictionValidationTests(unittest.TestCase):
    def test_independent_theories_against_particlewise_observations(self):
        center = self.baseline["particle_source"]["center_z_mm"]
        positions = center + np.asarray([-.4, 0., .4])
        _, old, coupled = predict_times_us(self.baseline, 524., positions)
        # Compare the same synthetic recorded observations against both theories.
        observations = coupled + .001
        coupled_metrics = comparison_metrics(observations, coupled)
        local_metrics = comparison_metrics(observations, old)
        self.assertAlmostEqual(coupled_metrics["bias_actual_minus_prediction_ns"], 1., places=6)
        self.assertAlmostEqual(coupled_metrics["absolute_rmse_ns"], 1., places=6)
        self.assertAlmostEqual(coupled_metrics["centered_rmse_ns"], 0., places=6)
        self.assertGreater(local_metrics["centered_rmse_ns"], 0.1)

    def test_old_csv_command_is_rejected_without_writing(self):
        from msplatform.applications import oa_longitudinal_theory

        self.assertFalse(hasattr(oa_longitudinal_theory, "validate_longitudinal_prediction"))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            baseline = root / "baseline.json"
            baseline.write_text(json.dumps(self.baseline), encoding="utf-8")
            left, right = root / "comsol.csv", root / "simion.csv"
            payload = "Z0Mm,TofUs\n1,2\n"
            left.write_text(payload, encoding="utf-8")
            right.write_text(payload, encoding="utf-8")
            before = {path.name: path.read_bytes() for path in root.iterdir()}
            cmd = [sys.executable, "-I", "-B", "-m", "msplatform.cli"]
            result = subprocess.run(cmd + ["oa-longitudinal-prediction",
                "--baseline", str(baseline), "--comsol-csv", str(left),
                "--simion-csv", str(right), "--output", str(root / "retired.json")],
                cwd=root, capture_output=True, timeout=30, check=False)
            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
            self.assertIn(b"invalid choice: 'oa-longitudinal-prediction'", result.stderr)
            for active in ("oa-longitudinal-closure", "oa-axial-ideal-closure"):
                result = subprocess.run(cmd + [active, "--help"], cwd=root,
                    capture_output=True, timeout=30, check=False)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual({path.name: path.read_bytes() for path in root.iterdir()}, before)

    def test_old_prediction_module_has_no_import_or_executable_entry(self):
        retired = 'msplatform.workflows.oa_tof_design.validate_longitudinal_prediction'
        self.assertTrue(module_is_retired(retired))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.run([sys.executable, '-I', '-B', '-m', retired],
                cwd=root, capture_output=True, timeout=20, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'No module named', result.stderr)
            self.assertIn(b'msplatform.workflows', result.stderr)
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
