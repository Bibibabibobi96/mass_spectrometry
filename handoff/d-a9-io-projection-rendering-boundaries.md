## D modular boundary fixes: atomic output, native locators, and rendering provenance

Base `a9df298f82f5a4db7adbc257d334effd3063ba2a`, patch SHA-256 `cfa776a413672826e77cba4a28b770586ccafa0f90be1eb48686aa1bb27d8d33` with trailing LF. Copy patch only, not a merge of this handoff branch. Three independent hunks groups, not a gate-policy relaxation. If overlapping with private OA–MR pending migration, check exact preimages and retain both I/O and provenance behavior.

1. OA Focus now uses the single original atomic JSON publication implementation moved unchanged into `io`, with stable current execution API. Existing write/rename/Windows error handling, preservation of prior bytes and cleanup all retained. Nine real scoped software tests passed including two real injected call paths. This move creates a single low-level I/O owner, not a compatibility layer for an old architecture.
2. OA–MR application supplies the existing execution path projector to the native renderer; canonical identity remains in results while the four Lua locators use only the ephemeral execution spelling. Exact dedicated ABI2 test passed (4 projected locator files + canonical result identity). Broader 82 tests in cloud have exactly same baseline and candidate 32 error/2 skip and aren't counted green.
3. IP diagnostics application records the visualization origin and immutable import-time code digest. The renderer no longer reads its own source or imports file identity. Actual producer path/hash and absent, modified, exact frozen cases passed; scientific figure and result functions unchanged.

Each removes its two original diagnostic messages without adding a rule exception. Not native solver, full InstalledCore, or Repository.

