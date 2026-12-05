## D active boundary fixes: Store job receipts and optional CAD verification

Base `a9df298f82f5a4db7adbc257d334effd3063ba2a`. Use patch bytes between fences, keep final LF, SHA-256 `179f72ffe5e9edf7ed206b22c43d126d22c6160954d93a98bc790c4213ef6fef`. Do not merge this handoff branch. Two independent groups; keep current OA/RF/Store WIP and confirm preimages.

1. SQLite Store admission and recovery both use the same persistent Job proof. Move the one verifier to its Store owner and have the scheduler reuse its same process creation identity comparison; remove Store's reverse import. Missing, forged, active, unstopped and unknown-writer paths stay safe. Exact pre-change and candidate genuine SQLite exercise backed by real zero-writer success/error and not-started receipts, unrelated claim remains protected. 72 / 79 software tests passed; 7 Windows/PowerShell skips, not counted. Boundary scanner Store 3→0, no rule changes.
2. Optional neutral STEP shape verification belongs to the CadQuery adapter, not its application. Store/manifest bindings and accepted shape tests/tolerance/actual placements are unchanged. Real CadQuery + Store tests 5/5, missing, forged, legacy suffix and wrong placement rejected. CAD still only imported when invoked. No proprietary software, Repository or full InstalledCore.

