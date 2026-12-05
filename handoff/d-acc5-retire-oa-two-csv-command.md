# Retire unused OA dual CSV command

Base acc5ea8e602fd64f0f133d6d18e22eb22123f71c. Only public repo code/tests; no historical record, evidence, data or credentials. Raw unified diff starts at first --- line (13,708 bytes SHA256 9feca6011c6ff1fe83d07cd7465a3e8a28396144baaaba54beb929637d84279e). Removes old dispatch and its no-caller wrapper, preserves both pure theories and both present closure commands. Apply exact preimages, run Windows targeted plus installed no-old and current real Arm8 receipt; no Repository/native solver.

--- a/src/msplatform/applications/oa_longitudinal_theory.py
+++ b/src/msplatform/applications/oa_longitudinal_theory.py
@@ -1,30 +1,15 @@
-"""Explicit files and source-bound reports for ideal OA longitudinal theory."""
+"""Source-bound report for OA axial ideal analytic closure."""
 from __future__ import annotations
-import csv
 import json
 from importlib.resources import files
 from pathlib import Path
 from typing import Any, Mapping
-import numpy as np
 from msplatform.components.orthogonal_accelerator.accelerator_time_focus import PhysicsContractError
-from msplatform.assembly.models.oa_tof.axial_ideal import predict_times_us, compute_axial_closure
-from msplatform.analysis.oa_cross_solver import comparison_metrics
+from msplatform.assembly.models.oa_tof.axial_ideal import compute_axial_closure
 from msplatform.execution.recorded_file_removal import write_json_atomic
-from msplatform.io.file_identity import file_sha256 as _sha256
 from msplatform.io.manifest_records import file_record, guarded_input_records
 
 
-def _load_particle_csv(path: Path) -> tuple[np.ndarray, np.ndarray]:
-    with path.open(encoding="utf-8-sig", newline="") as stream:
-        rows = list(csv.DictReader(stream))
-    if not rows:
-        raise ValueError(f"particle CSV is empty: {path}")
-    return (
-        np.asarray([float(row["Z0Mm"]) for row in rows], dtype=float),
-        np.asarray([float(row["TofUs"]) for row in rows], dtype=float),
-    )
-
-
 def _package_resource(relative: str) -> Path:
     parts = Path(relative).parts
     if parts[:2] != ("src", "msplatform") or ".." in parts:
@@ -39,65 +24,6 @@
     return payload
 
 
-def compare_dataset(
-    baseline: dict[str, Any], mass_to_charge_th: float, path: Path
-) -> dict[str, Any]:
-    record = file_record(path, 'required_evidence')
-    with guarded_input_records((record,)) as verify_inputs:
-        source_z, actual = _load_particle_csv(path)
-        verify_inputs()
-        energy, old, coupled = predict_times_us(baseline, mass_to_charge_th, source_z)
-        old_metrics = comparison_metrics(actual, old)
-        coupled_metrics = comparison_metrics(actual, coupled)
-        return {
-            "particle_csv": str(path.resolve()),
-            "particle_csv_sha256": _sha256(path),
-            "particle_count": int(actual.size),
-            "source_correlated_energy_range_V": [float(np.min(energy)), float(np.max(energy))],
-            "old_reflectron_local_theory": old_metrics,
-            "new_coupled_release_to_detector_theory": coupled_metrics,
-            "new_vs_old_improvement_percent": {
-                "absolute_rmse": 100.0
-                * (1.0 - coupled_metrics["absolute_rmse_ns"] / old_metrics["absolute_rmse_ns"]),
-                "centered_rmse": 100.0
-                * (1.0 - coupled_metrics["centered_rmse_ns"] / old_metrics["centered_rmse_ns"]),
-            },
-        }
-
-
-
-def validate_longitudinal_prediction(baseline_path: Path, comsol_csv: Path, simion_csv: Path, *,
-                                     mass_to_charge_th: float = 524., output: Path | None = None) -> dict:
-    """Compare both original predictions against each explicitly selected dataset."""
-    records = [file_record(path, 'required_evidence') for path in (baseline_path, comsol_csv, simion_csv)]
-    with guarded_input_records(records, output_paths=() if output is None else (output,)) as verify_inputs:
-        baseline = _load_json(baseline_path)
-        verify_inputs()
-        report = {
-            "schema_version": 1,
-            "role": "oa_tof_longitudinal_theory_particlewise_validation",
-            "baseline": str(baseline_path.resolve()),
-            "baseline_sha256": _sha256(baseline_path),
-            "mass_to_charge_Th": mass_to_charge_th,
-            "old_theory_definition": (
-                "nominal constant accelerator transit plus energy-dependent local "
-                "dual-stage-reflectron time"
-            ),
-            "new_theory_definition": (
-                "source-correlated accelerator transit plus dual-stage-reflectron "
-                "time from release to detector"
-            ),
-            "datasets": {
-                "comsol": compare_dataset(baseline, mass_to_charge_th, comsol_csv),
-                "simion": compare_dataset(baseline, mass_to_charge_th, simion_csv),
-            },
-        }
-        verify_inputs()
-        if output is not None:
-            write_json_atomic(output, report, allow_nan=False, replace=False)
-        return report
-
-
 def analyze_axial_ideal_closure(contract_path: Path, *, output: Path | None = None) -> dict:
     """Read and hold the original three author resources for the Arm 8 receipt."""
     contract_path = contract_path.resolve(strict=True)
