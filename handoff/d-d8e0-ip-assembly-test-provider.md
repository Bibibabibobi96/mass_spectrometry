# Fix two IP Assembly test modules on the current provider

Base d8e0f883aaa05115d5161292e0132ef3b07a0af1. The raw Git patch begins on the first `diff --git` line and continues to EOF (including the final LF). Raw SHA-256 `e31758c8df03f9d36c974178064e3a8484259f551c8fd015266e130504467d03`. Verify with `git apply --check` in the clean integration tree; do not merge the handoff branch. Only two existing tests, +6 physical lines, no production or fixture file changes.

The two official Assembly discovery imports failed because `resolve_assembly_interface` was removed. Use current selected physical design and v5 publication; compare genuine geometry, 15 electrode identities, and source immutability. Use the existing example `composition` and `component_id` for the RF–IP real Assembly. All original misbinding, cutout, frame and mutation negatives remain; no schema-v1 fallback and no geometry/tolerance change. CPython 3.11 exact snapshot: 8 affected checks and 11 neighboring RF–IP compiler checks pass. No vendor solver or full Repository.

diff --git a/tests/assembly/ion_processor/analysis/test_assembly_interface.py b/tests/assembly/ion_processor/analysis/test_assembly_interface.py
index b6c4838..c9dfa5b 100644
--- a/tests/assembly/ion_processor/analysis/test_assembly_interface.py
+++ b/tests/assembly/ion_processor/analysis/test_assembly_interface.py
@@ -2,49 +2,51 @@
 import copy
 import unittest
 
+from msplatform.components.ion_processor.assembly_interface import build_assembly_interface
+from msplatform.components.ion_processor.native_geometry import select_physical_design
 from msplatform.contracts.machine_contracts import validate_schema
 
-from msplatform.components.ion_processor.assembly_interface import (
-    resolve_assembly_interface,
-)
+from tests.components.ion_processor.test_functional import load_config
 
 
-def projection():
-    from msplatform.components.ion_processor.native_geometry import native_projection
-    from tests.components.ion_processor.test_functional import load_config
+def selected_design():
     config = load_config()
-    return native_projection(config["baseline"], config["numerics"])
+    numerics = config["numerics"]
+    return select_physical_design(
+        config["baseline"],
+        selection_grid_mm=numerics["native_grid_mm"],
+        auxiliary_segments=numerics["native_aux_segments"],
+    )
 
 
 class ExtractionShieldInterfaceTests(unittest.TestCase):
     def test_actual_native_guide_inlet_is_open_rod_end_not_hp_lens(self):
-        from msplatform.components.ion_processor.native_geometry import native_projection
-        from tests.components.ion_processor.test_functional import load_config
-        config = load_config()
-        native = native_projection(config["baseline"], config["numerics"])
-        before = copy.deepcopy(native)
-        interface = resolve_assembly_interface(native)
-        validate_schema(interface, "component_geometry_interface.schema.json")
+        selected = selected_design()
+        before = copy.deepcopy(selected)
+        interface = build_assembly_interface(selected)
+        validate_schema(interface, "component_geometry_interface_v5.schema.json")
         port = interface["ports"]["guide_inlet"]
         self.assertEqual(port["center_mm"], [0, 0, 0])
         self.assertEqual(port["outward_normal"], [-1, 0, 0])
         self.assertEqual(port["surface_kind"], "open_rod_entrance")
         self.assertIsNone(port["wall_thickness_mm"])
         self.assertAlmostEqual(port["cross_section"]["inscribed_radius_mm"], 2.)
-        self.assertEqual([row["component_electrode_id"] for row in interface["component_electrodes"]], list(range(1, 16)))
-        self.assertTrue(all(row["electrical_group_id"] == row["component_electrode_id"] for row in interface["component_electrodes"]))
+        electrodes = sorted(selected["projection"]["electrodes"], key=lambda row: row["electrode_id"])
+        self.assertEqual([row["electrode_id"] for row in electrodes], list(range(1, 16)))
+        self.assertEqual(interface["component_electrodes"],
+                         [dict(electrode_group_id=row["name"], role=row["name"]) for row in electrodes])
         self.assertEqual(set(interface["ports"]), {"guide_inlet", "extraction_exit"})
-        self.assertEqual(native, before)
+        self.assertEqual(selected, before)
 
     def test_true_outer_face_width_normal_and_identity_without_mutation(self):
-        source = projection()
-        before = copy.deepcopy(source)
-        interface = resolve_assembly_interface(source)
-        validate_schema(interface, "component_geometry_interface.schema.json")
+        selected = selected_design()
+        before = copy.deepcopy(selected)
+        interface = build_assembly_interface(selected)
+        validate_schema(interface, "component_geometry_interface_v5.schema.json")
         port = interface["ports"]["extraction_exit"]
-        self.assertEqual(source, before)
+        self.assertEqual(selected, before)
         self.assertEqual(interface["variant_id"], "native_ion_processor")
-        self.assertIn(dict(component_electrode_id=14, role="lp_commonmode_shield", electrical_group_id=14), interface["component_electrodes"])
+        self.assertIn(dict(electrode_group_id="lp_commonmode_shield", role="lp_commonmode_shield"), interface["component_electrodes"])
         self.assertEqual(port["center_mm"], [170, 3.5, 0])
         self.assertEqual(port["outward_normal"], [0, 1, 0])
         self.assertEqual(port["wall_thickness_mm"], .5)
@@ -52,13 +54,14 @@ class ExtractionShieldInterfaceTests(unittest.TestCase):
             width_axis=[0, 0, -1], height_axis=[1, 0, 0]))
 
     def test_nondefault_cutout_and_wall_define_port(self):
