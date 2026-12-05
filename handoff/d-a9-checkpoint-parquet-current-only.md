## D4 recorded checkpoint analysis: Parquet only

Base `a9df298f82f5a4db7adbc257d334effd3063ba2a`. Apply the source/test/doc patch between fences, not this handoff branch. Decoding is not needed. Extract bytes after the opening diff fence through the newline before its closing fence. Patch SHA-256 `256740b5d69e00378a7d452ea257d860b83989e796890e91377c5111126fe364`. If the docs preimage differs, do not overwrite unrelated changes; adopt the four-line wording only after choosing the current correct paragraph.

Preimage/postimage Git blobs: checkpoint source `88426f0c77e77ab23f573d21140ce59d38be6267` / `3d45254384f93e849d3cc28525875cc63e94be2c`; test `6118b3b09ac6eacba76ff2a974f27a336e0493c0` / `44c09603c095749166ab250e5548076ea71d668f`; docs `d9f370c6107a523f565b0d2a170ee073d28e94a1` / `0573aaba1f733e1b9f18cd000b0db1746372c5de`.

The retained callable reads and publishes current Parquet only. Archival CSV remains unmodified; no extension fallback, production writer alias, or provider dependency. Existing analysis/figure/metadata retained. Original CSV and new Parquet matched 37 columns including zeros versus nulls and order; PNG bytes matched, and IDs greater than 2^53 remained exact. Source four passes on exact a9 source plus installed ordinary wheel four passes on same software files, outside checkout with Python -I. No commercial solver or full Repository.

