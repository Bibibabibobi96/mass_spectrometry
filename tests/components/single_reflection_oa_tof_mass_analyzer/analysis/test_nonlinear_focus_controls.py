"""Numerical nonlinear focus mapping; archived stage verdicts are not inputs."""
from __future__ import annotations

import json
from pathlib import Path
import unittest
from unittest.mock import patch

import numpy as np
from msplatform.applications import oa_three_zone_design as application
from msplatform.assembly.models.oa_tof import three_zone_resolved_design as model
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import InnerSolution, ReflectronGeometry
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import AffineSource, OuterGeometry

ROOT = Path(__file__).resolve().parents[4]
WORKING_POINT = ROOT / "src/msplatform/components/single_reflection_oa_tof/config/experiments/three_zone_working_point.json"


class NonlinearFocusControlsTests(unittest.TestCase):
    def setUp(self):
        author = json.loads(WORKING_POINT.read_text(encoding="utf-8"))
        frozen = author["source"]
        self.source = AffineSource.from_velocity(
            mass_to_charge_th=frozen["mass_to_charge_th"],
            center_extraction_position_mm=frozen["center_x_mm"],
            center_velocity_m_per_s=frozen["center_velocity_m_per_s"],
            velocity_slope_m_per_s_per_mm=frozen["velocity_slope_m_per_s_per_mm"],
        )
        outer = author["outer"]
        self.outer = OuterGeometry(outer["d1_mm"], outer["l23_mm"], outer["lambda"],
                                   outer["delta_v1_v"], frozen["nominal_energy_per_charge_v"])
        self.reflectron = ReflectronGeometry(**author["reflectron_geometry"])
        self.center = np.array([1701.7426470171715, 9.880402594968652, -1.0391326394747527])
        self.direction = np.array([0.24444052496, 0.00003669741, -0.00000646281])

    def derive(self, **overrides):
        points = dict(zero=InnerSolution(*self.center),
                      improve=InnerSolution(*(self.center + self.direction)),
                      worsen=InnerSolution(*(self.center - self.direction)))
        points.update(overrides)
        return model.derive_nonlinear_focus_controls(self.source, self.outer, self.reflectron, **points)

    def test_exact_five_point_numeric_oracle_and_order(self):
        # Original mapping captured outside Git before admission retirement.
        expected_exit = [-42.743558730320046, -42.74308709279352, -42.7426154545917,
                         -42.74214381571462, -42.74167217616204]
        expected_grid = [1619.6917476721283, 1619.693125785832, 1619.6945038929748,
                         1619.6958819935564, 1619.697260087576]
        before = WORKING_POINT.read_bytes()
        with patch("subprocess.Popen", side_effect=AssertionError("no solver dispatch")):
            variants = self.derive()
        self.assertEqual([v["scale_h"] for v in variants], [-2., -1., 0., 1., 2.])
        electrodes = ("repeller", "intermediate1", "intermediate2", "exit")
        for variant, exit_z, grid in zip(variants, expected_exit, expected_grid, strict=True):
            topology = variant["accelerator_topology"]
            planes, potentials = topology["planes_global_z_mm"], topology["potentials_v"]
            self.assertEqual(tuple(planes), electrodes)
            self.assertEqual(tuple(potentials), electrodes)
            self.assertAlmostEqual(planes["exit"], exit_z, places=11)
            self.assertAlmostEqual(potentials["intermediate2"], grid, places=11)
            self.assertTrue(all(planes[a] < planes[b] for a, b in zip(electrodes, electrodes[1:])))
            self.assertTrue(all(potentials[a] > potentials[b] for a, b in zip(electrodes, electrodes[1:])))
            self.assertNotIn("role", variant)
            self.assertNotIn("scientific_qualification", variant)
            self.assertNotIn("research_authorization", variant)
        self.assertEqual(WORKING_POINT.read_bytes(), before)

    def test_refuses_asymmetry_zero_direction_and_nonphysical_extrapolation(self):
        with self.assertRaisesRegex(ValueError, "symmetric"):
            self.derive(worsen=InnerSolution(*(self.center - 2 * self.direction)))
        with self.assertRaisesRegex(ValueError, "direction is zero"):
            self.derive(improve=InnerSolution(*self.center), worsen=InnerSolution(*self.center))
        # Endpoints remain positive, but the outer symmetric point does not.
        with self.assertRaises(ValueError):
            self.derive(improve=InnerSolution(2701., 9.88, -1.03),
                        zero=InnerSolution(1701., 9.88, -1.03),
                        worsen=InnerSolution(701., 9.88, -1.03))
        for bad in (float("nan"), float("inf")):
            with self.assertRaises(ValueError):
                InnerSolution(bad, 9.88, -1.03)

    def test_archived_verdict_and_family_cannot_admit_current_execution(self):
        historical = {"stage_id": "C2_J3", "conclusion": "PASS_CONTINUE",
                      "role": "oa_tof_c3_j3_physical_control_family"}
        before = json.dumps(historical, sort_keys=True)
        with self.assertRaisesRegex(ValueError, "explicit physical control"):
            self.derive(zero=historical)
        self.assertEqual(json.dumps(historical, sort_keys=True), before)
        for name in ("compile_c3_control_family", "write_c3_control_family",
                     "compile_c3_variant_design", "write_c3_variant_design"):
            self.assertFalse(hasattr(application, name))
        for name in ("derive_c3_control_family", "derive_c3_variant_design", "_row"):
            self.assertFalse(hasattr(model, name))


if __name__ == "__main__":
    unittest.main()
