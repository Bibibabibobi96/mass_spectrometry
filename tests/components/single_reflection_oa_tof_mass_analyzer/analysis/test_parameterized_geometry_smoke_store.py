from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore
from msplatform.workflows.parameterized_geometry_smoke import (
    MODE, OPERATIONS, recover_parameterized_geometry_finalization, run_parameterized_geometry_smoke,
)

ROOT = Path(__file__).resolve().parents[4]
PROJECT = "single_reflection_oa_tof_mass_analyzer"


class ParameterizedGeometrySmokeStoreTests(unittest.TestCase):
    def fixture(self, root: Path):
        science = root / "science"
        shutil.copytree(ROOT / "src/msplatform/components/single_reflection_oa_tof/config", science / "config")
        project = root / "component"
        formal = project / "formal/simion"
        formal.mkdir(parents=True)
        payloads = {
            "oatof_ideal_grounded.iob": b"inert formal IOB",
            "oatof_ideal_grounded.fly2": b"inert formal Fly2",
            "oatof_comsol_524amu_gaussian_N100.ion": b"1,524,1,0,0,0,0,0,0\n",
            "flight_tube_ground.pa#": b"inert tube",
            "detector_ground.pa#": b"inert detector",
        }
        assets = {}
        for name, payload in payloads.items():
            path = formal / name
            path.write_bytes(payload)
            record = file_record(path)
            assets[name] = {"path": "simion/" + name, "bytes": record["bytes"], "sha256": record["sha256"]}
        (project / "formal/asset_manifest.json").write_text(json.dumps({"schema_version": 1,
            "role": "formal_asset_manifest", "project": PROJECT, "release_id": "fixture", "assets": assets}), encoding="utf-8")
        limits = {"wall_clock_seconds": 120, "transient_run_directory_bytes": 500_000_000,
            "process_tree_working_set_bytes": 2_000_000_000,
            "minimum_system_available_memory_bytes": 100_000_000,
            "compact_final_retained_bytes": 100_000_000, "automatic_retry_count": 0}
        policy = root / "stage.json"
        policy.write_text(json.dumps({"schema_version": 1, "role": "execution_stage_policy",
            "stages": {MODE: {"limits": limits, "artifact_retention": {"policy_version": 1,
                "class": "compact", "reason": None}}}}), encoding="utf-8")
        context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
            powershell_executable=Path(shutil.which("pwsh") or sys.executable), tools={},
            host_state_path=root / "host.sqlite", policy_path=resource_path("host_resource_policy.json"),
            stage_policy_path=policy)
        host_environment = mock.patch.dict(os.environ, {
            "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": str(context.host_state_path),
            "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}, clear=False)
        host_environment.start()
        self.addCleanup(host_environment.stop)
        return project, science, context

    def arguments(self, project: Path, science: Path, run_id: str):
        return dict(artifact_project_root=project, science_root=science, run_id=run_id,
                    simion_executable=Path(sys.executable), committed_new_bytes=100_000_000)

    def transport(self, observed):
        original = RunSession.run_process
        def invoke(session, operation, **kwargs):
            observed.append((operation, list(kwargs["arguments"])))
            output = session.run_dir / "simion"
            output.mkdir(parents=True, exist_ok=True)
            script = "print('INERT_OPERATION=PASS')"
            if operation in {"accelerator_build", "reflectron_build"}:
                stem = operation.removesuffix("_build")
                (output / (stem + ".pa#")).write_bytes(b"INERT RAW PA")
                (output / (stem + ".pa0")).write_bytes(b"INERT CONTROLLER")
                script = "print('BUILD_TIMING: stage=gem2pa event=complete utc=2026-11-29T00:00:00Z wall_seconds=1')"
            elif operation == "raw_pa_audit":
                Path(kwargs["arguments"][5]).write_text('{"status":"pass"}\n', encoding="utf-8")
            elif operation == "iob_build":
                (output / "native_ideal_grid_smoke.iob").write_bytes(b"INERT IOB")
            elif operation == "single_particle_fly":
                lines = [
                    "TRACE: native_grid_crossing grid=grid1 direction=forward",
                    "TRACE: native_grid_crossing grid=grid2 direction=forward",
                    "TRACE: native_grid_crossing grid=entgrid direction=forward",
                    "TRACE: native_grid_crossing grid=entgrid direction=return",
                    "TRACE: native_grid_crossing grid=midgrid direction=forward",
                    "TRACE: native_grid_crossing grid=midgrid direction=return",
                    "TRACE: detector_hit_entity ion=1 instance=4",
                ]
                script = "print(" + repr("\n".join(lines)) + ")"
            return original(session, operation, executable=Path(sys.executable), arguments=["-c", script],
                role=kwargs["role"], stage=kwargs["stage"], limits=kwargs["limits"],
                immutable_input_records=kwargs["immutable_input_records"])
        return invoke

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_store_smoke_preserves_operations_receipts_and_parent_bytes(self):
        with tempfile.TemporaryDirectory(prefix="geometry-smoke-store-") as temporary:
            root = Path(temporary)
            project, science, context = self.fixture(root)
            before = {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}
            store = ArtifactStore(root / "store")
            observed = []
            with mock.patch.object(RunSession, "run_process", self.transport(observed)):
                result = run_parameterized_geometry_smoke(context, artifact_store=store,
                    **self.arguments(project, science, "20261129_160000__test__simion__geometry-store"))
            self.assertEqual([name for name, _ in observed], list(OPERATIONS))
            run = Path(result["run_directory"])
            summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
            self.assertEqual(summary["status"], "success")
            self.assertTrue(summary["threshold_result_eligible"])
            crossing = json.loads((run / "simion/native_ideal_grid_crossing_receipt.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(crossing["crossings"], {"grid1:forward": 1, "grid2:forward": 1,
                "entgrid:forward": 1, "entgrid:return": 1, "midgrid:forward": 1, "midgrid:return": 1})
            self.assertEqual(store.asset_status(result["store_stage_asset_id"])["state"], "ready")
            store.inspect_run(result["store_run_id"])
            self.assertFalse((run / "simion/accelerator.pa#").exists())
            self.assertTrue((run / "simion/accelerator_builder.log").is_file())
            self.assertTrue((run / "simion/native_ideal_grid_stage_timing_receipt.json").is_file())
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            self.assertFalse((ROOT / "src/msplatform/adapters/simion/resources/run_parameterized_geometry_smoke.ps1").exists())
            verifier = (ROOT / "src/msplatform/workflows/resources/oatof_verify.ps1").read_text(encoding="utf-8")
            self.assertIn("msplatform.workflows.parameterized_geometry_smoke", verifier)
            self.assertNotIn("run_parameterized_geometry_smoke.ps1", verifier)

    def test_tampered_formal_input_fails_before_any_operation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project, science, context = self.fixture(root)
            target = project / "formal/simion/oatof_ideal_grounded.iob"
            original = target.read_bytes()
            target.write_bytes(b"tampered")
            store = ArtifactStore(root / "store")
            observed = []
            try:
                with mock.patch.object(RunSession, "run_process", self.transport(observed)), self.assertRaises(Exception):
                    run_parameterized_geometry_smoke(context, artifact_store=store,
                        **self.arguments(project, science, "20261129_160100__test__simion__geometry-tamper"))
            finally:
                target.write_bytes(original)
            self.assertEqual(observed, [])
            with store._db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM run_execution").fetchone()[0], 0)

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_missing_formal_particle_input_fails_without_flight(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project, science, context = self.fixture(root)
            target = project / "formal/simion/oatof_comsol_524amu_gaussian_N100.ion"
            original = target.read_bytes()
            target.unlink()
            store = ArtifactStore(root / "store")
            observed = []
            with mock.patch.object(RunSession, "run_process", self.transport(observed)), \
                    self.assertRaises(FileNotFoundError):
                run_parameterized_geometry_smoke(context, artifact_store=store,
                    **self.arguments(project, science, "20261129_160200__test__simion__geometry-missing"))
            self.assertEqual(observed, [])
            with store._db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM run_execution").fetchone()[0], 0)
            self.assertFalse(target.exists())
            target.write_bytes(original)

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_publication_interruption_recovers_without_replaying_operations(self):
        with tempfile.TemporaryDirectory(prefix="geometry-smoke-recovery-") as temporary:
            root = Path(temporary)
            project, science, context = self.fixture(root)
            store = ArtifactStore(root / "store")
            observed = []
            original_replace = os.replace
            def interrupted(source, destination):
                if Path(source).is_relative_to(store.root / "work") and Path(destination).is_relative_to(store.root / "runs"):
                    raise OSError("GEOMETRY_SMOKE_PUBLICATION_SENTINEL")
                return original_replace(source, destination)
            with mock.patch.object(RunSession, "run_process", self.transport(observed)), \
                    mock.patch("msplatform.storage.store.os.replace", side_effect=interrupted), \
                    self.assertRaisesRegex(OSError, "GEOMETRY_SMOKE_PUBLICATION_SENTINEL"):
                run_parameterized_geometry_smoke(context, artifact_store=store,
                    **self.arguments(project, science, "20261129_160300__test__simion__geometry-recovery"))
            with store._db() as db:
                store_run_id = db.execute("SELECT id FROM run_execution").fetchone()[0]
                asset_id = db.execute("SELECT id FROM assets").fetchone()[0]
            recovered = recover_parameterized_geometry_finalization(context, artifact_store=store,
                stage_asset_id=asset_id, store_run_id=store_run_id)
            self.assertTrue(recovered["run_recovered"])
            self.assertFalse(recover_parameterized_geometry_finalization(context, artifact_store=store,
                stage_asset_id=asset_id, store_run_id=store_run_id)["run_recovered"])
            self.assertEqual([name for name, _ in observed], list(OPERATIONS))
            self.assertEqual(store.run_status(store_run_id)["publication_status"], "ready")


if __name__ == "__main__":
    unittest.main()
