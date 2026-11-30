from __future__ import annotations

import importlib
import unittest
import json
from pathlib import Path

import numpy as np

from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.components.rf_multipole.official_particle_table import (
    generate,
    generate_canonical,
)


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"


REPO_ROOT = Path(__file__).resolve().parents[4]

class OfficialParticleTableTests(unittest.TestCase):
    def test_former_analysis_module_is_absent(self) -> None:
        with self.assertRaises(ModuleNotFoundError) as caught:
            importlib.import_module("msplatform.analysis.generate_official_particle_table")
        self.assertEqual(caught.exception.name, "msplatform.analysis.generate_official_particle_table")

    def test_n100_is_n1000_prefix(self) -> None:
        self.assertTrue(np.array_equal(generate(100), generate(1000)[:100]))

    def test_nonstandard_positive_count_preserves_master_prefix(self) -> None:
        rows = generate(25)
        self.assertEqual(rows.shape, (25, 11))
        self.assertTrue(np.array_equal(rows, generate(1000)[:25]))

    def test_invalid_count_is_rejected(self) -> None:
        for count in (0, -1, True, 1.5):
            with self.subTest(count=count):
                with self.assertRaisesRegex(ValueError, "positive integer"):
                    generate(count)

    def test_canonical_projection_uses_governed_release_plane_and_same_energy(self) -> None:
        resolved = json.loads(
            (REPO_ROOT / "src/msplatform/components/rf_multipole/variants/quadrupole/config/resolved_design_official.json").read_text()
        )
        rows = generate_canonical(100, resolved)
        release = resolved["interfaces_mm"]["entrance"]["release_plane_z_mm"]
        self.assertEqual({float(row["z_mm"]) for row in rows}, {release})
        ion = generate(100)
        for source, row in zip(ion, rows, strict=True):
            self.assertAlmostEqual(
                kinetic_energy_ev(
                    float(row["mass_amu"]),
                    float(row["vx_m_s"]),
                    float(row["vy_m_s"]),
                    float(row["vz_m_s"]),
                ),
                source[8],
                places=10,
            )


if __name__ == "__main__":
    unittest.main()
