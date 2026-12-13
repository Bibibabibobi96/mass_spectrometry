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
        with self.assertRaisesRegex(ValueError, "requires its frozen resolved model"):
            read_particle_state(path)
        self.assertEqual(read_particle_state(path, config=self.config), [self.row])
        self.assertFalse((self.run / "results/particle_state.csv").exists())
        info = json.loads(pq.read_schema(path).metadata[b"msplatform"])
        self.assertEqual(info["denominator"]["count"], 1)
        self.assertEqual(info["units"]["velocity_x_m_s"], "m/s")

    def test_empty_typed_product(self):
        self.assertEqual(read_particle_state(write_particle_state(self.run, [], self.config), config=self.config), [])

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
            read_particle_state(path, config=self.config)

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
            read_particle_state(path, config=self.config)

    def test_gui_comparison_preserves_typed_canonical_state_and_exact_particle_identity(self):
        from msplatform.analysis.ip_gui_replay import compare_replay_rows

        path = write_particle_state(self.run, [self.row], self.config)
        recorded = read_particle_state(path, config=self.config)
        fields = PARTICLE_STATE_COLUMNS
        self.assertTrue(compare_replay_rows(fields, recorded, fields, [self.row])["passed"])
        self.assertFalse(compare_replay_rows(fields, recorded, fields,
            [dict(self.row, time_us=1.)])["passed"])
        with self.assertRaisesRegex(ValueError, "identity/event order mismatch: particle_id"):
            compare_replay_rows(fields, recorded, fields, [dict(self.row, particle_id=2**53)])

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
                    read_particle_state(path, config=self.config)

    def test_project_event_decoder_preserves_order_reason_clock_axes_and_units(self):
        from msplatform.results.ip_particle_state import project_event_rows
        rows = [dict(self.row, event=event, terminal_reason=reason, time_us=time,
                     axial_z_mm=1., transverse_x_mm=2., transverse_y_mm=3.,
                     velocity_axial_m_s=4000., velocity_x_m_s=5000., velocity_y_m_s=6000.)
                for event, reason, time in (("source", "none", 17.), ("terminal", "timeout", 19.))]
        for transformed in (False, True):
            config = {'coordinate_transform': {}} if transformed else {}
            decoded = list(project_event_rows(rows, config))
            self.assertEqual([(r['event'], r['reason'], r['t_us']) for r in decoded],
                             [('source', 'none', 17.), ('terminal', 'timeout', 19.)])
            self.assertEqual([decoded[0][key] for key in ('x_mm', 'y_mm', 'z_mm')],
                             [2., 3., 1.] if transformed else [1., 3., 2.])
            self.assertEqual([decoded[0][key] for key in ('vx_mm_us', 'vy_mm_us', 'vz_mm_us')],
                             [5., 6., 4.] if transformed else [4., 6., 5.])
