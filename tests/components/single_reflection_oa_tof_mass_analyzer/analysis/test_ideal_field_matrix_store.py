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
from msplatform.compute.oa_field_diagnostics import OaIdealFieldMatrixRequest, run_oa_ideal_field_matrix
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_parameterized_geometry_smoke_store import published_runtime_fixture
from tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_field_idealization_sweep_store import inert_preparation
from msplatform.compute.oa_field_reanalysis import OaIdealFieldMatrixReanalysisRequest, reanalyze_oa_ideal_field_matrix

ROOT = Path(__file__).resolve().parents[4]
PROJECT_ID = "single_reflection_oa_tof_mass_analyzer"


class IdealFieldMatrixStoreTests(unittest.TestCase):
    def fixture(self, root: Path):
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
            powershell_executable=Path(shutil.which("pwsh") or sys.executable), tools={"simion":Path(sys.executable)},
            host_state_path=root / "host.sqlite", policy_path=resource_path("host_resource_policy.json"),
            stage_policy_path=policy)
        host_environment = mock.patch.dict(os.environ, {
            "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": str(context.host_state_path),
            "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}, clear=False)
        host_environment.start()
        self.addCleanup(host_environment.stop)
        store = ArtifactStore(root/"store", high_water_bytes=500_000_000, low_water_bytes=400_000_000, safety_bytes=0)
        reference = published_runtime_fixture(root/"source", store)
        return reference, store, context

    @unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows managed Store fixture")
    def test_normal_matrix_runs_27_managed_operations_and_preserves_sources(self):
        with tempfile.TemporaryDirectory(prefix="ideal-matrix-store-") as temporary:
            root = Path(temporary)
            reference, store, context = self.fixture(root)
            source_root = Path(reference["manifest"]["path"]).parent
            before = {path:path.read_bytes() for path in source_root.rglob("*") if path.is_file()}
            original = RunSession.run_process
            observed = []
            geometry_script = "from pathlib import Path; import sys; Path(sys.argv[1]).write_text('STATUS=PASS\\n')"
            flight_script = "print('TRACE: detector_crossing ion=1 t=2 x=1 y=2 z=3 r=1 zmax=4'); print('TRACE: detector_crossing ion=2 t=3 x=1 y=2 z=3 r=2 zmax=4')"
            def transport(session, operation, **kwargs):
                observed.append((operation, list(kwargs["arguments"])))
                handled, outcome = inert_preparation(original, session, operation, kwargs)
                if handled:return outcome
                if operation == "geometry_validation":
                    return original(session, operation, executable=Path(sys.executable),
                        arguments=["-c", geometry_script, kwargs["arguments"][-1]], role="GATE",
                        stage="inert_geometry", limits=kwargs["limits"],
                        immutable_input_records=kwargs["immutable_input_records"])
                return original(session, operation, executable=Path(sys.executable),
                    arguments=["-c", flight_script], role="GATE", stage="inert_flight",
                    limits=kwargs["limits"], immutable_input_records=kwargs["immutable_input_records"])
            with mock.patch.object(RunSession, "run_process", transport):
                result = run_oa_ideal_field_matrix(OaIdealFieldMatrixRequest(reference,particle_count=2,seed=17),
                    context=context, artifact_store=store,
                    run_id="20261129_130000__test__simion__matrix-fixture",committed_new_bytes=100_000_000)
            run = Path(result["run_directory"])
            self.assertEqual(load_json(run / "summary.json")["cases"], 24)
            self.assertEqual(len(observed),27)
            self.assertEqual(len([name for name, _ in observed if name.startswith("fly_")]), 24)
            self.assertFalse((run/"logs/all__actual.log").exists())
            self.assertEqual([name for name, _ in observed].count("geometry_validation"), 1)
            self.assertEqual(len(list((run / "simion").glob("ions_*.ion"))), 4)
            self.assertEqual(len(list((run / "results").glob("*_particles.parquet"))), 24)
            all_args = next(args for name, args in observed if name == "fly_all__ideal_all")
            self.assertIn("ideal_accel_enable=1", all_args)
            self.assertIn("ideal_refl_stage1_enable=1", all_args)
            self.assertIn("ideal_refl_stage2_enable=1", all_args)
            actual_args = next(args for name, args in observed if name == "fly_all__actual")
            self.assertIn("ideal_accel_enable=0", actual_args)
            self.assertEqual(store.asset_status(result["store_stage_asset_id"])["state"], "ready")
            reanalysis = reanalyze_oa_ideal_field_matrix(OaIdealFieldMatrixReanalysisRequest(file_record(run / "run_manifest.json")), artifact_store=store, budget_bytes=16_000_000)
            self.assertEqual(reanalysis["cases"], 24)
            self.assertEqual(before, {path: path.read_bytes() for path in before})

    def test_archived_formal_reference_is_not_a_new_execution_input(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            reference, store, context = self.fixture(root)
            raw = root/'asset_manifest.json';raw.write_text('{}')
            with mock.patch.object(RunSession,'run_process') as native, self.assertRaisesRegex(ValueError,'same Store'):
                run_oa_ideal_field_matrix(OaIdealFieldMatrixRequest(dict(manifest=file_record(raw),product_id='formal')),
                    context=context,artifact_store=store,run_id='20261129_130100__test__simion__old-input',committed_new_bytes=100_000_000)
            native.assert_not_called()

    def test_old_executable_paths_are_retired(self):
        for path in ('workflows/ideal_field_diagnostic.py','workflows/field_idealization_sweep.py',
                     'adapters/simion/resources/run_ideal_field_diagnostic.ps1'):
            self.assertFalse((ROOT/'src/msplatform'/path).exists())
        source = (ROOT/'src/msplatform/applications/oa_field_diagnostics.py').read_text()
        self.assertIn('guard_native_source',source)
        self.assertNotIn('guard_formal_v1',source)
        self.assertFalse((ROOT/'src/msplatform/workflows/historical_field_diagnostic.py').exists())
        self.assertTrue((ROOT/'src/msplatform/applications/oa_field_reanalysis.py').is_file())

    def test_different_simion_executable_rejects_before_native(self):
        from dataclasses import replace
        with tempfile.TemporaryDirectory() as temporary:
            reference,store,context=self.fixture(Path(temporary))
            wrong=Path(temporary)/'inert-other-simion.exe'
            wrong.write_bytes(b'INERT incompatible binary; never executed')
            context=replace(context,tools={'simion':wrong})
            with mock.patch.object(RunSession,'run_process') as native,self.assertRaisesRegex(ValueError,'executable differs'):
                run_oa_ideal_field_matrix(OaIdealFieldMatrixRequest(reference),context=context,artifact_store=store,
                    run_id='20261129_130200__test__simion__other-tool',committed_new_bytes=100_000_000)
            native.assert_not_called()


if __name__ == "__main__":
    unittest.main()
