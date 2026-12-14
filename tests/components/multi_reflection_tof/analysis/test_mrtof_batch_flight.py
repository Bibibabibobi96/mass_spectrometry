from __future__ import annotations

from pathlib import Path
import csv
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest

from msplatform.applications.mr_bunch_source import (
    materialize_batch_fly2,
    materialize_bunch_source,
    resolve_bunch_source_interval,
)
from msplatform.applications.mr_batch_events import (
    merge_rebased_event_logs,
)
from msplatform.io.mr_event_wire import parse_events
from msplatform.execution.simion_dispatch import plan_adaptive_followup, plan_simion_dispatch


def _frozen_batch_source(root: Path, *, mass_th: float = 524.0) -> Path:
    # Batch and single-ion diagnostics select an interval of a standard source.
    states = [
        dict(particle_id=particle_id, tob_us=0.0, mass_th=mass_th, charge_e=1, kinetic_energy_ev=5.0,
             position_workbench_mm=[0.0, -55.0, 36.0] if particle_id == 1 else [float(particle_id), 0.0, 0.0],
             direction_workbench=[0.0, 1.0, 0.0])
        for particle_id in range(1, 101)
    ]
    receipt_path = root / "bunch_source_receipt.json"
    materialize_bunch_source(states=states, mother_particle_count=1000, cohort_role="formal_volume",
        source_profile_id="batch_fixture", frame_id="mr_workbench", state_table_path=root / "states.parquet",
        fly2_path=root / "source.fly2", receipt_path=receipt_path)
    return receipt_path


