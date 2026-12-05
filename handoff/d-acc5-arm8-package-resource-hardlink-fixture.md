# Arm8 hardlink fixture must select the installed resource

Base acc5ea8e602fd64f0f133d6d18e22eb22123f71c, first OA handoff already applied in isolated host. Only public test file; no production changes. Raw diff starts at `diff --git`, 3,113B SHA256 aec56f81a460f64625b9ddc4b080b001bcc4760c7289bc00ae9642f63c572373. Source Git blob ffacea9f85bcc256115b4bf83aa08a297c89b9df. The test resolves the protected geometry from actual installed `importlib.resources`, confirms returned receipt matches and repeats untouched original alias refusal and byte checks. Source-based focused PASS. Reuse unchanged previously built OA candidate wheel for original Windows installed negative, no rebuild solely for this test.

diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_axial_ideal_closure.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_axial_ideal_closure.py
index ffacea9..ec50e46 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_axial_ideal_closure.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_axial_ideal_closure.py
@@ -6,6 +6,7 @@ import subprocess
 import sys
 import tempfile
 import unittest
+from importlib.resources import files
 from pathlib import Path
 
 from msplatform.applications.oa_longitudinal_theory import analyze_axial_ideal_closure
@@ -17,29 +18,30 @@ CONTRACT_PATH = (
     / "src/msplatform/components/single_reflection_oa_tof/config/diagnostics"
     / "axial_ideal_arm8_analytic_closure.json"
 )
-RESOLVED_PATH = (
-    REPOSITORY_ROOT
-    / "src/msplatform/components/single_reflection_oa_tof/config/resolved_geometry.json"
-)
 
 
 class AxialIdealClosureTest(unittest.TestCase):
     def test_author_resource_hashes_alias_refusal_and_invalid_source_are_exact(self):
         from msplatform.io.file_identity import file_sha256
         from msplatform.components.orthogonal_accelerator.accelerator_time_focus import PhysicsContractError
-        before = {path: path.read_bytes() for path in (CONTRACT_PATH, RESOLVED_PATH)}
+        author = json.loads(CONTRACT_PATH.read_text(encoding="utf-8"))
+        resource = Path(author["resolved_geometry_path"]).relative_to("src/msplatform")
+        resolved = Path(str(files("msplatform").joinpath(*resource.parts))).resolve(strict=True)
+        before = {path: path.read_bytes() for path in (CONTRACT_PATH, resolved)}
         receipt = self._receipt()
         self.assertEqual(receipt['inputs']['contract']['sha256'], file_sha256(CONTRACT_PATH))
-        self.assertEqual(receipt['inputs']['resolved_geometry']['sha256'], file_sha256(RESOLVED_PATH))
+        self.assertEqual(Path(receipt['inputs']['resolved_geometry']['path']), resolved)
+        self.assertEqual(receipt['inputs']['resolved_geometry']['sha256'], file_sha256(resolved))
         registry = Path(receipt['inputs']['layout_profile']['registry_path'])
         self.assertEqual(receipt['inputs']['layout_profile']['registry_sha256'], file_sha256(registry))
         registry_bytes = registry.read_bytes()
         with tempfile.TemporaryDirectory() as directory:
             root = Path(directory)
-            for source in (CONTRACT_PATH, RESOLVED_PATH, registry):
+            for source in (CONTRACT_PATH, resolved, registry):
                 alias = root/('alias-'+source.name); alias.hardlink_to(source)
                 with self.assertRaisesRegex(ValueError, 'aliases an original input'):
                     analyze_axial_ideal_closure(CONTRACT_PATH, output=alias)
+                self.assertEqual(alias.read_bytes(), source.read_bytes())
             invalid = json.loads(CONTRACT_PATH.read_text())
             invalid['source']['sample_count'] = 2
             path = root/'invalid.json'; path.write_text(json.dumps(invalid), encoding='utf8')