```diff
diff --git a/src/msplatform/execution/host_resource_scheduler.py b/src/msplatform/execution/host_resource_scheduler.py
index e392fbbd4b9f6fd6b0b0dd41dd7a0a6ed88dc58e..a71af15cce744bfbdba0f4220c7516cd3dfcb41c 100644
--- a/src/msplatform/execution/host_resource_scheduler.py
+++ b/src/msplatform/execution/host_resource_scheduler.py
@@ -19,6 +19,8 @@
 import sys
 import uuid
 from typing import Any
+
+from msplatform.storage.native_job_receipts import same_creation_time as _same_creation_time
 
 
 class StaleSnapshotError(ValueError):
@@ -65,18 +67,6 @@
 
 def _identity(process: dict[str, Any]) -> tuple[int, str]:
     return int(process["pid"]), str(process["started"])
-
-
-def _same_creation_time(left: str, right: str) -> bool:
-    """Match CIM microseconds to native 100-ns .NET ticks, never a reused PID."""
-    if left == right:
-        return True
-    # Win32_Process.CreationDate loses the final .NET tick digit. Only one
-    # microsecond-quantized observation may match a native sub-microsecond one,
-    # as in the adapter's Wait-HostResourceProcessCompletion identity check.
-    return (left.isdecimal() and right.isdecimal()
-            and (int(left) % 10 == 0 or int(right) % 10 == 0)
-            and abs(int(left) - int(right)) < 10)
 
 
 def _same_process(left: dict[str, Any], right: dict[str, Any]) -> bool:
diff --git a/src/msplatform/execution/native_artifact_controls.py b/src/msplatform/execution/native_artifact_controls.py
index 8a2701f8dc1286a117020c10200d9da8af84126e..a6bd4584bfe681c0f84c3cc874d4127a45fcb92b 100644
--- a/src/msplatform/execution/native_artifact_controls.py
+++ b/src/msplatform/execution/native_artifact_controls.py
@@ -6,7 +6,6 @@
 from __future__ import annotations
 
 import json
-import re
 from contextlib import contextmanager
 from pathlib import Path
 import sqlite3
@@ -164,55 +163,6 @@
         raise ValueError("host state is unavailable; completion cannot be reconciled")
     if any(item.get("token") == binding["host_token"] for item in state["records"]):
         raise ValueError("host token remains present; its work may still be live")
-
-
-def validate_job_requirement(requirement: Mapping[str, Any]) -> None:
-    if (not isinstance(requirement, dict) or set(requirement) != {"schema_version", "kind", "nonce"}
-            or type(requirement["schema_version"]) is not int or requirement["schema_version"] != 1
-            or requirement["kind"] != "windows_job_v1" or not isinstance(requirement["nonce"], str)
-            or re.fullmatch(r"[0-9a-f]{32}", requirement["nonce"]) is None):
-        raise ValueError("native Job requirement differs")
-
-
-def validate_native_job_receipt(store, binding_id: str, native: Mapping[str, Any], *, not_started=False) -> bool:
-    """Validate required Job proof, without changing legacy bindings."""
-    with store._db() as db:
-        req = db.execute("SELECT document FROM native_job_requirements WHERE binding_id=?", (binding_id,)).fetchone()
-        row = db.execute("SELECT worker_pid,worker_started FROM native_bindings WHERE id=?", (binding_id,)).fetchone()
-    if row is None:
-        raise KeyError(binding_id)
-    if req is None:
-        return False
-    requirement = json.loads(req[0])
-    validate_job_requirement(requirement)
-    observation = native.get("observation")
-    if not_started:
-        error = native.get("error")
-        job = error.get("data", {}).get("job") if isinstance(error, dict) and isinstance(error.get("data"), dict) else None
-    else:
-        job = observation.get("job") if isinstance(observation, dict) else None
-    fields = {"schema_version", "kind", "nonce", "binding_id", "state", "active_processes", "process_id", "started_at_utc_ticks", "root_exit_code"}
-    if (not isinstance(job, dict) or set(job) != fields or type(job["schema_version"]) is not int
-            or job["schema_version"] != 1 or job["kind"] != requirement["kind"]
-            or job["nonce"] != requirement["nonce"] or job["binding_id"] != binding_id
-            or type(job["active_processes"]) is not int or job["active_processes"] != 0):
-        raise ValueError("native Job proof differs")
-    if not_started:
-        if job["state"] != "not_created" or row != (None, None) or any(job[k] is not None for k in ("process_id", "started_at_utc_ticks", "root_exit_code")):
-            raise ValueError("native Job not-created proof differs")
-    else:
-        if (job["state"] not in {"resumed_drained", "created_suspended_drained"}
-                or type(job["process_id"]) is not int or job["process_id"] <= 0
-                or type(job["started_at_utc_ticks"]) is not int or job["started_at_utc_ticks"] <= 0
-                or type(job["root_exit_code"]) is not int or job["process_id"] != row[0]
-                or row[1] is None or not _same_creation_time(str(job["started_at_utc_ticks"]), str(row[1]))):
-            raise ValueError("native Job worker or drain proof differs")
-        pid = observation.get("root_process_id", observation.get("process_id"))
-        started = observation.get("root_process_started_at_utc_ticks", observation.get("process_started_at_utc_ticks"))
-        code = observation.get("exit_code", observation.get("returncode"))
-        if pid != job["process_id"] or started is None or not _same_creation_time(str(started), str(job["started_at_utc_ticks"])) or code != job["root_exit_code"]:
-            raise ValueError("native Job observation differs")
-    return True
 
 
 def reconcile_native_receipt(store, receipt_path: Path) -> bool:
@@ -262,7 +212,7 @@
         return _reconcile_group(store, binding_id, row, worker, native)
     if not isinstance(native.get("observation"), dict):
         raise ValueError("native owner completion is unavailable")
-    job_verified = validate_native_job_receipt(store, binding_id, native)
+    job_verified = store._validate_native_job_receipt(binding_id, native)
     if native.get("error") is not None and not job_verified:
         raise ValueError("native owner completion is unavailable")
     observation = native["observation"]
diff --git a/src/msplatform/storage/native_job_receipts.py b/src/msplatform/storage/native_job_receipts.py
new file mode 100644
index 0000000000000000000000000000000000000000..6d19dceacfe5c04b42fbe72a105db5bb19c1adb1
--- /dev/null
+++ b/src/msplatform/storage/native_job_receipts.py
@@ -0,0 +1,59 @@
+"""Validate persisted native Job evidence without process or Store I/O."""
+
+from __future__ import annotations
+
+import re
+from typing import Any, Mapping
+
+
+def same_creation_time(left: str, right: str) -> bool:
+    """Match CIM microseconds to native 100-ns .NET ticks, never a reused PID."""
+    if left == right:
+        return True
+    # Win32_Process.CreationDate loses the final .NET tick digit. Only one
+    # microsecond-quantized observation may match a native sub-microsecond one,
+    # as in the adapter's Wait-HostResourceProcessCompletion identity check.
+    return (left.isdecimal() and right.isdecimal()
+            and (int(left) % 10 == 0 or int(right) % 10 == 0)
+            and abs(int(left) - int(right)) < 10)
+
+
+def validate_job_requirement(requirement: Mapping[str, Any]) -> None:
+    if (not isinstance(requirement, dict) or set(requirement) != {"schema_version", "kind", "nonce"}
+            or type(requirement["schema_version"]) is not int or requirement["schema_version"] != 1
+            or requirement["kind"] != "windows_job_v1" or not isinstance(requirement["nonce"], str)
+            or re.fullmatch(r"[0-9a-f]{32}", requirement["nonce"]) is None):
+        raise ValueError("native Job requirement differs")
+
+
+def validate_job_receipt(requirement: Mapping[str, Any], worker: tuple[int | None, int | None],
+                         binding_id: str, native: Mapping[str, Any], *, not_started: bool = False) -> None:
+    """Check that the receipt proves the required job has no remaining writers."""
+    validate_job_requirement(requirement)
+    observation = native.get("observation")
+    if not_started:
+        error = native.get("error")
+        job = error.get("data", {}).get("job") if isinstance(error, dict) and isinstance(error.get("data"), dict) else None
+    else:
+        job = observation.get("job") if isinstance(observation, dict) else None
+    fields = {"schema_version", "kind", "nonce", "binding_id", "state", "active_processes", "process_id", "started_at_utc_ticks", "root_exit_code"}
+    if (not isinstance(job, dict) or set(job) != fields or type(job["schema_version"]) is not int
+            or job["schema_version"] != 1 or job["kind"] != requirement["kind"]
+            or job["nonce"] != requirement["nonce"] or job["binding_id"] != binding_id
+            or type(job["active_processes"]) is not int or job["active_processes"] != 0):
+        raise ValueError("native Job proof differs")
+    if not_started:
+        if job["state"] != "not_created" or worker != (None, None) or any(job[k] is not None for k in ("process_id", "started_at_utc_ticks", "root_exit_code")):
+            raise ValueError("native Job not-created proof differs")
+    else:
+        if (job["state"] not in {"resumed_drained", "created_suspended_drained"}
+                or type(job["process_id"]) is not int or job["process_id"] <= 0
+                or type(job["started_at_utc_ticks"]) is not int or job["started_at_utc_ticks"] <= 0
+                or type(job["root_exit_code"]) is not int or job["process_id"] != worker[0]
+                or worker[1] is None or not same_creation_time(str(job["started_at_utc_ticks"]), str(worker[1]))):
+            raise ValueError("native Job worker or drain proof differs")
+        pid = observation.get("root_process_id", observation.get("process_id"))
+        started = observation.get("root_process_started_at_utc_ticks", observation.get("process_started_at_utc_ticks"))
+        code = observation.get("exit_code", observation.get("returncode"))
+        if pid != job["process_id"] or started is None or not same_creation_time(str(started), str(job["started_at_utc_ticks"])) or code != job["root_exit_code"]:
+            raise ValueError("native Job observation differs")
diff --git a/src/msplatform/storage/store.py b/src/msplatform/storage/store.py
index 3a60def8ba5015b21dcfb22122175b9a486a61fb..4cfed7658d7fa19baea1702861890df93714cbd5 100644
--- a/src/msplatform/storage/store.py
+++ b/src/msplatform/storage/store.py
@@ -18,6 +18,7 @@
 from typing import Iterator
 from uuid import uuid4
 from msplatform.execution.file_lock import process_file_lock
+from msplatform.storage.native_job_receipts import validate_job_receipt, validate_job_requirement
 
 
 def _check_entry(path: Path) -> os.stat_result:
@@ -551,7 +552,6 @@
                 or run_id not in self._active_run_writers):
             raise ValueError("native binding requires this instance's active writer, claims and reservations")
         if job_requirement is not None:
-            from msplatform.execution.native_artifact_controls import validate_job_requirement
             validate_job_requirement(job_requirement)
         binding_id = uuid4().hex
         with self._transaction() as db:
@@ -629,6 +629,18 @@
             db.execute("UPDATE native_group_workers SET worker_pid=?,worker_started=? WHERE binding_id=? AND operation_id=? AND worker_pid IS NULL",
                        (process_id, started_at_utc_ticks, binding_id, operation_id))
 
+    def _validate_native_job_receipt(self, binding_id: str, native: dict, *, not_started: bool = False) -> bool:
+        """Check Job evidence against this Store's recorded requirement and worker."""
+        with self._db() as db:
+            requirement = db.execute("SELECT document FROM native_job_requirements WHERE binding_id=?", (binding_id,)).fetchone()
+            worker = db.execute("SELECT worker_pid,worker_started FROM native_bindings WHERE id=?", (binding_id,)).fetchone()
+        if worker is None:
+            raise KeyError(binding_id)
+        if requirement is None:
+            return False
+        validate_job_receipt(json.loads(requirement[0]), worker, binding_id, native, not_started=not_started)
+        return True
+
     def complete_native_controls(self, binding_id: str, *, completion: dict) -> bool:
         """Release bound controls after exact existing owner completion, idempotently."""
         from msplatform.execution.native_artifact_controls import validate_native_completion
@@ -642,8 +654,7 @@
         binding = dict(zip(("host_token", "operation_id", "worker_pid", "worker_started"), row[:4]))
         binding.update(host_state_path=row[5], host_file_id=json.loads(row[6]))
         validate_native_completion(binding, completion)
-        from msplatform.execution.native_artifact_controls import validate_native_job_receipt
-        validate_native_job_receipt(self, binding_id, {"observation": completion["operations"][0]["observation"]})
+        self._validate_native_job_receipt(binding_id, {"observation": completion["operations"][0]["observation"]})
         with self._transaction() as db:
             current = db.execute("SELECT state FROM native_bindings WHERE id=?", (binding_id,)).fetchone()
             if current is None:
@@ -666,9 +677,8 @@
                 FROM native_bindings WHERE id=?""", (binding_id,)).fetchone()
         if row is None:
             raise KeyError(binding_id)
-        from msplatform.execution.native_artifact_controls import validate_native_job_receipt
         native = receipt.get("receipt", {})
-        validate_native_job_receipt(self, binding_id, native, not_started=True)
+        self._validate_native_job_receipt(binding_id, native, not_started=True)
         proof = receipt.get("not_started")
         release = native.get("host_release", {})
         if (proof != {"operation_id": row[1], "reason": "os_start_failed"} or row[1] == "group"
diff --git a/tests/repository/test_native_artifact_controls.py b/tests/repository/test_native_artifact_controls.py
index fb3f5f3564c02401f6a75c29e77fd9e9b5218f9d..742ec87f5c992f60eec8c79b7be3aa1389a8cea0 100644
--- a/tests/repository/test_native_artifact_controls.py
+++ b/tests/repository/test_native_artifact_controls.py
@@ -759,6 +759,84 @@
                 self.assertEqual(self.store.collect(100)["released_bytes"], 0)
             self.assertEqual(self.store.collect(100)["released_bytes"], 5)
 
+    def test_job_receipt_fences_real_store_recovery_until_exact_stop(self) -> None:
+        for started in (False, True):
+            with self.subTest(started=started):
+                _host(self.host)
+                run, work = self.store.begin_run()
+                with self.store.run_writer(run):
+                    self.store.mark_running(run)
+                    with self.store.claim_token(self.asset) as (claim, _), self.store.reserve(9) as reservation:
+                        arguments = dict(host_state_path=self.host, host_token="fixture-token",
+                            host_owner={"pid": 7, "started": "123"}, operation_id="fly",
+                            claim_ids=(claim,), reservation_ids=(reservation,))
+                        nonce = "a" * 32
+                        requirement = dict(schema_version=1, kind="windows_job_v1", nonce=nonce)
+                        with self.assertRaisesRegex(ValueError, "Job requirement differs"):
+                            self.store.bind_native_controls(run, **arguments,
+                                job_requirement={**requirement, "nonce": "wrong"})
+                        binding = self.store.bind_native_controls(run, **arguments, job_requirement=requirement)
+                        prefix = work / "native-control-fixture"
+                        def persist(suffix, document):
+                            destination = prefix.with_suffix(suffix)
+                            destination.write_text(json.dumps(document), encoding="utf-8")
+                        persist(".host.json", dict(nonce=nonce, token="fixture-token"))
+                        persist(".ack.json", dict(nonce=nonce, binding_id=binding))
+                        proof = dict(schema_version=1, kind="windows_job_v1", nonce=nonce, binding_id=binding,
+                            state="not_created", active_processes=0, process_id=None,
+                            started_at_utc_ticks=None, root_exit_code=None)
+                        release = dict(inherited=False, token="fixture-token", error=None,
+                            result=dict(status="released", token="fixture-token"))
+                        wrapper = dict(nonce=nonce, binding_id=binding)
+                        if started:
+                            _host(self.host, roots=[{"pid": 12, "started": "1230"}])
+                            self.store.record_native_worker(binding, process_id=12, started_at_utc_ticks=1230)
+                            persist(".worker.json", dict(nonce=nonce, binding_id=binding, registration="registered",
+                                process_id=12, started_at_utc_ticks=1230))
+                            proof.update(state="resumed_drained", process_id=12,
+                                started_at_utc_ticks=1234, root_exit_code=7)
+                            payload = dict(root_process_id=12, root_process_started_at_utc_ticks=1234,
+                                exit_code=7, job=proof)
+                            native = dict(host_release=release, observation=payload,
+                                error={"message": "observed child failure"})
+                        else:
+                            wrapper["not_started"] = dict(operation_id="fly", reason="os_start_failed")
+                            payload = {"job": proof}
+                            native = dict(host_release=release, observation=None,
+                                error={"message": "OS launch failed", "data": payload})
+                        wrapper["receipt"] = native
+                        def state():
+                            with self.store._db() as db:
+                                return db.execute("SELECT state FROM native_bindings WHERE id=?", (binding,)).fetchone()[0]
+                        # Even an otherwise exact receipt cannot release a still-acquired host token.
+                        persist(".receipt.json", wrapper)
+                        self.store.recover_controls()
+                        self.assertEqual(state(), "active")
+                        self.assertIn("host token remains present", self.store.native_recovery_issues()[0]["reason"])
+                        _host(self.host, present=False)
+                        for field, value in (("nonce", "b" * 32), ("binding_id", "foreign"),
+                                             ("active_processes", 1), ("state", "unknown"),
+                                             ("started_at_utc_ticks", 1240)):
+                            with self.subTest(forged=field):
+                                payload["job"] = {**proof, field: value}
+                                persist(".receipt.json", wrapper)
+                                self.store.recover_controls()
+                                self.assertEqual(state(), "active")
+                                self.assertIn("native Job", self.store.native_recovery_issues()[0]["reason"])
+                                self.assertEqual(self.store.collect(100)["released_bytes"], 0)
+                        payload.pop("job")
+                        persist(".receipt.json", wrapper)
+                        self.store.recover_controls()
+                        self.assertEqual(state(), "active")
+                        self.assertEqual(self.store.collect(100)["released_bytes"], 0)
+                        payload["job"] = proof
+                        persist(".receipt.json", wrapper)
+                        self.store.recover_controls()
+                        self.assertEqual(state(), "complete")
+                        self.assertEqual(self.store.native_recovery_issues(), [])
+                        # A stopped job never releases the genuinely live outer claim.
+                        self.assertEqual(self.store.collect(100)["released_bytes"], 0)
+
     @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows PowerShell required")
     def test_os_launch_failure_reconciles_without_releasing_live_outer_controls(self) -> None:
         from msplatform.execution.context import ExecutionContext
diff --git a/src/msplatform/adapters/cadquery/geometry.py b/src/msplatform/adapters/cadquery/geometry.py
index 22993df..81c0847 100644
--- a/src/msplatform/adapters/cadquery/geometry.py
+++ b/src/msplatform/adapters/cadquery/geometry.py
@@ -1,5 +1,6 @@
 """Optional CadQuery projection of canonical physical shape specifications."""
 from __future__ import annotations
+from pathlib import Path
 import math
 from msplatform.contracts.rigid_transform import RigidTransform
 from msplatform.components.cad_geometry import _finite, _validate_shape
@@ -172,3 +173,18 @@ def serialized_axis_cylinder(top, radius, height, axis):
     if not solid.isValid() or not solid.Solids() or solid.Volume() <= 0:
         raise ValueError('invalid serialized CAD cylinder')
     return solid
+
+
+def verify_neutral_step_solid(path: Path, bounds) -> None:
+    """Check that the STEP has one solid at its declared world bounds."""
+    import cadquery as cq
+    shape = cq.importers.importStep(str(path)).val()
+    solids = shape.Solids()
+    if (not shape.isValid() or len(solids) != 1 or not math.isfinite(solids[0].Volume())
+            or solids[0].Volume() <= 0 or len(shape.Faces()) != len(solids[0].Faces())):
+        raise ValueError('Neutral STEP source requires exactly one valid solid and no independent faces')
+    box = shape.BoundingBox()
+    tolerance = _cad_precision_profile()['length_error_bound_mm']
+    if any(abs(getattr(box, key)-value) > tolerance for key, value in zip(
+            ('xmin','ymin','zmin','xmax','ymax','zmax'), bounds, strict=True)):
+        raise ValueError('Neutral STEP source bounds differ from its declared world placement')
diff --git a/src/msplatform/applications/cad_neutral_sources.py b/src/msplatform/applications/cad_neutral_sources.py
index 2392017..7fa92b8 100644
--- a/src/msplatform/applications/cad_neutral_sources.py
+++ b/src/msplatform/applications/cad_neutral_sources.py
@@ -8,6 +8,7 @@ import shutil
 import re
 from zipfile import ZipFile
 
+from msplatform.adapters.cadquery.geometry import verify_neutral_step_solid
 from msplatform.execution.recorded_file_removal import write_json_atomic
 from msplatform.io.file_identity import canonical_json_sha256
 from msplatform.io.manifest_records import (
@@ -65,21 +66,6 @@ def _entries(members):
     return result
 
 
-def _verify_physical_body(path: Path, bounds) -> None:
-    import cadquery as cq
-    from msplatform.adapters.cadquery.geometry import _cad_precision_profile
-    shape = cq.importers.importStep(str(path)).val()
-    solids = shape.Solids()
-    if (not shape.isValid() or len(solids) != 1 or not math.isfinite(solids[0].Volume())
-            or solids[0].Volume() <= 0 or len(shape.Faces()) != len(solids[0].Faces())):
-        raise ValueError('Neutral STEP source requires exactly one valid solid and no independent faces')
-    box = shape.BoundingBox()
-    tolerance = _cad_precision_profile()['length_error_bound_mm']
-    if any(abs(getattr(box, key)-value) > tolerance for key, value in zip(
-            ('xmin','ymin','zmin','xmax','ymax','zmax'), bounds, strict=True)):
-        raise ValueError('Neutral STEP source bounds differ from its declared world placement')
-
-
 def _publish_neutral_step_sources(store, *, source_manifest, archive: str, binding_files,
                                   frame_id: str, members, budget_bytes: int) -> str:
     """One-time historical ingestion, never the public STEP exporter.
@@ -146,7 +132,7 @@ def _publish_neutral_step_sources(store, *, source_manifest, archive: str, bindi
                             if stream.read(1):
                                 raise ValueError('Neutral STEP archive member exceeds its declared size')
                         total += info.file_size
-                        _verify_physical_body(target, row['world_bounds_mm'])
+                        verify_neutral_step_solid(target, row['world_bounds_mm'])
                         data[identity] = dict(row, content=dict(file_record(target,'solver_native_binary'),
                                                                path=target.relative_to(work).as_posix()))
                 (work/'bindings').mkdir()
```
