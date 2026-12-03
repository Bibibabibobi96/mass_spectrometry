"""Validate the managed OA longitudinal diagnostic without a vendor solver."""
from __future__ import annotations

import json
import math
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import numpy as np
import pandas as pd

from msplatform.applications import oa_longitudinal_closure as diagnostics
from msplatform.applications.oa_longitudinal_closure import analyze_axis_profiles, calculate_longitudinal_closure
from msplatform.inputs.oa_longitudinal_closure import OaLongitudinalClosureRequest
from msplatform.io import manifest_records as recorded_files
from msplatform.storage import ArtifactStore


class LongitudinalClosureTests(unittest.TestCase):
    def test_portable_read_reverifies_bytes_and_windows_guard_failure_never_falls_back(self):
        # Exercise the portable branch on real small files; this is not a claim
        # that a non-Windows host or its filesystem locks were tested here.
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); left, right = root/'left.csv', root/'right.csv'
            frame = pd.DataFrame({'region': ['accelerator_source']*5, 'sample_index': range(5),
                'x_mm': np.zeros(5), 'y_mm': np.zeros(5), 'z_mm': np.arange(5),
                'potential_V': -2*np.arange(5), 'Ez_V_per_m': np.full(5, 2000.)})
            frame.to_csv(left, index=False); frame.drop(columns='potential_V').to_csv(right, index=False)
            with patch.object(recorded_files, 'os', SimpleNamespace(name='posix')), \
                    patch.object(recorded_files, 'guarded_file_identity', side_effect=AssertionError('no OS hold')):
                result = analyze_axis_profiles(left, right)
                self.assertEqual(result['accelerator_source']['samples'], 5)
            reader = pd.read_csv
            def mutate_after_read(path, **kwargs):
                result = reader(path, **kwargs)
                if Path(path) == left:left.write_bytes(left.read_bytes()+b'changed')
                return result
            with patch.object(recorded_files, 'os', SimpleNamespace(name='posix')), \
                    patch.object(recorded_files, 'guarded_file_identity', side_effect=AssertionError('no OS hold')), \
                    patch.object(diagnostics.pd, 'read_csv', side_effect=mutate_after_read):
                with self.assertRaises((ValueError, AssertionError)):
                    analyze_axis_profiles(left, right)
            frame.to_csv(left, index=False)
            if recorded_files.os.name == 'nt':
                with patch.object(recorded_files, 'guarded_file_identity', side_effect=PermissionError('guard refused')), \
                        patch.object(diagnostics.pd, 'read_csv') as decode:
                    with self.assertRaisesRegex(PermissionError, 'guard refused'):
                        analyze_axis_profiles(left, right)
                    decode.assert_not_called()

    def test_longitudinal_report_preserves_original_zero_field_delta_and_source_bytes(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            left, right, comparison = root/'left.csv', root/'right.csv', root/'comparison.json'
            z = np.arange(5, dtype=float)
            frame = pd.DataFrame({'region': ['accelerator_source']*5, 'sample_index': range(5),
                'x_mm': np.zeros(5), 'y_mm': np.zeros(5), 'z_mm': z,
                'potential_V': -2*z, 'Ez_V_per_m': np.full(5, 2000.)})
            frame.to_csv(left, index=False)
            frame.drop(columns='potential_V').iloc[::-1].to_csv(right, index=False)
            comparison.write_text(json.dumps({'comparison': {'paired_tof_difference': {'source_mapping': {
                'z_quadratic_r_squared': .4, 'z2_energy_xy_r_squared': .6}}}}), encoding='utf8')
            before = {path: path.read_bytes() for path in (left, right, comparison)}
            store = ArtifactStore(root/'store')
            request = OaLongitudinalClosureRequest(left, right, comparison)
            result = calculate_longitudinal_closure(request, artifact_store=store, budget_bytes=1_000_000)
            output = Path(result['report']['path'])
            self.assertEqual(output, store.inspect_run(result['store_run_id'])/'results/longitudinal_closure.json')
            report = json.loads(output.read_text())
            self.assertEqual(report['schema_version'], 1)
            self.assertEqual(set(report), {'schema_version', 'status', 'axis_profiles',
                'paired_tof_difference_source_mapping', 'closure'})
            source = report['axis_profiles']['accelerator_source']
            self.assertEqual(source['integrated_ez_COMSOL_V'], 8.)
            self.assertEqual(source['simion_minus_comsol_ez_rms_V_per_m'], 0.)
            self.assertIsNone(source['comsol_gradient_rms_fraction_of_cross_solver_rms'])
            self.assertAlmostEqual(report['closure']['tof_delta_full_minus_z_quadratic_r_squared'], .2)
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            original = output.read_bytes()
            second = calculate_longitudinal_closure(request, artifact_store=store, budget_bytes=1_000_000)
            self.assertNotEqual(second['store_run_id'], result['store_run_id'])
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual(Path(second['report']['path']).read_bytes(), original)
            with self.assertRaises(ValueError):
                calculate_longitudinal_closure(request, artifact_store=store, budget_bytes=0)
            with self.assertRaises(TypeError):
                OaLongitudinalClosureRequest(str(left), right, comparison)
            bad = root/'bad-comparison.json'; bad.write_text('{}', encoding='utf8')
            with self.assertRaises(KeyError) as failed:
                calculate_longitudinal_closure(OaLongitudinalClosureRequest(left, right, bad),
                    artifact_store=store, budget_bytes=1_000_000)
            note = next(note for note in failed.exception.__notes__ if note.startswith('Store run_id: '))
            self.assertEqual(store.run_status(note.removeprefix('Store run_id: '))['execution_status'], 'failed')
            self.assertEqual(output.read_bytes(), original)
            self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_longitudinal_missing_columns_and_short_or_nonincreasing_regions_fail_closed(self):
        for scenario in ('missing_potential', 'four_points', 'repeated_z'):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory); left, right = root/'left.csv', root/'right.csv'
                count = 4 if scenario == 'four_points' else 5
                z = np.arange(count, dtype=float)
                if scenario == 'repeated_z':z[-1] = z[-2]
                frame = pd.DataFrame({'region': ['accelerator_source']*count,
                    'sample_index': range(count), 'x_mm': np.zeros(count), 'y_mm': np.zeros(count),
                    'z_mm': z, 'potential_V': -2*z, 'Ez_V_per_m': np.full(count, 2000.)})
                frame.drop(columns='potential_V').to_csv(right, index=False)
                if scenario == 'missing_potential':frame = frame.drop(columns='potential_V')
                frame.to_csv(left, index=False)
                with self.assertRaises(ValueError):
                    analyze_axis_profiles(left, right)

    def test_longitudinal_consumer_preserves_reordered_complete_sample_pairs(self) -> None:
        coordinates = np.arange(5, dtype=float)
        comsol = pd.DataFrame({"region": ["axis"] * 5, "sample_index": range(5),
            "x_mm": np.zeros(5), "y_mm": np.zeros(5), "z_mm": coordinates,
            "potential_V": -2 * coordinates, "Ez_V_per_m": np.full(5, 2000.)})
        simion = comsol.drop(columns="potential_V").copy()
        simion["Ez_V_per_m"] += np.asarray([0., 1., 2., 3., 4.])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            comsol.to_csv(root / "comsol.csv", index=False)
            simion.iloc[::-1].to_csv(root / "simion.csv", index=False)
            result = analyze_axis_profiles(root / "comsol.csv", root / "simion.csv")["axis"]
        self.assertEqual(result["samples"], 5)
        self.assertEqual(result["simion_minus_comsol_ez_mean_V_per_m"], 2.)
        self.assertAlmostEqual(result["simion_minus_comsol_ez_rms_V_per_m"], np.sqrt(6.))
        self.assertAlmostEqual(result["integrated_ez_SIMION_minus_COMSOL_V"], .008)

    def test_cli_round_trip_missing_sample_and_retired_output(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            c, s = root/'comsol.csv', root/'simion.csv'
            header = 'region,sample_index,x_mm,y_mm,z_mm,potential_V,Ez_V_per_m\n'
            c.write_text(header + ''.join(
                f'{region},{i},89.94434260835371,201.4266955495302,{i},{-2*i},2000\n'
                for region in ('accelerator_source', 'accelerator_full', 'reflectron') for i in range(5)), encoding='utf-8')
            s.write_text('region,sample_index,x_mm,y_mm,z_mm,Ez_V_per_m\n' + ''.join(
                f'{region},{i},89.944342608353708,201.42669554953019,{i},2000\n'
                for region in ('accelerator_source', 'accelerator_full', 'reflectron') for i in range(5)), encoding='utf-8')
            mapping = root/'mapping.json'
            mapping.write_text(json.dumps({'comparison': {'paired_tof_difference': {'source_mapping': {
                'z_quadratic_r_squared': .4, 'z2_energy_xy_r_squared': .6}}}}), encoding='utf-8')
            closure_store = root/'closure-store'
            command = [sys.executable, '-I', '-B', '-m', 'msplatform.cli', 'oa-longitudinal-closure',
                '--comsol-axis', str(c), '--simion-axis', str(s), '--comparison', str(mapping),
                '--artifact-root', str(closure_store), '--reserve-bytes', '16777216']
            result = subprocess.run(command, cwd=root, capture_output=True, text=True, encoding='utf-8', timeout=60, check=False)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            closure = Path(json.loads(result.stdout)['report']['path'])
            self.assertEqual(json.loads(closure.read_text())['axis_profiles']['accelerator_source']['samples'], 5)
            old = root/'old-closure.json'; old.write_bytes(b'original')
            rejected = subprocess.run(command + ['--output', str(old)], cwd=root, capture_output=True, timeout=60)
            self.assertNotEqual(rejected.returncode, 0)
            self.assertEqual(old.read_bytes(), b'original')
            changed = math.nextafter(float('89.94434260835371'), math.inf)
            s.write_text(s.read_text().replace('89.944342608353708', repr(changed), 1), encoding='utf-8')
            with self.assertRaisesRegex(ValueError, 'coverage differs'):
                analyze_axis_profiles(c, s)

    def test_old_field_closure_module_cannot_execute(self):
        retired = 'msplatform.workflows.oa_tof_design.analyze_longitudinal_closure'
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run((sys.executable, '-I', '-B', '-m', retired), cwd=directory,
                                    capture_output=True, timeout=20, check=False)
            self.assertNotEqual(result.returncode, 0)
            self.assertIn(b'No module named', result.stderr)
            self.assertEqual(list(Path(directory).iterdir()), [])
