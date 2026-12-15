"""Real Store/process coverage for RF PowerShell scientific-worker transport."""
from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.storage import ArtifactStore
from msplatform.applications import rf_transport as transport
from msplatform.applications import rf_transport_analysis as recorded
from msplatform.execution.context import load_environment
from msplatform.execution.owner import recover_store_stage


def publish_empty_recovery_fixture(context, store, run_id, mode):
    """Seal a zero-worker stage through the ordinary owner."""
    from msplatform.execution.owner import run_managed_stage
    from msplatform.io.manifest_records import file_record

    def action(session):
        data = session.declare_file(session.result_dir / "data", "required_evidence")
        data.write_bytes(b"sealed")
        return dict(status="success", summary={}, output_paths=[data],
                    required_output_paths=[data], retention_preserve_paths=[], manifest_extra_fields={})

    budget = store.root / "fixture_budget.json"
    budget.write_text('{"bytes":1048576}', encoding="utf-8")
    result = run_managed_stage(context, artifact_store=store,
        descriptor=dict(project="rf_multipole_ion_optics", mode=mode, software=["Python fixture"]),
        run_id=run_id, payload={}, committed_new_bytes=1024**2,
        commitment_inputs=[file_record(budget, "required_evidence")],
        retention=dict(policy_version=1, **{"class": "compact"}, reason=None),
        expected_operation_ids=(), operation_dependencies={}, action=action,
        action_record=file_record(Path(__file__), "required_evidence"))
    return store.native_run_status(run_id)["asset_id"], Path(result["run_directory"]) / "results/data"


