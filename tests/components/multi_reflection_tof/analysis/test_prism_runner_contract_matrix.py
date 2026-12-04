"""Bounded MR transport entry and remaining PowerShell source contracts."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/multi_reflection_tof"
ANALYSIS = PROJECT.parents[3] / "src/msplatform/applications"
RUNNERS = PROJECT.parents[3] / "src/msplatform/workflows/resources"


class PrismRunnerContractMatrixTests(unittest.TestCase):
    def test_heavy_python_entries_enforce_the_same_resource_stage(self) -> None:
        cases = (
            ("mr_prism_coverage.py", "MRTOF_TWO_PRISM_SEGMENTED_COVERAGE_ANALYSIS=PASS"),
            ("mr_prism_continuation.py", "MRTOF_TWO_PRISM_SEGMENTED_CONTINUATION=PASS"),
        )
        for script, marker in cases:
            with self.subTest(script=script):
                source = (ANALYSIS / script).read_text(encoding="utf-8-sig")
                self.assertIn("ensure_heavy_entry(", source)
                self.assertIn('role="GATE", stage="theory_compute"', source)
                if marker is not None:
                    self.assertIn(marker, source)
        continuation = (ANALYSIS / "mr_prism_continuation.py").read_text(
            encoding="utf-8-sig"
        )
        self.assertIn("load_segmented_operating_authority(", continuation)
        self.assertIn('"target_tangent_ratio": target_tangent_ratio', continuation)

    def test_downstream_iteration_is_bounded_resumable_and_reuses_one_session(self) -> None:
        source = (RUNNERS / "mr_workpoint_iteration.ps1").read_text(encoding="utf-8-sig")
        for token in (
            "msplatform.inputs.oa_mr.OaMrContinuousFlightRequest", "NativeCorridorBankRunPath is required",
            "NativeCorridorBankRunPath requires NativeSystemRuntimeBundlePath.",
            "NativeRuntimeCheckpoint=$nativeRuntimeSession.checkpoint_path",
            "Stripe1VoltageV=$Voltages[0]", "Prism1VoltageV=$prisms[0]",
            "native_corridor_private_fast_adjust_family__four_instances__n1", "maximumIterations",
            "iteration_lineage.json", "parent_manifest=$previousManifest",
            "child_manifest_sha256", "iteration_{0:D2}_decision.json",
            "__sim__simion__mrtof-downstream-auto-workpoint",
            "$childRunId = '{0}-iter-{1:D2}'", "terminal_reason='solver_failure'",
            "PackagePath", "-CapacityWorkflowSession $capacitySession",
            "Update-WorkpointSourceProtection", "Protect-WorkpointSourcePath",
            "native_corridor_protection_renewal.json", "--cache-protection-renewal",
            "$operatingCacheKey = [string]$cacheBinding.cache_key",
            "ResumeSuccessfulChildManifest", "if (-not $resumeThisIteration)",
            "Child materialization does not match the controller's requested voltage vector",
            "ResumeParentCheckpoint", "$startIteration = [int]$checkpoint.next_iteration",
            "Write-VerifiedRunManifest",
        ):
            self.assertIn(token, source, token)
        for token in (
            "Refine-", "while ($true)", "__workflow__simion__",
            "Invoke-CapacityProtectionLease", "CapacityProtectionLeaseId=",
            "CapacityTargetGiB", "CapacityMinimumFreeGiB", "CapacityBaselineReceipt",
            "SupersededCacheAuthorization", "LocalWorkbenchRunPath",
            "LocalResponseFamilyRunPath", "LocalRegionOverrideWorkbenchRunPath",
            "LocalRegionOverrideRegions", "LocalHandoffSelectionRunPath",
            "RuntimeCentralStripeResponse", "BootstrapGlobalOperatingPa",
            "standalone_response_linear_composition__no_refine",
        ):
            self.assertNotIn(token, source, token)
        argument_binding = source.index("NativeRuntimeCheckpoint=$nativeRuntimeSession.checkpoint_path")
        loop = source.index("for ($iteration = $startIteration;")
        self.assertLess(argument_binding, loop)
        native_checkpoint = source.index("Save-NativeWorkflowCheckpoint -Reason", loop)
        native_release = source.index("foreach($guard in $sourceGuards)", native_checkpoint)
        self.assertLess(native_checkpoint, native_release)


    def test_remaining_stripe_runners_copy_the_exact_declared_sources(self) -> None:
        """Exercise actual source-list/Copy-VerifiedRunInput transport, not a solver."""
        powershell = shutil.which("pwsh")
        if not powershell:
            self.skipTest("PowerShell 7 required")
        expected_runner_names = ("dual_stripe_operating_seed_action.ps1", "mirror_exact_k_operating_point_action.ps1")
        repository = PROJECT.parents[3]
        harness = r"""param($Repository,$Output)
