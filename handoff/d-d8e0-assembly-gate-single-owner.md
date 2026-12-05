# Consolidate duplicate repository Assembly test ownership

Base d8e0f883aaa05115d5161292e0132ef3b07a0af1. Source-only patch starts at first `diff --git` and ends at EOF including final LF. Raw SHA-256 `3f284a7e6d330dc724d0b68c7710b9207bbb2521d1d5b44fed41ff2de2c5fe3d`. Apply only at isolated clean safe point; this artifact branch must not be merged. Protect earlier split catalog and witness hunks; their selections do not overlap this adjustment. No paired test moves or two IP-test fixes are included.

Actual SHA-verified PowerShell 7.5.4 full Repository PlanOnly before/after: only `assembly_contracts` stage removed, 50 unchanged stages ignoring shifted order; the same four Assembly partitions retain 74 unique modules (53 Assembly + 21 execution), no dropped science tests. Changed PlanOnly via six isolated Git-derived paths: five existing source/fixture cases each select exactly the 53 Assembly modules once, no execution modules; direct Assembly edit selects one. Old alias `Owner assembly` fails explicitly; current owner is `instrument_assembly`. Actual directed selection test passes including full set membership, independent of platform ordering. No test suite or native gate executed; no wall-time claim. Developer files change 79 additions/78 deletions total across four existing files; no production change. Before formal application Windows retest the plan and review one actual externally listed owner command if needed, not full Repository.

diff --git a/tests/contracts/test_changed_test_selection.py b/tests/contracts/test_changed_test_selection.py
index 3e487a8..65a5b99 100644
--- a/tests/contracts/test_changed_test_selection.py
+++ b/tests/contracts/test_changed_test_selection.py
@@ -1647,6 +1647,25 @@ $results|ConvertTo-Json -Depth 8 -Compress
                         mr)
                     self.assertIn("tests.assembly.accelerator_interface.test_accelerator_interface", integration)
 
+    def test_assembly_owner_preserves_legacy_source_scope_without_execution_tests(self) -> None:
+        assembly = REPO_ROOT / 'tests/assembly'
+        expected = sorted(path.relative_to(REPO_ROOT).as_posix() for path in assembly.rglob('test_*.py'))
+        direct_test = 'tests/assembly/single_reflection/test_single_reflection_geometry.py'
+        paths = (
+            'tests/fixtures/oa_two_three_geometric_v1__read_only_layout_witness.json',
+            'src/msplatform/inputs/assembly.py',
+            'src/msplatform/applications/connection.py',
+            'src/msplatform/results/assembly.py',
+            'src/msplatform/io/file_identity.py',
+            direct_test,
+        )
+        self.assertTrue(all((REPO_ROOT / path).is_file() for path in paths))
+        cases = [dict(stage='instrument_assembly', paths=[path]) for path in paths]
+        for path, result in zip(paths, self.selections(REPO_ROOT, cases, owner_filter=True), strict=True):
+            with self.subTest(path=path):
+                self.assertCountEqual(result['Modules'], [direct_test] if path == direct_test else expected)
+                self.assertEqual(result['OnlyTestModules'], path == direct_test)
+
     def test_installed_ip_reader_selects_its_actual_project_and_installation(self) -> None:
         paths = ("src/msplatform/results/ip_continuation.py",
                  "src/msplatform/results/ip_source.py")
diff --git a/tests/contracts/test_verify_changed.py b/tests/contracts/test_verify_changed.py
index 6235c49..44422f8 100644
--- a/tests/contracts/test_verify_changed.py
+++ b/tests/contracts/test_verify_changed.py
@@ -500,7 +500,7 @@ class ChangedGateContractTests(unittest.TestCase):
                      "src/msplatform/results/assembly.py", "src/msplatform/io/file_identity.py",
                      "src/msplatform/contracts/schemas/composition_plan_v8.schema.json"):
             with self.subTest(path=path):