class RfAnalysisRefusalBudgetTests(unittest.TestCase):
    def test_owner_reserves_failure_evidence_only_below_proven_lower_bound(self):
        from types import SimpleNamespace
        from msplatform.execution.capacity_policy import load_capacity_policy

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            policy = root / "capacity.json"
            policy.write_text(json.dumps(dict(load_capacity_policy(), light_evidence_budget_bytes=32768)), encoding="utf-8")
            context = SimpleNamespace(python_executable=Path(sys.executable), workspace=root, capacity_policy_path=policy)
            store = ArtifactStore(root / "store")
            for authorized in (9, 10, 11):
                with self.subTest(authorized=authorized), patch.object(recorded, "run_managed_stage",
                        return_value={"status": "failed"}) as dispatch:
                    with patch.object(recorded, "standalone_native_store") as owner:
                        owner.return_value.__enter__.return_value = {"parent_run_id": "test-evidence"}
                        recorded._analyse("run_finite_3d_transport.ps1", "rf_recorded_finite_analysis", "test",
                            {}, context=context, artifact_store=store,
                            run_id="20261207_210000__test__python__refusal-budget",
                            limits=dict(transient_run_directory_bytes=authorized, compact_final_retained_bytes=10),
                            retention={})
                    stage = dispatch.call_args.kwargs
                    self.assertEqual(stage["committed_new_bytes"], authorized)
                    self.assertEqual("refusal_closeout" in stage["payload"], authorized == 9)
                    if authorized == 9:
                        self.assertEqual(owner.call_args.kwargs["budget"], 32768)
                        self.assertEqual(stage["action"].keywords["refusal_budget"], (9, 10))
                    else:
                        owner.assert_not_called()
                        self.assertIsNone(stage["action"].keywords.get("refusal_budget"))

    def test_stopped_refusal_can_seal_but_unknown_writer_or_payload_cannot(self):
        from msplatform.applications import rf_transport as rf_worker
        from msplatform.execution import owner
        from msplatform.execution.capacity_policy import load_capacity_policy
        from msplatform.execution.context import ExecutionContext
        from msplatform.io.manifest_records import verify_record

        child = """import json
from pathlib import Path
import sys
scenario = sys.argv[1]
request = json.loads(Path(sys.argv[2]).read_text(encoding="utf-8"))
package = request["package"]
results = Path(package["result_dir"])
reason = "Analysis new-payload budget is insufficient"
receipt = dict(schema_version=1, role="rf_store_worker_completion", run_id=request["run_id"],
    status="failed", summary=dict(failure_stage="prepare", failure_reason=reason,
        admission_failure=dict(reason="new_payload_budget_insufficient", authorized_new_bytes=1, required_new_bytes=200)),
    output_paths=[], required_output_paths=[package["summary"]],
    exception=dict(type="RuntimeError", message=reason),
    writer_completion=dict(operations=[], resource_releases=[]), writers_stopped=scenario != "unknown")
if scenario == "payload":
    (Path(package["native_work"]) / "extra.bin").write_bytes(b"must not be discarded")
if scenario == "public_payload":
    (results / "extra.bin").write_bytes(b"must not be published")
if scenario == "false_success":
    receipt.update(status="success", exception=None)
(results / "store_worker_completion.json").write_text(json.dumps(receipt), encoding="utf-8")
sys.exit(0 if scenario == "false_success" else 19)
"""
        @contextmanager
        def verify_bytes(path, *, expected_bytes, expected_sha256):
            descriptor = dict(path=str(path), bytes=expected_bytes, sha256=expected_sha256)
            verify_record("inert worker source", descriptor)
            yield
            verify_record("inert worker source", descriptor)

        observe = rf_worker.run_observed_process
        for scenario in ("stopped", "unknown", "payload", "public_payload", "false_success"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory).resolve()
                policy = root / "capacity.json"
                policy.write_text(json.dumps(dict(load_capacity_policy(), minimum_free_gib=0)), encoding="utf-8")
                context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
                    powershell_executable=Path(sys.executable), tools={}, host_state_path=root / "host.sqlite3",
                    policy_path=root / "unused-host-policy.json", capacity_policy_path=policy)
                store = ArtifactStore(root / "store")
                run_id = "20261207_210000__test__python__rf-refusal"
                parent = root / "parent.json"
                parent.write_text(json.dumps(dict(role="simulation_run_manifest", project="rf_multipole_ion_optics",
                    run_id="original")), encoding="utf-8")
                budget = root / "budget.json"
                budget.write_text(json.dumps(dict(pilot_authorization=dict(limits=dict(transient_run_directory_bytes=1,
                    compact_final_retained_bytes=100, wall_clock_seconds_by_solver={"comsol": 10})))), encoding="utf-8")
                before = (parent.read_bytes(), budget.read_bytes())
                scratch = []

                def observe_child(command, **launch):
                    request = Path(command[-1])
                    package = json.loads(request.read_bytes())["package"]
                    scratch.append(Path(package["native_work"]))
                    return observe([sys.executable, "-c", child, scenario, str(request)], **launch)

                def run():
                    return recorded.reanalyze_finite_transport(parent, budget, context=context,
                        artifact_store=store, run_id=run_id)

                with (patch.object(owner, "path_capacity", return_value={"legacy_windows_compatible": True}),
                        patch.object(owner, "create_execution_alias",
                            side_effect=lambda _context, path, **_kwargs: {"execution_alias": str(path)}),
                        patch.object(owner, "remove_execution_alias"),
                        patch.object(rf_worker, "guarded_file_identity", side_effect=verify_bytes),
                        patch.object(rf_worker, "run_observed_process", side_effect=observe_child)):
                    if scenario == "stopped":
                        result = run()
                        self.assertEqual(result["status"], "failed")
                    else:
                        with self.assertRaises((ValueError, RuntimeError)):
                            run()

                run_dir = next(store.root.rglob(f"runs/{run_id}/summary.json")).parent
                summary = json.loads((run_dir / "summary.json").read_bytes())
                manifest = json.loads((run_dir / "run_manifest.json").read_bytes())
                if scenario == "stopped":
                    self.assertEqual(manifest["status"], "failed")
                    self.assertEqual(summary["failure_stage"], "prepare")
                    self.assertEqual(summary["admission_failure"]["authorized_new_bytes"], 1)
                    self.assertFalse(scratch[0].exists())
                else:
                    self.assertEqual(manifest["status"], "checkpoint")
                    self.assertTrue(scratch[0].exists())
                    if scenario == "payload":
                        self.assertEqual((scratch[0] / "extra.bin").read_bytes(), b"must not be discarded")
                execution = json.loads((run_dir / "inputs/execution_request.json").read_bytes())
                self.assertEqual(execution["capacity"]["committed_new_bytes"], 1)
                self.assertIs(execution["payload"]["arguments"]["AnalyzeOnly"], True)
                self.assertIs(execution["payload"]["arguments"]["ReextractFromModel"], False)
                self.assertEqual(execution["payload"]["arguments"]["ParentManifestPath"], str(parent))
                self.assertEqual(execution["payload"]["refusal_closeout"]["capacity_policy_source"]["path"], str(policy))
                self.assertFalse((run_dir / "logs/comsol_launcher_completion.json").exists())
                self.assertEqual((parent.read_bytes(), budget.read_bytes()), before)


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell required for RF receipt transport")
class RfMassFilterConfigurationTests(unittest.TestCase):
    def test_scientific_configuration_is_published_only_after_verified_stop(self):
        self._exercise_configuration("comsol")

    def test_prepared_simion_mass_filter_configuration_is_published_only_after_verified_stop(self):
        self._exercise_configuration("simion")

    def test_prepared_simion_interface_configuration_is_published_only_after_verified_stop(self):
        self._exercise_configuration("simion", interface=True)

    def test_finite_comsol_configuration_is_published_only_after_verified_stop(self):
        self._exercise_configuration("comsol", finite=True)

    def test_finite_simion_configuration_is_published_only_after_verified_stop(self):
        self._exercise_configuration("simion", finite=True)

    def test_comsol_analysis_configuration_is_published_only_after_verified_stop(self):
        for reextract in (False, True):
            with self.subTest(reextract=reextract):
                self._exercise_configuration("comsol", finite=True, reextract=reextract)

    def test_comsol_interface_native_and_saved_configuration_publish_only_after_stop(self):
        for kind in ("full", "gate", "saved"):
            with self.subTest(kind=kind):
                self._exercise_configuration("comsol", comsol_interface=kind)

    def _exercise_configuration(self, solver, *, finite=False, reextract=None, interface=False, comsol_interface=None):
        from types import SimpleNamespace
        from msplatform.applications import rf_transport as rf_worker
        from msplatform.execution.retention import build_run_manifest
        from msplatform.io.manifest_records import verify_record

        role = ("multipole_resolved_comsol_run_config" if finite
                else f"rf_quadrupole_{solver}_mass_filter_run_config")
        finite_simion = finite and solver == "simion"
        if finite_simion:
            role = transport._NATIVE_WORKERS["finite-simion"]["configuration_role"]
            self.assertEqual(role, "multipole_resolved_simion_run_config")
        if interface:
            role = transport._NATIVE_WORKERS["interface-simion"]["configuration_role"]
            self.assertEqual(role, "rf_quadrupole_simion_run_config")
        if comsol_interface:
            role = ("rf_comsol_interface_postprocess_run_config" if comsol_interface == "saved"
                    else transport._NATIVE_WORKERS["interface-comsol"]["configuration_role"])
        analysis = reextract is not None
        if analysis:
            role = "multipole_finite_comsol_analysis_config"
        run_id = "20261206_072500__test__python__mass-config"
        resources = Path(rf_worker.__file__).resolve().parents[1] / "execution" / "resources"
        support = resources / "rf_store_worker.ps1"
        writer = resources / "run_artifact_support.ps1"
        template = r"""
param([string]$StoreWorkerRequest, [string]$Scenario)
$ErrorActionPreference='Stop'
. '__WRITER__'
. '__SUPPORT__'
$request=Read-RfStoreWorkerRequest $StoreWorkerRequest
$package=New-RfStoreWorkerPackage $request
if ($Scenario -ne 'failed_early') {
    $science = Get-Content -Raw -LiteralPath (Join-Path $package.input_dir 'fixture.json') |
        ConvertFrom-Json -AsHashtable
    if ($Scenario -eq 'collision') {$science.inputs.OWNER_AUTHORITY_0='not-owner'}
    if ($Scenario -eq 'forged_identity') {$science.role='another-producer'}
    if ($Scenario -eq 'forged_retention') {$science.artifact_retention=@{class='compact'}}
    if ($Scenario -in @('invalid_interface_parameters','invalid_finite_simion_parameters')) {
        $science.parameters.transport_table_format='forged'
    }
    if ($Scenario -eq 'invalid_analysis_parameters') {$science.parameters.analysis_only=1}
    if ($Scenario -eq 'invalid_comsol_interface_parameters') {$science.parameters.runtime_private_field='forged'}
    if ($Scenario -eq 'legacy_mode_alias') {
        $science.workflow_id=$science.mode
        $science.Remove('mode')
    }
    if ($Scenario -eq 'wrong_canonical_mode') {$science.mode='mass_filter_reference'}
    if ($Scenario -eq 'leaked_private_path') {$science.release_mapping_wire='private-work-must-not-publish'}
    if ($Scenario -eq 'forged_owner_fields') {$science.paths=@{artifact_root='wrong'}}
    if ($Scenario -eq 'symlink') {
        $target=Join-Path $package.input_dir 'outside-owned-work.json'
        Write-RunJson -Atomic -Path $target -Value $science -Depth 100
        New-Item -ItemType SymbolicLink -Path $package.configuration_contribution -Target $target | Out-Null
    } else {
        Write-RunJson -Atomic -Path $package.configuration_contribution -Value $science -Depth 100
    }
}
if ($Scenario -eq 'missing_receipt') {exit 1}
$status = if ($Scenario -in @('failed_bound','failed_early')) {'failed'} else {'success'}
Write-RfStoreWorkerCompletion -Request $request -Status $status -Summary @{status=$status} `
    -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped ($Scenario -ne 'unconfirmed_writer')
if ($Scenario -in @('outside','private_output')) {
    $target=Join-Path $package.input_dir 'outside-owned-work.json'
    Copy-Item -LiteralPath $package.configuration_contribution -Destination $target
    $receiptPath=Join-Path $package.result_dir 'store_worker_completion.json'
    $receipt=Get-Content -LiteralPath $receiptPath -Raw | ConvertFrom-Json -AsHashtable
    if ($Scenario -eq 'outside') {$receipt.configuration_contribution=New-RfStoreFileRecord $target}
    else {$receipt.output_paths=@($package.configuration_contribution)}
    Write-RunJson -Atomic -Path $receiptPath -Value $receipt -Depth 100
}
if ($Scenario -eq 'tampered') {Add-Content -LiteralPath $package.configuration_contribution -Value ' '}
if ($Scenario -in @('failed_bound','failed_early','unconfirmed_writer')) {exit 1}
"""
        @contextmanager
        def portable_byte_check(path, *, expected_bytes, expected_sha256):
            verify_record("test frozen bytes", dict(path=str(path), bytes=expected_bytes, sha256=expected_sha256))
            yield
            verify_record("test frozen bytes", dict(path=str(path), bytes=expected_bytes, sha256=expected_sha256))

        def inert_job(_context, *, executable, arguments, working_directory, stdout_path, stderr_path,
                      environment, immutable_input_records, **_observations):
            for record in immutable_input_records:
                verify_record("inert Job input", record)
            outcome, _ = rf_worker.run_observed_process([str(executable), *arguments], cwd=working_directory,
                stdout=stdout_path, stderr=stderr_path, environment_overrides=environment)
            if outcome.returncode:
                raise RuntimeError(f"RF worker failed with exit {outcome.returncode}")

        uncontrolled = {"missing_receipt", "unconfirmed_writer"}
        tampered_error = (
            (ValueError, "^guarded file byte count does not match the file record$")
            if os.name == "nt" else (AssertionError, "^manifest test frozen bytes byte count changed:")
        )
        rejected = {
            "tampered": tampered_error,
            "collision": (ValueError, "^RF worker configuration contribution overwrites owner inputs$"),
            "forged_identity": (ValueError, "^RF worker configuration contribution identity differs$"),
            "forged_retention": (ValueError, "^RF worker configuration contribution identity differs$"),
            "forged_owner_fields": (ValueError, "^RF worker configuration contribution identity differs$"),
            "invalid_interface_parameters": (ValueError, "^RF SIMION interface configuration parameters differ$"),
            "invalid_finite_simion_parameters": (ValueError, "^RF finite SIMION configuration parameters differ$"),
            "invalid_analysis_parameters": (ValueError, "^RF finite analysis configuration parameters differ$"),
            "legacy_mode_alias": (ValueError, "^RF worker configuration contribution identity differs$"),
            "wrong_canonical_mode": (ValueError, "^RF worker configuration contribution identity differs$"),
            "leaked_private_path": (ValueError, "^RF worker configuration contribution identity differs$"),
            "invalid_comsol_interface_parameters": (ValueError, "^RF COMSOL interface( postprocess)? configuration parameters differ$"),
            "outside": (ValueError, "^RF worker configuration contribution path differs$"),
            "private_output": (ValueError, "^RF worker cannot publish private native work$"),
            "symlink": (ValueError, "^RF worker configuration contribution path differs$"),
        }
        scenarios = ("success", "failed_bound", "failed_early", "missing_receipt", "unconfirmed_writer",
                     "tampered", "collision", "forged_identity", "outside", "private_output")
        if finite:
            scenarios += ("forged_retention", "forged_owner_fields")
        if analysis:
            scenarios += ("invalid_analysis_parameters",)
        if interface:
            scenarios += ("forged_retention", "forged_owner_fields", "invalid_interface_parameters")
        if finite_simion:
            scenarios += ("invalid_finite_simion_parameters",)
        if comsol_interface:
            scenarios = ("success", "failed_bound", "failed_early", "missing_receipt", "unconfirmed_writer",
                         "tampered", "collision", "leaked_private_path", "invalid_comsol_interface_parameters")
        if comsol_interface in {"full", "gate"}:
            scenarios += ("legacy_mode_alias", "wrong_canonical_mode")
        if os.name != "nt":  # Windows symlinks require optional developer-mode privilege.
            scenarios += ("symlink",)
        mode = ("transport_interface_postprocess" if comsol_interface == "saved" else
                "transport_interface_readiness" if interface or comsol_interface else
                "resolved_design_transport" if finite else "mass_filter_reference")
        for scenario in scenarios:
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                run, work = root / run_id, root / "private-work"
                run.mkdir()
                work.mkdir()
                for name in ("inputs", "logs", "results"):
                    (run / name).mkdir()
                config_path, request_path = run / "run_config.json", run / "inputs/execution_request.json"
                science_path, authority_path = run / "inputs/authority.json", run / "inputs/action.py"
                policy_path = run / "inputs/capacity_policy.json"
                for file in (request_path, science_path, authority_path, policy_path):
                    file.write_text("{}", encoding="utf-8")
                original = dict(run_id=run_id, schema_version=2, project="rf_multipole_ion_optics",
                    mode=mode, project_root=str(root), paths={},
                    artifact_retention={"policy_version": 1, "class": "solver_review", "reason": "test proof"},
                    inputs=dict(execution_request=str(request_path), owner_authority_0=str(authority_path),
                                capacity_policy=str(policy_path)), parameters=dict(capability="original"))
                config_path.write_text(json.dumps(original), encoding="utf-8")
                scientific = dict(run_id=run_id, role=role, inputs=dict(baseline=str(science_path)),
                                  parameters=dict(lifecycle_stage="inputs_frozen"), frozen_python={})
                if analysis:
                    del scientific["frozen_python"]
                    scientific.update(provenance={"parent_manifest_record": dict(path=str(authority_path))},
                        parameters=dict(analysis_only=True, reextract_from_model=reextract,
                                        design_profile_id="design", runtime_profile_id="runtime"))
                    if reextract:
                        scientific["parameters"]["transport_table_format"] = "rf_transport_parquet_v1"
                elif finite:
                    del scientific["frozen_python"]
                    scientific.update(schema_version=2, project=original["project"], mode=original["mode"],
                        artifact_retention=original["artifact_retention"], project_root=str(root/"component"),
                        provenance=dict(particle_source_sha256="fixture"))
                    scientific["parameters"].update(model_level="L3", stop_stage="mesh_build")
                    if finite_simion:
                        scientific["parameters"] = dict(model_level="L3", stop_stage="transport",
                            transport_table_format="rf_transport_parquet_v1", runtime_profile_id="runtime",
                            design_profile_id="design", case_set="primary_only", operating_mode_id="l3",
                            operating_point_id=None)

                elif comsol_interface:
                    scientific.update(schema_version=2, project=original["project"], mode=mode,
                        artifact_retention=original["artifact_retention"], provenance={"fixture": True})
                    if comsol_interface == "saved":
                        scientific.update(inputs=dict(native_execution_limits=str(science_path),
                                                      native_host_budgets=str(policy_path)), parameters={})
                    else:
                        scientific.update(project_root=str(root/"component"),
                            compiled_scientific_spec={}, compiled_solver_numerics={},
                            solver_numerics_contract_id="fixture", solver_numerics_contract_logical_sha256="fixture",
                            solver_numerics_profile_id="fixture", numerical_experiment_id=None,
                            operating_point="fixture", particles=20, comsol_rf_steps_per_period=20,
                            comsol_mesh_auto_level=3, maximum_time_us=1., output_policy={},
                            results_dir=str(run/"results"), comsol_dir=str(run/"comsol"),
                            logs_dir=str(run/"logs"), runtime_dir=str(run/"runtime"), run_dir=str(run))
                        stage = "full_particle_transport" if comsol_interface == "full" else "release_construction_gate"
                        scientific["parameters"] = dict(lifecycle_stage="inputs_frozen_and_validated",
                            execution_stage=stage, startup_attempts=1)
                        if comsol_interface == "full":
                            scientific["parameters"].update(transport_table_format="rf_transport_parquet_v1",
                                release_mapping_format="comsol_deterministic_release_mapping_parquet_v1")
                elif solver == "comsol":
                    scientific.update(compiled_solver_numerics={}, solver_numerics_contract_id="fixture",
                        solver_numerics_contract_logical_sha256="fixture", solver_numerics_profile_id="fixture",
                        numerical_experiment_id=None)
                else:
                    scientific.update(schema_version=2, project=original["project"], mode=original["mode"],
                        artifact_retention=original["artifact_retention"], project_root=str(root/"component"),
                        provenance={}, output_dir=str(run/"results"), run_dir=str(run), rf_steps_per_period=20,
                        trajectory_quality=0, rf_peak_v=10., dc_amplitude_v=0., frequency_hz=1.,
                        waveform="sine", parent_resolved_design_sha256="fixture", particles=20, execution_batch_count=2)
                if interface:
                    scientific.update(source_axial_offset_mm=0.0, operating_point="fixture",
                                      parameters={"transport_table_format": "rf_transport_parquet_v1"})
                (run / "inputs/fixture.json").write_text(json.dumps(scientific), encoding="utf-8")
                script = root / "inert.ps1"
                script.write_text(template.replace("__WRITER__", str(writer).replace("'", "''"))
                    .replace("__SUPPORT__", str(support).replace("'", "''")), encoding="utf-8")
                changes = []
                session = SimpleNamespace(run_config=config_path, execution_request=request_path,
                    run_id=run_id, project=original["project"], mode=original["mode"], artifact_run_dir=run,
                    run_dir=run, input_dir=run/"inputs", result_dir=run/"results", log_dir=run/"logs",
                    artifact_root=root, result_path=run/"result.json", file_roles={}, environment={},
                    context=SimpleNamespace(powershell_executable=shutil.which("pwsh"),
                        python_executable=sys.executable, workspace=root, execution_root=root, host_state_path=root/"host"),
                    declare_file=lambda path, role: path, canonical_path=Path,
                    native_work_directory=lambda: work, account_store_growth=lambda failure: None,
                    mark_native_work_writer_uncertain=changes.append)
                def add_input(name, record):
                    original["inputs"][name] = record["path"]
                    config_path.write_text(json.dumps(original), encoding="utf-8")
                session.add_input = add_input
                identity_guard = rf_worker.guarded_file_identity if os.name == "nt" else portable_byte_check
                with (patch.object(rf_worker, "current_managed_native_store", return_value={"store": object()}),
                      patch.object(rf_worker, "guarded_file_identity", side_effect=identity_guard),
                      patch("msplatform.execution.processes.run_job_bound_worker", side_effect=inert_job)):
                    params = dict(script=script, arguments={"Scenario": scenario}, run_id=run_id,
                                  input_paths=[], use_job=solver == "comsol" and not finite, configuration_role=role)
                    if scenario in uncontrolled:
                        with self.assertRaisesRegex(RuntimeError, "RF worker failed"):
                            rf_worker._execute_worker(session, **params)
                    elif scenario in rejected:
                        with self.assertRaisesRegex(*rejected[scenario]):
                            rf_worker._execute_worker(session, **params)
                    else:
                        result = rf_worker._execute_worker(session, **params)
                        self.assertEqual(result["status"], "success" if scenario == "success" else "failed")
                        self.assertFalse(any(path.is_relative_to(work) for path in result["output_paths"]))
                current = json.loads(config_path.read_text(encoding="utf-8"))
                self.assertEqual(changes, [True] if scenario in uncontrolled else [True, False])
                if scenario in {"success", "failed_bound"}:
                    if analysis:
                        self.assertNotIn("role", current)
                    else:
                        self.assertEqual(current["role"], role)
                    if solver == "simion":
                        if not finite_simion:
                            self.assertEqual(current["execution_batch_count"], 2)
                        self.assertEqual(current["artifact_retention"], original["artifact_retention"])
                        self.assertEqual(current["mode"], original["mode"])
                    for name, value in scientific["inputs"].items():
                        self.assertEqual(current["inputs"][name], value)
                    expected_parameters = dict(capability="original", lifecycle_stage="inputs_frozen")
                    if analysis:
                        expected_parameters = scientific["parameters"]
                    elif finite:
                        expected_parameters = dict(capability="original", **scientific["parameters"])
                        self.assertEqual(current["paths"], original["paths"])
                        self.assertEqual(current["artifact_retention"], original["artifact_retention"])
                        self.assertEqual(current["provenance"], scientific["provenance"])
                    if comsol_interface:
                        expected_parameters = dict(capability="original", **scientific["parameters"])
                    if interface:
                        expected_parameters = dict(capability="original", **scientific["parameters"])
                        self.assertEqual(current["operating_point"], "fixture")
                        self.assertEqual(current["source_axial_offset_mm"], 0.0)
                    self.assertEqual(current["parameters"], expected_parameters)
                    for name, value in original["inputs"].items():
                        self.assertEqual(current["inputs"][name], value)
                    manifest = build_run_manifest(config_path, result["status"], output_paths=result["output_paths"])
                    for name in ("owner_authority_0", "capacity_policy", "execution_request",
                                 "store_worker_request", *scientific["inputs"]):
                        record = manifest["inputs"][name]
                        self.assertEqual(record["path"], current["inputs"][name])
                        verify_record(name, record)
                    verify_record("owner terminal config", manifest["run_config"])
                    self.assertFalse(any(Path(record["path"]).is_relative_to(work)
                        for record in [*manifest["inputs"].values(), *manifest["outputs"]]))
                else:
                    self.assertEqual(current, original)
                if scenario in uncontrolled:
                    self.assertTrue((work/"rf_run_configuration.json").is_file())


