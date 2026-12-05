# D Changed coverage for current consumers

Candidate against official `f6b09e1c0f0078ab78c38f8a98e028a382d1f1c8`. Public development selection and test assertions only; no scientific settings, proprietary input or generated data. Do not merge this carrier. Apply exact three-path patch only after checking original blob identities. Raw patch SHA-256 `5217b040ecdb9e3bef978b4fcc43ea7eedcefbdaa02b9a335ad282da94ce89c7`, 23,710 bytes. Both PowerShell 7.5.4 production routing A/B and targeted test assertions have been validated; Windows public PlanOnly is still required. No local Repository authorization.

```diff
diff --git a/tests/contracts/test_changed_test_selection.py b/tests/contracts/test_changed_test_selection.py
index 57bd44aca5aaa266bf536055ddb26fbc4bb1a780..d15882c7aa9431eccaf6636896f09de6f17c463f 100644
--- a/tests/contracts/test_changed_test_selection.py
+++ b/tests/contracts/test_changed_test_selection.py
@@ -1617,7 +1617,7 @@ $results|ConvertTo-Json -Depth 8 -Compress
             "test_generate_interface_particle_table", "test_same_solver_numerical_convergence",
             "test_simion_transport_runner_source", "test_workflow_architecture_contract")}
         paths = (
-            "src/msplatform/workflows/rf_convergence_comparison.py",
+            "src/msplatform/applications/rf_numerical_convergence.py",
             "src/msplatform/components/rf_multipole/paired_particle_source_bundle.py",
             "src/msplatform/components/rf_multipole/particle_source_binding.py",
         )
@@ -1901,7 +1901,7 @@ $results|ConvertTo-Json -Depth 20 -Compress
 . __SUPPORT__
 $routes=(Get-Content -LiteralPath __CATALOG__ -Raw|ConvertFrom-Json).routes
 $roots=@($routes|Where-Object{$null-ne$_.PSObject.Properties['test_selection']}|ForEach-Object{@($_.test_selection.roots)})
-$compiler='src/msplatform/workflows/resources/comsol_solver_numerics.ps1'
+$compiler='src/msplatform/applications/resources/rf_comsol_numerics.ps1'
 $four=@('src/msplatform/components/rf_multipole/docs/COMSOL.md',$compiler,
  'tests/components/rf_multipole_ion_optics/analysis/test_comsol_workflow_architecture_contract.py',
  'src/msplatform/components/rf_multipole/variants/quadrupole/config/comsol_solver_numerics.json')
@@ -1929,7 +1929,8 @@ ConvertTo-Json -InputObject $result -Depth 12 -Compress
         self.assertEqual(outcome.returncode, 0, outcome.stdout + outcome.stderr)
         cases = {case["name"]: case for case in json.loads(outcome.stdout)}
         expected = sorted([f"{RF}/analysis/test_comsol_workflow_architecture_contract.py",
-                           f"{RF}/analysis/test_comsol_mass_filter_contract.py"])
+                           f"{RF}/analysis/test_comsol_mass_filter_contract.py",
+                           f"{RF}/analysis/test_rf_mass_filter_comsol_worker.py"])
         for name in ("four", "deleted"):
             with self.subTest(case=name):
                 selected = cases[name]["selected"]
@@ -2037,8 +2038,9 @@ ConvertTo-Json -InputObject $results -Depth 12 -Compress
 
     def test_mapped_numerics_modules_keep_real_dispatch_failure_propagation(self) -> None:
         self._assert_mapped_modules_keep_real_dispatch_failure_propagation(
-            ["test_comsol_workflow_architecture_contract", "test_comsol_mass_filter_contract"],
-            "src/msplatform/workflows/resources/comsol_solver_numerics.ps1")
+            ["test_comsol_workflow_architecture_contract", "test_comsol_mass_filter_contract",
+             "test_rf_mass_filter_comsol_worker"],
+            "src/msplatform/applications/resources/rf_comsol_numerics.ps1")
 
     def test_mesh_modules_keep_real_dispatch_failure_propagation(self) -> None:
         self._assert_mapped_modules_keep_real_dispatch_failure_propagation(
diff --git a/tests/contracts/test_verify_changed.py b/tests/contracts/test_verify_changed.py
index 6235c49365a36151ec81a3ab6c34485660e158d5..4fd51f267a84f128d34abccb1c43b02d201f9083 100644
--- a/tests/contracts/test_verify_changed.py
+++ b/tests/contracts/test_verify_changed.py
@@ -221,27 +221,45 @@ class ChangedGateContractTests(unittest.TestCase):
         assembly = [module for row in selected if row['name'].startswith('instrument_assembly')
                     for module in row['command']['parameters'].get('SelectedTestModules', [])]
         self.assertCountEqual(assembly, [
+            'tests.assembly.oa_mr_execute.test_completed_batch_events',
             'tests.assembly.oa_mr_execute.test_oa_mr_execute',
             'tests.execution.test_dependencies',
         ])
 
-    def test_detector_pipeline_preserves_owner_core_routes(self):
-        backend = "src/msplatform/backends/simion/"
-        workflow = "src/msplatform/backends/simion/downstream_fields.py"
-        for path in (backend + "downstream.py", backend + "resources/oatof_detector_ground.gem",
-                     backend + "resources/build_detector_variant.lua", workflow):
+    def test_detector_pipeline_routes_to_its_current_direct_consumers(self):
+        simion = "src/msplatform/adapters/simion/"
+        cases = (
+            (simion + "downstream.py", {"tests/contracts/test_split_tof_simion.py"}, set()),
+            (simion + "resources/oatof_detector_ground.gem", set(), {"test_physical_geometry"}),
+            (simion + "resources/build_detector_variant.lua", {"tests/contracts/test_simion_fields_execution.py"},
+             {"test_physical_geometry", "test_host_resource_entrypoints"}),
+        )
+        for path, direct, oa in cases:
             with self.subTest(path=path):
+                self.assertTrue((REPO_ROOT / path).is_file())
                 request, _ = self.plan("-ChangedPath", path)
                 selected = [row for row in request["stages"] if row["selected"]]
-                common = {value.removesuffix(".py").replace("/", ".")
+                common = {contract_test_path(value)
                           for row in selected if row["name"].startswith("machine_contracts")
                           for value in row["command"]["arguments"][2:]}
-                self.assertIn("tests.contracts.test_installed_scientific_core", common)
-                if path != workflow:
-                    self.assertIn("tests.contracts.test_detector_physical_projection", common)
-                self.assertTrue(any(row["name"].startswith("instrument_assembly") for row in selected))
-                if path != workflow:
-                    self.assertTrue(any(row["name"].startswith("single_reflection_oa_tof_mass_analyzer_static") for row in selected))
+                self.assertIn("tests/contracts/test_detector_physical_projection.py", common)
+                all_tests = {contract_test_path(value)
+                             for row in selected for value in row["command"].get("arguments", [])}
+                self.assertTrue(direct <= all_tests | common, direct - (all_tests | common))
+                oa_tests = {value.rsplit(".", 1)[-1] for row in selected
+                            if row["name"].startswith("single_reflection_oa_tof_mass_analyzer_static")
+                            for value in row["command"].get("parameters", {}).get("SelectedTestModules", [])}
+                self.assertTrue(oa <= oa_tests, oa - oa_tests)
+
+    def test_downstream_field_worker_routes_to_its_current_consumers(self):
+        path = "src/msplatform/adapters/simion/downstream_fields_worker.py"
+        self.assertTrue((REPO_ROOT / path).is_file())
+        request, _ = self.plan("-ChangedPath", path)
+        selected = [row for row in request["stages"] if row["selected"]]
+        common = {contract_test_path(value) for row in selected if row["name"].startswith("machine_contracts")
+                  for value in row["command"]["arguments"][2:]}
+        self.assertIn("tests/contracts/test_installed_scientific_core.py", common)
+        self.assertTrue(any(row["name"].startswith("instrument_assembly") for row in selected))
 
     def test_ip_preparation_selects_both_actual_integration_consumers(self):
         request, _ = self.plan('-ChangedPath', 'src/msplatform/applications/ip_native_preparation.py')
@@ -304,6 +322,7 @@ class ChangedGateContractTests(unittest.TestCase):
         self.assertEqual(len(stage), 1)
         self.assertEqual(stage[0]['command']['arguments'][2:], [
             'tests.analysis.test_static_field_comparison',
+            'tests.simion.test_field_comparison',
             'tests.analysis.test_static_field_consumers',
             'tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_compare_vector_field_samples',
             'tests.contracts.test_vector_field_comparison_product',
@@ -416,7 +435,7 @@ class ChangedGateContractTests(unittest.TestCase):
                 self.assertIn("tests.contracts.test_installed_scientific_core", modules)
 
     def test_collision_overlay_and_binding_select_actual_consumers(self):
-        for path in ('src/msplatform/backends/simion/collision_overlay.py',):
+        for path in ('src/msplatform/adapters/simion/collision_pa.py',):
             with self.subTest(path=path):
                 request, _ = self.plan("-ChangedPath", path)
                 for stage, parameter, required in (
@@ -429,7 +448,7 @@ class ChangedGateContractTests(unittest.TestCase):
                     self.assertTrue(required <= modules, (path, stage, modules))
 
     def test_static_field_binding_routes_to_all_consumer_owners(self):
-        stages = self.routed_stages("src/msplatform/backends/comsol/static_field_binding.py")
+        stages = self.routed_stages("src/msplatform/applications/static_field_binding.py")
         self.assertIn("multi_reflection_tof_static", stages)
         self.assertTrue(any(name == "instrument_assembly" or
                             name.startswith("instrument_assembly__tests_") for name in stages))
@@ -480,6 +499,7 @@ class ChangedGateContractTests(unittest.TestCase):
             "tests.components.rf_multipole_ion_optics.analysis.test_compare_particle_state_evidence",
             "tests.components.rf_multipole_ion_optics.analysis.test_same_solver_numerical_convergence",
             "tests.components.rf_multipole_ion_optics.analysis.test_cross_solver_gate_contract",
+            "tests.components.rf_multipole_ion_optics.analysis.test_phase4_design_consumer",
         })
         self.assertFalse(any(row["resource_role"] in {"SIMION", "COMSOL"}
                              for row in request["stages"]))
@@ -737,6 +757,9 @@ foreach($case in $cases){{
         selected = [standards[index+1] for index,value in enumerate(standards) if value=="--path"]
         self.assertTrue(selected)
         standards_dependencies = {
+            "src/msplatform/applications/resources/component_focus_flight_action.ps1",
+            "src/msplatform/applications/resources/focus_python.ps1",
+            "tools/repository/oa_verify.ps1",
             "src/msplatform/adapters/simion/rf_oa_compiler.py",
             "src/msplatform/adapters/simion/gem_primitives.py",
             "src/msplatform/adapters/simion/particle_source_wire.py",
@@ -777,6 +800,10 @@ foreach($case in $cases){{
         self.assertTrue({"rf_multipole_domain_tests", "rf_multipole_hexapole_static",
                          "rf_multipole_octupole_static", "rf_multipole_quadrupole_static"} <= actual.keys())
         related_dependencies = {
+            "src/msplatform/adapters/simion/aperture.py",
+            "src/msplatform/applications/resources/run_finite_3d_transport.ps1",
+            "src/msplatform/particle_release/rf_transport_source.py",
+            "src/msplatform/results/rf_run_status.py",
             "src/msplatform/applications/rf_comparison_admission.py",
             "src/msplatform/analysis/mass_response.py",
             "src/msplatform/analysis/particle_census.py",
@@ -1493,34 +1520,25 @@ exit 0
         self.assertFalse(command.get("parameters", {}).get("PreflightOnly", False))
 
 
-    def test_integration_source_routes_full_gate(self) -> None:
-        pwsh = shutil.which("pwsh")
-        if pwsh is None:
-            self.skipTest("PowerShell Core is unavailable")
-        integration_root = "src/msplatform/workflows/"
-        completed = subprocess.run(
-            [
-                pwsh,
-                "-NoProfile",
-                "-File",
-                str(CHANGED_GATE),
-                "-PythonExe",
-                sys.executable,
-                "-ChangedPath",
-                integration_root + "resources/oa_mr.ps1",
-                "-PlanOnly",
-            ],
-            cwd=REPO_ROOT,
-            capture_output=True,
-            text=True, encoding="utf-8",
-            timeout=30,
-            check=False,
-        )
-        self.assertEqual(completed.returncode, 0, completed.stderr)
-        self.assertIn("EXECUTION_MODE=FULL_CHANGED_SCOPE", completed.stdout)
-        self.assertIn("instrument_assembly", completed.stdout)
-        for index in range(1, 5):
-            self.assertIn(f"instrument_assembly__tests_{index:02d}", completed.stdout)
+    def test_current_oa_mr_stage_routes_actual_consumers_and_retired_source_does_not(self):
+        current = 'src/msplatform/applications/resources/oa_mr_continuous_stage.ps1'
+        retired = 'src/msplatform/workflows/resources/oa_mr.ps1'
+        self.assertTrue((REPO_ROOT / current).is_file())
+        self.assertFalse((REPO_ROOT / retired).exists())
+        plan, _ = self.plan('-ChangedPath', current)
+        stages = {row['name']: row for row in plan['stages'] if row['selected']}
+        self.assertEqual(stages['instrument_assembly']['dependency_profile'], 'locked')
+        self.assertCountEqual(stages['instrument_assembly']['command']['parameters']['SelectedTestModules'], [
+            'tests.assembly.oa_mr_execute.test_completed_batch_events',
+            'tests.assembly.oa_mr_execute.test_oa_mr_execute',
+            'tests.execution.test_dependencies',
+        ])
+        self.assertIn('tests.components.multi_reflection_tof.analysis.test_mrtof_batch_continuation',
+            stages['multi_reflection_tof_static']['command']['parameters']['ChangedTestModules'])
+        plan, output = self.plan('-ChangedPath', retired)
+        self.assertIn('EXECUTION_MODE=FULL_CHANGED_SCOPE', output)
+        self.assertFalse(any(row['selected'] and row['name'].startswith('instrument_assembly')
+                             for row in plan['stages']))
 
     def test_routes_project_config_to_its_own_static_gate(self) -> None:
         registry = json.loads((REPO_ROOT / "config/project_registry.json").read_text(encoding="utf-8"))
@@ -1646,11 +1664,14 @@ exit 0
         expected.add('tests.assembly.single_reflection.test_native_field_verifier')
         source_expected = expected | {'tests.assembly.rf_oa_compiler.test_rf_oa_compiler'}
         cases = [(('-ChangedPath', source), source_expected)]
-        for parent, name in (
-                ('src/msplatform/backends/simion/', 'tracing_execution.py'),
-                ('src/msplatform/backends/simion/', 'tracing_collection.py'),
-                ('src/msplatform/contracts/schemas/', 'component_geometry_interface.schema.json')):
-            cases.append((('-ChangedPath', parent + name), full if name.endswith('.schema.json') else expected))
+        cases.extend((
+            (('-ChangedPath', 'src/msplatform/adapters/simion/tracing_execution.py'), expected),
+            (('-ChangedPath', 'src/msplatform/adapters/simion/tracing_collection.py'), expected | {
+                'tests.contracts.test_assembly_observation_collection',
+                'tests.contracts.test_neutral_particle_evidence',
+            }),
+            (('-ChangedPath', 'src/msplatform/contracts/schemas/component_geometry_interface.schema.json'), full),
+        ))
         path = 'tests/assembly/oa_mr_execute/test_oa_mr_execute.py'
         cases.append((('-ChangedPath', source, path), source_expected | {path[:-3].replace('/', '.')}))
         # This is the retired module probe, not the current dependency freezer test.
@@ -1759,7 +1780,7 @@ $result|ConvertTo-Json -Compress
     def test_installed_paired_pulse_analysis_routes_real_consumers(self) -> None:
         candidates = {
             "src/msplatform/analysis/paired_accelerator_pulse.py": "installed_paired_pulse_analysis_changed",
-            "src/msplatform/results/single_reflection_source.py": "single_reflection_result_adapter_changed",
+            "src/msplatform/results/single_reflection_source.py": "canonical_handoff_changed",
         }
         for path, reason in candidates.items():
             with self.subTest(path=path):
@@ -2799,7 +2820,7 @@ if(-not(Test-Path -LiteralPath {quote(unrelated)})){{throw 'Unrelated folder del
                 ),
                 'test_mr_provider_trial_transport': (
                     'MRProviderTrialTransportTests.test_real_oa_mr_components_survive_json_and_reject_physical_tampering',
-                    'MRProviderTrialTransportTests.test_real_materializer_old_and_current_interface_coverage_preserve_controls',
+                    'MRProviderTrialTransportTests.test_current_materializer_cold_decode_preserves_controls_and_refuses_old_plan',
                     'MRProviderTrialTransportTests.test_materializer_rejects_stale_mr_component',
                 ),
             }
@@ -2821,8 +2842,8 @@ if(-not(Test-Path -LiteralPath {quote(unrelated)})){{throw 'Unrelated folder del
                                   for value in values)
             return result
         cases = (
-            ('src/msplatform/backends/simion/mr_model.py', {'test_oa_mr_model', 'test_rf_oa_geometry_iob'}, False),
-            ('src/msplatform/adapters/simion/rf_oa_compiler.py', {'test_oa_mr_model', 'test_rf_oa_geometry_iob'}, True),
+            ('src/msplatform/adapters/simion/oa_mr_prepared_model.py', {'test_oa_mr_model'}, False),
+            ('src/msplatform/adapters/simion/rf_oa_compiler.py', set(), True),
             ('src/msplatform/adapters/simion/resources/iob_core.lua', {'test_oa_mr_model', 'test_rf_oa_geometry_iob'}, True),
             ('tests/contracts/test_oa_mr_model.py', {'test_oa_mr_model'}, False),
             ('tests/contracts/test_rf_oa_geometry_iob.py', {'test_rf_oa_geometry_iob'}, False),
diff --git a/tools/repository/gate_catalog.json b/tools/repository/gate_catalog.json
index 3651833e65942f4dd51be3deedcbfc370eba121d..7baae7c8429ddddaf3fb63b93d1b137890959b89 100644
--- a/tools/repository/gate_catalog.json
+++ b/tools/repository/gate_catalog.json
@@ -1327,6 +1327,10 @@
                 "exact": "src/msplatform/contracts/particle_physics.py",
                 "reason": "reference_constants_changed"
               },
+              {
+                "exact": "src/msplatform/inputs/reference_trace_contract.py",
+                "reason": "reference_chain_changed"
+              },
               {
                 "regex": "^src/msplatform/(?:compute/(?:reference_trace|api|inputs|sampling|__init__))\\.py$",
                 "reason": "reference_chain_changed"
@@ -2408,6 +2412,75 @@
             ],
             "dependency_profile": "locked"
           },
+          {
+            "matches": [{"exact": "src/msplatform/adapters/simion/field_validation.py", "reason": "simion_field_validation_changed"}],
+            "modules": ["tests/contracts/test_simion_field_workbench.py"],
+            "dependency_profile": "locked"
+          },
+          {
+            "matches": [{"exact": "src/msplatform/applications/simion_operations.py", "reason": "joint_geometry_application_changed"}],
+            "modules": [
+              "tests/contracts/test_joint_geometry_plan.py",
+              "tests/contracts/test_joint_geometry_iob.py"
+            ],
+            "dependency_profile": "locked"
+          },
+          {
+            "matches": [
+              {
+                "exact": "src/msplatform/adapters/simion/downstream.py",
+                "reason": "simion_detector_geometry_changed"
+              },
+              {
+                "exact": "src/msplatform/adapters/simion/resources/oatof_detector_ground.gem",
+                "reason": "simion_detector_geometry_changed"
+              },
+              {
+                "exact": "src/msplatform/adapters/simion/resources/build_detector_variant.lua",
+                "reason": "simion_detector_geometry_changed"
+              }
+            ],
+            "modules": [
+              "tests/contracts/test_detector_physical_projection.py"
+            ],
+            "dependency_profile": "locked"
+          },
+          {
+            "matches": [
+              {
+                "exact": "src/msplatform/adapters/simion/downstream.py",
+                "reason": "simion_downstream_projection_changed"
+              }
+            ],
+            "modules": [
+              "tests/contracts/test_split_tof_simion.py"
+            ],
+            "dependency_profile": "locked"
+          },
+          {
+            "matches": [
+              {
+                "exact": "src/msplatform/adapters/simion/resources/build_detector_variant.lua",
+                "reason": "simion_detector_build_resource_changed"
+              }
+            ],
+            "modules": [
+              "tests/contracts/test_simion_fields_execution.py"
+            ],
+            "dependency_profile": "locked"
+          },
+          {
+            "matches": [
+              {
+                "exact": "src/msplatform/adapters/simion/oa_mr_prepared_model.py",
+                "reason": "simion_oa_mr_prepared_model_changed"
+              }
+            ],
+            "modules": [
+              "tests/contracts/test_oa_mr_model.py"
+            ],
+            "dependency_profile": "locked"
+          },
           {
             "matches": [{"exact": "src/msplatform/adapters/simion/field_worker.py", "reason": "simion_field_worker_changed"}],
             "modules": [
@@ -6722,6 +6795,14 @@
       "repository_gate_group": "regression",
       "project_id": "single_reflection_oa_tof_mass_analyzer",
       "matches": [
+        {
+          "exact": "src/msplatform/adapters/simion/resources/oatof_detector_ground.gem",
+          "reason": "oa_native_detector_geometry_resource_changed"
+        },
+        {
+          "exact": "src/msplatform/adapters/simion/resources/build_detector_variant.lua",
+          "reason": "oa_native_detector_geometry_resource_changed"
+        },
         {"regex": "^src/msplatform/(?:adapters/simion/(?:split_compiler|frontend_field_design|field_validation)|applications/(?:reflectron_response|split_scalar_fields))\\.py$", "reason": "split_tof_field_or_geometry_owner_changed"},
         {"exact": "src/msplatform/adapters/simion/oa_component_pa.py", "reason": "oa_tof_simion_component_pa_plan_changed"},
         {"exact": "src/msplatform/results/pa_producer_handoffs.py", "reason": "pa_producer_result_reader_changed"},
@@ -6983,6 +7064,34 @@
         "scope": "tests/components/single_reflection_oa_tof_mass_analyzer/",
         "module_parameter": "SelectedTestModules",
         "dependencies": [
+          {
+            "matches": [
+              {
+                "exact": "src/msplatform/adapters/simion/resources/oatof_detector_ground.gem",
+                "reason": "oa_native_detector_geometry_resource_changed"
+              },
+              {
+                "exact": "src/msplatform/adapters/simion/resources/build_detector_variant.lua",
+                "reason": "oa_native_detector_geometry_resource_changed"
+              }
+            ],
+            "modules": [
+              "tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_physical_geometry.py"
+            ],
+            "dependency_profile": "locked"
+          },
+          {
+            "matches": [
+              {
+                "exact": "src/msplatform/adapters/simion/resources/build_detector_variant.lua",
+                "reason": "oa_detector_builder_host_entry_changed"
+              }
+            ],
+            "modules": [
+              "tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_host_resource_entrypoints.py"
+            ],
+            "dependency_profile": "locked"
+          },
           {
             "matches": [
               {
```
