# Run the OA–TOF geometry freshness gate once

Base d8e0f883aaa05115d5161292e0132ef3b07a0af1. Source-only patch starts at first diff line, ends at EOF including LF, raw SHA-256 `0b17dfdc603f4ba3e7b39ce9c76a999aded2571090cea4faa592cb0588d743bb`. This is a separate follow-on to installed OA read-only authority; no overlap with that three-file patch, and no new prerequisites. Reconcile this candidate with the test selection/old OA owner retirements rather than reintroducing a retired path. Do not merge the handoff branch or run the full Repository.

The OA outer PowerShell gate invoked OA design and publication checks even though the geometry verifier already calls publication, and publication checks the same exact resolved JSON. Keep one call via the existing verifier, before the independent theory tests. Only duplicated generated freshness checks are removed; the inner verifier and scientific assertions, independent theory, resource admission, preflight-only/validated and assorted failure paths remain. Existing fixtures no longer set up dead common/workflow directories or obsolete project config. Verified two exact scoped script modules with real PowerShell 7.5.4 and CPython3.11 (9/9), using their existing fixtures rather than claiming native execution. 18 additions and 36 deletions overall, zero files added, no production changes; no solver/time benchmark. Keep the candidate queued behind the in-progress installed read-only integration if useful.

diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_formal_reference_workflow_layout.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_formal_reference_workflow_layout.py
index 2d146c1..ba8b85a 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_formal_reference_workflow_layout.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_formal_reference_workflow_layout.py
@@ -58,7 +58,8 @@ class FormalReferenceWorkflowLayoutTests(unittest.TestCase):
         gate = (
             PROJECT_ROOT.parents[3] / "tools/repository/oatof_verify.ps1"
         ).read_text(encoding="utf-8")
-        self.assertIn('msplatform.applications.oa_geometry_publication --check', gate)
+        self.assertNotIn('msplatform.applications.oa_geometry_publication --check', gate)
+        self.assertNotIn('msplatform.applications.oa_design --check', gate)
         self.assertIn('test_reflectron_derivatives_match_independent_finite_difference', gate)
         self.assertIn("verify_oa_geometry.ps1') -PythonExe $python", gate)
         self.assertIn('& $python -m tools.repository.gate_unittest @testModules', gate)
diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_static_partition_entry.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_static_partition_entry.py
index 7af897b..9d406ca 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_static_partition_entry.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_static_partition_entry.py
@@ -1,6 +1,5 @@
-"""Thin actual SFI PowerShell entry tests; public scheduling faults live in common."""
+"""Exercise the actual OA–TOF gate routing without running solver tests."""
 from pathlib import Path
-import json
 import os
 import shutil
 import subprocess
@@ -13,28 +12,19 @@ MODULE = "tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_
 
 class StaticPartitionEntryTests(unittest.TestCase):
     def setUp(self):
-        self.temporary = tempfile.TemporaryDirectory(prefix="sfi_partition_")
+        self.temporary = tempfile.TemporaryDirectory(prefix="oatof_partition_")
         self.addCleanup(self.temporary.cleanup)
         self.root = Path(self.temporary.name)
         self.project = self.root / "src/msplatform/components/single_reflection_oa_tof"
         (self.project / "config").mkdir(parents=True)
-        (self.root / "common").mkdir()
-        self.workflow_resources = self.root / "src/msplatform/workflows/resources"
-        self.workflow_resources.mkdir(parents=True)
         self.gate = self.root / "tools/repository/oatof_verify.ps1"
         self.gate.parent.mkdir(parents=True)
         shutil.copyfile(PROJECT.parents[3] / "tools/repository/oatof_verify.ps1", self.gate)
