"""Deterministic COMSOL interface publishes the common typed state contract."""
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from msplatform.analysis.analyze_comsol_particle_state_metrics import _load_state, derive
from msplatform.io.comsol_prepared_trajectory import COLUMNS, SCHEMA, publish
from msplatform.io.scientific_parquet import iter_rows, publish_rows
from msplatform.io.rf_transport_observations import STATE_SCHEMA, publish_state_wire, read_states


class PreparedComsolStateTests(unittest.TestCase):
    def test_exact_native_order_acceptance_and_equivalent_metrics(self):
        with TemporaryDirectory() as temporary:
            root = Path(temporary)
            work = root / "work"
            work.mkdir()
            results = root / "run/results"
            results.mkdir(parents=True)
            wire, output = work / "native.csv", results / "particle_state.parquet"
            columns = STATE_SCHEMA.names
            header = ",".join(columns) + "\n"
            def state(identity, event, status, radius, acceptance=("", "")):
                nums = [0.0] * (len(columns) - 6)
                nums[columns.index("radial_position_mm") - 4] = radius
                return ",".join(map(str, (identity, event, status, "none", *nums, *acceptance))) + "\n"
            rows = state(2, "source", "alive", 0) + state(2, "terminal", "transmitted", 3, ("accepted", "none"))
            rows += state(1, "source", "alive", 0) + state(1, "terminal", "lost", 1, ("rejected", "radial_escape"))
            wire.write_text(header + rows, encoding="utf-8")
            publish_state_wire(wire, output, solver="COMSOL", prepared_count=2)
            typed = list(read_states(output))
            self.assertEqual([(row["particle_id"], row["event"]) for row in typed],
                             [(2, "source"), (2, "terminal"), (1, "source"), (1, "terminal")])
            self.assertEqual([(row["acceptance_status"], row["acceptance_reason"]) for row in typed],
                             [(None, None), ("accepted", "none"), (None, None), ("rejected", "radial_escape")])
            meta = {"role": "rf_quadrupole_comsol_raw_solver_metadata"}
            self.assertEqual(derive(meta, _load_state(wire)), derive(meta, _load_state(output)))
            with self.assertRaises(FileExistsError):
                publish_state_wire(wire, output, solver="COMSOL", prepared_count=2)
            target = results / "invalid.parquet"
            wire.write_text(header + rows + state(1, "terminal", "lost", 1, ("rejected", "radial_escape")), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "repeats"):
                publish_state_wire(wire, target, solver="COMSOL", prepared_count=2)
            with self.assertRaises(ValueError):
                publish_state_wire(wire, target, solver="COMSOL")
            wire.write_text(header + rows, encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "complete"):
                publish_state_wire(wire, target, solver="COMSOL", prepared_count=3)
            for bad_row, message in (
                (state(1, "terminal", "unknown", 1), "terminal acceptance"),
                (state(1, "terminal", "unknown", 1, ("rejected", "none")), "terminal acceptance"),
                (state(1, "terminal", "unknown", 1, ("accepted", "none")), "terminal acceptance"),
                (state(1, "source", "alive", 1, ("accepted", "none")), "requires a terminal event"),
            ):
                wire.write_text(header + bad_row + rows, encoding="utf-8")
                with self.assertRaisesRegex(ValueError, message):
                    publish_state_wire(wire, target, solver="COMSOL", prepared_count=2)
                self.assertFalse(target.exists())
            legacy_header = ",".join(columns[:-2]) + "\n"
            old_rows = "\n".join(line.rsplit(",", 2)[0] for line in rows.splitlines()) + "\n"
            wire.write_text(legacy_header + old_rows, encoding="utf-8")
            with self.assertRaises(ValueError):
                publish_state_wire(wire, target, solver="COMSOL", prepared_count=2)
            self.assertFalse(target.exists())
            self.assertEqual(set(results.iterdir()), {output})
            self.assertEqual(set(work.iterdir()), {wire})

            # Older sealed Parquet predates typed acceptance. Cold reads still
            # retain nulls rather than inferring decisions from terminal status.
            archived = results / "archived.parquet"
            publish_rows(archived, STATE_SCHEMA, (
                dict(row, acceptance_status=None, acceptance_reason=None) for row in typed
            ))
            frozen = archived.read_bytes()
            self.assertEqual(list(read_states(archived)), [
                dict(row, acceptance_status=None, acceptance_reason=None) for row in typed
            ])
            self.assertEqual(archived.read_bytes(), frozen)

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
