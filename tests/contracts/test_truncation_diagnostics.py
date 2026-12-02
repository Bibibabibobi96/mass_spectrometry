"""Software-only direct paired truncation calculation and retired-entry checks."""
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from msplatform.analysis.peak_metrics import AnalysisSettings
from msplatform.analysis.oa_truncation import _family_masks, _evaluate_policy
from msplatform.applications.oa_truncation import analyze_truncation
from msplatform.io.file_identity import file_sha256


class TruncationDiagnosticsTests(unittest.TestCase):
    def test_explicit_geometry_preserves_science_hashes_and_distinct_outputs(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            geometry = root/'geometry.json'
            geometry.write_text(json.dumps({'particle_source': {'center_z_mm': 9.0},
                'coordinate_convention': {'detector_x': 123.0}}), encoding='utf8')
            settings = root/'settings.json'
            settings.write_text(json.dumps({'schema_version': 1, 'role': 'oa_tof_truncation_settings',
                'truncation_diagnostic': {'bootstrap_resamples': 2, 'bootstrap_seed': 7,
                    'energy_windows_ev': [[0, 10]], 'active_radius_limits_mm': [5],
                    'source_z_widths_mm': [2]}}), encoding='utf8')
            left, right = root/'left.csv', root/'right.csv'
            rng = np.random.default_rng(42)
            frame = pd.DataFrame({'particle_id': np.arange(1, 31),
                'tof_us': 70 + rng.normal(0, .001, 30), 'initial_x_mm': 0.,
                'initial_y_mm': 0., 'initial_z_mm': 9., 'initial_energy_eV': 5.,
                'detector_x_mm': 123., 'detector_y_mm': 0., 'Hit': True})
            frame.to_csv(left, index=False); frame.to_csv(right, index=False)
            paths = [left, right, settings, geometry]
            before = {path: path.read_bytes() for path in paths}
            output = root/'analysis'
            with patch('msplatform.applications.oa_truncation.AnalysisSettings',
                       return_value=AnalysisSettings(grid_points=501)):
                result = analyze_truncation(left, right, settings, output, geometry_path=geometry)
            self.assertEqual((result['schema_version'], result['status'], result['role']),
                             (2, 'PASS', 'oa_tof_recorded_truncation_diagnostic'))
            metrics = Path(result['metrics']['path'])
            self.assertEqual(result['metrics']['sha256'], file_sha256(metrics))
            self.assertEqual(result['metrics']['rows'], 8)
            self.assertNotIn('records', result)
            self.assertEqual(pd.read_csv(metrics)['retained'].tolist(), [30] * 8)
            for name, path in zip(('left', 'right', 'settings', 'geometry'), paths, strict=True):
                self.assertEqual(result['inputs'][name]['sha256'], file_sha256(path))
                self.assertEqual(path.read_bytes(), before[path])
            self.assertEqual({p.name for p in output.iterdir()}, {'truncation_metrics.csv',
                'truncation_summary.json', 'truncation_sensitivity.png', 'truncation_peak_overlays.png'})
            with self.assertRaisesRegex(ValueError, 'distinct nonempty solver labels'):
                analyze_truncation(left, right, settings, root/'rejected', 'same', 'same', geometry_path=geometry)
            with self.assertRaisesRegex(ValueError, 'nominal mass must be finite and positive'):
                analyze_truncation(left, right, settings, root/'rejected', nominal_mass=float('inf'), geometry_path=geometry)
            with self.assertRaisesRegex(ValueError, 'original input'):
                analyze_truncation(left, right, settings, root, geometry_path=geometry)
            output_alias = root/'alias'
            output_alias.mkdir()
            os.link(left, output_alias/'truncation_metrics.csv')
            with self.assertRaisesRegex(ValueError, 'aliases an original input'):
                analyze_truncation(left, right, settings, output_alias, geometry_path=geometry)
            self.assertEqual(left.read_bytes(), before[left])
            settings.write_text(json.dumps(dict(role='oa_tof_candidate_mass_spectrum_mode', schema_version=1)), encoding='utf8')
            with self.assertRaisesRegex(ValueError, 'settings identity differs'):
                analyze_truncation(left, right, settings, root/'rejected', geometry_path=geometry)
            self.assertFalse((root/'rejected').exists())

    def test_pure_selection_retains_original_thresholds_and_small_sample_refusal(self):
        frame = pd.DataFrame({'initial_z_mm': [8., 9., 10.], 'tof_us': [1., 2., 3.]})
        mode = {'truncation_diagnostic': {'source_z_widths_mm': [2.]}}
        masks = _family_masks(mode, frame, 'source_z', source_center=9.)
        np.testing.assert_array_equal(masks[0][2], [True, True, True])
        with self.assertRaisesRegex(ValueError, 'retains only 3'):
            _evaluate_policy({'a': frame}, {'a': masks}, 'source_z', 'shared_source_gate',
                             524., 2, 1, AnalysisSettings())
        with self.assertRaisesRegex(ValueError, 'Unknown cut family'):
            _family_masks(mode, frame, 'unknown', source_center=9.)

    def test_old_module_cannot_import_or_execute(self):
        retired = 'msplatform.workflows.oa_tof_design.truncation_diagnostics'
        try:
            self.assertIsNone(importlib.util.find_spec(retired))
        except ModuleNotFoundError as error:
            self.assertTrue(retired.startswith(error.name + '.'))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.run([sys.executable, '-I', '-B', '-m', retired],
                cwd=root, capture_output=True, timeout=20, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'No module named ' + retired.encode(), result.stderr)
            self.assertEqual(list(root.iterdir()), [])
