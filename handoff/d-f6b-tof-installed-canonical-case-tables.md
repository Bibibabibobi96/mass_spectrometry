# D TOF installed probe for canonical case tables

Verified exact preimage against `f6b09e1c0f0078ab78c38f8a98e028a382d1f1c8`. Public installed tests only; no production/physics/input changes. Replaces previous timing-only handoff; do not apply both or merge this carrier. Raw unified patch SHA-256 `844fba03605cfdfdb891b789b383e00418b12af70f34a0d9f9eebdf8076f0857` (3,792 bytes, one path, +25/−9). Windows earlier timing-only probe reached 772 real file freezes before obsolete default CSV observation. Candidate observes the same particle IDs and required case counts from signed reports and true typed Parquet, and rejects unexpected CSV. Current exact full Windows ordinary and sdist-installed probe, reuse and failure recovery must still run at a safe slot. No local Repository authorization.

```diff
diff --git a/tests/contracts/test_installed_scientific_core.py b/tests/contracts/test_installed_scientific_core.py
index 1efb55e799b5d322e9589ea1b661cefa056286df..488e06f42e307215cfd3ba4d006b20f0d492a460 100644
--- a/tests/contracts/test_installed_scientific_core.py
+++ b/tests/contracts/test_installed_scientific_core.py
@@ -7097,7 +7097,8 @@ def main():
     import msplatform.execution.inputs as _timing_inputs
     import msplatform.execution.run_session as _timing_session
     _timing_inputs.enumerate_python_sources=timed('enumerate_python_sources', _timing_inputs.enumerate_python_sources)
-    _timing_inputs.freeze_file=counted('freeze_file', _timing_inputs.freeze_file)
+    import msplatform.io.manifest_records as _timing_records
+    _timing_records.freeze_file=counted('freeze_file', _timing_records.freeze_file)
     _timing_inputs.verify_record=counted('inputs.verify_record', _timing_inputs.verify_record)
     _timing_inputs.freeze_python_package=timed('freeze_python_package', _timing_inputs.freeze_python_package)
     _timing_session.verify_record=counted('session.verify_record', _timing_session.verify_record)
@@ -7277,14 +7278,29 @@ def main():
                         verify_record('exported TOF table remains immutable',record)
                 assert case_rows>0
             else:
-                for path in (run/'results').glob('*.csv'):
-                    with path.open(encoding='utf-8-sig',newline='') as stream:
-                        rows=list(csv.DictReader(stream))
-                    if rows and 'particle_id' in rows[0]:
-                        ids=[int(row['particle_id']) for row in rows]
-                        assert sorted(ids)==list(range(1,101)),path.name
-                        case_rows+=1
-                assert case_rows>0
+                product_dir=run/'results'
+                source_manifest=json.loads((run/'run_manifest.json').read_bytes())
+                assert not list(product_dir.rglob('*.csv'))
+                from msplatform.results.oa_ideal_source import open_ideal_case_table
+                particle_tables=sorted(product_dir.glob('*__particles.parquet'))
+                expected_tables=(summary['completed_cases'] if name!='slope' else
+                                 sum(group['completed_replicates'] for group in summary['groups']))
+                assert len(particle_tables)==expected_tables>0,(name,particle_tables)
+                for path in particle_tables:
+                    report_path=path.with_name(path.name.removesuffix('__particles.parquet')+'.json')
+                    table_records=[row for row in source_manifest['outputs']
+                                   if pathlib.Path(row['path']).resolve()==path]
+                    report_records=[row for row in source_manifest['outputs']
+                                    if pathlib.Path(row['path']).resolve()==report_path]
+                    assert len(table_records)==len(report_records)==1,(path,report_path)
+                    with open_ideal_case_table(report_records[0],batch_size=31) as (_,batches):
+                        report=json.loads(report_path.read_bytes())
+                        table=report['particles']
+                        assert table['path']==path.name
+                        assert (table['bytes'],table['sha256'])==(table_records[0]['bytes'],table_records[0]['sha256'])
+                        ids=[row['particle_id'] for batch in batches for row in batch.to_pylist()]
+                    assert ids==list(range(1,101)),path
+                    case_rows+=1
             if name=='slope':
                 assert len(summary['groups'])==len(configs['slope']['source_slopes_m_per_s_per_mm'])
                 assert all(row['completed_replicates']==1 for row in summary['groups'])
```
