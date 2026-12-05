# D InstallCore RF response typed route verification

Formal ebe21d4a7d166f18c99a55fdad66b508fb46224d, original file blob ab97e8f61ed30d1e25cf9bf510e23dfbeef9666e, result ad31e78cff74810b2f09a2a8168f5b2e031f46c7. Exact raw patch SHA-256 d0cd9f46c834586f7a359985b244e55fd912b873086bfca7a1ff88ca83993104 (2788 bytes). This is a transport branch only; never merge. This hunk is one directed test, no production change and no RF paired-source change; preserve previous IP continuation and independently owned RF WIP.

Windows CI 47521558902 reached the first wheel's RF comparison after IP and reflectron. It stopped on the retired assertion that the CLI maps directly to its application function. Current registration points to the typed request; the replacement test now follows actual CLI parser and compute dispatch to the application boundary with all three exact manifest argument roles and context/Store/run ID. Context and final application call are inert for the extra dispatch assertion only; the original independent full application science, exact metrics, 43-row Parquet, explicit CSV export and old-module rejection remain. Verified the full RF subsection red before/green after in isolated site-packages-shaped software environment, not a built wheel or full CI. Apply/directed Windows verification before normal task branch commit; no commercial or Repository needed.

```diff
diff --git a/tests/contracts/test_installed_scientific_core.py b/tests/contracts/test_installed_scientific_core.py
--- a/tests/contracts/test_installed_scientific_core.py
+++ b/tests/contracts/test_installed_scientific_core.py
@@ -5991,8 +5991,29 @@
 assert rf_response_png.is_file() and rf_response_png.stat().st_size>0
 for rf_response_name,rf_response_path in rf_response_inputs.items():
     assert rf_response_path.read_bytes()==bytes.fromhex(rf_response_fixture['inputs'][rf_response_name]['bytes_hex'])
-from msplatform.cli import _rf_analysis_actions
-assert _rf_analysis_actions()['rf-response-comparison'][0] is rf_response_app.run_response_comparison
+from msplatform import cli as rf_response_cli_module
+from msplatform.inputs.rf_recorded_comparison import RFMassResponseComparisonRequest
+from contextlib import redirect_stdout as rf_response_redirect_stdout
+from io import StringIO as rf_response_string_io
+from unittest.mock import patch as rf_response_patch
+rf_response_fields=('comsol-manifest','simion-manifest','l1-manifest')
+assert rf_response_cli_module._rf_analysis_actions()['rf-response-comparison']==(
+    RFMassResponseComparisonRequest,rf_response_fields)
+rf_response_manifests=tuple(rf_response_root/name/'run_manifest.json' for name in ('comsol','simion','l1'))
+rf_response_cli_context,rf_response_cli_store=object(),object()
+rf_response_cli_run_id='installed-rf-response-dispatch'
+rf_response_argv=['rf-response-comparison','--execution-environment',str(rf_response_root/'environment.json'),
+    '--workspace',str(rf_response_root),'--artifact-root',str(rf_response_root/'artifacts'),
+    '--environment-profile','installed','--run-id',rf_response_cli_run_id]
+for rf_response_field,rf_response_manifest in zip(rf_response_fields,rf_response_manifests,strict=True):
+    rf_response_argv.extend(('--'+rf_response_field,str(rf_response_manifest)))
+with rf_response_patch.object(rf_response_cli_module,'_rf_cli_context',
+        return_value=(rf_response_cli_context,rf_response_cli_store)), rf_response_patch.object(
+        rf_response_app,'run_response_comparison',return_value={'status':'success'}) as rf_response_dispatch:
+    with rf_response_redirect_stdout(rf_response_string_io()):
+        assert rf_response_cli_module.main(rf_response_argv)==0
+    rf_response_dispatch.assert_called_once_with(*rf_response_manifests,context=rf_response_cli_context,
+        artifact_store=rf_response_cli_store,run_id=rf_response_cli_run_id)
 rf_response_cli=subprocess.run([sys.executable,'-I','-B','-X','utf8','-m','msplatform',
     'rf-response-comparison','--help'],cwd=rf_response_root,capture_output=True,text=True,encoding='utf-8',timeout=30,check=False)
 assert rf_response_cli.returncode==0,rf_response_cli.stdout+rf_response_cli.stderr
```
