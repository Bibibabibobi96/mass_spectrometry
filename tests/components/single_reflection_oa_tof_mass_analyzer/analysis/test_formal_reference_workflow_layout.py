from __future__ import annotations

import unittest
import base64
import re
import subprocess
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src/msplatform/components/single_reflection_oa_tof"


class FormalReferenceWorkflowLayoutTests(unittest.TestCase):

    def test_retired_lifecycle_and_native_stable_entries_are_absent(self):
        resources=PROJECT_ROOT.parents[1]/'workflows/resources'
        self.assertFalse((resources/'oatof_lifecycle_preflight.ps1').exists())
        self.assertFalse((resources/'verify_stable_entry.ps1').exists())
        from msplatform.results.oa_simion_history import read_historical_simion_delivery
        self.assertTrue(callable(read_historical_simion_delivery))

    def test_geometry_gate_is_source_only_and_requires_explicit_python(self):
        gate=(PROJECT_ROOT.parents[3]/'tools/repository/verify_oa_geometry.ps1').read_text(encoding='utf-8')
        self.assertIn('[Parameter(Mandatory=$true)][string]$PythonExe',gate)
        for retired in ('Assert-OaTofFormalAssetsReadable','Resolve-RunArtifactRoot','New-OaTofFormalSimionRuntime',
                        'formal_assets.json','formal_validation.json','$formalMph','$formalCadAssembly','PreparedRuntime','& $SimionExe'):
            self.assertNotIn(retired,gate)
        self.assertIn('verify_geometry_derivation',gate)
        self.assertIn('msplatform.applications.oa_geometry_publication --check',gate)
        self.assertIn("GEOMETRY_CONTRACT_STATUS=PASS",gate)

    def test_managed_builder_source_gate_requires_deferred_stage_summary(self):
        gate = (PROJECT_ROOT.parents[3] / "tools/repository/verify_oa_geometry.ps1").read_text(encoding="utf-8")
        builder = (PROJECT_ROOT.parents[1] / "applications/resources" / "build_oatof_simion_runtime.ps1").read_text(encoding="utf-8")
        helpers = "\n".join(re.findall(r"(?ms)^function Assert-(?:Not)?Contains\([^\n]*\n.*?^\}", gate))
        checks = "\n".join(line for line in gate.splitlines() if line.startswith("Assert-Contains $deliveryBuilder"))
        guard = "if (-not $DeferRunFinalization)"
        for kind, source in (("current", builder), ("false_summary", builder.replace("run_finalization_deferred=$true", "run_finalization_deferred=$false")),
                             ("missing_guard", builder.replace(guard, "if ($false)"))):
            with self.subTest(kind=kind):
                payload = base64.b64encode(source.encode("utf-8")).decode("ascii")
                script = "$ErrorActionPreference='Stop'\n" + helpers + "\n" + (
                    "$deliveryBuilder=[Text.Encoding]::UTF8.GetString([Convert]::FromBase64String('" + payload + "'))\n"
                ) + checks
                result = subprocess.run(["pwsh", "-NoProfile", "-Command",
                    "$ErrorActionPreference='Stop'; & ([scriptblock]::Create([Console]::In.ReadToEnd()))"],
                    input=script, cwd=PROJECT_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30)
                if kind == "current":
                    self.assertEqual(result.returncode, 0, result.stderr)
                else:
                    self.assertNotEqual(result.returncode, 0)





    def test_repository_gate_runs_current_scientific_checks_with_selected_python(self):
        gate = (
            PROJECT_ROOT.parents[3] / "tools/repository/oatof_verify.ps1"
        ).read_text(encoding="utf-8")
        geometry_gate = (
            PROJECT_ROOT.parents[3] / "tools/repository/verify_oa_geometry.ps1"
        ).read_text(encoding="utf-8")
        self.assertNotIn('msplatform.applications.oa_geometry_publication --check', gate)
        self.assertEqual(geometry_gate.count('msplatform.applications.oa_geometry_publication --check'), 1)
        self.assertIn('test_reflectron_derivatives_match_independent_finite_difference', gate)
        self.assertIn("verify_oa_geometry.ps1') -PythonExe $python", gate)
        self.assertIn('& $python -m tools.repository.gate_unittest @testModules', gate)
        self.assertNotIn('verify_reference_analysis.ps1', gate)

    def test_native_geometry_observation_has_a_separate_explicit_current_owner(self):
        gate=(PROJECT_ROOT.parents[3]/'tools/repository/verify_oa_geometry.ps1').read_text(encoding='utf-8')
        self.assertNotIn('allowedFormalResultStatuses',gate)
        native=(PROJECT_ROOT.parents[1]/'adapters/simion/resources/verify_oa_diagnostic_runtime.ps1').read_text(encoding='utf-8')
        self.assertIn('[Parameter(Mandatory=$true)][string]$PreparedRuntime',native)
        self.assertIn('verify_iob_runtime_contract.ps1',native)
        self.assertIn('verify_oatof_runtime.lua',native)
        self.assertNotIn('Assert-OaTofFormalAssetsReadable',native)




if __name__ == "__main__":
    unittest.main()
