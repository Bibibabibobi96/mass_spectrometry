"""Exact stopped collision observations; no commercial solver."""
import csv
import json
import math
from pathlib import Path
import tempfile
import unittest

from msplatform.io.ip_collision_observations import (
    HS1_COLUMNS, HS1_WIRE, RNG_COLUMNS, RNG_FORMAT, RNG_NAME, RNG_WIRE,
    decode_owned_hs1_wire, decode_owned_rng_wire, publish_rng_observations,
    read_hs1_observation, read_rng_observations,
)
from msplatform.io.manifest_records import file_record


class IpCollisionObservationTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name).resolve()

    def wire(self, name, columns, rows):
        path = self.root / name
        with path.open("w", newline="", encoding="utf-8") as stream:
            out = csv.writer(stream)
            out.writerow(columns)
            out.writerows(rows)
        return path

    def test_rng_cold_round_trip_preserves_native_order_and_exact_ids(self):
        wire = self.wire(RNG_WIRE, RNG_COLUMNS, [(2, 2**53 + 1, 150), (1, 7, 42)])
        expected = [dict(particle_id=2, global_particle_id=2**53 + 1, seed=150),
                    dict(particle_id=1, global_particle_id=7, seed=42)]
        target = self.root / RNG_NAME
        publish_rng_observations(target, decode_owned_rng_wire(file_record(wire)))
        wire.unlink()
        record = {**file_record(target), "format": RNG_FORMAT}
        self.assertEqual(list(read_rng_observations(record)), expected)
        with self.assertRaisesRegex(ValueError, "format differs"):
            list(read_rng_observations({**record, "format": "csv"}))
        target.write_bytes(target.read_bytes() + b"stale")
        with self.assertRaises((ValueError, AssertionError)):
            list(read_rng_observations(record))

    def test_rng_wire_rejects_bad_rows_without_emitting_a_typed_product(self):
        for rows in ([], [(1, 2, 3), (2, 2, 4)], [(1, 2, 3), (1, 3, 4)],
                     [(1, 2, "3.5")], [(1, 2, 0)], [(1, 2**63, 3)], [(1, 2, 3, 4)]):
            with self.subTest(rows=rows):
                wire = self.wire(RNG_WIRE, RNG_COLUMNS, rows)
                target = self.root / RNG_NAME
                with self.assertRaises(ValueError):
                    publish_rng_observations(target, decode_owned_rng_wire(file_record(wire)))
                self.assertFalse(target.exists())
        wire = self.wire(RNG_WIRE, RNG_COLUMNS[::-1], [(1, 2, 3)])
        with self.assertRaisesRegex(ValueError, "header differs"):
            list(decode_owned_rng_wire(file_record(wire)))
        with self.assertRaisesRegex(ValueError, "exact declared file"):
            list(read_rng_observations({**file_record(wire), "format": RNG_FORMAT}))

    def test_hs1_receipt_retains_two_ordered_actual_phases_and_types(self):
        fields = (28.0, 300.0, "-0.0", "1.25e-19", 0.045, 10, 153, 0, 0)
        wire = self.wire(HS1_WIRE, HS1_COLUMNS,
                         [("before_init", *fields), ("after_init", *fields[:-2], 0, 1)])
        doc = decode_owned_hs1_wire(file_record(wire))
        wire.unlink()
        rows = read_hs1_observation(json.loads(json.dumps(doc)))
        self.assertEqual([row["phase"] for row in rows], ["before_init", "after_init"])
        self.assertEqual([row["trace_level"] for row in rows], [0, 1])
        self.assertEqual(rows[1]["random_seed"], 153)
        self.assertIs(type(rows[1]["random_seed"]), int)
        self.assertIs(type(rows[0]["temperature_k"]), float)
        self.assertEqual(math.copysign(1, rows[0]["pressure_pa"]), -1)
        for amend in ({"schema_version": True}, {"role": "legacy_csv"}, {"rows": rows[::-1]},
                      {"rows": [rows[0], {**rows[1], "random_seed": 153.0}]},
                      {"rows": [rows[0], {**rows[1], "trace_level": True}]}):
            with self.subTest(amend=amend):
                with self.assertRaisesRegex(ValueError, "HS1 observation"):
                    read_hs1_observation({**doc, **amend})

    def test_hs1_wire_refuses_missing_duplicate_or_excess_phase_and_bad_cells(self):
        base = ("before_init", 28, 300, 0, 1e-19, 0.045, 10, 153, 0, 0)
        after = ("after_init", *base[1:])
        for rows in ([base], [base, base], [after, base], [base, after, after],
                     [base, (*after[:-1], "0.5")], [base, (after[0], "nan", *after[2:])]):
            with self.subTest(rows=rows):
                path = self.wire(HS1_WIRE, HS1_COLUMNS, rows)
                with self.assertRaises(ValueError):
                    decode_owned_hs1_wire(file_record(path))
        path = self.wire(HS1_WIRE, HS1_COLUMNS, [base, after])
        prior = file_record(path)
        path.write_bytes(path.read_bytes() + b"\n")
        with self.assertRaises((ValueError, AssertionError)):
            decode_owned_hs1_wire(prior)


if __name__ == "__main__":
    unittest.main()