-                self.assertIn("assembly_contracts", self.routed_stages(path))
+                self.assertIn("instrument_assembly", self.routed_stages(path))
 
     def test_installed_source_models_reach_their_original_project_owner(self):
         behavior = {
@@ -1560,7 +1560,7 @@ exit 0
         self.assertEqual(self.route_contract["role"], "repository_gate_catalog")
         self.assertTrue({
             "contracts_registry", "machine_contracts", "simion_backend",
-            "assembly_contracts", "instrument_assembly", "solidworks_exporter",
+            "instrument_assembly", "solidworks_exporter",
         } <= {route["stage"] for route in self.routes})
         for route in self.routes:
             self.assertIn(route["dependency_profile"], {"stdlib", "locked"})
@@ -2650,7 +2650,6 @@ exit ([int]$env:CI_FIXTURE_EXIT)
         self.assertEqual(
             set(routed),
             {
-                "assembly_contracts",
                 "instrument_assembly",
                 "machine_contracts",
             },
diff --git a/tools/repository/gate_catalog.json b/tools/repository/gate_catalog.json
index c7754b9..51a1021 100644
--- a/tools/repository/gate_catalog.json
+++ b/tools/repository/gate_catalog.json
@@ -4367,94 +4367,22 @@
       "owner": "rf_multipole_ion_optics"
     },
     {
-      "stage": "assembly_contracts",
+      "stage": "instrument_assembly",
       "dependency_profile": "locked",
       "repository_gate_group": "regression",
       "matches": [
-        {
-          "prefix": "tests/assembly/",
-          "reason": "common_integration_changed"
-        },
-        {
-          "exact": "src/msplatform/contracts/schemas/component_port.schema.json",
-          "reason": "integration_schema_changed"
-        },
-        {
-          "exact": "src/msplatform/contracts/schemas/composition_plan.schema.json",
-          "reason": "integration_schema_changed"
-        },
-        {
-          "exact": "src/msplatform/contracts/schemas/assembly_recipe.schema.json",
-          "reason": "integration_schema_changed"
-        },
-        {
-          "exact": "src/msplatform/contracts/schemas/assembly_recipe_authoring.schema.json",
-          "reason": "assembly_recipe_authoring_changed"
-        },
         {
           "exact": "tests/fixtures/oa_two_three_geometric_v1__read_only_layout_witness.json",
           "reason": "historical_oa_layout_witness_changed"
         },
-        {
-          "exact": "src/msplatform/contracts/schemas/component_geometry_interface.schema.json",
-          "reason": "integration_schema_changed"
-        },
-        {
-          "exact": "src/msplatform/contracts/schemas/connection_profile.schema.json",
-          "reason": "integration_schema_changed"
-        },
-        {
-          "exact": "src/msplatform/contracts/schemas/connection_profile_registry.schema.json",
-          "reason": "integration_schema_changed"
-        },
-        {
-          "exact": "src/msplatform/contracts/schemas/integration_artifact_identity.schema.json",
-          "reason": "integration_schema_changed"
-        },
-        {
-          "exact": "src/msplatform/contracts/schemas/resolved_connection.schema.json",
-          "reason": "integration_schema_changed"
-        },
-        {
-          "prefix": "src/msplatform/assembly/",
-          "reason": "common_integration_changed"
-        },
-        {
-          "exact": "src/msplatform/assembly/port_mating.py",
-          "reason": "canonical_port_mating_changed"
-        },
         {
           "regex": "^src/msplatform/(?:applications|inputs|results)/(?:assembly|connection)\\.py$",
           "reason": "installed_connection_source_or_verification_changed"
         },
-        {
-          "regex": "^src/msplatform/contracts/schemas/(?:assembly_composition_(?:authoring|v3|v4)|composition_plan_v[78]|component_port_v4|connection_profile_v3|connection_profile_registry_v3|port_connection_validation)\\.schema\\.json$",
-          "reason": "current_assembly_and_connection_contract_changed"
-        },
         {
           "exact": "src/msplatform/io/file_identity.py",
           "reason": "connection_source_identity_changed"
-        }
-      ],
-      "command": {
-        "runner": "python",
-        "arguments": [
-          "-m",
-          "unittest",
-          "discover",
-          "-s",
-          "tests/assembly",
-          "-p",
-          "test_*.py"
-        ]
-      },
-      "owner": "assembly"
-    },
-    {
-      "stage": "instrument_assembly",
-      "dependency_profile": "locked",
-      "repository_gate_group": "regression",
-      "matches": [
+        },
         {"regex": "^src/msplatform/(?:applications/(?:capability_planning|mr_geometry_admission)|adapters/simion/(?:geometry_compiler|ip_compiler|mr_compiler|rf_oa_compiler))\\.py$", "reason": "assembly_specific_simion_geometry_changed"},
         {
           "regex": "^src/msplatform/(?:applications/(?:assembly_fields|native_tracing|simion_operations|simion_tracing_execution)\\.py|inputs/native_trace_(?:assets|contract)\\.py|adapters/simion/(?:assembly_geometry|generic_geometry|field_worker|tracing_workbench|tracing_program|rf_tracing_(?:program|collection)|tracing_collection|terminal_recording)\\.py|adapters/simion/resources/(?:build_tracing_iob|iob_core|build_dirichlet_patch_operating_pa|export_detached_standalone_pa|scalar_field_adapter|split_scalar_field|native_terminal_recording)\\.lua)$",
@@ -4725,6 +4653,24 @@
         "scope": "tests/",
         "module_parameter": "SelectedTestModules",
         "dependencies": [
+          {
+            "matches": [
+              {
+                "exact": "tests/fixtures/oa_two_three_geometric_v1__read_only_layout_witness.json",
+                "reason": "historical_oa_layout_witness_changed"
+              },
+              {
+                "regex": "^src/msplatform/(?:applications|inputs|results)/(?:assembly|connection)\\.py$",
+                "reason": "installed_connection_source_or_verification_changed"
+              },
+              {
+                "exact": "src/msplatform/io/file_identity.py",
+                "reason": "connection_source_identity_changed"
+              }
+            ],
+            "module_roots": ["tests/assembly/"],
+            "dependency_profile": "locked"
+          },
           {
             "matches": [
               {
diff --git a/tools/repository/gate_catalog_support.ps1 b/tools/repository/gate_catalog_support.ps1
index 876a024..427d1bd 100644
--- a/tools/repository/gate_catalog_support.ps1
+++ b/tools/repository/gate_catalog_support.ps1
@@ -303,6 +303,31 @@ function Read-GateCatalog {
                     throw "Invalid gate test discovery root: $stage -> $root"
                 }
             }
+            if ($null -ne $selection.PSObject.Properties['dependencies']) {
+                foreach ($dependency in $selection.dependencies) {
+                    $hasModules = $null -ne $dependency.PSObject.Properties['modules']
+                    $hasRoots = $null -ne $dependency.PSObject.Properties['module_roots']
+                    if (-not ($hasModules -or $hasRoots) -or
+                        ($hasModules -and (-not ($dependency.modules -is [array]) -or -not $dependency.modules.Count))) {
+                        throw "Gate dependency must declare nonempty modules or module_roots: $stage"
+                    }
+                    if (-not $hasRoots) { continue }
+                    $dependencyRoots = $dependency.module_roots
+                    if ($dependencyRoots -isnot [array] -or -not $dependencyRoots.Count -or
+                        @($dependencyRoots | Sort-Object -Unique).Count -ne $dependencyRoots.Count) {
+                        throw "Invalid dependency module_roots for gate owner: $stage"
+                    }
+                    foreach ($dependencyRoot in $dependencyRoots) {
+                        if ($dependencyRoot -isnot [string] -or $dependencyRoot -cnotin @($selection.roots)) {
+                            throw "Dependency module root is not declared by gate owner: $stage -> $dependencyRoot"
+                        }
+                        if (-not (Get-ChildItem -LiteralPath (Join-Path $RepoRoot $dependencyRoot) `
+                            -Filter 'test_*.py' -File -Recurse | Select-Object -First 1)) {
+                            throw "Dependency module root contains no tests: $stage -> $dependencyRoot"
+                        }
+                    }
+                }
+            }
         }
         if($null-ne$route.PSObject.Properties['test_selection']-and$null-ne$route.test_selection.PSObject.Properties['exclude_modules']){
             foreach($excluded in @($route.test_selection.exclude_modules)){
@@ -425,6 +450,7 @@ function Get-GateChangedTests {
     $roots = @($selection.roots)
     $mappedPaths = @()
     $mappedModules = @()
+    $mappedRoots = @()
     $mappedProfiles = @()
     if (-not $FullScope -and $null -ne $selection.PSObject.Properties['dependencies']) {
         foreach ($path in $ChangedPaths) {
@@ -437,12 +463,23 @@ function Get-GateChangedTests {
                     # not claim an unknown source has a complete leaf mapping.
                     if ($null -eq $dependency.PSObject.Properties['additive'] -or
                         -not [bool]$dependency.additive) { $mappedPaths += $path }
-                    $mappedModules += @($dependency.modules)
+                    if ($null -ne $dependency.PSObject.Properties['modules']) {
+                        $mappedModules += @($dependency.modules)
+                    }
+                    if ($null -ne $dependency.PSObject.Properties['module_roots']) {
+                        $mappedRoots += @($dependency.module_roots)
+                    }
                     $mappedProfiles += [string]$dependency.dependency_profile
                 }
             }
         }
     }
+    foreach ($mappedRoot in ($mappedRoots | Sort-Object -Unique)) {
+        $mappedModules += @(Get-ChildItem -LiteralPath (Join-Path $RepoRoot $mappedRoot) `
+            -Filter 'test_*.py' -File -Recurse | ForEach-Object {
+                [IO.Path]::GetRelativePath($RepoRoot, $_.FullName).Replace('\', '/')
+            })
+    }
     $related = @($ChangedPaths | Where-Object {
         $path = $_
         if ($path -in $mappedPaths) { return $false }
