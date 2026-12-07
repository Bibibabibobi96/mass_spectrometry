"""Managed MR phase config writes must not erase the Store owner's evidence."""

from contextlib import ExitStack
import json
import os
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import shutil
import subprocess
import unittest
from unittest.mock import patch

from msplatform.adapters.simion.native_completion import retention_api
from msplatform.applications import mr_condition_resume
from msplatform.applications.mr_condition_sources import enter_native_stage, same_stage_record
from msplatform.execution import native_source_guard, owner, processes
from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.manifest_verification import verify_run_manifest
from msplatform.execution.native_artifact_controls import protect_native_source_claims
from msplatform.io.manifest_records import file_record
from tests.contracts import test_native_stage_writer_attribution as store_fixtures


def _configuration_block(source, *, workpoint):
    # Execute the real production write without entering any solver or planner.
    # These neighbours select the two existing late scientific configuration writes.
    document = source.read_text(encoding="utf-8-sig")
    if workpoint:
        marker = document.index("if($bootstrapPath){$configuration.inputs.workpoint_bootstrap=")
        variable, depth = "$configuration", 20
    elif source.stem == "mr_workpoint_assessment":
        marker = document.index("$config.inputs.native_family_manifest=")
        variable, depth = "$config", 20
    else:
        marker = document.index("$runConfig.inputs.native_family_manifest=")
        variable, depth = "$runConfig", 12
    pattern = re.escape(variable) + r"\s*=\s*Get-Content -LiteralPath \$package\.run_config"
    start = list(re.finditer(pattern, document[:marker]))[-1].start()
    end = f"Write-RunJson -Path $package.run_config -Depth {depth} -Value {variable}"
    return document[start:document.index(end, marker) + len(end)]


