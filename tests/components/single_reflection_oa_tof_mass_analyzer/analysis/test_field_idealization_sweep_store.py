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
from msplatform.storage import ArtifactStore
from msplatform.applications.oa_field_diagnostics import SWEEP_MODE as MODE
from msplatform.compute.oa_field_diagnostics import OaFieldSweepRequest, run_oa_field_sweep
from msplatform.components.single_reflection_oa_tof.field_diagnostics import validate_sweep_cases
from msplatform.execution.owner import recover_store_stage
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_parameterized_geometry_smoke_store import published_runtime_fixture


def recover_field_sweep_finalization(context, **kwargs):
    return recover_store_stage(context, project=PROJECT, modes={MODE}, **kwargs)


def inert_preparation(original, session, operation, kwargs):
    if operation == 'materialize_runtime':
        return True, original(session, operation, **kwargs)
    if operation == 'rebind_runtime':
        args = kwargs['arguments']
        script = "from pathlib import Path;import shutil,sys; p=Path(sys.argv[1]);shutil.copyfile(sys.argv[2],p.with_suffix('.lua'));shutil.copyfile(sys.argv[3],p.with_suffix('.fly2'))"
        return True, original(session, operation, executable=Path(sys.executable), arguments=['-c',script,args[4],args[6],args[7]],
            role='GATE', stage='inert_rebind', limits=kwargs['limits'], immutable_input_records=kwargs['immutable_input_records'])
    return False, None

from msplatform.compute.oa_field_reanalysis import OaFieldSweepReanalysisRequest, reanalyze_oa_field_sweep
from msplatform.io.manifest_records import file_record

PROJECT = "single_reflection_oa_tof_mass_analyzer"


