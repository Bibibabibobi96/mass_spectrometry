"""Cross-language physical-constant provenance and duplicate-literal regression."""
from __future__ import annotations

from pathlib import Path
import tempfile
import unittest

from msplatform.contracts.particle_physics import AMU_KG, ELEMENTARY_CHARGE_C
from tools.repository.build_physics_resources import MATLAB_OUTPUT, render_matlab


class PhysicsResourceTests(unittest.TestCase):
    def test_generated_matlab_resource_matches_authority_and_has_units(self) -> None:
        text = render_matlab()
        self.assertEqual(MATLAB_OUTPUT.read_text(encoding="utf-8"), text)
        self.assertIn("'atomic_mass_constant_kg', 1.66053906660e-27", text)
        self.assertEqual(AMU_KG, 1.66053906660e-27)
        self.assertIn(f"'elementary_charge_c', {ELEMENTARY_CHARGE_C}", text)
        self.assertIn("'dataset_id', 'repository_reference_physics_v1'", text)
        self.assertIn("'atomic_mass_constant_kg', 'kg'", text)
        self.assertIn("'elementary_charge_c', 'C'", text)

    def test_stale_resource_is_rejected(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / "constants.m"
            output.write_text("stale", encoding="utf-8")
            self.assertNotEqual(output.read_text(encoding="utf-8"), render_matlab())
            output.write_text(render_matlab(), encoding="utf-8")
            self.assertEqual(output.read_text(encoding="utf-8"), render_matlab())

    def test_active_matlab_consumers_do_not_duplicate_numeric_constants(self) -> None:
        names = (
            "configure_oatof_segmented_output.m", "export_finite_3d_particle_outputs.m",
            "solve_finite_3d_transport.m", "solve_deterministic_rf_quadrupole_particles.m",
            "oatof_configure_particle_model.m", "private/oatof_build_saved_particle_solution.m",
        )
        for name in names:
            with self.subTest(name=name):
                text = (MATLAB_OUTPUT.parent / name).read_text(encoding="utf-8")
                self.assertIn("repository_particle_physics", text)
                self.assertNotRegex(text, r"1\.66054|1\.602176|9\.109383")


if __name__ == "__main__":
    unittest.main()
