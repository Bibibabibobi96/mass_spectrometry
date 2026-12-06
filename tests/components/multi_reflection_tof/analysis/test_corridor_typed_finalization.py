"""Small software-only corridor receipts; no native solve or licensed runtime."""
from pathlib import Path
import struct
import tempfile
import unittest

from msplatform.applications.mr_corridor_field import finalize, samples_product
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.io.cartesian_scalar_grid import iter_cartesian_scalar_grid
from msplatform.io.strict_json import load_json_object


class CorridorTypedFinalizationTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        self.run_id = "20261206_123000__test__python__corridor"
        self.run = root / self.run_id
        self.inputs = self.run / "inputs"
        self.inputs.mkdir(parents=True)
        self.work = root / "private"
        self.frame = {"frame_id": "corridor.test.frame"}
        self.grid = dict(origin_mm=[-1, 0, 0], pitch_mm=[1, 2, 3], dimensions=[2, 2, 2],
                         maximum_mm=[0, 2, 3], dataset_tag="dset1", solution_tag="sol1", point_count=8)
        self.windows = [dict(name=f"local_{i}", receipt_directory=f"windows/window-{i:03d}",
                             active_box_mm=[[-1, 0, 0], [0, 2, 3]],
                             export_grid=dict(self.grid, origin_mm=[-i, 0, 0])) for i in (1, 2)]
        self.plan = dict(run_id=self.run_id, export_grid=self.grid, refinement_windows=self.windows,
                         active_mesh_tag="mesh3", source_mph="borrowed.mph",
                         assembly_manifest="assembly.json", collision_manifest="collision.json")
        self.authority = {"analyzer_electrode_voltages_v": [0.0] * 20}
        self.completion = self.inputs / "corridor.launcher.json"
        write_json_atomic(self.completion, dict(role="comsol_launcher_completion", schema_version=1,
            run_id=self.run_id, operations=[dict(operation_id="inert_test", observation=dict(exit_confirmed=True,
                returncode=0, process_id=123, process_started_at_utc_ticks=456))],
            host_release=dict(inherited=False, token="controlled-test", error=None,
                              result=dict(status="released", token="controlled-test"))))
        write_json_atomic(self.inputs / "plan.json", self.plan)
        write_json_atomic(self.inputs / "provider_usage.json", {"outcome": "success"})
        (self.inputs / "bootstrap_report.txt").write_text("STATUS=PASS\n", encoding="utf-8")
        self.level(self.inputs, self.work / "parent", self.grid)
        for i, window in enumerate(self.windows, start=1):
            receipt = self.run / window["receipt_directory"]
            local = receipt / "inputs"
            local.mkdir(parents=True)
            self.level(local, self.work / f"window-{i:03d}", window["export_grid"])
            cfg = dict(schema_version=2, run_id=self.run_id, project="multi_reflection_tof",
                       mode="same_mesh_ps_field_provider", artifact_retention={"policy_version": 1, "class": "compact"},
                       inputs={"plan": str(local / "plan.json")})
            write_json_atomic(receipt / "run_config.json", cfg)
            write_json_atomic(local / "plan.json", dict(window["export_grid"], source_mph=self.plan["source_mph"],
                active_mesh_tag=self.plan["active_mesh_tag"], active_box_mm=window["active_box_mm"]))

    def level(self, local, wire, grid):
        wire.mkdir(parents=True)
        (wire / "potential.f64").write_bytes(struct.pack("<8d", -0.0, 0.0, 5, 0, 0, 1, 0, 0))
        (wire / "validity.f64").write_bytes(struct.pack("<8d", 1, 1, 1, 0, 0, 1, 0, 0))
        write_json_atomic(local / "frozen_input.json", self.authority)
        write_json_atomic(local / "resolved_geometry.json", self.frame)
        write_json_atomic(local / "result.json", dict(grid, status="success", field_units="V",
            field_qualification=False, points=8, active_mesh_tag="mesh3", fem_valid=3,
            strict_conductor_filled=1, remaining_invalid=4))

    def test_complete_ordered_windows_publish_one_bound_hdf5_each(self):
        self.assertEqual(finalize(self.run, private_work=self.work)["status"], "success")
        binding = load_json_object(self.inputs / "field_binding.json")
        self.assertEqual(binding["schema_version"], 2)
        self.assertEqual([row["name"] for row in binding["refinement_windows"]], [row["name"] for row in self.windows])
        for receipt, grid in [(self.run, self.grid), *[(self.run / row["receipt_directory"], row["export_grid"]) for row in self.windows]]:
            base = receipt / "inputs"
            result = load_json_object(base / "result.json")
            scalar = base / "field_samples.h5"
            product = samples_product(result, scalar)
            if receipt != self.run:
                manifest = load_json_object(receipt / "run_manifest.json")
                self.assertEqual(manifest["products"]["samples"], product)
                self.assertIn(product["data"]["scalar_grid"], manifest["outputs"])
            ((values, valid),) = iter_cartesian_scalar_grid(scalar, grid=dict(grid, **self.frame),
                sample_role="filled", block_points=8, expected_mask_sha256=product["metadata"]["mask_sha256"])
            self.assertEqual(values.tobytes(), struct.pack("<8d", -0.0, 0.0, 5, 0, 0, 1, 0, 0))
            self.assertEqual(valid.tolist(), [1, 1, 1, 0, 0, 1, 0, 0])
        self.assertEqual(len(list(self.run.rglob("*.h5"))), 3)
        self.assertFalse(list(self.run.rglob("*.pa")))
        self.assertFalse(list(self.run.rglob("*.f64")))

    def test_last_window_malformed_prevents_all_scalar_publication(self):
        path = self.work / "window-002" / "validity.f64"
        path.write_bytes(path.read_bytes() + b"\0")
        summary = finalize(self.run, private_work=self.work)
        self.assertIn("wire path or length", summary["publication_failure"])
        self.assert_failed_unpublished(summary)

    def test_invalid_nonbinary_mask_prevents_all_scalar_publication(self):
        (self.work / "window-002" / "validity.f64").write_bytes(struct.pack("<8d", 1, 1, 1, 2, 0, 1, 0, 0))
        summary = finalize(self.run, private_work=self.work)
        self.assertIn("only zero or one", summary["publication_failure"])
        self.assert_failed_unpublished(summary)

    def test_missing_stop_receipt_prevents_all_scalar_publication(self):
        self.completion.unlink()
        summary = finalize(self.run, private_work=self.work)
        self.assert_failed_unpublished(summary)

    def assert_failed_unpublished(self, summary):
        self.assertEqual(summary["status"], "failed")
        self.assertIsNone(summary["field_binding"])
        self.assertFalse(list(self.run.rglob("*.h5")))
        self.assertFalse((self.inputs / "field_binding.json").exists())
        for row in self.windows:
            manifest = load_json_object(self.run / row["receipt_directory"] / "run_manifest.json")
            self.assertEqual(manifest["status"], "failed")
            self.assertNotIn("products", manifest)
