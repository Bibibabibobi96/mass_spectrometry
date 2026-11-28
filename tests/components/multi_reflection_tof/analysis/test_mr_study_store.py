"""Real Store and PowerShell behavior for independent MR study ownership."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.storage import ArtifactStore
from msplatform.workflows import mr_study_store

PWSH = shutil.which("pwsh")
RUN_ID = "20261128_120000__analysis__python__mirror-l0-l1-family"


@unittest.skipUnless(os.name == "nt" and PWSH, "Windows PowerShell 7 required")
class MrStudyStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="mr-study-store-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = ArtifactStore(self.root / "store")
        simion = self.root / "simion.exe"
        simion.write_bytes(b"inert identity; never launched")
        self.context = ExecutionContext(workspace=self.root / "workspace",
            python_executable=Path(sys.executable), powershell_executable=Path(PWSH),
            tools={"simion": simion}, host_state_path=self.root / "private-host.sqlite3",
            policy_path=resource_path("host_resource_policy.json"),
            stage_policy_path=mr_study_store._default_stage_policy(),
            execution_root=self.root / "aliases")
        self.contract = self.root / "contract.json"
        self.contract.write_text("{}\n", encoding="utf-8")
        self.request = self.root / "request.json"
        self.request.write_text(json.dumps({"run_id": RUN_ID,
            "arguments": {"ContractPath": str(self.contract)}}), encoding="utf-8")
        self.script = self.root / "inert_mr_action.ps1"
        self.script.write_text(r"""param([Parameter(Mandatory)][string]$PackagePath)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$package=Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
