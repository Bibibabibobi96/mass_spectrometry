## D Changed: MR, electrode-binding and IP continuation test inputs

Base `a9df298f82f5a4db7adbc257d334effd3063ba2a`, GitHub Changed `47515053579`. Apply only the patch between the diff fences (include final LF), exact SHA-256 `8a553c06d59b5fa58282969f81b09af7837fdd0563d12e21f30cf7b77abf0f8e`. Do not merge this handoff branch. Only three existing test paths; no production implementation, legacy source aliases, cached native or frozen witness payloads.

MR/electrode: current MR v5 geometry and v9 Assembly compiler, still check original physical counts/tolerances and explicitly reject old executable input. Whole two modules 14/14 exact a9 isolated. The separate two-file existing IP provider test patch (`3e76a5ca`) covers the sixth Assembly error and independently also applied clean on a9 and passed 8/8; don't duplicate it in this patch.

IP continuation: first complete InstalledCore failure was the embedded valid fixture handing a historical plan lacking complete-population key/action to the strict current reader. New current fixture and retained/expanded failure checks, no change to the original historical blob. Embedded actual public client slice rerun with fresh directly built wheel and separate sdist-built wheel, from detached dirs, interpreter -I, package origin verified from each new install. Both 14 cases and hidden-module negative passed. This is not a full InstalledCore rerun. Two obsolete historical-fixture plumbing lines appear in context of RF InstalledCore queued patch, so apply RF precursor before this patch if relevant or exact local manual 2-line integration with neither test removed. No Repository/native. Scientific boundaries remain separate.