```diff
--- a/src/msplatform/analysis/flight_checkpoint_diagnostics.py
+++ b/src/msplatform/analysis/flight_checkpoint_diagnostics.py
@@ -316,9 +316,16 @@
     checkpoints_path: Path, figure_path: Path, metadata_path: Path, data_path: Path,
     *, frame_id: str = "oatof_global_cartesian", checkpoint_axes: dict[str, str] | None = None,
 ) -> None:
-    """Write detector-blind diagnostics in the explicitly declared native frame."""
-
-    checkpoints = pd.read_csv(checkpoints_path)
+    """Analyze the current recorded Parquet checkpoint table; never launch a solver."""
+    checkpoints_path, figure_path, metadata_path, data_path = map(
+        Path, (checkpoints_path, figure_path, metadata_path, data_path)
+    )
+    if checkpoints_path.suffix != ".parquet" or data_path.suffix != ".parquet":
+        raise ValueError("checkpoint diagnostics require Parquet input and output")
+    if len({path.resolve() for path in (checkpoints_path, figure_path, metadata_path, data_path)}) != 4:
+        raise ValueError("checkpoint input and outputs must use distinct paths")
+
+    checkpoints = _read_checkpoint_table(checkpoints_path)
     summaries = []
     for event in _CHECKPOINT_AXIAL_AXIS:
         rows = checkpoints.loc[checkpoints["event"].eq(event)]
@@ -432,7 +439,7 @@
     figure_path.parent.mkdir(parents=True, exist_ok=True)
     figure.savefig(figure_path, dpi=190)
     plt.close(figure)
-    table.to_csv(data_path, index=False, lineterminator="\n")
+    _write_checkpoint_table(table, data_path)
     metadata_path.write_text(
         json.dumps(
             {
@@ -455,3 +462,43 @@
             }, indent=2,
         ) + "\n", encoding="utf-8", newline="\n",
     )
+
+
+def _read_checkpoint_table(path: Path) -> pd.DataFrame:
+    import pyarrow as pa
+    import pyarrow.parquet as pq
+
+    required = {"event": pa.string(), "particle_id": pa.int64(),
+                **{f"{axis}_mm": pa.float64() for axis in "xyz"}}
+    optional = {name: pa.float64() for name in
+                ("vx_mm_per_us", "vy_mm_per_us", "vz_mm_per_us",
+                 "instrument_time_us", "kinetic_energy_eV")}
+    file = pq.ParquetFile(path)
+    schema = file.schema_arrow
+    if len(set(schema.names)) != len(schema.names):
+        raise ValueError("checkpoint input has duplicate column names")
+    columns = {**required, **{name: kind for name, kind in optional.items() if name in schema.names}}
+    for name, kind in columns.items():
+        if name not in schema.names or schema.field(name).type != kind:
+            raise ValueError(f"checkpoint input requires {name}: {kind}")
+    table = file.read(columns=list(columns))
+    if any(table[name].null_count for name in required):
+        raise ValueError("checkpoint event, particle identity and positions cannot be null")
+    return table.to_pandas()
+
+
+def _write_checkpoint_table(table: pd.DataFrame, path: Path) -> None:
+    import pyarrow as pa
+
+    from msplatform.io.scientific_parquet import publish_rows
+
+    labels = {"event", "local_propagation_axis"}
+    fields = [
+        pa.field(name, pa.string(), nullable=False) if name in labels
+        else pa.field(name, pa.int64(), nullable=False) if name == "particle_count"
+        else pa.field(name, pa.float64())
+        for name in table.columns
+    ]
+    schema = pa.schema(fields, metadata={b"role": b"checkpoint_evolution_metrics", b"schema_version": b"1"})
+    rows = table.astype(object).where(table.notna(), None).to_dict(orient="records")
+    publish_rows(path, schema, rows)
--- a/tests/assembly/single_reflection/test_single_reflection_checkpoint_diagnostics.py
+++ b/tests/assembly/single_reflection/test_single_reflection_checkpoint_diagnostics.py
@@ -1,8 +1,15 @@
 """Retained SFI checkpoint statistics independent of withdrawn local frontend."""
 import importlib.util
+import json
+from pathlib import Path
+from tempfile import TemporaryDirectory
 import unittest
 import pandas as pd
-from msplatform.analysis.flight_checkpoint_diagnostics import _checkpoint_distribution_summary
+import pyarrow as pa
+import pyarrow.parquet as pq
+from msplatform.analysis.flight_checkpoint_diagnostics import (
+    _checkpoint_distribution_summary, write_checkpoint_evolution_outputs,
+)
 
 
 class SingleReflectionCheckpointTests(unittest.TestCase):
@@ -20,4 +27,79 @@
         self.assertEqual(result['space_mm']['z']['mean'],8.)
 
 
+    @staticmethod
+    def _points():
+        # Deliberately put the detector event first; retain the physical
+        # protocol order in the publication and the original order within OA.
+        return pa.Table.from_pylist([
+            dict(event="detector_crossing", particle_id=7, x_mm=3., y_mm=6., z_mm=7.,
+                 instrument_time_us=2.),
+            dict(event="local_accelerator_exit", particle_id=2**53 + 1, x_mm=1., y_mm=2., z_mm=3.,
+                 vx_mm_per_us=1., vy_mm_per_us=2., vz_mm_per_us=3., instrument_time_us=1.),
+            dict(event="local_accelerator_exit", particle_id=3, x_mm=2., y_mm=4., z_mm=5.,
+                 vx_mm_per_us=1., vy_mm_per_us=2., vz_mm_per_us=4., instrument_time_us=1.5),
+        ], schema=pa.schema([
+            pa.field("event", pa.string()), pa.field("particle_id", pa.int64()),
+            *(pa.field(name, pa.float64()) for name in
+              ("x_mm", "y_mm", "z_mm", "vx_mm_per_us", "vy_mm_per_us", "vz_mm_per_us",
+               "instrument_time_us")),
+        ]))
+
+    def test_checkpoint_output_is_typed_and_does_not_replace_recorded_input(self):
+        with TemporaryDirectory() as temporary:
+            root = Path(temporary)
+            source = root / "current.parquet"
+            pq.write_table(self._points(), source)
+            original = source.read_bytes()
+            out = root / "analysis"
+            table, metadata, figure = (out / name for name in ("metrics.parquet", "metrics.json", "metrics.png"))
+            write_checkpoint_evolution_outputs(source, figure, metadata, table)
+            arrow = pq.read_table(table)
+            self.assertEqual(len(arrow.schema), 37)
+            self.assertEqual(arrow.schema.metadata[b"role"], b"checkpoint_evolution_metrics")
+            self.assertEqual(arrow.schema.field("particle_count"), pa.field("particle_count", pa.int64(), nullable=False))
+            self.assertEqual(arrow.schema.field("angle_p95_deg"), pa.field("angle_p95_deg", pa.float64()))
+            self.assertEqual(arrow.schema.field("kinetic_energy_eV_signed_mean").type, pa.float64())
+            rows = arrow.to_pylist()
+            self.assertEqual([row["event"] for row in rows], ["local_accelerator_exit", "detector_crossing"])
+            self.assertEqual([row["particle_count"] for row in rows], [2, 1])
+            self.assertIsNone(rows[1]["angle_p95_deg"])
+            self.assertTrue(all(row["kinetic_energy_eV_signed_mean"] is None for row in rows))
+            self.assertEqual([row["sigma_t_ns"] for row in rows], [250.0, 0.0])
+            self.assertEqual(set(item.name for item in out.iterdir()), {"metrics.parquet", "metrics.json", "metrics.png"})
+            self.assertTrue(figure.read_bytes().startswith(bytes.fromhex("89504e470d0a1a0a")))
+            summary = json.loads(metadata.read_bytes())
+            self.assertEqual(summary["exit_phase_portrait"]["particle_ids"], [2**53 + 1, 3])
+            self.assertEqual(summary["data"], str(table))
+            self.assertFalse(summary["selection_uses_detector_outcome"])
+            self.assertEqual(source.read_bytes(), original)
+
+    def test_empty_invalid_or_legacy_inputs_never_publish_outputs(self):
+        with TemporaryDirectory() as temporary:
+            root = Path(temporary)
+            figure, metadata, output = (root / name for name in ("result.png", "result.json", "result.parquet"))
+            source = root / "input.parquet"
+            points = self._points()
+            cases = (
+                (points.slice(0, 0), "at least one registered checkpoint"),
+                (points.drop_columns(["particle_id"]), "requires particle_id"),
+                (points.set_column(1, "particle_id", pa.array([7.0, 2.0, 3.0])), "requires particle_id"),
+            )
+            for table, error in cases:
+                pq.write_table(table, source)
+                with self.assertRaisesRegex(ValueError, error):
+                    write_checkpoint_evolution_outputs(source, figure, metadata, output)
+                self.assertFalse(any(path.exists() for path in (figure, metadata, output)))
+            legacy = root / "historical.csv"
+            legacy.write_text("not a current input", encoding="utf-8")
+            with self.assertRaisesRegex(ValueError, "require Parquet input and output"):
+                write_checkpoint_evolution_outputs(legacy, figure, metadata, output)
+            with self.assertRaisesRegex(ValueError, "require Parquet input and output"):
+                write_checkpoint_evolution_outputs(source, figure, metadata, root / "bad.csv")
+            with self.assertRaisesRegex(ValueError, "distinct paths"):
+                write_checkpoint_evolution_outputs(source, figure, metadata, source)
+            self.assertFalse(any(path.exists() for path in (figure, metadata, output, root / "bad.csv")))
+            self.assertEqual(legacy.read_text(encoding="utf-8"), "not a current input")
+
+
 if __name__=='__main__':unittest.main()
--- a/docs/INTEGRATION.md
+++ b/docs/INTEGRATION.md
@@ -3051,10 +3051,10 @@
 
 ### Retained recorded checkpoint analysis
 
-The shared RF/OA/TOF checkpoint adapter belongs to
-`msplatform.analysis.flight_checkpoint_diagnostics`. It reads recorded data without
-launching a solver. The former workflow wrapper and unreferenced six-panel snapshot renderer
-are retired. Existing plots and recorded checkpoints remain historical evidence, not native qualification.
+The shared RF/OA/TOF checkpoint analysis in `msplatform.analysis.flight_checkpoint_diagnostics`
+reads recorded Parquet without launching a solver. It writes one typed Parquet
+comparison table with its figure and metadata. Archived plots and checkpoints
+remain historical evidence, not current inputs or native qualification.
 
 The installed single-reflection recorded-birth consumer accepts an explicit, complete saved FieldBundle and its prepared original-source manifest. It verifies the selected geometry, timed pulse and clock against the compiled model before public tracing; it records and freezes the producer authority for recovery. This software binding does not establish native flight or field qualification. The retained SFI component-level research scope is distinct from the withdrawn local frontend product.
 
```
