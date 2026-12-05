# D Scientific provider Assembly tests on current contract

Formal ebe21d4a7d166f18c99a55fdad66b508fb46224d has expected file blob 91e5842440dffe7f466e57561040697b51aac58a. Verify raw patch SHA-256 4fd91ac3d22c9d80054381b73ea71e0b28370b47b123b50ca9e4f32bfed6e79e (3750 bytes), then exact Git apply check in a clean separate tree. This branch is a transport carrier; never merge. Scope strictly one test file, independent of in-flight Program, RF and IP.

Windows Changed job 145674675875 showed four old project_id fixture errors. Updated fixtures use real current v5/component_id and Plan9 without changing placement/permutations/rotations or 23 physical electrical groups. Three software tests pass; the fourth now reaches real Windows-only file write exclusion (no mock or skip). Verify the complete small module on Windows, or run its remaining directed method: python -m unittest tests.assembly.test_scientific_provider_assembly.ScientificProviderAssemblyTests.test_public_file_adapter_verifies_plan9_and_preserves_full_local_parent. No vendor or Repository needed.

```diff
--- a/tests/assembly/test_scientific_provider_assembly.py
+++ b/tests/assembly/test_scientific_provider_assembly.py
@@ -1,4 +1,4 @@
-"""Actual RF/OA mechanical providers, scoped groups and frozen plan-4 files.
+"""Actual RF/OA mechanical providers, scoped groups and frozen plan-9 files.
 
 No source sampling, native field solve, collision qualification or flight occurs.
 """
@@ -57,7 +57,7 @@
         FramedPosition(oa["local_frame_id"], oa["ports"]["side_entry"]["center_mm"])).coordinates_mm
     target = [0, 0, exit_z + b_translation[2] + 1]
     translation = [value - origin for value, origin in zip(target, rotated, strict=True)]
-    instances = [dict(instance_id=name, project_id=interfaces[name]["project_id"], transform=placement)
+    instances = [dict(instance_id=name, component_id=interfaces[name]["component_id"], transform=placement)
                  for name, placement in (("guide_a", pose(rf, IDENTITY, [0, 0, 0])),
                                          ("guide_b", pose(rf, IDENTITY, b_translation)),
                                          ("oa", pose(oa, rotation, translation)))]
@@ -65,10 +65,10 @@
                         downstream=dict(instance_id=down, port_id=port), gap_mm=1,
                         coupling_mode="monolithic_joint_solve") for name, up, down, port in (
         ("a_to_b", "guide_a", "guide_b", "mechanical_entrance"), ("b_to_oa", "guide_b", "oa", "side_entry"))]
-    recipe = dict(schema_version=3, role="assembly_composition", integration_id="instrument_assembly",
+    recipe = dict(schema_version=5, role="assembly_composition", assembly_definition_id="instrument_assembly",
                   assembly_frame_id="instrument_global",
                   position_tolerance_mm=1e-9, angular_tolerance_rad=1e-12,
-                  instances=instances, connections=connections)
+                  instances=instances, connections=connections, containments=[])
     return recipe, interfaces, dict(rf=resolved, rf_request=request, oa_request=oa_request)
 
 
@@ -100,8 +100,8 @@
     def test_actual_two_rf_instances_and_oa_compile_and_bind_in_one_frame(self):
         before = copy.deepcopy((self.recipe, self.interfaces, self.sources))
         plan = compile_assembly_layout(self.recipe, self.interfaces)
-        self.assertEqual(plan["schema_version"], 7)
-        self.assertEqual([row["schema_version"] for row in self.interfaces.values()], [3, 3, 3])
+        self.assertEqual(plan["schema_version"], 9)
+        self.assertEqual([row["schema_version"] for row in self.interfaces.values()], [5, 5, 5])
         checks = plan["connection_checks"]
         self.assertEqual([row["gap_mm"] for row in checks], [1, 1])
         self.assertEqual(checks[0]["upstream_center_mm"], [0, 0, 85])
@@ -144,13 +144,13 @@
             with self.assertRaises(ContractError):
                 validate_electrode_bindings(interfaces, bindings, field_domain_id="complete_parent", provider_inputs=inputs)
 
-    def test_public_file_adapter_verifies_plan4_and_preserves_full_local_parent(self):
+    def test_public_file_adapter_verifies_plan9_and_preserves_full_local_parent(self):
         with tempfile.TemporaryDirectory() as directory:
             root = Path(directory)
             recipe_path = write_json(root / "recipe.json", self.recipe)
             components_path = write_json(root / "components.json", self.interfaces)
             plan = compile_assembly_files(recipe_path, components_path, root)
-            self.assertEqual(plan["schema_version"], 7)
+            self.assertEqual(plan["schema_version"], 9)
             plan_path = write_json(root / "plan.json", plan)
             verify_assembly_plan_file(plan_path, source_root=root)
             before = copy.deepcopy(plan)
```
