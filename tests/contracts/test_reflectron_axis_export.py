"""Exercise the public CSV export of a typed reflectron response product."""

import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.io.manifest_records import file_record
from msplatform.applications.results_export import export_csv
from msplatform.results import export
from msplatform.results.axis_response_samples import FILENAME, write_axis_response_samples


class ReflectronAxisExportTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        self.published = self.root / "published"
        self.published.mkdir()
        self.columns = ["x_mm", "basis_1_V", "basis_2_V"]
        self.rows = [(0.0, 10000.0, 3000.0), (0.1, 9000.0, 4000.0), (0.3, 8000.0, 5000.0)]
        native = self.root / "native.csv"
        with native.open("w", encoding="utf-8", newline="") as stream:
            writer = csv.writer(stream)
            writer.writerow(self.columns)
            writer.writerows(self.rows)
        self.table = self.published / FILENAME
        write_axis_response_samples(native, self.table, count=2)
        record = file_record(self.table)
        self.manifest = self.published / "run_manifest.json"
        self.document = dict(
            schema_version=2, role="simulation_run_manifest", run_id="axis-export-fixture",
            status="success", inputs={}, outputs=[record],
            products={"axis": dict(
                schema_version=2, kind="axis_response_samples", status="complete",
                metadata=dict(binding={"responses": [{"response_id": 1}, {"response_id": 2}]},
                              maximum_x_mm=0.3, samples_unit="V", position_unit="mm",
                              basis_normalization_v=10000.0),
                data={"axis_parquet": record},
            )},
        )
        self.write_manifest()

    def write_manifest(self):
        self.manifest.write_text(json.dumps(self.document), encoding="utf-8")

    def test_external_export_round_trips_order_and_values_across_batches(self):
        target = self.root / "axis.csv"
        before = (self.manifest.read_bytes(), self.table.read_bytes())
        with patch.object(export, "_BATCH_SIZE", 2):
            record = export_csv("reflectron-axis-samples", self.manifest, target)
        self.assertEqual(record["sha256"], file_record(target)["sha256"])
        with target.open(encoding="utf-8", newline="") as stream:
            rows = list(csv.reader(stream))
        self.assertEqual(rows[0], self.columns)
        self.assertEqual([tuple(map(float, row)) for row in rows[1:]], self.rows)
        self.assertEqual((self.manifest.read_bytes(), self.table.read_bytes()), before)

    def test_export_rejects_mismatched_response_order_and_bad_source_hash(self):
        target = self.root / "axis.csv"
        axis = self.document["products"]["axis"]
        responses = axis["metadata"]["binding"]["responses"]
        responses.reverse()
        self.write_manifest()
        with self.assertRaisesRegex(ValueError, "response.*order"):
            export_csv("reflectron-axis-samples", self.manifest, target)
        self.assertFalse(target.exists())

        responses.reverse()
        axis["data"]["axis_parquet"]["sha256"] = "0" * 64
        self.write_manifest()
        with self.assertRaisesRegex((AssertionError, ValueError), "hash|SHA"):
            export_csv("reflectron-axis-samples", self.manifest, target)
        self.assertFalse(target.exists())

    def test_export_rejects_existing_file_and_managed_directory(self):
        target = self.root / "previous.csv"
        target.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            export_csv("reflectron-axis-samples", self.manifest, target)
        self.assertEqual(target.read_bytes(), b"keep")

        managed = self.published / "axis.csv"
        with self.assertRaisesRegex(ValueError, "inside|outside"):
            export_csv("reflectron-axis-samples", self.manifest, managed)
        self.assertFalse(managed.exists())
