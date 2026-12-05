# Retire unused composite-frontend selector

Exact base `9cb739bf278ed43577b66ef22cbf71433f5808aa`. Changes only public source and its test fixture: remove the unused old whole-composite selector, not the live split frontend or electrode binding. Package and caller census and original old-entrypoint negative unchanged. Verified 41/41 current Program tests from exact clean patched tree, actual checksum-verified Lua 5.1.5, 0 skips. Source −17 lines; test −5 net, no added files. Raw patch is 3,786 B SHA-256 `473bba36d77fae15571dc067ab847a30bfbc5d303d561f048265bb93290a55b3`; do not merge carrier. No commercial solve or local Repository authorization.

```diff
--- a/src/msplatform/assembly/models/oa_tof/frontend.py
+++ b/src/msplatform/assembly/models/oa_tof/frontend.py
@@ -2,23 +2,6 @@
 from msplatform.assembly.electrode_binding import validate_electrode_bindings
 
 
-def composite_frontend_instances(plan: dict) -> tuple[tuple[str, ...], str]:
-    """Select all native multipoles and the one oaTOF body in scope."""
-    multipoles, analyzers = [], []
-    for instance_id in plan['scope']['instance_ids']:
-        project = plan['components'][instance_id]['component_id']
-        if project == 'single_reflection_oa_tof_mass_analyzer':
-            analyzers.append(instance_id)
-        elif project == 'rf_multipole_ion_optics':
-            multipoles.append(instance_id)
-        else:
-            raise ValueError(f'{instance_id}: native single-reflection renderer/field/drive is unsupported for {project}')
-    if len(analyzers) != 1:
-        raise ValueError(f'native single-reflection requires one oaTOF and zero or more multipoles; '
-                         f'oaTOF={analyzers}, multipoles={multipoles}')
-    return tuple(multipoles), analyzers[0]
-
-
 def split_frontend_instances(plan: dict) -> tuple[tuple[str, ...], str, str]:
     """Select distinct RF, OA and downstream providers from a contained composition."""
     if type(plan.get("schema_version")) is not int or plan["schema_version"] != 9:
--- a/tests/assembly/single_reflection/test_single_reflection_program.py
+++ b/tests/assembly/single_reflection/test_single_reflection_program.py
@@ -29,7 +29,6 @@
     DOWNSTREAM_STATIC_ASSET_ROLE, DOWNSTREAM_STATIC_ASSET_REPRESENTATION,
 )
 from msplatform.adapters.simion.lua_serialization import lua_value as _lua_value
-from msplatform.assembly.models.oa_tof.frontend import composite_frontend_instances
 from tests.assembly.single_reflection.test_support.legacy_transport import load_transport_case
 
 ROOT = Path(__file__).resolve().parents[3]
@@ -536,17 +535,13 @@
             bank = kwargs['standalone_dynamic_field_bank']
             kwargs['standalone_dynamic_field_paths'] = response_paths(
                 bank if isinstance(bank, dict) else self.dynamic, self.root)
-        if hasattr(self, "prepared_model"):
-            kwargs.setdefault("prepared_model", self.prepared_model)
-            kwargs["split_facts"] = model_split_facts(self.prepared_model)
-            kwargs["field_facts"] = admit_split_field_facts(self.prepared_model,
-                rf_reference_voltage_v=self.field_reference_voltage_v)
-            return build_successor_program(
-                {self.rf_instance: self.upstream}, self.design, self.oatof, **kwargs,
-                native_path_source=resource_path('native_run_path.lua').read_text(encoding='utf-8-sig'))
-        instances, _ = composite_frontend_instances(kwargs['frontend_geometry']['composition_plan'])
-        providers = {instances[0]: self.upstream} if instances else {}
-        return build_successor_program(providers,self.design,self.oatof,**kwargs, native_path_source=resource_path('native_run_path.lua').read_text(encoding='utf-8-sig'))
+        kwargs.setdefault("prepared_model", self.prepared_model)
+        kwargs["split_facts"] = model_split_facts(self.prepared_model)
+        kwargs["field_facts"] = admit_split_field_facts(self.prepared_model,
+            rf_reference_voltage_v=self.field_reference_voltage_v)
+        return build_successor_program(
+            {self.rf_instance: self.upstream}, self.design, self.oatof, **kwargs,
+            native_path_source=resource_path('native_run_path.lua').read_text(encoding='utf-8-sig'))
 
     def use_current_program(self, *, pulse=None, change_author=None, fine=False, rf_reference_voltage_v=10000.):
         """Prepare real current geometry, electrical drive and workpoints."""
```
