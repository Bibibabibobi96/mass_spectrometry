# Exact public CSV export application split on official 07141b5

Supersedes 59aeaf75 CSV carrier, not a second implementation. Exact base 07141b516d4d905ff9fa6899c8c4a3d7a65d60b7. Raw diff starts first diff --git; 42,473B SHA256 9c778ad0a1510d8db4503807ed868750031e091bf517ee23c7e5d52f474fd72f. Regenerated all full-index preimages from the current official tree, validated by git apply --index --check. Every added/deleted line in each path is identical to the already-audited patch. This keeps changes in current CLI, convergence and InstalledCore files outside those hunks. Only public repo code/tests/docs; no research artifacts/data/credentials. Retain the same narrow verification; no native tools or Repository.

diff --git a/docs/OPERATIONS.md b/docs/OPERATIONS.md
index 6c3ad3903a316a3e17fe8cfcd01090676386ca73..02e86bae56574ca1d934da93d32a01970eacf8b1 100644
--- a/docs/OPERATIONS.md
+++ b/docs/OPERATIONS.md
@@ -20,7 +20,7 @@
 
 `msplatform results export-csv` 验证报告中绑定的规范表并创建一个新 CSV。目标应位于发布目录外。
 直接读取 Store 运行时应给出其 `--artifact-root`，命令会持有已发布的来源资产直到导出结束。
-Python 调用 `msplatform.results.export.export_csv(kind, reference, output, table=..., artifact_root=...)`。
+Python 调用 `msplatform.applications.results_export.export_csv(kind, reference, output, table=..., artifact_root=...)`。
 CSV 使用 UTF-8，保持表列顺序，缺失值写为空单元格。只有全部批次和来源身份核验完成后，目标文件才可见。
 
 | `--kind` | `--reference` |
diff --git a/src/msplatform/applications/results_export.py b/src/msplatform/applications/results_export.py
new file mode 100644
index 0000000000000000000000000000000000000000..b18b921da514fdc933562ccf5cc655423bd4150b
--- /dev/null
+++ b/src/msplatform/applications/results_export.py
@@ -0,0 +1,101 @@
+"""Authorize and publish the platform's explicit CSV export."""
+from __future__ import annotations
+
+from collections.abc import Mapping
+from contextlib import ExitStack
+from pathlib import Path
+import tempfile
+
+from msplatform.io.file_identity import publish_new_file
+from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record
+from msplatform.results import export as csv_tables
+
+
+def _owning_store(path: Path) -> Path | None:
+    return next((directory for directory in path.parents
+                 if (directory / ".msplatform-store").is_file()), None)
+
+
+def _publication_directory(reference: Path) -> Path:
+    directory = reference.parent
+    fallback = directory.parent if directory.name == "results" else directory
+    return next((directory for directory in reference.parents
+                 if (directory / "run_manifest.json").is_file()), fallback)
+
+
+def _export_destination(output: Path, publication: Path) -> Path:
+    target = output.resolve()
+    if (target.is_relative_to(publication)
+            or _owning_store(target) is not None
+            or any((parent / "run_manifest.json").is_file() for parent in target.parents)):
+        raise ValueError("CSV export must be outside published directories and ArtifactStore roots")
+    if output.is_symlink() or target.exists():
+        raise FileExistsError(f"CSV export refuses to overwrite: {output}")
+    return target
+
+
+def _claim_publication(held: ExitStack, reference: Path, publication: Path, artifact_root: Path | None):
+    store_root = _owning_store(reference)
+    if artifact_root is None:
+        if store_root is not None:
+            raise ValueError("Select the owning --artifact-root to export from a Store run")
+        return None
+    requested_root = Path(artifact_root).resolve(strict=True)
+    if requested_root != store_root or not (requested_root / "catalog.sqlite").is_file():
+        raise ValueError("Result reference does not belong to the selected ArtifactStore")
+
+    from msplatform.execution.native_source_guard import guard_store_manifests
+    from msplatform.storage import ArtifactStore
+
+    store = ArtifactStore(requested_root)
+    manifest = publication / "run_manifest.json"
+    if publication.relative_to(requested_root).parts[:1] == ("runs",):
+        if store.inspect_run(publication.name) != publication:
+            raise ValueError("Published result run identity differs")
+        held.enter_context(guarded_input_records([file_record(manifest)]))
+        return store
+    held.enter_context(guard_store_manifests(store, (file_record(manifest),)))
+    return None
+
+
+def export_csv(kind: str, reference: Path | Mapping, output: Path, *,
+               table: str | None = None, artifact_root: Path | None = None) -> dict:
+    """Create one explicit CSV outside the source publication and return its file record.
+
+    A caller may bind a reference's existing size and hash with a FileRecord.
+    No target is visible until all batches and source identities validate.
+    """
+    if kind not in csv_tables.CSV_KINDS:
+        raise ValueError(f"Unsupported CSV result kind: {kind}")
+    if (table is not None) != (kind in csv_tables._NAMED_TABLES):
+        requirement = "requires" if kind in csv_tables._NAMED_TABLES else "does not accept"
+        raise ValueError(f"CSV result kind {kind} {requirement} --table")
+    record = (dict(validate_file_record(reference, "CSV result reference")) if isinstance(reference, Mapping)
+              else file_record(Path(reference).resolve(strict=True)))
+    selected = Path(record["path"]).resolve(strict=True)
+    record["path"] = str(selected)
+    publication = _publication_directory(selected)
+    output = Path(output)
+    with ExitStack() as held:
+        if kind == "mr-recorded-joint-diagnostics" and publication == selected.parent:
+            from msplatform.results.mr_joint_output import guard_joint_publication
+
+            publication = held.enter_context(guard_joint_publication(selected))
+        target = _export_destination(output, publication)
+        regular_store = _claim_publication(held, selected, publication, artifact_root)
+        with (guarded_input_records((record,), output_paths=(target,)),
+              csv_tables._open_export_batches(kind, record, table, publication) as (schema, batches)):
+            target.parent.mkdir(parents=True, exist_ok=True)
+            if _export_destination(output, publication) != target:
+                raise ValueError("CSV export destination changed")
+            directory = held.enter_context(tempfile.TemporaryDirectory(prefix=".msplatform-csv-", dir=target.parent))
+            temporary = Path(directory) / "export.csv"
+            csv_tables._write_csv(temporary, schema, batches)
+        if regular_store is not None:
+            regular_store.inspect_run(publication.name)
+        result = file_record(temporary, "required_evidence", recorded_path=target)
+        result.pop("retention_role")
+        if _export_destination(output, publication) != target:
+            raise ValueError("CSV export destination changed")
+        publish_new_file(temporary, target)
+        return result
diff --git a/src/msplatform/cli.py b/src/msplatform/cli.py
index f5aede98021ef403eb266dbd06a7e0260e30ccec..9744ec011cf6b79bacd483fb45eab21ce11fcac8 100644
--- a/src/msplatform/cli.py
+++ b/src/msplatform/cli.py
@@ -387,7 +387,7 @@ def _run_rf_mass_filter_theory(args) -> int:
 
 
 def _run_result_csv_export(args) -> int:
