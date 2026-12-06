from __future__ import annotations

import hashlib
import importlib
import tempfile
import unittest
from unittest.mock import patch
import json
from pathlib import Path

import numpy as np

from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.components.rf_multipole.official_particle_table import (
    generate,
    generate_canonical,
    main,
    write_canonical,
)


from msplatform.io.release_state_table import CANONICAL_COLUMNS, read_release_state_table, write_release_state_table


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"


REPO_ROOT = Path(__file__).resolve().parents[4]

class OfficialParticleTableTests(unittest.TestCase):
    def test_former_analysis_module_is_absent(self) -> None:
        with self.assertRaises(ModuleNotFoundError) as caught:
            importlib.import_module("msplatform.analysis.generate_official_particle_table")
        self.assertEqual(caught.exception.name, "msplatform.analysis.generate_official_particle_table")

    def test_n100_is_n1000_prefix(self) -> None:
        self.assertTrue(np.array_equal(generate(100), generate(1000)[:100]))

    def test_nonstandard_positive_count_preserves_master_prefix(self) -> None:
        rows = generate(25)
        self.assertEqual(rows.shape, (25, 11))
        self.assertTrue(np.array_equal(rows, generate(1000)[:25]))

    def test_invalid_count_is_rejected(self) -> None:
        for count in (0, -1, True, 1.5):
            with self.subTest(count=count):
                with self.assertRaisesRegex(ValueError, "positive integer"):
                    generate(count)

    def test_typed_reference_preserves_the_frozen_csv_and_native_ion_bytes(self) -> None:
        config = PROJECT_ROOT / "variants/quadrupole/config"
        reference = config / "particles/official_fixed_100_canonical.parquet"
        design = config / "resolved_design_official.json"
        native = config / "particles/official_fixed_100.ion"
        rows = read_release_state_table(reference)
        self.assertEqual([row["particle_id"] for row in rows], list(range(1, 101)))
        # Published pre-migration ASCII bytes are an independent scientific oracle.
        old_lines = [",".join(CANONICAL_COLUMNS)]
        for row in rows:
            old_lines.append(",".join(
                str(row[key]) if key in {"particle_id", "charge_state"}
                else format(row[key], ".17g") for key in CANONICAL_COLUMNS
            ))
        historical = ("\n".join(old_lines) + "\n").encode("ascii")
        self.assertEqual(
            hashlib.sha256(historical).hexdigest(),
            "3a04cfdd2a091f8cc979dd6180e5c7e072a5d96a87ed03768a606581d15d15c5",
        )
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            generated = root / "probe.parquet"
            write_canonical(generated, 100, design)
            expected = generate_canonical(100, json.loads(design.read_text()))
            self.assertEqual(read_release_state_table(generated), expected)
            args = ["official_particle_table", "--check", str(native),
                    "--check-canonical", str(generated), "--resolved-design", str(design)]
            with patch("sys.argv", args):
                main()
            self.assertEqual(read_release_state_table(generated), expected)
            expected[0]["vx_m_s"] = np.nextafter(expected[0]["vx_m_s"], 0).item()
            write_release_state_table(generated, expected)
            with patch("sys.argv", args), self.assertRaisesRegex(SystemExit, "differs from governed source"):
                main()
            regenerated_ion = root / "native.ion"
            with patch("sys.argv", ["official_particle_table", "--particles", "100", "--output", str(regenerated_ion)]):
                main()
            self.assertEqual(regenerated_ion.read_bytes(), native.read_bytes())
            with self.assertRaisesRegex(ValueError, "require a \\.parquet file"):
                write_canonical(root / "retired.csv", 100, design)
            self.assertFalse((root / "retired.csv").exists())

    def test_explicit_official_profile_binds_typed_receipt_without_old_csv(self) -> None:
        from msplatform.inputs import rf_runtime
        from msplatform.io.rf_transport_source import read_recorded_rf_source

        selector = "quadrupole_official_fixed_100"
        registry = PROJECT_ROOT / "config/runtime_profiles.json"
        original_load = rf_runtime._load

        def load_selected_profile(path):
            document = original_load(path)
            if path == registry:
                document["profiles"]["quadrupole_no_acceleration_full_length"]["particle_source_profile_id"] = selector
            return document

        with patch.object(rf_runtime, "_load", side_effect=load_selected_profile):
            runtime = rf_runtime.resolve_runtime_profile(
                REPO_ROOT, "rf_multipole_ion_optics", "quadrupole_no_acceleration_full_length")
        state = runtime["particle_source"]
        self.assertEqual(state["profile_id"], selector)
        self.assertEqual(state["canonical_table_format"], "release_state_parquet_v1")
        self.assertEqual(state["particle_count"], 100)
        table, receipt_path = Path(state["path"]), Path(state["recorded_source_receipt"]["path"])
        sha = state["recorded_source_receipt"]["sha256"]
        self.assertFalse(table.with_suffix(".csv").exists())
        receipt, rows = read_recorded_rf_source(table, receipt_path, expected_receipt_sha256=sha)
        self.assertEqual([row["particle_id"] for row in rows], list(range(1, 101)))
        self.assertEqual(receipt["recorded_origin"]["source_sha256"],
            "3A04CFDD2A091F8CC979DD6180E5C7E072A5D96A87ED03768A606581D15D15C5")
        with tempfile.TemporaryDirectory() as temporary:
            copy = Path(temporary) / receipt_path.name
            with self.assertRaises(FileNotFoundError):
                read_recorded_rf_source(table, copy, expected_receipt_sha256=sha)
            raw = receipt_path.read_bytes()
            copy.write_bytes(raw.replace(b'"planar"', b'"volume"'))
            self.assertEqual(copy.stat().st_size, len(raw))
            with self.assertRaisesRegex(ValueError, "receipt SHA-256 differs"):
                read_recorded_rf_source(table, copy, expected_receipt_sha256=sha)

    def test_canonical_projection_uses_governed_release_plane_and_same_energy(self) -> None:
        resolved = json.loads(
            (REPO_ROOT / "src/msplatform/components/rf_multipole/variants/quadrupole/config/resolved_design_official.json").read_text()
        )
        rows = generate_canonical(100, resolved)
        release = resolved["interfaces_mm"]["entrance"]["release_plane_z_mm"]
        self.assertEqual({float(row["z_mm"]) for row in rows}, {release})
        ion = generate(100)
        for source, row in zip(ion, rows, strict=True):
            self.assertAlmostEqual(
                kinetic_energy_ev(
                    float(row["mass_amu"]),
                    float(row["vx_m_s"]),
                    float(row["vy_m_s"]),
                    float(row["vz_m_s"]),
                ),
                source[8],
                places=10,
            )


if __name__ == "__main__":
    unittest.main()
