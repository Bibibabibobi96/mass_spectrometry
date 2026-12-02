from __future__ import annotations

import unittest
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src/msplatform/components/single_reflection_oa_tof"


def entry_source(relative: str) -> Path:
    root = PROJECT_ROOT.parents[3]
    if relative.startswith("workflows/"):
        return root / "src/msplatform/workflows/resources" / relative.rsplit("/", 1)[-1]
    if relative.startswith("simion/workbench/"):
        return root / "src/msplatform/adapters/simion/resources" / relative.rsplit("/", 1)[-1]
    if relative.startswith("tests/"):
        return root / "tests/components/single_reflection_oa_tof_mass_analyzer" / relative[len("tests/"):]
    return root / relative


class GovernedRunEntrypointTests(unittest.TestCase):
    def test_installed_entrypoints_require_explicit_roots_without_checkout_fallbacks(self):
        public_entries = (
            "workflows/cross_solver_diagnostics/run_cross_solver_diagnostics.ps1",
            "workflows/accelerator_transverse_field_uniformity/run_accelerator_transverse_field_uniformity.ps1",
            "simion/workbench/run_ideal_field_diagnostic.ps1",
        )
        for relative in public_entries:
            with self.subTest(entry=relative):
                source = entry_source(relative).read_text(encoding="utf-8")
                self.assertIn("$WorkspaceRoot", source)
                self.assertIn("$ArtifactRootPath", source)
                self.assertIn("$ScienceRoot", source)
                self.assertIn("$packageRoot", source)
                for fallback in (".venv", "PYTHONPATH", "Join-Path $repoRoot 'src"):
                    self.assertNotIn(fallback, source)
        transverse = entry_source(
            "workflows/accelerator_transverse_field_uniformity/run_accelerator_transverse_field_uniformity.ps1"
        ).read_text(encoding="utf-8")
        self.assertIn("particle_tracing=$false", transverse)
        self.assertNotIn("particle_tracking", transverse)
        self.assertFalse(entry_source("simion/workbench/run_n100_transport.ps1").exists())
        flight = entry_source("simion/workbench/run_candidate_flight.ps1").read_text(encoding="utf-8")
        self.assertIn("StoreCapacitySessionPath", flight)
        self.assertIn("Protect-ImmutablePaSource", flight)



if __name__ == "__main__":
    unittest.main()
