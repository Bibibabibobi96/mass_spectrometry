# D-r4: Assembly one owner and complete paired-pulse test selection

Source preimages are exact formal 3d1c17f and unchanged by the IP-only 97e5335 commit. Carrier only, never merge. This atomic patch supersedes the older single-owner-only carrier for this scope; do not apply both. Raw patch SHA256 71a37acb5d248e431b90799cbcfccc944ccd705dcb549283c68db6a10ff58d06. Nine paths, one move; no old compatibility alias or production change. Uses one opt-in owner activation for the already-declared dependency rather than per-file exceptions. Keeps Assembly runners rejecting unrelated test packages.

Actual PowerShell comparisons: all 14 paired file paths now reach the intended Assembly owner, including all 11 previously missed. Source sweep of 3,035 paths found no other owner decision changes. Actual previously repeated trigger now schedules its seven methods once; three formerly misplaced observation test methods still exist and all ran successfully after the move. InstalledCore fixture only changes its import to the one actual owner. All 24 apply orders with constituent paired/Assembly/MR/transport catalog changes were equivalent. No commercial solver or full Repository gate run.

```diff
diff --git a/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_execute.py b/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_execute.py
index da0ef3c59708961eeb8e8ce6419bb62c5d345c01..311f1471f673224ca6a02977198bb4854aa440d1 100644
--- a/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_execute.py
+++ b/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_execute.py
@@ -36,7 +36,7 @@ class PairedPulseOwnerTests(unittest.TestCase):
         from msplatform.storage import ArtifactStore
         from tests.assembly.paired_accelerator.test_paired_pulse_current_static_source import publish_current_static_fixture
         from tests.contracts.test_paired_current_prepared_model import current_prepared_fixture
-        from tests.contracts.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
+        from tests.assembly.paired_accelerator.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
         with tempfile.TemporaryDirectory() as directory:
             root = Path(directory)
             store = ArtifactStore(root / 'store')
@@ -211,7 +211,7 @@ exit 0
         from msplatform.storage import ArtifactStore
         from msplatform.compute.paired_accelerator_pulse import PairedAcceleratorPulseRequest, calculate_paired_accelerator_pulse
         from msplatform.io.manifest_records import file_record
-        from tests.contracts.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
+        from tests.assembly.paired_accelerator.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
         with tempfile.TemporaryDirectory() as directory:
             root = Path(directory)
             witness = CurrentPairedPulseObservationTests()
diff --git a/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_preparation.py b/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_preparation.py
index 5904e2a343bf684f318947dc36b99e75772a2361..498df396fc7f314db2e2b10a9e530703b2cdc22f 100644
--- a/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_preparation.py
+++ b/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_preparation.py
@@ -216,7 +216,7 @@ class PairedPulsePreparationTests(unittest.TestCase):
     def test_published_current_source_rejects_bad_clock_species_energy_and_first_gap(self):
         from msplatform.applications.paired_static_preparation import prepare as prepare_static
         from tests.contracts.test_paired_current_prepared_model import current_prepared_fixture
-        from tests.contracts.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
+        from tests.assembly.paired_accelerator.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
         for mode in ('clock','charge','energy','outside_first_gap'):
             with self.subTest(mode=mode):
                 witness=CurrentPairedPulseObservationTests();witness.setUp()
diff --git a/tests/contracts/test_paired_current_pulse_observation.py b/tests/assembly/paired_accelerator/test_paired_current_pulse_observation.py
similarity index 99%
rename from tests/contracts/test_paired_current_pulse_observation.py
rename to tests/assembly/paired_accelerator/test_paired_current_pulse_observation.py
index 3ce6d5063067e410aa1662be0975873c9bdabdc7..5b7571719a7b604755ec53e2b9d50e94abb92c4d 100644
--- a/tests/contracts/test_paired_current_pulse_observation.py
+++ b/tests/assembly/paired_accelerator/test_paired_current_pulse_observation.py
@@ -19,7 +19,7 @@ class CurrentPairedPulseObservationTests(unittest.TestCase):
     def setUp(self):
         fixture=trajectory_fixture.PublishedTrajectoryAnalysisTests('test_neutral_source_provenance_keeps_exact_legacy_branches_and_fails_closed')
         fixture.setUp(); self.addCleanup(fixture.doCleanups); self.f=fixture
-        root=Path(__file__).resolve().parents[2]
+        root=Path(__file__).resolve().parents[3]
         self.model=compile_simion_model(read_trace_author(root/'src/msplatform/examples/oa_split_tof_native_small_v1.json').to_dict()).document
         self.time=self.model['drive']['pulse']['time_us']; self.oa=self.model['geometry']['frontend_geometry']['oa_instance_id']; self.frame=self.model['geometry']['frontend_geometry']['native_frame_id']
         clock=self.model['drive']['clock']; fixture.contract['clock_epoch_id']=clock['clock_epoch_id']
diff --git a/tests/assembly/paired_accelerator/test_paired_pulse_current_static_source.py b/tests/assembly/paired_accelerator/test_paired_pulse_current_static_source.py
index 1395d305f760b51492ea85708ce724fd7d0c796b..771a052a946cbe82fa33c05d10c5e3cd95448c23 100644
--- a/tests/assembly/paired_accelerator/test_paired_pulse_current_static_source.py
+++ b/tests/assembly/paired_accelerator/test_paired_pulse_current_static_source.py
@@ -70,7 +70,7 @@ class PairedPulseCurrentStaticTests(unittest.TestCase):
     def fixture(self,root,*,artifact_store=None,particle_ids=None):
         from msplatform.applications.paired_static_preparation import prepare as prepare_static
         from tests.contracts.test_paired_current_prepared_model import current_prepared_fixture
-        from tests.contracts.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
+        from tests.assembly.paired_accelerator.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
         store=artifact_store or ArtifactStore(root/'current_store',high_water_bytes=500_000_000,low_water_bytes=400_000_000,safety_bytes=0)
         witness=CurrentPairedPulseObservationTests();witness.setUp();self.addCleanup(witness.doCleanups)
         if particle_ids is not None:
diff --git a/tests/contracts/test_changed_test_selection.py b/tests/contracts/test_changed_test_selection.py
index 3e487a8eb9aa72093463ef831886e59853ec2927..152ff395f55c27ee37a8b0700cd2dfe295a2941d 100644
--- a/tests/contracts/test_changed_test_selection.py
+++ b/tests/contracts/test_changed_test_selection.py
@@ -840,6 +840,25 @@ foreach($scope in @('Owner','Repository')){
                 self.assertIsNotNone(result)
                 self.assertTrue(expected <= set(result["Modules"]))
 
+    def test_declared_paired_pulse_dependency_activates_its_test_owner(self) -> None:
+        paths = (
+            "src/msplatform/execution/paired_pulse_worker.py",
+            "src/msplatform/applications/resources/paired_pulse_phase.ps1",
+            "src/msplatform/io/paired_pulse_source_table.py",
+        )
+        expected = "tests/assembly/paired_accelerator/test_paired_accelerator_pulse_execute.py"
+        observer = "tests/assembly/paired_accelerator/test_paired_current_pulse_observation.py"
+        cases = [dict(stage="instrument_assembly", paths=[path]) for path in paths]
+        for path, result in zip(paths, self.selections(REPO_ROOT, cases, owner_filter=True), strict=True):
+            with self.subTest(path=path):
+                modules = result["Modules"]
+                self.assertIn(expected, modules)
+                self.assertIn(observer, modules)
+                self.assertEqual(len(modules), len(set(modules)))
+                self.assertFalse(result["CompleteOwner"])
+                self.assertTrue(all(name.startswith(("tests/assembly/", "tests/execution/")) for name in modules))
+                self.assertEqual(result["Reason"], "declared_owner_module_dependencies")
+
     def test_store_owner_and_public_dispatch_select_their_actual_contracts(self) -> None:
         store_tests = {f"tests/contracts/test_{name}.py" for name in (
             "artifact_store", "store_run_identity", "store_accounting_boundaries", "release_evidence")}
@@ -1647,6 +1666,25 @@ $results|ConvertTo-Json -Depth 8 -Compress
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
diff --git a/tests/contracts/test_installed_scientific_core.py b/tests/contracts/test_installed_scientific_core.py
index 1efb55e799b5d322e9589ea1b661cefa056286df..36b8314aa67c12a1d2042ea89ef890c8617244b2 100644
--- a/tests/contracts/test_installed_scientific_core.py
+++ b/tests/contracts/test_installed_scientific_core.py
@@ -9044,7 +9044,7 @@ print("HOSTED_STDLIB_ALLOWED_AUTHOR_DENIED")
         from msplatform.io.paired_pulse_comsol_table import FILENAME, write_from_wire
         from msplatform.results.export import export_csv
         from tests.assembly.paired_accelerator.test_paired_accelerator_pulse_comparison import PairedPulseComparisonTests
-        from tests.contracts.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
+        from tests.assembly.paired_accelerator.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
         source = root / 'paired-pulse-fixture'
         source.mkdir()
         witness = CurrentPairedPulseObservationTests()
diff --git a/tests/contracts/test_verify_changed.py b/tests/contracts/test_verify_changed.py
index 6235c49365a36151ec81a3ab6c34485660e158d5..44422f8e5015eeffb92319c2fc892ebdc78d100e 100644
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
index c7754b9927989cfa930d54598fddeca4bbb9c47f..184c9c4bf570504c0635aaba7917f6bccc2802cd 100644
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
@@ -5134,6 +5080,7 @@
             "dependency_profile": "locked"
           },
           {
+            "activates_owner": true,
             "matches": [
               {
                 "regex": "^src/msplatform/(?:applications/paired_accelerator_pulse(?:_inputs)?|compute/paired_accelerator_pulse|execution/paired_pulse_worker|results/paired_pulse_stages|contracts/paired_pulse_identity|components/orthogonal_accelerator/finite_pulse|io/paired_pulse_source_table|adapters/(?:comsol|simion)/paired_pulse)\\.py$",
@@ -5145,7 +5092,7 @@
               }
             ],
             "modules": [
-              "tests/contracts/test_paired_current_pulse_observation.py",
+              "tests/assembly/paired_accelerator/test_paired_current_pulse_observation.py",
               "tests/assembly/paired_accelerator/test_paired_accelerator_owner_recovery.py",
               "tests/assembly/paired_accelerator/test_paired_accelerator_pulse_preparation.py",
               "tests/assembly/paired_accelerator/test_paired_accelerator_pulse_runtime.py",
diff --git a/tools/repository/gate_catalog_support.ps1 b/tools/repository/gate_catalog_support.ps1
index 876a02400ce1d62f82c90a9a74db4f2c86cf2254..b67cd74b086812fa312c70aa83c2727e2ef808de 100644
--- a/tools/repository/gate_catalog_support.ps1
+++ b/tools/repository/gate_catalog_support.ps1
@@ -295,6 +295,17 @@ function Read-GateCatalog {
             if (@($selection.roots).Count -eq 0) {
                 throw "Gate test owner requires discovery roots: $stage"
             }
+            if ($null -ne $selection.PSObject.Properties['dependencies']) {
+                foreach ($dependency in $selection.dependencies) {
+                    if ($null -eq $dependency.PSObject.Properties['activates_owner']) { continue }
+                    if ($dependency.activates_owner -isnot [bool] -or
+                        ($dependency.activates_owner -and
+                         (-not @($dependency.matches).Count -or
+                          ($null -ne $dependency.PSObject.Properties['additive'] -and $dependency.additive)))) {
+                        throw "Invalid dependency owner activation: $stage"
+                    }
+                }
+            }
             foreach ($root in @($selection.roots)) {
                 if ([IO.Path]::IsPathRooted([string]$root) -or
                     [string]$root -match '(^|/)\.\.(/|$)' -or
@@ -303,6 +314,31 @@ function Read-GateCatalog {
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
@@ -425,6 +461,7 @@ function Get-GateChangedTests {
     $roots = @($selection.roots)
     $mappedPaths = @()
     $mappedModules = @()
+    $mappedRoots = @()
     $mappedProfiles = @()
     if (-not $FullScope -and $null -ne $selection.PSObject.Properties['dependencies']) {
         foreach ($path in $ChangedPaths) {
@@ -437,12 +474,23 @@ function Get-GateChangedTests {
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
@@ -696,7 +744,17 @@ function Invoke-GateCatalogCommand {
 
 function Get-ChangedRouteReason {
     param([Parameter(Mandatory)]$Route, [string[]]$Paths)
-    foreach ($match in @($Route.matches)) {
+    $matches = @($Route.matches)
+    if ($null -ne $Route.PSObject.Properties['test_selection'] -and
+        $null -ne $Route.test_selection.PSObject.Properties['dependencies']) {
+        foreach ($dependency in $Route.test_selection.dependencies) {
+            if ($null -ne $dependency.PSObject.Properties['activates_owner'] -and
+                $dependency.activates_owner -eq $true) {
+                $matches += @($dependency.matches)
+            }
+        }
+    }
+    foreach ($match in $matches) {
         foreach ($path in $Paths) {
             # Match Changed test owners with the same documentation boundary
             # already used by Get-GateOwnerChangedPaths. Explicit full/owner
```
