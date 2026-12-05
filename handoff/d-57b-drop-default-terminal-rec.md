# D remove redundant default SIMION terminal REC

Baseline 57b1c6071ff9ae5f91f8d0458e89e8dfc6c6dcbf. Apply only as three scoped hunks after exact Git preimage check, or reconcile with in-flight tracing changes. Staging branch must not be merged. Raw patch SHA-256 6934699fc996cbbf9653b9c20e7fe5943235c08f815f435ec073f1c59e4b53b9.

Only the synthesized public text duplicate is retired. Native callbacks and collection terminal evidence remain necessary; historical frozen REC unchanged. Actual inert N100 A/B removed one 201-line 26,993-byte file, keeping event/initial/terminal/trajectory data and raw callbacks. 19/19 focused tests; additional recovery comparison unchanged (9 pass, 3 Windows skips, one same unrelated stale fixture failure). Verify Windows directed publisher and explicit predecessor recovery; no vendor or Repository needed. This is separate from pending RF paired source.

```diff
--- a/docs/INTEGRATION.md
+++ b/docs/INTEGRATION.md
@@ -260,6 +260,8 @@
 The installed `cae4af65` candidate completed run `20261123_173842__sim__simion__track-53a00656736e` with three real native operations, successful build and cold reopen, one Fly and all writers stopped. Its original ID 1000003, birth 6D, clock and weight match the retained cohort. The actual native splat is in RF instance 2 at 5.20681410792426 us with complete terminal 6D, at the previously identified first-segment rod-1 location; `mr_observations.status` remains `not_recorded`. This closes the current transport/cold-reopen defect and reproduces a physical RF collision, not MR arrival, N100 or scientific qualification. Independent replay `20261123_180459__sim__simion__track-072611795469` reused the one completed unit with zero native and Refine calls, reproduced the same 6D terminal evidence and left the parent manifest at 240955 bytes / SHA-256 `5DD375B37EFABE934D786960405D6B5E31DDDF2021A72A33B8A476D45ECDBC18`.
 
 The same installed candidate completed original-N100 run `20261123_181408__sim__simion__track-6c3452be5e6f`: 100 original IDs, 100 unique terminal 6D records, three native operations and 125.52 seconds of Fly, with zero Refine and all writers stopped. SIMION reports 100 splats (99 in RF instance 2 and one in background instance 1); `mr_observations.status` remains `not_recorded`. This is a complete native functional run with an observed zero-transmission outcome, not an MR success or qualification. Its structured terminal evidence is present; that older path generated no `terminal-6d.rec`. The successor `be3f24b4` N1 run `20261123_185142__sim__simion__track-b2782608a15b` now publishes both collection JSON and a 304-byte `results/terminal-6d.rec` (SHA-256 `9D7AE4A0C82D5D79E8873287716687A32F3688483EEF5B6BBC0BCD660D472104`), with matching native TOF and 6D for Start/Splat and unchanged unknown-cause taxonomy. The `d7e7386c` candidate then completed N100 run `20261123_193954__sim__simion__track-55feb1d829d8` with both structured terminal evidence and a 201-line REC for 100 original IDs, and replay `20261123_200008__sim__simion__track-f28761f03469` reused the complete unit with zero native and Refine calls while leaving the parent manifest identity unchanged. The same candidate passed the direct-wheel and sdist-rebuilt-wheel outside-checkout acceptance test in 2148.265 seconds. These results close the retained native functional/recovery and installation mechanisms; the complete gate and final clean-SHA acceptance remain separate.
+
+Current runs retain the native callback log and structured terminal evidence; where the tracing route publishes canonical ParticleData, its typed products are unchanged. The derived `terminal-6d.rec` is no longer a default output. Earlier REC files remain historical evidence.
 
 The `b9aecb81` original-N100 run `20261125_142312__sim__simion__track-f9c1505b554d` and its zero-native replay retain complete current terminal evidence and a 201-line REC. A read-only reparse with the current collector now classifies all 100 previously unknown categories as `native_splat_observed`: 99 retained preaction codes are `-1`, one is `-3`, and every outcome has terminal position and velocity. This is an observed native-stop classification, not a specific-electrode attribution or MR arrival; `mr_observations.status=not_recorded` remains unchanged. The historical collection, manifest and REC bytes were not rewritten. Final native acceptance of the collector change remains pending on its clean candidate SHA.
 
--- a/src/msplatform/applications/simion_tracing_execution.py
+++ b/src/msplatform/applications/simion_tracing_execution.py
@@ -1052,12 +1052,6 @@
                     or [row.get('particle_id') for row in provenance.get('mother_records', [])] != ids):
                 raise ValueError('SI publication requires the complete original birth cohort')
         result, version = _publish_split_particle_data(session, plan, collection, geometry, document, executable_identity, records, recovery=recovery)
-    if collection.get('terminal_evidence',{}).get('status') == 'recorded_v1':
-        from msplatform.adapters.simion.terminal_recording import render_terminal_6d_rec
-        terminal_rec = session.declare_file(session.result_dir/'terminal-6d.rec','required_evidence')
-        with terminal_rec.open('x',encoding='utf-8',newline='\n') as stream:
-            stream.write(render_terminal_6d_rec(collection['terminal_evidence']))
-        records['terminal_6d_rec'] = file_record(session.canonical_path(terminal_rec),'required_evidence')
     with output.open('x',encoding='utf-8',newline='\n') as stream:
         stream.write(json.dumps(collection,ensure_ascii=False,allow_nan=False,indent=2)+'\n')
     records['collection'] = file_record(session.canonical_path(output),'required_evidence')
--- a/tests/contracts/test_simion_tracing_execution.py
+++ b/tests/contracts/test_simion_tracing_execution.py
@@ -591,7 +591,9 @@
             artifact,Session,producer=tracing_action_fixture(self,root)
             metadata,records=artifact.metadata,artifact.data_records
             session=Session()
-            with patch('msplatform.applications.simion_model_execution._protected_source') as protection:
+            with patch('msplatform.applications.simion_tracing_execution.windows_binary_version',
+                       return_value='inert-protocol-fixture'), \
+                 patch('msplatform.applications.simion_model_execution._protected_source') as protection:
                 result=execute_tracing(session,downstream_reuse_validator=require_downstream_reuse,tracing_identity=tracing_applicability,recovery_preparer=prepare_tracing_recovery_for_session,fields_reference=artifact,particles=self.packet,propagation=self.policy,
                     observations=self.observations,numerics=self.numerics,limits={})
             self.assertEqual(protection.call_count,1)
@@ -634,6 +636,24 @@
             self.assertEqual(collection['execution_profile'], 'explicit_one_complete_cohort_unit_v1')
             self.assertTrue(collection['native_complete'])
             self.assertEqual(len(collection['native_terminals']),100)
+            # Native callbacks and the canonical typed cold-read remain bound.
+            # REC was a derived duplicate, not a tracing input or authority.
+            self.assertNotIn('terminal_6d_rec', product['data'])
+            self.assertFalse((session.result_dir/'terminal-6d.rec').exists())
+            self.assertFalse(any(Path(path).name == 'terminal-6d.rec'
+                                 for path in result['required_output_paths']))
+            ids = self.case['release']['particle_ids']
+            evidence = collection['terminal_evidence']
+            self.assertEqual(evidence['status'], 'recorded_v1')
+            self.assertEqual([row['particle_id'] for row in evidence['particle_evidence']], ids)
+            self.assertTrue(all(row['raw']['records'][-1]['event'] == 'terminate'
+                                for row in evidence['particle_evidence']))
+            raw_log = Path(product['data']['native_stdout']['path']).read_text(encoding='utf-8')
+            self.assertEqual(raw_log.count('SIMION_TERMINAL_V1:'), 2 * len(ids))
+            from msplatform.results.particle_data import read_particle_data
+            typed = read_particle_data(Path(product['data']['particle_data_execution_json']['path']).parent)
+            self.assertEqual([row['particle_id'] for row in typed['initial_states']], ids)
+            self.assertEqual([row['particle_id'] for row in typed['terminal_states']], ids)
             self.assertEqual(collection['original_mother']['mother_particle_ids'],self.case['release']['particle_ids'])
             self.assertEqual(collection['native_calls'],3)
             self.assertTrue(all(row['kwargs']['role']=='SIMION' for row in session.calls))
```
