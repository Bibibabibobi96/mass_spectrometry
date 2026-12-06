"""Software-only checks for the exact private COMSOL RF source wire."""

from __future__ import annotations

import csv
import json
import struct

import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from msplatform.adapters.comsol import rf_source_wire as wire
from msplatform.io.file_identity import file_sha256
from msplatform.io.release_state_table import read_release_state_table, write_release_state_table


def make_source(tmp_path):
    source = tmp_path / "source.parquet"
    row = dict(particle_id=2**53 + 1, birth_time_s=0.125e-6, x_mm=1.5, y_mm=-2.5,
               z_mm=0.0, vx_m_s=12.25, vy_m_s=-9.5, vz_m_s=1.0, mass_amu=100.25,
               charge_state=-2)
    return source, row, write_release_state_table(source, [row])["sha256"]


class ComsolRfSourceWireTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)

    def test_private_wire_preserves_exact_heading_id_and_phase_space(self):
        source, expected, digest = make_source(self.root)
        target = self.root / "solver-source.csv"
        assert wire.materialize_rf_source_wire(source, digest.lower(), target) == target
        assert target.read_bytes().splitlines()[0] == (
            b"particle_id,birth_time_s,x_mm,y_mm,z_mm,vx_m_s,vy_m_s,vz_m_s,mass_amu,charge_state"
        )
        with target.open(newline="") as stream:
            row, = csv.DictReader(stream)
        assert row["particle_id"] == str(2**53 + 1)
        assert int(row["charge_state"]) == expected["charge_state"]
        assert {key: float(row[key]) for key, value in expected.items() if isinstance(value, float)} == {
            key: value for key, value in expected.items() if isinstance(value, float)
        }
        assert file_sha256(source) == digest
        with self.assertRaises(FileExistsError):
            wire.materialize_rf_source_wire(source, digest, target)
        assert {item.name for item in self.root.iterdir()} == {source.name, target.name}


    def test_recorded_finite_sources_preserve_wire_order_and_float_bits(self):
        from msplatform.components.rf_multipole import source_validation

        directory = Path(source_validation.__file__).parent / "config" / "sources"
        for name, mode in (
            ("rf_multipole_family_mother_sample_v1_100", "planar"),
            ("rf_multipole_family_mother_sample_v1_1000", "planar"),
            ("rf_octupole_continuous_axial_volume_snapshot_v1_100", "volume"),
            ("rf_octupole_continuous_axial_volume_snapshot_v1_1000", "volume"),
        ):
            with self.subTest(source=name):
                receipt = json.loads((directory / f"{name}.recorded.receipt.json").read_bytes())
                source = directory / receipt["particle_source"]["path"]
                digest = receipt["particle_source"]["sha256"]
                target = self.root / f"{name}.csv"
                wire.materialize_rf_source_wire(source, digest, target)
                with target.open(newline="") as stream:
                    for original, row in zip(read_release_state_table(source), csv.DictReader(stream), strict=True):
                        self.assertEqual(list(original), list(row))
                        for column, value in original.items():
                            if column in {"particle_id", "charge_state"}:
                                self.assertEqual(int(row[column]), value)
                            else:
                                self.assertEqual(struct.pack("<d", float(row[column])), struct.pack("<d", value))
                self.assertEqual(file_sha256(source), digest)
                self.assertEqual(receipt["mode"], mode)
                if mode == "planar":
                    self.assertEqual(file_sha256(target), receipt["recorded_origin"]["source_sha256"])

    def test_wrong_hash_and_csv_authority_are_refused(self):
        source, _, digest = make_source(self.root)
        target = self.root / "solver-source.csv"
        with self.assertRaisesRegex(ValueError, "differs from preflight"):
            wire.materialize_rf_source_wire(source, "0" * 64, target)
        source = source.rename(self.root / "retired.csv")
        with self.assertRaisesRegex(ValueError, "requires Parquet"):
            wire.materialize_rf_source_wire(source, digest, target)
        assert not target.exists()


    def test_source_changed_during_conversion_never_publishes_wire(self):
        source, row, digest = make_source(self.root)
        target = self.root / "solver-source.csv"
        actual_read = wire.read_release_state_table

        def moving_source(path):
            result = actual_read(path)
            write_release_state_table(path, [dict(row, z_mm=7.0)])
            return result

        with patch.object(wire, "read_release_state_table", moving_source), \
                self.assertRaisesRegex(ValueError, "changed while materializing"):
            wire.materialize_rf_source_wire(source, digest, target)
        assert sorted(self.root.iterdir()) == [source]
