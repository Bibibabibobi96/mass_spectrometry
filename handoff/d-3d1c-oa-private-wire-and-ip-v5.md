# D-r4: independent OA Store and IP current assembly fixes

Base: 3d1c17f3657eaced5b3f7f07d58dbe59faba81f0. Carrier only; do not merge this branch. These patches are independent, with no files touched by the RF PA/Parquet integration.

1. IP test-only fixture: SHA256 68f72977f896a97420ff99d5e8df349917b8b6fc8679c9d116e4337b7f7c3105, 1431 bytes. Exact 6/6 test methods passed in Linux software. Only use the v5 current contract, preserve physical geometry and rejection assertions.

```diff
--- a/tests/assembly/ion_processor/test_ip_assembly_geometry.py
+++ b/tests/assembly/ion_processor/test_ip_assembly_geometry.py
@@ -36,11 +36,11 @@
         part = resolve_provider(dict(provider_id='ion_processor', design=dict(baseline=baseline)))
         supplied = ResolvedComponent(part.provider_id, selected, part.assembly_interface, source_design=part.source_design)
         frame = part.assembly_interface['local_frame_id']
-        composition = dict(schema_version=3, role='assembly_composition', integration_id='instrument_assembly',
+        composition = dict(schema_version=5, role='assembly_composition', assembly_definition_id='instrument_assembly',
             assembly_frame_id='world', position_tolerance_mm=1e-9, angular_tolerance_rad=1e-12,
-            instances=[dict(instance_id='ip', project_id='ion_processor', transform=dict(schema_version=1,
+            instances=[dict(instance_id='ip', component_id='ion_processor', transform=dict(schema_version=1,
                 role='rigid_transform', from_frame_id=frame, to_frame_id='world',
-                rotation=[[1,0,0],[0,1,0],[0,0,1]], translation_mm=[0,0,0]))], connections=[])
+                rotation=[[1,0,0],[0,1,0],[0,0,1]], translation_mm=[0,0,0]))], connections=[], containments=[])
         return assemble(composition, {'ip': supplied}).components['ip']
 
     def test_identity_preserves_complete_physical_body_and_selected_source(self):
```

2. OA saved vector / trajectory: SHA256 81189ad10347264ca13e2cdd6dea23437ecdc8ea6c8bca259a416116686baa17, 45665 bytes. Current direct and sdist-rebuilt wheels tested off checkout under inert external solver driver with actual Store-backed processing/Parquet. Original two retained diagnostic input CSVs gone from the new run; science, ordered schema, values and cold table preserved. Stopped/unknown result cases tested. Windows file lock and MATLAB/SIMION native witness remain required and are not claimed here. Do not mix frozen or binary inputs into this transfer.