```diff
--- a/tests/assembly/multi_reflection_tof/analysis/test_assembly_interface.py
+++ b/tests/assembly/multi_reflection_tof/analysis/test_assembly_interface.py
@@ -35,9 +35,19 @@
         source = copy.deepcopy(complete_geometry())
         before = copy.deepcopy(source)
         interface = resolve_assembly_interface(source)
-        validate_schema(interface, "component_geometry_interface.schema.json")
-        identities = [item["component_electrode_id"] for item in interface["component_electrodes"]]
+        validate_schema(interface, "component_geometry_interface_v5.schema.json")
+        from msplatform.components.multi_reflection_tof.assembly_interface import _component_electrodes
+        identities = [item["component_electrode_id"] for item in _component_electrodes(source)]
         self.assertEqual(identities, [1, 2, 3, 4, 5, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15, 16, 17, 18, 20, 25])
+        self.assertCountEqual(
+            [item["electrode_group_id"] for item in interface["component_electrodes"]],
+            [f"{side}_mirror_layer_{layer}" for side in ("positive", "negative") for layer in range(1, 6)]
+            + [f"{side}_{suffix}" for side in ("positive", "negative")
+               for suffix in ("stripe_set_1", "stripe_set_2", "mirror_ground_shield")]
+            + [f"{station}_{suffix}" for station in ("accelerator_exit", "central_ground_left")
+               for suffix in ("prism", "prism_shield")]
+            + ["central_ground", "detector"],
+        )
         self.assertEqual(source, before)
         self.assertEqual(set(interface["ports"]), {"accelerator_entry"})
         self.assertEqual({item["id"] for item in source["mirror_e_closures"]}, {5, 10})
@@ -59,7 +69,7 @@
         self.assertEqual(design, before)
         self.assertEqual(actual["resolved_design"], complete_geometry())
         interface = actual["assembly_interface"]
-        validate_schema(interface, "component_geometry_interface_v3.schema.json")
+        validate_schema(interface, "component_geometry_interface_v5.schema.json")
         self.assertEqual(interface["ports"], resolve_assembly_interface(complete_geometry())["ports"])
         groups = {item["electrode_group_id"] for item in interface["component_electrodes"]}
         self.assertEqual(len(groups), 22)
@@ -77,7 +87,9 @@
         missing_shield = copy.deepcopy(actual["resolved_design"])
         missing_shield["mirror_ground_shields"].pop()
         with self.assertRaisesRegex(ValueError, "mirror ground shield"):
-            resolve_assembly_interface(missing_shield, geometry_profile_id=authority["geometry_profile_id"], schema_version=3)
+            resolve_assembly_interface(missing_shield, geometry_profile_id=authority["geometry_profile_id"])
+        with self.assertRaisesRegex(ValueError, "schema version 5"):
+            resolve_assembly_interface(complete_geometry(), schema_version=3)
         from msplatform.contracts.rigid_transform import RigidTransform
         transform = RigidTransform("orthogonal_accelerator_exit_origin_v1",
             "astral.xyz.reflection_z.drift_y.transverse_x.v2",
@@ -145,10 +157,10 @@
         source = geometry()
         before = copy.deepcopy(source)
         interface = resolve_assembly_interface(source)
-        validate_schema(interface, "component_geometry_interface.schema.json")
+        validate_schema(interface, "component_geometry_interface_v5.schema.json")
         self.assertEqual(source, before)
         self.assertEqual(interface["variant_id"], "complete_mr_analyzer")
-        self.assertIn(dict(component_electrode_id=18, role="prism_ground_shield"), interface["component_electrodes"])
+        self.assertIn(dict(electrode_group_id="accelerator_exit_prism_shield", role="prism_ground_shield"), interface["component_electrodes"])
         port = interface["ports"]["accelerator_entry"]
         self.assertEqual(port["center_mm"], [0, -55, 5.3])
         self.assertEqual(port["outward_normal"], [0, 0, 1])
--- a/tests/assembly/test_electrode_binding.py
+++ b/tests/assembly/test_electrode_binding.py
@@ -4,9 +4,12 @@
 import copy
 import unittest
 
+from tests.assembly.test_assembly_identity_v5 import current_fixture
 from tests.assembly.test_resolve_assembly import direct_fixture
 from msplatform.assembly.electrode_binding import ElectrodeKey, validate_electrode_bindings
-from msplatform.assembly.resolve_assembly import compile_assembly_layout, derive_assembly_scope
+from msplatform.assembly.resolve_assembly import (
+    _layout_facts, compile_assembly_layout, derive_assembly_scope, read_historical_assembly_plan,
+)
 from msplatform.contracts.machine_contracts import ContractError, validate_schema
 
 
@@ -102,17 +105,17 @@
                     validate_electrode_bindings(old_interfaces, record, field_domain_id="parent", provider_inputs=inputs,
                                                 electrode_group_scope=supplied)
 
-    def test_current_groups_use_component_three_plan_five_and_binding_two(self):
-        recipe, interfaces, inputs, bindings = fixture()
+    def test_current_groups_use_component_five_plan_nine_and_binding_two(self):
+        _, _, inputs, bindings = fixture()
+        recipe, interfaces = current_fixture()
         for interface in interfaces.values():
-            interface["schema_version"] = 3
             interface["component_electrodes"] = [dict(electrode_group_id="electrode", role="boundary")]
         bindings["schema_version"] = 2
         for row in bindings["bindings"]:
             row["electrode_group_id"] = row.pop("scientific_id")
         validate_electrode_bindings(interfaces, bindings, field_domain_id="parent", provider_inputs=inputs)
         plan = compile_assembly_layout(recipe, interfaces)
-        self.assertEqual(plan["schema_version"], 5)
+        self.assertEqual(plan["schema_version"], 9)
         self.assertEqual(derive_assembly_scope(plan), plan)
         with self.assertRaises(ContractError):
             validate_schema(plan, "composition_plan_v4.schema.json")
@@ -148,11 +151,14 @@
 
     def test_versions_dispatch_explicitly_and_preserve_old_contracts(self):
         old_recipe, old_interfaces = direct_fixture()
-        old = compile_assembly_layout(old_recipe, old_interfaces)
-        self.assertEqual(old["schema_version"], 3)
-        recipe, interfaces, _, _ = fixture()
+        old = _layout_facts(old_recipe, old_interfaces, enclosure_layout=False, historical=True)
+        old.update(schema_version=7, composition=copy.deepcopy(old_recipe))
+        self.assertEqual(read_historical_assembly_plan(old), old)
+        with self.assertRaises(ContractError):
+            compile_assembly_layout(old_recipe, old_interfaces)
+        recipe, interfaces = current_fixture()
         current = compile_assembly_layout(recipe, interfaces)
-        self.assertEqual(current["schema_version"], 4)
+        self.assertEqual(current["schema_version"], 9)
         self.assertEqual(derive_assembly_scope(current), current)
         local = derive_assembly_scope(current, local_scope=dict(instance_ids=["guide"],
             research_scope="guide only", boundary_assumptions="external downstream boundary"))
@@ -162,9 +168,9 @@
         with self.assertRaises(ContractError):
             validate_schema(current, "composition_plan.schema.json")
         with self.assertRaises(ContractError):
-            validate_schema(old, "composition_plan_v4.schema.json")
+            validate_schema(old, "composition_plan_v9.schema.json")
         interfaces["guide"] = old_interfaces["guide"]
         with self.assertRaisesRegex(ContractError, "version"):
             compile_assembly_layout(recipe, interfaces)
 
 
--- a/tests/contracts/test_installed_scientific_core.py
+++ b/tests/contracts/test_installed_scientific_core.py
@@ -5783,7 +5783,6 @@
     cwd=rfconv_run_root,capture_output=True,text=True,encoding='utf-8',timeout=60,check=False)
 assert rfconv_absent.returncode and 'No module named' in rfconv_absent.stderr,rfconv_absent.stdout+rfconv_absent.stderr
 print('INSTALLED_RF_CONVERGENCE=PASS')
-ipread_probe=fixture['ip_reader']
 ipread_child=r"""import importlib,importlib.abc,json,os,pathlib,sys,sysconfig
 print('IP_READER_CHILD_START='+json.dumps(dict(pid=os.getpid(),executable=sys.executable,version=sys.version)),file=sys.stderr,flush=True)
 q=json.load(sys.stdin)
@@ -5816,30 +5815,54 @@
     result=subprocess.CompletedProcess(args,process.returncode,stdout,stderr);result.host_pid=process.pid
     return result
 ipread_root=root/('ip-reader-installed-'+sys.argv[2]);ipread_root.mkdir()
-ipread_old_ref=next(c['outcome']['return'] for c in ipread_probe['cases'] if c['case']=='valid')
 ipread_new_ref=ipread_root/'reference/simion'
-ipread_old_parent=str(pathlib.Path(ipread_old_ref).parent)
-ipread_new_parent=str(ipread_new_ref.parent)
-for ipread_case in ipread_probe['cases']:
-    ipread_run=ipread_root/ipread_case['case'];(ipread_run/'inputs').mkdir(parents=True)
-    ipread_plan=ipread_run/'inputs/simion_whole_unit_replay_plan.json';ipread_input=ipread_case['input_before']
-    if ipread_input['exists']:
-        import base64
-        ipread_raw=base64.b64decode(ipread_input['base64']);assert hashlib.sha256(ipread_raw).hexdigest()==ipread_input['sha256']
-        ipread_bom=ipread_raw.startswith(b'\xef\xbb\xbf');ipread_text=ipread_raw.decode('utf-8-sig')
-        ipread_text=ipread_text.replace(json.dumps(ipread_old_parent)[1:-1],json.dumps(ipread_new_parent)[1:-1])
-        ipread_raw=(b'\xef\xbb\xbf' if ipread_bom else b'')+ipread_text.encode('utf-8');ipread_plan.write_bytes(ipread_raw)
+ipread_event={'path':str(ipread_new_ref/'events.csv')}
+ipread_unit=dict(key='complete_population',action='reuse',terminal_outputs=[ipread_event])
+ipread_valid=dict(role='simion_whole_unit_replay_plan',status='ready',reusable_unit_count=1,
+                  replay_unit_count=0,units=[ipread_unit])
+ipread_population_error=('builtins.ValueError','IP continuation plan does not bind a complete population')
+ipread_event_error=('builtins.ValueError','IP continuation events reference differs')
+def ipread_encode(value):
+    return json.dumps(value).encode('utf-8')
+ipread_cases=[
+    ('no_plan',None,None),
+    ('valid',ipread_encode(ipread_valid),None),
+    ('valid_bom',b'\xef\xbb\xbf'+ipread_encode(ipread_valid),None),
+    ('malformed_json',b'{"role":',('json.decoder.JSONDecodeError','Expecting value: line 1 column 9 (char 8)')),
+    ('wrong_role',ipread_encode(dict(ipread_valid,role='wrong')),ipread_population_error),
+    ('wrong_status',ipread_encode(dict(ipread_valid,status='wrong')),ipread_population_error),
+    ('wrong_reusable_count',ipread_encode(dict(ipread_valid,reusable_unit_count=0)),ipread_population_error),
+    ('wrong_replay_count',ipread_encode(dict(ipread_valid,replay_unit_count=1)),ipread_population_error),
+    ('missing_units',ipread_encode({k:v for k,v in ipread_valid.items() if k!='units'}),ipread_population_error),
+    ('wrong_key',ipread_encode(dict(ipread_valid,units=[dict(ipread_unit,key='partial_population')])),ipread_population_error),
+    ('wrong_action',ipread_encode(dict(ipread_valid,units=[dict(ipread_unit,action='replay')])),ipread_population_error),
+    ('missing_outputs',ipread_encode(dict(ipread_valid,units=[{k:v for k,v in ipread_unit.items()
+                                                             if k!='terminal_outputs'}])),
+     ('builtins.KeyError',"'terminal_outputs'")),
+    ('duplicate_events',ipread_encode(dict(ipread_valid,units=[dict(ipread_unit,terminal_outputs=[ipread_event]*2)])),
+     ipread_event_error),
+    ('wrong_parent',ipread_encode(dict(ipread_valid,units=[dict(ipread_unit,
+         terminal_outputs=[{'path':str(ipread_new_ref.parent/'wrong'/'events.csv')}])])),ipread_event_error),
+]
+for ipread_label,ipread_raw,ipread_error in ipread_cases:
+    ipread_run=ipread_root/ipread_label;(ipread_run/'inputs').mkdir(parents=True)
+    ipread_plan=ipread_run/'inputs/simion_whole_unit_replay_plan.json'
+    if ipread_raw is not None:
+        ipread_plan.write_bytes(ipread_raw)
     ipread_before=ipread_plan.read_bytes() if ipread_plan.exists() else None
-    ipread_run_result=ipread_run_child(ipread_case['case'],ipread_run,
+    ipread_run_result=ipread_run_child(ipread_label,ipread_run,
         json.dumps(dict(run=str(ipread_run),blocked=[str(p) for p in blocked_source_roots])))
     assert ipread_run_result.returncode==0, (
-        f"IP reader child failed: case={ipread_case['case']!r}, pid={ipread_run_result.host_pid}, returncode={ipread_run_result.returncode}, "
+        f"IP reader child failed: case={ipread_label!r}, pid={ipread_run_result.host_pid}, returncode={ipread_run_result.returncode}, "
         f"command={ipread_run_result.args!r}, cwd={str(ipread_run)!r}, "
         f"stdout={ipread_run_result.stdout!r}, stderr={ipread_run_result.stderr!r}"
     )
-    ipread_actual=json.loads(ipread_run_result.stdout);ipread_expected=copy.deepcopy(ipread_case['outcome'])
-    if 'return' in ipread_expected:ipread_expected['return']=str(ipread_run/'simion' if ipread_case['case']=='no_plan' else ipread_new_ref)
-    assert ipread_actual==ipread_expected,(ipread_case['case'],ipread_actual,ipread_expected)
+    ipread_actual=json.loads(ipread_run_result.stdout)
+    if ipread_error is None:
+        ipread_expected={'return':str(ipread_run/'simion' if ipread_label=='no_plan' else ipread_new_ref)}
+    else:
+        ipread_expected=dict(zip(('exception_type','exception_message'),ipread_error))
+    assert ipread_actual==ipread_expected,(ipread_label,ipread_actual,ipread_expected)
     assert (ipread_plan.read_bytes() if ipread_plan.exists() else None)==ipread_before
 from msplatform.results import ip_continuation as ipread_module
 ipread_path=pathlib.Path(ipread_module.__file__).resolve();ipread_original=ipread_path.read_bytes();ipread_held=ipread_path.with_suffix('.ipread-held')
@@ -9292,7 +9315,6 @@
                 SameSolverNumericalConvergenceTests, PORTABLE_INPUT_ROLES, PORTABLE_SIMION_OUTPUT_ROLES,
             )
             rfconv_oracle = json.loads((REPO_ROOT / 'tests/components/rf_multipole_ion_optics/fixtures/rf_convergence_old_witness.json').read_text(encoding='utf-8'))
-            ipread_oracle = json.loads((REPO_ROOT / 'tests/components/ion_processor/fixtures/ip_reader_old_witness.json').read_text(encoding='utf-8'))
             rfconv_project = REPO_ROOT / 'src/msplatform/components/rf_multipole'
             for rfconv_name, rfconv_hash in rfconv_oracle['authorities'].items():
                 authority = _rf_convergence_witness_authority(rfconv_name)
@@ -9473,7 +9495,7 @@
                                               rf_finite_extraction=self.rf_finite_extraction_probe_fixture(),
                                               rf_l1_managed=self.rf_l1_managed_probe_fixture(root),
                                               rf_response_comparison=self.rf_response_comparison_probe_fixture(),
-                                              rf_convergence=rfconv_fixture, ip_reader=ipread_oracle,
+                                              rf_convergence=rfconv_fixture,
                                               reflectron_fit={**json.loads((REPO_ROOT / 'tests/components/single_reflection_oa_tof_mass_analyzer/fixtures/reflectron_fit_capture.json').read_text(encoding='utf-8')),
                                                   'analysis_sha256': hashlib.sha256((REPO_ROOT / 'src/msplatform/analysis/reflectron_voltage_fit.py').read_bytes()).hexdigest()},
                                               rf_transport_comparison=json.loads((REPO_ROOT / 'tests/components/rf_multipole_ion_optics/fixtures/rf_transport_comparison_old_witness.json').read_text(encoding='utf-8')),
```