class RfWorkerStopOrderTests(unittest.TestCase):
    def test_owner_configuration_stays_unchanged_until_verified_consistent_stop(self):
        from types import SimpleNamespace
        from msplatform.applications import rf_transport as rf_worker
        from msplatform.io.manifest_records import verify_record

        script_source = """\
import hashlib
import json
from pathlib import Path
import sys

request = json.loads(Path(sys.argv[-1]).read_text(encoding="utf-8"))
package = request["package"]
scenario = sys.argv[2]
contribution = Path(package["configuration_contribution"])
science = dict(role="rf_quadrupole_comsol_mass_filter_run_config", run_id=request["run_id"],
    inputs={"solver": "retained"}, parameters={"native_science": 42},
    frozen_python={}, compiled_solver_numerics={}, solver_numerics_contract_id="fixture",
    solver_numerics_contract_logical_sha256="fixture", solver_numerics_profile_id="fixture",
    numerical_experiment_id=None)
data = json.dumps(science).encode("utf-8")
contribution.write_bytes(data)
contribution_record = dict(exists=True, path=str(contribution), bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
    role="required_evidence")
(Path(package["native_work"]) / "scratch").write_text("preserved", encoding="utf-8")
if scenario != "missing":
    status = "failed" if scenario == "failed" else "success"
    receipt = dict(schema_version=1, role="rf_store_worker_completion", run_id=request["run_id"],
        status=status, summary={"status": status}, output_paths=[], required_output_paths=[],
        writer_completion={"operations": [], "resource_releases": []},
        writers_stopped=scenario != "unknown", exception=None, configuration_contribution=contribution_record)
    (Path(package["result_dir"]) / "store_worker_completion.json").write_text(
        json.dumps(receipt), encoding="utf-8")
print("inert worker stdout")
print("inert worker stderr", file=sys.stderr)
sys.exit(0 if scenario == "success" else 19)
"""
        @contextmanager
        def verify_bytes(path, *, expected_bytes, expected_sha256):
            verify_record("inert worker source", dict(path=str(path), bytes=expected_bytes, sha256=expected_sha256))
            yield
            verify_record("inert worker source", dict(path=str(path), bytes=expected_bytes, sha256=expected_sha256))

        observe = rf_worker.run_observed_process

        def observe_inert(command, **kwargs):
            return observe([command[0], *command[4:]], **kwargs)

        for scenario in ("success", "failed", "missing", "unknown", "contradictory"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary).resolve()
                run, work = root / "run", root / "work"
                work.mkdir()
                for name in ("inputs", "logs", "results"):
                    (run / name).mkdir(parents=True)
                run_id = "20261207_210000__test__python__rf-stop-order"
                config = run / "run_config.json"
                request = run / "inputs/execution_request.json"
                request.write_text("{}", encoding="utf-8")
                original = dict(run_id=run_id, project="rf", mode="test", paths={},
                    inputs={"execution_request": str(request)}, parameters={},
                    artifact_retention={"class": "solver_review"})
                config.write_text(json.dumps(original), encoding="utf-8")
                script = run / "inert.py"
                script.write_text(script_source, encoding="utf-8")
                uncertainty = []
                stdout, stderr = work/"rf_worker.stdout.log", work/"rf_worker.stderr.log"
                session = SimpleNamespace(run_config=config, execution_request=request, project="rf", mode="test",
                    artifact_run_dir=run, run_dir=run, input_dir=run/"inputs", result_dir=run/"results",
                    log_dir=run/"logs", artifact_root=run, result_path=run/"result.json", file_roles={}, environment={},
                    context=SimpleNamespace(powershell_executable=sys.executable, python_executable=sys.executable,
                        workspace=run, execution_root=run, host_state_path=run/"host"),
                    declare_file=lambda path, role: path, canonical_path=Path, add_input=lambda name, record: None,
                    native_work_directory=lambda: work, account_store_growth=lambda failure: None,
                    mark_native_work_writer_uncertain=uncertainty.append)

                def add_input(name, record):
                    original["inputs"][name] = record["path"]
                    config.write_text(json.dumps(original), encoding="utf-8")

                session.add_input = add_input
                stopped = scenario in {"success", "failed"}
                with (patch.object(rf_worker, "current_managed_native_store", return_value={"store": object()}),
                      patch.object(rf_worker, "guarded_file_identity", side_effect=verify_bytes),
                      patch.object(rf_worker, "run_observed_process", side_effect=observe_inert)):
                    def execute():
                        return rf_worker._execute_worker(session, script=script, arguments={"Scenario": scenario},
                            run_id=run_id, input_paths=[], configuration_role="rf_quadrupole_comsol_mass_filter_run_config")
                    if stopped:
                        self.assertEqual(execute()["status"], scenario)
                    else:
                        with self.assertRaisesRegex(RuntimeError, "^RF worker failed with exit 19$"):
                            execute()
                if stopped:
                    sealed = json.loads(config.read_text(encoding="utf-8"))
                    self.assertEqual(sealed["inputs"], {**original["inputs"], "solver": "retained"})
                    self.assertEqual(sealed["parameters"], {"native_science": 42})
                    self.assertEqual(uncertainty, [True, False])
                    self.assertFalse(stdout.exists())
                    self.assertFalse(stderr.exists())
                else:
                    self.assertEqual(config.read_bytes(), json.dumps(original).encode("utf-8"))
                    self.assertEqual(uncertainty, [True])
                    self.assertEqual(stdout.read_text(encoding="utf-8").strip(), "inert worker stdout")
                    self.assertEqual(stderr.read_text(encoding="utf-8").strip(), "inert worker stderr")
                    self.assertEqual((work/"scratch").read_text(encoding="utf-8"), "preserved")


