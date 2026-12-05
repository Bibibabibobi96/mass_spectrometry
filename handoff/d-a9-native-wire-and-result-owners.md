## D: separate recorded event codecs and SIMION result assembly

Base `a9df298f82f5a4db7adbc257d334effd3063ba2a`, patch SHA-256 `6a93f81cfb492af6b8e4222cc0fea636ece52590ee963eca542ee0f1533df7dd` with trailing LF. Copy patch only, don't merge staging. Two separate groups with disjoint paths. Some MR tests share their import context with the ongoing MR scientific provider patch: preserve both changes, don't rewrite other tests. SIMION app changes are limited to `_publish_split_particle_data` seam, separate from PA/RF or native batch changes.

1. One canonical MR log parser moves from analysis to `io` for both neutral and native readers. Existing event semantics and CSV input rules unchanged; old exception for adapter→analysis removed, no alternate parser/legacy alias. 64/74 source PASS; 10 skipped due environment. Real installed wheel detached Python -I admits CRLF events and real separate completion with identical bytes/hash, rejects duplicate field; no former analysis module loaded. Actual static scope 92→91 after this independently.
2. Native adapter supplies admitted SI rows rather than a final trace result; application assembles with the existing result model, same particle constants from their canonical contract. Scoped native edges 5→0. Genuine fresh ordinary wheel with no Python source tree involved: 7/7 direct particle conversion, publication/readback and validation tests. Three old/new fixtures had 3 Parquet, HDF5 and JSON outputs all byte-identical; exact clock, signs, lack of observation and raw evidence retained. No vendor process, full gate, Windows claim or remaining boundary closure.

