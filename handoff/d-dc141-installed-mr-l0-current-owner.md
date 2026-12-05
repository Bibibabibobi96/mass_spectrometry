# D InstallCore MR L0 scientific owner

Current formal dc141daebcb4ceb39e5fe2c5fb6919087aabcce1. Exact InstalledCore file goes from ad31e78cff74810b2f09a2a8168f5b2e031f46c7 to 1efb55e799b5d322e9589ea1b661cefa056286df; raw patch SHA-256 c607aad2540de3769365613e942941f1ba623ab2ccd955b78d724d8d9f72fb16 (2321 B). Transport only; never merge this branch. Before applying use exact scope checks, preserve current IP/RF and retained unrelated WIP.

Changed 47523915653 ordinary wheel passed IP, RF response and managed RF L1, then MR L0 test imported retired msplatform.workflows. Corrects ONLY the selected current owner in the test. Before and after validated on exact dc141 in actual off-checkout isolated -I site-packages-shaped environment: old fixture fails with same ModuleNotFoundError; fixed entire MR L0 block passes original SciPy physics and error control, real separate ProcessPool worker PID, exact serial/parallel scientific receipt, current application/component file origins, old import deliberately absent and both current hidden-module refusals. Not a real built wheel or full CI run. Narrow Windows ordinary-wheel installed rerun, not full Repository or solver.

```diff
diff --git a/tests/contracts/test_installed_scientific_core.py b/tests/contracts/test_installed_scientific_core.py
--- a/tests/contracts/test_installed_scientific_core.py
+++ b/tests/contracts/test_installed_scientific_core.py
@@ -6279,7 +6279,7 @@
 mr_l0_script.write_text(r"""import functools,hashlib,importlib,importlib.abc,json,math,os,pathlib,sys,sysconfig
 from concurrent.futures import ProcessPoolExecutor
 from unittest.mock import patch
-NAMES=('msplatform.components.multi_reflection_tof.mirror_l0','msplatform.workflows.mr_design')
+NAMES=('msplatform.components.multi_reflection_tof.mirror_l0','msplatform.applications.mr_mirror_search')
 def guards(authors):
     roots=[pathlib.Path(p).resolve() for p in authors]
     def deny(event,args):
@@ -6309,10 +6309,18 @@
     path.write_text(json.dumps(dict(pid=os.getpid(),origins=rows)),encoding='utf-8')
 def main():
     authors=json.loads(sys.argv[1]);directory=pathlib.Path(sys.argv[2]);guards(authors)
+    retired='msplatform.workflows.mr_design'
+    try:
+        importlib.import_module(retired)
+    except ModuleNotFoundError as error:
+        assert error.name in ('msplatform.workflows',retired), error
+    else:
+        raise AssertionError('retired MR L0 application is still importable')
     expected=origins()
     m=importlib.import_module(NAMES[0]);w=importlib.import_module(NAMES[1])
     from msplatform.contracts.machine_contracts import ModelContractError
     assert m.ModelContractError is ModelContractError and w.ModelContractError is ModelContractError
+    assert w.global_l0_family_search is m.global_l0_family_search
     assert m.step_response(0.)==.5 and m.step_response_derivative(0.)==.5
     design=m.MirrorL0Design(15.,(0.,164.5,226.5,258.5,288.5),(0.,-500.,2000.,3500.,7000.),320.,7000.)
     for z in (20.,164.5,250.,319.):
@@ -6347,7 +6355,7 @@
     assert len(result['restart_receipts'])==1
     receipt=result['restart_receipts'][0]
     assert receipt['transition_z_mm']==[0.,164.5,226.5,258.5,288.5]
-    serial=w.global_l0_family_search(*args[:7],search['restart_seeds'][0],*args[10:])
+    serial=m.global_l0_family_search(*args[:7],search['restart_seeds'][0],*args[10:])
     assert serial==receipt
     json.dumps(result,allow_nan=False)
     files=list(directory.glob('worker-*.json'));assert len(files)==1
```