@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows process ownership required")
class RfStoreWorkerFixture(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="rf-store-worker-")
        self.root = Path(self.temporary.name)
        self.store = ArtifactStore(self.root / "store")
        self.environment = self.root / "environment.json"
        self.environment.write_text(json.dumps(dict(schema_version=1, role="execution_environment",
            tools=dict(python=sys.executable, powershell=shutil.which("pwsh")),
            policy=dict(host_state_path=str(self.root / "host_resources.sqlite3")),
            profiles=dict(test=dict(stage_policy_path=str(self.root / "stages.json"))))), encoding="utf-8")
        (self.root / "stages.json").write_text(json.dumps(dict(schema_version=1,
            role="execution_stage_policy", stages={})), encoding="utf-8")
        self.context = load_environment(self.environment, workspace=self.root / "workspace", profile="test")
        self.runtime = self.root / "runtime.json"
        self.worker = self.root / "worker.ps1"
        self.worker.write_text(r'''
param([string]$StoreWorkerRequest,[string]$ProjectId='',[string]$EvidenceContractPath='',[switch]$Fail,[switch]$NoReceipt)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
function Write-RunJson {
    param([string]$Path,$Value,[switch]$Atomic,[int]$Depth=100)
    [IO.File]::WriteAllText($Path,($Value|ConvertTo-Json -Depth $Depth),[Text.UTF8Encoding]::new($false))
}
. '__STORE_SUPPORT__'
$request=Read-RfStoreWorkerRequest $StoreWorkerRequest
$package=New-RfStoreWorkerPackage $request
if($EvidenceContractPath){
    try{[IO.File]::OpenWrite($EvidenceContractPath).Dispose();throw 'SOURCE_GUARD_FAILED'}
    catch [UnauthorizedAccessException]{}catch [IO.IOException]{}
}
Write-RunJson -Path $package.summary -Value @{schema_version=1;role='rf_store_test_summary';status='success'}
if($NoReceipt){throw 'INERT_WORKER_FAILURE'}
# Exercise the real typed finite-worker publication path without writing the
# protected owner configuration or invoking COMSOL.
$owner=Get-Content -LiteralPath $package.run_config -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
if(-not $package.ContainsKey('configuration_contribution')){throw 'Missing private configuration contribution request'}
$contribution=@{role='multipole_resolved_comsol_run_config';schema_version=$owner.schema_version;
    run_id=$owner.run_id;project=$owner.project;mode=$owner.mode;artifact_retention=$owner.artifact_retention;
    project_root=$package.path_context.source_root;inputs=@{};parameters=@{fixture_observed=$true};
    provenance=@{software_fixture=$true}}
Write-RunJson -Path $package.configuration_contribution -Value $contribution
Write-RfStoreWorkerCompletion -Request $request -Status $(if($Fail){'failed'}else{'success'}) `
    -Summary @{schema_version=1;role='rf_store_test_summary';functional_gate=$(if($Fail){'FAIL'}else{'PASS'})} `
    -OutputPaths @($package.summary) -RequiredOutputPaths @($package.summary) `
    -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped $true
if($Fail){exit 1}
''', encoding="utf-8")
        support = self.root / "inputs"
        support.mkdir()
        source = Path(transport.__file__).resolve().parents[1]
        shutil.copy2(source / "execution/resources/rf_store_worker.ps1", support / "store_support.ps1")
        self.worker.write_text(self.worker.read_text(encoding="utf-8")
            .replace("__STORE_SUPPORT__", str(support / "store_support.ps1").replace("'", "''")),
            encoding="utf-8")

    def tearDown(self):
        self.temporary.cleanup()

    def run_worker(self, run_id, **extra):
        if not self.runtime.exists():
            from tests.components.rf_multipole_ion_optics.analysis.test_comsol_finite_request import (
                author, copy_rf_tree, named_authors,
            )
            source = self.root / "rf-author-source"
            copy_rf_tree(source)
            _, _, resolved = named_authors(source, [dict(author(), run_id=run_id)])[0]
            self.runtime.write_text(json.dumps(resolved), encoding="utf-8")
        return transport._run_native("finite-comsol", dict(ResolvedRuntimeProfilePath=self.runtime, RunId=run_id, **extra),
            context=self.context, artifact_store=self.store, script_path=self.worker)

    def asset_for(self, run_id):
        with self.store._db() as db:
            asset = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?", (run_id,)).fetchone()[0]
        return asset, self.store.asset_status(asset)["path"] / "runs" / run_id

