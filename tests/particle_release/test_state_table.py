"""The release table changes storage, not particle identity or physical values."""
from __future__ import annotations

import math
import tempfile
import unittest
from pathlib import Path

import pyarrow.parquet as pq

from msplatform.particle_release.release import (
    generate_release_states, materialize_release, validate_materialized_release,
)
from msplatform.particle_release.state_table import (
    CANONICAL_COLUMNS, read_release_state_table, release_state_identity,
    verify_release_state_table, write_release_state_table,
)
from tests.particle_release.test_continuous_axial_volume import spec as continuous_spec
from tests.particle_release.test_cylinder import halton_spec
from tests.particle_release.test_mt19937_disk_cone_rf_phase import _spec as disk_spec


class ReleaseStateTableTests(unittest.TestCase):
    def test_registered_shape_families_use_one_typed_table(self):
        cylinder = halton_spec(3)
        box = {**cylinder, "common_time_of_birth_s": 0.0,
               "geometry": {"shape": "box", "center_mm": [0.0, 0.0, 0.0],
                            "half_width_mm": [1.0, 1.0, 1.0]},
               "sampling": {"strategy": "dotnet_gaussian_box_ion11_v1", "seed": 1,
                            "energy_mean_ev": 1.0, "energy_std_ev": 0.0,
                            "constants_id": "repository_particle_physics_v1"}}
        for spec in (cylinder, box, continuous_spec(particle_count=3), disk_spec(3)):
            with self.subTest(role=spec["role"], shape=spec.get("geometry")), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                path, receipt_path = root / "release.parquet", root / "release.json"
                expected = generate_release_states(spec)
                receipt = materialize_release(spec, path, receipt_path)
                self.assertEqual(read_release_state_table(path), expected)
                self.assertEqual(receipt["state_identity"], release_state_identity(expected))
                self.assertEqual(validate_materialized_release(receipt_path), receipt)
                self.assertEqual({p.name for p in root.iterdir()}, {"release.parquet", "release.json"})

    def test_order_and_signed_zero_bind_bytes_independently_of_logical_identity(self):
        states = [
            dict(particle_id=(2**53 + 7 if i == 0 else 31), birth_time_s=0.25e-9,
                 x_mm=-0.0, y_mm=0.25, z_mm=33.0, vx_m_s=0.0, vy_m_s=-1.0,
                 vz_m_s=3.0, mass_amu=100.0, charge_state=-1) for i in range(2)
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "states.parquet"
            record = write_release_state_table(path, states)
            raw = pq.ParquetFile(path).read()
            self.assertEqual(raw.column_names, list(CANONICAL_COLUMNS))
            self.assertEqual(str(raw.schema.field("particle_id").type), "int64")
            self.assertEqual(str(raw.schema.field("birth_time_s").type), "double")
            self.assertEqual(read_release_state_table(path), states)
            self.assertEqual(math.copysign(1, read_release_state_table(path)[0]["x_mm"]), -1)
            verify_release_state_table(record, states)
            rebound = write_release_state_table(path, list(reversed(states)))
            with self.assertRaisesRegex(ValueError, "identity changed"):
                verify_release_state_table(record, states)
            with self.assertRaisesRegex(ValueError, "differs from deterministic"):
                verify_release_state_table(rebound, states)
            with self.assertRaisesRegex(ValueError, "parquet"):
                write_release_state_table(path.with_suffix(".csv"), states)
            pq.write_table(raw.drop(["charge_state"]), path)
            with self.assertRaisesRegex(ValueError, "schema differs"):
                read_release_state_table(path)