class FieldIdealizationSweepStoreTests(unittest.TestCase):
    def fixture(self, root: Path):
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
            powershell_executable=Path(shutil.which("pwsh") or sys.executable), tools={"simion":Path(sys.executable)},
            host_state_path=root / "host.sqlite", policy_path=resource_path("host_resource_policy.json"),
            stage_policy_path=policy)
        host_environment = mock.patch.dict(os.environ, {
            "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": str(context.host_state_path),
            "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}, clear=False)
        host_environment.start()
        self.addCleanup(host_environment.stop)
        store = ArtifactStore(root / "store", high_water_bytes=500_000_000,
                              low_water_bytes=400_000_000, safety_bytes=0)
        reference = published_runtime_fixture(root/"source", store)
        return reference, cases, context, store

    def run_arguments(self, project, cases, run_id):
        return dict(request=OaFieldSweepRequest(project,tuple(json.loads(cases.read_text())['cases']),particle_count=2,seed=17),
            run_id=run_id, committed_new_bytes=100_000_000)

    def test_selector_validation_preserves_supported_and_invalid_cases(self):
        config = Path(__file__).resolve().parents[4] / (
            "src/msplatform/components/single_reflection_oa_tof/config/diagnostics/field_idealization_feasibility.json"
        )
        self.assertEqual(len(validate_sweep_cases(json.loads(config.read_text(encoding="utf-8-sig"))["cases"])), 4)
        self.assertEqual(len(validate_sweep_cases(({"id": "drift", "selector": "ideal:drift.ez"},))), 1)
        for selector, reason in (("ideal:stage1.ex", "supports composable Ez only"),
                                 ("ideal:unknown.ez", "Unsupported SIMION field region")):
            with self.subTest(selector=selector), self.assertRaisesRegex(ValueError, reason):
                validate_sweep_cases(({"id": "bad", "selector": selector},))
        repeated = {"id": "same", "selector": "real"}
        with self.assertRaisesRegex(ValueError, "unique"):
            validate_sweep_cases((repeated, repeated))

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed source guards")
    def test_success_shared_cohort_source_guards_and_historical_roundtrip(self):
        with tempfile.TemporaryDirectory(prefix="field-sweep-store-") as temporary:
            root = Path(temporary)
            project, cases, context, store = self.fixture(root)
            configured = json.loads(cases.read_text(encoding="utf-8"))
            configured["cases"][1]["id"] = "__"
            cases.write_text(json.dumps(configured), encoding="utf-8")
            source_root = Path(project["manifest"]["path"]).parent
            before = {path: path.read_bytes() for path in source_root.rglob("*") if path.is_file()}
            original = RunSession.run_process
            observed, protected = [], []
            script = "print('TRACE: detector_crossing ion=1 t=2 x=1 y=2 z=3 r=1 zmax=4'); print('TRACE: detector_crossing ion=2 t=3 x=1 y=2 z=3 r=2 zmax=4')"
            def transport(session, operation, **kwargs):
                observed.append((operation, list(kwargs["arguments"])))
                if not protected:
                    with self.assertRaises(PermissionError):
                        (source_root / "simion/oatof_ideal_grounded.iob").unlink()
                    protected.append(True)
                handled, outcome = inert_preparation(original, session, operation, kwargs)
                if handled:return outcome
                return original(session, operation, executable=Path(sys.executable), arguments=["-c", script],
                    role="GATE", stage="inert_flight", limits=kwargs["limits"],
                    immutable_input_records=kwargs["immutable_input_records"])
            with mock.patch.object(RunSession, "run_process", transport):
                result = run_oa_field_sweep(context=context, artifact_store=store,
                    **self.run_arguments(project, cases, "20261129_140000__test__simion__sweep-store"))
            run = Path(result["run_directory"])
            summary = json.loads((run / "summary.json").read_text())
            self.assertFalse((run / "sweep_summary.csv").exists())
            manifest = json.loads((run / "run_manifest.json").read_text())
            self.assertNotIn("sweep_summary.csv", [Path(row["path"]).name for row in manifest["outputs"]])
            self.assertTrue((run / "logs/operation_0003.stdout.log").is_file())
            self.assertFalse((run / "logs/real.log").exists())
            self.assertFalse((run / "logs/real.stderr.log").exists())
            sealed = {path: path.read_bytes() for path in run.rglob("*") if path.is_file()}
            self.assertEqual([row["case_id"] for row in summary["cases"]], ["real", "__"])
            self.assertTrue(all(row["detected"] == 2 for row in summary["cases"]))
            self.assertTrue(all(type(row["solve_seconds"]) is float for row in summary["cases"]))
            ion_args = [args[args.index("--particles") + 1] for name, args in observed if name.startswith("fly_")]
            self.assertEqual(len(set(ion_args)), 1)
            ideal_args = next(args for name, args in observed if name == "fly___")
            self.assertIn("ideal_drift_ez_enable=1", ideal_args)
            self.assertIn("ideal_accel_ez_enable=0", ideal_args)
            self.assertEqual(protected, [True])
            self.assertEqual(before, {path: path.read_bytes() for path in before})
            original_copy = shutil.copyfile
            historical_hold = []
            def checked_copy(source, destination, *args, **kwargs):
                if Path(source).name == "operation_0003.stdout.log":
                    with self.assertRaises(PermissionError):
                        Path(source).unlink()
                    historical_hold.append(True)
                return original_copy(source, destination, *args, **kwargs)
            with mock.patch("msplatform.applications.oa_field_reanalysis.shutil.copyfile", side_effect=checked_copy):
                reanalysis = reanalyze_oa_field_sweep(OaFieldSweepReanalysisRequest(file_record(run / "run_manifest.json")), artifact_store=store, budget_bytes=16_000_000)
            self.assertEqual(reanalysis["cases"], 2)
            self.assertEqual(historical_hold, [True])
            self.assertEqual(sealed, {path: path.read_bytes() for path in sealed})
            analysis_run = store.inspect_run(reanalysis["store_run_id"])
            self.assertFalse((analysis_run / "sweep_summary.csv").exists())
            analysis = json.loads((analysis_run / "summary.json").read_text())
            self.assertEqual([row["case_id"] for row in analysis["cases"]], ["real", "__"])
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
                handled, outcome = inert_preparation(original, session, operation, kwargs)
                if handled:return outcome
                return original(session, operation, executable=Path(sys.executable), arguments=["-c", code],
                    role="GATE", stage="inert_flight", limits=kwargs["limits"],
                    immutable_input_records=kwargs["immutable_input_records"])
            with mock.patch.object(RunSession, "run_process", transport), \
                    self.assertRaises(ProcessExecutionError):
                run_oa_field_sweep(context=context, artifact_store=store,
                    **self.run_arguments(project, cases, "20261129_140100__test__simion__sweep-failed"))
            with store._db() as db:
                self.assertEqual(db.execute("SELECT state FROM assets WHERE state='failed'").fetchall(), [("failed",)])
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
                handled, outcome = inert_preparation(original_process, session, operation, kwargs)
                if handled:return outcome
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
                run_oa_field_sweep(context=context, artifact_store=store,
                    **self.run_arguments(project, cases, "20261129_140200__test__simion__sweep-recovery"))
            with store._db() as db:
                store_run_id = db.execute("SELECT id FROM run_execution").fetchone()[0]
                asset_id = db.execute("SELECT id FROM assets ORDER BY rowid DESC").fetchone()[0]
            self.assertEqual(store.run_status(store_run_id)["publication_status"], "publishing")
            recovered = recover_field_sweep_finalization(context, artifact_store=store,
                stage_asset_id=asset_id, store_run_id=store_run_id)
            self.assertTrue(recovered["run_recovered"])
            self.assertFalse(recover_field_sweep_finalization(context, artifact_store=store,
                stage_asset_id=asset_id, store_run_id=store_run_id)["run_recovered"])
            self.assertEqual(observed, ["materialize_runtime", "rebind_runtime", "fly_real", "fly_ideal"])
            self.assertEqual(store.run_status(store_run_id)["publication_status"], "ready")
            native_run = next((Path(recovered["stage"]["path"]) / "runs").iterdir())
            self.assertEqual(json.loads((native_run / "summary.json").read_text())["particle_count"], 2)


if __name__ == "__main__":
    unittest.main()
