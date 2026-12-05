# Freeze installed IP configuration beside the frozen provider

Exact source d8e0f883aaa05115d5161292e0132ef3b07a0af1; the source-only Git patch starts at first diff and ends at EOF including LF. Raw SHA-256 `270f324b24647fee562ccda20ad9330c5f470d3a914223254ab1ebbf1b922fee`. Two files only. Do not merge this artifact branch. Check exact preimages and in-flight typed-worker hunks; they apply separately in software baseline, but verify host provenance before your commit.

Current public IP native preparation called from installed layout succeeds but files selected for the configuration snapshot were filed under site-packages, outside the frozen src tree. Use the same existing stable path resolver as frozen provider resources; never derive snapshot path from checkout parents. Preserve exact selected input bytes, including external selected config when explicitly supplied, current native command/initial state, schemas and guard behavior. Exact Python 3.11 isolated tests 3/3 including real preparation from both checkout and flat installed-shaped provider, compare every selected config byte, verify declared paths, then remove original provider and repeat solely from frozen src. Preexisting missing dynamic resources still fail before materialization. No Windows exclusive-file, ordinary/sdist wheel, native solver or Repository gate claim.

diff --git a/src/msplatform/applications/ip_native_preparation.py b/src/msplatform/applications/ip_native_preparation.py
index d4a26a7de52bf94bbee10d24cf976e7011d25ca3..3e8fc6e4b411581f982211b4d9b3f17f397733ce 100644
--- a/src/msplatform/applications/ip_native_preparation.py
+++ b/src/msplatform/applications/ip_native_preparation.py
@@ -205,7 +205,7 @@
 def prepare(run: Path, project: Path, simion_dir: Path, native_field_run: Path | None = None,
             source_profile: str = "functional", configuration_directory: Path | None = None) -> None:
     """Freeze contracts, official HS1, RF kernel and shared release for one run."""
-    repo = project.resolve(strict=True).parents[3]
+    project = project.resolve(strict=True)
     provider = Path(str(files("msplatform"))).resolve(strict=True)
     resource_root = provider.parent
 
@@ -330,8 +330,9 @@
     configuration_resources.extend(configuration / (name + ".json") for name in
         ("geometry_sources", "source_parameter_sources", "component_matching_derivation")
         if (configuration / (name + ".json")).is_file())
+    frozen_configuration = inputs / "code" / frozen_relative(provider / "components/ion_processor/config")
     for source in configuration_resources:
-        target = inputs / "code" / project.relative_to(repo) / "config" / source.name
+        target = frozen_configuration / source.name
         target.parent.mkdir(parents=True, exist_ok=True)
         freeze_file(source, target)
     run_config = read_json(run / "run_config.json")
diff --git a/tests/components/ion_processor/test_frozen_prepare_resources.py b/tests/components/ion_processor/test_frozen_prepare_resources.py
index 2d47eacd9b46f18564f6c06928a8055aebb8ad57..6b08fab28c09baac357ebc42f6f713bbb9e31033 100644
--- a/tests/components/ion_processor/test_frozen_prepare_resources.py
+++ b/tests/components/ion_processor/test_frozen_prepare_resources.py
@@ -23,18 +23,24 @@
 
 CHILD = r"""
 import json, sys
+from importlib.resources import files
 from pathlib import Path
 root, run, vendor = map(Path, sys.argv[1:4])
-sys.path[:0] = [str(root / "src"), str(root)]
+package_parent = root / 'src' if (root / 'src').is_dir() else root
+import_roots = [str(package_parent), str(root)] if package_parent != root else [str(root)]
+sys.path[:0] = import_roots
 from msplatform.execution.inputs import python_import_roots
-assert sys.path[:2] == python_import_roots(root)
+assert sys.path[:len(import_roots)] == python_import_roots(root)
 from msplatform.applications.ip_native_preparation import prepare
+assert Path(prepare.__code__.co_filename).resolve().is_relative_to(package_parent/'msplatform')
+project = Path(str(files('msplatform.components.ion_processor')))
+assert project == package_parent/'msplatform/components/ion_processor'
 run.mkdir(); (run/'inputs').mkdir()
 (run/'run_config.json').write_text('{"schema_version":1}', encoding='utf-8')
-prepare(run, root/'src/msplatform/components/ion_processor', vendor)
+prepare(run, project, vendor)
 for relative in ('analysis/ip_extraction_force_budget.py', 'components/ion_processor/force_geometry.py',
                  'components/ion_processor/force_protocol.py', 'visualization/ip_extraction_force_budget.py'):
-    original = root/'src/msplatform'/relative
+    original = package_parent/'msplatform'/relative
     frozen = run/'inputs/code/src/msplatform'/relative
     assert frozen.read_bytes() == original.read_bytes(), relative
 assert all(not str(getattr(module, '__file__', '')).startswith(sys.argv[4])
@@ -227,6 +233,38 @@
                     self.assertTrue(target.is_file(), relative)
                     self.assertIn(str(target), manifest["inputs"].values())
 
+    def test_flat_install_and_checkout_freeze_identical_selected_authorities(self):
+        with tempfile.TemporaryDirectory() as directory:
+            root = Path(directory)
+            author, vendor = self.make_author(root)
+            checkout_run = root / 'checkout'
+            result = self.invoke(author, checkout_run, vendor)
+            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
+            # Exercise the installed package's flat layout, never the live repo.
+            installed = root / 'venv' / 'Lib' / 'site-packages'
+            installed.parent.mkdir(parents=True)
+            (author / 'src').rename(installed)
+            shutil.rmtree(author)
+            installed_run = root / 'installed'
+            result = self.invoke(installed, installed_run, vendor)
+            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
+            relative = PROJECT_RELATIVE / 'config'
+            checkout_config = checkout_run / 'inputs/code' / relative
+            installed_config = installed_run / 'inputs/code' / relative
+            self.assertTrue(installed_config.is_dir(), installed_config)
+            self.assertFalse((installed_run / 'inputs/code/site-packages').exists())
+            frozen_files = {file.name: file.read_bytes() for file in checkout_config.iterdir()}
+            self.assertTrue({'baseline.json', 'gas_environment.json', 'source.json'} <= frozen_files.keys())
+            self.assertEqual({file.name: file.read_bytes() for file in installed_config.iterdir()}, frozen_files)
+            manifest = json.loads((installed_run / 'run_config.json').read_text(encoding='utf-8'))
+            self.assertTrue({str(installed_config / name) for name in frozen_files} <= set(manifest['inputs'].values()))
+            installed.rename(installed.with_name('removed'))
+            retry = root / 'reopened-from-frozen'
+            result = self.invoke(installed_run / 'inputs/code', retry, vendor)
+            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
+            self.assertEqual({file.name: file.read_bytes()
+                              for file in (retry / 'inputs/code' / relative).iterdir()}, frozen_files)
+
     def test_missing_dynamic_resource_fails_before_materialization(self):
         for relative in (
             Path("src/msplatform/adapters/simion/resources/ip_runtime.lua"),
