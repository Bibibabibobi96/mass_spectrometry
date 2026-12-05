"""The finite transport table retains the census, identity and export contract."""
import csv
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

import pyarrow as pa

from msplatform.adapters.simion.detector_census import analyze_simion_log
from msplatform.applications.oa_two_zone_simion import analyze_transport
from msplatform.io.manifest_records import file_record
from msplatform.applications.results_export import export_csv
from msplatform.results.oa_two_zone_products import open_transport_particles
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_oa_two_zone_transport import source


class TransportParticleTableTests(unittest.TestCase):
    def test_complete_recorded_cohort_typed_value_identity_and_tamper(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "run"
            ion, log = source(root)
            contract = root / "geometry.json"
            contract.write_text('{"simion_detector_marker":{"active_radius_mm":40}}')
            iob = root / "model.iob"
            iob.write_text("recorded fixture, no native solver")
            particles, diagnostics, summary = (root / name for name in
                ("particles.parquet", "diagnostics.json", "summary.json"))
            original = {path: path.read_bytes() for path in (ion, log, contract, iob)}
            with patch("subprocess.Popen", side_effect=AssertionError("no native solver")):
                analyze_transport(log, ion, contract, particles, diagnostics, summary, iob)
                report = json.loads(summary.read_text())
                self.assertEqual((report["emitted"], report["crossed"], report["hit"]), (100, 100, 100))
                self.assertNotIn("particle_csv", report)
                self.assertNotIn("HitParticleIds", json.loads(diagnostics.read_text()))
                with open_transport_particles(file_record(summary), batch_size=7) as (schema, batches):
                    batches = list(batches)
                    self.assertEqual(len(batches), 15)
                    actual = pa.Table.from_batches(batches, schema=schema).to_pandas()
                expected, _ = analyze_simion_log(log, ion, mode="functional_transport_n100",
                    distribution="fixedN100", detector_radius_mm=40, allow_incomplete_census=False)
                self.assertEqual(actual.to_dict("list"), expected.to_dict("list"))
                export = root.parent / "transport.csv"
                export_csv("oa-two-zone-particles", summary, export)
                with export.open(encoding="utf-8", newline="") as stream:
                    reader = csv.DictReader(stream)
                    self.assertEqual(reader.fieldnames, list(expected.columns))
                    self.assertEqual(list(reader), [
                        {name: str(value) for name, value in row.items()}
                        for row in actual.to_dict("records")
                    ])
                self.assertEqual(original, {path: path.read_bytes() for path in original})
                self.assertFalse(list(root.glob("*.csv")))
                particles.write_bytes(b"tampered")
                with self.assertRaises((ValueError, AssertionError)):
                    with open_transport_particles(file_record(summary)):
                        pass

    def test_incomplete_census_does_not_publish_particle_table(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ion, log = source(root)
            log.write_text(log.read_text().splitlines()[0] + "\n")
            contract = root / "geometry.json"
            contract.write_text('{"simion_detector_marker":{"active_radius_mm":40}}')
            output = root / "particles.parquet"
            with self.assertRaises(ValueError):
                analyze_transport(log, ion, contract, output, root/"diagnostics.json", root/"summary.json", root/"model.iob")
            self.assertFalse(output.exists())

    def test_complete_crossings_with_a_miss_preserve_the_failed_census(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ion, log = source(root)
            events = log.read_text().splitlines()
            events[-1] = events[-1].replace("x=0", "x=50").replace("r=0", "r=50")
            log.write_text("\n".join(events) + "\n")
            contract = root / "geometry.json"
            contract.write_text('{"simion_detector_marker":{"active_radius_mm":40}}')
            output, diagnostics, summary = (root / name for name in
                ("particles.parquet", "diagnostics.json", "summary.json"))
            with self.assertRaisesRegex(RuntimeError, "transport census failed"):
                analyze_transport(log, ion, contract, output, diagnostics, summary, root/"model.iob")
            census = json.loads(diagnostics.read_text())
            self.assertEqual((census["Emitted"], census["Crossed"], census["Hit"]), (100, 100, 99))
            self.assertEqual(census["HitParticleIds"], list(range(1, 100)))
            self.assertFalse(output.exists())
            self.assertFalse(summary.exists())
