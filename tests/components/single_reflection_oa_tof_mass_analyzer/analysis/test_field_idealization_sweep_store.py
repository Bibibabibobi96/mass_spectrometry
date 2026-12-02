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
from msplatform.execution.processes import ProcessExecutionError
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore
from msplatform.workflows.field_idealization_sweep import (
    MODE, recover_field_sweep_finalization, run_field_idealization_sweep, validate_sweep_config,
)
from msplatform.workflows.historical_field_diagnostic import analyze_recorded_field_sweep

PROJECT = "single_reflection_oa_tof_mass_analyzer"


class FieldIdealizationSweepStoreTests(unittest.TestCase):
    def fixture(self, root: Path):
        project = root / "component"
        simion = project / "formal/simion"
        simion.mkdir(parents=True)
        iob = simion / "oatof_ideal_grounded.iob"
        iob.write_bytes(b"inert formal IOB")
        record = file_record(iob)
        (project / "formal/asset_manifest.json").write_text(json.dumps({"schema_version": 1,
            "role": "formal_asset_manifest", "project": PROJECT, "release_id": "fixture",
            "assets": {"simion_iob": {"path": "simion/oatof_ideal_grounded.iob",
                                      "bytes": record["bytes"], "sha256": record["sha256"]}}}), encoding="utf-8")
        cases = root / "cases.json"
        cases.write_text(json.dumps({"particle_count": 100, "cases": [
            {"id": "real", "selector": "real"},
            {"id": "ideal", "selector": "ideal:drift.ez"},
        ]}), encoding="utf-8")
        limits = {"wall_clock_seconds": 120, "transient_run_directory_bytes": 100_000_000,
            "process_tree_working_set_bytes": 2_000_000_000,
            "minimum_system_available_memory_bytes": 100_000_000,
            "compact_final_retained_bytes": 80_000_000, "automatic_retry_count": 0}
        policy = root / "stage.json"
        policy.write_text(json.dumps({"schema_version": 1, "role": "execution_stage_policy",
            "stages": {MODE: {"limits": limits, "artifact_retention": {
                "policy_version": 1, "class": "solver_review", "reason": "inert field sweep fixture"}}}}), encoding="utf-8")
        context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
            powershell_executable=Path(shutil.which("pwsh") or sys.executable), tools={},
            host_state_path=root / "host.sqlite", policy_path=resource_path("host_resource_policy.json"),
            stage_policy_path=policy)
        host_environment = mock.patch.dict(os.environ, {
            "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": str(context.host_state_path),
            "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}, clear=False)
        host_environment.start()
        self.addCleanup(host_environment.stop)
        store = ArtifactStore(root / "store", high_water_bytes=500_000_000,
                              low_water_bytes=400_000_000, safety_bytes=0)
        return project, cases, context, store

    def run_arguments(self, project, cases, run_id):
        return dict(artifact_project_root=project, case_config=cases, run_id=run_id,
            particle_count=2, seed=17, simion_executable=Path(sys.executable), committed_new_bytes=100_000_000)

    def test_selector_validation_preserves_supported_and_invalid_cases(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            _, cases, _, _ = self.fixture(root)
            self.assertEqual(len(validate_sweep_config(cases)["cases"]), 2)
            for selector in ("ideal:stage1.ex", "ideal:unknown.ez"):
                cases.write_text(json.dumps({"cases": [{"id": "bad", "selector": selector}]}))
                with self.assertRaises(ValueError):
                    validate_sweep_config(cases)
            cases.write_text(json.dumps({"cases": [{"id": "same", "selector": "real"},
                                                   {"id": "same", "selector": "real"}]}))
            with self.assertRaisesRegex(ValueError, "unique"):
                validate_sweep_config(cases)

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed source guards")
    def test_success_shared_cohort_source_guards_and_historical_roundtrip(self):
        with tempfile.TemporaryDirectory(prefix="field-sweep-store-") as temporary:
            root = Path(temporary)
            project, cases, context, store = self.fixture(root)
            before = {path: path.read_bytes() for path in project.rglob("*") if path.is_file()}
            original = RunSession.run_process
            observed, protected = [], []
            script = "print('TRACE: detector_crossing ion=1 t=2 x=1 y=2 z=3 r=1 zmax=4'); print('TRACE: detector_crossing ion=2 t=3 x=1 y=2 z=3 r=2 zmax=4')"
            def transport(session, operation, **kwargs):
                observed.append((operation, list(kwargs["arguments"])))
                if not protected:
                    with self.assertRaises(PermissionError):
                        (project / "formal/simion/oatof_ideal_grounded.iob").unlink()
                    protected.append(True)
                return original(session, operation, executable=Path(sys.executable), arguments=["-c", script],
                    role="GATE", stage="inert_flight", limits=kwargs["limits"],
                    immutable_input_records=kwargs["immutable_input_records"])
            with mock.patch.object(RunSession, "run_process", transport), \
                    mock.patch("msplatform.workflows.field_idealization_sweep.warnings.warn") as warning:
                result = run_field_idealization_sweep(context, artifact_store=store,
                    **self.run_arguments(project, cases, "20261129_140000__test__simion__sweep-store"))
            warning.assert_called_once()
            run = Path(result["run_directory"])
            summary = json.loads((run / "summary.json").read_text())
            self.assertFalse((run / "sweep_summary.csv").exists())
            manifest = json.loads((run / "run_manifest.json").read_text())
            self.assertNotIn("sweep_summary.csv", [Path(row["path"]).name for row in manifest["outputs"]])
            self.assertTrue((run / "logs/operation_0001.stdout.log").is_file())
            self.assertFalse((run / "logs/real.log").exists())
            self.assertFalse((run / "logs/real.stderr.log").exists())
            sealed = {path: path.read_bytes() for path in run.rglob("*") if path.is_file()}
            self.assertEqual([row["case_id"] for row in summary["cases"]], ["real", "ideal"])
            self.assertTrue(all(row["detected"] == 2 for row in summary["cases"]))
            self.assertTrue(all(type(row["solve_seconds"]) is float for row in summary["cases"]))
            ion_args = [args[args.index("--particles") + 1] for _, args in observed]
            self.assertEqual(len(set(ion_args)), 1)
            ideal_args = next(args for name, args in observed if name == "fly_ideal")
            self.assertIn("ideal_drift_ez_enable=1", ideal_args)
            self.assertIn("ideal_accel_ez_enable=0", ideal_args)
            self.assertEqual(protected, [True])
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            original_copy = shutil.copyfile
            historical_hold = []
            def checked_copy(source, destination, *args, **kwargs):
                if Path(source).name == "operation_0001.stdout.log":
                    with self.assertRaises(PermissionError):
                        Path(source).unlink()
                    historical_hold.append(True)
                return original_copy(source, destination, *args, **kwargs)
            with mock.patch("msplatform.workflows.historical_field_diagnostic.shutil.copyfile", side_effect=checked_copy):
                reanalysis = analyze_recorded_field_sweep(source_manifest=run / "run_manifest.json",
                    artifact_store=store, budget_bytes=16_000_000)
            self.assertEqual(reanalysis["cases"], 2)
            self.assertEqual(historical_hold, [True])
            self.assertEqual(sealed, {path: path.read_bytes() for path in sealed})
            analysis_run = store.inspect_run(reanalysis["store_run_id"])
            self.assertFalse((analysis_run / "sweep_summary.csv").exists())
            analysis = json.loads((analysis_run / "summary.json").read_text())
            self.assertTrue(all(row["solve_seconds"] is None for row in analysis["cases"]))
            self.assertEqual((analysis_run / "inputs/source.ion").read_bytes(),
                             (run / "simion/oatof_N2.ion").read_bytes())

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_native_failure_seals_failed_store_evidence(self):
        with tempfile.TemporaryDirectory(prefix="field-sweep-failed-") as temporary:
            root = Path(temporary)
            project, cases, context, store = self.fixture(root)
            original = RunSession.run_process
            def transport(session, operation, **kwargs):
                code = "import sys;sys.exit(7)" if operation == "fly_ideal" else \
                    "print('TRACE: detector_crossing ion=1 t=2 x=1 y=2 z=3 r=1 zmax=4'); print('TRACE: detector_crossing ion=2 t=3 x=1 y=2 z=3 r=2 zmax=4')"
                return original(session, operation, executable=Path(sys.executable), arguments=["-c", code],
                    role="GATE", stage="inert_flight", limits=kwargs["limits"],
                    immutable_input_records=kwargs["immutable_input_records"])
            with mock.patch.object(RunSession, "run_process", transport), \
                    self.assertRaises(ProcessExecutionError):
                run_field_idealization_sweep(context, artifact_store=store,
                    **self.run_arguments(project, cases, "20261129_140100__test__simion__sweep-failed"))
            with store._db() as db:
                self.assertEqual(db.execute("SELECT state FROM assets").fetchall(), [("failed",)])
                self.assertEqual(db.execute("SELECT status FROM run_execution").fetchall(), [("failed",)])
                self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_publication_interruption_recovers_without_replaying_native(self):
        with tempfile.TemporaryDirectory(prefix="field-sweep-recovery-") as temporary:
            root = Path(temporary)
            project, cases, context, store = self.fixture(root)
            original_process = RunSession.run_process
            observed = []
            script = "print('TRACE: detector_crossing ion=1 t=2 x=1 y=2 z=3 r=1 zmax=4'); print('TRACE: detector_crossing ion=2 t=3 x=1 y=2 z=3 r=2 zmax=4')"
            def transport(session, operation, **kwargs):
                observed.append(operation)
                return original_process(session, operation, executable=Path(sys.executable), arguments=["-c", script],
                    role="GATE", stage="inert_flight", limits=kwargs["limits"],
                    immutable_input_records=kwargs["immutable_input_records"])
            original_replace = os.replace
            def interrupted(source, destination):
                if Path(source).is_relative_to(store.root / "work") and Path(destination).is_relative_to(store.root / "runs"):
                    raise OSError("FIELD_SWEEP_PUBLICATION_SENTINEL")
                return original_replace(source, destination)
            with mock.patch.object(RunSession, "run_process", transport), \
                    mock.patch("msplatform.storage.store.os.replace", side_effect=interrupted), \
                    self.assertRaisesRegex(OSError, "FIELD_SWEEP_PUBLICATION_SENTINEL"):
                run_field_idealization_sweep(context, artifact_store=store,
                    **self.run_arguments(project, cases, "20261129_140200__test__simion__sweep-recovery"))
            with store._db() as db:
                store_run_id = db.execute("SELECT id FROM run_execution").fetchone()[0]
                asset_id = db.execute("SELECT id FROM assets").fetchone()[0]
            self.assertEqual(store.run_status(store_run_id)["publication_status"], "publishing")
            recovered = recover_field_sweep_finalization(context, artifact_store=store,
                stage_asset_id=asset_id, store_run_id=store_run_id)
            self.assertTrue(recovered["run_recovered"])
            self.assertFalse(recover_field_sweep_finalization(context, artifact_store=store,
                stage_asset_id=asset_id, store_run_id=store_run_id)["run_recovered"])
            self.assertEqual(observed, ["fly_real", "fly_ideal"])
            self.assertEqual(store.run_status(store_run_id)["publication_status"], "ready")
            native_run = next((Path(recovered["stage"]["path"]) / "runs").iterdir())
            self.assertEqual(json.loads((native_run / "summary.json").read_text())["particle_count"], 2)


if __name__ == "__main__":
    unittest.main()