@unittest.skipUnless(os.name == "nt" and shutil.which("pwsh"), "Windows process ownership required")
class RfStoreWorkerLifecycleTests(RfStoreWorkerFixture):
    def test_legacy_stopped_source_uses_current_guard_not_old_lifecycle(self):
        from msplatform.execution.native_source_guard import guard_historical_run as real_guard
        parent = self.root / "legacy-parent" / "20261031_230000__test__python__interface-parent"
        parent.mkdir(parents=True)
        science = parent / "inputs/science.json"
        science.parent.mkdir()
        science.write_text('{"frozen":true}', encoding="utf-8")
        config = parent / "run_config.json"
        config.write_text(json.dumps(dict(run_id=parent.name, project="rf_multipole_ion_optics",
            mode="transport_interface_readiness", inputs={"science": str(science)})), encoding="utf-8")
        manifest = parent / "run_manifest.json"
        manifest.write_text(json.dumps(dict(schema_version=2, role="simulation_run_manifest", status="checkpoint",
            run_id=parent.name, project="rf_multipole_ion_optics", mode="transport_interface_readiness",
            run_config=transport.file_record(config), inputs={"science": transport.file_record(science)}, outputs=[])),
            encoding="utf-8")
        stopped = self.root / "stopped.json"
        stopped.write_text(json.dumps(dict(schema_version=1, role="run_capacity_lifecycle_receipt",
            action="seal_stopped_payload", status="ready", run_status="checkpoint",
            run_directory=str(parent), continuation="new_run_required",
            run_config=transport.file_record(config),
            ledger_entry=dict(status="ready", **{"class": "rebuildable_payload"}, pin=True))), encoding="utf-8")
        original_stopped = stopped.read_bytes()
        limits = self.root / "limits.json"
        limits.write_text(json.dumps(dict(wall_clock_seconds=60, transient_run_directory_bytes=16777216,
            process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1073741824)), encoding="utf-8")
        run_id = "20261128_120007__analysis__python__interface"
        with (patch("msplatform.execution.historical_capacity_evidence.read_historical_capacity_owner",
                    side_effect=AssertionError("retired lifecycle owner was called")),
              patch.object(recorded, "guard_historical_run", side_effect=real_guard) as guard,
              patch.object(recorded, "run_managed_stage", return_value={"status": "success"}) as owner):
            def verify_owner(_context, **kwargs):
                self.assertEqual(kwargs["run_id"], run_id)
                with self.assertRaises(PermissionError):
                    stopped.unlink()
                with self.assertRaises(PermissionError):
                    config.unlink()
                return {"status": "success"}
            owner.side_effect = verify_owner
            result = recorded.reanalyze_interface_transport(manifest, limits, run_id=run_id, stopped_receipt=stopped,
                context=self.context, artifact_store=self.store)
            self.assertEqual(result["status"], "success")
            self.assertEqual(guard.call_count, 1)
            stopped.write_text(json.dumps(dict(json.loads(original_stopped),
                run_directory=str(self.root / "different-owner"))), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "checkpoint source stopped payload receipt differs"):
                recorded.reanalyze_interface_transport(manifest, limits, run_id=run_id, stopped_receipt=stopped,
                    context=self.context, artifact_store=self.store)
            self.assertEqual(owner.call_count, 1)
        stopped.write_bytes(original_stopped)
        stopped_record = transport.file_record(stopped)
        stopped.write_bytes(b"tampered")
        with self.assertRaises((ValueError, OSError)):
            with real_guard(transport.file_record(manifest), expected_project="rf_multipole_ion_optics",
                            expected_mode="transport_interface_readiness", stopped_receipt_record=stopped_record):
                pass

    def test_interface_analysis_retention_is_compact_and_native_retention_is_review(self):
        limits = self.root / "limits.json"
        limits.write_text("{}", encoding="utf-8")
        with patch.object(recorded, "_selected_run"), \
                patch.object(recorded, "_limits_from_interface", return_value={"transient_run_directory_bytes": 1}), \
                patch.object(recorded, "_analyse", return_value={"status": "fixture"}) as owner:
            recorded.reanalyze_interface_transport(self.root/"parent.json", limits,
                context=self.context, artifact_store=self.store,
                run_id="20261202_120000__analysis__python__recorded")
            self.assertEqual(owner.call_args.kwargs["retention"],
                dict(policy_version=1, **{"class": "compact"}, reason=None))
        native, commitments = transport._retention("interface-comsol", dict(LimitsPath=limits))
        self.assertEqual(native["class"], "solver_review")
        self.assertIsNotNone(native["reason"])
        self.assertEqual(commitments[-1]["path"], str(limits))

    def test_success_binds_real_process_and_releases_store_controls(self):
        run_id = "20261128_120000__sim__comsol__rf-store-success"
        result = self.run_worker(run_id)
        asset, run = self.asset_for(run_id)
        self.assertEqual((result["status"], self.store.asset_status(asset)["state"]), ("success", "ready"))
        completion = json.loads((run / "results/execution_completion.json").read_text(encoding="utf-8"))
        self.assertEqual(completion["writer_completion"]["operations"], [])
        self.assertTrue((run / "inputs/store_worker_request.json").is_file())
        receipt = json.loads((run / "results/store_worker_completion.json").read_text(encoding="utf-8"))
        config = json.loads((run / "run_config.json").read_text(encoding="utf-8"))
        self.assertIs(config["parameters"]["fixture_observed"], True)
        self.assertIs(config["provenance"]["software_fixture"], True)
        contribution = Path(receipt["configuration_contribution"]["path"])
        self.assertFalse(contribution.is_relative_to(run))
        self.assertFalse(contribution.exists())
        from msplatform.execution.manifest_verification import verify_run_manifest
        verify_run_manifest(run / "run_manifest.json", require_status="success",
            require_project="rf_multipole_ion_optics", require_run_id=run_id,
            require_local_run_config=True)

    def test_old_executable_module_is_absent(self):
        from importlib.util import find_spec
        target = "msplatform.workflows.rf_native_transport"
        try:
            spec = find_spec(target)
        except ModuleNotFoundError as error:
            if not error.name or not (target == error.name or target.startswith(error.name + ".")):
                raise
            spec = None
        self.assertIsNone(spec)

    def test_source_input_cannot_be_written_by_worker(self):
        source = self.root / "source.json"
        source.write_bytes(b"original-source")
        run_id = "20261128_120004__sim__comsol__rf-store-source-guard"
        result = self.run_worker(run_id, EvidenceContractPath=source)
        self.assertEqual(result["status"], "success")
        self.assertEqual(source.read_bytes(), b"original-source")

    def test_functional_failure_is_failed_not_success(self):
        run_id = "20261128_120001__sim__comsol__rf-store-functional-fail"
        result = self.run_worker(run_id, Fail=True)
        _asset, run = self.asset_for(run_id)
        self.assertEqual(result["status"], "failed")
        receipt = json.loads((run / "results/store_worker_completion.json").read_text(encoding="utf-8"))
        self.assertEqual(receipt["summary"]["functional_gate"], "FAIL")

    def test_worker_failure_preserves_original_process_error_and_rejects_reuse(self):
        run_id = "20261128_120002__sim__comsol__rf-store-worker-fail"
        with self.assertRaisesRegex(RuntimeError, "RF worker failed with exit 1"):
            self.run_worker(run_id, NoReceipt=True)
        asset, run = self.asset_for(run_id)
        # A failed launcher without a stop receipt does not prove its writer
        # stopped. Keep the unsealed evidence, but do not admit it for reuse.
        self.assertEqual(self.store.asset_status(asset)["state"], "publishing")
        self.assertTrue((run / "run_config.json").is_file())
        self.assertFalse((run / "results" / "execution_completion.json").exists())
        self.assertFalse((run / "results" / "store_worker_completion.json").exists())
        with self.assertRaises(KeyError):
            with self.store.claim_verified(asset):
                self.fail("unconfirmed writer evidence became reusable")
        with self.assertRaises((FileExistsError, ValueError)):
            self.run_worker(run_id)

    def test_failed_store_seal_resumes_without_replaying_worker(self):
        run_id = "20261128_120003__sim__comsol__rf-store-recovery"
        actual = self.store.inplace_asset
        @contextmanager
        def interrupted(*args, **kwargs):
            with actual(*args, **kwargs) as (asset, path, claim, _seal):
                def fail_seal(**_kwargs):
                    raise OSError("injected Store seal failure")
                yield asset, path, claim, fail_seal
        with patch.object(self.store, "inplace_asset", side_effect=interrupted):
            with self.assertRaisesRegex(OSError, "injected Store seal failure"):
                self.run_worker(run_id)
        asset, run = self.asset_for(run_id)
        self.assertEqual(self.store.asset_status(asset)["state"], "publishing")
        before = (run / "results/execution_completion.json").read_bytes()
        recovered = recover_store_stage(self.context, stage_asset_id=asset, artifact_store=self.store,
            project="rf_multipole_ion_optics", modes={"resolved_design_transport"})
        repeated = recover_store_stage(self.context, stage_asset_id=asset, artifact_store=self.store,
            project="rf_multipole_ion_optics", modes={"resolved_design_transport"})
        self.assertEqual((recovered["stage_recovered"], repeated["stage_recovered"]), (True, False))
        self.assertEqual(before, (run / "results/execution_completion.json").read_bytes())

    def test_simion_workers_require_current_layout_product_reference(self):
        resources = Path(transport.__file__).resolve().parents[1] / "workflows/resources"
        for name in ("applications/resources/rf_interface_simion_stage.ps1",
                     "applications/resources/run_simion_finite_3d_transport.ps1",
                     "applications/resources/rf_mass_filter_simion_stage.ps1"):
            with self.subTest(worker=name):
                path = resources.parent.parent / name
                source = path.read_text(encoding="utf-8")
                parameters = source.split("Set-StrictMode", 1)[0]
                self.assertRegex(parameters,
                    r"\[Parameter\(Mandatory=\$true[^]]*\)\](?:\s*\[[^]]+\])*\s*\[string\]\$LayoutTemplateReferencePath")
                self.assertIn("-ReferencePath $LayoutTemplateReferencePath", source)
                self.assertNotIn("$HistoricalWorkspaceRoot", source)
                self.assertNotIn("$LayoutTemplateRegistryPath", source)


