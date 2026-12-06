"""Software-only proof for the paired-pulse typed birth authority."""

import json
from pathlib import Path
import struct
import tempfile
import unittest

from msplatform.applications.paired_accelerator_pulse import _read_frozen_pulse_collection
from msplatform.io.manifest_records import file_record
from msplatform.io.paired_pulse_source_table import read_source_table, write_source_table
from tests.assembly.paired_accelerator.test_paired_accelerator_pulse_runtime import fixture


class PairedPulseSourceTableTests(unittest.TestCase):
    def configured(self, root):
        plan_path, _, _ = fixture(root)
        plan = json.loads(plan_path.read_text(encoding="utf-8"))
        rows = read_source_table(plan["source_table"], frame_id=plan["frame_id"],
            clock_epoch_id=plan["clock_epoch_id"], source_time_us=plan["source_time_us"],
            expected_particle_ids=plan["selected_particle_ids"])
        collected, _ = _read_frozen_pulse_collection(plan["input_records"], "trajectory")
        energy = {row["particle_id"]: row["kinetic_energy_eV"] for row in collected["native_shared_states"]
                  if row["candidate_time_us"] == plan["source_time_us"]}
        for row in rows:
            row["kinetic_energy_eV"] = energy[row["particle_id"]]
        scope = {key: plan[key] for key in ("frame_id", "clock_epoch_id", "source_time_us")}
        return rows, scope, plan["selected_particle_ids"]

    def test_exact_production_fixture_rows_and_identity(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows, scope, ids = self.configured(root)
            rows[0]["vx_m_per_s"] = float.fromhex("0x1.3880000000001p+10")
            rows[1]["x_mm"] = -0.0
            first = write_source_table(root/"candidate.parquet", rows, **scope)
            decoded = read_source_table(first, expected_particle_ids=ids, **scope)
            self.assertEqual(ids, [41, 7])
            for expected, actual in zip(rows, decoded, strict=True):
                self.assertEqual(expected, actual)
                for key, value in expected.items():
                    if type(value) is float:
                        self.assertEqual(struct.pack(">d", value), struct.pack(">d", actual[key]))
            second = write_source_table(root/"second.parquet", decoded, **scope)
            self.assertEqual(first["content_sha256"], second["content_sha256"])
            self.assertEqual(len(list(root.glob("*.csv"))), 0)

    def test_order_frame_clock_and_byte_changes_fail(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows, scope, ids = self.configured(root)
            target = root/"candidate.parquet"
            record = write_source_table(target, rows, **scope)
            with self.assertRaisesRegex(ValueError, "cohort order"):
                read_source_table(record, expected_particle_ids=ids[::-1], **scope)
            for key, value in (("frame_id", "other"), ("clock_epoch_id", "other"), ("source_time_us", 0)):
                with self.subTest(key=key), self.assertRaisesRegex(ValueError, "schema, frame or clock"):
                    read_source_table(record, expected_particle_ids=ids, **dict(scope, **{key: value}))
            target.write_bytes(target.read_bytes() + b"mutation")
            with self.assertRaisesRegex((AssertionError, ValueError), "byte count"):
                read_source_table(record, expected_particle_ids=ids, **scope)

    def test_reseal_cannot_hide_a_changed_scientific_value(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows, scope, ids = self.configured(root)
            anchored = write_source_table(root/"anchored.parquet", rows, **scope)
            changed = [dict(row) for row in rows]
            changed[0]["z_mm"] += 0.125
            path = root/"changed.parquet"
            fresh = write_source_table(path, changed, **scope)
            self.assertNotEqual(anchored["content_sha256"], fresh["content_sha256"])
            published = dict(anchored, **file_record(path, "required_evidence"))
            with self.assertRaisesRegex(ValueError, "birth content"):
                read_source_table(published, expected_particle_ids=ids, **scope)

    def test_no_csv_fallback_or_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            rows, scope, ids = self.configured(root)
            target = root/"candidate.parquet"
            record = write_source_table(target, rows, **scope)
            with self.assertRaises(FileExistsError):
                write_source_table(target, rows, **scope)
            target.unlink()
            with self.assertRaises(FileNotFoundError):
                read_source_table(record, expected_particle_ids=ids, **scope)
