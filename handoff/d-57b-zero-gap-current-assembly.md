# D explicit zero-gap Assembly fixture in the current contract

Base 57b1c6071ff9ae5f91f8d0458e89e8dfc6c6dcbf. Apply only exact test hunk in independent clean tree; no change to physical or numerical algorithms. Raw patch SHA256 7764247a5549dfb5bab05b0eab77845a6a83673d4be72cbcda915995afeaa1a0. Handoff branch must not be merged.

Changed 47520213224 logged seven errors for six methods due to a retired author schema/composite OA projection. Only this fixture migrates to current actual OA and RF provider; independent center, port width/height, direction, contact, grounded enclosure, separation and native order/ID assertions unchanged. Software targeted 6/6 PASS. D4, Program patch, IP continuation, production and vendor are separate. No Repository approval.

```diff
--- a/tests/assembly/single_reflection/test_single_reflection_zero_gap.py
+++ b/tests/assembly/single_reflection/test_single_reflection_zero_gap.py
@@ -17,11 +17,10 @@
 from msplatform.assembly.resolve_assembly import validate_composition_plan_contract
 from msplatform.components.rf_multipole.design_request_files import compile_design_request
 from msplatform.components.rf_multipole.assembly_interface import build_assembly_interface
+from msplatform.components.orthogonal_accelerator.assembly_interface import build_assembly_interface as build_oa_interface
 from msplatform.components.rf_multipole.electrode_topology import build_electrode_topology
 from msplatform.adapters.simion.accelerator_projection import project_side_opening
-from msplatform.components.single_reflection_oa_tof.accelerator_geometry import resolve_accelerator_geometry
-from msplatform.components.single_reflection_oa_tof.assembly_interface import resolve_assembly_interface
-from msplatform.components.single_reflection_oa_tof.electrode_topology import resolve_frontend_field_domain
+from msplatform.components.single_reflection_oa_tof.accelerator_geometry import resolve_accelerator_geometry, resolve_oa_provider
 
 
 def write_json(path, document):
@@ -48,7 +47,7 @@
 
 
 def direct_inputs(root, sources, *, oa_gap=0., rf_gap=0.):
-    """Build actual component3/plan5 mechanical placements and RF native maps."""
+    """Build actual component5/plan9 mechanical placements and RF native maps."""
     oatof = candidate_300mm_fixture()
     projection = resolve_accelerator_geometry(oatof, variant_id="three_zone_square")
     repeller = oatof["accelerator_topology"]["planes_global_z_mm"]["repeller"]
@@ -62,10 +61,11 @@
         pa_origin_mm={axis: domain["pa_bounds_mm"][axis+"_min"] for axis in "xyz"})
     interfaces = {name: build_assembly_interface(value, geometry_profile_id=None)
                   for name, value in sources.items()}
-    interfaces["oatof"] = resolve_assembly_interface(oatof, projection=projection,
-        geometry_profile_id=None, schema_version=3)
-    instances = [dict(instance_id="oatof", project_id="single_reflection_oa_tof_mass_analyzer",
-        transform=dict(schema_version=1, role="rigid_transform", from_frame_id="oatof_global",
+    oa = resolve_oa_provider(oatof, projection=projection, geometry_profile_id=None)
+    interfaces["oatof"] = build_oa_interface(oa["mechanical"], geometry_profile_id=None)
+    assert interfaces["oatof"]["ports"] == oa["ports"]
+    instances = [dict(instance_id="oatof", component_id=interfaces["oatof"]["component_id"],
+        transform=dict(schema_version=1, role="rigid_transform", from_frame_id=interfaces["oatof"]["local_frame_id"],
             to_frame_id="oatof_global", rotation=[[1,0,0],[0,1,0],[0,0,1]], translation_mm=[0,0,0]))]
     names = list(sources)
     downstream_x = -122.8
@@ -73,7 +73,7 @@
         ports = interfaces[name]["ports"]
         gap = oa_gap if name == names[-1] else rf_gap
         tx = downstream_x - ports["mechanical_exit"]["center_mm"][2] - gap
-        instances.append(dict(instance_id=name, project_id=sources[name]["identity"]["project_id"],
+        instances.append(dict(instance_id=name, component_id=interfaces[name]["component_id"],
             transform=dict(schema_version=1, role="rigid_transform",
                 from_frame_id=sources[name]["coordinate"]["coordinate_id"], to_frame_id="oatof_global",
                 rotation=[[0,0,1],[1,0,0],[0,1,0]], translation_mm=[tx,0,z])))
@@ -85,14 +85,13 @@
             upstream=dict(instance_id=name, port_id="mechanical_exit"),
             downstream=dict(instance_id=target, port_id="side_entry" if target=="oatof" else "mechanical_entrance"),
             gap_mm=oa_gap if target=="oatof" else rf_gap, coupling_mode="monolithic_joint_solve"))
-    recipe = dict(schema_version=1, role="assembly_recipe", integration_id="instrument_assembly",
-        recipe_id="direct_request4_zero_gap", assembly_frame_id="oatof_global",
+    recipe = dict(schema_version=5, role="assembly_composition", assembly_definition_id="direct_request4_zero_gap",
+        assembly_frame_id="oatof_global",
         position_tolerance_mm=1e-9, angular_tolerance_rad=1e-9,
-        instances=instances, connections=connections)
+        instances=instances, connections=connections, containments=[])
     maps, records = {}, {}
     for number, (name, value) in enumerate({**sources, "oatof": oatof}.items()):
-        keys = (resolve_frontend_field_domain(oatof, projection=projection)["electrode_group_ids"]
-                if name=="oatof" else [row["electrode_group_id"] for row in build_electrode_topology(value)])
+        keys = [row["electrode_group_id"] for row in interfaces[name]["component_electrodes"]]
         maps[name] = {key: 1 + number*100 + index*2 for index, key in enumerate(keys)}
         path = root / name / "resolved_design.json"
         write_json(path, value)
@@ -108,7 +107,7 @@
     validate_composition_plan_contract(plan)
     projection = resolve_accelerator_geometry(oatof, variant_id='three_zone_square')
     poses = {row['instance_id']: RigidTransform.from_contract(row['transform'])
-             for row in plan['recipe']['instances']}
+             for row in plan['composition']['instances']}
     poses = {name: relative_transform(pose, poses['oatof']) for name, pose in poses.items()}
     result = {}
     for name, source in sources.items():
@@ -119,7 +118,7 @@
     port = plan['components']['oatof']['ports']['side_entry']
     opening = dict(center_mm=port['center_mm'], width_mm=port['cross_section']['width_mm'],
                    height_mm=port['cross_section']['height_mm'])
-    for edge in plan['recipe']['connections']:
+    for edge in plan['composition']['connections']:
         name, target = edge['upstream']['instance_id'], edge['downstream']['instance_id']
         if edge['gap_mm'] == 0:
             require_separate_face_conductors(name, result[name, 'exit'], target,
@@ -129,7 +128,7 @@
 
 def reframe_parent(plan, *, rotation=((1.,0.,0.),(0.,1.,0.),(0.,0.,1.)), translation=(0.,0.,0.)):
     """Change only the arbitrary parent frame before comparing relative sections."""
-    recipe = copy.deepcopy(plan['recipe'])
+    recipe = copy.deepcopy(plan['composition'])
     parent = RigidTransform(recipe['assembly_frame_id'], 'laboratory', rotation, translation)
     recipe['assembly_frame_id'] = parent.to_frame_id
     for instance in recipe['instances']:
@@ -157,7 +156,7 @@
             oatof, options = direct_inputs(Path(directory), {"multipole":source})
             before = copy.deepcopy((source, oatof, options))
             faces = physical_faces({"multipole":source}, oatof, **options)
-            self.assertEqual(options["composition_plan"]["schema_version"], 5)
+            self.assertEqual(options["composition_plan"]["schema_version"], 9)
             self.assertTrue(faces["multipole", "exit"])
             self.assertTrue(all(section[4] for section in faces["multipole", "exit"]))
             self.assertEqual((source, oatof, options), before)
@@ -192,7 +191,7 @@
             # Composed decimal port offsets differ by one binary64 ULP.
             self.assertAlmostEqual(faces["first", "exit"][0][1][0],
                                    faces["second", "entrance"][0][1][0], places=12)
-            self.assertEqual([row["gap_mm"] for row in options["composition_plan"]["recipe"]["connections"]],
+            self.assertEqual([row["gap_mm"] for row in options["composition_plan"]["composition"]["connections"]],
                              [0., 0.])
             self.assertEqual((sources, oatof, options), original)
 
@@ -221,8 +220,8 @@
                                                       for name,mapping in changed["electrode_bindings"].items()}
                 elif variation == "order":
                     plan = changed["composition_plan"]
-                    plan["recipe"]["instances"].reverse()
-                    changed["composition_plan"] = compile_assembly_layout(plan["recipe"], plan["components"])
+                    plan["composition"]["instances"].reverse()
+                    changed["composition_plan"] = compile_assembly_layout(plan["composition"], plan["components"])
                 elif variation == "frame":
                     changed["composition_plan"] = reframe_parent(changed["composition_plan"], translation=(0.,64.,0.))
                 else:
```
