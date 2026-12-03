from __future__ import annotations

import json
import subprocess
import sys
import tempfile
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
    def test_registered_comparison_selects_explicit_manifests_and_current_cli(self):
        execution = json.loads((PROJECT_ROOT / 'config/execution_profiles.json').read_text(encoding='utf-8'))
        profiles = {profile['profile_id']: profile for profile in execution['profiles']}
        comparison = profiles['oa_exported_cross_solver_reanalysis']
        self.assertNotIn('recorded_release_cross_solver_diagnostics', profiles)
        self.assertEqual(comparison['required_bindings'], ['diagnostic_manifest', 'flight_manifest', 'artifact_root', 'reserve_bytes'])
        self.assertEqual(comparison['tools'], ['python'])
        self.assertEqual(len(comparison['steps']), 1)
        command = comparison['steps'][0]['arguments'][0]
        self.assertEqual(command, 'oa-cross-solver-reanalysis')
        with tempfile.TemporaryDirectory() as working:
            process = subprocess.run([sys.executable, '-I', '-m', 'msplatform.cli', command, '--help'],
                cwd=working, capture_output=True, text=True, timeout=20, check=True)
        for name in comparison['required_bindings']:
            self.assertIn('--' + name.replace('_', '-'), process.stdout)

    def test_installed_entrypoints_require_explicit_roots_without_checkout_fallbacks(self):
        public_entries = (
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
        self.assertFalse(entry_source(
            "workflows/accelerator_transverse_field_uniformity/run_accelerator_transverse_field_uniformity.ps1"
        ).exists())
        self.assertFalse(entry_source("simion/workbench/run_n100_transport.ps1").exists())
        flight = entry_source("simion/workbench/run_candidate_flight.ps1").read_text(encoding="utf-8")
        self.assertIn("StoreCapacitySessionPath", flight)
        self.assertIn("Protect-ImmutablePaSource", flight)



if __name__ == "__main__":
    unittest.main()
