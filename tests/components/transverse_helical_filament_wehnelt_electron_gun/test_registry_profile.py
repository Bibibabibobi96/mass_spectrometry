"""Project capability binding; full registry freshness belongs to its common owner."""
from __future__ import annotations

import json
from pathlib import Path
import unittest

from msplatform.contracts.particle_physics import ELECTRON_MASS_U
from tools.repository.build_project_registry import validate_descriptor

REPO_ROOT = Path(__file__).resolve().parents[3]
PROJECT_ROOT = REPO_ROOT / "src/msplatform/components/transverse_helical_filament_wehnelt_electron_gun"


class RegistryProfileTests(unittest.TestCase):
    def test_shared_registry_accepts_and_exposes_profile(self) -> None:
        path = PROJECT_ROOT / "config/project.json"
        project = json.loads(path.read_text(encoding="utf-8"))
        validate_descriptor(project, path, REPO_ROOT)
        self.assertIsNone(project["contracts"]["execution"])
        self.assertFalse((PROJECT_ROOT / "config/execution_profiles.json").exists())
        self.assertIn("wehnelt_thermal_electron_transport", [c["capability_id"] for c in project["capabilities"]])
        self.assertFalse((REPO_ROOT / "src/msplatform/workflows/resources/wehnelt_build_only.ps1").exists())
        self.assertFalse((REPO_ROOT / "src/msplatform/adapters/comsol/matlab/build_wehnelt_build_only_task.m").exists())
        self.assertFalse((REPO_ROOT / "src/msplatform/adapters/comsol/matlab/write_wehnelt_build_only_report.m").exists())

    def test_retired_compiled_inputs_are_rejected(self) -> None:
        from msplatform.cli import _build_parser
        with self.assertRaises(SystemExit):
            _build_parser().parse_args(["wehnelt-build-only", "--baseline", "baseline.json",
                "--numerical-modes", "modes.json", "--particle-count", "1",
                "--compiled-inputs", "old.json",
                "--execution-environment", "env.json", "--environment-profile", "local",
                "--workspace", "workspace", "--artifact-root", "store"])

    def test_public_capability_admits_explicit_build_inputs(self) -> None:
        from msplatform.capabilities import capabilities

        baseline = json.loads((PROJECT_ROOT / "config/baseline.json").read_bytes())
        modes = json.loads((PROJECT_ROOT / "config/numerical_modes.json").read_bytes())
        result = capabilities(dict(schema_version=1, operation="build_wehnelt_model",
            arguments=dict(baseline=baseline, modes=modes, mode_id="build_only_smoke", evidence_particle_count=1)))
        self.assertEqual(result["contract_status"], "accepted")
        self.assertEqual(result["native_qualification"], "not_granted")


if __name__ == "__main__":
    unittest.main()
