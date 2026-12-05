# TOF installed-test execution root

Test-only supplement to `5b1e0b791258562d619e9939a8f844b3dc0856ac`, not to unpatched `9cb739bf`. Candidate controls cluster's original installed test execution root via the normal explicit policy; the original workspace artifacts absence assertion is unchanged, and the specified temporary alias root must be either absent or empty and not a symlink after cleanup. No production, scheduler or solver behavior changed. Ordinary Windows previously ran all five case families plus integrity negatives before failing only the leftover empty default parent; preserved receipt records the actual alias under the default workspace. Direct and rebuilt wheel probes still required. Raw patch is 2,280 B, SHA-256 `59d7df5a092405f0f292ffcf0300a7fa0f10e2b0632f02da7da9497781793e7d`. Do not merge this carrier. No local Repository authorization.

```diff
diff --git a/tests/contracts/test_installed_scientific_core.py b/tests/contracts/test_installed_scientific_core.py
index 488e06f42e307215cfd3ba4d006b20f0d492a460..35e302968f7f3c1480f1e670dbe0cdfd21ad28dd 100644
--- a/tests/contracts/test_installed_scientific_core.py
+++ b/tests/contracts/test_installed_scientific_core.py
@@ -7063,12 +7063,15 @@ def main():
         artifact_retention=dict(policy_version=1,**{'class':'compact','reason':None}))
         for role in ('ideal_source_comparison','ideal_source_slope_scan','ideal_acceptance_theory')})),encoding='utf-8')
     workspace=case_root/'workspace'
+    execution_root=case_root/'exec'
     deployment=case_root/'environment.json'
     deployment.write_text(json.dumps(dict(schema_version=1,role='execution_environment',tools=dict(python=sys.executable,powershell=fixture['powershell']),
-        policy=dict(host_state_path=fixture['host_state_path'],policy_path=str(host_policy),capacity_policy_path=str(capacity_path)),
+        policy=dict(host_state_path=fixture['host_state_path'],policy_path=str(host_policy),
+                    execution_root=str(execution_root),capacity_policy_path=str(capacity_path)),
         profiles=dict(installed_tof_test=dict(stage_policy_path=str(stage_path))))),encoding='utf-8')
     context=load_environment(deployment,workspace=workspace,profile='installed_tof_test')
     assert context.capacity_policy_path==capacity_path and context.stage_policy_path==stage_path
+    assert context.execution_root==execution_root
     api=modules['msplatform.applications.oa_ideal_source'];store=ArtifactStore(case_root/'store')
     from unittest.mock import patch as _timing_patch
     timing_counts={}
@@ -7344,6 +7347,8 @@ def main():
         assert all(pathlib.Path(path).read_bytes()==body for path,body in input_before.items())
         assert capacity_resource.read_bytes()==capacity_original
         assert not (workspace/'artifacts').exists()
+        assert not execution_root.is_symlink()
+        assert not execution_root.exists() or (execution_root.is_dir() and not list(execution_root.iterdir()))
         print('TOF_WORKFLOW_REPORT='+json.dumps(dict(status='PASS',origins=origins,cases=records,native_executions=0)))
     finally:
         for key,value in inherited.items():
```
