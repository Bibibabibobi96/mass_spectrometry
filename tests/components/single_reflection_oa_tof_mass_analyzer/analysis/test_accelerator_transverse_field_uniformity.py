import unittest
import importlib.util
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import pandas as pd


from msplatform.analysis.oa_accelerator_field import analyze
from msplatform.applications.oa_accelerator_field import _write_transverse_field as analyze_transverse_field, calculate_transverse_field
from msplatform.inputs.oa_transverse_field import TransverseFieldRequest
from msplatform.storage import ArtifactStore
from msplatform.applications.results_export import export_csv
from msplatform.results.oa_transverse_field import CURVE_FILENAME, REPORT_FILENAME, read_report_transverse_curve


class TransverseFieldUniformityTests(unittest.TestCase):
    def _inputs(self, root):
        rows = [dict(x_mm=0., y_mm=y, z_mm=z, Ex_V_per_m=abs(y),
                     Ey_V_per_m=0., Ez_V_per_m=10.+10.*z+abs(y),
                     potential_V=10.*z+abs(y))
                for y in (-1., -.5, 0., .5, 1.) for z in (0., 1.)]
        samples, baseline = root / 'samples.csv', root / 'baseline.json'
        pd.DataFrame(rows).to_csv(samples, index=False)
        baseline.write_text(json.dumps({'particle_source': {'size_y_mm': 1.}}), encoding='utf-8')
        return samples, baseline

    def test_store_publication_cold_read_and_failure_retains_source(self):
        from unittest.mock import patch
        import msplatform.applications.oa_accelerator_field as app
        from msplatform.applications import oa_saved_transverse_field as native
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory); samples,baseline=self._inputs(root); before=(samples.read_bytes(),baseline.read_bytes())
            store=ArtifactStore(root/'store',safety_bytes=0,high_water_bytes=100000000,low_water_bytes=80000000)
            result=calculate_transverse_field(TransverseFieldRequest(samples,baseline),artifact_store=store,budget_bytes=16000000)
            self.assertEqual(store.inspect_run(result['store_run_id']),Path(result['store_run_path']))
            report=Path(result['report']['path']); product=Path(result['curve_product']['path'])
            curve,_=analyze(pd.read_csv(samples),.5)
            with patch.object(native,'comsol_tool_paths',side_effect=AssertionError('cold table read must not probe tools')), \
                    patch('shutil.which',side_effect=AssertionError('cold table read must not discover tools')), \
                    patch('subprocess.Popen',side_effect=AssertionError('cold table read must not start a process')):
                pd.testing.assert_frame_equal(read_report_transverse_curve(report).to_pandas(),curve)
                export=root/'curve.csv'; export_csv('oa-transverse-field-curve',report,export,artifact_root=store.root)
            self.assertEqual(export.read_bytes(),curve.to_csv(index=False).encode())
            original=export.read_bytes()
            with self.assertRaises((ValueError,FileExistsError)): export_csv('oa-transverse-field-curve',report,export,artifact_root=store.root)
            self.assertEqual(export.read_bytes(),original);self.assertEqual(before,(samples.read_bytes(),baseline.read_bytes()))
            with patch.object(app.plt.Figure,'savefig',side_effect=RuntimeError('plot failed')):
                with self.assertRaisesRegex(RuntimeError,'plot failed') as failure:
                    calculate_transverse_field(TransverseFieldRequest(samples,baseline),artifact_store=store,budget_bytes=16000000)
            run_id=next(x.removeprefix('Store run_id: ') for x in failure.exception.__notes__ if x.startswith('Store run_id: '))
            self.assertEqual(store.run_status(run_id)['execution_status'],'failed')
            self.assertEqual(before,(samples.read_bytes(),baseline.read_bytes()))
            product.write_bytes(product.read_bytes()+b'tamper')
            with self.assertRaises((ValueError,OSError)):export_csv('oa-transverse-field-curve',report,root/'bad.csv',artifact_root=store.root)
            self.assertFalse((root/'bad.csv').exists())

    def test_same_input_or_hardlink_rejected_before_publication(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);samples,baseline=self._inputs(root);before=samples.read_bytes()
            store=ArtifactStore(root/'store',safety_bytes=0,high_water_bytes=100000000,low_water_bytes=80000000)
            alias=root/'alias';os.link(samples,alias)
            with self.assertRaises(ValueError):
                calculate_transverse_field(TransverseFieldRequest(samples,alias),artifact_store=store,budget_bytes=16000000)
            self.assertEqual(samples.read_bytes(),before)

    def test_explicit_files_preserve_report_and_curve(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            samples, baseline = self._inputs(root)
            before = (samples.read_bytes(), baseline.read_bytes())
            curve, expected = analyze(pd.read_csv(samples), .5)
            actual = analyze_transverse_field(samples, baseline, output_dir=root/'out')
            self.assertEqual({name: actual[name] for name in expected if name != 'schema_version'},
                             {name: value for name, value in expected.items() if name != 'schema_version'})
            report_path = root/'out'/REPORT_FILENAME
            product = root/'out'/CURVE_FILENAME
            self.assertEqual(json.loads(report_path.read_text(encoding='utf-8')), actual)
            pd.testing.assert_frame_equal(read_report_transverse_curve(report_path).to_pandas(), curve)
            publication = (report_path.read_bytes(), product.read_bytes())
            export_path = root/'external.csv'
            export_csv('oa-transverse-field-curve', report_path, export_path)
            self.assertEqual(export_path.read_bytes(), curve.to_csv(index=False).encode())
            self.assertEqual(publication, (report_path.read_bytes(), product.read_bytes()))
            self.assertFalse(list((root/'out').glob('*.csv')))
            self.assertGreater((root/'out/transverse_field_uniformity.png').stat().st_size, 1000)
            self.assertEqual(before, (samples.read_bytes(), baseline.read_bytes()))
            product.write_bytes(publication[1] + b'tamper')
            forbidden = root/'bad.csv'
            with self.assertRaises((ValueError, OSError)):
                export_csv('oa-transverse-field-curve', report_path, forbidden)
            self.assertFalse(forbidden.exists())

    def test_output_hardlink_alias_rejected_before_any_write(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            samples, baseline = self._inputs(root)
            before = samples.read_bytes()
            output = root/'out'; output.mkdir()
            os.link(samples, output/'transverse_field_uniformity_metrics.json')
            with self.assertRaisesRegex(ValueError, 'aliases'):
                analyze_transverse_field(samples, baseline, output_dir=output)
            self.assertEqual(samples.read_bytes(), before)
            self.assertEqual(len(list(output.iterdir())), 1)

    def test_invalid_profiles_publish_nothing(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            samples, baseline = self._inputs(root)
            frame = pd.read_csv(samples)
            frame.loc[frame.y_mm == 1., 'z_mm'] += .1
            frame.to_csv(samples, index=False)
            with self.assertRaisesRegex(ValueError, 'identical z'):
                analyze_transverse_field(samples, baseline, output_dir=root/'out')
            self.assertFalse((root/'out').exists())

    def test_current_cli_outside_checkout_and_retired_entry_absent(self):
        old = 'msplatform.workflows.oa_tof_design.analyze_accelerator_transverse_field_uniformity'
        try:
            self.assertIsNone(importlib.util.find_spec(old))
        except ModuleNotFoundError as error:
            self.assertTrue(old.startswith(error.name + '.'))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory); samples, baseline = self._inputs(root)
            before=(samples.read_bytes(),baseline.read_bytes())
            command=[sys.executable,'-I','-B','-m','msplatform.cli','oa-transverse-field',
                '--input',str(samples),'--baseline',str(baseline),'--artifact-root',str(root/'store'),'--reserve-bytes','16000000']
            result=subprocess.run(command,cwd=root,capture_output=True,text=True,timeout=60)
            self.assertEqual(result.returncode,0,result.stderr)
            receipt=json.loads(result.stdout)
            self.assertEqual(receipt['summary']['closed_shield_contiguous_full_width_mm'],1.)
            self.assertEqual(ArtifactStore(root/'store').inspect_run(receipt['store_run_id']),Path(receipt['store_run_path']))
            refused=subprocess.run([*command,'--output-dir',str(root/'out')],cwd=root,capture_output=True,text=True,timeout=60)
            self.assertNotEqual(refused.returncode,0);self.assertIn('unrecognized arguments',refused.stderr)
            self.assertFalse((root/'out').exists());self.assertEqual(before,(samples.read_bytes(),baseline.read_bytes()))
            retired=subprocess.run([sys.executable,'-I','-B','-m',old],cwd=root,capture_output=True,text=True,timeout=60)
            self.assertNotEqual(retired.returncode,0)

    def test_current_native_sampler_uses_one_owner_and_old_controller_is_absent(self):
        import msplatform
        package=Path(msplatform.__file__).parent
        self.assertFalse((package/'workflows/resources/run_accelerator_transverse_field_uniformity.ps1').exists())
        source=(package/'applications/oa_saved_transverse_field.py').read_text(encoding='utf-8')
        self.assertIn('guarded_input_records([*code_records,*frozen_analysis])',source)
        self.assertIn('analyze_output._write_transverse_field(samples,contract,output_dir=session.run_dir/', source)
        self.assertNotIn('calculate_transverse_field(', source)
        self.assertIn('freeze_native_sources(session,(EXPORTER',source)
        self.assertIn('run_managed_stage(context',source)
        self.assertNotIn('formal/comsol',source)

    def test_signed_envelope_and_all_metric_intersection(self):
        rows = []
        for y_mm in (-1.0, -0.5, 0.0, 0.5, 1.0):
            for z_mm, ez_axis, potential_axis in ((0.0, 10.0, 0.0), (1.0, 20.0, 10.0)):
                scale = abs(y_mm)
                rows.append({
                    "x_mm": 0.0,
                    "y_mm": y_mm,
                    "z_mm": z_mm,
                    "Ex_V_per_m": scale,
                    "Ey_V_per_m": 0.0,
                    "Ez_V_per_m": ez_axis + scale,
                    "potential_V": potential_axis + scale,
                })
        envelope, report = analyze(pd.DataFrame(rows), formal_half_width_mm=0.5)
        self.assertEqual(report["closed_shield_contiguous_full_width_mm"], 1.0)
        by_offset = envelope.set_index("abs_y_mm")
        self.assertTrue(bool(by_offset.loc[0.5, "all_metrics_pass"]))
        self.assertFalse(bool(by_offset.loc[1.0, "all_metrics_pass"]))

    def test_missing_axis_is_rejected(self):
        samples = pd.DataFrame({
            "x_mm": [0.0], "y_mm": [0.5], "z_mm": [0.0],
            "Ex_V_per_m": [0.0], "Ey_V_per_m": [0.0],
            "Ez_V_per_m": [1.0], "potential_V": [1.0],
        })
        with self.assertRaisesRegex(ValueError, "no y=0"):
            analyze(samples, formal_half_width_mm=0.5)


if __name__ == "__main__":
    unittest.main()
