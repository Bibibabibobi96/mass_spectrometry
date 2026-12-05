# Canonical public tracing tests only

Base a66c6d1b38a07173c3b2eafa63aea4070dc26061. Origin public test source only. Exact patch begins at the first --- line below, including final LF. SHA-256 ffe538f8831e11024020ebbdd1d4f9adbfde3079dcc6981e2902ed32ced8c327 (8,248 bytes). Consolidates two discovered modules into the current public test with original retired entry negatives, removes one outdated file. No production, asset, or gate changes. Use exact preimage checks and ordinary targeted tests only.

--- a/tests/contracts/test_public_trace_entry.py
+++ b/tests/contracts/test_public_trace_entry.py
@@ -8,6 +8,7 @@
 
 from msplatform.components import PROVIDER_DEPENDENCIES
 from msplatform.inputs.tracing_author import read_trace_author, validate_trace_input
+from tests.test_support.retirement import module_is_retired
 
 ROOT = Path(__file__).resolve().parents[2]
 
@@ -21,11 +22,26 @@
             self.assertEqual(validate_trace_input(author.to_dict()), author.to_dict())
         with tempfile.TemporaryDirectory() as tmp:
             old = Path(tmp) / 'old.toml'
-            old.write_text('schema_version = 1\n', encoding='utf-8')
-            with self.assertRaisesRegex(ValueError, 'reference tracing requires schema 3 TOML'):
-                read_trace_author(old)
-        with self.assertRaisesRegex(ValueError, 'unsupported trace input schema_version'):
-            validate_trace_input({'schema_version': 1})
+            for revision in (1, 2):
+                old.write_text(f'schema_version = {revision}\n', encoding='utf-8')
+                with self.subTest(revision=revision), self.assertRaisesRegex(
+                        ValueError, 'reference tracing requires schema 3 TOML'):
+                    read_trace_author(old)
+        for revision in (1, 2):
+            with self.subTest(revision=revision), self.assertRaisesRegex(ValueError, 'unsupported trace input schema_version'):
+                validate_trace_input({'schema_version': revision})
+
+    def test_retired_author_package_has_no_alias_or_executable_entry(self):
+        import runpy
+        from msplatform.inputs import tracing_author
+        self.assertIsNone(importlib.util.find_spec("msplatform.recipes"))
+        for name in ("SimulationRecipe", "load_recipe", "validate_recipe"):
+            self.assertFalse(hasattr(tracing_author, name))
+        for name in ("msplatform.recipes", "msplatform.recipes.native", "msplatform.recipes.reference"):
+            with self.subTest(name=name), self.assertRaises(ImportError):
+                runpy.run_module(name, run_name="__main__")
+        with self.assertRaises(ValueError):
+            validate_trace_input({"schema_version": 4})
 
     def test_components_have_one_active_namespace_and_packaged_resources(self):
         registry = json.loads((ROOT / 'config/project_registry.json').read_text(encoding='utf-8'))
@@ -62,7 +78,7 @@
                      'msplatform.backends.simion.frontend_fields',
                      'msplatform.backends.simion.downstream_fields',
                      'msplatform.backends.simion.rf_tracing_program'):
-            self.assertIsNone(importlib.util.find_spec(name), name)
+            self.assertTrue(module_is_retired(name), name)
 
     def test_reference_implementation_does_not_export_generic_entry_points(self):
         reference = importlib.import_module('msplatform.inputs.reference_trace_contract')
