import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from threading import Thread
import time
import unittest
from unittest.mock import patch


RUNNER = (
    Path(__file__).resolve().parents[4]
    / "src/msplatform/workflows/resources/native_candidate_condition_action.ps1"
)
PROFILE = RUNNER.parents[2] / "components/multi_reflection_tof/config/execution_profiles.json"
STORE_OWNER = RUNNER.parents[1] / "mr_native_condition.py"
CONTINUATION_RUNNER = RUNNER.with_name("two_prism_segmented_continuation_action.ps1")
OA_RELEASE = RUNNER.parents[4] / "src/msplatform/components/multi_reflection_tof/config" / "accelerator_component_release_n100.json"


class NativeCandidateConditionRunnerTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.source = RUNNER.read_text(encoding="utf-8-sig")

    def test_physical_stages_delegate_to_existing_runners_in_order(self) -> None:
        stages = [
            "msplatform.workflows.mr_study_store",
            "msplatform.workflows.oa_focus_component",
            "$safeExitRequest=[ordered]@",
            "MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY",
        ]
        positions = [self.source.index(stage) for stage in stages]
        self.assertEqual(positions, sorted(positions))
        owner = STORE_OWNER.read_text(encoding="utf-8")
        self.assertLess(owner.index("two_prism_segmented_coverage_action.ps1"),
                        owner.index("two_prism_segmented_continuation_action.ps1"))
        self.assertIn("run_downstream_workpoint_iteration.ps1", owner)
        self.assertIn("run_native_candidate_chain.ps1", owner)
        self.assertIn("condition_finalize", owner)
        self.assertIn("Phase-eq'prepare'", self.source)
        self.assertIn("condition_resume", owner)
        self.assertIn("FixedGridRunManifest=$fixedMirrorManifest", self.source)
        self.assertIn("'--release-spec-path',$releaseSpec", self.source)
        self.assertIn("accelerator_safe_exit_only=$true", self.source)
        self.assertNotIn("ContinuationRunManifest=$context", self.source)

    def test_safe_exit_uses_only_the_store_broker_and_actual_receipt(self) -> None:
        self.assertNotIn("Join-Path $workflowResources 'oa_mr.ps1'", self.source)
        self.assertNotIn("runs/$safeExitId/run_manifest.json", self.source)
        self.assertIn("request_path=$safeExitRequestPath;output_path=$safeExitResultPath", self.source)
        self.assertIn("$safeExitResult.manifest.path", self.source)
        self.assertIn("$safeExitResult.run_directory", self.source)
        self.assertIn("safeExitManifest=$safeExitManifest;safeExitRun=$safeExitRun", self.source)
        self.assertIn("accelerator_safe_exit_run_directory=$safeExitRun", self.source)
        self.assertIn("Safe-exit Store manifest identity or terminal status differs.", self.source)
        owner = STORE_OWNER.read_text(encoding="utf-8")
        self.assertIn("operation_id='condition_prepare'", owner)
        self.assertIn("source_records=source_records, oa_mr_broker=True", owner)
        self.assertNotIn("legacy_science_artifact_root", owner)

    def test_condition_contract_changes_only_k_and_accelerator_y(self) -> None:
        self.assertIn("$contract.nominal.target_drift_period_ratio=$k", self.source)
        self.assertIn("$contract.accelerator.focus_y_anchor.project_y_mm=$acceleratorY", self.source)
        self.assertIn("condition_contract.json", self.source)
        self.assertNotIn("Set-Content -LiteralPath $baseContract", self.source)

    def test_exact_k_oa_provider_uses_repository_release_and_published_offset(self) -> None:
        self.assertIn("selected_exact_K_slow_energy_per_charge_v", self.source)
        self.assertIn("oa_base_release_spec_path", self.source)
        self.assertIn("$release.sampling.kinetic_energy.center_ev=$slowEnergy*[math]::Abs($charge)", self.source)
        self.assertIn("$release.sampling.nominal_direction=@(0.0,1.0,0.0)", self.source)
        self.assertIn("$release.sampling.angular_full_width_deg=0.0", self.source)
        self.assertIn("accepted_release", self.source)
        self.assertIn("provider_exit_energy_acceptance", self.source)
        self.assertIn("$energyAcceptance.passed-ne$true", self.source)
        self.assertIn("maximum_exit_transverse_energy_error_per_charge_v", self.source)
        self.assertIn("maximum_exit_transverse_velocity_bias_mm_per_us", self.source)
        self.assertIn("transverse_velocity_bias_passed", self.source)
        self.assertIn("center_particle.transverse_energy_passed-ne$true", self.source)
        self.assertIn("cohort.transverse_energy_passed-ne$true", self.source)
        self.assertIn("required_source_y_offset_from_accelerator_axis_mm", self.source)
        self.assertIn("$sourceDefinitionData.source_y_offset_mm=$sourceYOffset", self.source)
        self.assertIn(
            "$sourceDefinitionData.kinetic_energy_center_ev=$slowEnergy*[math]::Abs($charge)",
            self.source,
        )
        self.assertIn("$sourceDefinitionData.nominal_direction_workbench=@(0.0,1.0,0.0)", self.source)
        self.assertIn("$sourceDefinitionData.angular_full_width_deg=0.0", self.source)
        self.assertIn("SourceDefinitionPath=$conditionSourceDefinition", self.source)

    def test_oa_release_geometry_matches_the_mr_source_cylinder(self) -> None:
        release = json.loads(OA_RELEASE.read_text(encoding="utf-8"))
        self.assertEqual(release["geometry"]["shape"], "cylinder")
        self.assertEqual(release["geometry"]["axis"], "y")
        self.assertEqual(release["geometry"]["radius_mm"], 0.5)
        self.assertEqual(release["geometry"]["height_mm"], 1.0)
        self.assertEqual(release["sampling"]["nominal_direction"], [0.0, 1.0, 0.0])
        self.assertEqual(release["sampling"]["angular_full_width_deg"], 0.0)
        self.assertIn("OA base release must be the shared y-height 1 mm", self.source)
        self.assertIn("$acceptedGeometry.axis-ne'y'", self.source)
        self.assertIn("OA provider geometry differs from the run-local release spec", self.source)

    def test_provider_reuse_is_explicit_and_k_scoped(self) -> None:
        self.assertIn("[string]$ProviderReusePath=''", self.source)
        self.assertIn("$reuse.K-ne$k", self.source)
        self.assertIn("provider_run_manifest=$providerManifest", self.source)
        self.assertIn("provider_runtime_receipt=$acceleratorReceipt", self.source)

    def test_existing_stripe_and_continuation_reuse_is_optional_and_paired(self) -> None:
        self.assertIn("[string]$StripeReuseRunManifest=''", self.source)
        self.assertIn("[string]$ContinuationReuseRunManifest=''", self.source)
        self.assertIn(
            "StripeReuseRunManifest and ContinuationReuseRunManifest must be supplied together.",
            self.source,
        )
        self.assertIn("function Assert-ReusedStripeAndContinuation", self.source)
        self.assertIn("joint_root_tolerance_reached-ne$true", self.source)
        self.assertIn("target_drift_period_ratio-ne$ExpectedK", self.source)
        self.assertIn("accelerator_y_anchor_mm-ne$ExpectedAcceleratorY", self.source)
        self.assertIn("source_stripe_run_id-ne[string]$stripe.run_id", self.source)
        self.assertIn("if($null-ne$reusedPair)", self.source)
        self.assertIn("$safeExitManifest=$null;$safeExitRun=$null;$coverageManifest=$null", self.source)

    def test_completed_candidate_reuse_is_minimal_and_condition_scoped(self) -> None:
        self.assertIn("[string]$CandidateReuseRunManifest=''", self.source)
        self.assertIn("function Assert-ReusedCandidate", self.source)
        self.assertIn(
            "CandidateReuseRunManifest requires Stripe/Continuation reuse and ProviderReusePath.",
            self.source,
        )
        self.assertIn("native_candidate_end_to_end_chain", self.source)
        self.assertIn("mrtof_native_candidate_end_to_end_chain_summary", self.source)
        self.assertIn("downstream_fixed_grid_workpoint_iteration", self.source)
        self.assertIn("target_drift_period_ratio-ne$ExpectedK", self.source)
        self.assertIn("project_y_mm-ne$ExpectedAcceleratorY", self.source)
        self.assertIn("accelerator_provider_receipt", self.source)
        self.assertIn("source_y_offset_mm-$ExpectedSourceYOffset", self.source)
        self.assertIn("$failureStage='reuse_native_candidate'", self.source)
        self.assertIn("if($CandidateReuseRunManifest)", self.source)

    def test_n1_resume_is_explicit_and_uses_the_existing_workpoint_interface(self) -> None:
        for name in (
            "WorkpointResumeInitialManifest",
            "WorkpointResumeParentCheckpoint",
            "WorkpointResumeSuccessfulChildManifest",
        ):
            self.assertIn(f"[string]${name}=''", self.source)
        self.assertIn(
            "Workpoint resume requires initial manifest, parent checkpoint, and successful child together.",
            self.source,
        )
        self.assertIn(
            "Workpoint resume requires Stripe/Continuation reuse and cannot reuse a completed Candidate.",
            self.source,
        )
        start = self.source.index("if($workpointResumeArguments.Count-eq3){")
        end = self.source.index("$workpointArgs.PythonExe=$python", start)
        resume_branch = self.source[start:end]
        self.assertIn("$workpointArgs.InitialWorkpointManifest=", resume_branch)
        self.assertIn("$workpointArgs.ResumeParentCheckpoint=", resume_branch)
        self.assertIn("$workpointArgs.ResumeSuccessfulChildManifest=", resume_branch)
        resume_only, normal_only = resume_branch.split("}else{", 1)
        self.assertNotIn("NativeRuntimeCheckpoint", resume_only)
        self.assertIn("$workpointArgs.ContinuationRunManifest=$continuationManifest", normal_only)
        self.assertIn("$workpointArgs.NativeRuntimeCheckpoint=$nativeRuntimeCheckpoint", normal_only)

    def test_qualified_n1_reuse_skips_workpoint_iteration_and_enters_candidate(self) -> None:
        self.assertIn("[string]$QualifiedWorkpointRunPath=''", self.source)
        self.assertIn(
            "Qualified workpoint reuse requires Stripe/Continuation reuse and excludes Candidate or checkpoint resume.",
            self.source,
        )
        self.assertIn("$failureStage='reuse_n1_workpoint'", self.source)
        self.assertIn("$workpointRun=(Resolve-Path -LiteralPath $QualifiedWorkpointRunPath).Path", self.source)
        self.assertIn("$workpointHandoff.status-ne'within_tolerance'", self.source)
        self.assertIn("$workpointHandoff.qualification-ne'candidate_bunch_screening_authorized'", self.source)
        self.assertIn("QualifiedWorkpointRunPath=$workpointRun", self.source)

    def test_new_provider_rebinds_only_the_accelerator_before_any_mr_flight(self) -> None:
        rebind = self.source.index("native_system_runtime rebind-accelerator")
        safe_exit = self.source.index("$safeExitRequest=[ordered]@")
        workpoint = self.source.index("$workpointArgs=@{")
        candidate = self.source.index("$candidateArgs=@{")
        self.assertLess(rebind, safe_exit)
        self.assertLess(rebind, workpoint)
        self.assertLess(rebind, candidate)
        self.assertIn("$nativeBundle=$providerBoundBundle", self.source)
        self.assertIn("response_refine_performed=$false", self.source)
        self.assertNotIn("Copy-Item -LiteralPath $accelerator", self.source)

    def test_provider_owns_source_y_offset_without_legacy_offset_gate(self) -> None:
        self.assertIn("$sourceYOffset=[double]$provider.source_y_offset", self.source)
        self.assertNotIn("$legacySourceYOffset", self.source)
        self.assertNotIn("Source-definition y offset differs", self.source)
        self.assertIn("$sourceDefinitionData.source_y_offset_mm=$sourceYOffset", self.source)
        self.assertIn("AcceleratorSourceYOffsetMm=$sourceYOffset", self.source)

    def test_r130_authority_remains_the_mirror_run(self) -> None:
        self.assertIn("fixed_grid_mirror_run_manifest must name run_manifest.json", self.source)
        self.assertIn("mirror_real_field_period_comparison.json", self.source)
        self.assertIn("MirrorRunPath=$mirrorRun;StripeRunPath=$stripeRun", self.source)
        self.assertNotIn("MirrorRunPath=$stripeRun", self.source)

    def test_pair_specific_prism_seed_selection_belongs_to_continuation(self) -> None:
        self.assertNotIn("function Select-ContinuationSeed", self.source)
        self.assertNotIn("both_residual_ranges_enclose_zero", self.source)
        self.assertNotIn("prism_continuation_selection.json", self.source)
        owner = STORE_OWNER.read_text(encoding="utf-8")
        self.assertIn("CoverageRunManifest=coverage['manifest']['path']", owner)
        self.assertIn("ContinuationRunManifest=continuation['manifest']['path']", owner)
        self.assertNotIn("$continuationArgs.ExpectedTopologySignatureSha256", self.source)
        self.assertNotIn("$continuationArgs.InitialP1V", self.source)

    def test_context_cannot_override_pair_identity_or_selected_bracket(self) -> None:
        owner = STORE_OWNER.read_text(encoding="utf-8")
        self.assertIn("Condition context may not override orchestrator argument", owner)
        for name in (
            "FixedMirrorStripeRunManifest",
            "AcceleratorExitRunManifest",
            "ExpectedTopologySignatureSha256",
            "InitialP1V",
            "InitialP2LowerV",
            "InitialP2UpperV",
            "WorkspaceRoot",
            "ArtifactRoot",
        ):
            self.assertIn(f"'{name}'", owner)

    def test_n1_is_qualified_before_candidate_and_parent_publishes_child_lineage(self) -> None:
        self.assertIn("best_physical_workpoint_handoff.json", self.source)
        self.assertIn("QualifiedWorkpointRunPath=$workpointRun", self.source)
        self.assertIn("RetainBaselineGuiWorkbench=$true", self.source)
        self.assertIn("candidate_run_manifest=$candidateManifest", self.source)
        self.assertIn("workflow_outcome=[string]$candidateSummary.workflow_outcome", self.source)

    def test_structured_physical_nonqualification_is_a_campaign_warning(self) -> None:
        self.assertIn("function Complete-PhysicalConditionWarning", self.source)
        self.assertIn(
            "warning_prism_continuation_not_qualified__continue_parameter_scan",
            self.source,
        )
        self.assertIn(
            "warning_n1_workpoint_not_qualified__continue_parameter_scan",
            self.source,
        )
        self.assertIn("workpoint_incomplete_downstream_blocked", self.source)
        self.assertIn("$workpointSummary.external_interruption-eq$false", self.source)
        self.assertIn("failure_stage=$failureStage", self.source)
        self.assertNotIn("Complete-FailedRun", self.source)
        self.assertIn("run_managed_stage", STORE_OWNER.read_text(encoding="utf-8"))

    def test_existing_native_runtime_checkpoint_is_reused_without_pa_materialization(self) -> None:
        self.assertIn("native_runtime_checkpoint_path", self.source)
        self.assertGreaterEqual(
            self.source.count("NativeRuntimeCheckpoint=$nativeRuntimeCheckpoint"), 2
        )
        self.assertIn("$safeExitRequest.native_runtime_checkpoint=$nativeRuntimeCheckpoint", self.source)

    def test_accelerator_runtime_checkpoint_is_passed_only_to_new_provider(self) -> None:
        self.assertIn("[string]$AcceleratorRuntimeCheckpoint=''", self.source)
        self.assertIn(
            "if($AcceleratorRuntimeCheckpoint){$providerArgv+=@('--runtime-checkpoint-path',$AcceleratorRuntimeCheckpoint)}",
            self.source,
        )

    def test_wrapper_does_not_duplicate_scheduler_or_hash_checks(self) -> None:
        self.assertNotIn("Get-FileHash", self.source)
        self.assertNotIn("Start-Job", self.source)
        self.assertNotIn("ForEach-Object -Parallel", self.source)
        self.assertNotIn("Enter-HostExecutionLease", self.source)

    def test_condition_uses_installed_resources_and_forwards_explicit_execution_roots(self) -> None:
        self.assertIn("[Parameter(Mandatory)][string]$WorkspaceRoot", self.source)
        self.assertIn("[Parameter(Mandatory)][string]$ArtifactRoot", self.source)
        self.assertIn("import msplatform;print(Path(msplatform.__file__).resolve().parent)", self.source)
        self.assertIn("$workflowResources=Join-Path $packageRoot 'workflows/resources'", self.source)
        self.assertIn("$simionResources=Join-Path $packageRoot 'backends/simion/resources'", self.source)
        self.assertIn("'--workspace-root',$workspaceRoot,'--store-root',$storeRoot", self.source)
        self.assertIn("'--python-exe',$python", self.source)
        self.assertIn("'--study','dual_stripe_operating_seed'", self.source)
        for name in ("workpointArgs", "candidateArgs"):
            self.assertIn(f"${name}.PythonExe=$python", self.source)
            self.assertIn(f"${name}.WorkspaceRoot=$workspaceRoot", self.source)
            self.assertIn(f"${name}.ArtifactRoot=$artifactRoot", self.source)
        self.assertIn("run_id=$safeExitId;repository_root=$workspaceRoot", self.source)
        self.assertIn("composition_plan_path=$CompositionPlanPath;native_system_runtime_bundle_path=$nativeBundle", self.source)
        self.assertIn("if($LocalScopePath){$safeExitRequest.local_scope_path=$LocalScopePath}", self.source)
        self.assertIn("'--store-root',$storeRoot", self.source)
        self.assertIn("oa_provider_result.json", self.source)
        self.assertNotIn("projects\\orthogonal_accelerator", self.source)
        self.assertNotIn("Resolve-RunArtifactRoot -ArtifactRoot $artifactRoot -OwnerKind assembly", self.source)
        self.assertIn("& $python -I -B -m msplatform.workflows.oa_mr.native_system_runtime", self.source)
        self.assertNotIn(".venv", self.source)
        self.assertNotIn("Join-Path $PSScriptRoot", self.source)
        self.assertNotIn("PYTHONPATH", self.source)

    def test_profile_registers_store_python_cli_directly(self) -> None:
        profile = json.loads(PROFILE.read_text(encoding="utf-8"))["profiles"][0]
        step = profile["steps"][0]
        owner = STORE_OWNER.read_text(encoding="utf-8")
        self.assertEqual(step["shell"], "python")
        self.assertEqual(step["entrypoint"], "src/msplatform/workflows/mr_native_condition.py")
        self.assertIn("condition", step["arguments"])
        self.assertIn("--store-root", step["arguments"])
        self.assertIn("--powershell-exe", step["arguments"])
        self.assertIn("standalone_native_store", owner)
        self.assertIn("recover_managed_native_store_stage", owner)
        self.assertIn("recover_run_publication", owner)

    def test_continuation_runner_supports_auto_and_legacy_explicit_selection(self) -> None:
        continuation = CONTINUATION_RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("$automaticSelection=$explicitSelection.Count-eq0", continuation)
        self.assertIn("'--auto-select-initial-bracket'", continuation)
        self.assertIn("'--expected-topology-signature-sha256'", continuation)
        self.assertIn("Explicit continuation selection requires topology", continuation)


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is required")
class NativeCandidateConditionPreparationTests(unittest.TestCase):
    def test_default_campaign_child_freezes_the_same_plan_and_optional_scope(self) -> None:
        # Execute both production scripts unchanged. Only lifecycle allocation
        # and the first physical stage are substituted: no solver is requested.
        for with_scope in (False, True):
            with self.subTest(with_scope=with_scope), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                repo = root / "repo"
                analysis = repo / "src/msplatform/workflows/resources"
                analysis.mkdir(parents=True)
                shutil.copyfile(RUNNER.with_name("native_candidate_campaign_action.ps1"),
                                analysis / "native_candidate_campaign_action.ps1")
                shutil.copyfile(RUNNER, analysis / RUNNER.name)
                support = repo / "src" / "msplatform" / "execution" / "resources" / "run_artifact_support.ps1"
                support.parent.mkdir(parents=True)
                real_support = RUNNER.parents[4] / "src" / "msplatform" / "execution" / "resources" / support.name
                support.write_text(
                    f". '{real_support.as_posix()}'\n" + r"""
function Resolve-RunArtifactRoot {
  param($ArtifactRoot,$OwnerKind,$OwnerId,$Python)
  return Join-Path $ArtifactRoot (Join-Path $OwnerKind's' $OwnerId)
}
function New-RunPackage {
  param($Python,$RepoRoot,$ArtifactRoot,$RunId,$Project,$Mode,$Software,
    [switch]$RetentionContractEnabled,$RetentionClass,[switch]$CapacityLedgerLifecycleEnabled)
  $run=Join-Path (Join-Path $ArtifactRoot 'runs') $RunId
  $inputs=Join-Path $run 'inputs'
  New-Item -ItemType Directory -Path $inputs -Force|Out-Null
  $config=Join-Path $run 'run_config.json'
  Write-RunJson -Path $config -Value @{run_id=$RunId;project=$Project;mode=$Mode}
  return [pscustomobject]@{input_dir=$inputs;run_config=$config;summary=(Join-Path $run 'summary.json')}
}
function Complete-FailedRun {
  param($Python,$RepoRoot,$RunConfig,$Summary,$SummaryRole,$Reason,$Software,$Status,$FailureStage)
  $config=Get-Content -LiteralPath $RunConfig -Raw|ConvertFrom-Json -AsHashtable
  Write-RunJson -Path (Join-Path (Split-Path -Parent $RunConfig) 'run_manifest.json') -Value @{
    schema_version=2;run_id=$config.run_id;project=$config.project;mode=$config.mode;status=$Status}
  Write-RunJson -Path $Summary -Value @{status=$Status;failure_stage=$FailureStage;reason=$Reason}
}
""",
                    encoding="utf-8",
                )
                stripe_driver = root / "stripe_driver.py"
                stripe_driver.write_text(
                    "import sys\n"
                    f"repo={str(repo)!r}\n"
                    "args=sys.argv[1:]\n"
                    "if '-c' in args:\n"
                    "    from pathlib import Path\n"
                    "    print((Path(repo)/'src/msplatform').as_posix());raise SystemExit(0)\n"
                    "assert 'msplatform.workflows.mr_study_store' in args\n"
                    "sys.stderr.write('PREPARE_BOUNDARY_BEFORE_PHYSICS\\n')\n"
                    "raise SystemExit(7)\n",
                    encoding="utf-8",
                )
                selected_python = root / "selected_python.cmd"
                selected_python.write_text(
                    f"@echo off\r\n\"{sys.executable}\" \"{stripe_driver}\" %*\r\nexit /b %errorlevel%\r\n",
                    encoding="utf-8",
                )
                condition_entry = analysis / "condition_entry.ps1"
                condition_entry.write_text(
                    "param($ConditionPath,$ContextPath,$RunId,$CompositionPlanPath,$LocalScopePath='',$WorkspaceRoot,$PythonExe,$StoreRoot,$ResultPath)\n"
                    f"$arguments=@{{ConditionPath=$ConditionPath;ContextPath=$ContextPath;RunId=$RunId;"
                    f"CompositionPlanPath=$CompositionPlanPath;WorkspaceRoot='{repo.as_posix()}';"
                    f"ArtifactRoot=$StoreRoot;PythonExe='{selected_python.as_posix()}';StoreRoot=$StoreRoot}}\n"
                    "if($LocalScopePath){$arguments.LocalScopePath=$LocalScopePath}\n"
                    "$run=Join-Path $StoreRoot \"components/multi_reflection_tof/runs/$RunId\";$inputs=Join-Path $run 'inputs'\n"
                    "New-Item -ItemType Directory -Path $inputs -Force|Out-Null\n"
                    "$config=Join-Path $run 'run_config.json';$summary=Join-Path $run 'summary.json'\n"
                    "@{run_id=$RunId}|ConvertTo-Json|Set-Content -LiteralPath $config;@{status='checkpoint'}|ConvertTo-Json|Set-Content -LiteralPath $summary\n"
                    "$package=Join-Path $inputs 'package.json';@{run_dir=$run;input_dir=$inputs;run_config=$config;summary=$summary}|ConvertTo-Json|Set-Content -LiteralPath $package\n"
                    "$arguments.PackagePath=$package\n"
                    "try{"
                    f"& (Join-Path $PSScriptRoot '{RUNNER.name}') @arguments"
                    "}catch{"
                    "@{run_id=$RunId;project='multi_reflection_tof';mode='native_candidate_single_condition';status='failed'}|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $run 'run_manifest.json');"
                    "@{run_directory=$run;manifest=@{path=(Join-Path $run 'run_manifest.json')}}|ConvertTo-Json|Set-Content -LiteralPath $ResultPath;throw}\n",
                    encoding="utf-8",
                )
                campaign = root / "campaign.json"
                campaign.write_text(json.dumps([{"K": 25.5, "accelerator_y": -55.0}]), encoding="utf-8")
                contract = root / "contract.json"
                contract.write_text(json.dumps({"nominal": {"target_drift_period_ratio": 1},
                    "accelerator": {"focus_y_anchor": {"project_y_mm": 0}}}), encoding="utf-8")
                mirror = root / "mirror"
                (mirror / "results").mkdir(parents=True)
                for path in (mirror / "run_manifest.json", mirror / "results" / "mirror_real_field_period_comparison.json"):
                    path.write_text("{}", encoding="utf-8")
                context = root / "context.json"
                context.write_text(json.dumps({
                    "schema_version": 2, "role": "mrtof_native_candidate_condition_context",
                    "accelerator_component_contract_path": str(RUNNER.parents[4] / "src/msplatform/components/orthogonal_accelerator/component_contract.json"),
                    "accelerator_geometry_profile_id": "closed_two_zone_compact_mr_axial_r3_gap1_4mm",
                    "contract_path": str(contract),
                    "fixed_grid_mirror_run_manifest": str(mirror / "run_manifest.json"),
                    "geometry_review_run_path": str(root), "native_corridor_bank_run_path": str(root),
                    "native_system_runtime_bundle_path": str(contract), "native_runtime_checkpoint_path": "",
                    "source_definition_path": str(contract), "oa_base_release_spec_path": str(contract),
                    "oa_request_path": str(contract),
                }), encoding="utf-8")
                plan, scope = root / "plan.json", root / "scope.json"
                plan.write_bytes(b'{"fixture": "explicit parent plan"}\n')
                scope.write_bytes(b'{"fixture": "explicit local scope"}\n')
                checkpoint = root / "checkpoint.json"
                campaign_package = root / "campaign_package.json"
                campaign_package.write_text("{}", encoding="utf-8")
                (root / "store").mkdir()
                command = ["pwsh", "-NoProfile", "-NonInteractive", "-File",
                    str(analysis / "native_candidate_campaign_action.ps1"),
                    "-StoreRoot", str(root / "store"), "-PackagePath", str(campaign_package),
                    "-CampaignPath", str(campaign), "-CheckpointPath", str(checkpoint),
                    "-ConditionContextPath", str(context), "-CompositionPlanPath", str(plan),
                    "-ConditionRunnerPath", str(condition_entry),
                    "-WorkspaceRoot", str(repo),
                    "-PythonExe", str(selected_python),
                    "-CampaignStamp", "20261028_000000"]
                if with_scope:
                    command.extend(["-LocalScopePath", str(scope)])
                result = subprocess.run(command, cwd=repo, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=60, check=False)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Condition run terminated with status failed", result.stdout + result.stderr)
                state = json.loads(checkpoint.read_text(encoding="utf-8-sig"))
                self.assertEqual(state["conditions"][0]["terminal_state"], "failed")
                run = Path(state["conditions"][0]["run_manifest"]).parent
                config = json.loads((run / "run_config.json").read_text(encoding="utf-8-sig"))
                summary = json.loads((run / "summary.json").read_text(encoding="utf-8-sig"))
                self.assertEqual(summary["failure_stage"], "fixed_grid_stripe_seed")
                self.assertEqual(summary["reason"], "Store-owned dual-Stripe seed failed.")
                self.assertIn("PREPARE_BOUNDARY_BEFORE_PHYSICS", result.stdout + result.stderr)
                for key, source in (("composition_plan", plan), ("local_scope", scope)):
                    if key == "local_scope" and not with_scope:
                        self.assertIsNone(state[key])
                        self.assertNotIn(key, config["inputs"])
                        continue
                    frozen = Path(config["inputs"][key])
                    self.assertEqual(frozen.parent, run / "inputs")
                    self.assertEqual(frozen.read_bytes(), source.read_bytes())
                    self.assertEqual(frozen.read_bytes(), Path(state[key]["path"]).read_bytes())
                frozen_contract = json.loads(Path(config["inputs"]["condition_contract"]).read_text(encoding="utf-8-sig"))
                self.assertEqual(frozen_contract["nominal"]["target_drift_period_ratio"], 25.5)
                self.assertEqual(frozen_contract["accelerator"]["focus_y_anchor"]["project_y_mm"], -55.0)

    def test_new_oa_provider_and_real_phased_prism_handoff(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            repo = root / "repo"
            resources = repo / "src/msplatform/workflows/resources"
            provider_resources = repo / "src/msplatform/backends/simion/resources"
            resources.mkdir(parents=True)
            provider_resources.mkdir(parents=True)
            condition_runner = resources / RUNNER.name
            shutil.copyfile(RUNNER, condition_runner)
            real_support = RUNNER.parents[4] / "src/msplatform/execution/resources/run_artifact_support.ps1"
            support = repo / "src/msplatform/execution/resources" / real_support.name
            support.parent.mkdir(parents=True)
            support.write_text(
                f". '{real_support.as_posix()}'\n" + r"""
function Resolve-RunArtifactRoot {
  param($ArtifactRoot,$OwnerKind,$OwnerId,$Python)
  return Join-Path $ArtifactRoot (Join-Path $OwnerKind's' $OwnerId)
}
function New-RunPackage {
  param($Python,$RepoRoot,$ArtifactRoot,$RunId,$Project,$Mode,$Software,
    [switch]$RetentionContractEnabled,$RetentionClass,[switch]$CapacityLedgerLifecycleEnabled)
  $run=Join-Path (Join-Path $ArtifactRoot 'runs') $RunId
  $inputs=Join-Path $run 'inputs'
  New-Item -ItemType Directory -Path $inputs -Force|Out-Null
  $config=Join-Path $run 'run_config.json'
  Write-RunJson -Path $config -Value @{run_id=$RunId;project=$Project;mode=$Mode}
  return [pscustomobject]@{input_dir=$inputs;run_config=$config;summary=(Join-Path $run 'summary.json')}
}
function Complete-FailedRun {
  param($Python,$RepoRoot,$RunConfig,$Summary,$SummaryRole,$Reason,$Software,$Status,$FailureStage)
  Write-RunJson -Path $Summary -Value @{status=$Status;failure_stage=$FailureStage;reason=$Reason}
}
""",
                encoding="utf-8",
            )
            (resources / "oa_mr.ps1").write_text("throw 'RETIRED_DIRECT_SAFE_EXIT_CALL'\n", encoding="utf-8")
            stripe_transport = root / "stripe_transport.json"
            receipt = {
                "role": "orthogonal_accelerator_mrtof_runtime_receipt",
                "status": "published_standalone_response_bank",
                "mrtof_projection": {
                    "accepted_release": {
                        "slow_energy_center_per_charge_v": 5.0,
                        "slow_energy_full_width_per_charge_v": 0.2,
                        "mass_th": 524.0,
                        "charge_e": 1,
                        "nominal_direction": [0.0, 1.0, 0.0],
                        "angular_full_width_deg": 0.0,
                        "geometry": {
                            "shape": "cylinder", "axis": "y", "radius_mm": 0.5,
                            "height_mm": 1.0, "center_mm": [0.0, 0.0, 0.0],
                        },
                    },
                    "required_source_y_offset_from_accelerator_axis_mm": -1.0,
                    "provider_exit_energy_acceptance": {
                        "passed": True,
                        "tolerances": {
                            "maximum_exit_transverse_energy_error_per_charge_v": 0.0,
                            "maximum_exit_transverse_velocity_bias_mm_per_us": 0.0,
                        },
                        "center_particle": {
                            "transverse_energy_passed": True,
                            "transverse_velocity_bias_passed": True,
                        },
                        "cohort": {
                            "transverse_energy_passed": True,
                            "transverse_velocity_bias_passed": True,
                        },
                    },
                },
            }
            provider_driver = root / "provider_driver.py"
            provider_driver.write_text(
                "import json,sys\nfrom pathlib import Path\n"
                f"root=Path({str(root)!r});repo=Path({str(repo)!r});run_inputs=root/'artifacts/components/multi_reflection_tof/runs/20261125_000000__analysis__python__condition/inputs'\n"
                "args=sys.argv[1:]\n"
                "if '-c' in args:\n"
                "    if run_inputs.is_dir(): (run_inputs/'native_system_runtime_bundle.json').write_text('{}')\n"
                "    print((repo/'src/msplatform').as_posix());raise SystemExit(0)\n"
                "if 'msplatform.workflows.oa_mr.native_system_runtime' in args:\n"
                "    output=Path(args[args.index('--bundle-output')+1]);output.write_text('{}');raise SystemExit(0)\n"
                "if 'msplatform.workflows.mr_study_store' in args:\n"
                "    request=json.loads(Path(args[args.index('--request')+1]).read_text())\n"
                "    run=root/'artifacts/components/multi_reflection_tof/runs'/request['run_id']\n"
                "    run.mkdir(parents=True,exist_ok=True)\n"
                "    (run/'run_manifest.json').write_text('{}')\n"
                "    (run/'summary.json').write_text(json.dumps({'selected_seed':{'selected_exact_K_slow_energy_per_charge_v':5.0}}))\n"
                "    (root/'stripe_transport.json').write_text(json.dumps({'workspace':args[args.index('--workspace')+1],'store':args[args.index('--store-root')+1],'powershell':args[args.index('--powershell-exe')+1]}))\n"
                "    (Path(args[args.index('--output')+1])).write_text(json.dumps({'manifest':{'path':str(run/'run_manifest.json')}}));raise SystemExit(0)\n"
                "assert 'msplatform.workflows.oa_focus_component' in args\n"
                "def option(name): return args[args.index(name)+1]\n"
                "run=root/'artifacts/components/orthogonal_accelerator/runs'/option('--run-id')\n"
                "(run/'results').mkdir(parents=True,exist_ok=True)\n"
                "(run/'run_manifest.json').write_text(json.dumps({'project':'orthogonal_accelerator','mode':'component_focus_workflow','status':'success','run_id':option('--run-id')}),encoding='utf8')\n"
                f"(run/'results/mrtof_runtime_receipt.json').write_text(json.dumps({receipt!r}),encoding='utf8')\n"
                "(run/'transport.json').write_text(json.dumps({'workspace':option('--workspace-root'),'store':option('--store-root'),'powershell':option('--powershell-exe')}),encoding='utf8')\n"
                "(Path(option('--receipt-path'))).write_text(json.dumps({'run_directory':str(run),'manifest':{'path':str(run/'run_manifest.json')}}),encoding='utf8')\n",
                encoding="utf-8",
            )
            run_id = "20261125_000000__analysis__python__condition"
            run = root / "artifacts/components/multi_reflection_tof/runs" / run_id
            run_inputs = run / "inputs"
            run_results = run / "results"
            run_results.mkdir(parents=True)
            run_inputs.mkdir(parents=True)
            run_config = run / "run_config.json"
            run_config.write_text(json.dumps({"run_id": run_id}), encoding="utf-8")
            (run / "summary.json").write_text('{"status":"checkpoint"}', encoding="utf-8")
            package = run_inputs / "package.json"
            package.write_text(json.dumps({"run_dir": str(run), "input_dir": str(run_inputs),
                "result_dir": str(run_results), "run_config": str(run_config),
                "summary": str(run / "summary.json")}), encoding="utf-8")
            (root / "store").mkdir()
            selected_python = root / "selected_python.cmd"
            selected_python.write_text(
                f"@echo off\r\n\"{sys.executable}\" \"{provider_driver}\" %*\r\nexit /b %errorlevel%\r\n",
                encoding="utf-8",
            )
            contract = root / "contract.json"
            contract.write_text(json.dumps({
                "nominal": {"target_drift_period_ratio": 1},
                "accelerator": {"focus_y_anchor": {"project_y_mm": 0}},
            }), encoding="utf-8")
            release = root / "release.json"
            release.write_text(json.dumps({'schema_version': 2,
                "role": 'repository_particle_release',
                "species": {'species_kind': 'ion', "charge_state": 1, "mass_amu": 524.0},
                "sampling": {
                    "kinetic_energy": {"center_ev": 1.0, "full_width_ev": 0.2},
                    "nominal_direction": [0.0, 1.0, 0.0], "angular_full_width_deg": 0.0,
                },
                "geometry": {
                    "shape": "cylinder", "axis": "y", "radius_mm": 0.5,
                    "height_mm": 1.0, "center_mm": [0.0, 0.0, 0.0],
                },
            }), encoding="utf-8")
            mirror = root / "mirror"
            (mirror / "results").mkdir(parents=True)
            (mirror / "run_manifest.json").write_text("{}", encoding="utf-8")
            (mirror / "results/mirror_real_field_period_comparison.json").write_text("{}", encoding="utf-8")
            context = root / "context.json"
            context.write_text(json.dumps({
                "schema_version": 2, "role": "mrtof_native_candidate_condition_context",
                "accelerator_component_contract_path": str(contract),
                "accelerator_geometry_profile_id": "closed_two_zone_compact_mr_axial_r3_gap1_4mm",
                "contract_path": str(contract),
                "fixed_grid_mirror_run_manifest": str(mirror / "run_manifest.json"),
                "geometry_review_run_path": str(root), "native_corridor_bank_run_path": str(root),
                "native_system_runtime_bundle_path": str(contract), "native_runtime_checkpoint_path": "",
                "source_definition_path": str(contract), "oa_base_release_spec_path": str(release),
                "oa_request_path": str(contract),
                "accelerator_safe_exit": {"prism_1_placeholder_v": 0.0, "prism_2_placeholder_v": 0.0},
            }), encoding="utf-8")
            condition = root / "condition.json"
            condition.write_text(json.dumps({
                "schema_version": 1, "role": "mrtof_native_candidate_campaign_condition",
                "K": 25.5, "accelerator_y": -55.0,
            }), encoding="utf-8")
            plan = root / "plan.json"
            plan.write_text("{}", encoding="utf-8")
            (root / "results").mkdir()
            (root / "results/pa_family_cache_publication.json").write_text(json.dumps({
                "cache_key": "fixture-cache", "generation_sha256": "fixture-generation",
            }), encoding="utf-8")
            state_path = run_inputs / "prism-handoff.json"
            phase_arguments = [
                "-ConditionPath", str(condition), "-ContextPath", str(context), "-RunId", run_id,
                "-WorkspaceRoot", str(repo), "-ArtifactRoot", str(root / "unneeded-legacy"),
                "-PythonExe", str(selected_python), "-CompositionPlanPath", str(plan),
                "-StoreRoot", str(root / "store"), "-PackagePath", str(package),
            ]
            broker_directory = root / "broker"
            broker_directory.mkdir()
            safe_exit_id = "20261125_000000__sim__simion__mrtof-condition-safe-exit"
            safe_exit_run = root / "store/assets/native_stage/fixture-safe-exit/runs" / safe_exit_id

            def invoke_prepare(outcome="success", state=state_path):
                for stale in broker_directory.glob("*.request.json"):
                    stale.unlink()
                (run_results / (safe_exit_id + "_oa_mr_store_result.json")).unlink(missing_ok=True)
                def serve_request():
                    deadline = time.monotonic() + 30
                    while time.monotonic() < deadline:
                        requests = list(broker_directory.glob("*.request.json"))
                        if requests:
                            break
                        time.sleep(0.01)
                    else:
                        raise TimeoutError("safe-exit did not use its Store broker")
                    envelope = json.loads(requests[0].read_text(encoding="utf-8-sig"))
                    request = json.loads(Path(envelope["request_path"]).read_text(encoding="utf-8-sig"))
                    result = {"status": "success", "run_id": request["run_id"]}
                    if outcome != "missing_receipt":
                        manifest_run = (root / "foreign-store/runs" / safe_exit_id if outcome == "wrong_store"
                            else safe_exit_run if outcome == "success"
                            else root / "store/assets/native_stage" / ("fixture-" + outcome) / "runs" / safe_exit_id)
                        if outcome != "missing_manifest":
                            manifest_run.mkdir(parents=True, exist_ok=True)
                            manifest = dict(run_id=safe_exit_id, project="instrument_assembly",
                                mode="oa_mr", status="success")
                            if outcome == "tampered_manifest":
                                manifest["run_id"] = "tampered-run"
                            (manifest_run / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
                        result.update(manifest={"path": str(manifest_run / "run_manifest.json")},
                            run_directory=str(root / "store" if outcome == "wrong_run_directory" else manifest_run))
                    if outcome == "failed":
                        result = {"status": "failed", "run_id": request["run_id"],
                            "error": {"message": "INERT_SAFE_EXIT_FAILURE"}}
                    elif outcome == "wrong_run":
                        result["run_id"] = "wrong-run"
                    Path(envelope["output_path"]).write_text(json.dumps(result), encoding="utf-8")

                broker = Thread(target=serve_request, daemon=True)
                broker.start()
                completed = subprocess.run(
                    ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(condition_runner),
                     *phase_arguments, "-Phase", "prepare", "-ConditionStatePath", str(state)],
                    cwd=root, env=dict(os.environ, MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY=str(broker_directory)),
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                    timeout=60, check=False,
                )
                broker.join(30)
                self.assertFalse(broker.is_alive())
                return completed

            result = invoke_prepare()
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr
                + (run / "summary.json").read_text(encoding="utf-8-sig"))
            state = json.loads(state_path.read_text(encoding="utf-8-sig"))
            safe_exit_manifest = Path(state["safeExitManifest"])
            self.assertEqual(safe_exit_manifest, safe_exit_run / "run_manifest.json")
            self.assertEqual(Path(state["safeExitRun"]), safe_exit_run)
            self.assertTrue(safe_exit_manifest.is_file())
            safe_exit_request = json.loads((run_inputs / (safe_exit_id + "_oa_mr_request.json")).read_text(encoding="utf-8-sig"))
            self.assertEqual(safe_exit_request["run_id"], safe_exit_id)
            self.assertTrue(safe_exit_request["accelerator_safe_exit_only"])
            self.assertNotIn("legacy_artifact_root", safe_exit_request)
            coverage_run = root / "store/assets/native_stage/fixture-coverage/runs/coverage"
            continuation_run = root / "store/assets/native_stage/fixture-continuation/runs/continuation"
            coverage_run.mkdir(parents=True)
            continuation_run.mkdir(parents=True)
            (coverage_run / "run_manifest.json").write_text("{}", encoding="utf-8")
            (continuation_run / "run_manifest.json").write_text("{}", encoding="utf-8")
            (continuation_run / "summary.json").write_text(json.dumps({
                "role": "mrtof_two_prism_segmented_voltage_branch_continuation",
                "status": "continuation_complete",
                "continuation": {"joint_root_tolerance_reached": False, "joint_root_candidates": []},
            }), encoding="utf-8")
            resumed = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(condition_runner),
                 *phase_arguments, "-Phase", "resume", "-ConditionStatePath", str(state_path),
                 "-CoverageRunManifest", str(coverage_run / "run_manifest.json"),
                 "-ContinuationRunManifest", str(continuation_run / "run_manifest.json")],
                cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=60, check=False,
            )
            self.assertEqual(resumed.returncode, 0, resumed.stdout + resumed.stderr)
            summary = json.loads((
                root / "artifacts/components/multi_reflection_tof/runs" / run_id / "summary.json"
            ).read_text(encoding="utf-8-sig"))
            self.assertEqual(summary["status"], "success")
            self.assertEqual(summary["workflow_outcome"],
                "warning_prism_continuation_not_qualified__continue_parameter_scan")
            self.assertEqual(summary["accelerator_safe_exit_run_directory"], str(safe_exit_run))
            self.assertEqual(summary["child_run_manifests"], {
                "stripe": state["stripeManifest"], "accelerator_safe_exit": str(safe_exit_manifest),
                "coverage": str(coverage_run / "run_manifest.json"),
                "continuation": str(continuation_run / "run_manifest.json"),
            })
            candidate_run = root / "store/assets/native_stage/fixture-candidate/runs/candidate"
            candidate_run.mkdir(parents=True)
            candidate_manifest = candidate_run / "run_manifest.json"
            candidate_manifest.write_text("{}", encoding="utf-8")
            candidate_state = run_inputs / "candidate-handoff.json"
            candidate_state.write_text(json.dumps({
                "providerManifest": state["providerManifest"], "acceleratorReceipt": state["acceleratorReceipt"],
                "provider": state["provider"], "slowEnergy": state["slowEnergy"],
                "sourceYOffset": state["sourceYOffset"], "k": 25.5, "acceleratorY": -55.0,
                "stripeManifest": state["stripeManifest"], "safeExitManifest": str(safe_exit_manifest),
                "safeExitRun": str(safe_exit_run), "coverageManifest": str(coverage_run / "run_manifest.json"),
                "continuationManifest": str(continuation_run / "run_manifest.json"),
                "workpointManifest": str(plan),
                "candidate_manifest": {"path": str(candidate_manifest)},
                "candidate_summary": {"status": "success", "workflow_outcome": "within_tolerance"},
            }), encoding="utf-8")
            finalized = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-File", str(condition_runner),
                 *phase_arguments, "-Phase", "finalize", "-ConditionCandidateStatePath", str(candidate_state)],
                cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace",
                timeout=60, check=False,
            )
            self.assertEqual(finalized.returncode, 0, finalized.stdout + finalized.stderr)
            final_summary = json.loads((run / "summary.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(final_summary["workflow_outcome"], "within_tolerance")
            self.assertEqual(final_summary["candidate_run_manifest"], str(candidate_manifest))
            self.assertEqual(final_summary["accelerator_safe_exit_run_directory"], str(safe_exit_run))
            self.assertTrue((run_inputs / "native_system_runtime_bundle.json").is_file())
            provider_run = root / "artifacts/components/orthogonal_accelerator/runs/20261125_000000__sim__simion__mrtof-condition-oa-provider"
            self.assertTrue((provider_run / "run_manifest.json").is_file())
            transport = json.loads((provider_run / "transport.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(transport, {
                "workspace": str(repo), "store": str(root / "store"),
                "powershell": str(Path(shutil.which("pwsh")).resolve()),
            })
            self.assertEqual(json.loads(stripe_transport.read_text(encoding="utf-8-sig")), transport)
            self.assertFalse((root / "artifacts/projects").exists())
            self.assertFalse((root / "unneeded-legacy").exists())

            for outcome in ("failed", "wrong_run", "wrong_store", "missing_receipt",
                            "missing_manifest", "wrong_run_directory", "tampered_manifest"):
                with self.subTest(outcome=outcome):
                    rejected_state = run_inputs / ("rejected-" + outcome + ".json")
                    rejected = invoke_prepare(outcome, rejected_state)
                    self.assertNotEqual(rejected.returncode, 0, rejected.stdout + rejected.stderr)
                    rejected_summary = json.loads((run / "summary.json").read_text(encoding="utf-8-sig"))
                    self.assertEqual(rejected_summary["failure_stage"], "accelerator_safe_exit")
                    self.assertFalse(rejected_state.exists())
                    self.assertFalse((root / "unneeded-legacy").exists())


class NativeConditionStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        from dataclasses import replace
        from msplatform.execution.run_session import RunSession
        from msplatform.storage import ArtifactStore
        from tests.contracts.test_execution_runtime import NormalOwnerTests

        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        helper = NormalOwnerTests()
        context = helper._context(self.root)
        capacity = self.root / "capacity.json"
        capacity.write_text(json.dumps(helper._policy()), encoding="utf-8")
        stage = dict(limits=dict(wall_clock_seconds=120, transient_run_directory_bytes=16*1024**2,
            process_tree_working_set_bytes=1024**3, minimum_system_available_memory_bytes=1,
            compact_final_retained_bytes=16*1024**2, automatic_retry_count=0),
            artifact_retention=dict(policy_version=1, **{"class": "compact"}))
        policy = self.root / "stages.json"
        policy.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy",
            stages={"mr_native_condition": stage})), encoding="utf-8")
        self.context = replace(context, capacity_policy_path=capacity, stage_policy_path=policy,
            tools={"simion": Path(sys.executable)})
        self.store = ArtifactStore(self.root / "store")
        self.condition = self.root / "condition.json"
        self.condition.write_text(json.dumps({"schema_version": 1,
            "role": "mrtof_native_candidate_campaign_condition", "K": 25.5, "accelerator_y": -55.0}), encoding="utf-8")
        self.context_path = self.root / "context.json"
        self.context_path.write_text(json.dumps({"schema_version": 2,
            "role": "mrtof_native_candidate_condition_context",
            "coverage_arguments": {}, "continuation_arguments": {}}), encoding="utf-8")
        self.plan = self.root / "plan.json"
        self.plan.write_text('{"fixture":"plan"}', encoding="utf-8")
        self.original_process = RunSession.run_process

    def tearDown(self) -> None:
        self.temporary.cleanup()

    def invoke(self, run_id: str, *, failed: bool = False, receipt: Path | None = None):
        from msplatform.workflows.mr_native_condition import run_native_condition

        def transport(session, operation_id, **kwargs):
            status = "failed" if failed else "success"
            summary = dict(schema_version=1, role="mrtof_native_candidate_single_condition_summary",
                status=status, workflow_outcome=None if failed else "within_tolerance", K=25.5,
                accelerator_y_mm=-55.0)
            if failed:
                summary.update(failure_stage="fixed_grid_stripe_seed", reason="INERT_FIRST_PHYSICAL_STAGE")
            code = "import json,pathlib,sys;pathlib.Path(sys.argv[1]).write_text(json.dumps(" + repr(summary) + "),encoding='utf8');sys.exit(" + ("7" if failed else "0") + ")"
            kwargs.update(executable=Path(sys.executable), arguments=["-c", code, str(session.artifact_run_dir/"summary.json")])
            return self.original_process(session, operation_id, **kwargs)

        environment = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN="",
            MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID="", MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE="")
        with patch.dict(os.environ, environment), patch(
                "msplatform.execution.run_session.RunSession.run_process", new=transport):
            return run_native_condition(self.context, artifact_store=self.store,
                condition_path=self.condition, context_path=self.context_path, composition_plan_path=self.plan,
                run_id=run_id, receipt_path=receipt,
                stripe_reuse_run_manifest=self.plan, continuation_reuse_run_manifest=self.plan)

    def test_store_success_cold_read_and_public_recovery(self) -> None:
        from msplatform.workflows.mr_native_condition import recover_native_condition_publication
        result = self.invoke("20261128_010000__test__python__store-condition")
        self.assertEqual(result["status"], "success")
        self.assertEqual(self.store.run_status(result["store_run_id"])["execution_status"], "succeeded")
        self.assertTrue(self.store.inspect_run(result["store_run_id"]).is_dir())
        before = Path(result["manifest"]["path"]).read_bytes()
        recovery = recover_native_condition_publication(store=self.store,
            store_run_id=result["store_run_id"], context=self.context)
        self.assertFalse(recovery["run_recovered"])
        self.assertEqual(Path(result["manifest"]["path"]).read_bytes(), before)

    def test_store_failure_preserves_stage_and_result_receipt(self) -> None:
        receipt = self.root / "condition-result.json"
        result = self.invoke("20261128_010001__test__python__store-condition-failure", failed=True, receipt=receipt)
        self.assertEqual(result["status"], "failed")
        summary = json.loads(Path(result["run_directory"], "summary.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(summary["failure_stage"], "fixed_grid_stripe_seed")
        published = json.loads(receipt.read_text(encoding="utf-8-sig"))
        self.assertTrue(Path(published["manifest"]["path"]).is_file())
        self.assertEqual(self.store.run_status(result["store_run_id"])["execution_status"], "failed")

    def invoke_prism_chain(self, run_id: str, *, fail_continuation: bool = False,
                           fail_candidate: bool = False, fail_workpoint: bool = False,
                           exercise_broker: bool = False, exercise_safe_exit: bool = False,
                           exercise_candidate_workpoint: bool = False,
                           exercise_source: bool = False, exercise_fixed_grid: bool = False,
                           exercise_screening: bool = False, exercise_field: str = '',
                           fail_source: bool = False, fail_screening: bool = False,
                           fail_field: bool = False):
        from msplatform.workflows.mr_native_condition import run_native_condition

        operations = []
        broker_calls = []
        broker_results = {}

        def write_candidate_state(state_path):
            candidate_id = run_id.split("__", 1)[0] + "__sim__simion__mrtof-condition-candidate"
            state_path.write_text(json.dumps({
                "candidate_arguments": {"RunId": candidate_id},
                "providerManifest": str(self.plan), "acceleratorReceipt": str(self.plan),
                "provider": {"exit_energy_acceptance": {}}, "slowEnergy": 5.0, "sourceYOffset": -1.0,
                "k": 25.5, "acceleratorY": -55.0, "stripeManifest": str(self.plan),
                "safeExitManifest": str(self.plan), "safeExitRun": str(self.plan.parent),
                "coverageManifest": str(self.plan),
                "continuationManifest": str(self.plan), "workpointManifest": str(self.plan),
            }), encoding="utf-8")

        def transport(session, operation_id, **kwargs):
            operations.append((session.run_id, operation_id))
            summary_path = session.artifact_run_dir / "summary.json"
            code = "import sys;sys.exit(0)"

            def request_child(kind, operation, child_run_id, arguments=None):
                directory = Path(kwargs["environment"]["MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY"])
                source = session.declare_file(session.input_dir/("fixture_"+operation+"_arguments.json"), "required_evidence")
                output = session.declare_file(session.result_dir/("fixture_"+operation+"_result.json"), "required_evidence")
                source.write_text(json.dumps(arguments or {"RunId": child_run_id}), encoding="utf-8")
                request = directory/("fixture-"+operation+".request.json")
                envelope = {"request_path": str(source), "output_path": str(output)}
                if kind is not None:
                    envelope["kind"] = kind
                request.write_text(json.dumps(envelope), encoding="utf-8")
                deadline = time.monotonic()+60
                while not output.is_file():
                    if time.monotonic() > deadline:
                        raise TimeoutError("inert "+operation+" broker request did not complete")
                    time.sleep(.01)
                value = json.loads(output.read_text(encoding="utf-8-sig"))
                broker_results[operation] = value
                return value

            if operation_id == "condition_prepare":
                state_path = Path(kwargs["arguments"][kwargs["arguments"].index("-ConditionStatePath") + 1])
                safe_exit = self.root / "safe-exit-manifest.json"
                safe_exit.write_text("{}", encoding="utf-8")
                if exercise_safe_exit:
                    child_id = run_id.split("__", 1)[0] + "__sim__simion__mrtof-condition-safe-exit"
                    child = request_child(None, "safe_exit", child_id)
                    if child.get("status") != "success":
                        raise RuntimeError("safe-exit Store child failed")
                    safe_exit = Path(child["manifest"]["path"])
                    if child["run_directory"] != str(safe_exit.parent) or not safe_exit.is_file():
                        raise RuntimeError("safe-exit did not return its actual Store manifest")
                state_path.write_text(json.dumps({
                    "frozenOaComponentContract": str(self.plan), "oaGeometryProfileId": "fixture-profile",
                    "stripeManifest": str(self.plan), "safeExitManifest": str(safe_exit),
                    "conditionContract": str(self.plan),
                }), encoding="utf-8")
            elif operation_id == "condition_resume":
                state_path = Path(kwargs["arguments"][kwargs["arguments"].index("-ConditionWorkpointStatePath") + 1])
                workpoint_id = run_id.split("__", 1)[0] + "__sim__simion__mrtof-condition-n1-workpoint"
                state_path.write_text(json.dumps({
                    "workpoint_arguments": {"RunId": workpoint_id},
                    "coverageManifest": str(self.plan), "continuationManifest": str(self.plan),
                }), encoding="utf-8")
            elif operation_id == "condition_after_workpoint":
                state_path = Path(kwargs["arguments"][kwargs["arguments"].index("-ConditionCandidateStatePath") + 1])
                write_candidate_state(state_path)
            else:
                if exercise_source and operation_id == "candidate_action" and not fail_candidate:
                    directory = Path(kwargs["environment"]["MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY"])
                    source = session.declare_file(session.input_dir/"fixture_source_arguments.json", "required_evidence")
                    output = session.declare_file(session.result_dir/"fixture_source_result.json", "required_evidence")
                    source.write_text(json.dumps({"RunId": "20261128_010010__analysis__python__fixture-source"}), encoding="utf-8")
                    request = directory/"fixture-source.source.request.json"
                    request.write_text(json.dumps({"kind": "source_publication", "request_path": str(source),
                        "output_path": str(output)}), encoding="utf-8")
                    deadline = time.monotonic()+60
                    while not output.is_file():
                        if time.monotonic() > deadline:
                            raise TimeoutError("inert source broker request did not complete")
                        time.sleep(.01)
                if exercise_candidate_workpoint and operation_id == "candidate_action" and not fail_candidate:
                    directory = Path(kwargs["environment"]["MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY"])
                    source = session.declare_file(session.input_dir/"fixture_reclosure_arguments.json", "required_evidence")
                    output = session.declare_file(session.result_dir/"fixture_reclosure_result.json", "required_evidence")
                    source.write_text(json.dumps({"RunId": "20261128_010009__test__python__fixture-reclosure"}), encoding="utf-8")
                    request = directory/"fixture-reclosure.workpoint.request.json"
                    request.write_text(json.dumps({"kind": "workpoint", "request_path": str(source),
                        "output_path": str(output)}), encoding="utf-8")
                    deadline = time.monotonic()+60
                    while not output.is_file():
                        if time.monotonic() > deadline:
                            raise TimeoutError("inert candidate workpoint broker request did not complete")
                        time.sleep(.01)
                    if json.loads(output.read_text(encoding="utf-8-sig")).get("status") != "success":
                        raise RuntimeError("candidate workpoint broker returned failure")
                if exercise_fixed_grid and operation_id == "workpoint_action" and not fail_workpoint:
                    directory = Path(kwargs["environment"]["MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY"])
                    source = session.declare_file(session.input_dir/"fixture_audit_arguments.json", "required_evidence")
                    output = session.declare_file(session.result_dir/"fixture_audit_result.json", "required_evidence")
                    source.write_text(json.dumps({"RunId": "20261128_010011__analysis__python__fixture-audit"}), encoding="utf-8")
                    request = directory/"fixture-audit.fixed-grid.request.json"
                    request.write_text(json.dumps({"kind": "fixed_grid", "request_path": str(source),
                        "output_path": str(output)}), encoding="utf-8")
                    deadline = time.monotonic()+60
                    while not output.is_file():
                        if time.monotonic() > deadline:
                            raise TimeoutError("inert fixed-grid broker request did not complete")
                        time.sleep(.01)
                if exercise_broker and operation_id == "workpoint_action" and not fail_workpoint:
                    directory = Path(kwargs["environment"]["MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY"])
                    source = session.declare_file(session.input_dir/"fixture_oa_request.json", "required_evidence")
                    output = session.declare_file(session.result_dir/"fixture_oa_result.json", "required_evidence")
                    source.write_text("{}", encoding="utf-8")
                    request = directory/"fixture-flight.request.json"
                    request.write_text(json.dumps({"request_path": str(source), "output_path": str(output)}), encoding="utf-8")
                    deadline = time.monotonic()+60
                    while not output.is_file():
                        if time.monotonic() > deadline:
                            raise TimeoutError("inert OA–MR broker request did not complete")
                        time.sleep(.01)
                child_failed = False
                if exercise_screening and operation_id == "screening_action":
                    cohort = request_child(None, "cohort", "fixture-cohort", {})
                    if cohort.get("status") != "success":
                        raise RuntimeError("nested screening cohort failed")
                if exercise_screening and operation_id == "workpoint_action" and not fail_workpoint:
                    child_id = run_id.split("__", 1)[0] + "__sim__simion__fixture-screening"
                    result = request_child("screening", "screening", child_id)
                    child_failed = result.get("status") != "success"
                    if not fail_screening:
                        manifest = Path(result["manifest"]["path"])
                        if result["run_directory"] != str(manifest.parent) or not manifest.is_file():
                            raise RuntimeError("screening did not return its exact Store manifest")
                if exercise_field and operation_id == "candidate_action" and not fail_candidate:
                    child_id = run_id.split("__", 1)[0] + "__test__python__fixture-field"
                    provider_request = session.declare_file(session.input_dir/"fixture_field_request.json", "required_evidence")
                    provider_request.write_text("{}", encoding="utf-8")
                    result = request_child("field_"+exercise_field, "field", child_id,
                        {"RunId": child_id, "RequestPath": str(provider_request), "Approved": True})
                    child_failed = result.get("status") != "success"
                    if not fail_field:
                        config = json.loads((Path(result["run_directory"])/"run_config.json").read_text(encoding="utf-8-sig"))
                        request = json.loads((Path(result["run_directory"])/"inputs/execution_request.json").read_text(encoding="utf-8-sig"))
                        if config["artifact_retention"]["class"] != "solver_review":
                            raise RuntimeError("provider retention was compacted")
                        expected_budget = 123456 if exercise_field == "simion" else 234567
                        if request["capacity"]["committed_new_bytes"] != expected_budget:
                            raise RuntimeError("provider declared budget differs")
                failed = (child_failed
                          or (fail_continuation and operation_id == "continuation_action")
                          or (fail_candidate and operation_id == "candidate_action")
                          or (fail_workpoint and operation_id == "workpoint_action")
                          or (fail_source and operation_id == "source_action")
                          or (fail_screening and operation_id == "screening_action")
                          or (fail_field and operation_id == "field_action"))
                role = {
                    "condition_finalize": "mrtof_native_candidate_single_condition_summary",
                    "coverage_action": "mrtof_two_prism_segmented_voltage_branch_coverage",
                    "continuation_action": "mrtof_two_prism_segmented_voltage_branch_continuation",
                    "candidate_action": "mrtof_native_candidate_end_to_end_chain_summary",
                    "workpoint_action": "mrtof_downstream_workpoint_iteration_summary",
                    "source_action": "mrtof_deterministic_bunch_source_run_summary",
                    "fixed_grid_action": "mrtof_downstream_fixed_grid_workpoint_summary",
                    "screening_action": "mrtof_native_corridor_bunch_screening_summary",
                    "field_action": "mrtof_static_field_provider_summary",
                }[operation_id]
                summary = dict(schema_version=1, role=role,
                    status="failed" if failed else "continuation_complete"
                    if operation_id == "continuation_action" else "success")
                if failed:
                    summary.update(failure_stage=operation_id, reason="INERT_"+operation_id.upper()+"_FAILURE")
                if operation_id == "field_action":
                    payload = session.artifact_run_dir/"simion/field.pa"
                    payload.parent.mkdir(parents=True, exist_ok=True)
                    payload.write_bytes(b"fixture-field")
                    binding = session.artifact_run_dir/"inputs/field_binding.json"
                    binding.write_text("{}", encoding="utf-8")
                    window = session.artifact_run_dir/"windows/window-001"
                    window.mkdir(parents=True, exist_ok=True)
                    (window/"run_manifest.json").write_text('{"status":"success"}', encoding="utf-8")
                    summary["field_binding"] = str(binding)
                if operation_id in {"condition_finalize", "candidate_action"}:
                    summary.update(workflow_outcome="within_tolerance", K=25.5, accelerator_y_mm=-55.0)
                code = ("import json,pathlib,sys;pathlib.Path(sys.argv[1]).write_text(json.dumps("
                        + repr(summary) + "),encoding='utf8');sys.exit(" + ("7" if failed else "0") + ")")
            kwargs.update(executable=Path(sys.executable),
                arguments=(["-c", code] if operation_id in {"condition_prepare", "condition_resume", "condition_after_workpoint"}
                           else ["-c", code, str(summary_path)]))
            return self.original_process(session, operation_id, **kwargs)

        def fake_run_oa_mr(*, context, artifact_store, request_path):
            from msplatform.execution.owner import current_managed_native_store
            scope = current_managed_native_store()
            broker_calls.append(dict(parent_store=scope is not None and scope['store'] is artifact_store,
                request_path=request_path))
            request = json.loads(request_path.read_text(encoding="utf-8-sig"))
            return dict(status='success', run_id=request.get("run_id", request.get("RunId", "fixture-flight")),
                run_directory=str(self.plan.parent), manifest={'path': str(self.plan)})

        environment = dict(MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN="",
            MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID="", MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE="")
        with patch.dict(os.environ, environment), patch(
                "msplatform.execution.run_session.RunSession.run_process", new=transport), patch(
                "msplatform.workflows.oa_mr.store_workflow.run_oa_mr", new=fake_run_oa_mr), patch(
                "msplatform.backends.comsol.corridor_field.compile_request", return_value={
                    "artifact_budget_bytes": 234567,
                    "artifact_retention": {"policy_version": 1, "class": "solver_review", "reason": "fixture"}}), patch(
                "msplatform.backends.simion.native_static_field_provider.compile_request", return_value={
                    "committed_new_bytes": 123456}):
            result = run_native_condition(self.context, artifact_store=self.store,
                condition_path=self.condition, context_path=self.context_path, composition_plan_path=self.plan,
                run_id=run_id)
        self.broker_calls = broker_calls
        self.broker_results = broker_results
        return result, operations

    def test_prism_children_share_condition_parent_and_reopen_idempotently(self) -> None:
        from msplatform.workflows.mr_native_condition import recover_native_condition_publication

        result, operations = self.invoke_prism_chain("20261128_010004__test__python__store-prism-chain")
        self.assertEqual(result["status"], "success")
        self.assertEqual([name for _, name in operations], [
            "condition_prepare", "coverage_action", "continuation_action", "condition_resume",
            "workpoint_action", "condition_after_workpoint", "candidate_action", "condition_finalize"])
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM run_execution").fetchone()[0], 1)
            stages = dict(db.execute("SELECT run_id,asset_id FROM native_run_ids").fetchall())
        self.assertEqual(len(stages), 5)
        for run_id, asset_id in stages.items():
            asset = self.store.asset_status(asset_id)
            self.assertEqual(asset["state"], "ready")
            self.assertTrue((asset["path"] / "runs" / run_id / "run_manifest.json").is_file())
            recovery = recover_native_condition_publication(store=self.store,
                store_run_id=result["store_run_id"], context=self.context, stage_asset_id=asset_id)
            self.assertFalse(recovery["stage_recovered"])
            self.assertFalse(recovery["run_recovered"])

    def test_continuation_failure_stops_resume_and_preserves_failed_child(self) -> None:
        result, operations = self.invoke_prism_chain(
            "20261128_010005__test__python__store-prism-failure", fail_continuation=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual([name for _, name in operations], [
            "condition_prepare", "coverage_action", "continuation_action"])
        self.assertEqual(self.store.run_status(result["store_run_id"])["execution_status"], "failed")
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM run_execution").fetchone()[0], 1)
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010005__analysis__python__mrtof-condition-prism-continuation",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "failed")
        summary = json.loads(Path(result["run_directory"], "summary.json").read_text(encoding="utf-8-sig"))
        self.assertIn("INERT_CONTINUATION_ACTION_FAILURE", summary["reason"])

    def test_candidate_failure_stops_finalize_and_preserves_failed_child(self) -> None:
        run_id = "20261128_010006__test__python__store-candidate-failure"
        result, operations = self.invoke_prism_chain(run_id, fail_candidate=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual([name for _, name in operations], [
            "condition_prepare", "coverage_action", "continuation_action", "condition_resume",
            "workpoint_action", "condition_after_workpoint", "candidate_action"])
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM run_execution").fetchone()[0], 1)
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010006__sim__simion__mrtof-condition-candidate",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "failed")
        summary = json.loads(Path(result["run_directory"], "summary.json").read_text(encoding="utf-8-sig"))
        self.assertEqual(summary["failure_stage"], "native_candidate")
        self.assertIn("INERT_CANDIDATE_ACTION_FAILURE", summary["reason"])

    def test_workpoint_failure_stops_resume_and_candidate(self) -> None:
        result, operations = self.invoke_prism_chain(
            "20261128_010007__test__python__store-workpoint-failure", fail_workpoint=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual([name for _, name in operations], [
            "condition_prepare", "coverage_action", "continuation_action", "condition_resume", "workpoint_action"])
        with self.store._db() as db:
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010007__sim__simion__mrtof-condition-n1-workpoint",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "failed")
        condition = json.loads(Path(result["manifest"]["path"]).read_text(encoding="utf-8-sig"))
        handoff_path = Path(condition["run_config"]["path"]).parent / "inputs/condition_workpoint_handoff.json"
        handoff = json.loads(handoff_path.read_text(encoding="utf-8-sig"))
        failed_manifest = Path(self.store.asset_status(asset_id)["path"]) / "runs" / handoff["workpoint_arguments"]["RunId"] / "run_manifest.json"
        self.assertEqual(Path(handoff["workpoint_manifest"]["path"]), failed_manifest)
        self.assertEqual(handoff["workpoint_manifest"]["sha256"].lower(), hashlib.sha256(failed_manifest.read_bytes()).hexdigest())

    def test_oa_mr_broker_executes_in_parent_store_scope(self) -> None:
        result, operations = self.invoke_prism_chain(
            "20261128_010008__test__python__store-workpoint-broker", exercise_broker=True)
        self.assertEqual(result["status"], "success")
        self.assertIn("workpoint_action", [name for _, name in operations])
        self.assertEqual(len(self.broker_calls), 1)
        self.assertTrue(self.broker_calls[0]["parent_store"])
        self.assertEqual(self.broker_calls[0]["request_path"].name, "fixture_oa_request.json")

    def test_safe_exit_uses_parent_oa_mr_broker_and_returned_manifest(self) -> None:
        result, operations = self.invoke_prism_chain(
            "20261128_010017__test__python__store-safe-exit", exercise_safe_exit=True)
        self.assertEqual(result["status"], "success")
        self.assertEqual(operations[0][1], "condition_prepare")
        self.assertEqual(len(self.broker_calls), 1)
        self.assertTrue(self.broker_calls[0]["parent_store"])
        self.assertEqual(self.broker_calls[0]["request_path"].name, "fixture_safe_exit_arguments.json")
        self.assertEqual(self.broker_results["safe_exit"]["run_id"],
            "20261128_010017__sim__simion__mrtof-condition-safe-exit")

    def test_candidate_reclosure_uses_nested_workpoint_store_stage(self) -> None:
        result, operations = self.invoke_prism_chain(
            "20261128_010009__test__python__store-candidate-reclosure", exercise_candidate_workpoint=True)
        self.assertEqual(result["status"], "success")
        self.assertIn("candidate_action", [name for _, name in operations])
        self.assertIn("20261128_010009__test__python__fixture-reclosure",
            [run_id for run_id, name in operations if name == "workpoint_action"])
        with self.store._db() as db:
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010009__test__python__fixture-reclosure",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "ready")

    def test_source_and_fixed_grid_leaves_use_parent_store(self) -> None:
        source_result, source_operations = self.invoke_prism_chain(
            "20261128_010010__test__python__store-source-leaf", exercise_source=True)
        self.assertEqual(source_result["status"], "success")
        self.assertIn("source_action", [name for _, name in source_operations])
        audit_result, audit_operations = self.invoke_prism_chain(
            "20261128_010011__test__python__store-audit-leaf", exercise_fixed_grid=True)
        self.assertEqual(audit_result["status"], "success")
        self.assertIn("fixed_grid_action", [name for _, name in audit_operations])

    def test_screening_and_cohort_use_nested_store_manifests(self) -> None:
        from msplatform.workflows.mr_native_condition import recover_native_condition_publication

        result, operations = self.invoke_prism_chain(
            "20261128_010012__test__python__store-screening", exercise_screening=True)
        self.assertEqual(result["status"], "success")
        self.assertIn("screening_action", [name for _, name in operations])
        self.assertEqual(self.broker_results["cohort"]["status"], "success")
        screening = self.broker_results["screening"]
        self.assertEqual(Path(screening["manifest"]["path"]).parent, Path(screening["run_directory"]))
        with self.store._db() as db:
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010012__sim__simion__fixture-screening",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "ready")
        recovered = recover_native_condition_publication(store=self.store,
            store_run_id=result["store_run_id"], context=self.context, stage_asset_id=asset_id)
        self.assertFalse(recovered["stage_recovered"])

    def test_screening_failure_preserves_failed_child_and_recovery_evidence(self) -> None:
        from msplatform.execution.owner import recover_managed_native_store_stage

        result, _ = self.invoke_prism_chain(
            "20261128_010013__test__python__store-screening-failure",
            exercise_screening=True, fail_screening=True)
        self.assertEqual(result["status"], "failed")
        self.assertEqual(self.broker_results["screening"]["status"], "failed")
        with self.store._db() as db:
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010013__sim__simion__fixture-screening",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "failed")
        recovered = recover_managed_native_store_stage(self.store, asset_id, context=self.context)
        self.assertFalse(recovered)

    def test_field_providers_keep_declared_budget_and_solver_review_retention(self) -> None:
        for ordinal, kind in enumerate(("simion", "comsol"), start=14):
            with self.subTest(kind=kind):
                result, operations = self.invoke_prism_chain(
                    f"20261128_0100{ordinal}__test__python__store-field-{kind}", exercise_field=kind)
                self.assertEqual(result["status"], "success")
                self.assertIn("field_action", [name for _, name in operations])
                field = self.broker_results["field"]
                manifest = json.loads(Path(field["manifest"]["path"]).read_text(encoding="utf-8-sig"))
                self.assertEqual(manifest["mode"], "native_static_field_provider" if kind == "simion"
                    else "same_mesh_ps_field_provider")
                config = json.loads((Path(field["run_directory"])/"run_config.json").read_text(encoding="utf-8-sig"))
                self.assertEqual(config["artifact_retention"]["class"], "solver_review")
                sealed = {Path(row["path"]) for row in manifest["outputs"]}
                self.assertIn(Path(field["run_directory"])/"simion/field.pa", sealed)
                self.assertIn(Path(field["run_directory"])/"windows/window-001/run_manifest.json", sealed)

    def test_field_failure_preserves_failed_provider_stage(self) -> None:
        result, operations = self.invoke_prism_chain(
            "20261128_010016__test__python__store-field-failure",
            exercise_field="simion", fail_field=True)
        self.assertEqual(result["status"], "failed")
        self.assertIn("field_action", [name for _, name in operations])
        self.assertEqual(self.broker_results["field"]["status"], "failed")
        with self.store._db() as db:
            asset_id = db.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",
                ("20261128_010016__test__python__fixture-field",)).fetchone()[0]
        self.assertEqual(self.store.asset_status(asset_id)["state"], "failed")

    def test_condition_context_declares_total_native_store_reservation(self) -> None:
        from msplatform.workflows.mr_native_condition import _condition_store_budget

        default = 16*1024**2
        self.assertEqual(_condition_store_budget(self.context_path, default), default)
        document = json.loads(self.context_path.read_text(encoding="utf-8"))
        document["native_store_budget_bytes"] = 3*default
        self.context_path.write_text(json.dumps(document), encoding="utf-8")
        self.assertEqual(_condition_store_budget(self.context_path, default), 3*default)
        for invalid in (default-1, float(default), "16777216"):
            document["native_store_budget_bytes"] = invalid
            self.context_path.write_text(json.dumps(document), encoding="utf-8")
            with self.subTest(invalid=invalid), self.assertRaises(ValueError):
                _condition_store_budget(self.context_path, default)

    def test_python_cli_rejects_legacy_root_before_store_registration(self) -> None:
        context = json.loads(self.context_path.read_text(encoding="utf-8"))
        context["legacy_artifact_root"] = str(self.root / "legacy")
        self.context_path.write_text(json.dumps(context), encoding="utf-8")
        result = subprocess.run([sys.executable, "-m", "msplatform.workflows.mr_native_condition", "condition",
            "--condition-path", str(self.condition), "--context-path", str(self.context_path),
            "--composition-plan-path", str(self.plan), "--run-id", "20261128_010003__test__python__store-condition-legacy",
            "--workspace-root", str(self.root), "--store-root", str(self.store.root),
            "--powershell-exe", shutil.which("pwsh")], cwd=self.root,
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30, check=False)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("legacy_artifact_root is retired", result.stdout + result.stderr)
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)

    def test_missing_plan_is_rejected_before_store_registration(self) -> None:
        from msplatform.workflows.mr_native_condition import run_native_condition
        with self.assertRaises(FileNotFoundError):
            run_native_condition(self.context, artifact_store=self.store, condition_path=self.condition,
                context_path=self.context_path, composition_plan_path=self.root/"missing.json",
                run_id="20261128_010002__test__python__store-condition-missing")
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM runs").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