class MrManagedConfigurationCustodyTests(unittest.TestCase):
    def test_scientific_configuration_write_keeps_exact_owner_inputs_in_terminal_and_recovery(self):
        pwsh = os.environ.get("MSPLATFORM_TEST_PWSH") or shutil.which("pwsh")
        if not pwsh:
            self.skipTest("requires PowerShell 7")
        fixture = store_fixtures.NativeStageWriterAttributionTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        store, context = fixture.store, fixture.context
        repo = Path(__file__).resolve().parents[4]
        source_dir = repo / "src/msplatform/applications/resources"
        write_json = repo / "src/msplatform/execution/resources/run_artifact_support.ps1"
        policy = file_record(fixture.capacity, "required_evidence")
        family_path = fixture.root / "family.json"
        family_path.write_text('{"role":"test-bound-family"}', encoding="utf-8")
        family = file_record(family_path, "required_evidence")
        linked_path = fixture.root / "linked.json"
        linked_path.write_text('{"role":"test-bound-bootstrap-linkage"}', encoding="utf-8")
        linked = file_record(linked_path, "required_evidence")
        input_names = (
            "frozenCondition", "frozenContext", "conditionContract", "ConditionWorkpointStatePath",
            "frozenOaComponentContract", "CompositionPlanPath", "frozenRecoveryPolicy", "frozenContract",
            "frozenProposal", "frozenInitialManifest", "controllerSource", "controllerStateSource",
            "controllerTransportSource", "workflowSource", "checkpointSource", "frozenContinuationManifest",
            "frozenContinuationSummary", "frozenSeedManifest", "frozenSeedMaterialization",
            "sourceDefinition", "compositionPlan",
        )

        def configure(session, source, workpoint):
            session.add_input("native_family_manifest", family)
            session.add_input("managed_bootstrap_linkage", linked)
            session.run_process("software_fixture", executable=context.python_executable,
                arguments=["-c", "pass"], role="GATE", stage="software_tests", limits=None)
            creation = []
            for name in input_names:
                path = session.declare_file(session.input_dir / (name + ".json"), "required_evidence")
                path.write_text(json.dumps({"input": name}), encoding="utf-8")
                creation.append(f'\u0024{name}=Join-Path \u0024root "{path.name}"')
            # Other switches deliberately off; the workpoint does consume its
            # original continuation. Keep an existing controlled payload value.
            ps = fixture.root / (source.stem + "_probe.ps1")
            ps.write_text(
                "param($config,$support,$nativeFamilyPath)\n"
                "Set-StrictMode -Version Latest\n$ErrorActionPreference='Stop'\n. $support\n"
                "$package=@{run_config=$config};$root=Split-Path -Parent $config;"
                "$root=Join-Path $root 'inputs';$nativeFamilyManifest=@{path=$nativeFamilyPath}\n"
                "$k=3.0;$acceleratorY=7.0;$LocalScopePath='';$bootstrapPath=$null;"
                "$mirrorVoltageVariation=$null;$frozenResumeChildManifest=$null;$frozenResumeParentManifest=$null;"
                "$staticFieldMode=$false;$frozenCompletedProviderManifest=$null;"
                "$nativeRecoveryProblem=@{key='current-exact-family'};$seedProjection=$null\n"
                "$localScope=$null;$oaComponentContractFrozen=$null;$PrismControllerPolicyPath='';"
                "$AcceleratorGeometryProfileId='oa';$TrajectoryStepScaleOverride=$null;"
                "$AcceleratorYAnchorMm=7.0;$sourceYOffsetMm=0.125;"
                "$CompletedTe1WorkpointReclosureRunPath='';$ReclosedRootScreeningRunPath='';"
                "$ReclosedResponseScreeningRunPath='';$FinalScreeningRunPath=''\n"
                + "\n".join(creation) + "\n" + _configuration_block(source, workpoint=workpoint),
                encoding="utf-8",
            )
            result = subprocess.run([pwsh, "-NoProfile", "-NonInteractive", "-File", str(ps),
                                     str(session.run_config), str(write_json), str(family_path)],
                                    cwd=fixture.root, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stderr)
            # Fixture helpers authored files for both branches; leave only those
            # the real selected branch now actually declared into its config.
            config = json.loads(session.run_config.read_bytes())
            consumed = set(config["inputs"].values())
            for name in input_names:
                path = session.input_dir / (name + ".json")
                if str(path) not in consumed:
                    path.unlink()
            return fixture._result()

        with ExitStack() as stack:
            stack.enter_context(patch.dict(os.environ, {"MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN": ""}))
            stack.enter_context(patch.object(owner, "path_capacity", return_value={"legacy_windows_compatible": True}))
            stack.enter_context(patch.object(processes, "_invoke_native_artifact_owner", side_effect=fixture._bridge))
            if os.name != "nt":
                stack.enter_context(patch.object(native_source_guard, "guarded_file_identity", store_fixtures._hold_bytes))
            stack.enter_context(owner.standalone_native_store(store, task_key="configuration-custody", budget=4*1024**2))
            asset = store.new_work()
            (asset / "sentinel.txt").write_text("held", encoding="utf-8")
            claim, _ = stack.enter_context(store.claim_token(store.put_asset("fixture", "config-custody", asset)))
            stack.enter_context(protect_native_source_claims(store, (claim,)))
            for stem, mode in (("mr_condition", "mr_condition"),
                               ("mr_workpoint_iteration", "downstream_fixed_grid_workpoint_iteration"),
                               ("mr_workpoint_assessment", "mr_workpoint_assessment")):
                with self.subTest(stage=stem):
                    is_workpoint = stem == "mr_workpoint_iteration"
                    result = owner.run_managed_stage(context, artifact_store=store,
                        descriptor=dict(project="multi_reflection_tof", mode=mode, software=[]),
                        run_id=f"20261207_000000__test__python__{stem.replace('_', '-')}",
                        payload={"prebound_owner_payload": {"role": "preserve"}},
                        committed_new_bytes=128*1024, commitment_inputs=[policy],
                        retention={"policy_version": 1, "class": "compact", "reason": None},
                        expected_operation_ids=["software_fixture"], operation_dependencies={},
                        action=lambda session: configure(session, source_dir/(stem+".ps1"), is_workpoint),
                        action_record=file_record(Path(__file__).resolve(), "required_evidence"),
                        completion_api=no_particle_batch_completion_api)
                    with ExitStack() as held:
                        rec, manifest, config, _, hold = enter_native_stage(held, store, result["manifest"],
                                                                          mode=mode, ready=True)
                        host_root = Path(rec["path"]).parent
                        self.assertEqual(config["parameters"]["prebound_owner_payload"], {"role": "preserve"})
                        if stem == "mr_workpoint_assessment":
                            self.assertEqual(config["parameters"]["accelerator_source_y_offset_mm"], 0.125)
                            source_names = ("bunch_source_definition", "composition_plan")
                        elif is_workpoint:
                            self.assertEqual(config["parameters"]["execution"], "real_single_center_child_flights")
                            source_names = ("contract", "initial_workpoint_manifest", "parent_continuation_run_manifest")
                        else:
                            self.assertEqual(config["parameters"]["execution"], "strict_serial_existing_runners")
                            source_names = ("condition_contract", "condition_workpoint_handoff")
                        for name, old in (("native_family_manifest", family), ("managed_bootstrap_linkage", linked)):
                            self.assertTrue(same_stage_record(manifest["inputs"][name], old))
                            verify_run_manifest(Path(rec["path"]), require_status="success",
                                require_project="multi_reflection_tof", require_mode=mode,
                                consumer_projection_id=("mr_workpoint_native_family_resume_v1"
                                    if name == "native_family_manifest" and is_workpoint else "test_bound_source"),
                                consumed_inputs=((name, Path(old["path"])),), retention_api=retention_api)
                        for name in source_names:
                            mr_condition_resume._input(manifest, hold, config, name, host_root)


    def test_late_action_writes_keep_owner_inputs_before_worker_returns(self):
        pwsh = os.environ.get("MSPLATFORM_TEST_PWSH") or shutil.which("pwsh")
        if not pwsh:
            self.skipTest("requires PowerShell 7")
        temporary = TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        root = Path(__file__).resolve().parents[4]
        resources = root / "src/msplatform/applications/resources"
        support = root / "src/msplatform/execution/resources/run_artifact_support.ps1"
        cases = (
            ("mr_theory_action", "$configuration", "parent_mirror_run_manifest", "lifecycle_stage", "exact-k"),
            ("mr_theory_action", "$configuration", "parent_operating_seed_run_manifest", "lifecycle_stage", "stripe"),
            ("mirror_fixed_grid_voltage_correction_action", "$config", "physical_model", "l0_equation_count", 3),
            ("single_center_timestep_convergence_action", "$configuration", "source_run_manifests", "solver_execution", "none"),
            ("freeze_bunch_pulse_schedule_action", "$configuration", "static_pilot_log", "guard_us", 0.25),
        )

        def quote(value):
            return "'" + str(value).replace("'", "''") + "'"

        for index, (stem, variable, input_key, parameter_key, expected) in enumerate(cases):
            with self.subTest(stage=stem, input=input_key):
                base = Path(temporary.name) / str(index)
                base.mkdir()
                config = base / "run_config.json"
                owner_inputs = {"execution_request": "owner-request", "capacity_policy": "owner-policy",
                                "mr_action_inputs": "bound-package"}
                owner_parameters = {"owner_payload": {"kept": True}}
                config.write_text(json.dumps({"inputs": owner_inputs, "parameters": owner_parameters}),
                                  encoding="utf-8")
                document = (resources / (stem + ".ps1")).read_text(encoding="utf-8-sig")
                start = re.search(re.escape(variable) + r"\s*=\s*Get-Content -LiteralPath \$runConfig", document).start()
                end = re.search(r"Write-RunJson -Path \$runConfig[^\n]*", document[start:]).end() + start
                theory = ""
                if stem == "mr_theory_action":
                    choice = "$true" if expected == "exact-k" else "$false"
                    theory = (
                        f"$authorityOnly={'$false' if expected == 'exact-k' else '$true'};"
                        f"$parentInput={quote(input_key)};$parentManifest='bound-parent';$contract='fixture';"
                        f"$inputDir=$packageRoot=$sourceDir={quote(base)};$isExactK={choice};"
                        f"$parameters=@{{lifecycle_stage={quote(expected)}}}\n"
                        "function Copy-VerifiedRunInput {param($Source,$Destination) $Source}\n"
                    )
                file = base / "probe.ps1"
                file.write_text(
                    "param([string]$runConfig)\nSet-StrictMode -Version Latest\n$ErrorActionPreference='Stop'\n"
                    f". {quote(support)}\n"
                    "$frozen=@('source-record');$sourceRuns=@('run');$GuardUs=0.25;$PulseOffTimeUs=$null\n"
                    "$coarse=$fixed=$contract='fixture';$nativeL1=$gradientSource=$sourceCorrection=$secantFixed=$null\n"
                    "$frozenSourceManifest=$frozenSourceReceipt=$frozenPilotManifest=$frozenPilotReceipt=$frozenPilotLog='fixture'\n"
                    + theory + document[start:end] + "\nthrow 'intentional later worker failure'\n",
                    encoding="utf-8",
                )
                result = subprocess.run([pwsh, "-NoProfile", "-File", str(file), str(config)],
                                        cwd=base, text=True, capture_output=True, timeout=30, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("intentional later worker failure", result.stderr)
                saved = json.loads(config.read_text(encoding="utf-8-sig"))
                self.assertEqual({key: saved["inputs"].get(key) for key in owner_inputs}, owner_inputs)
                self.assertEqual(saved["parameters"]["owner_payload"], owner_parameters["owner_payload"])
                self.assertIn(input_key, saved["inputs"])
                self.assertEqual(saved["parameters"][parameter_key], expected)