-    from msplatform.results.export import export_csv
+    from msplatform.applications.results_export import export_csv
 
     try:
         result = export_csv(args.kind, args.reference, args.output, table=args.table, artifact_root=args.artifact_root)
diff --git a/src/msplatform/results/export.py b/src/msplatform/results/export.py
index 26efe33726d4f1c124ecaccb89ca61f4395c742c..4478328eb72da219f192663f53d8f6e49d48708b 100644
--- a/src/msplatform/results/export.py
+++ b/src/msplatform/results/export.py
@@ -1,17 +1,12 @@
-"""Export an authenticated published table without changing its source."""
+"""Decode selected scientific tables and stream rows to an owned CSV path."""
 from __future__ import annotations
 
 from collections.abc import Mapping
-from contextlib import ExitStack, contextmanager
+from contextlib import contextmanager
 import csv
 import math
 import os
 from pathlib import Path
-import tempfile
-
-from msplatform.io.file_identity import publish_new_file
-from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record
-
 
 CSV_KINDS = (
     "oa-truncation", "oa-two-zone-particles", "oa-radial-particles", "ip-prism-field-theory", "ip-prism-transport-snapshots", "ip-prism-focus", "ip-prism-aperture",
@@ -32,53 +27,6 @@ _NAMED_TABLES = frozenset({
 _BATCH_SIZE = 4096
 
 
-def _owning_store(path: Path) -> Path | None:
-    return next((directory for directory in path.parents
-                 if (directory / ".msplatform-store").is_file()), None)
-
-
-def _publication_directory(reference: Path) -> Path:
-    directory = reference.parent
-    fallback = directory.parent if directory.name == "results" else directory
-    return next((directory for directory in reference.parents
-                 if (directory / "run_manifest.json").is_file()), fallback)
-
-
-def _export_destination(output: Path, publication: Path) -> Path:
-    target = output.resolve()
-    if (target.is_relative_to(publication)
-            or _owning_store(target) is not None
-            or any((parent / "run_manifest.json").is_file() for parent in target.parents)):
-        raise ValueError("CSV export must be outside published directories and ArtifactStore roots")
-    if output.is_symlink() or target.exists():
-        raise FileExistsError(f"CSV export refuses to overwrite: {output}")
-    return target
-
-
-def _claim_publication(held: ExitStack, reference: Path, publication: Path, artifact_root: Path | None):
-    store_root = _owning_store(reference)
-    if artifact_root is None:
-        if store_root is not None:
-            raise ValueError("Select the owning --artifact-root to export from a Store run")
-        return None
-    requested_root = Path(artifact_root).resolve(strict=True)
-    if requested_root != store_root or not (requested_root / "catalog.sqlite").is_file():
-        raise ValueError("Result reference does not belong to the selected ArtifactStore")
-
-    from msplatform.execution.native_source_guard import guard_store_manifests
-    from msplatform.storage import ArtifactStore
-
-    store = ArtifactStore(requested_root)
-    manifest = publication / "run_manifest.json"
-    if publication.relative_to(requested_root).parts[:1] == ("runs",):
-        if store.inspect_run(publication.name) != publication:
-            raise ValueError("Published result run identity differs")
-        held.enter_context(guarded_input_records([file_record(manifest)]))
-        return store
-    held.enter_context(guard_store_manifests(store, (file_record(manifest),)))
-    return None
-
-
 def _read_export_table(kind: str, record: dict, table_name: str | None, publication: Path):
     reference = Path(record["path"])
     if kind == "oa-saved-axis-field":
@@ -267,46 +215,3 @@ def _write_csv(path: Path, schema, batches) -> None:
             writer.writerows([_csv_value(row[name]) for name in schema.names] for row in batch.to_pylist())
         stream.flush()
         os.fsync(stream.fileno())
-
-
-def export_csv(kind: str, reference: Path | Mapping, output: Path, *,
-               table: str | None = None, artifact_root: Path | None = None) -> dict:
-    """Create one explicit CSV outside the source publication and return its file record.
-
-    A caller may bind a reference's existing size and hash with a FileRecord.
-    No target is visible until all batches and source identities validate.
-    """
-    if kind not in CSV_KINDS:
-        raise ValueError(f"Unsupported CSV result kind: {kind}")
-    if (table is not None) != (kind in _NAMED_TABLES):
-        requirement = "requires" if kind in _NAMED_TABLES else "does not accept"
-        raise ValueError(f"CSV result kind {kind} {requirement} --table")
-    record = (dict(validate_file_record(reference, "CSV result reference")) if isinstance(reference, Mapping)
-              else file_record(Path(reference).resolve(strict=True)))
-    selected = Path(record["path"]).resolve(strict=True)
-    record["path"] = str(selected)
-    publication = _publication_directory(selected)
-    output = Path(output)
-    with ExitStack() as held:
-        if kind == "mr-recorded-joint-diagnostics" and publication == selected.parent:
-            from msplatform.results.mr_joint_output import guard_joint_publication
-
-            publication = held.enter_context(guard_joint_publication(selected))
-        target = _export_destination(output, publication)
-        regular_store = _claim_publication(held, selected, publication, artifact_root)
-        with (guarded_input_records((record,), output_paths=(target,)),
-              _open_export_batches(kind, record, table, publication) as (schema, batches)):
-            target.parent.mkdir(parents=True, exist_ok=True)
-            if _export_destination(output, publication) != target:
-                raise ValueError("CSV export destination changed")
-            directory = held.enter_context(tempfile.TemporaryDirectory(prefix=".msplatform-csv-", dir=target.parent))
-            temporary = Path(directory) / "export.csv"
-            _write_csv(temporary, schema, batches)
-        if regular_store is not None:
-            regular_store.inspect_run(publication.name)
-        result = file_record(temporary, "required_evidence", recorded_path=target)
-        result.pop("retention_role")
-        if _export_destination(output, publication) != target:
-            raise ValueError("CSV export destination changed")
-        publish_new_file(temporary, target)
-        return result
diff --git a/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_comparison.py b/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_comparison.py
index ff588d728ccb90b1a40c6a89b6b553bc00d30f87..a60511bc57d2f40e7adc7d909fa59f753c426ed5 100644
--- a/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_comparison.py
+++ b/tests/assembly/paired_accelerator/test_paired_accelerator_pulse_comparison.py
@@ -128,7 +128,7 @@ class PairedPulseComparisonTests(unittest.TestCase):
 
     def test_public_csv_export_reads_the_only_scientific_table_and_does_not_replace_files(self):
         import pyarrow.parquet as pq
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
 
         with tempfile.TemporaryDirectory() as temporary:
             root = Path(temporary)
@@ -159,7 +159,7 @@ class PairedPulseComparisonTests(unittest.TestCase):
             self.assertEqual({path: path.read_bytes() for path in publication.iterdir()}, before)
 
     def test_public_export_preserves_original_simion_observation_states(self):
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
         from msplatform.io.paired_pulse_observation_table import read_observations
 
         with tempfile.TemporaryDirectory() as temporary:
diff --git a/tests/components/ion_processor/test_ip_post_extraction_products.py b/tests/components/ion_processor/test_ip_post_extraction_products.py
index f7828808ebdf0d605c59e1367a465298a4d904f7..7c94e96cb7a1530c5f1030b48ef7dc882abdf28b 100644
--- a/tests/components/ion_processor/test_ip_post_extraction_products.py
+++ b/tests/components/ion_processor/test_ip_post_extraction_products.py
@@ -167,7 +167,7 @@ class PostExtractionProductTests(unittest.TestCase):
 
     def test_explicit_csv_export_from_published_store_uses_same_tables_and_guards(self):
         from msplatform.execution.owner import store_growth_accountant
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
         from msplatform.storage import ArtifactStore
         _,original,witness,_,_=self.cases['packet_extracted']
         store=ArtifactStore(self.root/'export-store')
diff --git a/tests/components/multi_reflection_tof/analysis/test_ip_prism_field_theory.py b/tests/components/multi_reflection_tof/analysis/test_ip_prism_field_theory.py
index c48db7996e9e05a2597c21d7d34c4f8f1035ce12..9a4ce3fe823ab05995643233000dda961b326a3b 100644
--- a/tests/components/multi_reflection_tof/analysis/test_ip_prism_field_theory.py
+++ b/tests/components/multi_reflection_tof/analysis/test_ip_prism_field_theory.py
@@ -25,7 +25,7 @@ from msplatform.analysis import beam_linear_optics
 from msplatform.adapters.simion import pa_field_diagnostics
 from msplatform.adapters.simion.standalone_pa_composition import PaHeader
 from msplatform.io.manifest_records import file_record
-from msplatform.results.export import export_csv
+from msplatform.applications.results_export import export_csv
 from msplatform.results.ip_prism_records import (read_field_theory_table,
     FIELD_THEORY_FIELDS, field_theory_table_schema)
 
diff --git a/tests/components/multi_reflection_tof/analysis/test_ip_prism_focus_diagnostics.py b/tests/components/multi_reflection_tof/analysis/test_ip_prism_focus_diagnostics.py
index 6d2bbc685a4a45641e7b056ce5f266f5aee2bcda..9f28803e5cd6d0845b1f97c076834232db238267 100644
--- a/tests/components/multi_reflection_tof/analysis/test_ip_prism_focus_diagnostics.py
+++ b/tests/components/multi_reflection_tof/analysis/test_ip_prism_focus_diagnostics.py
@@ -98,7 +98,7 @@ class FocusDiagnosticsTests(unittest.TestCase):
             self.assertGreater(len(read_transport_snapshot_table(metadata,name)),0)
         with self.assertRaisesRegex(ValueError,"unknown recorded focus table"):
             read_focus_table(metadata,"not_a_table")
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
         external=Path(tempfile.mkdtemp());self.addCleanup(shutil.rmtree,external)
         exported=external/"hamiltonian.csv"
         export_csv("ip-prism-focus",metadata,exported,table="hamiltonian_drift",artifact_root=self.result_store)
diff --git a/tests/components/multi_reflection_tof/analysis/test_ip_prism_local_diagnostics.py b/tests/components/multi_reflection_tof/analysis/test_ip_prism_local_diagnostics.py
index dcd9bb7616dad79b4bdffe2708086bdb252ca1ff..0436a026b99b26ff86754581008a3a1835ba748a 100644
--- a/tests/components/multi_reflection_tof/analysis/test_ip_prism_local_diagnostics.py
+++ b/tests/components/multi_reflection_tof/analysis/test_ip_prism_local_diagnostics.py
@@ -60,7 +60,7 @@ class LocalPrismDiagnosticsTests(unittest.TestCase):
 
     def test_public_store_action_cold_read_no_csv_and_source_unchanged(self):
         from msplatform.compute.api import calculate
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
         from msplatform.storage import ArtifactStore
         from msplatform.inputs.ip_prism_distance_observations import RecordedPrismDistanceObservationsRequest
         self._seal_recorded_fixture()
diff --git a/tests/components/multi_reflection_tof/analysis/test_ip_prism_transport_snapshots.py b/tests/components/multi_reflection_tof/analysis/test_ip_prism_transport_snapshots.py
index 948bb7987124c83560219dde0571939c0ff85a19..34fcba80bece5c470aa7a368ac3c5aaafb7f94f5 100644
--- a/tests/components/multi_reflection_tof/analysis/test_ip_prism_transport_snapshots.py
+++ b/tests/components/multi_reflection_tof/analysis/test_ip_prism_transport_snapshots.py
@@ -1,7 +1,7 @@
 """Lifecycle coverage and interpolation support; no solver or GUI."""
 from __future__ import annotations
 from msplatform.contracts.particle_events import PROJECT_TIMED_STATE_FIELDS
-from msplatform.results.export import export_csv
+from msplatform.applications.results_export import export_csv
 from msplatform.results.ip_prism_records import (read_transport_snapshot_table,
     TRANSPORT_SNAPSHOT_FIELDS, transport_snapshot_table_schema)
 from msplatform.io.manifest_records import file_record
diff --git a/tests/components/multi_reflection_tof/analysis/test_measured_component_analysis.py b/tests/components/multi_reflection_tof/analysis/test_measured_component_analysis.py
index 2775268faaaae3026e88d848e2eaeebb27003421..e3f1ec703662e20b3071c00cf5c96180e2d6eca0 100644
--- a/tests/components/multi_reflection_tof/analysis/test_measured_component_analysis.py
+++ b/tests/components/multi_reflection_tof/analysis/test_measured_component_analysis.py
@@ -207,7 +207,7 @@ class MeasuredComponentAnalysisTests(unittest.TestCase):
         for row, t, density, normalized in zip(rows, spectra["time_grid_us"], spectra["time_density"], spectra["time_density_normalized"], strict=True):
             self.assertEqual(tuple(row.values()), (t, density, normalized))
         self.assertFalse((self.output / "detector_peak_spectrum.csv").exists())
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
 
         destination = self.root / "explicit_spectrum.csv"
         report = self.output / "detector_peak.metadata.json"
@@ -352,7 +352,7 @@ class MeasuredComponentAnalysisTests(unittest.TestCase):
         self.assertEqual(rows[0]["terminal_velocity_z_m_s"], -30000.0)
 
     def test_census_preserves_original_provenance_order_exact_ids_and_optional_export(self):
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
 
         source = self.source / "source_census.csv"
         receipt = self.source / "source_receipt.json"
diff --git a/tests/components/multi_reflection_tof/analysis/test_recorded_joint_diagnostics.py b/tests/components/multi_reflection_tof/analysis/test_recorded_joint_diagnostics.py
index bf5ac1c01ac945bdf0cc35b1bb31c72d97ffebe2..db667055b8732c01d19ee98750fe4be85444558c 100644
--- a/tests/components/multi_reflection_tof/analysis/test_recorded_joint_diagnostics.py
+++ b/tests/components/multi_reflection_tof/analysis/test_recorded_joint_diagnostics.py
@@ -325,7 +325,7 @@ class RecordedJointDiagnosticsTests(unittest.TestCase):
                 scientific_event_output={"events_path": str(native_csv)}, verify=verify_record, record_file=file_record)
 
     def test_explicit_nested_export_cannot_write_into_standalone_joint_publication(self) -> None:
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
 
         outside = Path(self.enterContext(TemporaryDirectory(prefix="mr_joint_nested_export_")))
         publication = outside / "diagnostics"
@@ -404,7 +404,7 @@ class RecordedJointDiagnosticsTests(unittest.TestCase):
             self.assertFalse((self.output / (name + ".csv")).exists())
         self.assertEqual(before, self.log.read_bytes())
 
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
         receipt = self.output / "diagnostics_receipt.json"
         receipt_record = file_record(receipt, "required_evidence")
         sidecars = {"birth_clock_projection.json": ("birth_clock_projection",),
diff --git a/tests/components/rf_multipole_ion_optics/analysis/test_compare_particle_state_evidence.py b/tests/components/rf_multipole_ion_optics/analysis/test_compare_particle_state_evidence.py
index d125c67d1984f62a7a21a23a6f8f3cf8e2c994ca..392927c662faa2acf49234ec227501bd13b1891a 100644
--- a/tests/components/rf_multipole_ion_optics/analysis/test_compare_particle_state_evidence.py
+++ b/tests/components/rf_multipole_ion_optics/analysis/test_compare_particle_state_evidence.py
@@ -41,7 +41,7 @@ class SplitParticleStateComparisonTests(unittest.TestCase):
     def test_typed_cross_solver_census_matches_both_mode_wires(self):
         from msplatform.analysis.particle_state_comparison import load_event_table, write_census
         from msplatform.components.rf_multipole.transport_comparison import evaluate_cross_solver
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
         from msplatform.results.rf_cross_solver_census import (
             FIELDS, write_cross_solver_census, read_cross_solver_census,
         )
diff --git a/tests/components/rf_multipole_ion_optics/analysis/test_rf_response_product.py b/tests/components/rf_multipole_ion_optics/analysis/test_rf_response_product.py
index 0d08d1ea747dfa2e9844b966ffe87295ee1696a4..cd90b397ca71c9eefaeab87ca7dda254bf5bdde6 100644
--- a/tests/components/rf_multipole_ion_optics/analysis/test_rf_response_product.py
+++ b/tests/components/rf_multipole_ion_optics/analysis/test_rf_response_product.py
@@ -83,7 +83,7 @@ class RFResponseProductTests(unittest.TestCase):
         self.assertEqual({path.name for path in session.result_dir.iterdir()}, {
             RESPONSE_FILENAME, RESPONSE_REPORT_FILENAME, 'mass-response__l0-l1-simion-comsol.png'})
         csv_export = self.root / 'samples.csv'
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
 
         self.assertEqual(Path(export_csv("rf-mass-response", report_path, csv_export)["path"]), csv_export)
         self.assertEqual(len(csv_export.read_text(encoding='utf-8').splitlines()), 44)
diff --git a/tests/components/rf_multipole_ion_optics/analysis/test_same_solver_numerical_convergence.py b/tests/components/rf_multipole_ion_optics/analysis/test_same_solver_numerical_convergence.py
index 35779646f549465bb1e7d79023aa149cc80d8e99..4b3c272fd6d75814fa25062bf48e7b9b7fb9a7b1 100644
--- a/tests/components/rf_multipole_ion_optics/analysis/test_same_solver_numerical_convergence.py
+++ b/tests/components/rf_multipole_ion_optics/analysis/test_same_solver_numerical_convergence.py
@@ -206,7 +206,7 @@ class SameSolverNumericalConvergenceTests(unittest.TestCase):
     particles = 100
 
     def test_typed_particle_event_census_roundtrip_and_export(self):
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
         from msplatform.results.rf_particle_event_census import (
             FIELDS, FLAGS, RESIDUAL_UNITS, write_particle_event_census,
             read_particle_event_census,
@@ -245,7 +245,7 @@ class SameSolverNumericalConvergenceTests(unittest.TestCase):
                 read_particle_event_census(results, reference)
 
     def test_typed_census_matches_actual_comparison_rows(self):
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
         from msplatform.results.rf_particle_event_census import write_particle_event_census
         with tempfile.TemporaryDirectory() as temporary:
             root = Path(temporary)
diff --git a/tests/components/rf_multipole_ion_optics/domain/test_failed_run_manifest.py b/tests/components/rf_multipole_ion_optics/domain/test_failed_run_manifest.py
index 126570535aeeca407a967aede98e4e2be1b56156..8bd1f937f0bfa6232f32d21941a1a69e3924cc8b 100644
--- a/tests/components/rf_multipole_ion_optics/domain/test_failed_run_manifest.py
+++ b/tests/components/rf_multipole_ion_optics/domain/test_failed_run_manifest.py
@@ -16,7 +16,7 @@ from msplatform.components.rf_multipole import ideal_transport
 from msplatform.io.manifest_records import file_record
 from msplatform.results import rf_analytic_transport as product
 from msplatform.results import rf_round_rod_screen as screen
-from msplatform.results.export import export_csv
+from msplatform.applications.results_export import export_csv
 
 
 class AnalyticSession:
diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_accelerator_transverse_field_uniformity.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_accelerator_transverse_field_uniformity.py
index fb3f66107a3d3e863207244a4a390a089266cd7f..c5527e2dfdbef02d92b53cdd02daab24d3bcc798 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_accelerator_transverse_field_uniformity.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_accelerator_transverse_field_uniformity.py
@@ -13,7 +13,7 @@ from msplatform.analysis.oa_accelerator_field import analyze
 from msplatform.applications.oa_accelerator_field import _write_transverse_field as analyze_transverse_field, calculate_transverse_field
 from msplatform.inputs.oa_transverse_field import TransverseFieldRequest
 from msplatform.storage import ArtifactStore
-from msplatform.results.export import export_csv
+from msplatform.applications.results_export import export_csv
 from msplatform.results.oa_transverse_field import CURVE_FILENAME, REPORT_FILENAME, read_report_transverse_curve
 
 
diff --git a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_radial_compaction_records.py b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_radial_compaction_records.py
index 1a5ae82b47d2f808394226eb0fc39cd1e8d577ba..32d139e464f5b3fcac7f7c443d02a06ec0b32d86 100644
--- a/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_radial_compaction_records.py
+++ b/tests/components/single_reflection_oa_tof_mass_analyzer/analysis/test_radial_compaction_records.py
@@ -280,7 +280,7 @@ class RadialRecordedResultTests(unittest.TestCase):
 
     def test_radial_typed_nulls_and_explicit_export(self):
         from msplatform.results.oa_radial_particles import open_particles
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
         from msplatform.io.manifest_records import file_record
         import pyarrow as pa
         for crossings in (0, 2):
@@ -321,7 +321,7 @@ class RadialRecordedResultTests(unittest.TestCase):
                 self.assertEqual(before, {path: path.read_bytes() for path in before})
 
     def test_radial_public_export_holds_real_store_publication(self):
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
         from msplatform.io.manifest_records import file_record
         with tempfile.TemporaryDirectory() as directory:
             root = Path(directory)
diff --git a/tests/contracts/test_installed_scientific_core.py b/tests/contracts/test_installed_scientific_core.py
index 35e302968f7f3c1480f1e670dbe0cdfd21ad28dd..0fd3999bfff2ae7bab71fba77474072fb705aeec 100644
--- a/tests/contracts/test_installed_scientific_core.py
+++ b/tests/contracts/test_installed_scientific_core.py
@@ -1149,7 +1149,7 @@ with section_timing('ip_force_budget', sys.argv[2]):
     from msplatform.applications import ip_diagnostics as ipf_application
     from msplatform.components.ion_processor import force_geometry as ipf_geometry, force_protocol as ipf_protocol
     from msplatform.visualization import ip_extraction_force_budget as ipf_figure
-    from msplatform.results.export import export_csv as ipf_export
+    from msplatform.applications.results_export import export_csv as ipf_export
     from msplatform.results.ip_force_budget import TABLES as ipf_tables, open_force_budget_table
     from msplatform.io.manifest_records import file_record as ipf_make_record
     import pyarrow as ipf_pa
@@ -3654,7 +3654,7 @@ for expected, actual in zip(prepared_rows, private_wire, strict=True):
 assert hashlib.sha256(pathlib.Path(prepared_plan['source_table']['path']).read_bytes()).hexdigest() == prepared_before
 comparison_report = compare_paired_accelerator_pulse(pathlib.Path(paired_fixture['plan']),
     pathlib.Path(paired_fixture['comsol']), pathlib.Path(paired_fixture['simion']), paired_output/'comparison')
-from msplatform.results.export import export_csv
+from msplatform.applications.results_export import export_csv
 comparison_dir = paired_output/'comparison'
 assert not (comparison_dir/'paired_pulse_differences.csv').exists()
 export_csv('paired-pulse-differences', comparison_dir/'paired_pulse_comparison.json', paired_output/'differences.csv')
@@ -7251,7 +7251,7 @@ def main():
                 assert list((run/'results').glob('*.png')) and list((run/'results').glob('*.svg'))
             if name in ('single_candidate','fixed_length'):
                 from msplatform.results.oa_ideal_source import open_ideal_table
-                from msplatform.results.export import export_csv
+                from msplatform.applications.results_export import export_csv
                 product_dir=run/'results'
                 source_manifest=json.loads((run/'run_manifest.json').read_bytes())
                 assert not list(product_dir.glob('*.csv'))
@@ -9063,7 +9063,7 @@ print("HOSTED_STDLIB_ALLOWED_AUTHOR_DENIED")
 
     def paired_pulse_analysis_probe_fixture(self, root: Path) -> dict:
         from msplatform.io.paired_pulse_comsol_table import FILENAME, write_from_wire
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
         from tests.assembly.paired_accelerator.test_paired_accelerator_pulse_comparison import PairedPulseComparisonTests
         from tests.contracts.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
         source = root / 'paired-pulse-fixture'
diff --git a/tests/contracts/test_oa_grid_phase_analysis.py b/tests/contracts/test_oa_grid_phase_analysis.py
index 0f60218bae6484d5804642d295fdfd14206b228d..02f33726f9c825dda9cb1b62a4e6e7c471443f65 100644
--- a/tests/contracts/test_oa_grid_phase_analysis.py
+++ b/tests/contracts/test_oa_grid_phase_analysis.py
@@ -13,7 +13,7 @@ from msplatform.applications.oa_accelerator_field import _write_grid_phase as an
 from msplatform.inputs.oa_grid_phase import OaGridPhaseRequest
 from msplatform.storage import ArtifactStore
 from msplatform.results.oa_grid_phase import read_grid_phase_cases
-from msplatform.results.export import export_csv
+from msplatform.applications.results_export import export_csv
 from msplatform.analysis.oa_grid_phase import analyze_grid_phase_frames
 
 
diff --git a/tests/contracts/test_oa_ideal_case_export.py b/tests/contracts/test_oa_ideal_case_export.py
index 86c6a85f6a37900052a82b2f8049c67a85cefedc..693a52d58b295eddbacf7f4c8d2cf638dbc169e9 100644
--- a/tests/contracts/test_oa_ideal_case_export.py
+++ b/tests/contracts/test_oa_ideal_case_export.py
@@ -10,7 +10,7 @@ from unittest.mock import patch
 
 from msplatform.cli import main
 from msplatform.io.manifest_records import file_record
-from msplatform.results.export import export_csv
+from msplatform.applications.results_export import export_csv
 from msplatform.results.oa_ideal_source import write_ideal_table
 from msplatform.storage import ArtifactStore
 
diff --git a/tests/contracts/test_oa_peak_file_analysis.py b/tests/contracts/test_oa_peak_file_analysis.py
index 4fb4280c7cba4746a218d10b4754de25526cec07..c8f3d6de4e4b41b33d5198a444a07f1c4f7f546d 100644
--- a/tests/contracts/test_oa_peak_file_analysis.py
+++ b/tests/contracts/test_oa_peak_file_analysis.py
@@ -13,7 +13,7 @@ import numpy as np
 import pandas as pd
 
 from msplatform.applications import oa_peak_analysis as peak
-from msplatform.results.export import export_csv
+from msplatform.applications.results_export import export_csv
 from msplatform.results.peak_spectrum import write_source_mapping_bins, read_source_mapping_bins
 
 
diff --git a/tests/contracts/test_oa_two_zone_particle_table.py b/tests/contracts/test_oa_two_zone_particle_table.py
index ba847fe1083048d149e0efef6ad9e1717e2bc509..240bc63a7796d724649259fb0c3560efc8723ed2 100644
--- a/tests/contracts/test_oa_two_zone_particle_table.py
+++ b/tests/contracts/test_oa_two_zone_particle_table.py
@@ -11,7 +11,7 @@ import pyarrow as pa
 from msplatform.adapters.simion.detector_census import analyze_simion_log
 from msplatform.applications.oa_two_zone_simion import analyze_transport
 from msplatform.io.manifest_records import file_record
-from msplatform.results.export import export_csv
+from msplatform.applications.results_export import export_csv
 from msplatform.results.oa_two_zone_products import open_transport_particles
 from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_oa_two_zone_transport import source
 
diff --git a/tests/contracts/test_oa_two_zone_simion.py b/tests/contracts/test_oa_two_zone_simion.py
index 7f9621b328a522e5a83689e198d84312b14703d1..bf259f6b78c41e7900a1997f756cfb2d5be8a68f 100644
--- a/tests/contracts/test_oa_two_zone_simion.py
+++ b/tests/contracts/test_oa_two_zone_simion.py
@@ -371,7 +371,7 @@ class TwoZoneSimionTests(unittest.TestCase):
         import csv
         import pyarrow.parquet as pq
         from msplatform.results.artifacts import open_artifact
-        from msplatform.results.export import export_csv
+        from msplatform.applications.results_export import export_csv
         with tempfile.TemporaryDirectory(prefix='oa-two-zone-inert-') as directory:
             root=Path(directory)
             product,store,operations=self._managed_inert_action(root)
diff --git a/tests/contracts/test_reflectron_axis_export.py b/tests/contracts/test_reflectron_axis_export.py
index e45e91dcf67d65f44a88a8c2da9e4bd8974e56f3..3f3ef051b75dd96c785574130135be9bb35f3467 100644
--- a/tests/contracts/test_reflectron_axis_export.py
+++ b/tests/contracts/test_reflectron_axis_export.py
@@ -8,6 +8,7 @@ import unittest
 from unittest.mock import patch
 
 from msplatform.io.manifest_records import file_record
+from msplatform.applications.results_export import export_csv
 from msplatform.results import export
 from msplatform.results.axis_response_samples import FILENAME, write_axis_response_samples
 
@@ -50,7 +51,7 @@ class ReflectronAxisExportTests(unittest.TestCase):
         target = self.root / "axis.csv"
         before = (self.manifest.read_bytes(), self.table.read_bytes())
         with patch.object(export, "_BATCH_SIZE", 2):
-            record = export.export_csv("reflectron-axis-samples", self.manifest, target)
+            record = export_csv("reflectron-axis-samples", self.manifest, target)
         self.assertEqual(record["sha256"], file_record(target)["sha256"])
         with target.open(encoding="utf-8", newline="") as stream:
             rows = list(csv.reader(stream))
@@ -65,24 +66,24 @@ class ReflectronAxisExportTests(unittest.TestCase):
         responses.reverse()
         self.write_manifest()
         with self.assertRaisesRegex(ValueError, "response.*order"):
-            export.export_csv("reflectron-axis-samples", self.manifest, target)
+            export_csv("reflectron-axis-samples", self.manifest, target)
         self.assertFalse(target.exists())
 
         responses.reverse()
         axis["data"]["axis_parquet"]["sha256"] = "0" * 64
         self.write_manifest()
         with self.assertRaisesRegex((AssertionError, ValueError), "hash|SHA"):
-            export.export_csv("reflectron-axis-samples", self.manifest, target)
+            export_csv("reflectron-axis-samples", self.manifest, target)
         self.assertFalse(target.exists())
 
     def test_export_rejects_existing_file_and_managed_directory(self):
         target = self.root / "previous.csv"
         target.write_bytes(b"keep")
         with self.assertRaises(FileExistsError):
-            export.export_csv("reflectron-axis-samples", self.manifest, target)
+            export_csv("reflectron-axis-samples", self.manifest, target)
         self.assertEqual(target.read_bytes(), b"keep")
 
         managed = self.published / "axis.csv"
         with self.assertRaisesRegex(ValueError, "inside|outside"):
-            export.export_csv("reflectron-axis-samples", self.manifest, managed)
+            export_csv("reflectron-axis-samples", self.manifest, managed)
         self.assertFalse(managed.exists())
diff --git a/tests/contracts/test_source_mapping_bin_product.py b/tests/contracts/test_source_mapping_bin_product.py
index 153f966e3cd5f0936a2c4ea64a05428b7682d9f5..2118868ee4de0067cec5a4d06a3d569f49a3833d 100644
--- a/tests/contracts/test_source_mapping_bin_product.py
+++ b/tests/contracts/test_source_mapping_bin_product.py
@@ -9,7 +9,7 @@ import pandas as pd
 import pyarrow as pa
 import pyarrow.parquet as pq
 from msplatform.io.manifest_records import file_record
-from msplatform.results.export import export_csv
+from msplatform.applications.results_export import export_csv
 from msplatform.results.peak_spectrum import write_source_mapping_bins, read_source_mapping_bins
 
 
diff --git a/tests/contracts/test_truncation_diagnostics.py b/tests/contracts/test_truncation_diagnostics.py
index 13cf0f8aba504ddd886f543a7171cc75dc170a07..cdc75ba5c013d5018010db02115fe76c36d8d20a 100644
--- a/tests/contracts/test_truncation_diagnostics.py
+++ b/tests/contracts/test_truncation_diagnostics.py
@@ -25,7 +25,7 @@ from msplatform.inputs.oa_truncation import OaTruncationRequest
 from msplatform.storage import ArtifactStore
 from msplatform.io.file_identity import file_sha256
 from msplatform.io.manifest_records import file_record
-from msplatform.results.export import export_csv
+from msplatform.applications.results_export import export_csv
 from msplatform.results.oa_truncation import (read_truncation_metrics,
     write_truncation_metrics, metrics_schema, COLUMNS)
 
@@ -273,7 +273,7 @@ class TruncationProductReaderTests(unittest.TestCase):
             self.assertEqual(before, {path.name: path.read_bytes() for path in publication.iterdir()})
 
     def test_export_preserves_a_target_created_at_the_publication_boundary(self):
-        from msplatform.results import export
+        from msplatform.applications import results_export
 
         with tempfile.TemporaryDirectory() as temp:
             root = Path(temp)
@@ -282,7 +282,7 @@ class TruncationProductReaderTests(unittest.TestCase):
             _, _, summary = self.fixture(publication)
             original = {path.name: path.read_bytes() for path in publication.iterdir()}
             output = root / "report.csv"
-            actual_publish = export.publish_new_file
+            actual_publish = results_export.publish_new_file
 
             def concurrent_writer(temporary, target):
                 self.assertEqual(target, output)
@@ -290,7 +290,7 @@ class TruncationProductReaderTests(unittest.TestCase):
                 target.write_bytes(b"another writer's result")
                 actual_publish(temporary, target)
 
-            with patch.object(export, "publish_new_file", side_effect=concurrent_writer):
+            with patch.object(results_export, "publish_new_file", side_effect=concurrent_writer):
                 with self.assertRaises(FileExistsError):
                     export_csv("oa-truncation", summary, output)
             self.assertEqual(output.read_bytes(), b"another writer's result")