```diff
diff --git a/src/msplatform/adapters/simion/oa_focus_flight.py b/src/msplatform/adapters/simion/oa_focus_flight.py
index d34f5ba8eafc9bd47d6371368a1745570f70f14a..1e6e6ac4e9c8d5d655f5800b376625aeb12b3c32 100644
--- a/src/msplatform/adapters/simion/oa_focus_flight.py
+++ b/src/msplatform/adapters/simion/oa_focus_flight.py
@@ -4,9 +4,8 @@
 from pathlib import Path
 from typing import Any, Mapping
 
-from msplatform.io.manifest_records import freeze_file
-from msplatform.execution.recorded_file_removal import write_json_atomic
-from msplatform.io.manifest_records import file_record
+from msplatform.io.atomic_json import write_json_atomic
+from msplatform.io.manifest_records import file_record, freeze_file
 
 
 def fly(session, *, script: Path, arguments: Mapping[str, Any],
diff --git a/src/msplatform/execution/recorded_file_removal.py b/src/msplatform/execution/recorded_file_removal.py
index a7dc977ece08be9ec199c12095ab048100f74a36..4d12285f17634dd37e698ac41f7415917774f778 100644
--- a/src/msplatform/execution/recorded_file_removal.py
+++ b/src/msplatform/execution/recorded_file_removal.py
@@ -2,46 +2,12 @@
 
 from __future__ import annotations
 
-import json
-import os
 import stat
-import tempfile
-import time
 from pathlib import Path
 from typing import Any, Iterable, Iterator
 
-from msplatform.io.file_identity import file_sha256, publish_new_file
-
-
-def write_json_atomic(path: Path, value: dict[str, Any], *, allow_nan: bool = True, replace: bool = True) -> None:
-    """Atomically publish JSON, optionally requiring a new destination."""
-    path.parent.mkdir(parents=True, exist_ok=True)
-    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
-    try:
-        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
-            json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=allow_nan)
-            stream.write("\n")
-            stream.flush()
-            os.fsync(stream.fileno())
-        if not replace:
-            publish_new_file(temporary, path)
-            return
-        # Windows sharing/lock conflicts and access denial can be short-lived
-        # during concurrent readers or filesystem filtering.  This bounded
-        # 0.75-second retry window does not reinterpret persistent denial as
-        # success, change ACLs, or rewrite the already-flushed candidate.
-        delays = (0.05, 0.1, 0.2, 0.4)
-        for attempt in range(len(delays) + 1):
-            try:
-                os.replace(temporary, path)
-                break
-            except OSError as exc:
-                if getattr(exc, "winerror", None) not in {5, 32, 33} or attempt == len(delays):
-                    raise
-                time.sleep(delays[attempt])
-    finally:
-        if os.path.exists(temporary):
-            os.unlink(temporary)
+from msplatform.io.atomic_json import write_json_atomic as write_json_atomic
+from msplatform.io.file_identity import file_sha256
 
 
 def remove_recorded_files(
diff --git a/src/msplatform/io/atomic_json.py b/src/msplatform/io/atomic_json.py
new file mode 100644
index 0000000000000000000000000000000000000000..721b85c902a6be5bb038ab7b15bba9bf327f4861
--- /dev/null
+++ b/src/msplatform/io/atomic_json.py
@@ -0,0 +1,43 @@
+"""Atomic JSON publication without run-execution or retention policy."""
+
+from __future__ import annotations
+
+import json
+import os
+import tempfile
+import time
+from pathlib import Path
+from typing import Any
+
+from msplatform.io.file_identity import publish_new_file
+
+
+def write_json_atomic(path: Path, value: dict[str, Any], *, allow_nan: bool = True, replace: bool = True) -> None:
+    """Atomically publish JSON, optionally requiring a new destination."""
+    path.parent.mkdir(parents=True, exist_ok=True)
+    handle, temporary = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
+    try:
+        with os.fdopen(handle, "w", encoding="utf-8", newline="\n") as stream:
+            json.dump(value, stream, indent=2, ensure_ascii=False, allow_nan=allow_nan)
+            stream.write("\n")
+            stream.flush()
+            os.fsync(stream.fileno())
+        if not replace:
+            publish_new_file(temporary, path)
+            return
+        # Windows sharing/lock conflicts and access denial can be short-lived
+        # during concurrent readers or filesystem filtering.  This bounded
+        # 0.75-second retry window does not reinterpret persistent denial as
+        # success, change ACLs, or rewrite the already-flushed candidate.
+        delays = (0.05, 0.1, 0.2, 0.4)
+        for attempt in range(len(delays) + 1):
+            try:
+                os.replace(temporary, path)
+                break
+            except OSError as exc:
+                if getattr(exc, "winerror", None) not in {5, 32, 33} or attempt == len(delays):
+                    raise
+                time.sleep(delays[attempt])
+    finally:
+        if os.path.exists(temporary):
+            os.unlink(temporary)
diff --git a/tests/assembly/test_resolve_assembly.py b/tests/assembly/test_resolve_assembly.py
index 071858b0192051c2f4f7f7b9eb451579b2ce2fcd..067efe7c89a36af76ad423d746498cb0ebc0ef8e 100644
--- a/tests/assembly/test_resolve_assembly.py
+++ b/tests/assembly/test_resolve_assembly.py
@@ -547,7 +547,7 @@
                 if os.name=='nt':
                     with self.assertRaises(OSError):composition.write_bytes(b'changed')
                     with self.assertRaises(OSError):components.unlink()
-                with patch('msplatform.execution.recorded_file_removal.os.replace',side_effect=OSError('injected atomic publication failure')):
+                with patch('msplatform.io.atomic_json.os.replace',side_effect=OSError('injected atomic publication failure')):
                     write_json_atomic(path,value,**options)
             with patch('msplatform.applications.assembly.write_json_atomic',side_effect=interrupted),self.assertRaisesRegex(OSError,'injected atomic'):
                 write_assembly_plan(composition,components,root,output)
diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_ideal_source_experiment.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_ideal_source_experiment.py
index b3675267c54bfb65d2b5d70f3509781312ec34e8..0e1acaf58d51cd2d883b8f55ad661033482eb472 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_ideal_source_experiment.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_ideal_source_experiment.py
@@ -155,7 +155,7 @@
     def test_checkpoint_is_only_visible_after_atomic_publish(self) -> None:
         with tempfile.TemporaryDirectory() as directory:
             path = Path(directory) / "checkpoint.json"
-            with patch("msplatform.execution.recorded_file_removal.os.replace",
+            with patch("msplatform.io.atomic_json.os.replace",
                        side_effect=OSError("interrupted publish")):
                 with self.assertRaises(OSError):
                     runner._write_json(path, {"complete": True})
diff --git a/tests/contracts/test_recorded_file_removal.py b/tests/contracts/test_recorded_file_removal.py
index b69084d435d2a6e0da8c557636f8d46189098121..c28d020542a6ad56fa5af005d414b325aaa67365 100644
--- a/tests/contracts/test_recorded_file_removal.py
+++ b/tests/contracts/test_recorded_file_removal.py
@@ -8,18 +8,34 @@
 import unittest
 from unittest.mock import patch
 
-from msplatform.execution import recorded_file_removal as removal
+from msplatform.execution import recorded_file_removal
+from msplatform.io import atomic_json
 
 
 class AtomicJsonPublicationTest(unittest.TestCase):
+    def test_existing_execution_api_keeps_the_same_publisher(self):
+        self.assertIs(recorded_file_removal.write_json_atomic, atomic_json.write_json_atomic)
+
+    def test_publish_new_never_overwrites_or_leaves_a_candidate(self):
+        with tempfile.TemporaryDirectory() as temporary:
+            root = Path(temporary)
+            destination = root / "new.json"
+            atomic_json.write_json_atomic(destination, {"value": 1}, replace=False)
+            original = b'{\n  "value": 1\n}\n'
+            self.assertEqual(destination.read_bytes(), original)
+            with self.assertRaises(FileExistsError):
+                atomic_json.write_json_atomic(destination, {"value": 2}, replace=False)
+            self.assertEqual(destination.read_bytes(), original)
+            self.assertEqual(list(root.iterdir()), [destination])
+
     def test_finite_json_option_preserves_existing_valid_serialization(self):
         value = {"source": "microsecond \u03bc", "nested": [None, 1.25, {"count": 100}]}
         expected = (json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n").encode("utf-8")
         with tempfile.TemporaryDirectory() as temporary:
             root = Path(temporary)
             default, strict = root / "default.json", root / "strict.json"
-            removal.write_json_atomic(default, value)
-            removal.write_json_atomic(strict, value, allow_nan=False)
+            atomic_json.write_json_atomic(default, value)
+            atomic_json.write_json_atomic(strict, value, allow_nan=False)
             self.assertEqual(default.read_bytes(), expected)
             self.assertEqual(strict.read_bytes(), expected)
 
@@ -32,9 +48,9 @@
                     original = b'{"original":true}\n'
                     if exists:
                         destination.write_bytes(original)
-                    with patch.object(removal.os, "replace") as replace:
+                    with patch.object(atomic_json.os, "replace") as replace:
                         with self.assertRaises(ValueError):
-                            removal.write_json_atomic(destination, {"nested": [value]}, allow_nan=False)
+                            atomic_json.write_json_atomic(destination, {"nested": [value]}, allow_nan=False)
                         replace.assert_not_called()
                     self.assertEqual(list(root.iterdir()), [destination] if exists else [])
                     if exists:
@@ -52,7 +68,7 @@
                 root = Path(temporary)
                 destination = root / "ledger.json"
                 destination.write_text('{"old": true}')
-                replace = removal.os.replace
+                replace = atomic_json.os.replace
                 candidates = []
 
                 def once(source, target):
@@ -63,8 +79,8 @@
                         raise self._windows_error(code)
                     return replace(source, target)
 
-                with patch.object(removal.os, "replace", side_effect=once), patch.object(removal.time, "sleep") as sleep:
-                    removal.write_json_atomic(destination, {"new": True})
+                with patch.object(atomic_json.os, "replace", side_effect=once), patch.object(atomic_json.time, "sleep") as sleep:
+                    atomic_json.write_json_atomic(destination, {"new": True})
                 self.assertEqual(len(candidates), 2)
                 self.assertEqual(candidates[0], candidates[1])
                 sleep.assert_called_once_with(0.05)
@@ -78,10 +94,10 @@
             original = b'{"old":true}\n'
             destination.write_bytes(original)
             error = self._windows_error(5)
-            with (patch.object(removal.os, "replace", side_effect=error) as replace,
-                  patch.object(removal.time, "sleep") as sleep):
+            with (patch.object(atomic_json.os, "replace", side_effect=error) as replace,
+                  patch.object(atomic_json.time, "sleep") as sleep):
                 with self.assertRaises(OSError) as raised:
-                    removal.write_json_atomic(destination, {"new": True})
+                    atomic_json.write_json_atomic(destination, {"new": True})
             self.assertIs(raised.exception, error)
             self.assertEqual(replace.call_count, 5)
             self.assertEqual([call.args[0] for call in sleep.call_args_list], [0.05, 0.1, 0.2, 0.4])
@@ -93,10 +109,10 @@
             with self.subTest(error=error), tempfile.TemporaryDirectory() as temporary:
                 root = Path(temporary)
                 destination = root / "ledger.json"
-                with (patch.object(removal.os, "replace", side_effect=error) as replace,
-                      patch.object(removal.time, "sleep") as sleep):
+                with (patch.object(atomic_json.os, "replace", side_effect=error) as replace,
+                      patch.object(atomic_json.time, "sleep") as sleep):
                     with self.assertRaises(OSError) as raised:
-                        removal.write_json_atomic(destination, {"new": True})
+                        atomic_json.write_json_atomic(destination, {"new": True})
                 self.assertIs(raised.exception, error)
                 replace.assert_called_once()
                 sleep.assert_not_called()
--- a/src/msplatform/adapters/simion/oa_mr_trial.py
+++ b/src/msplatform/adapters/simion/oa_mr_trial.py
@@ -2,7 +2,6 @@
 from __future__ import annotations
 import json
 import shutil
-from msplatform.execution.run_paths import project_native_run_path
 from typing import Any
 from msplatform.adapters.simion.lua_serialization import (
     _lua_vector,
@@ -70,7 +69,7 @@
 
 
 
-def write_trial_inputs(*, accelerator_pulse_mode, accelerator_pulse_requested, accelerator_pulse_time_lua, accelerator_safe_exit_only, private_scientific_event_locators, detector, endpoint_voltages, exit_plane_lua, field_lua, fly2, fly2_path, low_field_aperture, low_field_reference, mirror_voltages, p1, p1_acceptance, p1_plane, p2, phase_contract, priority_lua, prism_regions, regions, ring_voltages, runtime_fast_adjust_enable, sidecar_path, simion, stripe_biases, target_k, timeout, trajectory_profile, trajectory_recording):
+def write_trial_inputs(*, accelerator_pulse_mode, accelerator_pulse_requested, accelerator_pulse_time_lua, accelerator_safe_exit_only, private_scientific_event_locators, project_execution_path, detector, endpoint_voltages, exit_plane_lua, field_lua, fly2, fly2_path, low_field_aperture, low_field_reference, mirror_voltages, p1, p1_acceptance, p1_plane, p2, phase_contract, priority_lua, prism_regions, regions, ring_voltages, runtime_fast_adjust_enable, sidecar_path, simion, stripe_biases, target_k, timeout, trajectory_profile, trajectory_recording):
     """Write admitted scientific values into the exact native trial inputs."""
     scientific_directory = sidecar_path.parent.resolve()
     from msplatform.adapters.simion.resources import native_resource_path
@@ -91,7 +90,7 @@
     def locator_value(key, value):
         if value is None: return "nil"
         if isinstance(value,bool): return str(value).lower()
-        return json.dumps(project_native_run_path(str(value)).replace(chr(92),"/") if key in {"events_path", "trajectory_path", "csv_writer_path", "reconciliation_path"} else str(value),ensure_ascii=False)
+        return json.dumps(project_execution_path(str(value)).replace(chr(92),"/") if key in {"events_path", "trajectory_path", "csv_writer_path", "reconciliation_path"} else str(value),ensure_ascii=False)
     locator_path.write_text("return {"+",".join(key+"="+locator_value(key, value) for key,value in scientific_event_output.items())+"}\n",encoding="utf-8",newline="\n")
     sidecar = (
         "-- Generated run-local finite-3D P1/P2 voltage trial; do not edit.\n"
--- a/src/msplatform/applications/oa_mr_trial.py
+++ b/src/msplatform/applications/oa_mr_trial.py
@@ -6,6 +6,7 @@
 import argparse
 import copy
 from msplatform.execution.retention import file_record
+from msplatform.execution.run_paths import project_native_run_path
 import hashlib
 import json
 import math
@@ -1026,6 +1027,7 @@
         accelerator_pulse_time_lua=accelerator_pulse_time_lua,
         accelerator_safe_exit_only=accelerator_safe_exit_only,
         private_scientific_event_locators=private_scientific_event_locators,
+        project_execution_path=project_native_run_path,
         detector=detector,
         endpoint_voltages=endpoint_voltages,
         exit_plane_lua=exit_plane_lua,
--- a/tests/components/multi_reflection_tof/analysis/test_two_prism_simion_trial.py
+++ b/tests/components/multi_reflection_tof/analysis/test_two_prism_simion_trial.py
@@ -1123,6 +1123,7 @@
             write_trial_inputs, native_corridor_priority_lua, _single_center_source_fly2,
         )
         from msplatform.contracts.drift_phase_contract import resolve_drift_phase_contract, OPPOSITE_MIRROR_TURN
+        from msplatform.execution.run_paths import project_run_path
         phase = resolve_drift_phase_contract({"nominal": {
             "target_drift_period_ratio": 25.5, "fast_path_symmetry": OPPOSITE_MIRROR_TURN,
         }})
@@ -1130,7 +1131,9 @@
             root = Path(directory)
             result = write_trial_inputs(accelerator_pulse_mode="static", accelerator_pulse_requested=False,
                 accelerator_pulse_time_lua="", accelerator_safe_exit_only=False,
-                private_scientific_event_locators=True, detector={"box": [-1, -60, -40, 1, -50, -30]},
+                private_scientific_event_locators=True,
+                project_execution_path=lambda path: project_run_path(path, root, root / "execution-alias"),
+                detector={"box": [-1, -60, -40, 1, -50, -30]},
                 endpoint_voltages=[100, 80, 0], exit_plane_lua="", field_lua="",
                 fly2=_single_center_source_fly2(mass_th=524, charge_state=1,
                     source_slow_energy_per_charge_v=5, focus_y_mm=-55, release_z_mm=32),
@@ -1153,6 +1156,11 @@
             self.assertIn("target_half_oscillation_count = 51", controls)
             self.assertIn("accelerator_pulse_mode = 'static'", controls)
             self.assertTrue(all(path.is_file() for path in result[1:]))
+            locators = result[1].read_text(encoding="utf-8")
+            for filename in ("mrtof_events.csv", "mrtof_trajectory.csv", "scientific_event_csv.lua",
+                             "scientific_event_reconciliation.lua"):
+                self.assertIn((root / "execution-alias" / filename).as_posix(), locators)
+            self.assertEqual(result[0]["events_path"], str(root / "mrtof_events.csv"))
             self.assertIn("tob = 0", (root / "source.fly2").read_text(encoding="utf-8"))
 
     def test_runtime_fast_adjust_uses_profile_sized_accelerator_vector(self) -> None:
--- a/src/msplatform/visualization/ip_field_diagnostics.py
+++ b/src/msplatform/visualization/ip_field_diagnostics.py
@@ -1,10 +1,6 @@
 """Render admitted IP field samples and already resolved section outlines."""
-from pathlib import Path
 from typing import Any
 import numpy as np
-from msplatform.io.file_identity import file_sha256
-PRODUCER_SOURCE_PATH = Path(__file__).resolve()
-PRODUCER_SOURCE_SHA256 = file_sha256(PRODUCER_SOURCE_PATH)
 
 def build_line_figure(rows: list[dict], config: dict, kind: str) -> tuple[Any, Any]:
     """Plot actual PA potential and field samples; metal nodes are visible gaps."""
--- a/src/msplatform/applications/ip_diagnostics.py
+++ b/src/msplatform/applications/ip_diagnostics.py
@@ -19,9 +19,12 @@
 from msplatform.results.ip_continuation import native_data_directory, analysis_source_record
 from msplatform.results.ip_particle_state import particle_state_path, read_particle_state, project_event_rows
 from msplatform.results.ip_diagnostics import KIND, write_diagnostic_tables
+from msplatform.visualization import ip_field_diagnostics as _field_figures
 
 PRODUCER_SOURCE_PATH = Path(__file__).resolve()
 PRODUCER_SOURCE_SHA256 = file_sha256(PRODUCER_SOURCE_PATH)
+_VISUAL_SOURCE_PATH = Path(_field_figures.__file__).resolve()
+_VISUAL_SOURCE_SHA256 = file_sha256(_VISUAL_SOURCE_PATH)
 
 def _json(path: Path) -> dict:
     return json.loads(path.read_text(encoding="utf-8-sig"))
@@ -298,7 +301,6 @@
     relative = Path("inputs/code/src/msplatform/analysis/ip_field_diagnostics.py")
     frozen = run/relative
     frozen_hash = file_sha256(frozen) if frozen.is_file() else None
-    from msplatform.visualization import ip_field_diagnostics as visualization
     visual_relative=Path('inputs/code/src/msplatform/visualization/ip_field_diagnostics.py')
     visual_frozen=run/visual_relative
     visual_hash=file_sha256(visual_frozen) if visual_frozen.is_file() else None
@@ -309,10 +311,10 @@
             "actual_source_capture": "module_import", "frozen_source_path": relative.as_posix(),
             "frozen_source_sha256": frozen_hash,
             "matches_frozen": frozen_hash == science_sha if frozen_hash is not None else None,
-            "visualization": dict(actual_source_path=str(visualization.PRODUCER_SOURCE_PATH),
-                actual_source_sha256=visualization.PRODUCER_SOURCE_SHA256,actual_source_capture='module_import',
+            "visualization": dict(actual_source_path=str(_VISUAL_SOURCE_PATH),
+                actual_source_sha256=_VISUAL_SOURCE_SHA256,actual_source_capture='module_import',
                 frozen_source_path=visual_relative.as_posix(),frozen_source_sha256=visual_hash,
-                matches_frozen=visual_hash == visualization.PRODUCER_SOURCE_SHA256 if visual_hash is not None else None),
+                matches_frozen=visual_hash == _VISUAL_SOURCE_SHA256 if visual_hash is not None else None),
             "projection": dict(actual_source_path=str(PRODUCER_SOURCE_PATH),actual_source_sha256=PRODUCER_SOURCE_SHA256,
                 actual_source_capture='module_import',frozen_source_path=projection_relative.as_posix(),
                 frozen_source_sha256=projection_hash,matches_frozen=projection_hash == PRODUCER_SOURCE_SHA256 if projection_hash is not None else None)}
--- a/tests/components/ion_processor/test_field_diagnostics.py
+++ b/tests/components/ion_processor/test_field_diagnostics.py
@@ -4,6 +4,7 @@
 from msplatform.adapters.simion.resources import native_resource_path
 
 import copy
+import hashlib
 import csv
 import json
 import os
@@ -96,7 +97,7 @@
             science=run/'inputs/code/src/msplatform/analysis/ip_field_diagnostics.py'
             science.parent.mkdir(parents=True);science.write_bytes(b'old frozen complete field producer source')
             visual=run/'inputs/code/src/msplatform/visualization/ip_field_diagnostics.py'
-            visual.parent.mkdir(parents=True);visual.write_bytes(figures.PRODUCER_SOURCE_PATH.read_bytes())
+            visual.parent.mkdir(parents=True);visual.write_bytes(Path(figures.__file__).read_bytes())
             projection=run/'inputs/code/src/msplatform/applications/ip_diagnostics.py'
             projection.parent.mkdir(parents=True);projection.write_bytes(application.PRODUCER_SOURCE_PATH.read_bytes())
             owner=run/'run_config.json';owner.write_text('{}')
@@ -254,7 +255,11 @@
             visual.parent.mkdir(parents=True,exist_ok=True)
             visual.write_bytes(b'old independent frozen rendering bytes')
             self.assertFalse(application.producer_identity(run)['visualization']['matches_frozen'])
-            visual.write_bytes(figures.PRODUCER_SOURCE_PATH.read_bytes())
+            actual_visual = Path(figures.__file__).resolve()
+            self.assertEqual(identity['visualization']['actual_source_path'], str(actual_visual))
+            self.assertEqual(identity['visualization']['actual_source_sha256'],
+                             hashlib.sha256(actual_visual.read_bytes()).hexdigest().upper())
+            visual.write_bytes(actual_visual.read_bytes())
             self.assertTrue(application.producer_identity(run)['visualization']['matches_frozen'])
             identity=application.producer_identity(run)['projection']
             self.assertEqual(identity['actual_source_sha256'],application.PRODUCER_SOURCE_SHA256)
```