--- a/tests/contracts/test_trace_author_entry.py
+++ /dev/null
@@ -1,85 +0,0 @@
-"""Current public dispatch and component namespaces; no commercial solver."""
-import importlib
-import importlib.util
-import json
-from pathlib import Path
-import tempfile
-import unittest
-
-from msplatform.components import PROVIDER_DEPENDENCIES
-from msplatform.inputs.tracing_author import read_trace_author, validate_trace_input
-
-ROOT = Path(__file__).resolve().parents[2]
-
-
-class TraceAuthorEntryTests(unittest.TestCase):
-    def test_both_current_author_schemas_and_reject_old_schema(self):
-        for path, schema in ((ROOT / 'research/reference_trace/inputs/uniform_e.toml', 3),
-                             (ROOT / 'src/msplatform/examples/oa_split_tof_native_small_v1.toml', 2)):
-            recipe = read_trace_author(path)
-            self.assertEqual(recipe.to_dict()['schema_version'], schema)
-            self.assertEqual(validate_trace_input(recipe.to_dict()), recipe.to_dict())
-        with tempfile.TemporaryDirectory() as tmp:
-            old = Path(tmp) / 'old.toml'
-            old.write_text('schema_version = 1\n', encoding='utf-8')
-            with self.assertRaisesRegex(ValueError, 'unsupported trace input'):
-                read_trace_author(old)
-        with self.assertRaisesRegex(ValueError, 'unsupported trace input'):
-            validate_trace_input({'schema_version': 1})
-
-    def test_retired_author_package_has_no_alias_or_executable_entry(self):
-        import runpy
-        from msplatform.inputs import tracing_author
-        self.assertIsNone(importlib.util.find_spec("msplatform.recipes"))
-        for name in ("SimulationRecipe", "load_recipe", "validate_recipe"):
-            self.assertFalse(hasattr(tracing_author, name))
-        for name in ("msplatform.recipes", "msplatform.recipes.native", "msplatform.recipes.reference"):
-            with self.subTest(name=name), self.assertRaises(ImportError):
-                runpy.run_module(name, run_name="__main__")
-        with self.assertRaises(ValueError):
-            validate_trace_input({"schema_version": 4})
-
-    def test_components_have_one_active_namespace_and_packaged_resources(self):
-        registry = json.loads((ROOT / 'config/project_registry.json').read_text(encoding='utf-8'))
-        registry_text = json.dumps(registry)
-        pairs = (('ion_processor', 'dual_pressure_rectilinear_ion_processor'),
-                 ('multi_reflection_tof', 'parallel_mirror_dual_stripe_mr_tof'),
-                 ('dual_cone_tandem_quadrupole', 'dual_cone_tandem_quadrupole_ion_interface'))
-        import tomllib
-        package_data = tomllib.loads((ROOT / 'pyproject.toml').read_text(encoding='utf-8'))['tool']['setuptools']['package-data']
-        for current, historical in pairs:
-            with self.subTest(current=current):
-                name = 'msplatform.components.' + current
-                self.assertIsNotNone(importlib.util.find_spec(name))
-                self.assertIsNone(importlib.util.find_spec('msplatform.components.' + historical))
-                self.assertIn(current, PROVIDER_DEPENDENCIES)
-                self.assertNotIn(historical, PROVIDER_DEPENDENCIES)
-                self.assertIn(name, package_data)
-                self.assertIn('src/msplatform/components/' + current + '/config/project.json', registry_text)
-                self.assertIn('docs/history/projects/' + current + '/retired_projects/' + historical, registry_text)
-
-    def test_migrated_assembly_geometry_has_no_legacy_module(self):
-        for name in ('msplatform.assembly.ip_mr_connection', 'msplatform.assembly.geometry_primitives',
-                     'msplatform.components.ion_processor.assembly_geometry',
-                     'msplatform.components.multi_reflection_tof.interface_clearance',
-                     'msplatform.backends.simion.ip_mr_geometry', 'msplatform.results.component_exit_history'):
-            self.assertIsNotNone(importlib.util.find_spec(name), name)
-        for name in ('msplatform.assembly.ip_mr_geometry',
-                     'msplatform.workflows.prepared_joint',
-                     'msplatform.workflows.single_reflection_flight',
-                     'msplatform.workflows.pulse_execution',
-                     'msplatform.contracts.single_reflection_preparation',
-                     'msplatform.backends.simion.field_plan',
-                     'msplatform.backends.simion.frontend_fields',
-                     'msplatform.backends.simion.downstream_fields'):
-            self.assertIsNone(importlib.util.find_spec(name), name)
-
-    def test_reference_implementation_does_not_export_generic_entry_points(self):
-        reference = importlib.import_module('msplatform.inputs.reference_trace_contract')
-        self.assertIsNone(importlib.util.find_spec('msplatform.recipes'))
-        computation = importlib.import_module('msplatform.compute.reference_trace')
-        self.assertIsNone(importlib.util.find_spec('msplatform.workflows'))
-        for name in ('TraceAuthorSnapshot', 'read_trace_author', 'validate_trace_input'):
-            self.assertFalse(hasattr(reference, name), name)
-        for name in ('run_recipe', 'inspect_results', 'validate_trace_input'):
-            self.assertFalse(hasattr(computation, name), name)