if __name__ == "__main__":
    unittest.main()


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
class FiniteWorkerParameterTests(unittest.TestCase):
    def test_retired_campaign_flags_are_rejected_before_body_and_current_parameter_sets_bind(self):
        """Only the actual parameter binder executes; the body is an explicit software sentinel."""
        import subprocess
        from msplatform.inputs.rf_transport import FiniteRFTransportRequest
        package=Path(transport.__file__).resolve().parents[1]
        for solver in ("comsol","simion"):
            worker=package/transport._NATIVE_WORKERS["finite-"+solver]["script"]
            header=worker.read_text(encoding="utf-8").split("\n\nSet-StrictMode",1)[0]
            args=["-ProjectId","fixture","-RuntimeProfileId","fixture","-DesignProfileId","fixture",
                  "-ParticleSourcePath","fixture","-EngineeringBudgetPath","fixture","-StoreWorkerRequest","fixture"]
            if solver=="simion":args += ["-CellMm","0.4","-LayoutTemplateReferencePath","fixture"]
            variants=[args]
            if solver=="comsol":variants.append(["-AnalyzeOnly","-ParentManifestPath","fixture","-EngineeringBudgetPath","fixture","-StoreWorkerRequest","fixture"])
            with self.subTest(solver=solver),tempfile.TemporaryDirectory() as directory:
                root=Path(directory);sentinel=root/"body-entered.txt";stub=root/"parameter-only.ps1"
                stub.write_text(header+"\nSet-Content -LiteralPath '"+str(sentinel).replace("'","''")+"' -Value 'SOFTWARE_PARAMETER_BODY_ONLY'\n",encoding="utf-8")
                for valid in variants:
                    accepted=subprocess.run([shutil.which("pwsh"),"-NoProfile","-NonInteractive","-File",str(stub),*valid],cwd=root,capture_output=True,text=True,encoding="utf-8",timeout=20)
                    self.assertEqual(accepted.returncode,0,accepted.stdout+accepted.stderr)
                    self.assertTrue(sentinel.is_file());sentinel.unlink()
                    rejected=subprocess.run([shutil.which("pwsh"),"-NoProfile","-NonInteractive","-File",str(stub),*valid,"-CampaignPath","old.json","-ExperimentId","old-row"],cwd=root,capture_output=True,text=True,encoding="utf-8",timeout=20)
                    self.assertNotEqual(rejected.returncode,0)
                    self.assertIn("CampaignPath",rejected.stderr)
                    self.assertFalse(sentinel.exists())
                for old in ("campaign_path","experiment_id"):
                    with self.assertRaises(TypeError):
                        FiniteRFTransportRequest(solver,Path("runtime"),Path("layout") if solver=="simion" else None,**{old:"obsolete"})