-        (self.project / "config/project.json").write_text(json.dumps({
-            "schema_version": 2,
-            "project_id": "single_reflection_oa_tof_mass_analyzer",
-            "asset_references": {"identity_contract": "config/formal_assets.json"},
-        }))
-        (self.workflow_resources / "oatof_lifecycle_preflight.ps1").write_text("# Original preflight's domain fixture boundary.\n")
         (self.gate.parent / "verify_oa_geometry.ps1").write_text(r"""
 param($PythonExe)
-Add-Content -LiteralPath $env:SFI_CALLS -Value 'verify_geometry_contract'
+Add-Content -LiteralPath $env:OATOF_CALLS -Value 'verify_geometry_contract'
 $global:LASTEXITCODE=0
-if ($env:SFI_FAIL -eq 'geometry') { $global:LASTEXITCODE=19 }
+if ($env:OATOF_FAIL -eq 'geometry') { $global:LASTEXITCODE=19 }
 """)
         resources = self.root / "src/msplatform/execution/resources"
         resources.mkdir(parents=True)
@@ -50,11 +40,10 @@ if ($env:SFI_FAIL -eq 'geometry') { $global:LASTEXITCODE=19 }
         (resources / "host_resource_policy.json").write_text("{}\n")
         self.python = self.root / "python_fixture.ps1"
         self.python.write_text(r"""
-Add-Content -LiteralPath $env:SFI_CALLS -Value ($args -join ' ')
+Add-Content -LiteralPath $env:OATOF_CALLS -Value ($args -join ' ')
 $global:LASTEXITCODE=0
-if (($env:SFI_FAIL -eq 'preflight' -and ($args -join ' ') -match 'applications.oa_design') -or
-    ($env:SFI_FAIL -eq 'sync' -and ($args -join ' ') -match 'applications.oa_geometry_publication') -or
-    ($env:SFI_FAIL -eq 'tests' -and ($args -join ' ') -match 'tools.repository.gate_unittest')) {
+if (($env:OATOF_FAIL -eq 'theory' -and ($args -join ' ') -match 'accelerator_time_focus --self-test') -or
+    ($env:OATOF_FAIL -eq 'tests' -and ($args -join ' ') -match 'tools.repository.gate_unittest')) {
  $global:LASTEXITCODE=19
 }
 """)
