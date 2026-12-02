"""Cold product I/O regressions; no particle propagation or solver execution."""
import csv
import json
from pathlib import Path
import tempfile
import unittest

import pyarrow.parquet as pq

from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS
from msplatform.results.ip_particle_state import (
    FORMAT, particle_state_path, read_particle_state, write_particle_state,
)


class IPParticleStateTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.run = Path(self.temporary.name)
        (self.run / "inputs").mkdir()
        (self.run / "results").mkdir()
        self.config = dict(particle_state_format=FORMAT,
                           source=dict(species=dict(mass_amu=524, charge_state=1), particle_count=1))
        self.freeze()
        self.row = dict(zip(PARTICLE_STATE_COLUMNS,
                            [2**53 + 1, "source", "alive", "none", *([0.0] * 13)]))

    def freeze(self):
        (self.run / "inputs/resolved_model.json").write_text(json.dumps(self.config))

    def test_typed_cold_read_no_csv_mirror(self):
        path = write_particle_state(self.run, [self.row], self.config)
        self.assertEqual(particle_state_path(self.run), path)
        self.assertEqual(read_particle_state(path), [self.row])
        self.assertFalse((self.run / "results/particle_state.csv").exists())
        info = json.loads(pq.read_schema(path).metadata[b"msplatform"])
        self.assertEqual(info["denominator"]["count"], 1)
        self.assertEqual(info["units"]["velocity_x_m_s"], "m/s")

    def test_empty_typed_product(self):
        self.assertEqual(read_particle_state(write_particle_state(self.run, [], self.config)), [])

    def test_missing_current_never_falls_back_to_csv(self):
        self.write_legacy()
        with self.assertRaisesRegex(ValueError, "missing declared"):
            particle_state_path(self.run)

    def write_legacy(self):
        path = self.run / "results/particle_state.csv"
        with path.open("w", newline="") as stream:
            writer = csv.DictWriter(stream, fieldnames=PARTICLE_STATE_COLUMNS)
            writer.writeheader()
            writer.writerow(self.row)
        return path

    def test_exact_historical_csv_read_only(self):
        self.config.pop("particle_state_format")
        self.freeze()
        path = self.write_legacy()
        before = path.read_bytes()
        self.assertEqual(particle_state_path(self.run), path)
        self.assertEqual(int(read_particle_state(path)[0]["particle_id"]), 2**53 + 1)
        self.assertEqual(path.read_bytes(), before)

    def test_ambiguous_and_corrupt_fail_closed(self):
        path = write_particle_state(self.run, [self.row], self.config)
        self.write_legacy()
        with self.assertRaisesRegex(ValueError, "ambiguous"):
            particle_state_path(self.run)
        path.write_bytes(b"corrupt")
        with self.assertRaises(Exception):
            read_particle_state(path)

    def test_nonfinite_rejected(self):
        self.row["time_us"] = float("nan")
        with self.assertRaisesRegex(ValueError, "nonfinite"):
            write_particle_state(self.run, [self.row], self.config)

    def test_bad_units_and_schema_rejected(self):
        path = write_particle_state(self.run, [self.row], self.config)
        table = pq.read_table(path)
        metadata = json.loads(table.schema.metadata[b"msplatform"])
        metadata["units"]["time_us"] = "s"
        table = table.replace_schema_metadata({b"msplatform": json.dumps(metadata).encode()})
        pq.write_table(table, path)
        with self.assertRaisesRegex(ValueError, "schema"):
            read_particle_state(path)

    def test_gui_comparison_consumes_typed_and_exact_historical_products(self):
        from msplatform.backends.simion.ip_gui_replay import _compare_tables
        path = write_particle_state(self.run, [self.row], self.config)
        historical = self.write_legacy()
        self.assertTrue(_compare_tables(path, historical)["passed"])

    def test_parquet_requires_frozen_declaration(self):
        write_particle_state(self.run, [self.row], self.config)
        self.config.pop("particle_state_format")
        self.freeze()
        with self.assertRaisesRegex(ValueError, "explicit frozen"):
            particle_state_path(self.run)
        with self.assertRaisesRegex(ValueError, "explicit frozen"):
            write_particle_state(self.run, [self.row], self.config)

    def test_invalid_metadata_types_consistently_raise_value_error(self):
        path = write_particle_state(self.run, [self.row], self.config)
        table = pq.read_table(path)
        original = json.loads(table.schema.metadata[b"msplatform"])
        malformed = [[], None, "metadata"]
        malformed += [{**original, key: value}
                      for key in ("clock", "frame", "species", "denominator")
                      for value in (None, [], "invalid", 7)]
        for metadata in malformed:
            with self.subTest(metadata=metadata):
                invalid = table.replace_schema_metadata({b"msplatform": json.dumps(metadata).encode()})
                pq.write_table(invalid, path)
                with self.assertRaises(ValueError):
                    read_particle_state(path)
