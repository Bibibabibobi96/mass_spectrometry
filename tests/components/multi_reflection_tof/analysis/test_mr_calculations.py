"""Independent MR requests, unchanged action evidence and shared Store recovery."""

from __future__ import annotations

from contextlib import ExitStack
from dataclasses import replace
from hashlib import sha256
import importlib.util
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from msplatform.applications import _mr_action, mr_analysis
from msplatform.compute.api import calculate
from msplatform.inputs.mr_operations import (
    MirrorFamilyRequest,
    ExactKOperatingPointRequest,
    StripeOperatingSeedRequest,
    FixedGridVoltageCorrectionRequest,
    TimestepConvergenceRequest,
    BunchPulseScheduleRequest,
)
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import recover_store_stage
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore

PWSH = shutil.which("pwsh")
RUN_ID = "20261128_120000__analysis__python__mirror-l0-l1-family"


class MrRequestAdmissionTests(unittest.TestCase):
    def test_sampled_screening_uses_the_held_current_model_and_exact_k_as_a_seed_only(self):
        model_path = mr_analysis._contract(None)
        response_path = Path('/sealed/regional-response/run_manifest.json')
        exact_path = Path('/sealed/exact-k/run_manifest.json')
        exact_record = {'path': str(exact_path)}
        source_records = {'exact_k_manifest': exact_record, 'physical_model': {'path': str(model_path)},
                          'sampling_plan': {'path': '/sealed/sampling.json'}}
        sampling_plan = {'x_grid': {'step_mm': .5}, 'z_grid': {'step_mm': .5}}
        held_potential, held_axis = object(), object()
        held_slice = SimpleNamespace(probe_y_mm=280.)
        exact_point = SimpleNamespace(
            axial_energy_per_charge_v=4034.552,
            design=SimpleNamespace(electrode_voltages_v=(0., -730., 630., 920., 4640.)),
        )
        exact_input = file_record(model_path, 'required_evidence')
        exact_output = {'path': 'summary.json'}
        manifest = {'inputs': {'physical_model': exact_input}, 'outputs': [exact_output]}
        family_report, screen_report = {'family': 'seeded'}, {'qualification': 'diagnostic'}
        store = object()
        with (ExitStack() as held,
              patch('msplatform.applications.mr_condition_sources.hold_sampled_mirror_response_pair',
                    return_value=(source_records, [], held_potential, held_axis, held_slice)) as open_responses,
              patch('msplatform.applications.mr_condition_sources.registered_native_manifest_record',
                    return_value=exact_record),
              patch('msplatform.applications.mr_condition_sources.same_stage_record', return_value=True) as same_seal,
              patch('msplatform.applications.mr_condition_sources.enter_native_stage',
                    return_value=(exact_record, manifest, {}, {'schema_version': 3}, lambda *a, **k: None)) as open_exact,
              patch('msplatform.applications.mr_exact_k.load_managed_exact_k_operating_point',
                    return_value=exact_point),
              patch.object(mr_analysis, 'read_stage_json', return_value=sampling_plan),
              patch('msplatform.components.multi_reflection_tof.mirror_sampled_axis.solve_sampled_l0_family',
                    return_value=family_report) as solve_family,
              patch('msplatform.components.multi_reflection_tof.mirror_sampled_l1.refine_sampled_gamma_family',
                    return_value=screen_report) as screen):
            result = mr_analysis.screen_sampled_mirror_voltages(held, store, response_manifest=response_path)
            self.assertEqual(result, (family_report, screen_report))
            open_responses.assert_called_once_with(held, store, response_path)
            open_exact.assert_called_once_with(held, store, exact_record,
                mode='analytic_mirror_exact_k_operating_point', ready=True)
            family_args = solve_family.call_args.args
            self.assertIs(family_args[0], held_axis)
            self.assertEqual(family_args[1][1], 4034.552)
            self.assertEqual(family_args[3], exact_point.design.electrode_voltages_v[1:])
            self.assertGreater(family_args[4]['mirror_E'][0], max(family_args[1]))
            self.assertEqual(solve_family.call_args.kwargs['workers'], 4)
            self.assertLess(family_args[5], 1.e-6)
            measured = screen.call_args.kwargs
            self.assertEqual(measured['workers'], 4)
            self.assertIs(measured['sampled_potential_axis'], held_potential)
            self.assertIs(measured['response_basis'], held_slice)
            self.assertIs(measured['family'], family_report)
            self.assertEqual(measured['trace_controls']['particle_mass_th'], 524.)
            self.assertEqual(measured['trace_controls']['maximum_step_us'], 0.004)
            sampling_plan['z_grid']['step_mm'] = 1.
            with self.assertRaisesRegex(ValueError, 'spacing differs'):
                mr_analysis.screen_sampled_mirror_voltages(held, store, response_manifest=response_path)
            solve_family.assert_called_once()
            screen.assert_called_once()
            same_seal.return_value = False
            with self.assertRaisesRegex(ValueError, 'different exact-K seal'):
                mr_analysis.screen_sampled_mirror_voltages(held, store, response_manifest=response_path)
            solve_family.assert_called_once()
            screen.assert_called_once()

    def test_public_sampled_mirror_request_dispatches_without_a_solver_option(self):
        from msplatform.inputs.mr_operations import SampledMirrorVoltageScreenRequest

        request = SampledMirrorVoltageScreenRequest(Path("sealed-response/run_manifest.json"))
        self.assertEqual(request.workers, 4)
        for invalid in (0, -1, True, 1.5):
            with self.assertRaisesRegex(ValueError, 'positive integer'):
                SampledMirrorVoltageScreenRequest(request.response_manifest, workers=invalid)
        store, context = object(), object()
        with patch.object(mr_analysis, "sampled_mirror_voltage_screen", return_value={"status": "success"}) as action:
            result = calculate(request, context=context, artifact_store=store, run_id="screen")
        self.assertEqual(result, {"status": "success"})
        action.assert_called_once_with(request, context=context, artifact_store=store, run_id="screen")

    def test_managed_sampled_mirror_worker_publishes_actual_parquet_and_rejects_another_source(self):
        from msplatform.results.mr_mirror_family import read_sampled_gamma_endpoints, read_sampled_voltage_family

        member = dict(e_slice_index=0, e_voltage_v=52., mirror_voltages_v=[0., 1., 2., 3., 52.],
            normalized_period_slopes_per_v=[1.e-9, 2.e-9, 3.e-9], reduced_periods_mm_per_sqrt_v=[2., 2., 2.],
            turning_points_mm=[[-1., 1.]] * 3, optimizer_success=True, optimizer_message='ok', function_evaluations=7,
            l0_feasible=True, continuation_branch='inserted_seed_slice', continuation_order=0, seed_e_voltage_v=52.,
            predictor_condition_number=None, predictor_status='not_applicable_seed_slice')
        family = dict(member_count=1, actual_e_slice_count=1, feasible_member_count=1,
                      members=[member], e_voltage_slices_v=[52.])
        endpoint = dict(member, source_index=0, field_consistent_endpoint_status='gamma_preflight_failed',
                        gamma_preflight_error='no stable endpoint')
        screen_report = dict(field_consistent_endpoints=[endpoint], bracket_count=0)
        with tempfile.TemporaryDirectory() as directory:
            store_root = Path(directory)
            (store_root / '.msplatform-store').touch()
            run = store_root / 'assets/native_stage/demo/runs/mirror-screen'
            run.mkdir(parents=True)
            work = store_root / 'work' / ('a' * 32)
            work.mkdir(parents=True)
            summary_path = run / 'summary.json'
            checkpoint = dict(schema_version=1, status='checkpoint', role='run_package_initialization_summary',
                              reason='Run package initialized; action has not executed')
            summary_path.write_text(json.dumps(checkpoint), encoding='utf-8')
            initial_bytes = summary_path.read_bytes()
            selected = str(store_root / 'upstream/run_manifest.json')
            record = {'path': selected, 'sha256': 'a' * 64, 'bytes': 132}
            config = dict(run_id=run.name, project='multi_reflection_tof', mode='sampled_mirror_voltage_screen',
                          inputs={'sampled_mirror_response_manifest': record['path']})
            (run / 'run_config.json').write_text(json.dumps(config), encoding='utf-8')
            with (patch.dict(os.environ, {'MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN': 'fixture',
                        'MASS_SPECTROMETRY_ARTIFACT_ROOT': str(store_root),
                        'MASS_SPECTROMETRY_RUN_DIRECTORY': str(run)}),
                  patch('msplatform.execution.host_resource_python.ensure_heavy_entry'),
                  patch('msplatform.applications.mr_analysis.Path.cwd', return_value=work),
                  patch('msplatform.storage.ArtifactStore', return_value=object()),
                  patch('msplatform.applications.mr_condition_sources.registered_native_manifest_record',
                        side_effect=[dict(record, sha256='b' * 64), record]),
                  patch.object(mr_analysis, 'screen_sampled_mirror_voltages',
                               return_value=(family, screen_report)) as scientific_screen):
                with self.assertRaisesRegex(ValueError, 'exact admitted response'):
                    mr_analysis._sampled_mirror_screen_worker(selected, record['sha256'], record['bytes'])
                self.assertFalse((run / 'results').exists())
                with patch('msplatform.applications.mr_analysis.Path.cwd', return_value=run):
                    with self.assertRaisesRegex(ValueError, 'initialized owner checkpoint'):
                        mr_analysis._sampled_mirror_screen_worker(selected, record['sha256'], record['bytes'])
                summary_path.write_text(json.dumps(dict(checkpoint, status='success')), encoding='utf-8')
                with self.assertRaisesRegex(ValueError, 'initialized owner checkpoint'):
                    mr_analysis._sampled_mirror_screen_worker(selected, record['sha256'], record['bytes'])
                self.assertFalse((run / 'results').exists())
                summary_path.write_bytes(initial_bytes)
                self.assertEqual(mr_analysis._sampled_mirror_screen_worker(selected, record['sha256'], record['bytes']), 0)
                with self.assertRaisesRegex(ValueError, 'initialized owner checkpoint'):
                    mr_analysis._sampled_mirror_screen_worker(selected, record['sha256'], record['bytes'])
                scientific_screen.assert_called_once()
            self.assertEqual(summary_path.read_bytes(), initial_bytes)
            summary = json.loads((work / 'sampled_mirror_receipt.json').read_text(encoding='utf-8'))
            self.assertFalse(summary['qualification_passed'])
            self.assertEqual(summary['response_manifest'], record)
            restored = read_sampled_voltage_family(summary['voltage_family'], run / 'results/mirror_voltage_family.parquet')
            self.assertEqual(restored, family)
            self.assertEqual(read_sampled_gamma_endpoints(summary['transverse_screen'], restored,
                                                          run / 'results/mirror_gamma_endpoints.parquet'), [endpoint])

    def test_retired_entry_and_independent_recovery_have_no_module(self):
        self.assertIsNone(importlib.util.find_spec("msplatform.workflows"))
        for name in ("recover_mr_study_stage", "recover_mr_study_publication", "run_mr_study"):
            self.assertFalse(hasattr(mr_analysis, name))

    def test_unknown_execution_and_scientific_options_cannot_be_smuggled(self):
        with self.assertRaises(TypeError):
            MirrorFamilyRequest(arguments={"ArtifactRoot": "old"})
        with self.assertRaises(TypeError):
            StripeOperatingSeedRequest(study="dual_stripe_operating_seed")

    def test_missing_and_independent_source_constraints_fail_before_managed_action(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.json"
            cases = [
                MirrorFamilyRequest(missing),
                ExactKOperatingPointRequest(missing),
                StripeOperatingSeedRequest(),
                StripeOperatingSeedRequest(mirror_manifest=missing, exact_k_manifest=missing),
                FixedGridVoltageCorrectionRequest(missing, missing, source_correction_run=missing),
                TimestepConvergenceRequest((missing, missing, missing)),
                BunchPulseScheduleRequest(missing, missing, missing, missing, -1),
            ]
            with patch.object(mr_analysis, "submit_action", side_effect=AssertionError("no action")) as submit:
                for request in cases:
                    with (
                        self.subTest(request=type(request).__name__),
                        self.assertRaises((ValueError, FileNotFoundError)),
                    ):
                        calculate(request, context=object(), artifact_store=object())
                submit.assert_not_called()

    def test_target_composition_import_does_not_load_scientific_workflow(self):
        import subprocess
        code = """
import importlib.abc, sys
class NoWorkflow(importlib.abc.MetaPathFinder):
    def find_spec(self,fullname,path=None,target=None):
        if fullname=='msplatform.workflows' or fullname.startswith('msplatform.workflows.'):
            raise AssertionError('target composition imported workflow: '+fullname)
sys.meta_path.insert(0,NoWorkflow())
from msplatform.compute.mr_analysis import compose_target_operating_point
assert compose_target_operating_point.__module__=='msplatform.compute.mr_analysis'
assert 'numpy' not in sys.modules and 'scipy' not in sys.modules
print('MR_TARGET_COLD_IMPORT=PASS')
"""
        result = subprocess.run([sys.executable, '-B', '-c', code], cwd=Path(__file__).resolve().parents[4], capture_output=True,
            text=True, encoding='utf8', timeout=15, check=False)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('MR_TARGET_COLD_IMPORT=PASS', result.stdout)

    def test_target_composition_hands_exact_manifest_to_stripe_without_outer_owner(self):
        from msplatform.compute.mr_analysis import compose_target_operating_point
        from msplatform.io.manifest_records import file_record

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            mirror = root / "mirror.json"
            accelerator = root / "oa.json"
            contract = root / "contract.json"
            mirror.write_text("{}", encoding="utf-8")
            accelerator.write_text("{}", encoding="utf-8")
            contract.write_text(json.dumps({"nominal": {"target_drift_period_ratio": 24.5}}), encoding="utf-8")
            exact = root / "exact"
            stripe = root / "stripe"
            exact.mkdir()
            stripe.mkdir()
            for run in (exact, stripe):
                (run / "run_manifest.json").write_text("{}", encoding="utf-8")
            (exact / "summary.json").write_text(
                json.dumps(
                    {
                        "selected_operating_point": {
                            "calculated_td_over_t0": 24.5,
                            "energy_per_charge_v": 4000.0,
                            "mirror_voltages_v": [0, -1, -2, 3, 4],
                        }
                    }
                ),
                encoding="utf-8",
            )
            (stripe / "summary.json").write_text(
                json.dumps(
                    {
                        "qualification": "solver_neutral_nominal_initialization__P1_P2_and_finite_3d_pending",
                        "selected_seed": {"stripe_biases_v": [-26.0, 0.0]},
                        "next_gate": "native_flight",
                    }
                ),
                encoding="utf-8",
            )
            before = {path: path.read_bytes() for path in root.rglob("*") if path.is_file()}
            context = object()
            store = object()
            calls = []

            def calculate(request, **execution):
                calls.append((request, execution))
                self.assertIs(execution["context"], context)
                self.assertIs(execution["artifact_store"], store)
                run = exact if isinstance(request, ExactKOperatingPointRequest) else stripe
                return {"manifest": file_record(run / "run_manifest.json"), "store_run_id": run.name + "-store"}

            options = dict(
                mirror_manifest=mirror,
                accelerator_contract=accelerator,
                accelerator_geometry_profile_id="profile",
                contract=contract,
                chain_stamp="20261128_120000",
                context=context,
                artifact_store=store,
            )
            with patch("msplatform.compute.api.calculate", side_effect=calculate):
                result = compose_target_operating_point(**options)
            self.assertEqual(len(calls), 2)
            self.assertIsInstance(calls[0][0], ExactKOperatingPointRequest)
            self.assertIsInstance(calls[1][0], StripeOperatingSeedRequest)
            self.assertEqual(calls[1][0].exact_k_manifest, exact / "run_manifest.json")
            self.assertEqual(calls[0][1]["run_id"], "20261128_120000__analysis__python__mirror-exact-k-operating-point")
            self.assertEqual(
                calls[1][1]["run_id"], "20261128_120000__analysis__python__dual-stripe-exact-k-operating-seed"
            )
            self.assertEqual(result["target_half_oscillation_count"], 49)
            self.assertEqual(result["stripe_biases_v"], [-26.0, 0.0])
            self.assertEqual({path: path.read_bytes() for path in root.rglob("*") if path.is_file()}, before)
            for error in (RuntimeError("STOP_FIRST_CALCULATION"), KeyboardInterrupt("CANCEL_FIRST_CALCULATION")):
                with (
                    patch("msplatform.compute.api.calculate", side_effect=error) as submit,
                    self.assertRaises(type(error)),
                ):
                    compose_target_operating_point(**options)
                self.assertEqual(submit.call_count, 1)


@unittest.skipUnless(os.name == "nt" and PWSH, "Windows PowerShell 7 required")
@patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""})
class MrCalculationStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="mr-calculation-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = ArtifactStore(self.root / "store")
        simion = self.root / "simion.exe"
        simion.write_bytes(b"inert identity; never launched")
        self.context = ExecutionContext(
            workspace=self.root / "workspace",
            python_executable=Path(sys.executable),
            powershell_executable=Path(PWSH),
            tools={"simion": simion},
            host_state_path=self.root / "private-host.sqlite3",
            policy_path=resource_path("host_resource_policy.json"),
            stage_policy_path=_mr_action.default_stage_policy(),
            execution_root=self.root / "aliases",
        )
        self.context.workspace.mkdir(parents=True)
        self.contract = self.root / "contract.json"
        self.contract.write_text("{}\n", encoding="utf-8")
        self.script = self.root / "inert_mr_action.ps1"
        self.script.write_text(
            r"""param([Parameter(Mandatory)][string]$PackagePath)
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
    """,
            encoding="utf-8",
        )
        self.calls = 0

    def invoke(self, *, arguments=None, interrupt_publication=False):
        arguments = arguments or {}
        script = self.script.read_text(encoding="utf-8")
        for name in ("Fail", "ProposalOnly", "Tamper"):
            if arguments.get(name):
                script = script.replace("$package['parameters']['" + name + "']", "$true")
        self.script.write_text(script, encoding="utf-8")
        real_run = RunSession.run_process

        def counted(session, operation_id, **kwargs):
            self.calls += 1
            self.assertEqual(operation_id, "mirror_family")
            self.assertEqual((kwargs["role"], kwargs["stage"]), ("GATE", "theory_compute"))
            return real_run(session, operation_id, **kwargs)

        real_submit = mr_analysis._submit

        def submit_inert_mirror(*args, script, **kwargs):
            self.assertEqual(script.name, 'mr_mirror_geometry_action.ps1')
            return real_submit(*args, script=self.script, **kwargs)

        with ExitStack() as stack:
            stack.enter_context(patch.object(mr_analysis, "_submit", new=submit_inert_mirror))
            stack.enter_context(patch.object(RunSession, "run_process", new=counted))
            if interrupt_publication:
                real_replace = os.replace

                def interrupted(source, destination):
                    if Path(source).is_relative_to(self.store.root / "work") and Path(destination).is_relative_to(
                        self.store.root / "runs"
                    ):
                        raise OSError("MR_PUBLICATION_SENTINEL")
                    return real_replace(source, destination)

                stack.enter_context(patch("msplatform.storage.store.os.replace", side_effect=interrupted))
            return calculate(
                MirrorFamilyRequest(self.contract), context=self.context, artifact_store=self.store, run_id=RUN_ID
            )

    def stage_asset(self, store=None, run_id=RUN_ID):
        with (store or self.store)._db() as database:
            return database.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (run_id,)).fetchone()[0]

    def recover_stage(self, asset_id, store=None, *, mode="analytic_mirror_family"):
        return recover_store_stage(
            self.context, artifact_store=store or self.store, stage_asset_id=asset_id,
            project="multi_reflection_tof", modes={mode}
        )["stage_recovered"]

    def recover_publication(self, store_id):
        return recover_store_stage(
            None, artifact_store=self.store, store_run_id=store_id, project="multi_reflection_tof",
            modes={"analytic_mirror_family"}
        )["run_recovered"]

    def test_success_has_split_logs_and_idempotent_recovery(self) -> None:
        result = self.invoke()
        self.assertEqual(result["status"], "success")
        self.assertEqual(self.calls, 1)
        run = Path(result["run_directory"])
        self.assertIn("independent scientific stdout", (run / "logs/operation_0001.stdout.log").read_text())
        self.assertIn("independent scientific stderr", (run / "logs/operation_0001.stderr.log").read_text())
        self.assertTrue(self.store.inspect_run(result["store_run_id"]).is_dir())
        asset_id = self.stage_asset()
        self.assertFalse(self.recover_publication(result["store_run_id"]))
        self.assertFalse(self.recover_stage(asset_id))
        self.assertEqual(self.calls, 1)

    def test_failure_preserves_failed_stage_without_scientific_replay(self) -> None:
        with self.assertRaisesRegex(Exception, "Observed process failed") as caught:
            self.invoke(arguments={"ContractPath": str(self.contract), "Fail": True})
        self.assertEqual(self.calls, 1)
        store_id = next(
            note.rsplit(": ", 1)[1] for note in caught.exception.__notes__ if note.startswith("Store run_id: ")
        )
        with self.store._db() as database:
            asset_id = database.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (RUN_ID,)).fetchone()[0]
        self.assertEqual(self.store.run_status(store_id)["execution_status"], "failed")
        with self.store._db() as database:
            self.assertEqual(
                database.execute("SELECT state FROM assets WHERE id=?", (asset_id,)).fetchone()[0], "failed"
            )
        self.assertFalse(self.recover_stage(asset_id))
        self.assertEqual(self.calls, 1)

    def test_proposal_only_scientific_status_is_not_an_execution_failure(self) -> None:
        result = self.invoke(arguments={"ContractPath": str(self.contract), "ProposalOnly": True})
        self.assertEqual(result["status"], "success")
        summary = json.loads((Path(result["run_directory"]) / "summary.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(summary["status"], "success")
        completion = json.loads(
            (Path(result["run_directory"]) / "results/execution_completion.json").read_text(encoding="utf-8-sig")
        )
        self.assertEqual(
            completion["summary"]["scientific_status"], "no_local_gamma_bracket__additional_fixed_grid_secant_required"
        )

    def test_interrupted_publication_recovers_once_without_action_replay(self) -> None:
        with self.assertRaisesRegex(OSError, "MR_PUBLICATION_SENTINEL") as caught:
            self.invoke(interrupt_publication=True)
        store_id = next(
            note.rsplit(": ", 1)[1] for note in caught.exception.__notes__ if note.startswith("Store run_id: ")
        )
        self.assertEqual(self.store.run_status(store_id)["publication_status"], "publishing")
        self.assertTrue(self.recover_publication(store_id))
        self.assertFalse(self.recover_publication(store_id))
        self.assertEqual(self.calls, 1)

    def test_source_write_exclusion_is_active_during_action(self) -> None:
        with self.assertRaisesRegex(Exception, "Observed process failed"):
            self.invoke(arguments={"ContractPath": str(self.contract), "Tamper": True})
        self.assertEqual(self.contract.read_text(), "{}\n")
        self.assertEqual(self.calls, 1)

    def _seal_run(
        self,
        run: Path,
        mode: str,
        outputs: list[Path],
        *,
        inputs: dict[str, str] | None = None,
        parameters: dict | None = None,
        status: str = "success",
    ) -> Path:
        from msplatform.adapters.simion.native_completion import retention_api
        from msplatform.execution.manifest_publication import publish_run_manifest

        run.mkdir(parents=True, exist_ok=True)
        config = dict(
            schema_version=2,
            run_id=run.name,
            project="multi_reflection_tof",
            mode=mode,
            project_root=str(run),
            inputs=inputs or {},
            parameters=parameters or {},
            paths={"artifact_root": str(self.root)},
            artifact_retention={"policy_version": 1, "class": "compact"},
        )
        (run / "run_config.json").write_text(json.dumps(config), encoding="utf-8")
        manifest = run / "run_manifest.json"
        if manifest.exists():
            manifest.unlink()
        publish_run_manifest(
            run / "run_config.json", status, software=["Python 3.11"], output_paths=outputs, retention_api=retention_api
        )
        return manifest

    def _pulse_request(self, *, invalid: bool = False) -> dict:
        from msplatform.applications.mr_bunch_source import materialize_bunch_source
        from msplatform.results.mr_bunch_source import source_cohort_identity
        from tests.components.multi_reflection_tof.analysis.test_bunch_source_and_schedule import _states, _focus_pair

        suffix = "-invalid" if invalid else ""
        source_run = self.root / ("20261129_010000__analysis__python__bunch-source" + suffix)
        (source_run / "results").mkdir(parents=True)
        table = source_run / "results/bunch_source_states.parquet"
        fly2 = source_run / "results/bunch_source.fly2"
        receipt = source_run / "results/bunch_source_receipt.json"
        summary = source_run / "summary.json"
        summary.write_text('{"status":"success"}\n', encoding="utf-8")
        materialize_bunch_source(controlled_focus_pair=_focus_pair(),
            states=_states(100),
            mother_particle_count=100,
            source_profile_id="full_mrtof_ideal_bunch_v1",
            frame_id="mrtof_workbench_v2",
            state_table_path=table,
            fly2_path=fly2,
            receipt_path=receipt,
        )
        source = json.loads(receipt.read_text(encoding="utf-8"))
        source_manifest = self._seal_run(
            source_run, "deterministic_bunch_source_materialization", [summary, table, fly2, receipt]
        )
        pilot_run = self.root / ("20261129_010001__sim__simion__static-pilot" + suffix)
        (pilot_run / "results").mkdir(parents=True)
        (pilot_run / "logs").mkdir()
        trial = {
            "source_particle_count": 100,
            "source_cohort": source_cohort_identity(source),
            "fly2_sha256": source["fly2"]["sha256"],
            "selected_axial_energy_per_charge_v": 4000.0,
            "mirror_voltages_v": [0.0, 100.0, 200.0, 300.0, 4500.0],
            "stripe_biases_v": [-25.0, 51.0],
            "prism_voltages_v": [177.0, -179.0],
            "accelerator_endpoint_voltages_v": [4000.0, 1000.0, 0.0],
            "accelerator_ring_voltages_v": [3500.0, 3000.0, 2500.0, 2000.0, 1500.0],
            "trajectory_profile": {"profile_id": "pilot", "maximum_step_us": 0.002},
            "inputs": {"reviewed_contract_sha256": "a" * 64},
            "flight_scope": "complete_three_dimensional_static_return",
            "target_drift_period_ratio": 25.5,
            "target_half_oscillation_count": 51,
            "accelerator_pulse": {
                "mode": "fixed_global_time" if invalid else "static",
                "qualification": "static_accelerator",
                "fixed_global_time_applied": invalid,
            },
        }
        trial_path = pilot_run / "results/two_prism_trial_materialization.json"
        trial_path.write_text(json.dumps(trial), encoding="utf-8")
        log = pilot_run / "logs/native_two_prism_flight.log"
        log.write_text(
            "".join(
                "MRTOF_EVENT accelerator_safe_exit "
                f"ion={particle_id} t_us={1.8 + particle_id * 1e-5:.12g} "
                "from_instance=3 to_instance=1 x_mm=0 y_mm=-55 z_mm=-6 "
                "vx_mm_us=0 vy_mm_us=1 vz_mm_us=-10\n"
                for particle_id in range(1, 101)
            ),
            encoding="utf-8",
        )
        pilot_summary = pilot_run / "summary.json"
        pilot_summary.write_text('{"status":"success"}\n', encoding="utf-8")
        pilot_manifest = self._seal_run(pilot_run, "finite_3d_bunch_static_pilot", [pilot_summary, trial_path, log])
        return {
            "BunchSourceRunManifest": str(source_manifest),
            "StaticPilotRunManifest": str(pilot_manifest),
            "PilotTrialReceiptPath": str(trial_path),
            "PilotLogPath": str(log),
            "GuardUs": 0.002,
        }

    @staticmethod
    def pulse_request(arguments):
        return BunchPulseScheduleRequest(
            *(
                Path(arguments[name])
                for name in (
                    "BunchSourceRunManifest",
                    "StaticPilotRunManifest",
                    "PilotTrialReceiptPath",
                    "PilotLogPath",
                )
            ),
            guard_us=arguments["GuardUs"],
        )

    def assert_analysis_only_receipt(self, run: Path, operation: str) -> dict:
        completion = json.loads((run / "results/execution_completion.json").read_text(encoding="utf-8-sig"))
        self.assertEqual([row["operation_id"] for row in completion["writer_completion"]["operations"]], [operation])
        config = json.loads((run / "run_config.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(config["parameters"]["solver_execution"], "none")
        return config

    def test_real_pulse_schedule_success_and_static_input_failure(self):
        request = self.pulse_request(self._pulse_request())
        run_id = "20261129_010002__analysis__python__mrtof-bunch-pulse-schedule"
        originals = {p:p.read_bytes() for manifest in (request.bunch_source_manifest,request.static_pilot_manifest)
                     for p in manifest.parent.rglob('*') if p.is_file()}
        for off_time, expected, authority in (
            (None, 1.803, "cohort_last_safe_exit_plus_guard"),
            (1.81, 1.81, "caller_common_envelope_verified_against_this_cohort"),
        ):
            with self.subTest(pulse_off_time_us=off_time):
                store = self.store if off_time is None else ArtifactStore(self.root / "explicit-time-store")
                result = calculate(replace(request, pulse_off_time_us=off_time), context=self.context,
                                   artifact_store=store, run_id=run_id if off_time is None else run_id + "-explicit")
                run = Path(result["run_directory"])
                schedule = json.loads((run / "results/bunch_global_pulse_schedule.json").read_text(encoding="utf-8-sig"))
                self.assertEqual(schedule["safe_exit_definition"]["event_count"], 100)
                self.assertAlmostEqual(schedule["pulse_off_time_us"], expected)
                self.assertEqual(schedule["pulse_off_authority"], authority)
                self.assertEqual(schedule["guard"]["value_us"], request.guard_us)
                self.assert_analysis_only_receipt(run, "freeze_bunch_pulse_schedule")
                inputs = json.loads((run / "run_manifest.json").read_text(encoding="utf-8-sig"))["inputs"]
                for key, original in (
                    ("bunch_source_run_manifest", request.bunch_source_manifest),
                    ("bunch_source_receipt", request.bunch_source_manifest.parent / "results/bunch_source_receipt.json"),
                    ("static_pilot_run_manifest", request.static_pilot_manifest),
                    ("static_pilot_trial_receipt", request.pilot_trial_receipt),
                    ("static_pilot_log", request.pilot_log),
                ):
                    self.assertEqual(inputs[key]["sha256"], sha256(original.read_bytes()).hexdigest().upper())
                self.assertEqual(originals, {p: p.read_bytes() for p in originals})
                repo = Path(__file__).resolve().parents[4]
                for relative in ('applications/mr_bunch_source.py','components/multi_reflection_tof/bunch_source.py',
                                 'components/multi_reflection_tof/bunch_timing.py','results/mr_bunch_source.py',
                                 'adapters/simion/particle_source_wire.py','contracts/source_phase_space.py'):
                    self.assertEqual((run/'inputs/source'/relative).read_bytes(),
                                     (repo/'src/msplatform'/relative).read_bytes())
        failing_store = ArtifactStore(self.root / "failed-store")
        with self.assertRaisesRegex(Exception, "Observed process failed") as caught:
            calculate(
                self.pulse_request(self._pulse_request(invalid=True)),
                context=self.context,
                artifact_store=failing_store,
                run_id=run_id,
            )
        store_id = next(
            note.rsplit(": ", 1)[1] for note in caught.exception.__notes__ if note.startswith("Store run_id: ")
        )
        self.assertEqual(failing_store.run_status(store_id)["execution_status"], "failed")
        self.assertFalse(self.recover_stage(self.stage_asset(failing_store, run_id), failing_store,
                                            mode="bunch_global_pulse_schedule_freeze"))

    def test_schedule_package_parser_rejects_raw_writer_and_keeps_source_interval(self):
        from contextlib import redirect_stdout, redirect_stderr
        from io import StringIO
        from unittest.mock import patch
        from msplatform.applications import mr_bunch_source as source
        with redirect_stderr(StringIO()),self.assertRaises(SystemExit) as refused:
            source.main(['freeze-schedule','--output','not-managed.json'])
        self.assertEqual(refused.exception.code,2)
        with patch.object(source,'materialize_batch_fly2',return_value={'status':'ok'}) as materialize,redirect_stdout(StringIO()):
            self.assertEqual(source.main(['materialize','--receipt','receipt.json','--particle-id-min','7',
                '--particle-id-max','8','--output','source.fly2']),0)
        materialize.assert_called_once_with(receipt_path=Path('receipt.json'),particle_id_min=7,
            particle_id_max=8,output_path=Path('source.fly2'))
        with patch.object(source,'run_worker_package') as worker,redirect_stderr(StringIO()),self.assertRaises(SystemExit):
            source.main(['--package','private.json','materialize','--receipt','receipt.json',
                '--particle-id-min','7','--particle-id-max','8','--output','source.fly2'])
        worker.assert_not_called()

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
            outputs = [
                run / "summary.json",
                run / "results/two_prism_trial_materialization.json",
                run / "results/two_prism_trial_observation.json",
                run / "logs/native_two_prism_flight.log",
            ]
            manifests.append(
                self._seal_run(
                    run,
                    "finite_3d_two_prism_voltage_trial",
                    outputs,
                    inputs=inputs,
                    parameters={"flight_scope": "complete_three_dimensional_static_return"},
                )
            )
        run_id = "20261129_020003__analysis__python__mrtof-single-center-timestep-convergence"
        original = {p: p.read_bytes() for manifest in manifests for p in manifest.parent.rglob('*') if p.is_file()}
        result = calculate(
            TimestepConvergenceRequest(tuple(manifests)), context=self.context, artifact_store=self.store, run_id=run_id
        )
        analysis = json.loads(
            (Path(result["run_directory"]) / "results/single_center_timestep_convergence.json").read_text(
                encoding="utf-8-sig"
            )
        )
        self.assertEqual([level["maximum_step_us"] for level in analysis["levels"]], [0.002, 0.0002, 0.00002])
        self.assertIsNone(analysis["acceptance_threshold"])
        self.assertEqual(analysis['status'], 'recorded_diagnostic')
        self.assertEqual(original, {p: p.read_bytes() for p in original})
        run = Path(result["run_directory"])
        config = self.assert_analysis_only_receipt(run, "single_center_timestep_convergence")
        frozen_names = [Path(path).name for path in config["inputs"]["source_run_manifests"]]
        self.assertEqual([(run / "inputs" / name).read_bytes() for name in frozen_names],
                         [manifest.read_bytes() for manifest in manifests])
        frozen = Path(result['run_directory'])/'inputs/source/applications/mr_timestep_convergence.py'
        from msplatform.applications import mr_timestep_convergence as worker
        self.assertEqual(frozen.read_bytes(), Path(worker.__file__).read_bytes())


    def test_mirror_and_all_stripe_source_modes_use_fixed_policies_and_preserve_sources(self):
        source = self.root / "20261129_050000__analysis__python__source"
        source.mkdir()
        summary = source / "summary.json"
        summary.write_text('{"status":"success"}', encoding="utf-8")
        manifest = self._seal_run(source, "analytic_mirror_family", [summary])
        oa = self.root / "oa.json"
        oa.write_text("{}", encoding="utf-8")
        captured = []

        def submitted(**values):
            captured.append(values)
            return {"status": "CONTROLLED_ADMISSION_ONLY"}

        requests = [
            (MirrorFamilyRequest(self.contract), "analytic_mirror_family"),
            (ExactKOperatingPointRequest(manifest, self.contract), "analytic_mirror_exact_k_operating_point"),
        ]
        for field, mode in (
            ("mirror_manifest", "dual_stripe_paper_theory_instance_seed"),
            ("exact_k_manifest", "dual_stripe_exact_k_downstream_seed"),
            ("fixed_grid_manifest", "dual_stripe_fixed_grid_native_downstream_seed"),
            ("existing_seed_manifest", "fixed_stripe_parameter_authority"),
        ):
            requests.append(
                (
                    StripeOperatingSeedRequest(
                        **{field: manifest},
                        contract=self.contract,
                        accelerator_contract=oa,
                        accelerator_geometry_profile_id="profile",
                    ),
                    mode,
                )
            )
        before = {path: path.read_bytes() for path in (manifest, summary, self.contract, oa)}
        with patch.object(mr_analysis, "submit_action", side_effect=submitted):
            for request, mode in requests:
                calculate(request, context=self.context, artifact_store=self.store)
                self.assertEqual(captured[-1]["mode"], mode)
                self.assertTrue(captured[-1]["source_records"])
                self.assertTrue(captured[-1]['script'].is_file())
                self.assertEqual(captured[-1]['script'].parent.parts[-2:], ('applications', 'resources'))
        self.assertEqual({path: path.read_bytes() for path in before}, before)
        with self.store._db() as database:
            self.assertEqual(database.execute("SELECT count(*) FROM runs").fetchone()[0], 0)

class MrOperatingRequestCustodyTests(unittest.TestCase):
    def test_exact_request_and_policy_are_reused_and_changed_inputs_form_new_identity(self):
        from msplatform.applications.mr_operating_point import hold_operating_point_request
        from msplatform.inputs.mr_operations import MrOperatingPointRequest

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = ArtifactStore(root / 'store')
            assets = []
            for kind in ('assembly', 'conditions'):
                work = store.new_work()
                (work / 'input.json').write_text(json.dumps({'kind': kind}), encoding='utf-8')
                assets.append(store.put_asset('test_input', kind, work, retention='preserve'))
            policy = root / 'policy.json'
            policy_bytes = b'{"schema_version":1,"role":"execution_stage_policy","stages":{}}\n'
            policy.write_bytes(policy_bytes)
            context = SimpleNamespace(stage_policy_path=policy, environment=None)
            request = MrOperatingPointRequest(assembly_asset_id=assets[0], conditions_asset_id=assets[1],
                oa={'source_run_id': None, 'request': None}, mirror_field={'x': [1, 2]},
                mirror_fit={'tolerance': 0.01}, transport={'clock': 'original'},
                prism_fit={'maximum_trials': 20}, stripe_maximum_trials=3, detector_fit={'limit': 1.0})
            with hold_operating_point_request(store, request=request, context=context, source_revision='abc') as first:
                run_id, stamp, loaded, frozen_policy, overrides, revision = first
                self.assertEqual(loaded, request)
                self.assertEqual(frozen_policy.read_bytes(), policy_bytes)
                self.assertEqual((overrides, revision), ({}, 'abc'))
                self.assertRegex(stamp, r'^\d{8}_\d{6}$')
                with self.assertRaises((TimeoutError, OSError)):
                    with hold_operating_point_request(store, request=request, context=context, source_revision='abc'):
                        self.fail('same contract admitted concurrent writers')
                from concurrent.futures import ThreadPoolExecutor
                def compete():
                    with hold_operating_point_request(store, request=request, context=context, source_revision='abc'):
                        return 'unexpectedly admitted'
                with ThreadPoolExecutor(max_workers=1) as pool:
                    with self.assertRaises((TimeoutError, OSError)):
                        pool.submit(compete).result()
            with hold_operating_point_request(store, request=request, context=context, source_revision='abc') as again:
                self.assertEqual(again[:2], (run_id, stamp))
            with hold_operating_point_request(store, resume_run_id=run_id) as recovered:
                self.assertEqual((recovered[0], recovered[1], recovered[2]), (run_id, stamp, request))
            self.assertEqual(len(store.list_runs(scope='mrtof', operation='operating-request')), 1)
            altered = replace(request, prism_fit={'maximum_trials': 19})
            with hold_operating_point_request(store, request=altered, context=context, source_revision='abc') as changed:
                self.assertNotEqual(changed[0], run_id)
            policy.write_bytes(policy_bytes + b' ')
            with hold_operating_point_request(store, request=request, context=context, source_revision='abc') as changed:
                self.assertNotEqual(changed[0], run_id)
            external = root / 'explicit-input.json'
            external.write_text('{"input":1}', encoding='utf-8')
            path_request = replace(request, transport={'input': external})
            with hold_operating_point_request(store, request=path_request, context=context) as selected:
                path_run = selected[0]
                self.assertEqual(selected[2].transport['input'], str(external.resolve()))
            external.write_text('{"input":2}', encoding='utf-8')
            with self.assertRaises((ValueError, OSError)):
                with hold_operating_point_request(store, resume_run_id=path_run):
                    pass
            queued, _ = store.begin_run(scope='mrtof', operation='operating-request')
            with self.assertRaisesRegex(ValueError, 'stopped successful'):
                with hold_operating_point_request(store, resume_run_id=queued):
                    pass

    def test_legacy_anchor_binds_only_its_explicit_new_children_and_preserves_old_run(self):
        from contextlib import contextmanager
        from msplatform.applications import mr_operating_point as operating
        from msplatform.inputs.mr_operations import MrOperatingPointRequest

        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            store = ArtifactStore(root / 'store')
            assets = []
            for kind in ('assembly', 'conditions'):
                work = store.new_work()
                (work / 'input').write_text(kind, encoding='utf-8')
                assets.append(store.put_asset('test_input', kind, work, retention='preserve'))
            design = operating.Design(*assets)
            parent_id, parent_work = store.begin_run(scope='mrtof', operation='operating-point')
            with store.run_writer(parent_id):
                store.mark_running(parent_id)
                (parent_work / 'summary.json').write_text(json.dumps({
                    'role': 'mr_operating_point', 'schema_version': 1, 'step': 'drift_period',
                    'assembly_asset_id': assets[0], 'conditions_asset_id': assets[1], 'previous_run_id': None,
                }), encoding='utf-8')
                store.publish_run(parent_work, run_id=parent_id, required_assets=tuple(assets))
            anchor_id, anchor_work = store.begin_run(scope='mrtof', operation='operating-point')
            with store.run_writer(anchor_id):
                store.mark_running(anchor_id)
                (anchor_work / 'first_prism.json').write_text('{}', encoding='utf-8')
                operating.publish_workpoint(store, anchor_work, design, operating.Step.FIRST_PRISM,
                    operating.Workpoint(parent_id, design, operating.Step.DRIFT_PERIOD, None),
                    run_id=anchor_id, required_assets=())
            anchor = operating.Workpoint(anchor_id, design, operating.Step.FIRST_PRISM, parent_id)
            @contextmanager
            def hold(_store, run):
                if run == anchor_id:
                    yield anchor
                elif run == parent_id:
                    yield operating.Workpoint(run, design, operating.Step.DRIFT_PERIOD, None)
                else:
                    summary = json.loads((store.inspect_run(run) / 'summary.json').read_text(encoding='utf-8'))
                    yield operating.Workpoint(run, design, operating.Step(summary['step']), summary['previous_run_id'])

            policy = root / 'policy.json'
            policy.write_text('{"schema_version":1,"role":"execution_stage_policy","stages":{}}', encoding='utf-8')
            context = SimpleNamespace(stage_policy_path=policy, environment=None)
            request = MrOperatingPointRequest(resume=anchor_id,
                prism_fit={'maximum_trials': 20}, stripe_maximum_trials=3, detector_fit={'limit': 1})
            old_summary = (store.inspect_run(anchor_id) / 'summary.json').read_bytes()
            with patch.object(operating, 'hold_published_workpoint', side_effect=hold):
                with self.assertRaisesRegex(ValueError, 'changed consumed input: transport'):
                    with operating.hold_operating_point_request(store,
                            request=replace(request, transport={'clock': 'unverified'}), context=context):
                        pass
                with operating.hold_operating_point_request(store, request=request, context=context) as result:
                    contract = result[0]
                    child, work = store.begin_run(scope='mrtof', operation='operating-point')
                    with store.run_writer(child):
                        store.mark_running(child)
                        (work / 'second_prism.json').write_text('{}', encoding='utf-8')
                        operating.publish_workpoint(store, work, design, operating.Step.SECOND_PRISM, anchor,
                            run_id=child, required_assets=(), request_run_id=contract)
                with operating.hold_operating_point_request(store, resume_run_id=child) as resumed:
                    self.assertEqual((resumed[0], resumed[2]), (contract, request))
                with self.assertRaisesRegex(ValueError, 'changed consumed input: prism_fit'):
                    with operating.hold_operating_point_request(store,
                            request=replace(request, resume=child, prism_fit={'maximum_trials': 19}), context=context):
                        pass
                revised = replace(request, resume=child, detector_fit={'limit': 2})
                with operating.hold_operating_point_request(store, request=revised, context=context) as changed:
                    self.assertNotEqual(changed[0], contract)
                    grandchild, work = store.begin_run(scope='mrtof', operation='operating-point')
                    with store.run_writer(grandchild):
                        store.mark_running(grandchild)
                        (work / 'stripe_focus.json').write_text('{}', encoding='utf-8')
                        operating.publish_workpoint(store, work, design, operating.Step.STRIPE_FOCUS,
                            operating.Workpoint(child, design, operating.Step.SECOND_PRISM, anchor_id),
                            run_id=grandchild, required_assets=(), request_run_id=changed[0])
                with operating.hold_operating_point_request(store, resume_run_id=grandchild) as resumed:
                    self.assertEqual(resumed[2], revised)
                with operating.hold_operating_point_request(store, resume_run_id=anchor_id) as recovered:
                    self.assertEqual(recovered[0], contract)
                with operating.hold_operating_point_request(store, resume_run_id=contract) as recovered:
                    self.assertEqual(recovered[2], request)
                with operating.hold_operating_point_request(store,
                        request=replace(request, detector_fit={'limit': 3}), context=context):
                    pass
                with self.assertRaisesRegex(ValueError, 'no unique sealed authored request'):
                    with operating.hold_operating_point_request(store, resume_run_id=anchor_id):
                        pass
                with self.assertRaises(KeyError):
                    with operating.hold_operating_point_request(ArtifactStore(root / 'foreign'), resume_run_id=child):
                        pass
                child_summary = store.inspect_run(child) / 'summary.json'
                original = child_summary.read_bytes()
                child_summary.write_bytes(original + b' ')
                with self.assertRaisesRegex(ValueError, 'modified'):
                    with operating.hold_operating_point_request(store, resume_run_id=child):
                        pass
                child_summary.write_bytes(original)
            self.assertEqual((store.inspect_run(anchor_id) / 'summary.json').read_bytes(), old_summary)


if __name__ == "__main__":
    unittest.main()
