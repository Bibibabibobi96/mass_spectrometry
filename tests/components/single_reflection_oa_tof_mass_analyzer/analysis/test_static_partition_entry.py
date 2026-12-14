"""Thin actual SFI PowerShell entry tests; public scheduling faults live in common."""
from pathlib import Path
import json
import os
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[4] / "src/msplatform/components/single_reflection_oa_tof"
MODULE = "tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_fixture"


class StaticPartitionEntryTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="sfi_partition_")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.project = self.root / "src/msplatform/components/single_reflection_oa_tof"
        (self.project / "config").mkdir(parents=True)
        (self.root / "common").mkdir()
        self.workflow_resources = self.root / "src/msplatform/workflows/resources"
        self.workflow_resources.mkdir(parents=True)
        self.gate = self.root / "tools/repository/oatof_verify.ps1"
        self.gate.parent.mkdir(parents=True)
        shutil.copyfile(PROJECT.parents[3] / "tools/repository/oatof_verify.ps1", self.gate)
        (self.project / "config/project.json").write_text(json.dumps({
            "schema_version": 2,
            "project_id": "single_reflection_oa_tof_mass_analyzer",
            "asset_references": {"identity_contract": "config/formal_assets.json"},
        }))
        (self.workflow_resources / "oatof_lifecycle_preflight.ps1").write_text("# Original preflight's domain fixture boundary.\n")
        (self.gate.parent / "verify_oa_geometry.ps1").write_text(r"""
param($PythonExe)
Add-Content -LiteralPath $env:SFI_CALLS -Value 'verify_geometry_contract'
& $PythonExe -m msplatform.applications.oa_geometry_publication --check
if ($LASTEXITCODE -ne 0) { throw 'Resolved geometry or generated SIMION inputs are stale.' }
$global:LASTEXITCODE=0
if ($env:SFI_FAIL -eq 'geometry') { $global:LASTEXITCODE=19 }
""")
        resources = self.root / "src/msplatform/execution/resources"
        resources.mkdir(parents=True)
        (resources / "workspace_paths.ps1").write_text(
            "function Resolve-PlatformArtifactPath { param($ArtifactRoot,$RelativePath,$Python) "
            "return (Join-Path $ArtifactRoot (@('platform')+@($RelativePath)-join'/')) }\n"
            "function Resolve-RunArtifactRoot { param($ArtifactRoot,$OwnerKind,$OwnerId,$Python) "
            "return (Join-Path $ArtifactRoot \"components/$OwnerId\") }\n"
        )
        (resources / "host_execution_lease.ps1").write_text(
            "function Enter-HostExecutionLease { param($Role,$Stage) return @{inherited=$false} }\n"
            "function Exit-HostExecutionLease { param($Lease) }\n")
        (resources / "host_resource_policy.json").write_text("{}\n")
        self.python = self.root / "python_fixture.ps1"
        self.python.write_text(r"""
Add-Content -LiteralPath $env:SFI_CALLS -Value ($args -join ' ')
$global:LASTEXITCODE=0
if (($env:SFI_FAIL -eq 'preflight' -and ($args -contains 'msplatform.components.orthogonal_accelerator.accelerator_time_focus') -and ($args -contains '--self-test')) -or
    ($env:SFI_FAIL -eq 'sync' -and ($args -join ' ') -match 'applications.oa_geometry_publication') -or
    ($env:SFI_FAIL -eq 'tests' -and ($args -join ' ') -match 'tools.repository.gate_unittest')) {
 $global:LASTEXITCODE=19
}
""")
        fixture = self.root / "tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_fixture.py"
        fixture.parent.mkdir(parents=True)
        fixture.write_text("# Chosen fixture module; Python body not run by this PS wiring test.\n")
        self.index = 0

    def invoke(self, options="", fail=""):
        self.index += 1
        calls = self.root / f"calls_{self.index}.txt"
        env = dict(os.environ, SFI_CALLS=str(calls), SFI_FAIL=fail)
        quote = lambda value: "'" + str(value).replace("'", "''") + "'"
        command = f"& {quote(self.gate)} -PythonExe {quote(self.python)} {options}"
        result = subprocess.run(["pwsh", "-NoProfile", "-Command", command], cwd=self.root,
                                env=env, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        recorded = calls.read_text(encoding="utf-8-sig").splitlines() if calls.exists() else []
        return result, recorded

    def test_retired_hosted_entry_is_absent(self):
        old = PROJECT.parents[3] / "src/msplatform/workflows/resources/oatof_verify.ps1"
        self.assertFalse(old.exists())
        result = subprocess.run(["pwsh", "-NoProfile", "-File", str(old)],
                                cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(result.returncode, 0)

    def test_actual_entry_preflight_once_and_selected_boundary(self):
        direct, calls = self.invoke(f"-SelectedTestModules @('{MODULE}')")
        self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
        self.assertEqual(sum('accelerator_time_focus --self-test' in x for x in calls), 1)
        self.assertEqual(sum('applications.oa_geometry_publication' in x for x in calls), 1)
        self.assertEqual(sum('verify_geometry_contract' in x for x in calls), 1)
        self.assertEqual(sum('tools.repository.gate_unittest' in x for x in calls), 1)
        self.assertIn(MODULE, calls[-1])
        fallback_methods = (
            'test_current_baseline_reproduces_uncoupled_reflectron',
            'test_reflectron_derivatives_match_independent_finite_difference',
            'test_coupled_time_retains_accelerator_time',
        )
        self.assertCountEqual([method for call in calls for method in fallback_methods if method in call], fallback_methods)
        self.assertIn('FULL_PROJECT_GATE=False', direct.stdout)
        theory = MODULE.rsplit('.', 1)[0] + '.test_oatof_longitudinal_theory'
        (self.root / (theory.replace('.', '/') + '.py')).write_text("# Selected theory fixture\n")
        selected_theory, theory_calls = self.invoke(f"-SelectedTestModules @('{theory}')")
        self.assertEqual(selected_theory.returncode, 0, selected_theory.stdout + selected_theory.stderr)
        self.assertFalse(any(method in call for call in theory_calls for method in fallback_methods))
        self.assertEqual(sum('tools.repository.gate_unittest ' + theory in x for x in theory_calls), 1)
        parent, parent_calls = self.invoke('-PreflightOnly')
        self.assertEqual(parent.returncode, 0, parent.stdout + parent.stderr)
        self.assertEqual(sum('accelerator_time_focus --self-test' in x for x in parent_calls), 1)
        self.assertFalse(any('tools.repository.gate_unittest' in x for x in parent_calls))
        self.assertEqual(sum('verify_geometry_contract' in x for x in parent_calls), 1)
        self.assertFalse(any(method in call for call in parent_calls for method in fallback_methods))
        selected, selected_calls = self.invoke(f"-PreflightValidated -SelectedTestModules @('{theory}')")
        self.assertEqual(selected.returncode, 0, selected.stdout + selected.stderr)
        self.assertEqual(selected_calls, [f'-m tools.repository.gate_unittest {theory}'])

    def test_preflight_and_selected_failure_propagate(self):
        result, calls = self.invoke(f"-SelectedTestModules @('{MODULE}')", fail='preflight')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Accelerator theory self-test failed', result.stderr)
        self.assertFalse(any('tools.repository.gate_unittest' in x for x in calls))
        result, calls = self.invoke(f"-SelectedTestModules @('{MODULE}')", fail='sync')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Resolved geometry or generated SIMION inputs are stale', result.stderr)
        self.assertEqual(sum('verify_geometry_contract' in x for x in calls), 1)
        self.assertEqual(sum('applications.oa_geometry_publication' in x for x in calls), 1)
        self.assertFalse(any('tools.repository.gate_unittest' in x for x in calls))
        result, calls = self.invoke(f"-SelectedTestModules @('{MODULE}')", fail='geometry')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Static cross-solver geometry gate failed', result.stderr)
        self.assertFalse(any('tools.repository.gate_unittest' in x for x in calls))
        result, calls = self.invoke(f"-PreflightValidated -SelectedTestModules @('{MODULE}')", fail='tests')
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('Python analysis tests failed', result.stderr)
        self.assertEqual(len(calls), 1)

    def test_named_activities_and_invalid_modules_fail_before_any_work(self):
        for options in (
            '-ParameterizedGeometrySmoke -PreflightOnly', '-RecordedReleaseVerification -PreflightOnly',
            '-CandidateComsolSync -PreflightValidated:$false', '-CandidateCadReport -PreflightOnly:$false',
            '-ParameterizedGeometrySmoke -CandidateCadReport',
            '-Level Candidate', '-Level Formal',
            f"-SelectedTestModules @('{MODULE}','{MODULE}')",
            "-SelectedTestModules @('common.contracts.test_fixture')",
            "-SelectedTestModules @('tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_missing')",
            '-PreflightValidated',
        ):
            with self.subTest(options=options):
                result, calls = self.invoke(options)
                self.assertNotEqual(result.returncode, 0)
                self.assertEqual(calls, [])


if __name__ == '__main__':
    unittest.main()