@@ -66,7 +55,7 @@ if (($env:SFI_FAIL -eq 'preflight' -and ($args -join ' ') -match 'applications.o
     def invoke(self, options="", fail=""):
         self.index += 1
         calls = self.root / f"calls_{self.index}.txt"
-        env = dict(os.environ, SFI_CALLS=str(calls), SFI_FAIL=fail)
+        env = dict(os.environ, OATOF_CALLS=str(calls), OATOF_FAIL=fail)
         quote = lambda value: "'" + str(value).replace("'", "''") + "'"
         command = f"& {quote(self.gate)} -PythonExe {quote(self.python)} {options}"
         result = subprocess.run(["pwsh", "-NoProfile", "-Command", command], cwd=self.root,
@@ -84,33 +73,29 @@ if (($env:SFI_FAIL -eq 'preflight' -and ($args -join ' ') -match 'applications.o
     def test_actual_entry_preflight_once_and_selected_boundary(self):
         direct, calls = self.invoke(f"-SelectedTestModules @('{MODULE}')")
         self.assertEqual(direct.returncode, 0, direct.stdout + direct.stderr)
-        self.assertEqual(sum('applications.oa_design' in x for x in calls), 1)
-        self.assertEqual(sum('applications.oa_geometry_publication' in x for x in calls), 1)
+        self.assertFalse(any('applications.oa_' in x for x in calls))
         self.assertEqual(sum('verify_geometry_contract' in x for x in calls), 1)
         self.assertEqual(sum('tools.repository.gate_unittest' in x for x in calls), 1)
         self.assertIn(MODULE, calls[-1])
         self.assertIn('FULL_PROJECT_GATE=False', direct.stdout)
         parent, parent_calls = self.invoke('-PreflightOnly')
         self.assertEqual(parent.returncode, 0, parent.stdout + parent.stderr)
-        self.assertEqual(sum('applications.oa_design' in x for x in parent_calls), 1)
+        self.assertEqual(parent_calls.count('verify_geometry_contract'), 1)
         self.assertFalse(any('tools.repository.gate_unittest' in x for x in parent_calls))
         selected, selected_calls = self.invoke(f"-PreflightValidated -SelectedTestModules @('{MODULE}')")
         self.assertEqual(selected.returncode, 0, selected.stdout + selected.stderr)
         self.assertEqual(selected_calls, [f'-m tools.repository.gate_unittest {MODULE}'])
 
     def test_preflight_and_selected_failure_propagate(self):
-        result, calls = self.invoke(f"-SelectedTestModules @('{MODULE}')", fail='preflight')
+        result, calls = self.invoke(f"-SelectedTestModules @('{MODULE}')", fail='theory')
         self.assertNotEqual(result.returncode, 0)
-        self.assertIn('Resolved-geometry gate failed', result.stderr)
-        self.assertFalse(any('tools.repository.gate_unittest' in x for x in calls))
-        result, calls = self.invoke(f"-SelectedTestModules @('{MODULE}')", fail='sync')
-        self.assertNotEqual(result.returncode, 0)
-        self.assertIn('Generated-input freshness gate failed', result.stderr)
-        self.assertFalse(any('verify_geometry_contract' in x for x in calls))
+        self.assertIn('Accelerator theory self-test failed', result.stderr)
+        self.assertEqual(calls.count('verify_geometry_contract'), 1)
         self.assertFalse(any('tools.repository.gate_unittest' in x for x in calls))
         result, calls = self.invoke(f"-SelectedTestModules @('{MODULE}')", fail='geometry')
         self.assertNotEqual(result.returncode, 0)
         self.assertIn('Static cross-solver geometry gate failed', result.stderr)
+        self.assertEqual(calls, ['verify_geometry_contract'])
         self.assertFalse(any('tools.repository.gate_unittest' in x for x in calls))
         result, calls = self.invoke(f"-PreflightValidated -SelectedTestModules @('{MODULE}')", fail='tests')
         self.assertNotEqual(result.returncode, 0)
diff --git a/tools/repository/oatof_verify.ps1 b/tools/repository/oatof_verify.ps1
index 7523f6c..641b2b7 100644
--- a/tools/repository/oatof_verify.ps1
+++ b/tools/repository/oatof_verify.ps1
@@ -39,10 +39,8 @@ $hostContext = @{workspace=$workspaceRoot;python_executable=$python;host_state_p
 $hostExecutionLease = Enter-HostExecutionLease -Role $hostRole -Stage $hostStage
 $gateTimer = [Diagnostics.Stopwatch]::StartNew()
 if (-not $PreflightValidated) {
-& $python -m msplatform.applications.oa_design --check
-if ($LASTEXITCODE -ne 0) { throw 'Resolved-geometry gate failed.' }
-& $python -m msplatform.applications.oa_geometry_publication --check
-if ($LASTEXITCODE -ne 0) { throw 'Generated-input freshness gate failed.' }
+& (Join-Path $repoRoot 'tools/repository/verify_oa_geometry.ps1') -PythonExe $python
+if ($LASTEXITCODE -ne 0) { throw 'Static cross-solver geometry gate failed.' }
 & $python -m msplatform.components.orthogonal_accelerator.accelerator_time_focus --self-test
 if ($LASTEXITCODE -ne 0) { throw 'Accelerator theory self-test failed.' }
 & $python -m unittest `
@@ -56,8 +54,6 @@ if ($LASTEXITCODE -ne 0) { throw 'Accelerator theory contract gate failed.' }
 & $python -c "import json,sys;from msplatform.assembly.models.oa_tof.accelerator_reflectron import derive;result,rows=derive(json.load(open(sys.argv[1],encoding='utf-8')));print('COUPLED_LONGITUDINAL_CONTRACT=COMPUTED QUALIFICATION=DIAGNOSTIC_ONLY SAMPLES='+str(len(rows)))" `
   (Join-Path $projectRoot 'config\validation\oatof_longitudinal_coupled_reference.json') | Out-Null
 if ($LASTEXITCODE -ne 0) { throw 'Coupled longitudinal theory contract gate failed.' }
-& (Join-Path $repoRoot 'tools/repository/verify_oa_geometry.ps1') -PythonExe $python
-if ($LASTEXITCODE -ne 0) { throw 'Static cross-solver geometry gate failed.' }
 }
 if ($PreflightOnly) {
   'OA_STATIC_PREFLIGHT=PASS PYTHON_TESTS=DEFERRED'