$ErrorActionPreference='Stop'
$tokens=$null;$errors=$null
$support=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repository 'src/msplatform/execution/resources/run_artifact_support.ps1'),[ref]$tokens,[ref]$errors)
if($errors.Count){throw 'Public input-copy source parse failed'}
$copy=@($support.FindAll({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Copy-VerifiedRunInput'},$true))
if($copy.Count-ne1){throw 'Public input-copy function must be unique'}
. ([scriptblock]::Create($copy[0].Extent.Text))
$reports=@()
foreach($name in @('dual_stripe_operating_seed_action.ps1','mirror_exact_k_operating_point_action.ps1')){
 $tokens=$null;$errors=$null
 $tree=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repository ('src/msplatform/applications/resources/'+$name)),[ref]$tokens,[ref]$errors)
 if($errors.Count){throw 'Actual runner parse failed'}
 $lists=@($tree.FindAll({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$sourcePaths'},$true))
 $copies=@($tree.FindAll({param($n)$n-is[Management.Automation.Language.ForStatementAst]-and$n.Extent.Text.Contains('Copy-VerifiedRunInput -Source $source -Destination $destination')},$true))
 if($lists.Count-ne1-or$copies.Count-ne1){throw 'Actual source declaration/copy boundary must be unique'}
 . ([scriptblock]::Create($lists[0].Extent.Text))
 $repoRoot=$Repository;$packageRoot=Join-Path $Repository 'src/msplatform';$sourceDir=Join-Path $Output $name
 New-Item -ItemType Directory -Path $sourceDir|Out-Null
 $sourceInputs=[ordered]@{};$configuration=@{inputs=$sourceInputs};$inputDir=$sourceDir;$sourceChecks=@()
 . ([scriptblock]::Create($copies[0].Extent.Text))
 $rows=@()
 for($index=0;$index-lt$sourcePaths.Count;$index++){
  $key='analytic_source_{0:D2}'-f($index+1)
  $rows+=@{relative=$sourcePaths[$index];key=$key;frozen=$sourceInputs[$key];source=$sourceChecks[$index].source;checked_frozen=$sourceChecks[$index].frozen;sha256=(Get-FileHash -LiteralPath $sourceInputs[$key] -Algorithm SHA256).Hash}
 }
 $reports+=@{runner=$name;paths=@($sourcePaths);input_count=$sourceInputs.Count;check_count=$sourceChecks.Count;rows=$rows}
}
ConvertTo-Json -InputObject @($reports) -Depth 8 -Compress
"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            script = root / "actual-source-copy.ps1"
            script.write_text(harness, encoding="utf-8")
            completed = subprocess.run([powershell, "-NoProfile", "-File", str(script),
                str(repository), str(root)], cwd=repository, capture_output=True,
                text=True, encoding="utf-8", timeout=30, check=False)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            reports = json.loads(completed.stdout)
            self.assertEqual({row["runner"] for row in reports}, set(expected_runner_names))
            for report in reports:
                with self.subTest(runner=report["runner"]):
                    paths = report["paths"]
                    if report["runner"] == "mirror_exact_k_operating_point_action.ps1":
                        self.assertEqual(paths[-1], "src\\msplatform\\applications\\resources\\mirror_exact_k_operating_point_action.ps1")
                        self.assertNotIn("src\\msplatform\\workflows\\mr_design\\__init__.py", paths)
                        self.assertNotIn("src\\msplatform\\workflows\\mr_design\\dual_stripe_operating_seed.py", paths)
                    else:
                        self.assertIn("src\\msplatform\\applications\\resources\\dual_stripe_operating_seed_action.ps1", paths)
                        self.assertNotIn("src\\msplatform\\workflows\\mr_design\\__init__.py", paths)
                    for owner in ("src\\msplatform\\components\\multi_reflection_tof\\mirror_exact_k.py",
                                  "src\\msplatform\\results\\mr_exact_k_records.py",
                                  "src\\msplatform\\applications\\mr_exact_k.py"):
                        self.assertEqual(paths.count(owner), 1)
                    self.assertNotIn("src\\msplatform\\workflows\\mr_design\\mirror_exact_k_operating_point.py", paths)
                    stripe_path = "src\\msplatform\\components\\multi_reflection_tof\\dual_stripe_l0.py"
                    self.assertEqual(paths.count(stripe_path), 1)
                    stripe_rows = [row for row in report["rows"] if row["relative"] == stripe_path]
                    self.assertEqual(len(stripe_rows), 1)
                    self.assertEqual(stripe_rows[0]["key"], f"analytic_source_{paths.index(stripe_path) + 1:02d}")
                    self.assertEqual(report["input_count"], len(paths))
                    self.assertEqual(report["check_count"], len(paths))
                    self.assertEqual(len(report["rows"]), len(paths))
                    for index, row in enumerate(report["rows"], 1):
                        source = repository / row["relative"]
                        frozen = Path(row["frozen"])
                        self.assertEqual(row["key"], f"analytic_source_{index:02d}")
                        self.assertEqual(Path(row["source"]), source)
                        self.assertEqual(row["checked_frozen"], row["frozen"])
                        self.assertEqual(frozen.name, source.name if report["runner"] == "mirror_exact_k_operating_point_action.ps1" else f"source_{index:02d}" + source.suffix)
                        self.assertEqual(frozen.read_bytes(), source.read_bytes())
                        self.assertEqual(hashlib.sha256(source.read_bytes()).hexdigest(), row["sha256"].lower())
                    self.assertEqual(paths.count("src\\msplatform\\contracts\\drift_phase_contract.py"), 1)



if __name__ == "__main__":
    unittest.main()
