# D paired accelerator isolated lease fixture

Formal baseline 57b1c6071ff9ae5f91f8d0458e89e8dfc6c6dcbf. Apply only if Git source blob 2f0d67dfd3622275d3ff51fb70869e15d3c45f8c; expected after da0ef3c59708961eeb8e8ce6419bb62c5d345c01. Change only this fixture. Do not merge this handoff branch. Raw patch SHA-256 e27173e8d8c328ade1db86210f59dbef2dbc469698c53a3cd2a3a08518b75d41.

On Windows Changed 47519291853 the checked-in installed prepare test starts an independent Store DB with the outer gate's token and DB path inherited. Its correct refusal must remain production behavior. Applying the patch to an exact 57b snapshot, passing the former and corrected actual subprocess environment to the actual inherited token code produced the expected old error and independently owned new context. Production negative passed unchanged. Full installed PowerShell prepare needs a Windows-targeted run because it requires Native Windows file exclusion and aliases. No commercial process or Repository needed. Apply independently of RF and IP continuation.

```diff
--- a/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_execute.py
+++ b/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_execute.py
@@ -2,6 +2,7 @@
 from __future__ import annotations
 
 import json
+import os
 from pathlib import Path
 import shutil
 import subprocess
@@ -75,10 +76,15 @@
                 profiles=dict(test=dict(stage_policy_path=str(stage_policy))))), encoding='utf8')
             store_root = store.root
             run_id = '20261026_060002__test__python__paired-pulse-cli'
+            # This child owns the fixture state DB, not the surrounding gate lease.
+            isolated_env = dict(os.environ)
+            for variable in ('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN',
+                             'MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH'):
+                isolated_env.pop(variable, None)
             process = subprocess.run([str(python), '-I', '-B', '-m', 'msplatform', 'paired-accelerator-pulse',
                 str(request), '--mode', 'prepare', '--execution-environment', str(environment), '--profile', 'test',
                 '--workspace', str(ROOT), '--artifact-root', str(store_root), '--run-id', run_id,
-                '--reserve-bytes', str(256 * 1024**2)], cwd=root, capture_output=True, text=True, timeout=180)
+                '--reserve-bytes', str(256 * 1024**2)], cwd=root, env=isolated_env, capture_output=True, text=True, timeout=180)
             self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
             result = json.loads(process.stdout)
             self.assertEqual(result['status'], 'success')
```
