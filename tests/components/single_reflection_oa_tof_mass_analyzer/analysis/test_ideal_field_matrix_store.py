from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest import mock

from msplatform.contracts.machine_contracts import load_json
from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore
from msplatform.workflows.ideal_field_diagnostic import run_ideal_field_matrix
from msplatform.workflows.historical_field_diagnostic import analyze_recorded_ideal_field_matrix

ROOT = Path(__file__).resolve().parents[4]
PROJECT_ID = "single_reflection_oa_tof_mass_analyzer"


class IdealFieldMatrixStoreTests(unittest.TestCase):
    def fixture(self, root: Path):
        project = root / "component"
        simion = project / "formal/simion"
        simion.mkdir(parents=True)
        iob = simion / "oatof_ideal_grounded.iob"
        iob.write_bytes(b"inert formal IOB")
        record = file_record(iob)
        (project / "formal/asset_manifest.json").write_text(json.dumps({"schema_version": 1,
            "role": "formal_asset_manifest", "project": PROJECT_ID, "release_id": "fixture",
            "assets": {"simion_iob": {"path": "simion/oatof_ideal_grounded.iob",
                                      "bytes": record["bytes"], "sha256": record["sha256"]}}}), encoding="utf-8")
        science = root / "science"
        (science / "config").mkdir(parents=True)
        (science / "config/project.json").write_text(json.dumps({"schema_version": 2}), encoding="utf-8")
        limits = {"wall_clock_seconds": 120, "transient_run_directory_bytes": 100_000_000,
            "process_tree_working_set_bytes": 2_000_000_000,
            "minimum_system_available_memory_bytes": 100_000_000,
            "compact_final_retained_bytes": 80_000_000, "automatic_retry_count": 0}
        policy = root / "stage.json"
        policy.write_text(json.dumps({"schema_version": 1, "role": "execution_stage_policy",
            "stages": {"simion_ideal_field_matrix": {"limits": limits,
                "artifact_retention": {"policy_version": 1, "class": "solver_review",
                                       "reason": "inert ideal-field matrix fixture"}}}}), encoding="utf-8")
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

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_normal_matrix_runs_25_managed_operations_and_preserves_sources(self):
        with tempfile.TemporaryDirectory(prefix="ideal-matrix-store-") as temporary:
            root = Path(temporary)
            project, science, context = self.fixture(root)
            before = {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}
            store = ArtifactStore(root / "store", high_water_bytes=500_000_000,
                                  low_water_bytes=400_000_000, safety_bytes=0)
            original = RunSession.run_process
            observed = []
            geometry_script = "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('STATUS=PASS\\n')"
            flight_script = "print('TRACE: detector_crossing ion=1 t=2 x=1 y=2 z=3 r=1 zmax=4'); print('TRACE: detector_crossing ion=2 t=3 x=1 y=2 z=3 r=2 zmax=4')"
            def transport(session, operation, **kwargs):
                observed.append((operation, list(kwargs["arguments"])))
                if operation == "geometry_validation":
                    return original(session, operation, executable=Path(sys.executable),
                        arguments=["-c", geometry_script, kwargs["arguments"][-1]], role="GATE",
                        stage="inert_geometry", limits=kwargs["limits"],
                        immutable_input_records=kwargs["immutable_input_records"])
                return original(session, operation, executable=Path(sys.executable),
                    arguments=["-c", flight_script], role="GATE", stage="inert_flight",
                    limits=kwargs["limits"], immutable_input_records=kwargs["immutable_input_records"])
            with mock.patch.object(RunSession, "run_process", transport):
                result = run_ideal_field_matrix(context, artifact_store=store,
                    artifact_project_root=project, science_root=science,
                    run_id="20261129_130000__test__simion__matrix-fixture", particle_count=2,
                    seed=17, trajectory_quality=8, simion_executable=Path(sys.executable),
                    committed_new_bytes=100_000_000)
            run = Path(result["run_directory"])
            self.assertEqual(load_json(run / "summary.json")["cases"], 24)
            self.assertEqual(len([name for name, _ in observed if name.startswith("fly_")]), 24)
            self.assertEqual([name for name, _ in observed].count("geometry_validation"), 1)
            self.assertEqual(len(list((run / "simion").glob("ions_*.ion"))), 4)
            self.assertEqual(len(list((run / "results").glob("*_particles.csv"))), 24)
            all_args = next(args for name, args in observed if name == "fly_all__ideal_all")
            self.assertIn("ideal_accel_enable=1", all_args)
            self.assertIn("ideal_refl_stage1_enable=1", all_args)
            self.assertIn("ideal_refl_stage2_enable=1", all_args)
            actual_args = next(args for name, args in observed if name == "fly_all__actual")
            self.assertIn("ideal_accel_enable=0", actual_args)
            self.assertEqual(store.asset_status(result["store_stage_asset_id"])["state"], "ready")
            reanalysis = analyze_recorded_ideal_field_matrix(source_manifest=run / "run_manifest.json",
                artifact_store=store, budget_bytes=16_000_000)
            self.assertEqual(reanalysis["cases"], 24)
            self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_pending_formal_rejects_before_any_managed_operation(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            project, science, context = self.fixture(root)
            (science / "config/project.json").write_text(json.dumps({
                "lifecycle_status": "formal_revalidation_pending"}), encoding="utf-8")
            store = ArtifactStore(root / "store")
            with mock.patch.object(RunSession, "run_process") as native, \
                    self.assertRaisesRegex(ValueError, "FORMAL_REVALIDATION_REQUIRED"):
                run_ideal_field_matrix(context, artifact_store=store, artifact_project_root=project,
                    science_root=science, run_id="20261129_130100__test__simion__pending",
                    particle_count=2, seed=17, trajectory_quality=8,
                    simion_executable=Path(sys.executable), committed_new_bytes=100_000_000)
            native.assert_not_called()

    def test_public_wrapper_contains_no_private_owner_or_direct_native_process(self):
        source = (ROOT / "src/msplatform/adapters/simion/resources/run_ideal_field_diagnostic.ps1").read_text()
        for retired in ("New-RunPackage", "Start-Process", "Enter-HostExecutionLease",
                        "Write-TerminalRunRecord", "Enter-RunTerminalConsumptionGuard"):
            self.assertNotIn(retired, source)
        self.assertIn("msplatform.workflows.ideal_field_diagnostic", source)
        self.assertIn("msplatform.workflows.historical_field_diagnostic", source)


if __name__ == "__main__":
    unittest.main()