```diff
diff --git a/src/msplatform/adapters/comsol/historical_detector_extraction.py b/src/msplatform/adapters/comsol/historical_detector_extraction.py
index 40c83e0..e114911 100644
--- a/src/msplatform/adapters/comsol/historical_detector_extraction.py
+++ b/src/msplatform/adapters/comsol/historical_detector_extraction.py
@@ -12,6 +12,7 @@ from uuid import uuid4
 
 from msplatform.adapters.comsol.native_execution import (
     declare_runtime_files, freeze_native_sources, matlab_text, require_launcher_completion,
+    validate_stopped_cold_launcher,
 )
 from msplatform.execution.completion import no_particle_batch_completion_api
 from msplatform.execution.native_source_guard import guard_historical_run
@@ -135,23 +136,6 @@ def validate_historical_save_completion(source, *, require_final_pass=True):
         raise ValueError("legacy COMSOL public writer is not stopped") from error
 
 
-def validate_stopped_cold_launcher(path: Path, run_id: str) -> None:
-    """Bind the COMSOL launcher format to the shared native writer validator."""
-    from msplatform.execution.owner import validate_writer_completion
-    receipt = json.loads(path.read_text(encoding="utf-8-sig"))
-    operations = receipt.get("operations")
-    if (receipt.get("schema_version") != 1 or receipt.get("role") != "comsol_launcher_completion"
-            or receipt.get("run_id") != run_id or not isinstance(operations, list) or len(operations) != 1
-            or not isinstance(operations[0], dict) or not isinstance(operations[0].get("operation_id"), str)
-            or not operations[0]["operation_id"].strip()
-            or not isinstance(operations[0].get("observation"), dict)):
-        raise ValueError("cold COMSOL launcher completion identity differs")
-    operation = {"operation_id": operations[0]["operation_id"], "observation": operations[0]["observation"],
-                 "resource_release_id": "comsol-launcher"}
-    validate_writer_completion(writers_stopped=True, expected_operation_ids=(operation["operation_id"],),
-        operations=[operation], resource_releases=[{"release_id": "comsol-launcher", "completion_receipt": receipt}],
-        powershell_owner=True, require_process_identity=True)
-
 
 def _extract_action(session, *, model, saved_context, geometry, analysis_contract, manifest_record, source_root, source_status, label, limits):
     from msplatform.io.manifest_records import freeze_file
diff --git a/src/msplatform/adapters/comsol/native_execution.py b/src/msplatform/adapters/comsol/native_execution.py
index 090e838..56f8783 100644
--- a/src/msplatform/adapters/comsol/native_execution.py
+++ b/src/msplatform/adapters/comsol/native_execution.py
@@ -1,5 +1,6 @@
 """Shared source materialization and receipt checks for COMSOL operations."""
 from __future__ import annotations
+from contextlib import contextmanager
 import json
 from pathlib import Path
 from msplatform.io.manifest_records import freeze_file
@@ -51,6 +52,44 @@ def require_launcher_completion(path: Path, run_id: str) -> None:
         raise ValueError("COMSOL launcher host release is unconfirmed")
 
 
+def validate_stopped_cold_launcher(path: Path, run_id: str) -> None:
+    """Bind the COMSOL launcher format to the shared native writer validator."""
+    from msplatform.execution.owner import validate_writer_completion
+    receipt = json.loads(path.read_text(encoding="utf-8-sig"))
+    operations = receipt.get("operations")
+    if (receipt.get("schema_version") != 1 or receipt.get("role") != "comsol_launcher_completion"
+            or receipt.get("run_id") != run_id or not isinstance(operations, list) or len(operations) != 1
+            or not isinstance(operations[0], dict) or not isinstance(operations[0].get("operation_id"), str)
+            or not operations[0]["operation_id"].strip()
+            or not isinstance(operations[0].get("observation"), dict)):
+        raise ValueError("cold COMSOL launcher completion identity differs")
+    operation = {"operation_id": operations[0]["operation_id"], "observation": operations[0]["observation"],
+                 "resource_release_id": "comsol-launcher"}
+    validate_writer_completion(writers_stopped=True, expected_operation_ids=(operation["operation_id"],),
+        operations=[operation], resource_releases=[{"release_id": "comsol-launcher", "completion_receipt": receipt}],
+        powershell_owner=True, require_process_identity=True)
+
+@contextmanager
+def observe_private_comsol_writer(session, completion: Path):
+    """Retain private Store work until the launcher confirms its nested writer stopped."""
+    from msplatform.execution.processes import ProcessExecutionError
+
+    session.mark_native_work_writer_uncertain(True)
+    try:
+        yield
+    except BaseException as primary:
+        try:
+            if not isinstance(primary, ProcessExecutionError) or primary.receipt.get("not_started") is not True:
+                validate_stopped_cold_launcher(completion, session.run_id)
+        except Exception as closeout:
+            primary.add_note(f"Private COMSOL writer unconfirmed: {closeout}")
+        else:
+            session.mark_native_work_writer_uncertain(False)
+        raise
+    validate_stopped_cold_launcher(completion, session.run_id)
+    session.mark_native_work_writer_uncertain(False)
+
+
 def declare_runtime_files(session, directory: Path, *, bootstrap: Path) -> None:
     # Only the canonical launcher's two explicit storage trees and documented
     # diagnostic filenames are admitted. Other unexpected files fail owner audit.
diff --git a/src/msplatform/adapters/comsol/oa_axis_sampling.py b/src/msplatform/adapters/comsol/oa_axis_sampling.py
index 405bbeb..20365ef 100644
--- a/src/msplatform/adapters/comsol/oa_axis_sampling.py
+++ b/src/msplatform/adapters/comsol/oa_axis_sampling.py
@@ -1,8 +1,9 @@
 """Read OA axis samples from one manifest-bound historical COMSOL solution."""
+from contextlib import nullcontext
 import json
 from pathlib import Path
 
-from msplatform.adapters.comsol.native_execution import declare_runtime_files, freeze_native_sources, matlab_text, require_launcher_completion
+from msplatform.adapters.comsol.native_execution import declare_runtime_files, freeze_native_sources, matlab_text, observe_private_comsol_writer, require_launcher_completion
 from msplatform.io.manifest_records import file_record, validate_file_record, verify_record
 from msplatform.io.file_identity import guarded_file_identity
 
@@ -15,14 +16,16 @@ VECTOR_OPERATION = 'oa_comsol_vector_sample'
 VECTOR_RESOURCE = 'export_accelerator_vector_field_samples.m'
 
 def _execute_sampler(session, *, model, geometry, flight_manifest, formal_manifest, diagnostic_manifest,
-                     limits, operation, resource, stem, output_setting, extra_settings=None, extra_records=()):
+                     limits, operation, resource, stem, output_setting, extra_settings=None, extra_records=(),
+                     private_output=None):
     launcher, frozen = freeze_native_sources(session, ('comsolstartup.m', resource))
     script = launcher.parent.parent / 'matlab' / resource
     for name, record in (('source_model', model), ('source_geometry', geometry),
                          ('source_flight_manifest', flight_manifest), ('source_formal_manifest', formal_manifest),
                          ('source_diagnostic_manifest', diagnostic_manifest)):
         session.add_input(name, dict(record, retention_role='solver_native_binary' if name == 'source_model' else 'required_evidence'))
-    output = session.declare_file(session.result_dir/(stem+'.native.csv'), 'lightweight_optional')
+    output = (session.declare_file(session.result_dir/(stem+'.native.csv'), 'lightweight_optional')
+              if private_output is None else private_output)
     task = session.declare_file(session.input_dir/(stem+'.m'), 'required_evidence')
     bootstrap = session.declare_file(session.log_dir/(stem+'.bootstrap.log'), 'required_evidence')
     completion = session.declare_file(session.log_dir/(stem+'.launcher.json'), 'required_evidence')
@@ -38,8 +41,10 @@ def _execute_sampler(session, *, model, geometry, flight_manifest, formal_manife
         '-RunDir',str(runtime),'-CompletionPath',str(completion)]
     records=[*frozen,dict(model,retention_role='solver_native_binary'),geometry,*extra_records,file_record(task,'required_evidence')]
     try:
-        session.run_process(operation,executable=session.context.powershell_executable,arguments=args,
-            role='COMSOL',stage='solver',limits=limits,immutable_input_records=records)
+        witness = observe_private_comsol_writer(session, completion) if private_output is not None else nullcontext()
+        with witness:
+            session.run_process(operation,executable=session.context.powershell_executable,arguments=args,
+                role='COMSOL',stage='solver',limits=limits,immutable_input_records=records)
     finally:
         declare_runtime_files(session,runtime,bootstrap=bootstrap)
     for record in records: verify_record('OA saved sampling immutable input',record)
@@ -61,7 +66,7 @@ def execute_saved_axis_sampling(session, *, model, geometry, flight_manifest, fo
 
 
 def execute_saved_vector_sampling(session, *, model, geometry, flight_manifest, formal_manifest, diagnostic_manifest,
-                                  sample_record, limits):
+                                  sample_record, limits, output):
     """Sample every explicitly protected SIMION-selected coordinate on saved dset1."""
     sample = validate_file_record(sample_record, 'SIMION-selected sample CSV')
     path = Path(sample['path'])
@@ -72,6 +77,6 @@ def execute_saved_vector_sampling(session, *, model, geometry, flight_manifest,
             formal_manifest=formal_manifest,diagnostic_manifest=diagnostic_manifest,limits=limits,
             operation=VECTOR_OPERATION,resource=VECTOR_RESOURCE,stem='comsol_vector',
             output_setting='OATOF_COMSOL_VECTOR_FIELD_CSV',
-            extra_settings={'OATOF_ACCELERATOR_SAMPLE_CSV':str(path)},extra_records=(sample,))
+            extra_settings={'OATOF_ACCELERATOR_SAMPLE_CSV':str(path)},extra_records=(sample,),private_output=output)
         result['source_simion_samples']=sample
         return result
diff --git a/src/msplatform/adapters/simion/oa_axis_sampling.py b/src/msplatform/adapters/simion/oa_axis_sampling.py
index ad53978..72ecaa5 100644
--- a/src/msplatform/adapters/simion/oa_axis_sampling.py
+++ b/src/msplatform/adapters/simion/oa_axis_sampling.py
@@ -130,7 +130,7 @@ def execute_historical_axis_sampling(session, *, manifest_record, admitted_manif
 
 
 def execute_historical_vector_sampling(session, *, manifest_record, admitted_manifest, source_paths, native_path_record,
-                                       simion_executable, limits, trajectory_csv):
+                                       simion_executable, limits, trajectory_csv, output):
     """Sample exact admitted trajectory points using the current vector exporter.
 
     Caller owns Store and VECTOR_OPERATIONS/VECTOR_DEPENDENCIES. The exporter
@@ -143,7 +143,7 @@ def execute_historical_vector_sampling(session, *, manifest_record, admitted_man
                 admitted_manifest=admitted_manifest, source_paths=source_paths, native_path_record=native_path_record,simion_executable=simion_executable,
                 limits=limits,operations=VECTOR_OPERATIONS,runtime_name='oa_vector_runtime',
                 sampler_name='export_accelerator_vector_field_samples.lua') as workbench:
-            csv=session.declare_file(session.result_dir/'simion_vector.native.csv','required_evidence')
+            csv=output
             report=session.declare_file(session.log_dir/'simion_vector_sampling.log','required_evidence')
             environment=dict(OATOF_FORMAL_IOB_PATH=str(workbench['output']),
                 OATOF_ACCELERATOR_SAMPLE_CSV=str(trajectory_csv),OATOF_SIMION_VECTOR_FIELD_CSV=str(csv),
diff --git a/src/msplatform/applications/oa_historical_detector.py b/src/msplatform/applications/oa_historical_detector.py
index d044237..d93f667 100644
--- a/src/msplatform/applications/oa_historical_detector.py
+++ b/src/msplatform/applications/oa_historical_detector.py
@@ -173,7 +173,7 @@ def publish_failed_extracted_comsol_report(manifest_record, *, events_record, re
                                            reserve_bytes: int, export_detected_observations: bool = False):
     """Retain the failed cold export's real status while publishing available observations."""
     from msplatform.execution.native_source_guard import guard_stopped_store_evidence
-    from msplatform.adapters.comsol.historical_detector_extraction import validate_stopped_cold_launcher
+    from msplatform.adapters.comsol.native_execution import validate_stopped_cold_launcher
     _budget(reserve_bytes)
     with guard_stopped_store_evidence(store, manifest_record) as (manifest, hold):
         records, extra_inputs, provenance = read_failed_extracted_detector_records(manifest, hold,
diff --git a/src/msplatform/applications/oa_saved_trajectory.py b/src/msplatform/applications/oa_saved_trajectory.py
index 0981712..211dcda 100644
--- a/src/msplatform/applications/oa_saved_trajectory.py
+++ b/src/msplatform/applications/oa_saved_trajectory.py
@@ -6,7 +6,9 @@ from contextlib import ExitStack
 from pathlib import Path
 from uuid import uuid4
 
-from msplatform.adapters.comsol.native_execution import declare_runtime_files, freeze_native_sources, matlab_text, require_launcher_completion
+from msplatform.adapters.comsol.native_execution import (
+    declare_runtime_files, freeze_native_sources, matlab_text, observe_private_comsol_writer, require_launcher_completion,
+)
 from msplatform.execution.completion import no_particle_batch_completion_api
 from msplatform.execution.native_source_guard import guard_historical_run, guard_formal_v1
 from msplatform.execution.owner import run_managed_stage, standalone_native_store
@@ -57,7 +59,7 @@ def _action(session, *, request, model, limits):
     session.add_input('source_model', model_record)
     session.add_input('source_manifest', dict(request.flight_manifest, retention_role='required_evidence'))
     session.add_input('formal_manifest', dict(request.formal_manifest, retention_role='required_evidence'))
-    raw = session.declare_file(session.result_dir/'saved_trajectory.native.csv', 'lightweight_optional')
+    raw = session.native_work_directory() / 'saved_trajectory.native.csv'
     table = session.declare_file(session.result_dir/'saved_trajectory.parquet', 'required_evidence')
     task = session.declare_file(session.input_dir/'saved_trajectory.m', 'required_evidence')
     bootstrap = session.declare_file(session.log_dir/'saved_trajectory.bootstrap.log', 'required_evidence')
@@ -76,8 +78,9 @@ def _action(session, *, request, model, limits):
             '-RunDir',str(runtime),'-CompletionPath',str(completion)]
     guards = [*frozen, model_record, file_record(task,'required_evidence')]
     try:
-        session.run_process('saved_trajectory', executable=session.context.powershell_executable, arguments=args,
-            role='COMSOL',stage='solver',limits=limits,immutable_input_records=guards)
+        with observe_private_comsol_writer(session, completion):
+            session.run_process('saved_trajectory', executable=session.context.powershell_executable, arguments=args,
+                role='COMSOL',stage='solver',limits=limits,immutable_input_records=guards)
     finally:
         declare_runtime_files(session,runtime,bootstrap=bootstrap)
     for record in guards: verify_record('saved trajectory source',record)
@@ -86,7 +89,6 @@ def _action(session, *, request, model, limits):
         raise ValueError('saved trajectory native extraction did not complete')
     write_saved_trajectory(raw, table, particle_ids=request.particle_ids)
     table_record = file_record(session.canonical_path(table), 'required_evidence')
-    raw.unlink()
     product = {'schema_version':1,'kind':'oa_saved_particle_trajectory','status':'complete',
         'metadata':{'dataset':request.dataset,'particle_ids':list(request.particle_ids),'source_model':model,
                     'source_manifest':dict(request.flight_manifest),'formal_manifest':dict(request.formal_manifest),'native_particle_solve_count':0,
diff --git a/src/msplatform/applications/oa_saved_vector_field.py b/src/msplatform/applications/oa_saved_vector_field.py
index cb211c7..b0af72b 100644
--- a/src/msplatform/applications/oa_saved_vector_field.py
+++ b/src/msplatform/applications/oa_saved_vector_field.py
@@ -85,32 +85,40 @@ def _observe(session, *, sources, trajectory, model, geometry, coordinates, simi
     from msplatform.adapters.simion.oa_axis_sampling import execute_historical_vector_sampling
 
     session.add_input('source_saved_trajectory', dict(trajectory, retention_role='required_evidence'))
-    wire = session.declare_file(session.input_dir / 'trajectory.native.csv', 'required_evidence')
+    work = session.native_work_directory()
+    wire = work / 'trajectory.native.csv'
     coordinates.to_csv(wire, index=False, float_format='%.17g', lineterminator='\n')
     simion_native = execute_historical_vector_sampling(session, **simion_sources, simion_executable=simion, limits=limits,
-        trajectory_csv=wire)
-    simion_record = file_record(simion_native['csv'], 'lightweight_optional')
-    selection = session.declare_file(session.input_dir / 'accelerator_points.native.csv', 'required_evidence')
-    _write_comsol_points(simion_native['csv'], selection)
-    comsol_native = execute_saved_vector_sampling(session, **sources, model=model, geometry=geometry, sample_record=file_record(selection, 'required_evidence'), limits=limits)
-    transfers = {'SIMION': simion_record, 'COMSOL': file_record(comsol_native['csv'], 'lightweight_optional')}
-    comsol_table, simion_table = (pd.read_csv(transfers[n]['path'], float_precision='round_trip') for n in ('COMSOL', 'SIMION'))
+        trajectory_csv=wire, output=work / 'simion_vector.native.csv')
+    selection = work / 'accelerator_points.native.csv'
+    num_points = _write_comsol_points(simion_native['csv'], selection)
+    sample_record = file_record(selection, 'required_evidence')
+    comsol_native = execute_saved_vector_sampling(session, **sources, model=model, geometry=geometry,
+        sample_record=sample_record, limits=limits, output=work / 'comsol_vector.native.csv')
+    comsol_table, simion_table = (pd.read_csv(native['csv'], float_precision='round_trip')
+                                 for native in (comsol_native, simion_native))
+    # Transfer fingerprints preserve what crossed each adapter without making
+    # a discarded private transport file a published input or output record.
+    transfers = dict(
+        simion_trajectory=_wire_fingerprint(simion_native['trajectory_source'], COORDINATE_COLUMNS, len(coordinates)),
+        comsol_points=_wire_fingerprint(sample_record, COORDINATE_COLUMNS, num_points),
+        simion_vector=_wire_fingerprint(file_record(simion_native['csv']), simion_table.columns, len(simion_table)),
+        comsol_vector=_wire_fingerprint(file_record(comsol_native['csv']), comsol_table.columns, len(comsol_table)))
+    source_records = {'SIMION': simion_sources['manifest_record'], 'COMSOL': comsol_native['model']}
     frame, metrics = compare_vector_field_samples(comsol_table, simion_table)
     if metrics['sample_contract'] != 'trajectory':
         raise ValueError('saved OA vector observations require the trajectory sample contract')
     data = session.declare_file(session.result_dir / FILENAME, 'required_evidence')
     report = session.declare_file(session.result_dir / 'accelerator_vector_field_metrics.json', 'required_evidence')
     plot = session.declare_file(session.result_dir / 'accelerator_vector_field_comparison.png', 'lightweight_optional')
-    comparison = write_vector_field_comparison(session.result_dir, frame, sample_contract='trajectory', source_records=transfers)
+    comparison = write_vector_field_comparison(session.result_dir, frame, sample_contract='trajectory', source_records=source_records)
     metrics['comparison_product'] = comparison
     write_json_atomic(report, metrics, allow_nan=False)
     plot_vector_field_comparison(frame, metrics, plot)
-    for path in (simion_native['csv'], comsol_native['csv']):
-        path.unlink()
     product = {'schema_version': 1, 'kind': comparison['kind'], 'status': 'complete',
                'metadata': {'source_trajectory': trajectory, 'comsol_source_geometry': geometry,
                             'simion_source_geometry': simion_native['geometry'], 'simion_fields': simion_native['source_fields'],
-                            'model': comsol_native['model'], 'sample_points': comsol_native['source_simion_samples'],
+                            'model': comsol_native['model'], 'private_transfer_fingerprints': transfers,
                             'native_field_solve_count': 0, 'native_particle_solve_count': 0, 'parent_model_saved': False},
                'data': {name: file_record(session.canonical_path(path), 'required_evidence')
                         for name, path in (('samples', data), ('metrics', report))}}
@@ -119,6 +127,11 @@ def _observe(session, *, sources, trajectory, model, geometry, coordinates, simi
             'retention_preserve_paths': [], 'manifest_extra_fields': {'products': {'vector_field': product}}}
 
 
+def _wire_fingerprint(record, columns, rows):
+    return {'format': 'native_csv', 'columns': list(columns), 'rows': rows,
+            'bytes': record['bytes'], 'sha256': record['sha256']}
+
+
 def _write_comsol_points(simion_csv, selection):
     """Send the same textual coordinates without copying SIMION observations into the input wire."""
     with simion_csv.open(encoding='utf-8-sig', newline='') as source, selection.open('x', encoding='utf-8', newline='') as output:
@@ -127,4 +140,8 @@ def _write_comsol_points(simion_csv, selection):
             raise ValueError('SIMION selected points lack native trajectory keys')
         writer = csv.DictWriter(output, fieldnames=COORDINATE_COLUMNS, extrasaction='ignore', lineterminator='\n')
         writer.writeheader()
-        writer.writerows(rows)
+        count = 0
+        for row in rows:
+            writer.writerow(row)
+            count += 1
+        return count
diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_axis_sampling.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_axis_sampling.py
index 674d900..f8d14e2 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_axis_sampling.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_axis_sampling.py
@@ -117,7 +117,7 @@ class OaAxisSamplingTests(unittest.TestCase):
                 session=Session()
                 with mock.patch.object(subject,'structural_seed_path',return_value=resources/'seed'),mock.patch.object(subject,'native_resource_path',side_effect=lambda n:resources/n):
                     arguments=dict(manifest_record={'path':'x'},admitted_manifest={'assets':assets},source_paths=sources,native_path_record=subject.file_record(resources/'native_run_path.lua','required_evidence'),
-                                   simion_executable=resources/'seed',limits={},trajectory_csv=trajectory)
+                                   simion_executable=resources/'seed',limits={},trajectory_csv=trajectory,output=root/'vector.native.csv')
                     if fail:
                         with self.assertRaisesRegex(RuntimeError,'controlled vector worker failure'):
                             subject.execute_historical_vector_sampling(session,**arguments)
diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_comsol_axis_sampling.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_comsol_axis_sampling.py
index f83c7e1..93bc919 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_comsol_axis_sampling.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_comsol_axis_sampling.py
@@ -76,10 +76,10 @@ class SavedAxisAdmissionTests(unittest.TestCase):
             with mock.patch.object(subject,'_execute_sampler') as execute:
                 bad=dict(record,sha256='0'*64)
                 with self.assertRaises((ValueError,AssertionError,OSError)):
-                    subject.execute_saved_vector_sampling(session,model={'path':'model'},geometry={'path':'geometry'},flight_manifest={},formal_manifest={},diagnostic_manifest={},sample_record=bad,limits={})
+                    subject.execute_saved_vector_sampling(session,model={'path':'model'},geometry={'path':'geometry'},flight_manifest={},formal_manifest={},diagnostic_manifest={},sample_record=bad,limits={},output=path.with_name('raw.csv'))
                 execute.assert_not_called()
                 execute.return_value={'csv':'result'}
-                value=subject.execute_saved_vector_sampling(session,model={'path':'model'},geometry={'path':'geometry'},flight_manifest={},formal_manifest={},diagnostic_manifest={},sample_record=record,limits={})
+                value=subject.execute_saved_vector_sampling(session,model={'path':'model'},geometry={'path':'geometry'},flight_manifest={},formal_manifest={},diagnostic_manifest={},sample_record=record,limits={},output=path.with_name('raw.csv'))
                 self.assertEqual(value['source_simion_samples'],record)
                 args=execute.call_args.kwargs
                 self.assertEqual(args['operation'],subject.VECTOR_OPERATION)
diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_saved_trajectory.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_saved_trajectory.py
index 353c21a..faf9bf4 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_saved_trajectory.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_saved_trajectory.py
@@ -6,6 +6,7 @@ import sys
 import tempfile
 import unittest
 from pathlib import Path
+from types import SimpleNamespace
 from unittest.mock import patch
 
 import pandas as pd
@@ -21,8 +22,8 @@ from msplatform.storage import ArtifactStore
 
 class SavedTrajectoryTests(unittest.TestCase):
     def test_explicit_dataset_and_ids(self):
-        record = {'path':str(Path('C:/test/run_manifest.json')), 'bytes':1, 'sha256':'a'*64, 'exists':True}
-        formal = {'path':str(Path('C:/test/asset_manifest.json')), 'bytes':1, 'sha256':'b'*64, 'exists':True}
+        record = {'path':str(Path('run_manifest.json').absolute()), 'bytes':1, 'sha256':'a'*64, 'exists':True}
+        formal = {'path':str(Path('asset_manifest.json').absolute()), 'bytes':1, 'sha256':'b'*64, 'exists':True}
         request = OaSavedTrajectoryRequest(record,(18,52,97),formal)
         self.assertEqual(request.dataset,'pdset1')
         for ids, dataset in [((18,18),'pdset1'),((True,),'pdset1'),((18,),'wrong')]:
@@ -42,6 +43,79 @@ class SavedTrajectoryTests(unittest.TestCase):
             changed=root/'changed.csv'; changed.write_text('particle_id,time_us,x_mm,y_mm,z_mm\n18,0,nan,0,0\n',encoding='utf8')
             with self.assertRaises(ValueError): write_saved_trajectory(changed,root/'bad.parquet',particle_ids=(18,))
 
+    def test_native_wire_is_private_and_nested_unknown_exit_cannot_finalize(self):
+        for state in ('success', 'stopped_failure', 'unknown_writer', 'outer_success_invalid_receipt'):
+            with self.subTest(state=state), tempfile.TemporaryDirectory() as temporary:
+                root = Path(temporary)
+                store = ArtifactStore(root / 'store', high_water_bytes=10_000_000,
+                                      low_water_bytes=8_000_000, safety_bytes=0)
+                scratch = store.new_work()
+                run = root / 'run'
+                run.mkdir()
+                model = root / 'model.mph'
+                model.write_bytes(b'INERT MODEL')
+                launcher = root / 'launcher.ps1'
+                source = dict(file_record(model))
+                declared = []
+                writer_uncertain = []
+
+                def declare(path, role):
+                    declared.append(path)
+                    self.assertNotEqual(path.suffix, '.csv')
+                    path.parent.mkdir(parents=True, exist_ok=True)
+                    return path
+
+                def transport(_operation, *, arguments, **options):
+                    self.assertEqual(writer_uncertain, [True])
+                    task = Path(arguments[arguments.index('-TaskScript') + 1])
+                    wire = scratch / 'saved_trajectory.native.csv'
+                    self.assertIn(f"setenv('OATOF_COMSOL_TRAJECTORY_CSV','{wire}');", task.read_text())
+                    wire.write_text('particle_id,time_us,x_mm,y_mm,z_mm\n18,0,1.25,2.5,3.75\n'
+                                    '18,1,1.5,2.5,3.75\n', encoding='utf-8')
+                    if state != 'unknown_writer':
+                        logs = run / 'logs'
+                        (logs / 'saved_trajectory.bootstrap.log').write_text('STATUS=PASS\n')
+                        (logs / 'saved_trajectory.launcher.json').write_text(json.dumps(dict(schema_version=1,
+                            role='comsol_launcher_completion', run_id='fixture',
+                            operations=[{'operation_id': 'comsol_attempt_1', 'observation': dict(exit_confirmed=True,
+                                returncode=1 if state == 'stopped_failure' else 0,
+                                process_id=0 if state == 'outer_success_invalid_receipt' else 111,
+                                process_started_at_utc_ticks=222)}],
+                            host_release=dict(inherited=True, result=None, error=None, token='owner-token'))))
+                    if state in ('stopped_failure', 'unknown_writer'):
+                        raise RuntimeError('inert outer process failure')
+
+                ctx = SimpleNamespace(workspace=root, python_executable=Path(sys.executable),
+                    powershell_executable=Path(sys.executable), host_state_path=root / 'host.sqlite3',
+                    policy_path=root / 'policy.json', tools={'comsol_launcher': Path(sys.executable),
+                    'matlab_root': Path(sys.executable).parent})
+                session = SimpleNamespace(run_id='fixture', run_dir=run, result_dir=run / 'results',
+                    input_dir=run / 'inputs', log_dir=run / 'logs', context=ctx,
+                    declare_file=declare, add_input=lambda name, rec: None, native_work_directory=lambda: scratch,
+                    mark_native_work_writer_uncertain=writer_uncertain.append, run_process=transport,
+                    canonical_path=lambda path: path)
+                request = OaSavedTrajectoryRequest(dict(source, path=str(root / 'run_manifest.json')),
+                                                   (18,), dict(source, path=str(root / 'asset_manifest.json')))
+                with patch.object(application, 'freeze_native_sources', return_value=(launcher, [])):
+                    if state == 'success':
+                        result = application._action(session, request=request, model=source, limits={})
+                        self.assertEqual(result['summary']['solve_calls'], 0)
+                        table, = map(Path, result['required_output_paths'])
+                        shutil.rmtree(scratch)
+                        self.assertEqual(pq.read_table(table)['x_mm'].to_pylist(), [1.25, 1.5])
+                    elif state == 'outer_success_invalid_receipt':
+                        with self.assertRaisesRegex(ValueError, 'actual process'):
+                            application._action(session, request=request, model=source, limits={})
+                    else:
+                        with self.assertRaisesRegex(RuntimeError, 'inert outer process failure') as error:
+                            application._action(session, request=request, model=source, limits={})
+                        self.assertEqual(bool(getattr(error.exception, '__notes__', ())), state == 'unknown_writer')
+                    if state != 'success':
+                        self.assertFalse((session.result_dir / 'saved_trajectory.parquet').exists())
+                unconfirmed = state in ('unknown_writer', 'outer_success_invalid_receipt')
+                self.assertEqual(writer_uncertain, [True] if unconfirmed else [True, False])
+                self.assertEqual(list(run.rglob('*.csv')), [])
+
     @unittest.skipUnless(os.name == 'nt' and shutil.which('pwsh'), 'Windows managed source guard required')
     def test_explicit_cold_source_publishes_once_and_rejects_mismatched_model(self):
         with tempfile.TemporaryDirectory(prefix='oa-trajectory-') as temporary:
@@ -85,21 +159,26 @@ class SavedTrajectoryTests(unittest.TestCase):
             run_process = RunSession.run_process
             child = '''import json, sys
 from pathlib import Path
-run, run_id = Path(sys.argv[1]), sys.argv[2]
-(run/'results/saved_trajectory.native.csv').write_text(
+run, run_id, wire = Path(sys.argv[1]), sys.argv[2], Path(sys.argv[3])
+wire.write_text(
     'particle_id,time_us,x_mm,y_mm,z_mm\\n18,0,1.25,2.5,3.75\\n18,1,1.5,2.5,3.75\\n', encoding='utf-8')
 (run/'logs/saved_trajectory.bootstrap.log').write_text('STATUS=PASS\\n', encoding='utf-8')
 (run/'logs/saved_trajectory.launcher.json').write_text(json.dumps(dict(schema_version=1,
-    role='comsol_launcher_completion',run_id=run_id,operations=[{'observation':dict(exit_confirmed=True,
-    returncode=0,process_id=111,process_started_at_utc_ticks=222)}],host_release={'inherited':True})),encoding='utf-8')
+    role='comsol_launcher_completion',run_id=run_id,operations=[{'operation_id':'comsol_attempt_1','observation':dict(exit_confirmed=True,
+    returncode=0,process_id=111,process_started_at_utc_ticks=222)}],host_release=dict(inherited=True,result=None,error=None,token='owner-token'))),encoding='utf-8')
 '''
             calls = []
 
             def transport(session, operation, **options):
                 calls.append(operation)
                 self.assertEqual((options['role'], options['stage']), ('COMSOL', 'solver'))
+                private = session.native_work_directory()
+                self.assertFalse(private.is_relative_to(session.artifact_run_dir))
+                wire = private / 'saved_trajectory.native.csv'
+                task = Path(options['arguments'][options['arguments'].index('-TaskScript') + 1])
+                self.assertIn(str(wire), task.read_text())
                 return run_process(session, operation, executable=Path(sys.executable),
-                    arguments=['-c', child, str(session.run_dir), session.run_id], role='GATE',
+                    arguments=['-c', child, str(session.run_dir), session.run_id, str(wire)], role='GATE',
                     stage='saved_trajectory_fixture', limits=options['limits'],
                     immutable_input_records=options['immutable_input_records'])
 
diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_saved_vector_field.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_saved_vector_field.py
index c758101..bbeeda0 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_saved_vector_field.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_oa_saved_vector_field.py
@@ -57,6 +57,7 @@ class SavedVectorFieldTests(unittest.TestCase):
         from msplatform.applications import oa_saved_vector_field as app
         from msplatform.execution.terminal_publication import publish_terminal_state
         from msplatform.results.oa_saved_trajectory import KIND, read_saved_trajectory, write_saved_trajectory
+        from msplatform.results.vector_field_comparison import read_vector_field_comparison
 
         with tempfile.TemporaryDirectory() as directory:
             root = Path(directory)
@@ -97,6 +98,7 @@ class SavedVectorFieldTests(unittest.TestCase):
                 return real_is_file(path)
             policy = {'limits': {'transient_run_directory_bytes': 1}, 'artifact_retention': {}}
             coordinates_seen = []
+            states = {'failure': None}
 
             def fake_fields(source, target, xyz):
                 with source.open(newline='', encoding='utf-8') as stream:
@@ -111,15 +113,45 @@ class SavedVectorFieldTests(unittest.TestCase):
                 self.assertEqual(operation, VECTOR_OPERATION)
                 self.assertEqual(selected('-ComsolLauncherPath'), launcher)
                 self.assertEqual(selected('-MatlabRootPath'), root)
-                points = session.input_dir/'accelerator_points.native.csv'
+                points = session.native_work_directory()/'accelerator_points.native.csv'
+                output = session.native_work_directory()/'comsol_vector.native.csv'
                 script = selected('-TaskScript').read_text(encoding='utf-8')
                 self.assertIn(str(points), script); self.assertIn(str(model), script)
-                coordinates_seen.append(fake_fields(points, session.result_dir/'comsol_vector.native.csv', (1., 2., 3.)))
+                self.assertIn(str(output), script)
+                coordinates_seen.append(fake_fields(points, output, (1., 2., 3.)))
+
+            test = self
 
             class BothInertSession(InertComsolSamplerSession):
+                def native_work_directory(self):
+                    if not hasattr(self, 'scratch'):
+                        self.scratch = store.new_work()
+                    return self.scratch
+
+                def mark_native_work_writer_uncertain(self, value):
+                    self.transitions.append(value)
+
+                def declare_file(self, path, role):
+                    test.assertNotEqual(path.suffix, '.csv', str(path))
+                    return super().declare_file(path, role)
+
                 def run_process(self, operation, **options):
                     if operation == VECTOR_OPERATION:
-                        return super().run_process(operation, **options)
+                        super().run_process(operation, **options)
+                        flags = options['arguments']
+                        completion = Path(flags[flags.index('-CompletionPath') + 1])
+                        record = json.loads(completion.read_text())
+                        record['operations'][0]['operation_id'] = 'launcher-attempt-1'
+                        record['host_release'].update(token='fixture', result=None, error=None)
+                        if states['failure'] == 'unknown':
+                            completion.unlink()
+                            raise RuntimeError('controlled native failure')
+                        if states['failure'] == 'stopped':
+                            record['operations'][0]['observation']['returncode'] = 1
+                        completion.write_text(json.dumps(record))
+                        if states['failure'] == 'stopped':
+                            raise RuntimeError('controlled native failure')
+                        return
                     self.operations.append({'operation_id': operation})
                     number = VECTOR_OPERATIONS.index(operation) + 1
                     if number == 1:
@@ -132,20 +164,51 @@ class SavedVectorFieldTests(unittest.TestCase):
                     else:
                         env = options['environment']
                         coordinates_seen.append(fake_fields(Path(env['OATOF_ACCELERATOR_SAMPLE_CSV']),
-                            self.result_dir/'simion_vector.native.csv', (2., 2., 3.)))
+                            Path(env['OATOF_SIMION_VECTOR_FIELD_CSV']), (2., 2., 3.)))
+                        test.assertEqual(Path(env['OATOF_SIMION_VECTOR_FIELD_CSV']).parent, self.native_work_directory())
                         (self.log_dir/'simion_vector_sampling.log').write_text('STATUS=PASS\n', encoding='utf-8')
 
             def stage(context, **opts):
                 for key in ('workspace', 'python_executable', 'powershell_executable', 'host_state_path', 'policy_path'):
                     setattr(context, key, root/key)
-                session = BothInertSession(root/'inert-vector', context, expected=(*VECTOR_OPERATIONS, VECTOR_OPERATION), writer=inert_comsol)
+                session = BothInertSession(root/('inert-vector-' + str(states['failure'])), context,
+                    expected=(*VECTOR_OPERATIONS, VECTOR_OPERATION), writer=inert_comsol)
+                session.transitions = []
+                coordinates_seen.clear()
+                if states['failure'] is not None:
+                    try:
+                        return opts['action'](session)
+                    finally:
+                        self.assertEqual(session.transitions, [True] if states['failure'] == 'unknown' else [True, False])
+                        self.assertTrue((session.scratch/'comsol_vector.native.csv').is_file())
+                        self.assertFalse(any(session.run_dir.rglob('*.csv')))
+                        self.assertFalse(any(session.result_dir.glob('*.parquet')))
+                        # The inert fixture owns no external writer.
+                        store.discard_work(session.scratch)
                 observed = opts['action'](session)
+                self.assertEqual(session.transitions, [True, False])
                 self.assertEqual([r['operation_id'] for r in session.operations], [*VECTOR_OPERATIONS, VECTOR_OPERATION])
                 self.assertEqual(coordinates_seen[0], coordinates_seen[1])
                 self.assertEqual(observed['summary']['rows'], 2)
                 self.assertEqual(observed['summary']['solve_calls'], 0)
                 metrics = json.loads((session.result_dir/'accelerator_vector_field_metrics.json').read_text(encoding='utf-8'))
                 self.assertEqual(metrics['aggregate']['Ex']['difference_mean_V_per_m'], 1.)
+                evidence = observed['manifest_extra_fields']['products']['vector_field']['metadata']['private_transfer_fingerprints']
+                for key, filename in {'simion_trajectory': 'trajectory.native.csv', 'simion_vector': 'simion_vector.native.csv',
+                                      'comsol_points': 'accelerator_points.native.csv', 'comsol_vector': 'comsol_vector.native.csv'}.items():
+                    record = file_record(session.scratch/filename)
+                    self.assertEqual(set(evidence[key]), {'format', 'columns', 'rows', 'bytes', 'sha256'})
+                    self.assertEqual(evidence[key]['rows'], 2)
+                    self.assertEqual(evidence[key]['sha256'], record['sha256'])
+                    self.assertEqual(evidence[key]['bytes'], record['bytes'])
+                store.discard_work(session.scratch)
+                self.assertFalse(any(session.run_dir.rglob('*.csv')))
+                table = read_vector_field_comparison(session.result_dir, metrics['comparison_product'])
+                self.assertEqual(table['particle_id'].to_pylist(), [18, 18])
+                self.assertEqual(table['x_mm'].to_pylist(), [-2.4331225666992, 2.0])
+                sources = json.loads(table.schema.metadata[b'msplatform'])['source_records']
+                self.assertEqual(sources['SIMION']['path'], formal['path'])
+                self.assertEqual(sources['COMSOL']['path'], str(model))
                 return {'status': observed['status'], 'manifest': trajectory}
 
             with patch.object(Path, 'is_file', audit_file), \
@@ -169,6 +232,10 @@ class SavedVectorFieldTests(unittest.TestCase):
                 self.assertEqual(selected['coordinates']['particle_id'].tolist(), [18, 18])
                 self.assertEqual(selected['coordinates']['x_mm'].tolist(), [-2.4331225666992, 2.0])
                 self.assertEqual(selected['model']['sha256'], metadata['source_model']['sha256'])
+                for status in ('stopped', 'unknown'):
+                    states['failure'] = status
+                    with self.subTest(status=status), self.assertRaisesRegex(RuntimeError, 'controlled native failure'):
+                        calculate(request, context=SimpleNamespace(tools=present), artifact_store=store)
             self.assertEqual(originals, {path: path.read_bytes() for path in protected})
 
     def test_saved_trajectory_cannot_change_model_bytes_or_flight_identity(self):
diff --git a/tests/contracts/test_historical_comsol_cold_action.py b/tests/contracts/test_historical_comsol_cold_action.py
index 35bc6ea..93d502d 100644
--- a/tests/contracts/test_historical_comsol_cold_action.py
+++ b/tests/contracts/test_historical_comsol_cold_action.py
@@ -7,8 +7,9 @@ from types import SimpleNamespace
 import unittest
 from unittest.mock import patch
 
+from msplatform.adapters.comsol.native_execution import validate_stopped_cold_launcher
 from msplatform.adapters.comsol.historical_detector_extraction import (
-    _extract_action, validate_historical_save_completion, extract_historical_detector, validate_stopped_cold_launcher,
+    _extract_action, validate_historical_save_completion, extract_historical_detector,
 )
 from msplatform.io.manifest_records import file_record
 from msplatform.results.historical_comsol_request import validate_detector_cohort
```
