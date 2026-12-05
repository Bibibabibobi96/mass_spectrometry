"""Tests for the bounded linear physical-control compiler."""

from __future__ import annotations

import copy
import unittest

from msplatform.assembly.models.oa_tof.physical_control import LinearControlRequest, derive_linear_control_family
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_bounded_physical_control_pool import (
    current_design,
    _retired_design,
)


class LinearPhysicalControlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.base_design = current_design()
        self.request = LinearControlRequest(
            request_id="grid2_linear_physical_v1",
            adjustable_electrodes=("intermediate1", "intermediate2"),
            voltage_direction_v={"repeller": 0.0, "intermediate1": 1.0, "intermediate2": -1.0, "exit": 0.0},
            plane_direction_mm={"intermediate2": 0.0, "exit": 0.0},
            voltage_abs_bounds_v={"repeller": 0.0, "intermediate1": 3.0, "intermediate2": 3.0, "exit": 0.0},
            plane_abs_bounds_mm={"intermediate2": 0.0, "exit": 0.0},
            reflectron_direction={"u_r1_v": 0.5, "f_r2_v_per_mm": 0.01},
            reflectron_abs_bounds={"u_r1_v": 2.0, "f_r2_v_per_mm": 0.04},
        )

    def test_compiles_symmetric_bounded_family_with_identity(self) -> None:
        family = derive_linear_control_family(self.base_design, self.request)
        self.assertEqual([item["scale"] for item in family["variants"]], [-2.0, -1.0, 0.0, 1.0, 2.0])
        self.assertEqual(family["variants"][2]["accelerator_topology"], self.base_design["accelerator_topology"])
        self.assertEqual(len(family["semantic_sha256"]), 64)
        self.assertTrue(all(item["requires_field_rebuild"] for item in family["variants"]))
        self.assertEqual(family["variants"][2]["reflectron"], self.base_design["reflectron"])

    def test_rejects_nonphysical_inversion_and_fixed_electrode_motion(self) -> None:
        inverted = copy.deepcopy(self.request)
        object.__setattr__(
            inverted,
            "voltage_direction_v",
            {"repeller": 0.0, "intermediate1": 80.0, "intermediate2": -80.0, "exit": 0.0},
        )
        object.__setattr__(
            inverted,
            "voltage_abs_bounds_v",
            {"repeller": 0.0, "intermediate1": 200.0, "intermediate2": 200.0, "exit": 0.0},
        )
        with self.assertRaisesRegex(ValueError, "inverts"):
            derive_linear_control_family(self.base_design, inverted)
        fixed = copy.deepcopy(self.request)
        object.__setattr__(
            fixed, "voltage_direction_v", {"repeller": 1.0, "intermediate1": 1.0, "intermediate2": -1.0, "exit": 0.0}
        )
        with self.assertRaisesRegex(ValueError, "fixed electrode"):
            derive_linear_control_family(self.base_design, fixed)

    def test_rejects_geometry_topology_change(self) -> None:
        request = copy.deepcopy(self.request)
        object.__setattr__(request, "plane_direction_mm", {"intermediate2": -6.0, "exit": 0.0})
        object.__setattr__(request, "plane_abs_bounds_mm", {"intermediate2": 20.0, "exit": 0.0})
        with self.assertRaisesRegex(ValueError, "event topology"):
            derive_linear_control_family(self.base_design, request)

    def test_linear_offsets_do_not_reclose_the_nonlinear_focus_family(self):
        base = copy.deepcopy(self.base_design)
        family = derive_linear_control_family(base, self.request)
        self.assertEqual(base, self.base_design)
        for variant in family["variants"]:
            self.assertEqual(
                variant["accelerator_topology"]["planes_global_z_mm"],
                base["accelerator_topology"]["planes_global_z_mm"],
            )
            for electrode, direction in self.request.voltage_direction_v.items():
                self.assertEqual(
                    variant["accelerator_topology"]["potentials_v"][electrode],
                    base["accelerator_topology"]["potentials_v"][electrode] + variant["scale"] * direction,
                )
        self.assertEqual(family["schema_version"], 1)
        self.assertEqual(family["role"], "oa_linear_physical_control_family")
        self.assertEqual(family["scientific_qualification"], "not_granted")

    def test_current_schema_is_required_even_for_ordered_physical_values(self):
        with self.assertRaises(ValueError):
            derive_linear_control_family(_retired_design(), self.request)
        partial = {
            key: self.base_design[key]
            for key in ("schema_version", "role", "scientific_qualification", "accelerator_topology", "reflectron")
        }
        with self.assertRaises(ValueError):
            derive_linear_control_family(partial, self.request)

    def test_grid2_registration_and_nonzero_direction_remain_required(self):
        request = copy.deepcopy(self.request)
        object.__setattr__(request, "adjustable_electrodes", ("intermediate1",))
        with self.assertRaisesRegex(ValueError, "grid2"):
            derive_linear_control_family(self.base_design, request)
        request = copy.deepcopy(self.request)
        for field in ("voltage_direction_v", "plane_direction_mm", "reflectron_direction"):
            object.__setattr__(request, field, {name: 0.0 for name in getattr(request, field)})
        with self.assertRaisesRegex(ValueError, "identically zero"):
            derive_linear_control_family(self.base_design, request)

    def test_retired_linear_module_cannot_execute(self):
        import subprocess, sys, tempfile
        from pathlib import Path

        from tests.test_support.retirement import module_is_retired

        name = "msplatform.workflows.oa_tof_design.paper1_candidate_control"
        self.assertTrue(module_is_retired(name))
        with tempfile.TemporaryDirectory() as external:
            result = subprocess.run(
                [sys.executable, "-I", "-c",
                 "import runpy,sys; sys.path.insert(0,sys.argv[1]); sys.argv=[sys.argv[2],'--help']; runpy.run_module(sys.argv[0],run_name='__main__')",
                 str(Path(__file__).resolve().parents[4] / "src"), name],
                cwd=external, capture_output=True, text=True, check=False, timeout=30
            )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(name, result.stderr)


if __name__ == "__main__":
    unittest.main()
