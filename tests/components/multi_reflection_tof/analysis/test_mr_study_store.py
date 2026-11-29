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
@patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""})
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
        self.context.workspace.mkdir(parents=True)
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
$proposal=[bool]$package['arguments']['ProposalOnly']
$scientificStatus=if($failed){'failed'}elseif($proposal){'no_local_gamma_bracket__additional_fixed_grid_secant_required'}else{'success'}
$summary=@{schema_version=1;role='inert_mr_science';status=$scientificStatus}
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

    def test_proposal_only_scientific_status_is_not_an_execution_failure(self) -> None:
        result = self.invoke(arguments={"ContractPath": str(self.contract), "ProposalOnly": True})
        self.assertEqual(result["status"], "success")
        summary = json.loads((Path(result["run_directory"]) / "summary.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(summary["status"], "success")
        completion = json.loads((Path(result["run_directory"]) / "results/execution_completion.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(completion["summary"]["scientific_status"],
            "no_local_gamma_bracket__additional_fixed_grid_secant_required")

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

    def _seal_run(self, run: Path, mode: str, outputs: list[Path], *,
                  inputs: dict[str, str] | None = None, parameters: dict | None = None,
                  status: str = "success") -> Path:
        from msplatform.backends.simion.native_completion import retention_api
        from msplatform.execution.manifest_publication import publish_run_manifest
        run.mkdir(parents=True, exist_ok=True)
        config = dict(schema_version=2, run_id=run.name, project="multi_reflection_tof", mode=mode,
            project_root=str(run), inputs=inputs or {}, parameters=parameters or {},
            paths={"artifact_root": str(self.root)},
            artifact_retention={"policy_version": 1, "class": "compact"},
            capacity_ledger_lifecycle={"schema_version": 1, "enabled": False,
                "artifact_root": str(self.root), "light_evidence_budget_bytes": 16777216})
        (run / "run_config.json").write_text(json.dumps(config), encoding="utf-8")
        manifest = run / "run_manifest.json"
        if manifest.exists():
            manifest.unlink()
        publish_run_manifest(run / "run_config.json", status, software=["Python 3.11"],
            output_paths=outputs, retention_api=retention_api)
        return manifest

    def _pulse_request(self, *, invalid: bool = False) -> dict:
        from msplatform.backends.simion.mr_bunch_source import (
            materialize_bunch_source, source_cohort_identity)
        from tests.components.multi_reflection_tof.analysis.test_bunch_source_and_schedule import _states
        suffix = "-invalid" if invalid else ""
        source_run = self.root / ("20261129_010000__analysis__python__bunch-source" + suffix)
        (source_run / "results").mkdir(parents=True)
        table = source_run / "results/bunch_source_states.csv"
        fly2 = source_run / "results/bunch_source.fly2"
        receipt = source_run / "results/bunch_source_receipt.json"
        summary = source_run / "summary.json"
        summary.write_text('{"status":"success"}\n', encoding="utf-8")
        materialize_bunch_source(states=_states(100), mother_particle_count=100,
            source_profile_id="full_mrtof_ideal_bunch_v1", frame_id="mrtof_workbench_v2",
            state_table_path=table, fly2_path=fly2, receipt_path=receipt)
        source = json.loads(receipt.read_text(encoding="utf-8"))
        source_manifest = self._seal_run(source_run, "deterministic_bunch_source_materialization",
            [summary, table, fly2, receipt])
        pilot_run = self.root / ("20261129_010001__sim__simion__static-pilot" + suffix)
        (pilot_run / "results").mkdir(parents=True)
        (pilot_run / "logs").mkdir()
        trial = {
            "source_particle_count": 100, "source_cohort": source_cohort_identity(source),
            "fly2_sha256": source["fly2"]["sha256"], "selected_axial_energy_per_charge_v": 4000.0,
            "mirror_voltages_v": [0.0, 100.0, 200.0, 300.0, 4500.0],
            "stripe_biases_v": [-25.0, 51.0], "prism_voltages_v": [177.0, -179.0],
            "accelerator_endpoint_voltages_v": [4000.0, 1000.0, 0.0],
            "accelerator_ring_voltages_v": [3500.0, 3000.0, 2500.0, 2000.0, 1500.0],
            "trajectory_profile": {"profile_id": "pilot", "maximum_step_us": 0.002},
            "inputs": {"reviewed_contract_sha256": "a" * 64},
            "flight_scope": "complete_three_dimensional_static_return",
            "target_drift_period_ratio": 25.5, "target_half_oscillation_count": 51,
            "accelerator_pulse": {"mode": "fixed_global_time" if invalid else "static",
                "qualification": "static_accelerator", "fixed_global_time_applied": invalid},
        }
        trial_path = pilot_run / "results/two_prism_trial_materialization.json"
        trial_path.write_text(json.dumps(trial), encoding="utf-8")
        log = pilot_run / "logs/native_two_prism_flight.log"
        log.write_text("".join(
            "MRTOF_EVENT accelerator_safe_exit "
            f"ion={particle_id} t_us={1.8 + particle_id * 1e-5:.12g} "
            "from_instance=3 to_instance=1 x_mm=0 y_mm=-55 z_mm=-6 "
            "vx_mm_us=0 vy_mm_us=1 vz_mm_us=-10\n" for particle_id in range(1, 101)), encoding="utf-8")
        pilot_summary = pilot_run / "summary.json"
        pilot_summary.write_text('{"status":"success"}\n', encoding="utf-8")
        pilot_manifest = self._seal_run(pilot_run, "finite_3d_bunch_static_pilot",
            [pilot_summary, trial_path, log])
        return {"BunchSourceRunManifest": str(source_manifest),
            "StaticPilotRunManifest": str(pilot_manifest), "PilotTrialReceiptPath": str(trial_path),
            "PilotLogPath": str(log), "GuardUs": 0.002}

    def test_real_pulse_schedule_success_and_static_input_failure(self) -> None:
        arguments = self._pulse_request()
        run_id = "20261129_010002__analysis__python__mrtof-bunch-pulse-schedule"
        self.request.write_text(json.dumps({"run_id": run_id, "arguments": arguments}), encoding="utf-8")
        result = mr_study_store.run_mr_study(self.context, artifact_store=self.store,
            study="freeze_bunch_pulse_schedule", request_path=self.request)
        schedule = json.loads((Path(result["run_directory"]) /
            "results/bunch_global_pulse_schedule.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(schedule["safe_exit_definition"]["event_count"], 100)
        self.assertAlmostEqual(schedule["pulse_off_time_us"], 1.803)
        self.assertEqual(self.store.run_status(result["store_run_id"])["execution_status"], "succeeded")

        failing_store = ArtifactStore(self.root / "failed-store")
        invalid = self._pulse_request(invalid=True)
        self.request.write_text(json.dumps({"run_id": run_id, "arguments": invalid}), encoding="utf-8")
        with self.assertRaisesRegex(Exception, "Observed process failed") as caught:
            mr_study_store.run_mr_study(self.context, artifact_store=failing_store,
                study="freeze_bunch_pulse_schedule", request_path=self.request)
        store_id = next(note.rsplit(": ", 1)[1] for note in caught.exception.__notes__
                        if note.startswith("MR Store run_id: "))
        self.assertEqual(failing_store.run_status(store_id)["execution_status"], "failed")
        with failing_store._db() as database:
            asset_id = database.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                (run_id,)).fetchone()[0]
        self.assertFalse(mr_study_store.recover_mr_study_stage(artifact_store=failing_store,
            native_stage_asset_id=asset_id, context=self.context)["recovered"])

    def test_real_single_center_store_analysis(self) -> None:
        from tests.components.multi_reflection_tof.analysis.test_single_center_timestep_convergence import _write_run
        manifests = []
        specifications = (
            ("20261129_020000__sim__simion__center-coarse", 0.002, 0.0),
            ("20261129_020001__sim__simion__center-middle", 0.0002, 0.0008),
            ("20261129_020002__sim__simion__center-fine", 0.00002, 0.001),
        )
        for name, step, shift in specifications:
            run = _write_run(self.root, name, step, shift)
            previous = json.loads((run / "run_manifest.json").read_text(encoding="utf-8"))
            inputs = {}
            for key in previous["inputs"]:
                if key == "accelerator_pulse_schedule":
                    continue
                path = run / "inputs" / (key + ".json")
                path.parent.mkdir(exist_ok=True)
                path.write_bytes(b"0123456789")
                inputs[key] = str(path)
            outputs = [run / "summary.json", run / "results/two_prism_trial_materialization.json",
                run / "results/two_prism_trial_observation.json", run / "logs/native_two_prism_flight.log"]
            manifests.append(self._seal_run(run, "finite_3d_two_prism_voltage_trial", outputs,
                inputs=inputs, parameters={"flight_scope": "complete_three_dimensional_static_return"}))
        run_id = "20261129_020003__analysis__python__mrtof-single-center-timestep-convergence"
        self.request.write_text(json.dumps({"run_id": run_id,
            "arguments": {"RunManifestPaths": [str(path) for path in manifests]}}), encoding="utf-8")
        result = mr_study_store.run_mr_study(self.context, artifact_store=self.store,
            study="single_center_timestep_convergence", request_path=self.request)
        analysis = json.loads((Path(result["run_directory"]) /
            "results/single_center_timestep_convergence.json").read_text(encoding="utf-8-sig"))
        self.assertEqual([level["maximum_step_us"] for level in analysis["levels"]],
            [0.002, 0.0002, 0.00002])
        self.assertIsNone(analysis["acceptance_threshold"])

    def test_ip_store_budget_native_process_failure_and_recovery(self) -> None:
        contract = self.root / "ip-contract.json"
        contract.write_text(json.dumps({"role": "ip_prism_distance_experiment",
            "committed_new_bytes": 1048576}), encoding="utf-8")
        original_process = RunSession.run_process
        calls = []
        def transport(session, operation_id, **kwargs):
            calls.append((kwargs["role"], kwargs["stage"]))
            self.assertEqual((kwargs["role"], kwargs["stage"]), ("SIMION", "pa_refine"))
            failed = "failed" in session.run_id
            summary = {"schema_version": 1, "role": "ip_prism_distance_study_summary",
                "status": "failed" if failed else "success"}
            code = "import json,pathlib,sys;pathlib.Path(sys.argv[1]).write_text(json.dumps(" + repr(summary) + "));sys.exit(" + ("7" if failed else "0") + ")"
            kwargs.update(executable=Path(sys.executable),
                arguments=["-c", code, str(session.artifact_run_dir / "summary.json")])
            return original_process(session, operation_id, **kwargs)
        with patch.object(mr_study_store, "_resource", return_value=self.script), patch.object(
                RunSession, "run_process", new=transport):
            run_id = "20261129_030000__build__simion__ip-prism-store"
            self.request.write_text(json.dumps({"run_id": run_id,
                "arguments": {"ContractPath": str(contract)}}), encoding="utf-8")
            result = mr_study_store.run_mr_study(self.context, artifact_store=self.store,
                study="ip_prism_distance_study", request_path=self.request)
            request = json.loads((Path(result["run_directory"]) / "inputs/execution_request.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(request["capacity"]["committed_new_bytes"], 1048576)
            self.assertEqual(request["retention"]["class"], "solver_review")
            self.assertEqual(self.store.run_status(result["store_run_id"])["execution_status"], "succeeded")

            failed_store = ArtifactStore(self.root / "ip-failed-store")
            failed_id = "20261129_030001__build__simion__ip-prism-store-failed"
            self.request.write_text(json.dumps({"run_id": failed_id,
                "arguments": {"ContractPath": str(contract)}}), encoding="utf-8")
            with self.assertRaisesRegex(Exception, "Observed process failed") as caught:
                mr_study_store.run_mr_study(self.context, artifact_store=failed_store,
                    study="ip_prism_distance_study", request_path=self.request)
            store_id = next(note.rsplit(": ", 1)[1] for note in caught.exception.__notes__
                            if note.startswith("MR Store run_id: "))
            self.assertEqual(failed_store.run_status(store_id)["execution_status"], "failed")
            with failed_store._db() as database:
                asset_id = database.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                    (failed_id,)).fetchone()[0]
            before = len(calls)
            self.assertFalse(mr_study_store.recover_mr_study_stage(artifact_store=failed_store,
                native_stage_asset_id=asset_id, context=self.context)["recovered"])
            self.assertEqual(len(calls), before)

    def test_ip_analysis_only_contract_is_rejected_before_store_registration(self) -> None:
        contract = self.root / "ip-analysis-only.json"
        contract.write_text(json.dumps({"role": "ip_prism_recorded_aperture_comparison",
            "committed_new_bytes": 1048576}), encoding="utf-8")
        self.request.write_text(json.dumps({"run_id": "20261129_030002__build__simion__ip-analysis-only",
            "arguments": {"ContractPath": str(contract)}}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "analysis-only"):
            mr_study_store.run_mr_study(self.context, artifact_store=self.store,
                study="ip_prism_distance_study", request_path=self.request)
        with self.store._db() as database:
            self.assertEqual(database.execute("SELECT count(*) FROM runs").fetchone()[0], 0)

    def _cad_sources(self, *, publication: bool = False) -> dict:
        field = self.root / "20261129_040000__build__simion__cad-field"
        (field / "inputs").mkdir(parents=True, exist_ok=True)
        geometry = field / "inputs/resolved_geometry.json"
        authority = field / "inputs/frozen_input.json"
        geometry.write_text("{}\n", encoding="utf-8")
        authority.write_text("{}\n", encoding="utf-8")
        field_summary = field / "summary.json"
        field_summary.write_text('{"status":"success"}\n', encoding="utf-8")
        self._seal_run(field, "native_static_field", [field_summary, geometry, authority])
        assembly = self.root / "20261129_040001__sim__simion__cad-assembly"
        (assembly / "results").mkdir(parents=True, exist_ok=True)
        materialization = assembly / "results/two_prism_trial_materialization.json"
        materialization.write_text("{}\n", encoding="utf-8")
        assembly_summary = assembly / "summary.json"
        assembly_summary.write_text('{"status":"success"}\n', encoding="utf-8")
        self._seal_run(assembly, "finite_3d_two_prism_voltage_trial", [assembly_summary, materialization])
        arguments = {"FieldRunPath": str(field), "AssemblyRunPath": str(assembly),
            "ExchangeFormat": "step"}
        if publication:
            publish = self.root / "20261129_040002__build__cad__publication-source"
            publish.mkdir(exist_ok=True)
            validation = publish / "cad_validation.json"
            validation.write_text(json.dumps({"exchange_format": "step"}), encoding="utf-8")
            archive = publish / "mrtof_step_delivery.zip"
            archive.write_bytes(b"x" * 100)
            publish_summary = publish / "summary.json"
            publish_summary.write_text('{"status":"success"}\n', encoding="utf-8")
            self._seal_run(publish, "resolved_engineering_cad_export",
                [publish_summary, validation, archive])
            arguments["PublishCadRunPath"] = str(publish)
        return arguments

    def test_cad_check_only_has_no_store_run_and_actual_requires_approval(self) -> None:
        from types import SimpleNamespace
        arguments = dict(self._cad_sources(), CheckOnly=True)
        run_id = "20261129_040003__build__cad__check-only"
        self.request.write_text(json.dumps({"run_id": run_id, "arguments": arguments}), encoding="utf-8")
        def check_only(_command, **kwargs):
            Path(kwargs["stdout"]).write_text("MRTOF_CAD_CHECK_ONLY=PASS\n", encoding="utf-8")
            Path(kwargs["stderr"]).write_text("", encoding="utf-8")
            return SimpleNamespace(returncode=0), None
        with patch("msplatform.workflows.mr_study_store.run_observed_process", side_effect=check_only) as call:
            result = mr_study_store.run_mr_study(self.context, artifact_store=self.store,
                study="resolved_cad_export", request_path=self.request)
        self.assertTrue(result["store_run_created"] is False)
        self.assertEqual(call.call_count, 1)
        with self.store._db() as database:
            self.assertEqual(database.execute("SELECT count(*) FROM runs").fetchone()[0], 0)
        self.request.write_text(json.dumps({"run_id": run_id,
            "arguments": self._cad_sources()}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "requires Approved"):
            mr_study_store.run_mr_study(self.context, artifact_store=self.store,
                study="resolved_cad_export", request_path=self.request)
        with self.store._db() as database:
            self.assertEqual(database.execute("SELECT count(*) FROM runs").fetchone()[0], 0)

    def test_cad_store_modes_budgets_failure_and_recovery(self) -> None:
        original_process = RunSession.run_process
        stages = []
        def transport(session, operation_id, **kwargs):
            stages.append(kwargs["stage"])
            failed = "failed" in session.run_id
            summary = {"schema_version": 1, "role": "mrtof_cad_export_summary",
                "status": "failed" if failed else "success"}
            code = "import json,pathlib,sys;pathlib.Path(sys.argv[1]).write_text(json.dumps(" + repr(summary) + "));sys.exit(" + ("7" if failed else "0") + ")"
            kwargs.update(executable=Path(sys.executable),
                arguments=["-c", code, str(session.artifact_run_dir / "summary.json")])
            return original_process(session, operation_id, **kwargs)
        with patch.object(mr_study_store, "_resource", return_value=self.script), patch.object(
                RunSession, "run_process", new=transport):
            arguments = dict(self._cad_sources(), Approved=True)
            run_id = "20261129_040004__build__cad__store-export"
            self.request.write_text(json.dumps({"run_id": run_id, "arguments": arguments}), encoding="utf-8")
            result = mr_study_store.run_mr_study(self.context, artifact_store=self.store,
                study="resolved_cad_export", request_path=self.request)
            request = json.loads((Path(result["run_directory"]) / "inputs/execution_request.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(request["capacity"]["committed_new_bytes"], 536870912)
            self.assertEqual(request["retention"]["class"], "solver_review")
            self.assertEqual(request["package"]["mode"], "resolved_engineering_cad_export")

            publication_store = ArtifactStore(self.root / "cad-publication-store")
            publication_id = "20261129_040005__build__cad__store-publication"
            self.request.write_text(json.dumps({"run_id": publication_id,
                "arguments": dict(self._cad_sources(publication=True), Approved=True)}), encoding="utf-8")
            publication = mr_study_store.run_mr_study(self.context, artifact_store=publication_store,
                study="resolved_cad_export", request_path=self.request)
            publication_request = json.loads((Path(publication["run_directory"]) / "inputs/execution_request.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(publication_request["capacity"]["committed_new_bytes"], 16777416)
            self.assertEqual(publication_request["package"]["mode"], "validated_engineering_cad_publication")

            failed_store = ArtifactStore(self.root / "cad-failed-store")
            failed_id = "20261129_040006__build__cad__store-export-failed"
            self.request.write_text(json.dumps({"run_id": failed_id, "arguments": arguments}), encoding="utf-8")
            with self.assertRaisesRegex(Exception, "Observed process failed") as caught:
                mr_study_store.run_mr_study(self.context, artifact_store=failed_store,
                    study="resolved_cad_export", request_path=self.request)
            store_id = next(note.rsplit(": ", 1)[1] for note in caught.exception.__notes__
                            if note.startswith("MR Store run_id: "))
            self.assertEqual(failed_store.run_status(store_id)["execution_status"], "failed")
            with failed_store._db() as database:
                asset_id = database.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                    (failed_id,)).fetchone()[0]
            before = len(stages)
            self.assertFalse(mr_study_store.recover_mr_study_stage(artifact_store=failed_store,
                native_stage_asset_id=asset_id, context=self.context)["recovered"])
            self.assertEqual(len(stages), before)
        self.assertEqual(stages, ["cad_export", "cad_delivery_publication", "cad_export"])

    def test_cad_failed_reuse_source_remains_admissible(self) -> None:
        from contextlib import ExitStack
        arguments = self._cad_sources()
        reuse = self.root / "20261129_040007__build__cad__failed-reuse"
        reuse.mkdir()
        summary = reuse / "summary.json"
        summary.write_text('{"status":"failed"}\n', encoding="utf-8")
        self._seal_run(reuse, "resolved_engineering_cad_export", [summary], status="failed")
        arguments["ReuseCadRunPath"] = str(reuse)
        with ExitStack() as guards:
            records = mr_study_store._guard_cad_sources(guards, arguments)
        self.assertTrue(any(Path(record["path"]).name == "run_manifest.json" for record in records))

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
