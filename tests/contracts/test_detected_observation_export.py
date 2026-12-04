"""Opt-in detected views retain source lineage and never apply centering twice."""
import json
from copy import deepcopy
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest

import pandas as pd

from msplatform.applications.oa_peak_analysis import _write_single
from msplatform.results.single_reflection_particle_table import (
    read_particle_table, read_detected_observation_export,
)
from msplatform.applications.oa_peak_analysis import calculate_peak_comparison
from msplatform.inputs.oa_peak_comparison import OaPeakComparisonRequest
from msplatform.storage import ArtifactStore


class DetectedObservationExportTests(unittest.TestCase):
    def test_forged_but_rehashed_roles_types_source_facts_and_centers_are_rejected(self):
        import pyarrow.parquet as pq
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "events.csv"
            source.write_text("Ion,TofUs,XMm,YMm\n3,1.0,101,21\n7,1.1,102,22\n11,1.3,103,23\n", encoding="utf-8")
            result = _write_single(source, root, 10., detector_center_x_mm=100., detector_center_y_mm=20.,
                                    export_detected_observations=True)
            reference = result["detected_observation_export"]
            path = root / reference["path"]
            table = pq.read_table(path)
            original = json.loads(table.schema.metadata[b"msplatform"])
            changes = [
                ("boolean version", lambda h: h.update(schema_version=True)),
                ("unknown version", lambda h: h.update(schema_version=2)),
                ("float version", lambda h: h.update(schema_version=1.0)),
                ("population", lambda h: h.update(population_basis="complete_mother")),
                ("time role", lambda h: h["time_reference"].update(kind="native_birth_verified")),
                ("time unit", lambda h: h["time_reference"].update(unit="s")),
                ("row type", lambda h: h.update(stored_rows=3.0)),
                ("source count", lambda h: h["source_input"].update(source_rows=99)),
                ("source ID basis", lambda h: h["source_input"].update(particle_id_generated=True)),
                ("normalization version", lambda h: h["source_input"]["normalization"].update(schema_version=True)),
                ("selection", lambda h: h["source_input"]["normalization"].update(selection="all_rows")),
                ("column map", lambda h: h["source_input"]["normalization"].update(selected_columns={})),
                ("boolean center", lambda h: h["source_input"]["normalization"]["detector_coordinates"].update(applied_center_mm={"x": True, "y": 20.})),
                ("missing offset", lambda h: h["source_input"]["normalization"]["detector_coordinates"].update(applied_center_mm={"x": 100.})),
                ("extra offset", lambda h: h["source_input"]["normalization"]["detector_coordinates"].update(applied_center_mm={"x": 100., "y": 20., "z": 0.})),
                ("nonfinite center", lambda h: h["source_input"]["normalization"]["detector_coordinates"].update(applied_center_mm={"x": float("nan"), "y": 20.})),
                ("absent center", lambda h: h["source_input"]["normalization"]["detector_coordinates"].update(applied_center_mm=None)),
                ("already local ambiguity", lambda h: h["source_input"]["normalization"]["detector_coordinates"].update(operation="already_local")),
                ("no coordinate ambiguity", lambda h: h["source_input"]["normalization"]["detector_coordinates"].update(operation="not_recorded")),
            ]
            for name, change in changes:
                with self.subTest(name=name):
                    header = deepcopy(original)
                    change(header)
                    metadata = dict(table.schema.metadata)
                    metadata[b"msplatform"] = json.dumps(header).encode()
                    pq.write_table(table.replace_schema_metadata(metadata), path)
                    forged = dict(reference, **file_record(path, recorded_path=Path(path.name)))
                    with self.assertRaises(ValueError):
                        read_detected_observation_export(root, forged)
            pq.write_table(table, path)
            valid = dict(reference, **file_record(path, recorded_path=Path(path.name)))
            for changed in (dict(valid, schema_version=True), dict(valid, schema_version=1.0), dict(valid, rows=3.0)):
                with self.assertRaises(ValueError):
                    read_detected_observation_export(root, changed)

    def test_explicit_export_reanalysis_preserves_center_ids_missing_values_and_source(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "events.csv"
            original = ("Ion,TofUs,XMm,YMm,Hit,Event,EnergyEv\n"
                "9007199254740993,71.0000,101.25,20.25,true,detector_crossing,5\n"
                "17,71.0001,99.5,19.5,true,detector_crossing,\n"
                "9223372036854775807,71.0003,102,21,true,detector_crossing,6\n"
                "91,,0,0,false,miss,\n").encode()
            source.write_bytes(original)
            expected, imported = read_particle_table(source, 100., 20.)
            first = _write_single(source, root / "first", 524., label="same view",
                detector_center_x_mm=100., detector_center_y_mm=20., result_schema_version=4,
                export_detected_observations=True)
            reference = first["detected_observation_export"]
            exported, metadata = read_detected_observation_export(root / "first", reference)
            pd.testing.assert_frame_equal(exported, expected, check_exact=True)
            self.assertEqual(exported.particle_id.tolist(), [9007199254740993, 17, 9223372036854775807])
            self.assertEqual(metadata["source_rows"], 4)
            self.assertEqual(metadata["detected_rows"], 3)
            self.assertEqual(metadata["missed_rows"], 1)
            self.assertEqual(metadata["normalization"], imported["normalization"])
            self.assertEqual(metadata["normalization"]["detector_coordinates"]["applied_center_mm"], {"x": 100., "y": 20.})
            self.assertEqual(metadata["source_provenance"]["sha256"], first["input"]["sha256"])
            path = root / "first" / reference["path"]
            reread, _ = read_particle_table(path, 999., -1000.)
            pd.testing.assert_frame_equal(reread, expected, check_exact=True)
            second = _write_single(path, root / "second", 524., label="same view", result_schema_version=4)
            self.assertEqual(second["metrics"], first["metrics"])
            self.assertEqual(second["input"]["source_provenance"]["sha256"], first["input"]["sha256"])
            self.assertNotEqual(second["input"]["sha256"], first["input"]["sha256"])
            self.assertEqual((root / "second/peak_overview.png").read_bytes(), (root / "first/peak_overview.png").read_bytes())
            self.assertIsNone(second["detected_observation_export"])
            self.assertFalse((root / "second/detected_observations.parquet").exists())
            self.assertFalse(list(root.rglob("particles_normalized.csv")))
            self.assertEqual(source.read_bytes(), original)
            with path.open("ab") as stream:
                stream.write(b"tampered")
            with self.assertRaises((ValueError, AssertionError)):
                read_detected_observation_export(root / "first", reference)

    def test_generated_id_and_declared_event_provenance_cannot_be_upgraded_by_export(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "human.csv"
            source.write_text("TofUs\n1.0\n1.1\n1.3\n", encoding="utf-8")
            first = _write_single(source, root / "first", 10., declared_event="operator_selection",
                                   export_detected_observations=True)
            path = root / "first" / first["detected_observation_export"]["path"]
            _, imported = read_particle_table(path, 123., 456.)
            self.assertTrue(imported["particle_id_generated"])
            self.assertEqual(imported["normalization"]["declared_event"], "operator_selection")
            with self.assertRaisesRegex(ValueError, "generated"):
                calculate_peak_comparison(OaPeakComparisonRequest(path, path, 10., paired_particle_ids_required=True), artifact_store=ArtifactStore(root / "paired"), budget_bytes=20_000_000)
            with self.assertRaisesRegex(ValueError, "already bind"):
                read_particle_table(path, 123., 456., declared_event="changed")
            self.assertFalse(list((root / "paired").rglob("run_manifest.json")))

    def test_actual_single_cli_export_is_explicit_and_already_local_columns_are_preserved(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = root / "local.csv"
            source.write_text("Ion,TofUs,detector_local_x_mm,detector_local_y_mm\n"
                              "3,1.0,0.25,0\n7,1.1,0.5,0\n11,1.3,1.0,0\n", encoding="utf-8")
            output = root / "cli"
            completed = subprocess.run([sys.executable, "-I", "-m",
                "msplatform.cli", "oa-peak", "single", str(source),
                "--mass", "10", "--artifact-root", str(output), "--reserve-bytes", "20000000", "--detector-center-x-mm", "1000",
                "--export-detected-observations"], cwd=root, capture_output=True, text=True, timeout=60)
            self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
            publication = json.loads(completed.stdout)
            result_path = Path(publication["metrics"]["path"])
            result = json.loads(result_path.read_text())
            frame, imported = read_detected_observation_export(result_path.parent, result["detected_observation_export"])
            self.assertEqual(frame.detector_x_mm.tolist(), [.25, .5, 1.])
            self.assertEqual(imported["normalization"]["detector_coordinates"]["operation"], "already_local")
            self.assertIsNone(imported["normalization"]["detector_coordinates"]["applied_center_mm"])

    def test_store_publication_retains_only_requested_view_and_preserves_cold_source(self):
        from msplatform.io.manifest_records import file_record
        from msplatform.storage import ArtifactStore
        from msplatform.applications.oa_historical_detector import publish_historical_comsol_report
        from tests.contracts.test_historical_comsol_report import HistoricalComsolReportTests
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            source = HistoricalComsolReportTests().make_source(root)
            before = {path: path.read_bytes() for path in source.rglob("*") if path.is_file()}
            store = ArtifactStore(root / "store", high_water_bytes=100_000_000,
                                  low_water_bytes=80_000_000, safety_bytes=0)
            for requested in (False, True):
                run, published = publish_historical_comsol_report(file_record(source / "run_manifest.json"),
                    mode="design_candidate", request_output="results/request.json", events_output="results/events.csv",
                    analysis_contract_input="analysis_contract", geometry_input="geometry", store=store,
                    reserve_bytes=20_000_000, export_detected_observations=requested)
                self.assertEqual(published, store.inspect_run(run))
                output = published / "results"
                result = json.loads((output / "metrics.json").read_text())
                expected = {"metrics.json", "spectra.parquet", "peak_overview.png"}
                if requested:
                    expected.add("detected_observations.parquet")
                    frame, imported = read_detected_observation_export(output, result["detected_observation_export"])
                    self.assertEqual(len(frame), 100)
                    self.assertEqual(imported["source_rows"], 100)
                else:
                    self.assertIsNone(result["detected_observation_export"])
                self.assertEqual({path.name for path in output.iterdir()}, expected)
            self.assertEqual(before, {path: path.read_bytes() for path in before})
