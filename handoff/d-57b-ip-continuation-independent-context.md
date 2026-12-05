# D InstallCore IP continuation, independent from adjacent RF import

The IP portion of the previous verified handoff, with only its patch context reduced on the old-oracle deletion. No scientific or fixture change from the already-tested IP portion; no RF or MR edits. Applying on current c9108deabf74ddbf02ee12fc162f63fa0bd9bf5c yields ab97e8f61ed30d1e25cf9bf510e23dfbeef9666e. It also checked/applied with the independently changed adjacent RF imports; equivalent IP edits. Archive old witness unchanged. Exact patch SHA 288ebedfa327a9a9244892452a84504833f745e859e9b1879dc78fd715742023. Use Git apply check after inspecting official head, do not overwrite any WIP. Prior two detached wheel arms each ran 14 cases and old module absence. Verify Windows directed IP continuation then commit only that scoped fragment. Do not merge this transport branch or start Repository.

```diff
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
@@ -9294,5 +9317,4 @@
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
