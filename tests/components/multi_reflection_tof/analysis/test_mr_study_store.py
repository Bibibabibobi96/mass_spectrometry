"""Real Store and PowerShell behavior for independent MR study ownership."""
from __future__ import annotations

import json
import os
import subprocess
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import recover_store_stage
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.storage import ArtifactStore
from msplatform.workflows import mr_study_store
from msplatform.applications import mr_analysis, _mr_action
from msplatform.inputs.mr_operations import MirrorFamilyRequest
from msplatform.compute.api import calculate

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
$failed=[bool]$package['parameters']['Fail']
$proposal=[bool]$package['parameters']['ProposalOnly']
$scientificStatus=if($failed){'failed'}elseif($proposal){'no_local_gamma_bracket__additional_fixed_grid_secant_required'}else{'success'}
$summary=@{schema_version=1;role='inert_mr_science';status=$scientificStatus}
[IO.File]::WriteAllText($package['summary'],($summary|ConvertTo-Json -Depth 10 -Compress))
if($package['parameters']['Tamper']){
 [IO.File]::WriteAllText($package['parameters']['ContractPath'],'tampered')
}
if($failed){exit 7}
""", encoding="utf-8")
        self.calls = 0

    def invoke(self, *, arguments=None, interrupt_publication=False):
        real_run = RunSession.run_process
        def counted(session, operation_id, **kwargs):
            self.calls += 1
            self.assertEqual(operation_id, "mirror_family")
            self.assertEqual((kwargs["role"], kwargs["stage"]), ("GATE", "theory_compute"))
            return real_run(session, operation_id, **kwargs)
        selected_arguments = arguments or {"ContractPath": str(self.contract)}
        def submit(**kwargs):
            kwargs['script'] = self.script
            kwargs['arguments'].update({key: value for key, value in selected_arguments.items() if key != 'ContractPath'})
            return _mr_action.submit_action(**kwargs)
        patches = [patch.object(mr_analysis, "submit_action", side_effect=submit),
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
            return calculate(MirrorFamilyRequest(Path(selected_arguments["ContractPath"])), context=self.context,
                artifact_store=self.store, run_id=RUN_ID)
        finally:
            for apply in reversed(started):
                apply.stop()

    def test_retired_cad_selection_refuses_before_reading_request(self):
        with self.assertRaisesRegex(ValueError, "Unsupported independent MR study"):
            mr_study_store.run_mr_study(self.context, artifact_store=self.store,
                study="resolved_cad_export", request_path=self.root / "missing.json")
        self.assertNotIn("resolved_cad_export", mr_study_store._MODES)

    def test_old_recovery_subcommands_are_rejected(self) -> None:
        for command in ("recover-stage", "recover-publication"):
            with self.subTest(command=command):
                result = subprocess.run([sys.executable, "-m", "msplatform.workflows.mr_study_store", command],
                    cwd=self.root, capture_output=True, text=True, timeout=30)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("invalid choice", result.stderr)
                self.assertNotIn("recover_mr_study", result.stderr)

    def test_success_has_split_logs_and_idempotent_recovery(self) -> None:
        from msplatform.execution import stage_sources
        for name in ('read_stage_json', 'guard_source_file', 'guard_terminal_source',
                     'guard_source_output_path', 'guard_source_output', 'declare_stage_payload'):
            self.assertIs(getattr(mr_study_store, name), getattr(stage_sources, name))
        result = self.invoke()
        self.assertEqual(result["status"], "success")
        self.assertEqual(self.calls, 1)
        run = Path(result["run_directory"])
        self.assertIn("independent scientific stdout", (run / "logs/operation_0001.stdout.log").read_text())
        self.assertIn("independent scientific stderr", (run / "logs/operation_0001.stderr.log").read_text())
        self.assertTrue(self.store.inspect_run(result["store_run_id"]).is_dir())
        asset_id = self.store.native_run_status(RUN_ID)["asset_id"]
        self.assertFalse(recover_store_stage(None, artifact_store=self.store, store_run_id=result["store_run_id"],
            project="multi_reflection_tof", modes={"analytic_mirror_family"})["run_recovered"])
        self.assertFalse(recover_store_stage(self.context, artifact_store=self.store, stage_asset_id=asset_id,
            project="multi_reflection_tof", modes={"analytic_mirror_family"})["stage_recovered"])
        command = [sys.executable, "-m", "msplatform.cli", "recover-store-stage",
            "--artifact-root", str(self.store.root), "--project", "multi_reflection_tof",
            "--mode", "analytic_mirror_family", "--store-run-id", result["store_run_id"]]
        recovered = subprocess.run(command, cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertEqual(recovered.returncode, 0, recovered.stdout + recovered.stderr)
        self.assertFalse(json.loads(recovered.stdout)["run_recovered"])
        command[command.index("analytic_mirror_family")] = "validated_engineering_cad_publication"
        mismatched = subprocess.run(command, cwd=self.root, capture_output=True, text=True, timeout=30)
        self.assertNotEqual(mismatched.returncode, 0)
        self.assertEqual(self.calls, 1)

    def test_failure_preserves_failed_stage_without_scientific_replay(self) -> None:
        with self.assertRaisesRegex(Exception, "Observed process failed") as caught:
            self.invoke(arguments={"ContractPath": str(self.contract), "Fail": True})
        self.assertEqual(self.calls, 1)
        store_id = next(note.rsplit(": ", 1)[1] for note in caught.exception.__notes__
                        if note.startswith("Store run_id: "))
        with self.store._db() as database:
            asset_id = database.execute(
                "SELECT asset_id FROM native_run_ids WHERE run_id=?", (RUN_ID,)).fetchone()[0]
        self.assertEqual(self.store.run_status(store_id)["execution_status"], "failed")
        with self.store._db() as database:
            self.assertEqual(database.execute("SELECT state FROM assets WHERE id=?", (asset_id,)).fetchone()[0], "failed")
        self.assertFalse(recover_store_stage(self.context, artifact_store=self.store, stage_asset_id=asset_id,
            project="multi_reflection_tof", modes={"analytic_mirror_family"})["stage_recovered"])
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
                        if note.startswith("Store run_id: "))
        self.assertEqual(self.store.run_status(store_id)["publication_status"], "publishing")
        self.assertTrue(recover_store_stage(None, artifact_store=self.store, store_run_id=store_id,
            project="multi_reflection_tof", modes={"analytic_mirror_family"})["run_recovered"])
        self.assertFalse(recover_store_stage(None, artifact_store=self.store, store_run_id=store_id,
            project="multi_reflection_tof", modes={"analytic_mirror_family"})["run_recovered"])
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
        with self.assertRaises(FileNotFoundError):
            calculate(MirrorFamilyRequest(self.root / 'missing-contract.json'), context=self.context,
                artifact_store=self.store, run_id=RUN_ID)
        cases = [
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
        from msplatform.adapters.simion.native_completion import retention_api
        from msplatform.execution.manifest_publication import publish_run_manifest
        run.mkdir(parents=True, exist_ok=True)
        config = dict(schema_version=2, run_id=run.name, project="multi_reflection_tof", mode=mode,
            project_root=str(run), inputs=inputs or {}, parameters=parameters or {},
            paths={"artifact_root": str(self.root)},
            artifact_retention={"policy_version": 1, "class": "compact"})
        (run / "run_config.json").write_text(json.dumps(config), encoding="utf-8")
        manifest = run / "run_manifest.json"
        if manifest.exists():
            manifest.unlink()
        publish_run_manifest(run / "run_config.json", status, software=["Python 3.11"],
            output_paths=outputs, retention_api=retention_api)
        return manifest

    def _pulse_request(self, *, invalid: bool = False) -> dict:
        from msplatform.backends.simion.mr_bunch_source import materialize_bunch_source
        from msplatform.results.mr_bunch_source import source_cohort_identity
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
        from msplatform.compute.api import calculate
        from msplatform.inputs.mr_operations import BunchPulseScheduleRequest
        def request(args):
            return BunchPulseScheduleRequest(Path(args['BunchSourceRunManifest']),
                Path(args['StaticPilotRunManifest']), Path(args['PilotTrialReceiptPath']),
                Path(args['PilotLogPath']), args['GuardUs'])
        arguments = self._pulse_request()
        run_id = "20261129_010002__analysis__python__mrtof-bunch-pulse-schedule"
        self.request.write_text(json.dumps({"run_id": run_id, "arguments": arguments}), encoding="utf-8")
        result = calculate(request(arguments), context=self.context, artifact_store=self.store, run_id=run_id)
        schedule = json.loads((Path(result["run_directory"]) /
            "results/bunch_global_pulse_schedule.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(schedule["safe_exit_definition"]["event_count"], 100)
        self.assertAlmostEqual(schedule["pulse_off_time_us"], 1.803)
        self.assertEqual(self.store.run_status(result["store_run_id"])["execution_status"], "succeeded")

        failing_store = ArtifactStore(self.root / "failed-store")
        invalid = self._pulse_request(invalid=True)
        self.request.write_text(json.dumps({"run_id": run_id, "arguments": invalid}), encoding="utf-8")
        with self.assertRaisesRegex(Exception, "Observed process failed") as caught:
            calculate(request(invalid), context=self.context, artifact_store=failing_store, run_id=run_id)
        store_id = next(note.rsplit(": ", 1)[1] for note in caught.exception.__notes__
                        if note.startswith("Store run_id: "))
        self.assertEqual(failing_store.run_status(store_id)["execution_status"], "failed")
        with failing_store._db() as database:
            asset_id = database.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                (run_id,)).fetchone()[0]
        self.assertFalse(recover_store_stage(self.context, artifact_store=failing_store, stage_asset_id=asset_id,
            project="multi_reflection_tof", modes={"bunch_global_pulse_schedule_freeze"})["stage_recovered"])

    def test_bunch_schedule_current_cli_and_retired_dispatch(self) -> None:
        from contextlib import redirect_stdout, redirect_stderr
        from io import StringIO
        from msplatform.cli import main
        arguments = self._pulse_request()
        manifests = [Path(arguments[name]) for name in ('BunchSourceRunManifest','StaticPilotRunManifest')]
        original = {p:p.read_bytes() for manifest in manifests for p in manifest.parent.rglob('*') if p.is_file()}
        request = self.root/'bunch-current.json'
        request.write_text(json.dumps(dict(bunch_source_manifest=arguments['BunchSourceRunManifest'],
            static_pilot_manifest=arguments['StaticPilotRunManifest'], pilot_trial_receipt=arguments['PilotTrialReceiptPath'],
            pilot_log=arguments['PilotLogPath'], guard_us=arguments['GuardUs'])))
        names = ('workspace','python_executable','powershell_executable','host_state_path','policy_path','execution_root','stage_policy_path')
        host = {name:str(getattr(self.context,name)) for name in names}
        host['tools'] = {name:str(path) for name,path in self.context.tools.items()}
        host_path = self.root/'bunch-host.json';host_path.write_text(json.dumps(host))
        args = ['mr-bunch-pulse-schedule','--request',str(request),'--artifact-root',str(self.store.root),
            '--host-context',str(host_path),'--run-id','20261204_120001__analysis__python__bunch-cli']
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(args),0)
        public = json.loads(output.getvalue())
        report = json.loads((Path(public['run_directory'])/'results/bunch_global_pulse_schedule.json').read_text())
        self.assertEqual(report['safe_exit_definition']['event_count'],100)
        self.assertAlmostEqual(report['pulse_off_time_us'],1.803)
        for relative in ('applications/mr_bunch_source.py','components/multi_reflection_tof/bunch_source.py',
                         'components/multi_reflection_tof/bunch_timing.py','results/mr_bunch_source.py',
                         'adapters/simion/particle_source_wire.py','contracts/source_phase_space.py'):
            self.assertEqual((Path(public['run_directory'])/'inputs/source'/relative).read_bytes(),
                (Path(__file__).resolve().parents[4]/'src/msplatform'/relative).read_bytes())
        self.assertEqual(original,{p:p.read_bytes() for p in original})
        with self.assertRaisesRegex(ValueError,'Unsupported independent MR study'):
            mr_study_store.run_mr_study(self.context,artifact_store=self.store,
                study='freeze_bunch_pulse_schedule',request_path=self.request)
        bad = Path(arguments['PilotLogPath']);bad.write_bytes(b'changed original log')
        with redirect_stderr(StringIO()),self.assertRaises((SystemExit,ValueError)):
            main(args)
        with self.store._db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM runs').fetchone()[0],1)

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
        from msplatform.inputs.mr_operations import TimestepConvergenceRequest
        original = {p: p.read_bytes() for manifest in manifests for p in manifest.parent.rglob('*') if p.is_file()}
        result = calculate(TimestepConvergenceRequest(tuple(manifests)), context=self.context,
            artifact_store=self.store, run_id=run_id)
        analysis = json.loads((Path(result["run_directory"]) /
            "results/single_center_timestep_convergence.json").read_text(encoding="utf-8-sig"))
        self.assertEqual([level["maximum_step_us"] for level in analysis["levels"]],
            [0.002, 0.0002, 0.00002])
        self.assertIsNone(analysis["acceptance_threshold"])
        self.assertEqual(original, {p: p.read_bytes() for p in original})
        self.assertEqual((Path(result['run_directory'])/'inputs/source/applications/mr_timestep_convergence.py').read_bytes(),
                         Path(__file__).resolve().parents[4].joinpath('src/msplatform/applications/mr_timestep_convergence.py').read_bytes())
        from contextlib import redirect_stdout, redirect_stderr
        from io import StringIO
        from msplatform.cli import main
        request = self.root/'timestep-current.json'
        request.write_text(json.dumps(dict(run_manifests=list(map(str, manifests)))))
        context = self.context
        names = ('workspace','python_executable','powershell_executable','host_state_path','policy_path','execution_root','stage_policy_path')
        host = {name: str(getattr(context,name)) for name in names}
        host['tools'] = {name:str(path) for name,path in context.tools.items()}
        host_path = self.root/'timestep-host.json';host_path.write_text(json.dumps(host))
        cli_store = ArtifactStore(self.root/'timestep-cli-store')
        args = ['mr-timestep-convergence','--request',str(request),'--artifact-root',str(cli_store.root),
                '--host-context',str(host_path),'--run-id','20261204_120000__analysis__python__timestep-cli']
        with redirect_stdout(StringIO()) as output:
            self.assertEqual(main(args),0)
        public = json.loads(output.getvalue())
        public_analysis = json.loads((Path(public['run_directory'])/'results/single_center_timestep_convergence.json').read_text())
        self.assertEqual(analysis, public_analysis)
        self.assertEqual(original, {p: p.read_bytes() for p in original})
        request.write_text(json.dumps(dict(run_manifests=[str(manifests[0])]*3)))
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as refused:
            main(args)
        self.assertEqual(refused.exception.code,2)
        with cli_store._db() as db:
            self.assertEqual(db.execute('SELECT count(*) FROM runs').fetchone()[0],1)

    def test_retired_ip_relaunch_is_rejected_before_store_registration(self) -> None:
        self.contract.write_text(json.dumps({"role": "ip_prism_distance_experiment",
            "committed_new_bytes": 1048576}), encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "Unsupported independent MR study"):
            mr_study_store.run_mr_study(self.context, artifact_store=self.store,
                study="ip_prism_distance_study", request_path=self.request)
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