$run=$package['artifact_run_dir']
Write-Output 'independent scientific stdout'
[Console]::Error.WriteLine('independent scientific stderr')
$result=Join-Path $package['result_dir'] 'science.json'
[IO.File]::WriteAllText($result,'{"role":"inert_science"}')
$failed=[bool]$package['arguments']['Fail']
$summary=@{schema_version=1;role='inert_mr_science';status=$(if($failed){'failed'}else{'success'})}
[IO.File]::WriteAllText($package['summary'],($summary|ConvertTo-Json -Depth 10 -Compress))
if($package['arguments']['Tamper']){
 [IO.File]::WriteAllText($package['arguments']['ContractPath'],'tampered')
}
if($failed){exit 7}
""", encoding="utf-8")
        self.calls = 0

    def invoke(self, *, arguments=None, interrupt_publication=False):
        real_run = RunSession.run_process
        def counted(session, operation_id, **kwargs):
            self.calls += 1
            self.assertEqual(operation_id, "mr_study_action")
            self.assertEqual((kwargs["role"], kwargs["stage"]), ("GATE", "theory_compute"))
            return real_run(session, operation_id, **kwargs)
        patches = [patch.object(mr_study_store, "_resource", return_value=self.script),
                   patch.object(RunSession, "run_process", new=counted)]
        if arguments is not None:
            self.request.write_text(json.dumps({"run_id": RUN_ID, "arguments": arguments}), encoding="utf-8")
        if interrupt_publication:
            real_replace = os.replace
            def interrupted(source, destination):
                if (Path(source).is_relative_to(self.store.root / "work")
                        and Path(destination).is_relative_to(self.store.root / "runs")):
                    raise OSError("MR_PUBLICATION_SENTINEL")
                return real_replace(source, destination)
            patches.append(patch("msplatform.storage.store.os.replace", side_effect=interrupted))
        started = []
        try:
            for apply in patches:
                apply.start()
                started.append(apply)
            return mr_study_store.run_mr_study(self.context,
                artifact_store=self.store, study="mirror_l0_l1_candidate", request_path=self.request)
        finally:
            for apply in reversed(started):
                apply.stop()

    def test_success_has_split_logs_and_idempotent_recovery(self) -> None:
        result = self.invoke()
        self.assertEqual(result["status"], "success")
        self.assertEqual(self.calls, 1)
        run = Path(result["run_directory"])
        self.assertIn("independent scientific stdout", (run / "logs/operation_0001.stdout.log").read_text())
        self.assertIn("independent scientific stderr", (run / "logs/operation_0001.stderr.log").read_text())
        self.assertTrue(self.store.inspect_run(result["store_run_id"]).is_dir())
        asset_id = result["native_stage_asset_ids"][0]
        self.assertFalse(mr_study_store.recover_mr_study_publication(
            artifact_store=self.store, store_run_id=result["store_run_id"])["recovered"])
        self.assertFalse(mr_study_store.recover_mr_study_stage(
            artifact_store=self.store, native_stage_asset_id=asset_id, context=self.context)["recovered"])
        self.assertEqual(self.calls, 1)

    def test_failure_preserves_failed_stage_without_scientific_replay(self) -> None:
        with self.assertRaisesRegex(Exception, "Observed process failed") as caught:
            self.invoke(arguments={"ContractPath": str(self.contract), "Fail": True})
        self.assertEqual(self.calls, 1)
        store_id = next(note.rsplit(": ", 1)[1] for note in caught.exception.__notes__
                        if note.startswith("MR Store run_id: "))
        with self.store._db() as database:
            asset_id = database.execute(
                "SELECT asset_id FROM native_run_ids WHERE run_id=?", (RUN_ID,)).fetchone()[0]
        self.assertEqual(self.store.run_status(store_id)["execution_status"], "failed")
        with self.store._db() as database:
            self.assertEqual(database.execute("SELECT state FROM assets WHERE id=?", (asset_id,)).fetchone()[0], "failed")
        self.assertFalse(mr_study_store.recover_mr_study_stage(
            artifact_store=self.store, native_stage_asset_id=asset_id, context=self.context)["recovered"])
        self.assertEqual(self.calls, 1)

    def test_interrupted_publication_recovers_once_without_action_replay(self) -> None:
        with self.assertRaisesRegex(OSError, "MR_PUBLICATION_SENTINEL") as caught:
            self.invoke(interrupt_publication=True)
        store_id = next(note.rsplit(": ", 1)[1] for note in caught.exception.__notes__
                        if note.startswith("MR Store run_id: "))
        self.assertEqual(self.store.run_status(store_id)["publication_status"], "publishing")
        self.assertTrue(mr_study_store.recover_mr_study_publication(
            artifact_store=self.store, store_run_id=store_id)["recovered"])
        self.assertFalse(mr_study_store.recover_mr_study_publication(
            artifact_store=self.store, store_run_id=store_id)["recovered"])
        self.assertEqual(self.calls, 1)

    def test_source_write_exclusion_is_active_during_action(self) -> None:
        with self.assertRaisesRegex(Exception, "Observed process failed"):
            self.invoke(arguments={"ContractPath": str(self.contract), "Tamper": True})
        self.assertEqual(self.contract.read_text(), "{}\n")
        self.assertEqual(self.calls, 1)

    def test_missing_scientific_input_fails_before_store_run(self) -> None:
        self.request.write_text(json.dumps({"run_id": RUN_ID,
            "arguments": {"MirrorRunManifest": str(self.root / "missing.json")}}), encoding="utf-8")
        with self.assertRaises(FileNotFoundError):
            mr_study_store.run_mr_study(self.context, artifact_store=self.store,
                study="mirror_exact_k_operating_point", request_path=self.request)
        with self.store._db() as database:
            self.assertEqual(database.execute("SELECT count(*) FROM runs").fetchone()[0], 0)

    def test_analytic_missing_inputs_fail_before_any_store_run(self) -> None:
        cases = [
            ("mirror_l0_l1_candidate", {"ContractPath": str(self.root / "missing-contract.json")}),
            ("dual_stripe_operating_seed", {"MirrorRunManifest": str(self.root / "missing-mirror.json")}),
        ]
        for study, arguments in cases:
            with self.subTest(study=study):
                self.request.write_text(json.dumps({"run_id": RUN_ID, "arguments": arguments}), encoding="utf-8")
                with self.assertRaises(FileNotFoundError):
                    mr_study_store.run_mr_study(self.context, artifact_store=self.store,
                        study=study, request_path=self.request)
        self.request.write_text(json.dumps({"arguments": {
            "AcceleratorComponentContractPath": str(self.root / "missing-oa.json"),
            "AcceleratorGeometryProfileId": "profile", "MirrorRunManifest": str(self.root / "missing-mirror.json")}}), encoding="utf-8")
        with self.assertRaises(FileNotFoundError):
            mr_study_store.run_target_operating_point_chain(
                self.context, artifact_store=self.store, request_path=self.request)
        with self.store._db() as database:
            self.assertEqual(database.execute("SELECT count(*) FROM runs").fetchone()[0], 0)

    def test_legacy_execution_overrides_are_rejected_before_store_run(self) -> None:
        self.request.write_text(json.dumps({"run_id": RUN_ID,
            "arguments": {"ContractPath": str(self.contract), "ArtifactRoot": str(self.root / "old")}}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "ArtifactRoot"):
            self.invoke()
        with self.store._db() as database:
            self.assertEqual(database.execute("SELECT count(*) FROM runs").fetchone()[0], 0)

    def test_target_chain_feeds_exact_manifest_to_stripe(self) -> None:
        from msplatform.io.manifest_records import file_record
        accelerator = self.root / "oa.json"
        accelerator.write_text("{}\n", encoding="utf-8")
        mirror = self.root / "mirror-input.json"
        mirror.write_text("{}\n", encoding="utf-8")
        self.contract.write_text(json.dumps({"nominal": {"target_drift_period_ratio": 24.5}}), encoding="utf-8")
        exact_run = self.root / "exact"
        stripe_run = self.root / "stripe"
        exact_run.mkdir()
        stripe_run.mkdir()
        (exact_run / "summary.json").write_text(json.dumps({"selected_operating_point": {
            "calculated_td_over_t0": 24.5, "energy_per_charge_v": 4000.0,
            "mirror_voltages_v": [0.0, -1.0, -2.0, 3.0, 4.0]}}), encoding="utf-8")
        (stripe_run / "summary.json").write_text(json.dumps({
            "qualification": "solver_neutral_nominal_initialization__P1_P2_and_finite_3d_pending",
            "selected_seed": {"stripe_biases_v": [-26.0, 0.0]}, "next_gate": "native_flight"}), encoding="utf-8")
        for run in (exact_run, stripe_run):
            (run / "run_manifest.json").write_text("{}\n", encoding="utf-8")
        calls = []
        def fake_study(context, *, artifact_store, study, request_path):
            request = json.loads(request_path.read_text(encoding="utf-8"))
            calls.append((study, request))
            run = exact_run if study == "mirror_exact_k_operating_point" else stripe_run
            return {"manifest": file_record(run / "run_manifest.json", "required_evidence"),
                    "store_run_id": study + "-store"}
        self.request.write_text(json.dumps({"arguments": {
            "AcceleratorComponentContractPath": str(accelerator), "AcceleratorGeometryProfileId": "profile",
            "MirrorRunManifest": str(mirror), "ContractPath": str(self.contract), "ChainStamp": "20261128_120000"}}), encoding="utf-8")
        with patch.object(mr_study_store, "run_mr_study", new=fake_study):
            result = mr_study_store.run_target_operating_point_chain(
                self.context, artifact_store=self.store, request_path=self.request)
        self.assertEqual([call[0] for call in calls],
            ["mirror_exact_k_operating_point", "dual_stripe_operating_seed"])
        self.assertEqual(calls[0][1]["run_id"], "20261128_120000__analysis__python__mirror-exact-k-operating-point")
        self.assertEqual(calls[1][1]["run_id"], "20261128_120000__analysis__python__dual-stripe-exact-k-operating-seed")
        self.assertEqual(calls[1][1]["arguments"]["ExactKRunManifest"], str(exact_run / "run_manifest.json"))
        self.assertEqual(result["target_half_oscillation_count"], 49)
        self.assertEqual(result["stripe_biases_v"], [-26.0, 0.0])


if __name__ == "__main__":
    unittest.main()