-        source = projection()
+        selected = selected_design()
+        source = selected["projection"]
         shield = next(item for item in source["electrodes"] if item["electrode_id"] == 14)
         max(shield["solids"], key=lambda item: item["max_mm"][1])["max_mm"][1] = 3.8
         shield["cutouts"][0]["max_mm"][1] = 3.9
         shield["cutouts"][0]["min_mm"][2] = -.6
         shield["cutouts"][0]["max_mm"][2] = .6
-        port = resolve_assembly_interface(source)["ports"]["extraction_exit"]
+        port = build_assembly_interface(selected)["ports"]["extraction_exit"]
         self.assertEqual(port["center_mm"], [170, 3.8, 0])
         self.assertEqual(port["cross_section"]["width_mm"], 1.2)
         self.assertAlmostEqual(port["wall_thickness_mm"], .8)
@@ -66,14 +69,16 @@ class ExtractionShieldInterfaceTests(unittest.TestCase):
     def test_nonpenetrating_or_open_rim_cutout_is_rejected(self):
         for bound, axis, value in (("max_mm", 1, 3.4), ("min_mm", 1, 3.1), ("max_mm", 2, 3.5)):
             with self.subTest(bound=bound, axis=axis):
-                source = projection()
+                selected = selected_design()
+                source = selected["projection"]
                 next(item for item in source["electrodes"] if item["electrode_id"] == 14)["cutouts"][0][bound][axis] = value
                 with self.assertRaisesRegex(ValueError, "E14.*cutout"):
-                    resolve_assembly_interface(source)
+                    build_assembly_interface(selected)
 
     def test_missing_ambiguous_and_wrong_frame_fail_at_provider(self):
         for kind in ("missing", "duplicate", "frame"):
-            source = projection()
+            selected = selected_design()
+            source = selected["projection"]
             if kind == "missing":
                 source["electrodes"] = []
             elif kind == "duplicate":
@@ -81,4 +86,4 @@ class ExtractionShieldInterfaceTests(unittest.TestCase):
             else:
                 source["frame_id"] = "assembly_frame"
             with self.subTest(kind=kind), self.assertRaises(ValueError):
-                resolve_assembly_interface(source)
+                build_assembly_interface(selected)
diff --git a/tests/assembly/rf_ip/test_selected_ip_provider.py b/tests/assembly/rf_ip/test_selected_ip_provider.py
index 09ac6f1..00c458e 100644
--- a/tests/assembly/rf_ip/test_selected_ip_provider.py
+++ b/tests/assembly/rf_ip/test_selected_ip_provider.py
@@ -8,7 +8,6 @@ from pathlib import Path
 
 from msplatform.assembly.factory import assemble
 from msplatform.components.catalog import resolve_component
-from msplatform.components.ion_processor.assembly_interface import resolve_assembly_interface
 from msplatform.components.ion_processor.native_geometry import select_physical_design
 from msplatform.contracts.machine_contracts import ContractError
 
@@ -27,12 +26,14 @@ class SelectedIpProviderTests(unittest.TestCase):
         expected = select_physical_design(self.baseline, selection_grid_mm=0.1, auxiliary_segments=60)
         self.assertEqual(actual.resolved_design, expected)
         self.assertEqual(self.request, before)
-        old = resolve_assembly_interface(expected["projection"])
-        self.assertEqual(actual.assembly_interface["ports"], old["ports"])
+        ports = actual.assembly_interface["ports"]
+        self.assertEqual(set(ports), {"guide_inlet", "extraction_exit"})
+        self.assertEqual(ports["guide_inlet"]["center_mm"], [0, 0, 0])
+        self.assertEqual(ports["extraction_exit"]["center_mm"], [170, 3.5, 0])
         self.assertEqual(len(actual.assembly_interface["component_electrodes"]), 15)
         self.assertEqual([x["electrode_group_id"] for x in actual.assembly_interface["component_electrodes"]],
                          [x["name"] for x in expected["projection"]["electrodes"]])
-        self.assertEqual(old["schema_version"], 1)
+        self.assertEqual(actual.assembly_interface["schema_version"], 5)
         self.assertNotIn("grid_mm", expected["projection"])
 
     def test_explicit_selection_and_nondefault_are_enforced(self):
@@ -50,13 +51,13 @@ class SelectedIpProviderTests(unittest.TestCase):
         example = json.loads((ROOT / "src/msplatform/examples/rf_split_oatof_native_small_v1.json").read_text(encoding="utf-8"))
         rf = resolve_component(example["component_requests"]["multipole"])
         ip = resolve_component(self.request)
-        recipe = copy.deepcopy(example["recipe"])
+        recipe = copy.deepcopy(example["composition"])
         recipe["instances"] = [recipe["instances"][0], recipe["instances"][1]]
         recipe["containments"] = []
         rf_instance, ip_instance = recipe["instances"]
         exit_z = rf.assembly_interface["ports"]["mechanical_exit"]["center_mm"][2]
         rf_instance["transform"]["translation_mm"] = [-exit_z, 0, 0]
-        ip_instance.update(instance_id="ion_processor", project_id="ion_processor")
+        ip_instance.update(instance_id="ion_processor", component_id="ion_processor")
         ip_instance["transform"]["from_frame_id"] = ip.assembly_interface["local_frame_id"]
         recipe["connections"] = [dict(connection_id="mp_ip", upstream=dict(instance_id="multipole", port_id="mechanical_exit"),
                                       downstream=dict(instance_id="ion_processor", port_id="guide_inlet"),
