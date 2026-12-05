# D4: no duplicate expanded MR event publication

Exact source base: 3d1c17f3657eaced5b3f7f07d58dbe59faba81f0. Carrier only, do not merge. Raw unified patch SHA-256 2972bdbabb027cfebb150e8f2c553691ee9ef8408a0ef8347adb621d898e5a90. Two source/test files; no archived research payload, no new schema. Does not overlap the MR event wire candidate source paths. Reuse the already validated in-memory events from the exact sealed original; don't write and immediately reread a second evidence file. Software replay: 1 fewer file (1562 bytes for seven input events); all eight Parquet tables and population stats unchanged. Twenty-seven source software tests passed including exact platform-specific pre-parse hash-tamper rejection. No Windows/native solver or whole gate run.

```diff
diff --git a/src/msplatform/applications/mr_recorded_analysis.py b/src/msplatform/applications/mr_recorded_analysis.py
index 3637c1387221b0cd7d145859af54f657ef64fa10..8175c24d49192abbd26c6f17773ad3e2c25bebd2 100644
--- a/src/msplatform/applications/mr_recorded_analysis.py
+++ b/src/msplatform/applications/mr_recorded_analysis.py
@@ -67,6 +67,17 @@ def analyze_measured_component(log_path: Path, source_receipt_path: Path, output
     mother census. Invalid/duplicate/unknown/missing lifecycles fail before any
     output. No solver, GUI, propagation or undeclared peak fitting is performed.
     """
+    report, _ = _analyze_measured_component(log_path, source_receipt_path, output_directory,
+        peak_analysis_contract=peak_analysis_contract, contract_base_directory=contract_base_directory,
+        scientific_event_output=scientific_event_output)
+    return report
+
+
+def _analyze_measured_component(log_path: Path, source_receipt_path: Path, output_directory: Path, *,
+                                peak_analysis_contract: dict[str, Any] | None = None,
+                                contract_base_directory: Path | None = None,
+                                scientific_event_output: dict[str, Any] | None = None,
+                                merge_receipt: Path | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
     if output_directory.exists():
         raise FileExistsError(f"Refusing to overwrite measured analysis: {output_directory}")
     _check_recorded_output(output_directory, log_path, source_receipt_path,
@@ -100,12 +111,15 @@ def analyze_measured_component(log_path: Path, source_receipt_path: Path, output
     output_directory.mkdir(parents=True)
     tables = {"particle_census": write_joint_diagnostic_table(output_directory, "particle_census", rows,
               frame_id=receipt["frame_id"], clock_epoch_id=receipt["clock_epoch_id"])}
-    _write(output_directory / "parsed_events.json", events)
     if peak_analysis_contract is not None:
         write_detector_peak(output_directory, peak, spectra, states, detectors,
                             dict(counts=counts, clock_epoch_id=receipt["clock_epoch_id"],
                                  inputs={"log": dict(path=str(log_path.resolve()), bytes=log_path.stat().st_size, sha256=log_identity.upper()), "source_receipt": record_analysis_file(source_receipt_path)},
                                  producer=record_analysis_file(Path(__file__))))
+    inputs = {"log": dict(path=str(log_path.resolve()), bytes=log_path.stat().st_size, sha256=log_identity.upper()),
+              "source_receipt": record_analysis_file(source_receipt_path), "source_census": source_census}
+    if merge_receipt is not None:
+        inputs["batch_log_merge_receipt"] = record_analysis_file(merge_receipt)
     report = {"schema_version": 2, "role": "mrtof_measured_component_analysis", "status": "population_closed",
               "qualification": "recorded_lifecycle_and_timing_only", "physical_performance_pass": None,
               "counts": counts, "clock_epoch_id": receipt["clock_epoch_id"], "frame_id": receipt["frame_id"],
@@ -119,13 +133,12 @@ def analyze_measured_component(log_path: Path, source_receipt_path: Path, output
               "elapsed_since_handoff": time_statistics(elapsed, "per_particle_elapsed_since_measured_handoff_diagnostic_only"),
               "detector_peak": peak,
               "peak_time_policy": "Use common absolute arrival axis for packet width; never subtract individual handoff times for peak analysis.",
-              "plot_consumer": "The typed particle census and parsed events retain original IDs and absolute times; no OA ideal-source receipt is fabricated.",
-              "inputs": {"log": dict(path=str(log_path.resolve()), bytes=log_path.stat().st_size, sha256=log_identity.upper()),
-                         "source_receipt": record_analysis_file(source_receipt_path), "source_census": source_census},
+              "plot_consumer": "The typed census and bound event source retain original IDs and absolute times; no OA ideal-source receipt is fabricated.",
+              "inputs": inputs,
               "tables": tables,
               "outputs": {path.stem: record_analysis_file(path) for path in sorted(output_directory.iterdir())}}
     _write(output_directory / "analysis_receipt.json", report)
-    return report
+    return report, events
 
 
 def analyze_recorded_joint_flight(preparation_receipt: Path, merged_log: Path, output_directory: Path,
@@ -197,10 +210,9 @@ def analyze_recorded_joint_flight(preparation_receipt: Path, merged_log: Path, o
     if scientific_event_output is None:
         event_log = output_directory / "events.log"
         project_recorded_events(merged_log, event_log)
-    population = analyze_measured_component(event_log, source_path, output_directory / "population",
-        peak_analysis_contract=contract.get("peak_analysis"),
-        contract_base_directory=contract_base, scientific_event_output=scientific_event_output)
-    events = read_joint_json(output_directory / "population/parsed_events.json")
+    population, events = _analyze_measured_component(event_log, source_path, output_directory / "population",
+        peak_analysis_contract=contract.get("peak_analysis"), contract_base_directory=contract_base,
+        scientific_event_output=scientific_event_output, merge_receipt=merge_receipt)
     census_receipt = file_record(output_directory / "population/analysis_receipt.json", "required_evidence")
     with open_joint_diagnostic_table(census_receipt, "particle_census") as (_, batches):
         census = [row for batch in batches for row in batch.to_pylist()]
diff --git a/tests/components/multi_reflection_tof/analysis/test_measured_component_analysis.py b/tests/components/multi_reflection_tof/analysis/test_measured_component_analysis.py
index 185dd84db794bd8eaa3b261e71c21ca3fbf9de37..2775268faaaae3026e88d848e2eaeebb27003421 100644
--- a/tests/components/multi_reflection_tof/analysis/test_measured_component_analysis.py
+++ b/tests/components/multi_reflection_tof/analysis/test_measured_component_analysis.py
@@ -3,6 +3,7 @@ from __future__ import annotations
 
 import csv
 import json
+import os
 import unittest
 from pathlib import Path
 from tempfile import TemporaryDirectory
@@ -371,7 +372,7 @@ class MeasuredComponentAnalysisTests(unittest.TestCase):
         self.assertEqual([r["particle_id"] for r in rows], [particle, 1, 7])
         self.assertEqual(result["inputs"]["source_census"], original)
         self.assertEqual(result["tables"]["particle_census"]["rows"], 3)
-        self.assertEqual({r.name for r in self.output.iterdir()}, {"analysis_receipt.json", "particle_census.parquet", "parsed_events.json"})
+        self.assertEqual({r.name for r in self.output.iterdir()}, {"analysis_receipt.json", "particle_census.parquet"})
         meta = json.loads(schema.metadata[b"msplatform"])
         self.assertEqual(meta["frame_id"], result["frame_id"])
         self.assertEqual(meta["clock_epoch_id"], result["clock_epoch_id"])
@@ -400,8 +401,14 @@ class MeasuredComponentAnalysisTests(unittest.TestCase):
         path = self.output / "particle_census.parquet"
         protected = path.read_bytes()
         path.write_bytes(bytes([protected[0] ^ 1]) + protected[1:])
-        with self.assertRaisesRegex(ValueError, "SHA-256"):
-            _census(self.output)
+        # On Windows the deny-write identity guard rejects before the
+        # portable manifest verifier reaches the same digest mismatch.
+        if os.name == "nt":
+            with self.assertRaisesRegex(ValueError, "^guarded file SHA-256 does not match the file record$"):
+                _census(self.output)
+        else:
+            with self.assertRaisesRegex(AssertionError, "^manifest guarded input SHA-256 changed: "):
+                _census(self.output)
 
     def test_complete_mother_weights_produce_weighted_full_chain_efficiency(self) -> None:
         path = self.source / "source_census.csv"
@@ -448,9 +455,16 @@ class MeasuredComponentAnalysisTests(unittest.TestCase):
         self.assertEqual([row["downstream_status"] for row in rows],
                          ["unknown", "timeout", "not_transferred"])
         self.assertEqual(rows[0]["terminal_position_z_mm"], 3.0)
-        parsed = json.loads((self.output / "parsed_events.json").read_text(encoding="utf-8"))
+        from msplatform.adapters.simion.mr_observations import read_scientific_events
+
+        event_source = report["inputs"]["log"]
+        parsed, completions, digest = read_scientific_events(Path(event_source["path"]))
+        self.assertEqual(digest.upper(), event_source["sha256"])
+        self.assertEqual(str(self.log.resolve()), event_source["path"])
+        self.assertEqual(len(completions), 1)
         self.assertEqual(parsed[0]["kind"], "observation_candidate")
         self.assertEqual(parsed[0]["status"], "rejected")
+        self.assertFalse((self.output / "parsed_events.json").exists())
 
     def test_all_one_hundred_mother_ids_are_denominator(self) -> None:
         ids = [1, 7, *range(1000, 1095)]
```
