# D InstallCore TOF freeze timing owner

Official 3d1c17f3657eaced5b3f7f07d58dbe59faba81f0. Exact tests/contracts/test_installed_scientific_core.py preimage 1efb55e799b5d322e9589ea1b661cefa056286df → 4acd8a3503dbe3d24e0971f471f82c1384409415. Raw patch SHA-256 0bd5a39f3f8b22d273c2d123d9d2f1821381923c793f9694926989c875059d28. This is a carrier; do not merge. Only swap the test timing instrumentation target, preserve all adjacent closure changes.

Windows Changed 47526721707 reached TOF after MR L0, scalar adapter, MR prism/stripe/operating PA and TOF kernels. Its TOF worker fixture still tried to patch execution.inputs.freeze_file, but both actual public TOF copying and the package freezer use io.manifest_records.freeze_file. Before actual off-repository -I test reproduces exact AttributeError; after reached actual application Store route with preserved validations. Full Windows context not run here. Separate actual package and file freezing exercise observed both real calls via the updated instrumentation with exact output bytes. No production/source-lock/scientific behavior changed. Verify narrow actual Windows wheel test only without full Repository or vendor, after protected hot file WIP comparison.

```diff
diff --git a/tests/contracts/test_installed_scientific_core.py b/tests/contracts/test_installed_scientific_core.py
--- a/tests/contracts/test_installed_scientific_core.py
+++ b/tests/contracts/test_installed_scientific_core.py
@@ -7095,9 +7095,10 @@
                 except BaseException: pass
         return invoke
     import msplatform.execution.inputs as _timing_inputs
     import msplatform.execution.run_session as _timing_session
     _timing_inputs.enumerate_python_sources=timed('enumerate_python_sources', _timing_inputs.enumerate_python_sources)
-    _timing_inputs.freeze_file=counted('freeze_file', _timing_inputs.freeze_file)
+    import msplatform.io.manifest_records as _timing_records
+    _timing_records.freeze_file=counted('freeze_file', _timing_records.freeze_file)
     _timing_inputs.verify_record=counted('inputs.verify_record', _timing_inputs.verify_record)
     _timing_inputs.freeze_python_package=timed('freeze_python_package', _timing_inputs.freeze_python_package)
     _timing_session.verify_record=counted('session.verify_record', _timing_session.verify_record)
```
