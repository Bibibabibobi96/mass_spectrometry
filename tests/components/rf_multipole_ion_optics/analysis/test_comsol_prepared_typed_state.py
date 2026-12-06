"""Deterministic COMSOL interface publishes the common typed state contract."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from msplatform.analysis.analyze_comsol_particle_state_metrics import _load_state, derive
from msplatform.io.comsol_prepared_trajectory import COLUMNS, SCHEMA, publish
from msplatform.io.scientific_parquet import iter_rows
from msplatform.io.rf_transport_observations import _SIMION_WIRE, publish_state_wire, read_states


class PreparedComsolStateTests(unittest.TestCase):
    def test_exact_native_order_null_acceptance_and_equivalent_metrics(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = root / "work"
            work.mkdir()
            results = root / "run/results"
            results.mkdir(parents=True)
            wire, output = work / "native.csv", results / "particle_state.parquet"
            header = ",".join(_SIMION_WIRE) + "\n"
            def state(identity, event, status, radius):
                nums = [0.0] * (len(_SIMION_WIRE) - 4)
                nums[_SIMION_WIRE.index("radial_position_mm") - 4] = radius
                return ",".join(map(str, (identity, event, status, "none", *nums))) + "\n"
            rows = state(2, "source", "alive", 0) + state(2, "terminal", "transmitted", 3)
            rows += state(1, "source", "alive", 0) + state(1, "terminal", "lost", 1)
            wire.write_text(header + rows, encoding="utf-8")
            publish_state_wire(wire, output, solver="COMSOL", prepared_count=2)
            typed = list(read_states(output))
            self.assertEqual([(row["particle_id"], row["event"]) for row in typed],
                             [(2, "source"), (2, "terminal"), (1, "source"), (1, "terminal")])
            self.assertTrue(all(row["acceptance_status"] is None and row["acceptance_reason"] is None for row in typed))
            meta = {"role": "rf_quadrupole_comsol_raw_solver_metadata"}
            self.assertEqual(derive(meta, _load_state(wire)), derive(meta, _load_state(output)))
            with self.assertRaises(FileExistsError):
                publish_state_wire(wire, output, solver="COMSOL", prepared_count=2)
            target = results / "invalid.parquet"
            wire.write_text(header + rows + state(1, "terminal", "lost", 1), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "repeats"):
                publish_state_wire(wire, target, solver="COMSOL", prepared_count=2)
            with self.assertRaises(ValueError):
                publish_state_wire(wire, target, solver="COMSOL")
            wire.write_text(header + rows, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "complete"):
                publish_state_wire(wire, target, solver="COMSOL", prepared_count=3)
            self.assertFalse(target.exists())
            self.assertEqual(set(results.iterdir()), {output})
            self.assertEqual(set(work.iterdir()), {wire})

    def test_exact_trajectory_native_order_and_private_staging(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = root / "work"
            work.mkdir()
            results = root / "run/results"
            results.mkdir(parents=True)
            wire, output = work / "trajectory.csv", results / "trajectory.parquet"
            header = ",".join(COLUMNS) + "\n"
            wire.write_text(header + "2,3,4,0,1,1\n1,2,-4,-0.0,2,2\n", encoding="utf-8")
            staged = work / "publish/tables/trajectory.parquet"
            staged.parent.mkdir(parents=True)
            publish(wire, staged, 2)
            staged.replace(output)
            typed = list(iter_rows(output, SCHEMA))
            self.assertEqual([(r["particle_id"], r["axial_z_mm"]) for r in typed], [(2, 4), (1, -4)])
            invalid = results / "invalid.parquet"
            with self.assertRaisesRegex(ValueError, "cohort"):
                publish(wire, invalid, 1)
            self.assertFalse(invalid.exists())
            self.assertEqual([path for path in work.rglob("*") if path.is_file()], [wire])