class MrtofBatchFlightTest(unittest.TestCase):
    def test_current_merge_cli_keeps_birth_order_losses_and_failure_evidence(self) -> None:
        source_root = Path(__file__).resolve().parents[4] / "src"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            logs, declarations = [], []
            columns = ("kind", "ion", "splat", "t_us", "x_mm", "y_mm", "z_mm",
                       "vx_mm_us", "vy_mm_us", "vz_mm_us", "turns", "central_crossings")
            for index in (1, 2):
                log = root / f"batch{index}.log"
                log.write_text("native progress only\nstatus,Fly completed. 1 splats\n", encoding="utf-8")
                events = root / f"batch{index}.csv"
                with events.open("w", encoding="utf-8", newline="") as stream:
                    writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
                    writer.writeheader()
                    writer.writerow(dict(kind="terminal", ion=1, splat=-1 if index == 1 else 2,
                        t_us=index, x_mm=0, y_mm=0, z_mm=index, vx_mm_us=0, vy_mm_us=0,
                        vz_mm_us=-1, turns=2, central_crossings=2))
                logs.append(log)
                declarations.append(dict(events_path=str(events)))
            parent_paths = [*logs, *(Path(d["events_path"]) for d in declarations)]
            original = {path: path.read_bytes() for path in parent_paths}
            bootstrap = "import runpy,sys;sys.path.insert(0,sys.argv.pop(1));runpy.run_module(sys.argv.pop(1),run_name='__main__')"
            def invoke(label, *, count=2, supplied=None):
                arguments = ["merge", "--particle-count", str(count), "--particle-id-min", "97",
                             "--output", str(root / (label + ".log")), "--receipt", str(root / (label + ".json"))]
                for index, log in enumerate(logs):
                    arguments += ["--batch-log", str(log), str(96 + index), "1"]
                for declaration in declarations if supplied is None else supplied:
                    arguments += ["--batch-scientific-output", json.dumps(declaration)]
                return subprocess.run([sys.executable, "-I", "-B", "-c", bootstrap,
                    str(source_root), "msplatform.applications.mr_batch_events", *arguments], cwd=root,
                    timeout=30, capture_output=True, text=True, check=False)
            actual = invoke("current")
            self.assertEqual(actual.returncode, 0, actual.stdout + actual.stderr)
            self.assertIn("MRTOF_BATCH_LOG_MERGE=PASS", actual.stdout)
            receipt = json.loads((root / "current.json").read_text(encoding="utf-8"))
            self.assertEqual(receipt["global_particle_ids"], [97, 98])
            self.assertTrue(receipt["all_batch_losses_retained"])
            from msplatform.adapters.simion.mr_observations import read_scientific_events
            rows, _, _ = read_scientific_events(root / "current.log",
                scientific_event_output=receipt["scientific_event_output"])
            self.assertEqual([int(row["ion"]) for row in rows], [97, 98])
            self.assertEqual([float(row["splat"]) for row in rows], [-1, 2])
            self.assertFalse((root / "current.events.csv").exists())
            missing = [dict(declarations[0], events_path=str(root / "missing.csv")), declarations[1]]
            for label, kwargs, message in (("partial", dict(count=3), "cover frozen cohort exactly once"),
                                           ("missing", dict(supplied=missing), "missing.csv")):
                failed = invoke(label, **kwargs)
                self.assertNotEqual(failed.returncode, 0)
                self.assertIn(message, failed.stderr)
                self.assertFalse((root / (label + ".json")).exists())
                self.assertFalse((root / (label + ".log")).exists())
            unknown = root / "unknown.csv"
            unknown.write_bytes(original[parent_paths[2]].replace(b"terminal,1,", b"terminal,2,"))
            failed = invoke("unknown", supplied=[dict(events_path=str(unknown)), declarations[1]])
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("outside its frozen interval", failed.stderr)
            from msplatform.io.mr_batch_trajectory import write_trajectory
            trajectory = root / "wrong_batch.trajectory.parquet"
            record = write_trajectory(trajectory, [dict(ion=98, phase="terminal", t_us=1.,
                x_mm=0., y_mm=0., z_mm=0., vx_mm_us=0., vy_mm_us=0., vz_mm_us=-1.)], expected_ids=[98])
            supplied = [dict(declaration, trajectory_path=str(trajectory), trajectory_record=record)
                        for declaration in declarations]
            failed = invoke("trajectory", supplied=supplied)
            self.assertNotEqual(failed.returncode, 0)
            self.assertIn("trajectory ID is outside frozen batch", failed.stderr)
            for name in ("trajectory.json", "trajectory.log", "trajectory.trajectory.parquet"):
                self.assertFalse((root / name).exists())
            self.assertEqual({path: path.read_bytes() for path in parent_paths}, original)
            self.assertEqual(hashlib.sha256((root / "current.log").read_bytes()).hexdigest().upper(),
                             receipt["merged_log"]["sha256"])

    def test_materializes_one_contiguous_local_id_fly2(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipt = _frozen_batch_source(root, mass_th=100.0)
            output = root / "batch.fly2"
            result = materialize_batch_fly2(
                receipt_path=receipt, particle_id_min=2, particle_id_max=3, output_path=output,
            )
            self.assertEqual(result["simion_particle_id_offset"], 1)
            self.assertEqual(output.read_text(encoding="utf-8").count("standard_beam {"), 2)

    def test_resolves_original_ids_97_and_98_without_mutating_the_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipt = _frozen_batch_source(root)
            frozen = {path: path.read_bytes() for path in root.iterdir()}
            selected = resolve_bunch_source_interval(receipt_path=receipt, particle_id_min=97, particle_id_max=98)
            self.assertEqual(selected["particle_ids"], [97, 98])
            self.assertEqual(
                [state["position_workbench_mm"][0] for state in selected["states"]],
                [97.0, 98.0],
            )
            self.assertEqual(selected["fly2"].count("standard_beam {"), 2)
            self.assertEqual(
                selected["source_cohort"]["selection"]["particle_id_min"], 97,
            )
            self.assertEqual({path: path.read_bytes() for path in root.iterdir()}, frozen)

    def test_resolves_one_particle_as_a_contiguous_diagnostic_interval(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            receipt = _frozen_batch_source(root)
            selected = resolve_bunch_source_interval(receipt_path=receipt, particle_id_min=1, particle_id_max=1)
            self.assertEqual(selected["particle_ids"], [1])
            self.assertEqual(len(selected["states"]), 1)
            self.assertEqual(selected["states"][0]["position_workbench_mm"], [0.0, -55.0, 36.0])
            self.assertEqual(selected["source_cohort"]["selection"]["role"], "contiguous_frozen_source_diagnostic_selection")
            self.assertEqual(selected["fly2"].count("standard_beam {"), 1)

    def test_merge_rebases_local_ids_and_keeps_one_global_completion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            first, second = root / "a.log", root / "b.log"
            first.write_text(
                "MRTOF_EVENT terminal ion=1 splat=-1 t_us=1 x_mm=0 y_mm=0 z_mm=0 vx_mm_us=0 vy_mm_us=0 vz_mm_us=0 turns=2 central_crossings=2\n"
                "status,Fly completed. 1 splats\n", encoding="utf-8",
            )
            second.write_text(
                "MRTOF_EVENT terminal ion=1 splat=1 t_us=2 x_mm=0 y_mm=0 z_mm=1 vx_mm_us=0 vy_mm_us=0 vz_mm_us=-1 turns=4 central_crossings=4\n"
                "MRTOF_EVENT terminal ion=2 splat=2 t_us=3 x_mm=0 y_mm=0 z_mm=2 vx_mm_us=0 vy_mm_us=0 vz_mm_us=-1 turns=6 central_crossings=6\n"
                "status,Fly completed. 2 splats\n", encoding="utf-8",
            )
            output, receipt = root / "merged.log", root / "merge.json"
            result = merge_rebased_event_logs(
                batches=[(first, 0, 1), (second, 1, 2)], particle_count=3,
                output_path=output, receipt_path=receipt,
            )
            text = output.read_text(encoding="utf-8")
            self.assertIn("ion=3", text)
            self.assertEqual(text.count("status,Fly completed."), 1)
            self.assertTrue(result["all_batch_losses_retained"])

    def test_merge_rejects_a_bare_completion_prefix(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            batch = root / "batch.log"
            batch.write_text("status,Fly completed.\n", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "completion differs"):
                merge_rebased_event_logs(
                    batches=[(batch, 0, 1)], particle_count=1,
                    output_path=root / "merged.log", receipt_path=root / "receipt.json",
                )

    def test_merge_can_preserve_a_non_one_based_diagnostic_interval(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            batch = root / "batch.log"
            batch.write_text(
                "MRTOF_EVENT terminal ion=1 splat=-1 t_us=1 x_mm=0 y_mm=0 z_mm=-97 "
                "vx_mm_us=0 vy_mm_us=0 vz_mm_us=1 turns=51 central_crossings=51\n"
                "MRTOF_EVENT terminal ion=2 splat=1 t_us=2 x_mm=0 y_mm=0 z_mm=97 "
                "vx_mm_us=0 vy_mm_us=0 vz_mm_us=-1 turns=51 central_crossings=51\n"
                "status,Fly completed. 2 splats\n",
                encoding="utf-8",
            )
            output = root / "merged.log"
            result = merge_rebased_event_logs(
                batches=[(batch, 96, 2)], particle_count=2,
                particle_id_min=97, output_path=output,
                receipt_path=root / "receipt.json",
            )
            events = parse_events(output.read_text(encoding="utf-8"))
            self.assertEqual([event["ion"] for event in events], [97, 98])
            self.assertEqual(result["global_particle_ids"], [97, 98])

    def test_small_serial_and_parallel_event_receipts_are_identical(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            event = (
                "MRTOF_EVENT terminal ion={ion} splat=-1 t_us={time} x_mm=0 y_mm=0 z_mm=0 "
                "vx_mm_us=0 vy_mm_us=0 vz_mm_us=0 turns=2 central_crossings=2\n"
            )
            serial = root / "serial.log"
            serial.write_text("".join(event.format(ion=i, time=i) for i in range(1, 4)) +
                              "status,Fly completed. 3 splats\n", encoding="utf-8")
            first, second = root / "a.log", root / "b.log"
            first.write_text(event.format(ion=1, time=1) + "status,Fly completed. 1 splats\n", encoding="utf-8")
            second.write_text(event.format(ion=1, time=2) + event.format(ion=2, time=3) +
                              "status,Fly completed. 2 splats\n", encoding="utf-8")
            merged = root / "merged.log"
            merge_rebased_event_logs(
                batches=[(first, 0, 1), (second, 1, 2)], particle_count=3,
                output_path=merged, receipt_path=root / "receipt.json",
            )
            self.assertEqual(
                parse_events(serial.read_text(encoding="utf-8")),
                parse_events(merged.read_text(encoding="utf-8")),
            )

    def test_unknown_n100_dispatch_observes_the_first_ten_particles(self) -> None:
        plan = plan_simion_dispatch(
            {"solver": "SIMION", "field_kind": "electrostatic",
             "particle_count": 100, "independent_particles": True}, [],
            available_memory_bytes=32 * 1024**3,
            total_physical_memory_bytes=48 * 1024**3,
            logical_processors=12,
        )
        first = plan["waves"][0]["batches"][0]
        self.assertEqual(
            (first["count"], first["particle_id_min"], first["particle_id_max"]),
            (10, 1, 10),
        )
        replanned = plan_adaptive_followup(
            plan, 1024**3, observed_cpu_percent=10.0,
            available_memory_bytes=32 * 1024**3,
            total_physical_memory_bytes=48 * 1024**3,
            first_batch_completed=True,
        )
        self.assertEqual(replanned["waves"][0]["batches"][0], first)


if __name__ == "__main__":
    unittest.main()