```diff
diff --git a/src/msplatform/adapters/simion/mr_observations.py b/src/msplatform/adapters/simion/mr_observations.py
--- a/src/msplatform/adapters/simion/mr_observations.py
+++ b/src/msplatform/adapters/simion/mr_observations.py
@@ -7,7 +7,7 @@
 from pathlib import Path
 from typing import Any
 
-from msplatform.analysis.mr_observations import LOG_REQUIRED_FIELDS, _event_error, parse_event_lines, parse_events
+from msplatform.io.mr_native_event_log import LOG_REQUIRED_FIELDS, _event_error, parse_event_lines, parse_events
 from msplatform.adapters.simion.native_completion import parse_fly_completed_line
 from msplatform.io.scientific_csv import iter_csv_rows, parse_positive_int64
 from msplatform.io.mr_batch_events import FORMAT as BATCH_FORMAT, ID_SPACE, read_batch_events
diff --git a/src/msplatform/analysis/mr_event_analysis.py b/src/msplatform/analysis/mr_event_analysis.py
--- a/src/msplatform/analysis/mr_event_analysis.py
+++ b/src/msplatform/analysis/mr_event_analysis.py
@@ -1,6 +1,7 @@
 """Analyze recorded MR-TOF SIMION events without filtering losses."""
 from __future__ import annotations
 from msplatform.analysis import mr_observations as _mrtof_observations
+from msplatform.io import mr_native_event_log as _native_event_log
 
 from collections import Counter
 import math
@@ -24,7 +25,7 @@
 
 
 def _odd_half_integer(value: object, *, minimum: float | None = None) -> bool:
-    return (_mrtof_observations._half_integer(value, minimum=minimum)
+    return (_native_event_log._half_integer(value, minimum=minimum)
             and int(round(2.0 * float(value))) % 2 == 1)
 
 
@@ -310,10 +311,10 @@
     ):
         raise ValueError("volume_particle_id_min must be a positive integer")
     errors: list[str] = []
-    if any(_mrtof_observations._event_error(event) for event in events):
+    if any(_native_event_log._event_error(event) for event in events):
         raise ValueError("invalid event payload; refusing to infer missing event fields")
     completed = completion_count if completion_count is not None else int(reported_splat_count is not None)
-    if completed != 1 or not _mrtof_observations._integer(reported_splat_count, minimum=0):
+    if completed != 1 or not _native_event_log._integer(reported_splat_count, minimum=0):
         errors.append("missing_or_multiple_fly_completion")
     if expected_particle_ids is None:
         errors.append("missing_frozen_particle_source")
@@ -349,7 +350,7 @@
     ]
     lifecycle = terminal + fallback_splats
     lifecycle_ids = {int(event["ion"]) for event in lifecycle}
-    if _mrtof_observations._integer(reported_splat_count, minimum=0) and len(lifecycle_ids) != reported_splat_count:
+    if _native_event_log._integer(reported_splat_count, minimum=0) and len(lifecycle_ids) != reported_splat_count:
         errors.append("lifecycle_count_differs_from_fly_splats")
     missing = sorted(expected - lifecycle_ids)
     if missing:
@@ -532,7 +533,7 @@
         "flight_reported_splat_count": reported_splat_count,
         "unrecorded_splat_count": (len(missing) if population_count is not None
                                    else max(0, reported_splat_count - len(lifecycle_ids))
-                                   if _mrtof_observations._integer(reported_splat_count, minimum=0) else None),
+                                   if _native_event_log._integer(reported_splat_count, minimum=0) else None),
         "splat_code_histogram": {
             str(value): splat_codes.count(value) for value in sorted(set(splat_codes))
         },
diff --git a/src/msplatform/analysis/mr_observations.py b/src/msplatform/analysis/mr_observations.py
--- a/src/msplatform/analysis/mr_observations.py
+++ b/src/msplatform/analysis/mr_observations.py
@@ -2,15 +2,12 @@
 from __future__ import annotations
 import argparse
 from collections import Counter
-from collections.abc import Iterable
 from contextlib import nullcontext
 import copy
 import csv
 import json
-from io import StringIO
 import math
 from pathlib import Path
-import re
 from statistics import mean, pstdev
 from typing import Any
 from msplatform.io.scientific_csv import iter_csv_rows
@@ -21,180 +18,6 @@
 from msplatform.contracts.particle_physics import AMU_KG as ATOMIC_MASS_KG, ELEMENTARY_CHARGE_C
 from msplatform.contracts.trajectory_recording import resolve_trajectory_recording
 from msplatform.contracts.polygon_geometry import polygon_contains, strict_polygon_hole
-
-
-EVENT = re.compile(r"^MRTOF_EVENT\s+(?P<kind>\w+)\s+(?P<fields>.*)$")
-
-
-FIELD = re.compile(r"(?P<key>[A-Za-z_]+)=(?P<value>[^\s]+)")
-
-
-REQUIRED_FIELDS = {
-    "turn": {"ion", "n", "t_us", "z_mm"},
-    "fast_turn": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "slow_turn": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm"},
-    "p1_plane": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "prism_entry": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "prism_pass": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "pre_injection_mirror_turn": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "p2_low_field_reference": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "p2_low_field_crossing": {
-        "ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us",
-        "inside_aperture", "direction_ok",
-    },
-    "pre_origin_positive_mirror_turn": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "drift_phase_origin": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "drift_phase_candidate": {"ion", "k", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "drift_phase_return": {"ion", "k", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "drift_coordinate_return": {"ion", "k_before", "fractional_k", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "target_k_phase_sample": {"ion", "k", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "prism_voltage_switch": {"ion", "electrode", "t_us", "from_v", "to_v"},
-    "post_return_mirror_turn": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "return_origin_mirror_turn": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "return_p2_entry": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "return_p2_pass": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "return_positive_mirror_turn": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "nonmirror_reversal": {
-        "ion", "direction_before", "direction_after", "t_us",
-        "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us",
-    },
-    "accelerator_launch_vz_zero": {
-        "ion", "direction_before", "direction_after", "t_us",
-        "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us",
-    },
-    "return_p1_entry": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "return_p1_pass": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "slow_coordinate_y0": {"ion", "n", "direction_y", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "central_plane": {"ion", "n", "t_us", "x_mm", "y_mm"},
-    "central_plane_directional": {"ion", "n", "direction_z", "t_us", "x_mm", "y_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "detector": {"ion", "t_us", "x_mm", "y_mm", "z_mm"},
-    "detector_plane": {"ion", "direction_z", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
-    "observation_candidate": {"ion", "field", "status", "reason", "t_us"},
-    "instance_transition": {"ion", "t_us", "instance", "x_mm", "y_mm", "z_mm"},
-    "accelerator_pulse_off": {
-        "ion", "t_us", "from_instance", "to_instance", "x_mm", "y_mm", "z_mm",
-    },
-    "accelerator_safe_exit": {
-        "ion", "t_us", "from_instance", "to_instance", "x_mm", "y_mm", "z_mm",
-        "vx_mm_us", "vy_mm_us", "vz_mm_us",
-    },
-    "accelerator_geometric_exit": {
-        "ion", "localization", "t_us", "x_mm", "y_mm", "z_mm",
-        "vx_mm_us", "vy_mm_us", "vz_mm_us",
-    },
-    "accelerator_reentry": {
-        "ion", "t_us", "instance", "x_mm", "y_mm", "z_mm",
-        "vx_mm_us", "vy_mm_us", "vz_mm_us",
-    },
-    "accelerator_global_pulse_applied": {
-        "ion", "t_us", "scheduled_t_us", "instance", "x_mm", "y_mm", "z_mm", "trigger",
-    },
-    "local_field_handoff": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us", "to_instance"},
-    "target_k": {"ion", "k", "t_us", "x_mm", "y_mm", "z_mm"},
-    "splat": {"ion", "code", "t_us", "turns"},
-    "terminal": {"ion", "splat", "t_us", "turns"},
-}
-
-
-LOG_REQUIRED_FIELDS = {
-    **REQUIRED_FIELDS,
-    "terminal": REQUIRED_FIELDS["terminal"] | {
-        "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us", "central_crossings",
-    },
-    "splat": REQUIRED_FIELDS["splat"] | {"x_mm", "y_mm", "z_mm", "central_crossings"},
-}
-
-
-def _integer(value: object, *, minimum: int | None = None) -> bool:
-    return (type(value) in (int, float) and math.isfinite(value)
-            and int(value) == value and (minimum is None or value >= minimum))
-
-
-def _half_integer(value: object, *, minimum: float | None = None) -> bool:
-    return (type(value) in (int, float) and math.isfinite(value)
-            and int(round(2.0 * value)) == 2.0 * value
-            and (minimum is None or value >= minimum))
-
-
-def _event_error(event: dict[str, Any]) -> str | None:
-    kind = event.get("kind")
-    if kind not in REQUIRED_FIELDS or not REQUIRED_FIELDS[kind] <= event.keys():
-        return "unknown_event_or_missing_fields"
-    string_fields = {
-        "name", "region", "face", "trigger", "termination_kind", "reason", "localization",
-        "field", "status",
-    }
-    if any(type(value) not in (float, int) or not math.isfinite(value)
-           for key, value in event.items()
-           if key not in {"kind", *string_fields}):
-        return "nonfinite_or_nonnumeric_event_field"
-    for key in string_fields:
-        if key in event and (not isinstance(event[key], str) or not event[key]):
-            return "invalid_event_identity"
-    if kind == "observation_candidate":
-        dispositions = {
-            "rejected": "terminal_precedes_candidate_event",
-            "unknown": "terminal_precedes_candidate_interval_end",
-        }
-        if (event["field"] not in REQUIRED_FIELDS or event["field"] == kind
-                or dispositions.get(event["status"]) != event["reason"]):
-            return "invalid_observation_candidate_disposition"
-    if not _integer(event["ion"], minimum=1) or event["t_us"] < 0:
-        return "invalid_particle_id_or_time"
-    for key in (
-        "turns", "central_crossings", "n", "half_cycles", "electrode", "to_instance",
-        "inside_aperture", "direction_ok",
-    ):
-        if key in event and not _integer(event[key], minimum=0):
-            return "invalid_event_counter"
-    for key in ("inside_aperture", "direction_ok"):
-        if key in event and event[key] not in (0, 1):
-            return "invalid_boolean_flag"
-    for key in ("k", "k_before"):
-        if key in event and not _half_integer(event[key], minimum=0):
-            return "invalid_event_phase_ratio"
-    for key in ("instance", "from_instance", "to_instance"):
-        if key in event and not _integer(event[key], minimum=0):
-            return "invalid_instance_number"
-    for key in ("splat", "code"):
-        if key in event and not _integer(event[key]):
-            return "invalid_splat_code"
-    for key in ("direction", "direction_y", "direction_z", "direction_before", "direction_after"):
-        if key in event and event[key] not in (-1, 1):
-            return "invalid_direction_sign"
-    return None
-
-
-def parse_events(text: str) -> list[dict[str, Any]]:
-    """Read only explicitly emitted Candidate events from a SIMION log."""
-    return parse_event_lines(StringIO(text))
-
-
-def parse_event_lines(lines: Iterable[str]) -> list[dict[str, Any]]:
-    """Legacy stdout adapter; each input line is consumed once."""
-    events: list[dict[str, Any]] = []
-    for line_number, line in enumerate(lines, 1):
-        match = EVENT.match(line.strip())
-        if not match:
-            continue
-        event: dict[str, Any] = {"kind": match.group("kind")}
-        for token in match.group("fields").split():
-            field = FIELD.fullmatch(token)
-            if field is None or field.group("key") in event:
-                raise ValueError(f"malformed or duplicate event field at line {line_number}")
-            value = field.group("value")
-            try:
-                event[field.group("key")] = float(value)
-            except ValueError:
-                event[field.group("key")] = value
-        error = _event_error(event)
-        if not error and not LOG_REQUIRED_FIELDS[event["kind"]] <= event.keys():
-            error = "incomplete_log_event"
-        if error:
-            raise ValueError(f"{error} at line {line_number}")
-        events.append(event)
-    return events
-
 
 
 def _linear_correlation(xs: list[float], ys: list[float]) -> float | None:
diff --git a/src/msplatform/analysis/mr_timestep_convergence.py b/src/msplatform/analysis/mr_timestep_convergence.py
--- a/src/msplatform/analysis/mr_timestep_convergence.py
+++ b/src/msplatform/analysis/mr_timestep_convergence.py
@@ -5,7 +5,7 @@
 import math
 from typing import Any
 from msplatform.contracts.machine_contracts import ModelContractError
-from msplatform.analysis.mr_observations import parse_events
+from msplatform.io.mr_native_event_log import parse_events
 
 _EVENTS = ("drift_phase_return", "return_positive_mirror_turn", "detector")
 _STATE_FIELDS = ("t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
diff --git a/src/msplatform/applications/mr_workpoint_observation.py b/src/msplatform/applications/mr_workpoint_observation.py
--- a/src/msplatform/applications/mr_workpoint_observation.py
+++ b/src/msplatform/applications/mr_workpoint_observation.py
@@ -341,7 +341,7 @@
     if len(logs) > 1:
         raise ModelContractError("trial binds duplicate centre flight logs")
     if logs and record_path(logs[0], base_dir=manifest_path.parent).exists():
-        from msplatform.analysis.mr_observations import parse_events
+        from msplatform.io.mr_native_event_log import parse_events
         from msplatform.assembly.models.oa_mr_observations import _first_slow_turn_signature
         verify_record("first slow-turn source log", logs[0], base_dir=manifest_path.parent)
         events = parse_events(record_path(logs[0], base_dir=manifest_path.parent).read_text(encoding="utf-8"))
diff --git a/src/msplatform/results/mr_interface_energy.py b/src/msplatform/results/mr_interface_energy.py
--- a/src/msplatform/results/mr_interface_energy.py
+++ b/src/msplatform/results/mr_interface_energy.py
@@ -9,7 +9,7 @@
 from typing import Any
 
 from msplatform.results.mr_bunch_source import read_bunch_source_state_table
-from msplatform.analysis.mr_observations import parse_events
+from msplatform.io.mr_native_event_log import parse_events
 from msplatform.analysis.particle_census import partition_cohort
 from msplatform.assembly.ip_mr_connection import validate_component_exit_binding
 from msplatform.contracts.particle_physics import kinetic_energy_ev
diff --git a/tests/components/multi_reflection_tof/analysis/test_bunch_source_and_schedule.py b/tests/components/multi_reflection_tof/analysis/test_bunch_source_and_schedule.py
--- a/tests/components/multi_reflection_tof/analysis/test_bunch_source_and_schedule.py
+++ b/tests/components/multi_reflection_tof/analysis/test_bunch_source_and_schedule.py
@@ -22,7 +22,7 @@
 from msplatform.inputs.mr_physical_model import read_current_physical_model
 from msplatform.contracts.machine_contracts import ModelContractError
 from msplatform.components.multi_reflection_tof.physical_model import derive_two_zone_placement
-from msplatform.analysis.mr_observations import parse_events
+from msplatform.io.mr_native_event_log import parse_events
 
 
 def _states(count: int, mother: int = 1000):
diff --git a/tests/components/multi_reflection_tof/analysis/test_mr_transport_physics.py b/tests/components/multi_reflection_tof/analysis/test_mr_transport_physics.py
--- a/tests/components/multi_reflection_tof/analysis/test_mr_transport_physics.py
+++ b/tests/components/multi_reflection_tof/analysis/test_mr_transport_physics.py
@@ -32,7 +32,7 @@
     resolve_geometry,
 )
 from msplatform.analysis.mr_event_analysis import summarize_events
-from msplatform.analysis.mr_observations import parse_events
+from msplatform.io.mr_native_event_log import parse_events
 from tests.components.multi_reflection_tof.test_support.cad_pose_contract import (
     load_cad_pose_contract,
     project_to_source,
diff --git a/tests/components/multi_reflection_tof/analysis/test_mrtof_batch_flight.py b/tests/components/multi_reflection_tof/analysis/test_mrtof_batch_flight.py
--- a/tests/components/multi_reflection_tof/analysis/test_mrtof_batch_flight.py
+++ b/tests/components/multi_reflection_tof/analysis/test_mrtof_batch_flight.py
@@ -15,7 +15,7 @@
 from msplatform.applications.mr_batch_events import (
     merge_rebased_event_logs,
 )
-from msplatform.analysis.mr_observations import parse_events
+from msplatform.io.mr_native_event_log import parse_events
 from msplatform.execution.simion_dispatch import plan_adaptive_followup, plan_simion_dispatch
 
 
diff --git a/tests/components/multi_reflection_tof/analysis/test_recorded_joint_diagnostics.py b/tests/components/multi_reflection_tof/analysis/test_recorded_joint_diagnostics.py
--- a/tests/components/multi_reflection_tof/analysis/test_recorded_joint_diagnostics.py
+++ b/tests/components/multi_reflection_tof/analysis/test_recorded_joint_diagnostics.py
@@ -628,7 +628,7 @@
 
     def _structured_trajectory_receipt(self, *, typed):
         """Construct sealed measured-source inputs, not a new legacy batch run."""
-        from msplatform.analysis.mr_observations import parse_events
+        from msplatform.io.mr_native_event_log import parse_events
         from msplatform.io.mr_batch_trajectory import COLUMNS, write_trajectory
 
         pairs = self._prepare_completed_source_batches()
@@ -753,7 +753,7 @@
                      for line in self.original_lines if f"ion={particle} " in line]
             log.write_text("\n".join(lines)+"\nstatus,Fly completed. 1 splats\n")
             if structured:
-                from msplatform.analysis.mr_observations import parse_events
+                from msplatform.io.mr_native_event_log import parse_events
                 events = parse_events(log.read_text())
                 event_path, trajectory_path = directory / "events.csv", directory / "trajectory.csv"
                 columns = list(dict.fromkeys(key for event in events for key in event))
diff --git a/tests/components/multi_reflection_tof/analysis/test_scientific_event_io.py b/tests/components/multi_reflection_tof/analysis/test_scientific_event_io.py
--- a/tests/components/multi_reflection_tof/analysis/test_scientific_event_io.py
+++ b/tests/components/multi_reflection_tof/analysis/test_scientific_event_io.py
@@ -1,6 +1,6 @@
 """Structured scientific output and explicit legacy adapters; no solver required."""
 import msplatform.applications.oa_mr_timing as _oa_owner_applications_oa_mr_timing
-from msplatform.analysis import mr_observations as _mrtof_observations
+from msplatform.io.mr_native_event_log import parse_events
 from msplatform.adapters.simion import mr_observations as _native_observations
 from msplatform.adapters.simion.mr_observations import read_scientific_events
 import csv
@@ -254,7 +254,7 @@
             trial_path = arguments['pilot_trial_receipt_path']
             trial = json.loads(trial_path.read_text())
             log = arguments['pilot_log_path']
-            rows = _mrtof_observations.parse_events(log.read_text())
+            rows = parse_events(log.read_text())
             events = log.with_suffix('.csv')
             with events.open('w', newline='') as stream:
                 writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
@@ -290,7 +290,7 @@
             text = 'MRTOF_EVENT terminal ion=1 splat=0 instance=1 volts=0 t_us=7 x_mm=0 y_mm=0 z_mm=0 vx_mm_us=0 vy_mm_us=0 vz_mm_us=1 turns=0 central_crossings=0\nMRTOF_TRAJECTORY ion=1 phase=terminal t_us=7 x_mm=0 y_mm=0 z_mm=0 vx_mm_us=0 vy_mm_us=0 vz_mm_us=1\nstatus,Fly completed. 1 splats\n'
             legacy.write_text(text)
             log.write_text('status,Fly completed. 1 splats\n')
-            rows = _mrtof_observations.parse_events(text)
+            rows = parse_events(text)
             with events.open('w', newline='') as stream:
                 writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                 writer.writeheader()
@@ -436,7 +436,7 @@
         with tempfile.TemporaryDirectory() as directory:
             log = Path(directory) / 'native.log'
             log.write_text(text)
-            original = _mrtof_observations.parse_events(text)
+            original = parse_events(text)
             eventfile = Path(directory) / 'events.csv'
             with eventfile.open('w', newline='') as handle:
                 writer = csv.DictWriter(handle, fieldnames=list(original[0]))
diff --git a/tests/components/multi_reflection_tof/analysis/test_simion_event_analysis.py b/tests/components/multi_reflection_tof/analysis/test_simion_event_analysis.py
--- a/tests/components/multi_reflection_tof/analysis/test_simion_event_analysis.py
+++ b/tests/components/multi_reflection_tof/analysis/test_simion_event_analysis.py
@@ -19,7 +19,8 @@
 from msplatform.analysis.mr_event_analysis import _mirrored_branch_turn_diagnostics, summarize_events
 from msplatform.applications.mr_event_report import write_recorded_event_report
 from msplatform.results.mr_event_source import SOURCE_COUNT_KEYS, load_particle_source
-from msplatform.analysis.mr_observations import collision_diagnostics, parse_events
+from msplatform.analysis.mr_observations import collision_diagnostics
+from msplatform.io.mr_native_event_log import parse_events
 from msplatform.adapters.simion.resources import native_resource_path
 
 
@@ -1172,7 +1173,7 @@
                 cwd=root, capture_output=True, text=True, timeout=30, check=False,
             )
             self.assertNotEqual(retired.returncode, 0)
-            self.assertIn("No module named msplatform.backends.simion.mr_event_analysis", retired.stderr)
+            self.assertIn("No module named 'msplatform.backends'", retired.stderr)
             self.assertEqual(output.read_bytes(), original)
 
     def test_recorded_report_cli_rejects_input_aliases_and_preserves_original_bytes(self):
diff --git a/tests/components/multi_reflection_tof/analysis/test_source_z_energy_timing_diagnostic.py b/tests/components/multi_reflection_tof/analysis/test_source_z_energy_timing_diagnostic.py
--- a/tests/components/multi_reflection_tof/analysis/test_source_z_energy_timing_diagnostic.py
+++ b/tests/components/multi_reflection_tof/analysis/test_source_z_energy_timing_diagnostic.py
@@ -488,7 +488,7 @@
             self.assertEqual(before, {path: path.read_bytes() for path in root.rglob("*") if path.is_file()})
 
     def test_multiple_slow_energy_responses_reuse_triplets_without_legacy_changes(self) -> None:
-        from msplatform.analysis.mr_observations import parse_events
+        from msplatform.io.mr_native_event_log import parse_events
 
         with tempfile.TemporaryDirectory() as directory:
             run = _fixture(Path(directory), detector_hit_ids={1, 2, 3, 4})
diff --git a/tests/components/multi_reflection_tof/analysis/test_two_prism_simion_trial.py b/tests/components/multi_reflection_tof/analysis/test_two_prism_simion_trial.py
--- a/tests/components/multi_reflection_tof/analysis/test_two_prism_simion_trial.py
+++ b/tests/components/multi_reflection_tof/analysis/test_two_prism_simion_trial.py
@@ -48,7 +48,7 @@
 from msplatform.applications.mr_bunch_source import (
     materialize_bunch_source,
 )
-from msplatform.analysis.mr_observations import parse_events
+from msplatform.io.mr_native_event_log import parse_events
 from msplatform.assembly.models.oa_mr_flight import _accelerator_energy_binding, _accelerator_ring_voltages, _apply_trajectory_step_scale, _mirror_regions, _seed_theory_provenance, _single_center_source_state, _p2_handoff_targets, _provider_exit_energy_contract
 from msplatform.applications.oa_mr_trial import _accelerator_geometric_exit_reference, _accelerator_safe_exit_observation, _load_frozen_accelerator_pulse_schedule, _resolve_trial_geometry, _schema5_native_source_state, _source_transverse_reference, analyze_trial
 from msplatform.applications.oa_mr_trial import _accelerator_geometric_exit_validation
diff --git a/tests/contracts/test_scientific_core_boundaries.py b/tests/contracts/test_scientific_core_boundaries.py
--- a/tests/contracts/test_scientific_core_boundaries.py
+++ b/tests/contracts/test_scientific_core_boundaries.py
@@ -219,9 +219,6 @@
         if source_module == "msplatform.adapters.simion.terminal_recording" and _named_import_edge(target, {
                 "results.terminal_facts": {"CLOCKS", "COORDINATES", "EVENTS", "UNITS", "attach_terminal_facts",
                                            "validate_terminal_snapshot"}}):
-            return None
-        if source_module == "msplatform.adapters.simion.mr_observations" and _named_import_edge(target, {
-                "analysis.mr_observations": {"LOG_REQUIRED_FIELDS", "_event_error", "parse_event_lines"}}):
             return None
         if (len(parts) > 1 and source_domain in {"applications", "compute", "adapters", "inputs"}
                 and parts[1] in {"backends", "workflows"}):
diff --git a/src/msplatform/io/mr_native_event_log.py b/src/msplatform/io/mr_native_event_log.py
new file mode 100644
--- /dev/null
+++ b/src/msplatform/io/mr_native_event_log.py
@@ -0,0 +1,181 @@
+"""Canonical decoding of explicitly recorded MR native event lines."""
+from __future__ import annotations
+
+from collections.abc import Iterable
+from io import StringIO
+import math
+import re
+from typing import Any
+
+
+EVENT = re.compile(r"^MRTOF_EVENT\s+(?P<kind>\w+)\s+(?P<fields>.*)$")
+
+
+FIELD = re.compile(r"(?P<key>[A-Za-z_]+)=(?P<value>[^\s]+)")
+
+
+REQUIRED_FIELDS = {
+    "turn": {"ion", "n", "t_us", "z_mm"},
+    "fast_turn": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "slow_turn": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm"},
+    "p1_plane": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "prism_entry": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "prism_pass": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "pre_injection_mirror_turn": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "p2_low_field_reference": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "p2_low_field_crossing": {
+        "ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us",
+        "inside_aperture", "direction_ok",
+    },
+    "pre_origin_positive_mirror_turn": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "drift_phase_origin": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "drift_phase_candidate": {"ion", "k", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "drift_phase_return": {"ion", "k", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "drift_coordinate_return": {"ion", "k_before", "fractional_k", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "target_k_phase_sample": {"ion", "k", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "prism_voltage_switch": {"ion", "electrode", "t_us", "from_v", "to_v"},
+    "post_return_mirror_turn": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "return_origin_mirror_turn": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "return_p2_entry": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "return_p2_pass": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "return_positive_mirror_turn": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "nonmirror_reversal": {
+        "ion", "direction_before", "direction_after", "t_us",
+        "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us",
+    },
+    "accelerator_launch_vz_zero": {
+        "ion", "direction_before", "direction_after", "t_us",
+        "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us",
+    },
+    "return_p1_entry": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "return_p1_pass": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "slow_coordinate_y0": {"ion", "n", "direction_y", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "central_plane": {"ion", "n", "t_us", "x_mm", "y_mm"},
+    "central_plane_directional": {"ion", "n", "direction_z", "t_us", "x_mm", "y_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "detector": {"ion", "t_us", "x_mm", "y_mm", "z_mm"},
+    "detector_plane": {"ion", "direction_z", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
+    "observation_candidate": {"ion", "field", "status", "reason", "t_us"},
+    "instance_transition": {"ion", "t_us", "instance", "x_mm", "y_mm", "z_mm"},
+    "accelerator_pulse_off": {
+        "ion", "t_us", "from_instance", "to_instance", "x_mm", "y_mm", "z_mm",
+    },
+    "accelerator_safe_exit": {
+        "ion", "t_us", "from_instance", "to_instance", "x_mm", "y_mm", "z_mm",
+        "vx_mm_us", "vy_mm_us", "vz_mm_us",
+    },
+    "accelerator_geometric_exit": {
+        "ion", "localization", "t_us", "x_mm", "y_mm", "z_mm",
+        "vx_mm_us", "vy_mm_us", "vz_mm_us",
+    },
+    "accelerator_reentry": {
+        "ion", "t_us", "instance", "x_mm", "y_mm", "z_mm",
+        "vx_mm_us", "vy_mm_us", "vz_mm_us",
+    },
+    "accelerator_global_pulse_applied": {
+        "ion", "t_us", "scheduled_t_us", "instance", "x_mm", "y_mm", "z_mm", "trigger",
+    },
+    "local_field_handoff": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us", "to_instance"},
+    "target_k": {"ion", "k", "t_us", "x_mm", "y_mm", "z_mm"},
+    "splat": {"ion", "code", "t_us", "turns"},
+    "terminal": {"ion", "splat", "t_us", "turns"},
+}
+
+
+LOG_REQUIRED_FIELDS = {
+    **REQUIRED_FIELDS,
+    "terminal": REQUIRED_FIELDS["terminal"] | {
+        "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us", "central_crossings",
+    },
+    "splat": REQUIRED_FIELDS["splat"] | {"x_mm", "y_mm", "z_mm", "central_crossings"},
+}
+
+
+def _integer(value: object, *, minimum: int | None = None) -> bool:
+    return (type(value) in (int, float) and math.isfinite(value)
+            and int(value) == value and (minimum is None or value >= minimum))
+
+
+def _half_integer(value: object, *, minimum: float | None = None) -> bool:
+    return (type(value) in (int, float) and math.isfinite(value)
+            and int(round(2.0 * value)) == 2.0 * value
+            and (minimum is None or value >= minimum))
+
+
+def _event_error(event: dict[str, Any]) -> str | None:
+    kind = event.get("kind")
+    if kind not in REQUIRED_FIELDS or not REQUIRED_FIELDS[kind] <= event.keys():
+        return "unknown_event_or_missing_fields"
+    string_fields = {
+        "name", "region", "face", "trigger", "termination_kind", "reason", "localization",
+        "field", "status",
+    }
+    if any(type(value) not in (float, int) or not math.isfinite(value)
+           for key, value in event.items()
+           if key not in {"kind", *string_fields}):
+        return "nonfinite_or_nonnumeric_event_field"
+    for key in string_fields:
+        if key in event and (not isinstance(event[key], str) or not event[key]):
+            return "invalid_event_identity"
+    if kind == "observation_candidate":
+        dispositions = {
+            "rejected": "terminal_precedes_candidate_event",
+            "unknown": "terminal_precedes_candidate_interval_end",
+        }
+        if (event["field"] not in REQUIRED_FIELDS or event["field"] == kind
+                or dispositions.get(event["status"]) != event["reason"]):
+            return "invalid_observation_candidate_disposition"
+    if not _integer(event["ion"], minimum=1) or event["t_us"] < 0:
+        return "invalid_particle_id_or_time"
+    for key in (
+        "turns", "central_crossings", "n", "half_cycles", "electrode", "to_instance",
+        "inside_aperture", "direction_ok",
+    ):
+        if key in event and not _integer(event[key], minimum=0):
+            return "invalid_event_counter"
+    for key in ("inside_aperture", "direction_ok"):
+        if key in event and event[key] not in (0, 1):
+            return "invalid_boolean_flag"
+    for key in ("k", "k_before"):
+        if key in event and not _half_integer(event[key], minimum=0):
+            return "invalid_event_phase_ratio"
+    for key in ("instance", "from_instance", "to_instance"):
+        if key in event and not _integer(event[key], minimum=0):
+            return "invalid_instance_number"
+    for key in ("splat", "code"):
+        if key in event and not _integer(event[key]):
+            return "invalid_splat_code"
+    for key in ("direction", "direction_y", "direction_z", "direction_before", "direction_after"):
+        if key in event and event[key] not in (-1, 1):
+            return "invalid_direction_sign"
+    return None
+
+
+def parse_events(text: str) -> list[dict[str, Any]]:
+    """Read explicitly emitted MR events from an already recorded SIMION log."""
+    return parse_event_lines(StringIO(text))
+
+
+def parse_event_lines(lines: Iterable[str]) -> list[dict[str, Any]]:
+    """Legacy stdout adapter; each input line is consumed once."""
+    events: list[dict[str, Any]] = []
+    for line_number, line in enumerate(lines, 1):
+        match = EVENT.match(line.strip())
+        if not match:
+            continue
+        event: dict[str, Any] = {"kind": match.group("kind")}
+        for token in match.group("fields").split():
+            field = FIELD.fullmatch(token)
+            if field is None or field.group("key") in event:
+                raise ValueError(f"malformed or duplicate event field at line {line_number}")
+            value = field.group("value")
+            try:
+                event[field.group("key")] = float(value)
+            except ValueError:
+                event[field.group("key")] = value
+        error = _event_error(event)
+        if not error and not LOG_REQUIRED_FIELDS[event["kind"]] <= event.keys():
+            error = "incomplete_log_event"
+        if error:
+            raise ValueError(f"{error} at line {line_number}")
+        events.append(event)
+    return events
diff --git a/src/msplatform/adapters/simion/particle_data.py b/src/msplatform/adapters/simion/particle_data.py
index a571e13d7b79934630823d0782ef546e678d4b65..80a5cfd242c362d2631033dc2ab66bca918b3a3e 100644
--- a/src/msplatform/adapters/simion/particle_data.py
+++ b/src/msplatform/adapters/simion/particle_data.py
@@ -3,11 +3,25 @@
 
 import math
 from collections.abc import Mapping, Sequence
+from dataclasses import dataclass
 from typing import Any
 
+from msplatform.contracts.particle_physics import CONSTANTS
 from msplatform.contracts.particle_state import binary64_serialization_close
-from msplatform.physics import CONSTANTS
-from msplatform.results.model import TraceResult, _trace_result_from_recorded_si
+
+
+@dataclass(frozen=True)
+class NativeParticleRows:
+    """Admitted SI observations and coverage facts, before result publication."""
+
+    initial_rows: list[dict[str, Any]]
+    terminal_rows: list[dict[str, Any]]
+    event_rows: list[dict[str, Any]]
+    sample_rows: list[tuple[int, list[float], list[float], float]]
+    particle_ids: list[int]
+    detector_requested: bool
+    missing_detector: list[int]
+    detector_records_present: bool
 
 
 def _unique(rows: Sequence[Mapping[str, Any]], label: str) -> dict[int, Mapping[str, Any]]:
@@ -47,10 +61,10 @@
                 backend_version=backend_version, native_termination_code=None, native_entity_id=None, detail=None)
 
 
-def adapt_native_results(source_rows: Mapping[int, Mapping[str, Any]], collection: Mapping[str, Any], *,
-                         backend_version: str, observation_bindings: Mapping[str, Mapping[str, Any]],
-                         observation_times_us: Sequence[float], constants: Mapping[str, Any],
-                         detector_instance: int | None) -> TraceResult:
+def collect_native_particle_rows(source_rows: Mapping[int, Mapping[str, Any]], collection: Mapping[str, Any], *,
+                                 backend_version: str, observation_bindings: Mapping[str, Mapping[str, Any]],
+                                 observation_times_us: Sequence[float], constants: Mapping[str, Any],
+                                 detector_instance: int | None) -> NativeParticleRows:
     """Adapt collector-verified primary births and actual native 6D records.
 
     Each plane ID is explicitly bound to component/surface/electrode and kind;
@@ -176,6 +190,5 @@
                 if key not in samples:
                     raise ValueError('selected native trajectory observation is missing')
                 sample_rows.append((pid, *_coordinates(samples[key])))
-    return _trace_result_from_recorded_si(initial_rows, terminal_rows, event_rows, sample_rows,
-        ids=ids, detector_requested=detector_requested, missing_detector=missing_detector,
-        detector_records_present=detector_records_present)
+    return NativeParticleRows(initial_rows, terminal_rows, event_rows, sample_rows,
+        ids, detector_requested, missing_detector, detector_records_present)
diff --git a/src/msplatform/applications/simion_tracing_execution.py b/src/msplatform/applications/simion_tracing_execution.py
index 10ab76b716ed06007f8dfead087a39b909e9af7c..0f1205e6cb5555b83d3272a38d333c52dd78532a 100644
--- a/src/msplatform/applications/simion_tracing_execution.py
+++ b/src/msplatform/applications/simion_tracing_execution.py
@@ -10,7 +10,7 @@
 import copy
 import json
 from pathlib import Path
-from typing import Callable, Mapping
+from typing import Any, Callable, Mapping, Sequence
 
 from msplatform.execution.executable_identity import windows_binary_version
 from msplatform.adapters.simion.prepared_model import require_prepared_model, model_geometry
@@ -340,11 +340,26 @@
         tracing_identity=tracing_identity, recovery_preparer=recovery_preparer, scalar_field_basis=scalar_field_basis,expected_scalar_basis=expected_scalar_basis, scalar_basis_admission=scalar_basis_admission, neutral_source_resolver=neutral_source_resolver, neutral_field_admission=neutral_field_admission, source_records_protector=source_records_protector, birth_authority_validator=birth_authority_validator, discovery_resolver=discovery_resolver, ip_mr_field_admission=ip_mr_field_admission, ip_mr_field_protection=ip_mr_field_protection)
 
 
+def adapt_native_results(source_rows: Mapping[int, Mapping[str, Any]], collection: Mapping[str, Any], *,
+                         backend_version: str, observation_bindings: Mapping[str, Mapping[str, Any]],
+                         observation_times_us: Sequence[float], constants: Mapping[str, Any],
+                         detector_instance: int | None):
+    """Assemble admitted SIMION observations into the shared TraceResult."""
+    from msplatform.adapters.simion.particle_data import collect_native_particle_rows
+    from msplatform.results.model import _trace_result_from_recorded_si
+
+    rows = collect_native_particle_rows(source_rows, collection, backend_version=backend_version,
+        observation_bindings=observation_bindings, observation_times_us=observation_times_us,
+        constants=constants, detector_instance=detector_instance)
+    return _trace_result_from_recorded_si(rows.initial_rows, rows.terminal_rows, rows.event_rows, rows.sample_rows,
+        ids=rows.particle_ids, detector_requested=rows.detector_requested, missing_detector=rows.missing_detector,
+        detector_records_present=rows.detector_records_present)
+
+
 def _publish_split_particle_data(session, plan, collection, geometry, document, executable_identity, records, *, recovery=None):
     from msplatform.io.manifest_records import file_record
     from msplatform.physics import CONSTANTS
     from msplatform.results.particle_data import read_particle_data, write_particle_data
-    from msplatform.adapters.simion.particle_data import adapt_native_results
     if plan['expected_operation_ids']:
         version = windows_binary_version(session.context.tools.get('simion'))
         binary = file_record(Path(session.context.tools['simion']), 'solver_native_binary')
diff --git a/tests/contracts/test_mass_scan.py b/tests/contracts/test_mass_scan.py
index 9ff07019b8ecfb1c26f6b341515355c33f642cf2..1c1bb263ff3241a68611f7a72f307ea92df5fd57 100644
--- a/tests/contracts/test_mass_scan.py
+++ b/tests/contracts/test_mass_scan.py
@@ -7,7 +7,7 @@
 
 from tests.particle_release.test_mt19937_disk_cone_rf_phase import _spec
 from tests.contracts import test_simion_particle_data as particle_fixture
-from msplatform.adapters.simion.particle_data import adapt_native_results
+from msplatform.applications.simion_tracing_execution import adapt_native_results
 from msplatform.physics import CONSTANTS
 from tests.contracts.test_support.species import fixture_ion_species
 from msplatform.results.particle_data import read_particle_data, write_particle_data
diff --git a/tests/contracts/test_oa_focus_callback.py b/tests/contracts/test_oa_focus_callback.py
index 1d455d4f9dadb648ac29d8a41f54c4800d254ff7..8fafeed10a2abba5f5cf88b581a2d1e4c0c41ca1 100644
--- a/tests/contracts/test_oa_focus_callback.py
+++ b/tests/contracts/test_oa_focus_callback.py
@@ -288,7 +288,7 @@
                         source_row_range=[1,1],expected_particle_ids=[state['particle_id']],build_metadata=controls['build_metadata'])])
             from msplatform.adapters.simion.terminal_recording import attach_terminal_evidence
             attach_terminal_evidence(collected, [log], [dict(expected_particle_ids=[state['particle_id']],build_metadata=controls['build_metadata'])])
-            from msplatform.adapters.simion.particle_data import adapt_native_results
+            from msplatform.applications.simion_tracing_execution import adapt_native_results
             from msplatform.physics import CONSTANTS
             bindings={name:dict(component_id='two',surface_id=name,electrode_id=None,kind='observation') for name in ('oa_focus_exit','oa_focus_plane')}
             result_si=adapt_native_results({state['particle_id']:state},collected,backend_version='inert_fixture',
diff --git a/tests/contracts/test_simion_particle_data.py b/tests/contracts/test_simion_particle_data.py
index f737f0b1431df928b404832c65095d3d93064e96..5bfcd801ec09d3d06d848aecac43eacc2d84cf3b 100644
--- a/tests/contracts/test_simion_particle_data.py
+++ b/tests/contracts/test_simion_particle_data.py
@@ -7,7 +7,7 @@
 from unittest.mock import patch
 
 from msplatform.adapters.simion.tracing_collection import read_native_events
-from msplatform.adapters.simion.particle_data import adapt_native_results
+from msplatform.applications.simion_tracing_execution import adapt_native_results
 from tests.contracts.test_support.species import fixture_ion_species, fixture_ion_species_from_amu
 from msplatform.results.particle_data import read_particle_data, write_particle_data, summarize_particle_data
 from msplatform.physics import CONSTANTS
@@ -85,6 +85,28 @@
         bindings = dict(d=dict(component_id='tof', surface_id='detector', electrode_id=None, kind='detector'))
         return source, collection, bindings
 
+    def test_adapter_returns_unpublished_records_and_uses_one_constant_authority(self):
+        from msplatform.adapters.simion.particle_data import collect_native_particle_rows
+        from msplatform.contracts.particle_physics import CONSTANTS as AUTHORITATIVE_CONSTANTS
+
+        self.assertIs(CONSTANTS, AUTHORITATIVE_CONSTANTS)
+        source, collection, bindings = self.collected_fixture()
+        source[91]['charge_state'] = -1
+        options = dict(backend_version='SIMION 8.2', observation_bindings=bindings,
+            observation_times_us=[1.5], constants=AUTHORITATIVE_CONSTANTS, detector_instance=4)
+        rows = collect_native_particle_rows(source, collection, **options)
+        self.assertEqual(rows.particle_ids, [91, 7, 103])
+        self.assertEqual(rows.initial_rows[0]['charge_c'], -AUTHORITATIVE_CONSTANTS['elementary_charge_c'])
+        self.assertIsNone(rows.event_rows[0]['electrode_id'])
+        self.assertEqual(rows.terminal_rows[1]['physical_outcome'], 'unknown')
+        self.assertEqual([row[-1] for row in rows.sample_rows], [1.5e-6] * 3)
+        with self.assertRaisesRegex(ValueError, 'explicitly frozen supported constant set'):
+            collect_native_particle_rows(source, collection,
+                **{**options, 'constants': {**AUTHORITATIVE_CONSTANTS, 'elementary_charge_c': 1.0}})
+        with self.assertRaisesRegex(ValueError, 'explicitly frozen supported constant set'):
+            adapt_native_results(source, collection,
+                **{**options, 'constants': {**AUTHORITATIVE_CONSTANTS, 'elementary_charge_c': 1.0}})
+
     def test_neutral_without_detector_keeps_unknown_terminal_and_real_samples(self):
         # Synthetic native callback evidence; this is not a vendor Fly.
         source, collection, _ = self.collected_fixture()
diff --git a/tests/contracts/test_simion_tracing_units.py b/tests/contracts/test_simion_tracing_units.py
index 516c3f1313a85f59c8c24ec5e84dd1d0533c4cca..7079b91c2c747d73ebc148fe88ad29937885d56d 100644
--- a/tests/contracts/test_simion_tracing_units.py
+++ b/tests/contracts/test_simion_tracing_units.py
@@ -231,7 +231,7 @@
                 recovery={'manifest':{'products':{'trajectory':{'status':status,'metadata':{'backend_version':parent_version}}}},
                           'index':{'native_executable_identity':previous}}
                 with patch('msplatform.applications.simion_tracing_execution.windows_binary_version') as lookup,\
-                     patch('msplatform.adapters.simion.particle_data.adapt_native_results',return_value='inert'),\
+                     patch('msplatform.applications.simion_tracing_execution.adapt_native_results',return_value='inert'),\
                      patch('msplatform.results.particle_data.write_particle_data',side_effect=write_fixture),\
                      patch('msplatform.results.particle_data.read_particle_data'):
                     if expected is None:
```
