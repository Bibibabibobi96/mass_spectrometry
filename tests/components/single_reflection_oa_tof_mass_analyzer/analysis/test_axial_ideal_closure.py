from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from importlib.resources import files
from pathlib import Path

from msplatform.applications.oa_longitudinal_theory import analyze_axial_ideal_closure
from tests.test_support.retirement import module_is_retired


REPOSITORY_ROOT = Path(__file__).resolve().parents[4]
CONTRACT_PATH = (
    REPOSITORY_ROOT
    / "src/msplatform/components/single_reflection_oa_tof/config/diagnostics"
    / "axial_ideal_arm8_analytic_closure.json"
)


class AxialIdealClosureTest(unittest.TestCase):
    def test_author_resource_hashes_alias_refusal_and_invalid_source_are_exact(self):
        from msplatform.io.file_identity import file_sha256
        from msplatform.components.orthogonal_accelerator.accelerator_time_focus import PhysicsContractError
        author = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
        resource = Path(author["resolved_geometry_path"]).relative_to("src/msplatform")
        resolved = Path(str(files("msplatform").joinpath(*resource.parts))).resolve(strict=True)
        before = {path: path.read_bytes() for path in (CONTRACT_PATH, resolved)}
        receipt = self._receipt()
        self.assertEqual(receipt['inputs']['contract']['sha256'], file_sha256(CONTRACT_PATH))
        self.assertEqual(Path(receipt['inputs']['resolved_geometry']['path']), resolved)
        self.assertEqual(receipt['inputs']['resolved_geometry']['sha256'], file_sha256(resolved))
        registry = Path(receipt['inputs']['layout_profile']['registry_path'])
        self.assertEqual(receipt['inputs']['layout_profile']['registry_sha256'], file_sha256(registry))
        registry_bytes = registry.read_bytes()
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for source in (CONTRACT_PATH, resolved, registry):
                alias = root/('alias-'+source.name); alias.hardlink_to(source)
                with self.assertRaisesRegex(ValueError, 'aliases an original input'):
                    analyze_axial_ideal_closure(CONTRACT_PATH, output=alias)
                self.assertEqual(alias.read_bytes(), source.read_bytes())
            invalid = json.loads(CONTRACT_PATH.read_text())
            invalid['source']['sample_count'] = 2
            path = root/'invalid.json'; path.write_text(json.dumps(invalid), encoding='utf8')
            with self.assertRaisesRegex(PhysicsContractError, 'integer >= 3'):
                analyze_axial_ideal_closure(path, output=root/'refused.json')
            self.assertFalse((root/'refused.json').exists())
        self.assertEqual(before, {path: path.read_bytes() for path in before})
        self.assertEqual(registry.read_bytes(), registry_bytes)

    def test_old_axial_module_has_no_import_or_executable_entry(self):
        retired = 'msplatform.workflows.oa_tof_design.verify_axial_ideal_closure'
        retired_prefixes = (
            'msplatform.workflows',
            'msplatform.workflows.oa_tof_design',
            retired,
        )
        self.assertTrue(module_is_retired(retired))
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            result = subprocess.run([sys.executable, '-I', '-B', '-m', retired],
                cwd=root, capture_output=True, timeout=20, check=False)
            self.assertNotEqual(result.returncode, 0)
            stderr = result.stderr.decode('utf-8').strip()
            missing_errors = tuple(
                f'Error while finding module specification for {retired!r} '
                f'(ModuleNotFoundError: No module named {name!r})'
                for name in retired_prefixes
            )
            self.assertTrue(stderr.endswith((*missing_errors, f': No module named {retired}')), stderr)
            self.assertEqual(list(root.iterdir()), [])

    def _receipt(self) -> dict:
        return analyze_axial_ideal_closure(CONTRACT_PATH)

    def test_arm8_analytic_closure_passes_all_physics_and_peak_gates(self) -> None:
        receipt = self._receipt()
        self.assertEqual(receipt["status"], "pass")
        self.assertTrue(receipt["all_assertions_passed"])
        self.assertEqual(
            receipt["longitudinal_return_focus"]["return_focus_arrival_count"], 1001
        )
        self.assertFalse(
            receipt["longitudinal_return_focus"]["mechanical_detector_hit_claimed"]
        )
        self.assertEqual(receipt["detector_arrival"]["active_disk_hit_count"], 1001)
        self.assertEqual(receipt["detector_arrival"]["active_disk_miss_count"], 0)
        self.assertEqual(
            receipt["detector_arrival"]["layout_profile_id"],
            "symmetric_10ev_injection_diagnostic",
        )
        self.assertAlmostEqual(
            receipt["detector_arrival"]["source_axis_x_mm"],
            -69.01362184380704,
        )
        self.assertAlmostEqual(
            receipt["detector_arrival"]["center_particle_offset_x_mm"],
            -1.0985150348849118,
            places=9,
        )
        self.assertAlmostEqual(
            receipt["peak_metrics"]["center_pulse_effective_return_focus_tof_us"],
            31.17087043066573,
            places=9,
        )
        self.assertAlmostEqual(
            receipt["peak_metrics"]["direct_fwhm_tof_ns"],
            0.20216219700230909,
            places=6,
        )
        self.assertAlmostEqual(
            receipt["peak_metrics"]["mass_resolution"],
            77093.86591916217,
            places=3,
        )
        self.assertEqual(receipt["peak_metrics"]["significant_kde_modes"], 1)
        self.assertFalse(receipt["qualification"]["solver_result"])

    def test_cli_writes_identified_receipt(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "receipt.json"
            completed = subprocess.run(
                [
                    sys.executable,
                    "-I",
                    "-B",
                    "-m",
                    "msplatform.cli",
                    "oa-axial-ideal-closure",
                    str(CONTRACT_PATH),
                    "--output",
                    str(output),
                ],
                cwd=Path(directory),
                check=False,
                capture_output=True,
                text=True,
                timeout=30,
            )
            self.assertEqual(completed.returncode, 0, msg=completed.stderr)
            receipt = json.loads(output.read_text(encoding="utf-8"))
            self.assertEqual(receipt["arm_id"], "axial_source_all_ideal")
            self.assertEqual(receipt["claim_scope"], "analytic_closure_not_a_simion_or_comsol_solver_result")
            original_receipt = output.read_bytes()
            repeated = subprocess.run(
                completed.args, cwd=Path(directory), check=False, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(repeated.returncode, 2, repeated.stdout + repeated.stderr)
            self.assertEqual(output.read_bytes(), original_receipt)
            self.assertEqual(list(Path(directory).iterdir()), [output])


if __name__ == "__main__":
    unittest.main()