--- a/src/msplatform/cli.py
+++ b/src/msplatform/cli.py
@@ -932,15 +932,6 @@
     return 0
 
 
-def _run_oa_longitudinal_prediction(args) -> int:
-    from msplatform.applications.oa_longitudinal_theory import validate_longitudinal_prediction
-
-    report = validate_longitudinal_prediction(args.baseline, args.comsol_csv, args.simion_csv,
-        mass_to_charge_th=args.mass_to_charge_th, output=args.output)
-    print(json.dumps(report, ensure_ascii=False, indent=2, allow_nan=False))
-    return 0
-
-
 def _run_oa_axial_ideal_closure(args) -> int:
     from msplatform.applications.oa_longitudinal_theory import analyze_axial_ideal_closure
 
@@ -1220,13 +1211,6 @@
     closure.add_argument("--reserve-bytes", type=int, required=True)
     closure.set_defaults(handler=_run_oa_longitudinal_closure)
 
-    prediction = commands.add_parser("oa-longitudinal-prediction", help="compare OA longitudinal predictions with recorded arrivals")
-    for field in ("baseline", "comsol-csv", "simion-csv"):
-        prediction.add_argument("--" + field, type=Path, required=True)
-    prediction.add_argument("--mass-to-charge-th", type=float, default=524.0)
-    prediction.add_argument("--output", type=Path)
-    prediction.set_defaults(handler=_run_oa_longitudinal_prediction)
-
     axial = commands.add_parser("oa-axial-ideal-closure", help="evaluate the OA axial ideal analytic closure")
     axial.add_argument("contract", type=Path)
     axial.add_argument("--output", type=Path, required=True)
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_longitudinal_prediction_validation.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_longitudinal_prediction_validation.py
@@ -1,7 +1,6 @@
 from __future__ import annotations
 
 import json
-import importlib.util
 import subprocess
 import sys
 import tempfile
@@ -10,66 +9,65 @@
 
 import numpy as np
 
+from tests.test_support.retirement import module_is_retired
+
 from msplatform.assembly.models.oa_tof.axial_ideal import predict_times_us
 from msplatform.analysis.oa_cross_solver import comparison_metrics
-from msplatform.applications.oa_longitudinal_theory import validate_longitudinal_prediction
 
 
 PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src/msplatform/components/single_reflection_oa_tof"
 
 
 class LongitudinalPredictionValidationTests(unittest.TestCase):
-    def test_public_file_report_and_cli_preserve_sources_and_both_theory_methods(self):
-        # Analytic arrays author this software fixture; no native results are claimed.
+    def test_independent_theories_against_particlewise_observations(self):
+        center = self.baseline["particle_source"]["center_z_mm"]
+        positions = center + np.asarray([-.4, 0., .4])
+        _, old, coupled = predict_times_us(self.baseline, 524., positions)
+        # Compare the same synthetic recorded observations against both theories.
+        observations = coupled + .001
+        coupled_metrics = comparison_metrics(observations, coupled)
+        local_metrics = comparison_metrics(observations, old)
+        self.assertAlmostEqual(coupled_metrics["bias_actual_minus_prediction_ns"], 1., places=6)
+        self.assertAlmostEqual(coupled_metrics["absolute_rmse_ns"], 1., places=6)
+        self.assertAlmostEqual(coupled_metrics["centered_rmse_ns"], 0., places=6)
+        self.assertGreater(local_metrics["centered_rmse_ns"], 0.1)
+
+    def test_old_csv_command_is_rejected_without_writing(self):
+        from msplatform.applications import oa_longitudinal_theory
+
+        self.assertFalse(hasattr(oa_longitudinal_theory, "validate_longitudinal_prediction"))
         with tempfile.TemporaryDirectory() as directory:
             root = Path(directory)
