# Correct Changed routing self-tests at 9cb

Exact original `9cb739bf278ed43577b66ef22cbf71433f5808aa`. Changes only `tests/contracts/test_changed_test_selection.py`, original blob `d15882c7aa9431eccaf6636896f09de6f17c463f`, result `b71ef10b34cef3d455dfb779f6bd296aad6d153a`, +60/−14. Raw patch is 8618 bytes SHA-256 `ef029dc4bbc6e51e65fa3869093aa9260130da7fe6d6e2d55e02484af583fc8a`. Supersedes the campaign-only handoff d4372e74; do not apply both or merge carrier. Test scope: register the missing synthetic case in the fixture, list actual MR consumers, and prove that five IP cases retain the exact full real Assembly owner and 74 distinct tests. All six methods passed real PowerShell 7.5.4 Linux diagnostic with a local checkout metadata fixture, platform separator adaptation in unstaged planner and IP Windows-only test branch enabled only for diagnosis. Candidate patch changes no production/catalog. Actual Windows focused six methods still required. No local Repository authorization.

```diff
diff --git a/tests/contracts/test_changed_test_selection.py b/tests/contracts/test_changed_test_selection.py
index d15882c7aa9431eccaf6636896f09de6f17c463f..b71ef10b34cef3d455dfb779f6bd296aad6d153a 100644
--- a/tests/contracts/test_changed_test_selection.py
+++ b/tests/contracts/test_changed_test_selection.py
@@ -1083,7 +1083,8 @@ $selected=Get-GateChangedTests -Route $route -RepoRoot $PWD.Path -KnownTestRoots
             ("src/msplatform/components/multi_reflection_tof/workpoint_decisions.py", ("test_downstream_workpoint_iteration",
              "test_downstream_workpoint_checkpoint", "test_downstream_workpoint_iteration_runner",
              "test_workpoint_controller_state")),
-            ("src/msplatform/results/historical_joint_source.py", ("test_recorded_joint_trial",)),
+            ("src/msplatform/results/historical_joint_source.py",
+             ("test_recorded_joint_trial", "test_historical_centroid_projection")),
             ("src/msplatform/applications/resources/mr_workpoint_iteration.ps1",
              ("test_downstream_workpoint_iteration_runner", "test_static_workpoint_iteration", "test_prism_runner_contract_matrix")),
         )
@@ -1140,7 +1141,7 @@ ConvertTo-Json -InputObject $results -Depth 16 -Compress
         search_modules = sorted(f"{MR}/analysis/{name}.py" for name in (
             'test_mr_transport_physics', 'test_mirror_l0_l1_runner',
             'test_dual_stripe_l0_math', 'test_fixed_grid_mirror_stripe_handoff',
-            'test_prism_runner_contract_matrix'))
+            'test_prism_runner_contract_matrix', 'test_mirror_family_dispatch', 'test_mirror_geometry_action'))
         runner_modules = sorted(f"{MR}/analysis/{name}.py" for name in (
             'test_mirror_l0_l1_runner', 'test_prism_runner_contract_matrix'))
         stripe_runner_modules = sorted([*runner_modules,
@@ -1151,7 +1152,7 @@ ConvertTo-Json -InputObject $results -Depth 16 -Compress
             dict(stage=stage, paths=[domain], modules=math_modules),
             dict(stage=stage, paths=[workflow], modules=search_modules),
             dict(stage=stage, paths=[domain, workflow, changed_test],
-                 modules=sorted([*math_modules, changed_test])),
+                 modules=sorted({*math_modules, *search_modules, changed_test})),
             dict(stage=stage, paths=["src/msplatform/components/multi_reflection_tof/deleted_source.py"], modules=None),
         ]
         for runner in ('dual_stripe_operating_seed_action.ps1',
@@ -1287,7 +1288,15 @@ ConvertTo-Json -InputObject $results -Depth 16 -Compress
         consumers = {
             'dual_stripe_l0': stripe_consumers,
             'dual_stripe_operating_seed': ['test_dual_stripe_l0_math', 'test_fixed_grid_mirror_stripe_handoff', 'test_mirror_l0_l1_runner'],
-            'joint_flight_preparation': ['test_joint_flight_preparation', 'test_recorded_joint_trial'],
+            # The gate also keeps the existing shared reference/interface audit cohort.
+            'joint_flight_preparation': [
+                'test_ion_processor_energy_comparison',
+                'test_ip_prism_aperture_diagnostics',
+                'test_ip_prism_distance_study',
+                'test_joint_flight_preparation',
+                'test_prepare_accelerator_interface',
+                'test_recorded_joint_trial',
+            ],
             'mirror_exact_k_operating_point': ['test_mirror_exact_k_operating_point', 'test_mirror_l0_l1_runner', 'test_prism_runner_contract_matrix'],
             'simion_event_analysis': [
                 'test_scientific_event_io',
@@ -1363,6 +1372,8 @@ ConvertTo-Json -InputObject $results -Depth 16 -Compress
             'test_mirror_l0_l1_runner',
             'test_prism_runner_contract_matrix',
             'test_mr_transport_physics',
+            'test_mirror_family_dispatch',
+            'test_mirror_geometry_action',
         ]
         runner_names = [
             'test_managed_analysis_runner_contracts',
@@ -2164,16 +2175,50 @@ Invoke-GateCatalogCommand -Command $command -RepoRoot $PWD.Path -PythonExe __PYT
                     self.assertFalse(selection["CompleteOwner"])
                     self.assertFalse(selection["Expanded"])
                 else:
-                    if index < 5:
-                        self.assertIsNone(selection, "Unmapped provider must retain the original full-owner command")
-                        continue
-                    self.assertIsNotNone(selection, "Shared fixture must retain the full owner")
-                    full_owner = [path.relative_to(REPO_ROOT).as_posix()
-                                  for root in ("tests/assembly", "tests/execution")
-                                  for path in (REPO_ROOT / root).rglob("test_*.py")]
-                    self.assertCountEqual(selection["Modules"], full_owner)
-                    self.assertTrue(selection["Expanded"])
-                    self.assertFalse(selection["OnlyTestModules"])
+                    self.assertIsNone(selection, "Unmapped inputs must leave the complete owner command intact")
+
+        # The leaf selector's None is not a skipped owner. The Windows gate
+        # planner must retain all of the actual integration test modules.
+        if os.name != "nt":
+            return
+        expected = [path.relative_to(REPO_ROOT).with_suffix("").as_posix().replace("/", ".")
+                    for root in ("tests/assembly", "tests/execution")
+                    for path in (REPO_ROOT / root).rglob("test_*.py")]
+        with tempfile.TemporaryDirectory(prefix="ip_integration_owner_plan_") as directory:
+            root = Path(directory)
+            request = root / "cases.json"
+            request.write_text(json.dumps([{"paths": paths} for paths in cases[5:]]), encoding="utf-8")
+            script = r"""
+$ErrorActionPreference='Stop'
+$index=0
+$results=@(foreach($case in (Get-Content -LiteralPath __CASES__ -Raw|ConvertFrom-Json)){
+ $plan=Join-Path __OUT__ ("plan-$index.json")
+ & __VERIFY__ -PythonExe __PYTHON__ -ChangedPath @($case.paths) -PlanOnly -PlanPath $plan|Out-Null
+ $parts=@((Get-Content -LiteralPath $plan -Raw|ConvertFrom-Json).stages |
+    Where-Object { $_.selected -and $_.name -like 'instrument_assembly__tests_*' })
+ @{parts=$parts}
+ $index++
+})
+ConvertTo-Json -InputObject $results -Depth 16 -Compress
+"""
+            for token, value in (("__CASES__", request), ("__OUT__", root),
+                                 ("__VERIFY__", REPO_ROOT / "tools/repository/verify.ps1"),
+                                 ("__PYTHON__", sys.executable)):
+                script = script.replace(token, powershell_literal(value))
+            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
+                                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=120)
+            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
+            for paths, plan in zip(cases[5:], json.loads(result.stdout), strict=True):
+                with self.subTest(paths=paths):
+                    self.assertEqual(len(plan["parts"]), 4)
+                    self.assertCountEqual(
+                        [module for part in plan["parts"]
+                         for module in part["command"]["parameters"]["SelectedTestModules"]], expected)
+                    for part in plan["parts"]:
+                        self.assertEqual(part["reason"], "complete_owner_test_partition")
+                        self.assertEqual(part["command"]["script"], "tools/repository/verify_integration.ps1")
+                        self.assertTrue(part["command"]["parameters"]["PreflightValidated"])
+                        self.assertNotIn("ChangedTestModules", part["command"]["parameters"])
 
     def test_simion_owner_impact_selection_matrix(self) -> None:
         test = "tests/simion/test_voltage_waveforms.py"
@@ -2539,6 +2584,7 @@ Invoke-GateCatalogCommand -Command $command -RepoRoot $PWD.Path -PythonExe __PYT
         (root / second).write_text("# Fixture-only second declared dependency.\n", encoding="utf-8")
         (project / "unmapped.py").write_text("# Unknown production change.\n", encoding="utf-8")
         (project / "docs/PROJECT.md").write_text("# Fixture docs\n", encoding="utf-8")
+        route["matches"].append(dict(exact=second, reason="fixture_second_leaf"))
         route["test_selection"]["dependencies"].append(dict(
             matches=[dict(exact=second, reason="fixture_second_leaf")],
             modules=[unrelated], dependency_profile="locked"))
```