-            baseline = root/'baseline.json'; baseline.write_text(json.dumps(self.baseline), encoding='utf8')
-            center = self.baseline['particle_source']['center_z_mm']
-            positions = center + np.asarray([-.4, 0., .4])
-            _, _, times = predict_times_us(self.baseline, 524., positions)
-            left, right = root/'comsol.csv', root/'simion.csv'
-            payload = 'Z0Mm,TofUs\n' + ''.join(f'{z:.17g},{t:.17g}\n' for z, t in zip(positions, times+.001))
-            left.write_text(payload, encoding='utf8'); right.write_text(payload, encoding='utf8')
-            before = {path: path.read_bytes() for path in (baseline, left, right)}
-            report = validate_longitudinal_prediction(baseline, left, right, output=root/'library.json')
-            self.assertEqual(report['schema_version'], 1)
-            self.assertEqual(report['datasets']['comsol']['particle_count'], 3)
-            self.assertAlmostEqual(report['datasets']['comsol']['new_coupled_release_to_detector_theory']
-                                   ['bias_actual_minus_prediction_ns'], 1., places=6)
-            command = [sys.executable, '-I', '-B', '-m', 'msplatform.cli', 'oa-longitudinal-prediction',
-                '--baseline', str(baseline), '--comsol-csv', str(left), '--simion-csv', str(right)]
-            result = subprocess.run(command+['--output', str(root/'cli.json')], cwd=root,
-                capture_output=True, timeout=30, check=False)
-            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
-            self.assertEqual(json.loads(result.stdout), report)
-            self.assertEqual((root/'cli.json').read_bytes(), (root/'library.json').read_bytes())
-            existing = root/'cli.json'
-            original_receipt = existing.read_bytes()
-            old_outputs = set(root.iterdir())
-            rerun = subprocess.run(command+['--output', str(existing)], cwd=root,
-                capture_output=True, timeout=30, check=False)
-            self.assertEqual(rerun.returncode, 2, rerun.stdout+rerun.stderr)
-            self.assertEqual(existing.read_bytes(), original_receipt)
-            self.assertEqual(set(root.iterdir()), old_outputs)
-            for source in (baseline, left, right):
-                alias = root/('alias-'+source.name); alias.hardlink_to(source)
-                with self.assertRaisesRegex(ValueError, 'aliases an original input'):
-                    validate_longitudinal_prediction(baseline, left, right, output=alias)
-            self.assertEqual(before, {path: path.read_bytes() for path in before})
-            left.write_text('Z0Mm,TofUs\n', encoding='utf8')
-            with self.assertRaisesRegex(ValueError, 'empty'):
-                validate_longitudinal_prediction(baseline, left, right, output=root/'refused.json')
-            self.assertFalse((root/'refused.json').exists())
+            baseline = root / "baseline.json"
+            baseline.write_text(json.dumps(self.baseline), encoding="utf-8")
+            left, right = root / "comsol.csv", root / "simion.csv"
+            payload = "Z0Mm,TofUs\n1,2\n"
+            left.write_text(payload, encoding="utf-8")
+            right.write_text(payload, encoding="utf-8")
+            before = {path.name: path.read_bytes() for path in root.iterdir()}
+            cmd = [sys.executable, "-I", "-B", "-m", "msplatform.cli"]
+            result = subprocess.run(cmd + ["oa-longitudinal-prediction",
+                "--baseline", str(baseline), "--comsol-csv", str(left),
+                "--simion-csv", str(right), "--output", str(root / "retired.json")],
+                cwd=root, capture_output=True, timeout=30, check=False)
+            self.assertEqual(result.returncode, 2, result.stdout + result.stderr)
+            self.assertIn(b"invalid choice: 'oa-longitudinal-prediction'", result.stderr)
+            for active in ("oa-longitudinal-closure", "oa-axial-ideal-closure"):
+                result = subprocess.run(cmd + [active, "--help"], cwd=root,
+                    capture_output=True, timeout=30, check=False)
+                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
+            self.assertEqual({path.name: path.read_bytes() for path in root.iterdir()}, before)
 
     def test_old_prediction_module_has_no_import_or_executable_entry(self):
         retired = 'msplatform.workflows.oa_tof_design.validate_longitudinal_prediction'
-        self.assertIsNone(importlib.util.find_spec(retired))
+        self.assertTrue(module_is_retired(retired))
         with tempfile.TemporaryDirectory() as directory:
             root = Path(directory)
             result = subprocess.run([sys.executable, '-I', '-B', '-m', retired],
                 cwd=root, capture_output=True, timeout=20, check=False)
             self.assertNotEqual(result.returncode, 0)
-            self.assertIn(b'No module named '+retired.encode(), result.stderr)
+            self.assertIn(b'No module named', result.stderr)
+            self.assertIn(b'msplatform.workflows', result.stderr)
             self.assertEqual(list(root.iterdir()), [])
 
     def setUp(self) -> None:
