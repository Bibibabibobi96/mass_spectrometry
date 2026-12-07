import csv
import ctypes
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from msplatform.contracts.particle_physics import AMU_KG, ELEMENTARY_CHARGE_C
from msplatform.components.rf_multipole.source_validation import COLUMNS
from msplatform.applications.rf_simion_source import render_canonical_source
from msplatform.execution.resource_profile import publish_resource_profile


RUNNER = Path(__file__).resolve().parents[4] / "src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1"
REPO_ROOT = Path(__file__).parents[4]
FINITE_RUNNERS = {"run_finite_3d_transport.ps1": REPO_ROOT / "src/msplatform/applications/resources/run_finite_3d_transport.ps1", RUNNER.name: RUNNER}


def _short_windows_path(path: Path) -> Path:
    """Return an existing path's 8.3 spelling when Windows exposes one."""
    if sys.platform != "win32":
        return path
    get_short_path = ctypes.windll.kernel32.GetShortPathNameW
    required = get_short_path(str(path), None, 0)
    if required == 0:
        return path
    buffer = ctypes.create_unicode_buffer(required)
    if get_short_path(str(path), buffer, required) == 0:
        return path
    return Path(buffer.value)


class SimionRunnerContractTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('pwsh'), 'PowerShell 7 required')
    def test_applied_design_sidecar_preserves_author_input_and_rejects_old_or_wrong_identity(self):
        source = RUNNER.read_text(encoding='utf-8-sig')
        start = source.index('  $appliedDesignRequest=$null')
        block = source[start:source.index("  $sourceExtension=", start)]
        author = dict(identity=dict(project_id='rf_multipole_ion_optics'),
                      drive=dict(rf_amplitude_V=153.799712, frequency_Hz=1210000.))
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for label, fields, accepted in (
                ('current', dict(applied_design_request=author, applied_design_request_sha256='a'*64), True),
                ('mismatch', dict(applied_design_request=author, applied_design_request_sha256='b'*64), False),
                ('retired', dict(candidate_request=author, candidate_request_sha256='a'*64), False),
            ):
                target = root/label
                target.mkdir()
                snapshot = target/'runtime.json'
                snapshot.write_text(json.dumps(dict(design_profile_resolution=fields)), encoding='utf-8')
                script = ("$ErrorActionPreference='Stop';Set-StrictMode -Version Latest;"
                    + f"$inputDir='{target}';$resolvedRuntimeDocument=Get-Content -Raw '{snapshot}'|ConvertFrom-Json;"
                    + "$design=@{request=@{sha256=('a'*64)}};" + block
                    + ";Write-Output 'NEXT_NATIVE_PHASE'")
                result = subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', '-Command', script],
                    cwd=target, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=30)
                self.assertEqual(result.returncode == 0, accepted, result.stdout+result.stderr)
                self.assertEqual('NEXT_NATIVE_PHASE' in result.stdout, accepted)
                self.assertFalse((target/'multipole_candidate_design_request.json').exists())
                if accepted:
                    self.assertEqual(json.loads((target/'multipole_applied_design_request.json').read_text(encoding='utf-8-sig')), author)
                if label == 'retired':
                    self.assertFalse((target/'multipole_applied_design_request.json').exists())
        self.assertIn('$runInputs.applied_design_request=$appliedDesignRequest', source)
        self.assertNotIn('$runInputs.candidate_design_request', source)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_finite_public_owner_uses_actual_host_facts_and_never_double_releases(self):
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("New-RfStoreWorkerPackage -Request $storeRequest", source)
        self.assertIn("Write-RfStoreWorkerCompletion -Request $storeRequest", source)
        for removed in ("function Complete-RfWorkflowOwner", "function Get-RfOwnerFileRecord", "function Convert-RfOwnerPath"):
            self.assertNotIn(removed, source)
        script = r'''
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $env:RF_TEST_REPO 'src/msplatform/adapters/simion/resources/simion_execution.ps1')
function Exit-HostResourceStage {param($Lease,[switch]$PassThru);$script:exits++;if($Lease.inherited){return $null};return @{status=$(if($scenario-eq'mismatch'){'retained'}else{'released'});token=$Lease.token}}
function Invoke-HostResourceTransaction {param($StatePath,$Request);$script:inherits++;if($Request.operation-ne'inherit'-or$Request.token-cne'actual-token'){throw 'Actual inheritance identity changed'};return @{status=$(if($scenario-eq'inherited_unknown'){'unknown'}else{'acquired'});token=$Request.token}}
foreach($scenario in @('owned','inherited','mismatch','inherited_unknown')){
 $script:exits=0;$script:inherits=0;$hostReleaseState=@{released=$false;completion=$null}
 $hostExecutionLease=@{token='actual-token';inherited=($scenario-in@('inherited','inherited_unknown'));state_path='fixture'}
 $nativeOperations=@(@{operation_id='fly';observation=@{exit_confirmed=$true;returncode=0;process_id=12;process_started_at_utc_ticks=123};resource_release_id='simion'})
 if($scenario-in@('mismatch','inherited_unknown')){
  $blocked=$false;try{Get-RfSimionStoppedWriterCompletion -HostLease $hostExecutionLease -NativeOperations $nativeOperations -State $hostReleaseState|Out-Null}catch{$blocked=[bool]$_.Exception.Data['rf_host_release_unconfirmed']}
  if(-not$blocked-or$hostReleaseState.released-or($scenario-eq'inherited_unknown'-and$script:exits-ne0)){throw 'Unconfirmed host release lost its protection'}
 }else{
  $facts=Get-RfSimionStoppedWriterCompletion -HostLease $hostExecutionLease -NativeOperations $nativeOperations -State $hostReleaseState
  $receipt=$facts.resource_releases[0].completion_receipt.host_release
  if($receipt.token-cne'actual-token'-or($scenario-eq'inherited'-and($null-ne$receipt.result-or$script:inherits-ne1))){throw 'Actual inherited null release or grant identity changed'}
  $again=Get-RfSimionStoppedWriterCompletion -HostLease $hostExecutionLease -NativeOperations $nativeOperations -State $hostReleaseState
  if($script:exits-ne1-or$again.resource_releases[0].completion_receipt.host_release.inherited-ne($scenario-eq'inherited')){throw 'Host release repeated or identity changed'}
 }
}
'''
        result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script], cwd=REPO_ROOT,
            env={**os.environ, "RF_TEST_REPO": str(REPO_ROOT), "RF_TEST_RUNNER": str(RUNNER)},
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_direct_native_step_records_actual_exit_and_guards_unknown_descendants(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        block = source[source.index("  function Invoke-SimionStep("):source.index("  Set-RfRunPhase 'field_and_layout'", source.index("  function Invoke-SimionStep("))]
        script = r"""
$ErrorActionPreference='Stop';$logDir='.';$physicalRunDir='physical';$nativeWork='private';$resourceUsage='unused';$simion='unused';$solverDir='.'
$resolvedBudgetPreflight=@{limits=@{}};$nativeOperations=[Collections.ArrayList]::new();$script:resourceBudgetExceeded=$false
function Invoke-ResourceBudgetedProcess {
 param($RunDir,$TrackedScratch)
 if($RunDir-cne'physical'-or$TrackedScratch-cne'private'){throw 'Direct native scratch meter lost its owned paths'}
 if($scenario-eq'observation'){$error=[Exception]::new('observation-failure');$error.Data['observed_process_exit_confirmed']=$true;throw $error}
 return @{exit_code=0;resource_budget_exceeded=($scenario-eq'pressure');root_process_id=123;root_process_started_at_utc_ticks=456}
}
""" + block + r"""
$scenario='success';Invoke-SimionStep 'gem2pa' @('fixture')
if($nativeOperations.Count-ne1-or$nativeOperations[0].observation.returncode-ne0-or
   $nativeOperations[0].observation.process_id-ne123-or$nativeOperations[0].observation.process_started_at_utc_ticks-ne456){throw 'actual exit was not recorded'}
foreach($scenario in @('observation','pressure')){
 $caught=$false;try{Invoke-SimionStep 'refine' @('fixture')}catch{
  $caught=$true;if($_.Exception.Data['simion_wave_writer_completion_confirmed']-ne$false){throw 'unknown descendants were not protected'}
 }
 if(-not$caught-or$nativeOperations.Count-ne1){throw 'unknown exit was falsely recorded'}
}
exit 0
"""
        result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
            cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_frozen_fly_projection_preserves_prior_native_configuration(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        projection = source[source.index("  $flyPhysics=[ordered]@{"):source.index("  $flyPhysicsPath=Join-Path")]
        with tempfile.TemporaryDirectory() as directory:
            script = r"""
$ErrorActionPreference='Stop';$inputDir=$env:RF_TEST_ROOT;$resultDir=$inputDir;$solverDir=$inputDir
$flightIobPath=Join-Path $solverDir 'quad_monolithic.iob'
$TrajectoryQuality=10;$RfStepsPerPeriod=80;$MaximumTimeUs=80;$resolvedCellMmZ=2
$drive=@{waveform='cosine';rf_amplitude_V_zero_to_peak_per_group=20;dc_amplitude_V_per_group=3;frequency_Hz=100;phase_rad=1}
$geometry=@{rod_z_min=1;rod_z_max=9};$rodLua='rod_electrodes={fixture},';$staticLua='static_electrodes={fixture},'
$handoffPlaneMm=11;$censusPlaneMm=12;$censusRadius=4;$workingRadius=8;$zShift=5;$origin=6;$backwardEscape=-1
$mechanicalExitEnabled=$true;$exitObservation=@{mechanical_exit_z_mm=10;numerical_guard_z_mm=11;aperture_radius_mm=3}
""" + projection + r"""
$name='rf_on';$rfScale=1;$axialScale=0;$resolvedHash='fixture';$casePhysics=$flyPhysics.cases[$name]
$nativeWork=Join-Path $inputDir 'private';New-Item -ItemType Directory -Path $nativeWork|Out-Null
$caseState=Join-Path $resultDir 'particle_states__rf_on.parquet';$caseTrajectory=Join-Path $resultDir 'trajectory_samples__rf_on.parquet'
$caseMechanical=Join-Path $resultDir 'mechanical_exit_states__rf_on.parquet';$caseSummary=Join-Path $resultDir 'simion_summary__rf_on.json'
$simionBatches=@([pscustomobject]@{index=1;fly2='particles.fly2';states='states.lua'})
$continuationUnits=@{}
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($env:RF_TEST_RUNNER,[ref]$tokens,[ref]$errors)
$function=@($ast.FindAll({param($n)$n -is [Management.Automation.Language.FunctionDefinitionAst] -and $n.Name -eq 'New-TransportBatchRuns'},$true))
if($function.Count-ne1){throw 'missing batch configuration builder'}
. ([scriptblock]::Create($function[0].Extent.Text))
$runs=@(New-TransportBatchRuns)
$actual=Get-Content -LiteralPath $runs[0].lua_config -Raw -Encoding ASCII
$mechanicalLua="mechanical_exit_csv=[[$(Join-Path $nativeWork "mechanical_exit_states__rf_on.csv")]],mechanical_exit_plane_mm=10,mechanical_exit_aperture_radius_mm=3,mechanical_exit_guard_mm=11,"
$old=@"
return {iob=[[$(Join-Path $solverDir 'quad_monolithic.iob')]], fly2=[[particles.fly2]], source_states=dofile([[states.lua]]),
trajectory_csv=[[$(Join-Path $nativeWork "trajectory_samples__rf_on.csv")]], particle_state_csv=[[$(Join-Path $nativeWork "particle_states__rf_on.csv")]], summary_json=[[$caseSummary]],
$mechanicalLua
mode="resolved_design_transport", operating_point="rf_on", parent_resolved_design_sha256="fixture",
trajectory_quality=10, rf_steps_per_period=80, waveform="cosine",
rf_peak_v=20, rf_scale=1, axial_scale=0,
dc_amplitude_v=3, frequency_hz=100, phase_rad=1,
$rodLua $staticLua
maximum_time_us=80, trajectory_plane_step_mm=2,
rod_z_min_mm=1, rod_z_max_mm=9,
rod_exit_plane_mm=9, handoff_plane_mm=11,
    census_plane_mm=12,
census_radius_mm=4, radial_escape_radius_mm=8,
axial_axis="x", origin_x_mm=5, origin_y_mm=-6,
origin_z_mm=6, backward_escape_plane_mm=-1}
"@
if($actual.Trim()-cne$old.Trim()){throw "frozen projection changed native Lua:`n$actual`nEXPECTED:`n$old"}
$expected=@('--nogui','--noprompt','fly','--remove-pas=3','--trajectory-quality','10','--programs','1','--retain-trajectories','0','--adjustable','transport_rf_steps_per_period=80')
if((@($flyPhysics.fly_args)-join '|')-cne($expected-join '|')){throw 'native Fly arguments changed'}
if((@($flyPhysics.gem2pa_args)-join '|')-cne'--nogui|--noprompt|gem2pa|quad_monolithic.gem|quad_monolithic.pa#'){throw 'gem2pa arguments changed'}
if((@($flyPhysics.refine_args)-join '|')-cne'--nogui|--noprompt|refine|quad_monolithic.pa#'){throw 'refine arguments changed'}
if((@($flyPhysics.iob_args)-join '|')-cne'--nogui|--noprompt|lua|build_simion_runtime_iob.lua|quad_monolithic.iob|multipole_runtime_program.lua|quad_monolithic.fly2'){throw 'IOB arguments changed'}
foreach($entry in @('rf_on:1:0','zero_rf_control:0:0','axial_acceleration_rf_on:1:1','zero_axial_drop_rf_on:1:0','axial_acceleration_rf_off:0:1')){
 $parts=$entry.Split(':');$case=$flyPhysics.cases[$parts[0]]
 if([int]$case.rf-ne[int]$parts[1]-or[int]$case.axial-ne[int]$parts[2]){throw 'case drive scales changed'}
}
$parent=Join-Path $inputDir 'parent'
$parentState=Join-Path $parent 'particle_states__rf_on.parquet';$parentSummary=Join-Path $parent 'simion_summary__rf_on.json'
$parentMechanical=Join-Path $parent 'mechanical_exit_states__rf_on.parquet'
$continuationUnits['rf_on.batch_01']=@{terminal_outputs=@(@{path=$parentState},@{path=$parentSummary},@{path=$parentMechanical})}
$RetentionClass='compact'
$runs=@(New-TransportBatchRuns)
if($runs[0].state-cne$parentState-or$runs[0].summary-cne$parentSummary-or$runs[0].mechanical-cne$parentMechanical){throw 'reused batch did not retain original owner paths'}
exit 0
"""
            result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
                cwd=REPO_ROOT, env={**os.environ, "RF_TEST_RUNNER": str(RUNNER), "RF_TEST_ROOT": directory},
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_scientific_evidence_failure_publishes_complete_negative_result(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        evaluation = source[source.index("  $scientificStatus='success'"):
                            source.index("  # Invoke-TransportCase performs")]
        summary = source[source.index("  $summaryDocument=[ordered]@{schema_version=1;role='multipole_simion_finite_3d_transport_summary'"):
                         source.index("  $resourceProfile=$null", source.index("  $scientificStatus="))]
        publication = source[source.index("  $writerCompletion=Get-RfSimionStoppedWriterCompletion", source.index("  $requiredPaths=")):
                             source.index("  $resultMarker=")]
        terminal = source[source.rindex("\nif($hostExecutionOutcome-eq'failed')"):]
        for scenario in ("pass", "scientific_fail", "evaluation_error"):
            with self.subTest(scenario=scenario), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                metrics = dict(primary_case_id="rf_on", control_case_id="rf_off",
                               cases=dict(rf_on=dict(transmission_fraction=.95 if scenario=="pass" else .5),
                                          rf_off=dict(transmission_fraction=.1)))
                contract = dict(schema_version=1, role="multipole_transport_evidence_contract",
                    project_id="wrong" if scenario=="evaluation_error" else "rf_multipole_ion_optics",
                    design_profile_id="fixture", evaluation="rf_vs_zero_rf",
                    thresholds=dict(minimum_primary_transmission=.9, minimum_transmission_improvement=.2))
                (root / "metrics.json").write_text(json.dumps(metrics), encoding="utf-8")
                (root / "evidence.json").write_text(json.dumps(contract), encoding="utf-8")
                (root / "mechanical.csv").write_text("INERT_ALREADY_VALIDATED_STATE_FIXTURE", encoding="utf-8")
                script = root / "scientific_publication.ps1"
                escaped_repo = str(REPO_ROOT.resolve()).replace("'", "''")
                escaped_python = sys.executable.replace("'", "''")
                script.write_text(f"""$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
$codeRoot='{escaped_repo}';$python='{escaped_python}';$manifestRepoRoot=$codeRoot
. (Join-Path $codeRoot 'src/msplatform/execution/resources/run_artifact_support.ps1')
$tokens=$null;$parseErrors=$null
$runnerAst=[Management.Automation.Language.Parser]::ParseFile(
 (Join-Path $codeRoot 'src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1'),[ref]$tokens,[ref]$parseErrors)
if($parseErrors.Count){{throw 'Production runner does not parse'}}
$scientificTry=@($runnerAst.EndBlock.Statements|Where-Object {{
 $_-is[Management.Automation.Language.TryStatementAst]-and$_.Body.Extent.Text.Contains("`$scientificStatus='success'")
}})
if($scientificTry.Count-ne1){{throw 'Scientific publication owner is ambiguous'}}
$failureBody=[scriptblock]::Create(($scientificTry[0].CatchClauses[-1].Body.Statements|ForEach-Object {{$_.Extent.Text}})-join"`n")
$resultDir=$PWD.Path;$runConfig='unused';$resourceBudgetExceeded=$false;$hostExecutionOutcome='failed'
$ProjectId='rf_multipole_ion_optics';$DesignProfileId='fixture';$RunId='fixture'
$resolvedHash='fixture';$primaryTransmission=0.5;$controlTransmission=0.1;$CaseSet='paired'
$continuationPredecessor=$null;$continuation=$null
$phaseTimings=@{{}};$runTimer=[Diagnostics.Stopwatch]::StartNew()
$metrics=Join-Path $resultDir 'metrics.json';$evidence=Join-Path $resultDir 'evidence.json'
$summary=Join-Path $resultDir 'summary.json';$logDir=$resultDir;$solverDir=$resultDir
$physicalRunDir=$resultDir;$workerPackage=@{{}};$storeRequest=@{{}};$ResultPath=Join-Path $resultDir 'result.json'
$primaryName='primary';$controlName='control';$control=$null;$primaryState=Join-Path $resultDir 'state.csv'
$exitStatePlot=Join-Path $resultDir 'exit.png';$exitStatePlotManifest=Join-Path $resultDir 'exit.json'
$gem=Join-Path $resultDir 'quad.gem';$fly2=Join-Path $resultDir 'quad.fly2'
$caseRunsNative=@{{}};$dispatchPlan=$null;$resourceIdentityWasUnknown=$false;$mechanicalExitEnabled=$false
$batchCompletionOutputs=@();$fieldCheckpointOutputs=@()
$requiredPaths=@();$resourceItems=@();$profileRequest=$null;$nativeOperations=@();$hostExecutionLease=$null;$hostReleaseState=@{{released=$false;completion=$null}}
$outputs=@($summary,$metrics,(Join-Path $resultDir 'mechanical.csv'),(Join-Path $resultDir 'evidence_evaluation.json'))
function Convert-RfStoreWorkerPath($Package,$Path) {{ return $Path }}
function Get-RfSimionStoppedWriterCompletion {{return @{{operations=@();resource_releases=@()}}}}
function Write-RfStoreWorkerCompletion {{
 param($Request,$Status,$Summary,$OutputPaths,$RequiredOutputPaths,$WriterCompletion,$WritersStopped,$OriginalFailure)
 if(-not$WritersStopped){{throw 'Scientific result changed writer completion facts'}}
 $Summary|ConvertTo-Json -Depth 12|Set-Content -LiteralPath $script:summary -Encoding utf8
 if($null-eq$OriginalFailure){{@{{status=$Status;outputs=@($OutputPaths)}}|ConvertTo-Json|Set-Content -LiteralPath (Join-Path $resultDir 'publication.json') -Encoding utf8}}
}}
try {{
""" + evaluation + summary + publication + """
 $published=Get-Content (Join-Path $resultDir 'publication.json') -Raw|ConvertFrom-Json
 $result=Get-Content $summary -Raw|ConvertFrom-Json
 @{published=$true;manifest=$published;summary=$result;outcome=$hostExecutionOutcome}|ConvertTo-Json -Depth 10 -Compress
}catch{
 Write-RfStoreWorkerCompletion -Request $storeRequest -Status failed -Summary @{schema_version=1;role='multipole_simion_finite_3d_transport_summary';status='failed';reason=$_.Exception.Message} `
  -OutputPaths @() -RequiredOutputPaths @() -WriterCompletion (Get-RfSimionStoppedWriterCompletion) -WritersStopped $true -OriginalFailure $_
}finally{
 Set-Content -LiteralPath (Join-Path $resultDir 'grant_released.txt') -Value 'released'
}
""" + terminal, encoding="utf-8", newline="\n")
                result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-File", str(script)],
                    cwd=root, capture_output=True, text=True, encoding="utf-8", check=False, timeout=60)
                self.assertEqual(result.returncode, 0 if scenario=="pass" else 1, result.stderr)
                self.assertTrue((root / "grant_released.txt").is_file())
                if scenario == "evaluation_error":
                    self.assertFalse((root / "publication.json").exists())
                    interrupted = json.loads((root / "summary.json").read_text(encoding="utf-8-sig"))
                    self.assertEqual(interrupted["status"], "failed")
                    self.assertNotIn("native_execution_complete", interrupted)
                else:
                    decision = json.loads(result.stdout.splitlines()[-1])
                    expected = "success" if scenario=="pass" else "failed"
                    self.assertTrue(decision["published"])
                    self.assertEqual(decision["manifest"]["status"], expected)
                    self.assertEqual(decision["summary"]["status"], expected)
                    self.assertEqual(decision["outcome"], expected)
                    self.assertTrue(decision["summary"]["native_execution_complete"])
                    self.assertEqual(decision["summary"]["checks"]["minimum_primary_transmission"], scenario=="pass")
                    self.assertEqual(set(decision["manifest"]["outputs"]), {str(p) for p in (
                        root/"summary.json",root/"metrics.json",root/"mechanical.csv",root/"evidence_evaluation.json")})

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_control_receipt_cannot_replace_primary_observation(self) -> None:
        # Exercise the runner's executable receipt routing and publication AST,
        # not substrings copied from the full dispatch loop.
        script = r"""
param($Runner)
$ErrorActionPreference='Stop'
$parse=$null; $tokens=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$tokens,[ref]$parse)
if($parse.Count){throw ($parse|Out-String)}
$assign=@($ast.FindAll({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]},$true))
$route=@($assign | Where-Object {$_.Left.Extent.Text -eq '$resourceUsage' -and $_.Right -is [Management.Automation.Language.IfStatementAst]})
$remember=@($assign | Where-Object {$_.Left.Extent.Text -eq '$script:resourceObservationUsage'})
$request=@($assign | Where-Object {$_.Left.Extent.Text -eq '$profileRequest' -and $_.Right.Extent.Text -like '*usage_path*'})
if($route.Count-ne1 -or $remember.Count-ne1 -or $request.Count-ne1){throw 'Ambiguous owner clauses'}
$resultDir=$PWD.Path; $primaryName='primary'; $workerPackage=@{}
$dispatchPlan='dispatch.json'; $resourceProfile='profile.json'
function Convert-RfStoreWorkerPath($Package,$Path) {$Path}
$paths=@{}
foreach($name in @('primary','control')){
   $firstSpecification=if($name-eq'primary'){@{id=1}}else{$null}
   Invoke-Expression $route[0].Extent.Text
   Invoke-Expression $remember[0].Parent.Parent.Extent.Text
   $paths[$name]=$resourceUsage
   $facts=if($name-eq'primary'){
      @{schema_version=3;role='multipole_resource_usage';status='completed';
        initial_observation=@{batch_count=1;peak_working_set_bytes=12345;peak_managed_memory_bytes=12345;
          peak_run_directory_bytes=100;observed_process_cpu_percent=12;observed_background_cpu_percent=3}}
   }else{
      @{schema_version=3;role='multipole_resource_usage';status='completed';peak_process_tree_working_set_bytes=999999}
   }
   $facts|ConvertTo-Json -Depth 10 | Set-Content -LiteralPath $resourceUsage
}
Invoke-Expression $request[0].Extent.Text
@{primary=$paths.primary;control=$paths.control;selected=$profileRequest.usage_path}|ConvertTo-Json -Compress
"""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            probe = root / "receipt_routing.ps1"
            probe.write_text(script, encoding="utf-8")
            result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-File", str(probe), str(RUNNER)],
                cwd=root, capture_output=True, text=True, timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            actual = {name: Path(path).resolve() for name, path in json.loads(result.stdout).items()}
            self.assertEqual(actual["primary"], (root / "resource_usage.json").resolve())
            self.assertEqual(actual["control"], (root / "resource_usage__control.json").resolve())
            self.assertEqual(actual["selected"], actual["primary"])
            plan = root / "dispatch.json"
            plan.write_text(json.dumps({"schema_version": 3, "role": "simion_repository_dispatch_plan",
                "resource_identity": {"solver": "SIMION"}, "waves": [{"batches": [{"count": 1}]}]}), encoding="utf-8")
            profile = publish_resource_profile(run_id="fixture", resource_usage_path=actual["selected"], dispatch_plan_path=plan)
            self.assertEqual(profile["per_batch_peak_working_set_bytes"], 12345)
            with self.assertRaisesRegex(ValueError, "requires only initial_observation"):
                publish_resource_profile(run_id="fixture", resource_usage_path=actual["control"], dispatch_plan_path=plan)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell Core is required")
    def test_transport_snapshots_include_host_runtime_dependency_closure(self) -> None:
        from msplatform.execution.inputs import python_import_roots

        expected = {
            "src/msplatform/execution/resources/host_execution_lease.ps1", "src/msplatform/execution/host_resource_scheduler.py",
            "src/msplatform/execution/resources/host_resource_policy.json", "src/msplatform/execution/resources/require_powershell7.ps1",
            "src/msplatform/execution/resources/resource_process_support.ps1",
            "src/msplatform/analysis/particle_census.py", "src/msplatform/components/rf_multipole/config/project.json",
        }
        expected |= {path.relative_to(REPO_ROOT).as_posix()
                     for root_name in ("src/msplatform/components/rf_multipole/variants",)
                     for path in (REPO_ROOT / root_name).rglob("*")
                     if path.is_file() and path.suffix in {".py", ".ps1", ".json"}}
        for runner_name in ("run_finite_3d_transport.ps1", RUNNER.name):
            with self.subTest(runner=runner_name), tempfile.TemporaryDirectory() as directory:
                root = _short_windows_path(Path(directory))
                def quoted(path: Path) -> str:
                    return "'" + str(path).replace("'", "''") + "'"
                entry = FINITE_RUNNERS[runner_name]
                script = r"""$ErrorActionPreference='Stop'
$repoRoot=@@REPO@@;$inputDir=@@INPUT@@;$python=@@PYTHON@@
. (Join-Path $repoRoot 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $repoRoot 'src/msplatform/execution/resources/frozen_python_package.ps1')
$packageRoot=Join-Path $repoRoot 'src/msplatform'
$ast=[Management.Automation.Language.Parser]::ParseFile(@@ENTRY@@,[ref]$null,[ref]$null)
$declarations=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.AssignmentStatementAst]-and
 $n.Left.Extent.Text-in@('$hostRuntimeSourcePaths','$analysisSourcePaths','$executionCapacityPaths')},$true)|Sort-Object {$_.Extent.StartOffset})
$sourceDeclarations=@($declarations|Where-Object{$_.Left.Extent.Text-ne'$executionCapacityPaths'})
$capacityDeclarations=@($declarations|Where-Object{$_.Left.Extent.Text-eq'$executionCapacityPaths'})
if($sourceDeclarations.Count-lt2-or$capacityDeclarations.Count-lt1){throw 'Declared copy/capacity inputs missing'}
foreach($declaration in $sourceDeclarations){Invoke-Expression $declaration.Extent.Text}
if('@@NAME@@'-eq'run_finite_3d_transport.ps1'){
 foreach($name in @('Add-FiniteComsolRuntimeMember','Get-FiniteComsolRuntimeMembers','Copy-FiniteComsolRuntime')){
  $function=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq$name},$true))
  if($function.Count-ne1){throw "Actual finite runtime owner is missing: $name"}
  Invoke-Expression $function[0].Extent.Text
 }
 $selection=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.AssignmentStatementAst]-and
   $n.Left.Extent.Text-eq'$runtimeMembers'},$true))[-1]
 Invoke-Expression $selection.Extent.Text
 $call=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.CommandAst]-and$n.GetCommandName()-eq'Copy-FiniteComsolRuntime'},$true))[-1]
 $copied=Invoke-Expression $call.Extent.Text;$codeRoot=$copied.code_root;$inventory=$copied.files
}else{
 $begin=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$codeRoot'},$true))[0]
 $finish=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$ownerSource'},$true))[0]
 $source=[IO.File]::ReadAllText(@@ENTRY@@)
 Invoke-Expression $source.Substring($begin.Extent.StartOffset,$finish.Extent.StartOffset-$begin.Extent.StartOffset)
}
Invoke-Expression $capacityDeclarations[-1].Extent.Text
$executionCapacityPaths|ConvertTo-Json|Set-Content @@CAPACITY@@
. (Join-Path $codeRoot 'src/msplatform/execution/resources/workspace_paths.ps1')
$hostContext=@{workspace=$inputDir;python_executable=$python;host_state_path=(Join-Path $inputDir 'host.sqlite3');policy_path=(Join-Path $codeRoot 'src/msplatform/execution/resources/host_resource_policy.json')}
. (Join-Path $codeRoot 'src/msplatform/execution/resources/host_execution_lease.ps1') -HostContext $hostContext
$null=Get-HostResourceBudget -Role GATE -Stage snapshot-probe
""".replace('@@PYTHON@@', quoted(Path(sys.executable))).replace('@@REPO@@', quoted(REPO_ROOT)).replace('@@INPUT@@', quoted(root)).replace('@@ENTRY@@', quoted(entry)).replace('@@NAME@@', runner_name).replace('@@CAPACITY@@', quoted(root / 'capacity.json'))
                completed = subprocess.run(
                    [shutil.which("pwsh"), "-NoProfile", "-Command", script],
                    cwd=root, capture_output=True, text=True, encoding="utf-8",
                    errors="replace", timeout=120, check=False,
                )
                self.assertEqual(completed.returncode, 0, completed.stdout + completed.stderr)
                records = json.loads((root / "code_inventory.json").read_text(encoding="utf-8-sig"))["files"]
                by_path = {record["path"]: record for record in records}
                capacities = json.loads((root / "capacity.json").read_text(encoding="utf-8-sig"))
                core_files = {path.relative_to(REPO_ROOT).as_posix()
                              for path in (REPO_ROOT / 'src/msplatform').rglob('*')
                              if path.is_file() and (path.suffix == '.py' or path.name.endswith('.schema.json'))}
                expected_schemas = {path for path in core_files if path.endswith('.schema.json')}
                frozen_schemas = {path for path in by_path
                                  if path.startswith('src/msplatform/') and path.endswith('.schema.json')}
                self.assertEqual(frozen_schemas, expected_schemas)
                for relative in expected | core_files:
                    payload = root / "code" / relative
                    self.assertIn("inputs/code/" + relative, capacities)
                    self.assertEqual(payload.read_bytes(), (REPO_ROOT / relative).read_bytes(), relative)
                    self.assertEqual(hashlib.sha256(payload.read_bytes()).hexdigest().upper(), by_path[relative]["sha256"])
                roots_json = json.dumps(python_import_roots(root / "code"))
                policy_path = root / "code/src/msplatform/execution/resources/host_resource_policy.json"
                imports = f"from msplatform.execution.host_resource_scheduler import load_policy; from pathlib import Path; assert load_policy(Path({str(policy_path)!r}))"
                if "simion" in runner_name:
                    imports += "; from msplatform.execution import simion_dispatch as resource_scheduler; assert resource_scheduler.CPU_ADMISSION_PERCENT > 0"
                probe = subprocess.run(
                    [sys.executable, "-I", "-c", f"import json,sys; sys.path[:0]=json.loads({roots_json!r}); " + imports],
                    cwd=root, capture_output=True, text=True, timeout=15, check=False,
                )
                self.assertEqual(probe.returncode, 0, probe.stderr)
                census_program = """
import csv, json, pathlib, sys
sys.path[:0] = json.loads(sys.argv[2])
from msplatform.analysis import particle_census as c
from msplatform.components.rf_multipole.event_table import PARTICLE_STATE_COLUMNS
from msplatform.applications.rf_observations import validate_exit_observations
assert pathlib.Path(c.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())
source, state = pathlib.Path("mother.csv"), pathlib.Path("terminal.csv")
source.write_text("particle_id,birth_time_s\\n31,0\\n7,0\\n")
rows = []
for pid in (7, 31):
    row = dict.fromkeys(PARTICLE_STATE_COLUMNS, 0.)
    row.update(particle_id=pid, event="terminal", status="lost", terminal_reason="unknown",
               time_us=2., elapsed_time_us=2.)
    rows.append(row)
with state.open("w", newline="") as stream:
    writer = csv.DictWriter(stream, fieldnames=PARTICLE_STATE_COLUMNS)
    writer.writeheader()
    writer.writerows(rows)
result = validate_exit_observations(state, source, dict(mechanical_exit_z_mm=85., aperture_radius_mm=None))
core_modules = [module for name, module in tuple(sys.modules.items())
                if name == 'msplatform' or name.startswith('msplatform.')]
assert core_modules, 'scientific core was not exercised'
for module in core_modules:
    assert pathlib.Path(module.__file__).resolve().is_relative_to(
        pathlib.Path(sys.argv[1]).resolve() / 'src'), module.__file__
print(json.dumps(dict(mother=result["mother_particle_ids"], non_exit=result["non_exit_particle_ids"])))
"""
                command = [sys.executable, "-B", "-I", "-c", census_program, str(root / "code"), roots_json]
                census_probe = subprocess.run(command, cwd=root, capture_output=True, text=True,
                                              timeout=30, check=False)
                self.assertEqual(census_probe.returncode, 0, census_probe.stderr)
                self.assertEqual(json.loads(census_probe.stdout), dict(mother=[7, 31], non_exit=[7, 31]))
                design_program = """
import json, pathlib, runpy, sys
sys.path[:0] = json.loads(sys.argv[2])
import msplatform.applications.rf_profile_authoring as design_profile
assert pathlib.Path(design_profile.__file__).resolve().is_relative_to(pathlib.Path(sys.argv[1]).resolve())
sys.argv = ['design_profile', '--repo-root', sys.argv[1], '--project-id', 'rf_multipole_ion_optics',
            '--design-profile-id', 'octupole_no_acceleration_full_length', '--output', sys.argv[3]]
runpy.run_module('msplatform.applications.rf_profile_authoring', run_name='__main__')
"""
                design_command = [sys.executable, "-B", "-I", "-c", design_program, str(root / "code"),
                                  roots_json, str(root / "design-resolution.json")]
                design_probe = subprocess.run(design_command, cwd=root, capture_output=True, text=True,
                                              timeout=30, check=False)
                self.assertEqual(design_probe.returncode, 0, design_probe.stderr)
                self.assertTrue((root / "design-resolution.json").is_file())
                missing_design = root / "code/src/msplatform/components/rf_multipole/config/design_profiles.json"
                design_bytes = missing_design.read_bytes()
                missing_design.unlink()
                refused_design = subprocess.run(design_command, cwd=root, capture_output=True, text=True,
                                                timeout=30, check=False)
                self.assertNotEqual(refused_design.returncode, 0)
                missing_design.write_bytes(design_bytes)
                workspace_paths = root / "code/src/msplatform/execution/resources/workspace_paths.ps1"
                workspace_bytes = workspace_paths.read_bytes()
                workspace_paths.unlink()
                refused_workspace = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command",
                    ". " + quoted(workspace_paths)], cwd=root, capture_output=True, text=True,
                    encoding="utf-8", errors="replace", timeout=15, check=False)
                self.assertNotEqual(refused_workspace.returncode, 0)
                workspace_paths.write_bytes(workspace_bytes)
                missing_schema = root / 'code/src/msplatform/contracts/schemas/component_particle_state.schema.json'
                schema_bytes = missing_schema.read_bytes()
                missing_schema.unlink()
                guard_script = r"""
. @@SUPPORT@@
. @@HELPER@@
$codeRoot=@@CODE@@
$inventory=(Get-Content -Raw @@INVENTORY@@|ConvertFrom-Json).files
$package=[pscustomobject]@{code_root=$codeRoot;package_roots=@(Get-RunPythonImportRoots -RepoRoot $codeRoot);
 files=@($inventory|ForEach-Object{[pscustomobject]@{relative_path=$_.path;path=(Join-Path $codeRoot $_.path);sha256=$_.sha256}})}
Invoke-IsolatedFrozenPythonModule -Python @@PYTHON@@ -Package $package -Module msplatform `
 -Arguments @('--help') -RequiredModuleNames @('msplatform') -ProbeOnly
""".replace('@@SUPPORT@@', quoted(root / 'code/src/msplatform/execution/resources/run_artifact_support.ps1')).replace(
                    '@@HELPER@@', quoted(root / 'code/src/msplatform/execution/resources/frozen_python_package.ps1')).replace(
                    '@@CODE@@', quoted(root / 'code')).replace('@@INVENTORY@@', quoted(root / 'code_inventory.json')).replace(
                    '@@PYTHON@@', quoted(Path(sys.executable)))
                refused_core = subprocess.run([shutil.which('pwsh'), '-NoProfile', '-Command', guard_script],
                                              cwd=root, capture_output=True, text=True, encoding='utf-8',
                                              errors='replace', timeout=30, check=False)
                self.assertNotEqual(refused_core.returncode, 0)
                self.assertIn('component_particle_state.schema.json', refused_core.stderr)
                missing_schema.write_bytes(schema_bytes)
                (root / "code/src/msplatform/analysis/particle_census.py").unlink()
                refused = subprocess.run(command, cwd=root, capture_output=True, text=True, timeout=30, check=False)
                self.assertNotEqual(refused.returncode, 0)
                self.assertIn("particle_census", refused.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_frozen_comsol_runner_receives_resolved_python_environment(self) -> None:
        entry = REPO_ROOT / "src/msplatform/applications/resources/run_finite_3d_transport.ps1"
        with tempfile.TemporaryDirectory() as directory:
            fixture = Path(directory)
            launcher = fixture / "src/msplatform/adapters/comsol/launcher"
            launcher.mkdir(parents=True)
            for name in ("resolve_comsol_64.ps1", "run_comsol_r2025b.ps1"):
                shutil.copyfile(REPO_ROOT / "src/msplatform/adapters/comsol/launcher" / name, launcher / name)
            executable = fixture / "TEST_ONLY_COMSOL/bin/win64/comsolmphserver.exe"
            executable.parent.mkdir(parents=True)
            executable.write_text("TEST_ONLY_NEVER_EXECUTED", encoding="utf-8")
            (fixture / "TEST_ONLY_MATLAB").mkdir()
            script = r"""$ErrorActionPreference='Stop'
    . '@@SUPPORT@@'
    $ast=[Management.Automation.Language.Parser]::ParseFile('@@ENTRY@@',[ref]$null,[ref]$null)
    $assignments=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.AssignmentStatementAst]},$true))
    $names=@($assignments|Where-Object {$_.Left.Extent.Text-eq'$environmentNames'})
    $save=@($assignments|Where-Object {$_.Left.Extent.Text-eq'$oldEnvironment'})
    $sets=@($assignments|Where-Object {$_.Left.Extent.Text-in@('$env:SIMULATION_PYTHON_EXE','$env:PYTHONPATH')-and($_.Right.Extent.Text-eq'$python'-or$_.Right.Extent.Text.Contains('Get-RunPythonImportRoots'))})
    $restore=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.CommandAst]-and$n.GetCommandName()-eq'Restore-RunEnvironment'},$true))[-1]
    $launch=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.CommandAst]-and$n.GetCommandName()-eq'Invoke-ResourceBudgetedProcess'},$true))[-1]
    if($names.Count-ne1-or$save.Count-ne1-or$sets.Count-lt2-or$null-eq$restore-or$null-eq$launch){throw 'Actual environment/launch boundary missing'}
    $resolver=@($ast.FindAll({param($n)$n-is[Management.Automation.Language.CommandAst]-and$n.InvocationOperator-eq'Dot'-and$n.Extent.Text.Contains("'src/msplatform/adapters/comsol/launcher/resolve_comsol_64.ps1'")},$true))[-1]
    $parameters=@($assignments|Where-Object{$_.Left.Extent.Text-eq'$comsolLauncherParameters'})[-1]
    if($null-eq$resolver-or$null-eq$parameters){throw 'Actual deployment projection missing'}
    $env:COMSOL_64_ROOT=Join-Path '@@CODE@@' 'TEST_ONLY_COMSOL';$env:MATLAB_R2025B_ROOT=Join-Path '@@CODE@@' 'TEST_ONLY_MATLAB'
    $script:HostResourceExecutionContext=@{workspace='@@CODE@@';python_executable='@@PYTHON@@';host_state_path=(Join-Path '@@CODE@@' host.sqlite3);policy_path='@@POLICY@@'}
    $python='selected-python';$codeRoot='@@CODE@@';$expectedPythonPath=(@((Join-Path $codeRoot 'src'),$codeRoot)-join[IO.Path]::PathSeparator);$resolvedBudget=@{limits=@{}};$runDir='.';$resourceUsage='unused';$pwsh='unused';$task='unused';$report='unused';$RunId='fixture';$workerState=@{launcher_receipt='unused';artifact_run_dir='.';native_work='.'}
    function Invoke-ResourceBudgetedProcess {
     param($Limits,$RunDir,$UsagePath,$FilePath,$ArgumentList)
     if($env:SIMULATION_PYTHON_EXE-cne$python-or$env:PYTHONPATH-cne$expectedPythonPath){throw 'Native child did not inherit selected interpreter/frozen source'}
     $carrier=ConvertFrom-Json -InputObject $ArgumentList[([Array]::IndexOf($ArgumentList,'-HostContextJson')+1)] -AsHashtable
     if(@(Compare-Object @('workspace','python_executable','host_state_path','policy_path') @($carrier.Keys)).Count-or@($carrier.Values|Where-Object{[string]::IsNullOrWhiteSpace([string]$_)}).Count){throw 'Incomplete explicit host carrier'}
     if($carrier.python_executable-ne'@@PYTHON@@'-or$ArgumentList[([Array]::IndexOf($ArgumentList,'-WorkingDirectory')+1)]-ne$codeRoot-or$ArgumentList[([Array]::IndexOf($ArgumentList,'-ComsolLauncherPath')+1)]-ne(Join-Path $env:COMSOL_64_ROOT 'bin/win64/comsolmphserver.exe')-or$ArgumentList[([Array]::IndexOf($ArgumentList,'-MatlabRootPath')+1)]-ne$env:MATLAB_R2025B_ROOT){throw 'Actual deployment argv was not carried'}
     $script:calls++
     if($fail){throw 'CHILD_ENV_SENTINEL'}
     return @{}
    }
    foreach($fail in @($false,$true)){
     $env:SIMULATION_PYTHON_EXE='prior-python';$env:PYTHONPATH='prior-source';$script:calls=0
     Invoke-Expression $names[0].Extent.Text;Invoke-Expression $save[0].Extent.Text
     try{
      foreach($set in $sets){Invoke-Expression $set.Extent.Text}
      Invoke-Expression $resolver.Extent.Text;Invoke-Expression $parameters.Extent.Text
      $null=Invoke-Expression $launch.Extent.Text
     }catch{if($_.Exception.Message-cne'CHILD_ENV_SENTINEL'){throw}}
     finally{Invoke-Expression $restore.Extent.Text}
     if($script:calls-ne1-or$env:SIMULATION_PYTHON_EXE-cne'prior-python'-or$env:PYTHONPATH-cne'prior-source'){throw 'Original environment was not restored'}
    }
    """.replace('@@CODE@@', str(Path(directory))).replace('@@PYTHON@@', sys.executable).replace('@@POLICY@@', str(REPO_ROOT / 'src/msplatform/execution/resources/host_resource_policy.json')).replace('@@ENTRY@@', str(entry)).replace('@@SUPPORT@@', str(REPO_ROOT / 'src/msplatform/execution/resources/run_artifact_support.ps1'))
            result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script],
                                    cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_resolved_runtime_identity_is_admitted_before_native_execution(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        start = source.index("if(-not[string]::IsNullOrWhiteSpace($ResolvedRuntimeProfilePath)){")
        end = source.index("if(-not$hasReleaseSpec-and$null-eq$particleSourceInput)", start)
        block = source[start:end]
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            particle, budget = root / "particle.csv", root / "budget.json"
            particle.write_text("inert", encoding="utf-8")
            budget.write_text("{}", encoding="utf-8")
            for label, project in (("valid", "rf"), ("wrong_project", "other")):
                runtime = root / (label + ".json")
                runtime.write_text(json.dumps(dict(schema_version=1, role="multipole_resolved_runtime_profile",
                    project_id=project, runtime_profile_id="profile", design_profile_id="design",
                    particle_source=dict(path=str(particle)), engineering_budget=dict(path=str(budget)),
                    design_profile_resolution=dict(resolved_design={}))), encoding="utf-8")
                def quote(value):
                    return "'" + str(value).replace("'", "''") + "'"
                script = root / (label + ".ps1")
                script.write_text("$ErrorActionPreference='Stop';Set-StrictMode -Version Latest\n"
                    + "$ResolvedRuntimeProfilePath=" + quote(runtime) + ";$ProjectId='rf';"
                    + "$RuntimeProfileId='profile';$DesignProfileId='design';$particleSourceInput=" + quote(particle)
                    + ";$engineeringBudgetInput=" + quote(budget) + ";$resolvedRuntimeInput=$null;"
                    + "$resolvedRuntimeInputSha=$null;$resolvedRuntimeDocument=$null;$hasReleaseSpec=$false;"
                    + "$automaticDispatch=[pscustomobject]@{kind='automatic';field_kind='rf';independent_particles=$true}\n"
                    + block + "\n'RUNTIME_ACCEPTED'\n", encoding="utf-8")
                result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-File", str(script)],
                    cwd=root, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
                valid = label == "valid"
                self.assertEqual(result.returncode == 0, valid, result.stdout + result.stderr)
                self.assertEqual("RUNTIME_ACCEPTED" in result.stdout, valid)
                if not valid:
                    self.assertIn("Resolved runtime-profile snapshot identity differs", result.stderr)

    def test_unsupported_fractional_cache_policy_fails_before_native_work(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("simion_pa_basis_policy", source)
        self.assertIn("SIMION_PA_BASIS_POLICY_UNSUPPORTED", source)
        self.assertLess(
            source.index("SIMION_PA_BASIS_POLICY_UNSUPPORTED"),
            source.index("Invoke-SimionStep 'gem2pa'"),
        )

    def test_runner_consumes_frozen_snapshot_without_private_terminal_composition(self) -> None:
        runner = RUNNER.read_text(encoding="utf-8")
        for token in ("downstream_terminal_profiles.json","core.downstream_terminal","$hasDownstreamTerminal"):
            self.assertNotIn(token,runner)
        self.assertIn("$snapshotDesign=$resolvedRuntimeDocument.design_profile_resolution.resolved_design",runner)
        self.assertIn("$geometry.observations",runner)
        self.assertIn("$observations.handoff_plane_z_mm",runner)

    def test_default_run_ids_delimit_the_design_profile_variable(self) -> None:
        for name in (
            "run_finite_3d_transport.ps1",
            "run_simion_finite_3d_transport.ps1",
        ):
            source = (FINITE_RUNNERS[name]).read_text(encoding="utf-8-sig")
            self.assertIn("$($DesignProfileId.Replace('_','-'))__resolved-l3", source)
            self.assertNotIn("$DesignProfileId__resolved-l3", source)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_shared_host_lease_reports_one_manifest_bound_terminal_outcome(self) -> None:
        entry = REPO_ROOT / "src/msplatform/applications/resources/run_finite_3d_transport.ps1"
        script = r"""$ErrorActionPreference='Stop'
$ast=[Management.Automation.Language.Parser]::ParseFile('@@ENTRY@@',[ref]$null,[ref]$null)
$ast.FindAll({param($n) $n-is[Management.Automation.Language.FunctionDefinitionAst]},$true)|ForEach-Object{Invoke-Expression $_.Extent.Text}
$script:calls=0
function Write-RfStoreWorkerCompletion {
 param($Request,$Status,$Summary,$OutputPaths,$RequiredOutputPaths,$WriterCompletion,$WritersStopped,$OriginalFailure)
 $script:calls++
 if($Request.result_path-cne'fixture-result'-or$Status-cne'success'-or-not$WritersStopped-or$Summary.scientific_result-cne'functional_fail'-or
    $OutputPaths[0]-cne'actual-output'-or$RequiredOutputPaths[0]-cne'actual-output'-or$WriterCompletion.operations.Count-ne0-or
    $WriterCompletion.resource_releases.Count-ne0-or$Summary.total_elapsed_seconds-lt0){throw 'Original public terminal arguments changed'}
 return @{stage='complete'}
}
$state=@{native_attempted=$false;host_lease=$null;writer_unknown=$false;usage_path=$null;phase_timings=@{prepare=0.1};timer=[Diagnostics.Stopwatch]::StartNew();finalization_started=$false}
$context=@{result_path='fixture-result'};$summary=@{scientific_result='functional_fail'}
$null=Write-FiniteComsolCompletion -Context $context -State $state -RunId fixture -Status success -Summary $summary -Outputs @('actual-output') -Required @('actual-output')
if($script:calls-ne1-or-not$state.finalization_started){throw 'Terminal outcome was duplicated or left unfinished'}
""".replace('@@ENTRY@@', str(entry))
        result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script],
                                cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_dispatch_request_does_not_replace_design_manifest_input(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        block = source[source.index("      $dispatchRequestDocument=[ordered]@"):
                       source.index("      $dispatchRequestDocument|ConvertTo-Json")]
        script = (
            "$ErrorActionPreference='Stop'; $request='design.json'; "
            "$automaticDispatch=@{field_kind='rf'}; $sourceMeta=@{particle_count=17}; "
            "$TrajectoryQuality=0; $RuntimeProfileId='fixture'; $RfStepsPerPeriod=32; "
            + block + "\n@{design_request=$request; dispatch=$dispatchRequestDocument}|ConvertTo-Json -Depth 5"
        )
        result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script],
                                cwd=REPO_ROOT, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        payload = json.loads(result.stdout)
        self.assertEqual(payload["design_request"], "design.json")
        self.assertEqual(payload["dispatch"]["particle_count"], 17)
        self.assertIn("design_request=$request", source)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_continuation_observes_largest_missing_batch_without_repartition(self) -> None:
        from msplatform.execution.simion_dispatch import plan_simion_dispatch
        request = dict(solver="SIMION", field_kind="rf", rf_steps_per_period=40,
                       particle_count=8, independent_particles=True, trajectory_quality=8)
        initial = plan_simion_dispatch(request, [], available_memory_bytes=10*1024**3,
                                      total_physical_memory_bytes=20*1024**3, logical_processors=8)
        batches = [dict(index=i, particle_id_min=low, particle_id_max=high, count=high-low+1,
                        simion_particle_id_offset=low-1) for i,(low,high) in enumerate(((1,2),(3,6),(7,8)),1)]
        frozen = dict(role="simion_single_wave_particle_batch_plan", coverage="complete_population",
                      particle_count=8, batches=batches)
        source = RUNNER.read_text(encoding="utf-8-sig")
        block = source[source.index("    $pendingRuns=@($batchRuns|"):source.index("    # Keep each case's receipt independent:")]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/"dispatch.json").write_text(json.dumps(initial), encoding="utf-8")
            (root/"batch.json").write_text(json.dumps(frozen), encoding="utf-8")
            (root/"request.json").write_text(json.dumps(request), encoding="utf-8")
            (root/"profiles.json").write_text("[]", encoding="utf-8")
            before = {name:(root/name).read_bytes() for name in ("batch.json", "request.json")}
            script = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $env:RF_TEST_REPO 'src/msplatform/execution/resources/run_artifact_support.ps1')
$codeRoot=$env:RF_TEST_REPO;$runDir=$env:RF_TEST_ROOT;$logDir=$runDir;$solverDir=$runDir
$dispatchPlan=Join-Path $runDir 'dispatch.json';$batchPlan=Join-Path $runDir 'batch.json'
$dispatchRequest=Join-Path $runDir 'request.json';$resourceProfiles=Join-Path $runDir 'profiles.json'
$python='Invoke-FixturePython';$simion='unused';$name='primary'
$rfDriveKernelLua='unchanged-rf-kernel';$flyArguments=@('a','b','c','d','e','f','g');$continuationPredecessor='parent'
$script:resourceCalibrationRequired=$true;$script:resourceIdentityWasUnknown=$true
$continuationUnits=@{'primary.batch_01'=@{}}
$frozen=Get-Content $batchPlan -Raw|ConvertFrom-Json
$batchRuns=@($frozen.batches|ForEach-Object{@{batch=$_;fly2=('source_'+$_.index);lua_config=('config_'+$_.index)}})
$script:plannerCalls=[Collections.Generic.List[object]]::new()
function Invoke-FixturePython {
 $script:plannerCalls.Add(@($args))
 & $env:RF_TEST_PYTHON @args
 if($LASTEXITCODE-ne0){throw 'public scheduler failed'}
}
function Set-SimionBatchesFromPlan {throw 'continuation repartitioned the source'}
function Write-RunJson {param($Path,$Value,$Depth) $Value|ConvertTo-Json -Depth $Depth|Set-Content -LiteralPath $Path}
""" + block + r"""
if($script:plannerCalls.Count-ne1){throw 'fixed preparation was not called exactly once'}
$preparedArgs=@($script:plannerCalls[0])
if($preparedArgs-notcontains'--prepare-fixed-recovery-plan'){throw 'private planning bypassed public fixed preparation'}
$replay=@(for($i=0;$i-lt$preparedArgs.Count;$i++){if($preparedArgs[$i]-eq'--replay-batch-index'){[int]$preparedArgs[$i+1]}})
if(($replay-join',')-ne'2,3'){throw 'public preparation did not receive only missing units'}
if($firstSpecification.scheduler_batch.index-ne2-or$firstSpecification.scheduler_batch.count-ne4){throw 'did not observe actual largest missing batch'}
if($firstSpecification.environment.MULTIPOLE_SIMION_RF_DRIVE_KERNEL_LUA-ne'unchanged-rf-kernel'-or
   $firstSpecification.environment.MULTIPOLE_SIMION_RUN_CONFIG_LUA-ne'config_2'-or
   $firstSpecification.argument_list[6]-ne'--particles'-or$firstSpecification.argument_list[7]-ne'source_2'){
 throw 'scientific drive/source binding changed during preparation'
}
$process=[pscustomobject]@{root_process_id=12345;specification=[pscustomobject]@{scheduler_batch=$null}}
$observation=[pscustomobject]@{observed_peak_process_tree_working_set_bytes=1073741824;available_memory_bytes=10737418240;
 total_physical_memory_bytes=21474836480;observed_process_cpu_percent=8;observed_background_cpu_percent=2;completed_naturally=$false;
 process_record=$process}
& $replanAction $observation
if($script:plannerCalls.Count-ne2-or$script:plannerCalls[1]-notcontains'--recovered-missing-plan'-or
   $script:plannerCalls[1]-contains'--request'){throw 'calibration bypassed the original frozen plan'}
if($script:resourceCalibrationRequired-or$script:resourceIdentityWasUnknown){throw 'continuation calibration facts were not retained'}
if(-not[object]::ReferenceEquals($process,$observation.process_record)-or$process.root_process_id-ne12345-or
   $process.specification.scheduler_batch.index-ne2-or$process.specification.scheduler_batch.count-ne4){throw 'observed observed worker identity changed'}
$actual=Get-Content $dispatchPlan -Raw|ConvertFrom-Json
if($actual.estimation.observed_missing_batch_index-ne2-or-not$actual.estimation.recovered_missing_observation_completed){throw 'calibrated wrong unit'}
if($actual.limits.maximum_concurrency-le1-or$actual.limits.maximum_concurrency-gt$actual.limits.memory_capacity){throw 'observed capacity not respected'}
if(($actual.waves[0].batches|ConvertTo-Json -Depth 20 -Compress)-cne($frozen.batches|ConvertTo-Json -Depth 20 -Compress)){throw 'public dispatch changed frozen intervals'}
"""
            result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
                cwd=REPO_ROOT, env={**os.environ, "RF_TEST_ROOT": str(root), "RF_TEST_REPO": str(REPO_ROOT),
                    "RF_TEST_PYTHON": sys.executable, "PYTHONDONTWRITEBYTECODE": "1"}, capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertEqual({name:(root/name).read_bytes() for name in before}, before)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_full_continuation_skips_field_and_iob_native_work(self) -> None:
        script = r"""
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($env:RF_TEST_RUNNER,[ref]$tokens,[ref]$errors)
$guard=@($ast.FindAll({param($node) $node -is [Management.Automation.Language.IfStatementAst] -and
 $node.Extent.Text.StartsWith('if(-not$continuationAllReuse)') -and $node.Extent.Text.Contains("Invoke-SimionStep 'gem2pa'")},$true))
if($guard.Count-ne1){throw 'missing native field guard'}
$continuationAllReuse=$true
function Invoke-SimionStep {throw 'unexpected native field or IOB start'}
function Read-RfSimionFieldCheckpoint {throw 'unexpected field loading'}
function Protect-RfSimionFieldCheckpoint {throw 'unexpected PA verification'}
function Write-RfSimionFieldCheckpoint {throw 'unexpected field producer'}
. ([scriptblock]::Create($guard[0].Extent.Text))
exit 0
"""
        result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive", "-Command", script],
                                cwd=REPO_ROOT, env={**os.environ, "RF_TEST_RUNNER": str(RUNNER)},
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def _finite_wave_statement(self, *, with_completion=True):
        script = r"""
$ErrorActionPreference='Stop'
$tokens=$null; $errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($env:RF_TEST_RUNNER,[ref]$tokens,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$commands=@($ast.FindAll({param($n)
  $n-is[Management.Automation.Language.CommandAst]-and$n.GetCommandName()-eq'Invoke-SimionBatchPhase'
},$true))
if($commands.Count-ne1){throw 'Expected one actual finite flight wave'}
$command=$commands[0]
$wave=$command.Parent
while($null-ne$wave-and$wave-isnot[Management.Automation.Language.IfStatementAst]){$wave=$wave.Parent}
if($null-eq$wave){throw 'Missing finite wave conditional'}
$source=$wave.Extent.Text
if($env:RF_TEST_SKIP_COMPLETION-eq'1'){
  $arguments=$command.CommandElements
  $index=-1
  for($i=0;$i-lt$arguments.Count;$i++){
    if($arguments[$i]-is[Management.Automation.Language.CommandParameterAst]-and
       $arguments[$i].ParameterName-eq'OnProcessCompleted'){$index=$i;break}
  }
  if($index-lt0-or$index+1-ge$arguments.Count){throw 'Missing finite completion binding'}
  $start=$arguments[$index].Extent.StartOffset
  $end=$arguments[$index+1].Extent.EndOffset
  $source=$source.Remove($start-$wave.Extent.StartOffset,$end-$start)
}
[Console]::Write($source)
"""
        result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script],
            cwd=REPO_ROOT,
            env=dict(os.environ, RF_TEST_RUNNER=str(RUNNER), RF_TEST_SKIP_COMPLETION=str(int(not with_completion))),
            capture_output=True, timeout=30, text=True)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_continuation_dispatches_only_missing_batches(self) -> None:
        block = self._finite_wave_statement()
        script = r"""
$ErrorActionPreference='Stop';$simion='unused';$solverDir='.';$logDir='.';$resourceUsage='unused'
$runDir='.';$physicalRunDir=$runDir;$nativeWork='.';$dispatchPlan='unused';$rfDriveKernelLua='unused';$name='primary';$firstSpecification=$null;$replanAction=$null
$flyArguments=@('a','b','c','d','e','f','g')
$batchRuns=@(1,2|ForEach-Object{@{batch=@{index=$_;particle_id_min=$_;particle_id_max=$_};lua_config='unused';fly2='unused'}})
$batchState=[pscustomobject]@{runs=$batchRuns};$continuationPredecessor='parent'
$script:waveCalls=0
function Invoke-SimionStep {throw 'unexpected native start'}
function New-TransportBatchRuns {throw 'continuation rewrote a live batch input'}
function Invoke-SimionBatchPhase {
 param($PrepareRemaining,$FirstSpecification)
 $script:waveCalls++
 $observed=if($FirstSpecification){@{process_record=@{specification=@{scheduler_batch=@{index=2}}}}}else{$null}
 $prepared=& $PrepareRemaining $observed
 $actual=@($prepared.pending|ForEach-Object{$_.scheduler_batch.index})
 if(($actual -join ',')-ne$expected){throw "wrong pending batches: $actual"}
 return @{resource_budget_exceeded=$false;processes=@();prepared=$prepared}
}
foreach($expected in @('2','')) {
 $continuationUnits=@{'primary.batch_01'=@{}}
 if($expected-eq''){$continuationUnits['primary.batch_02']=@{}}
 $pendingRuns=@($batchRuns | Where-Object {-not $continuationUnits.ContainsKey(('primary.batch_{0:D2}' -f $_.batch.index))})
 $before=$script:waveCalls
""" + block + "\nif($expected-eq''-and$script:waveCalls-ne$before){throw 'all-reuse launched a wave'}\n}"
        script += "\n$expected='';$continuationPredecessor='parent';$firstSpecification=@{name='first-missing'};$continuationUnits=@{'primary.batch_01'=@{}};$pendingRuns=@($batchRuns[1])\n" + block
        result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script],
                                cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_control_launches_all_batches_after_retaining_primary_first_worker(self) -> None:
        block = self._finite_wave_statement()
        script = """
$ErrorActionPreference='Stop'
$script:calls=@()
function Invoke-SimionBatchPhase {
 param($PrepareRemaining,$FirstSpecification)
 $observed=if($null-ne$FirstSpecification){@{process_record=@{name='primary-first';specification=@{scheduler_batch=@{index=1}}}}}else{$null}
 $prepared=& $PrepareRemaining $observed
 $script:calls+=@{launched=@($prepared.pending|ForEach-Object{$_.scheduler_batch.index}); retained=[int]($null-ne$observed);
   kernel=@($prepared.pending|ForEach-Object{$_.environment.MULTIPOLE_SIMION_RF_DRIVE_KERNEL_LUA});
   configurations=@($prepared.pending|ForEach-Object{$_.environment.MULTIPOLE_SIMION_RUN_CONFIG_LUA})}
 return @{resource_budget_exceeded=$false;processes=@(@{exit_code=0});prepared=$prepared}
}
$simion='unused';$solverDir='.';$logDir='.';$resourceUsage='unused';$runDir='.';$physicalRunDir=$runDir;$nativeWork='.';$dispatchPlan='unused';$rfDriveKernelLua='frozen-drive-kernel';$continuationUnits=@{};$continuationPredecessor=$null
$flyArguments=@('a','b','c','d','e','f','g')
$batchRuns=@(1,2|ForEach-Object{@{batch=@{index=$_;particle_id_min=$_;particle_id_max=$_};lua_config=('config_'+$_);fly2='unused'}})
$batchState=[pscustomobject]@{runs=$batchRuns};$replanAction=$null;$pendingRuns=$batchRuns
function New-TransportBatchRuns {return $batchRuns}
""" + "\nforeach($name in @('primary','control')){\n$firstSpecification=if($name-eq'primary'){@{name='first'}}else{$null}\n" + block + "\n}\nConvertTo-Json -InputObject $script:calls -Depth 6"
        result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script],
                                cwd=REPO_ROOT, capture_output=True, text=True, timeout=30, check=False)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout), [
            {"launched": [2], "retained": 1, "kernel": ["frozen-drive-kernel"], "configurations": ["config_2"]},
            {"launched": [1, 2], "retained": 0, "kernel": ["frozen-drive-kernel"] * 2,
             "configurations": ["config_1", "config_2"]},
        ])

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_single_dispatch_waits_in_shared_executor_before_start(self) -> None:
        # Completion is tested independently; this fixture exercises the real admission loop.
        block = self._finite_wave_statement(with_completion=False)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            run = root / "run"
            scratch = root / "scratch"
            run.mkdir()
            scratch.mkdir()
            dispatch = run / "dispatch.json"
            dispatch.write_text(json.dumps({
                "role": "simion_repository_dispatch_plan",
                "estimation": {"kind": "exact_resource_profile",
                               "per_process_memory_budget_bytes": 64 * 1024**2,
                               "memory_safety_factor": 1.1},
                "limits": {"maximum_concurrency": 1, "launch_stagger_seconds": 5,
                           "memory_critical_seconds": 15, "memory_recovery_stable_seconds": 45,
                           "maximum_memory_recovery_attempts": 2,
                           "maximum_memory_danger_termination_attempts": 2,
                           "memory_admission_reserve_bytes": 1024**3,
                           "memory_critical_reserve_bytes": 512 * 1024**2,
                           "cpu_admission_percent": 95,
                           "minimum_process_cpu_percent": 6.25},
            }), encoding="utf-8")
            def quoted(path: Path) -> str:
                return "'" + str(path).replace("'", "''") + "'"
            script = (
                f". {quoted(REPO_ROOT / 'tools/repository/resource_budget_support.ps1')}\n"
                f"$runDir={quoted(run)};$physicalRunDir=$runDir;$nativeWork={quoted(scratch)};$logDir=$runDir;$solverDir=$runDir;"
                f"$resourceUsage={quoted(run / 'usage.json')};$dispatchPlan={quoted(dispatch)};"
                + """
function Assert-HostResourceHeavyStage {}
function Invoke-SimionStep {throw 'single-dispatch-bypassed-wave'}
function Get-SystemCpuPercent {return [double]0}
# This contract tests dispatch/admission, not OS process discovery or startup.
# Keep the real executor, with deterministic host observations and completion.
$script:now=[datetimeoffset]'2026-10-16T00:00:00Z'
function Get-RepositoryUtcNow {return $script:now}
function Start-Sleep {
 param([int]$Seconds=0,[int]$Milliseconds=0)
 $script:now=$script:now.AddSeconds($Seconds+$Milliseconds/1000.0)
}
function Start-Process {throw 'dispatch-contract-fixture-must-not-spawn'}
$script:memorySamples=0
$script:workerLaunchCount=0;$script:processSamples=0
$script:waitCalls=0;$script:disposeCalls=0
function Get-RepositoryAvailableMemoryBytes {
 $script:memorySamples++
 if($script:memorySamples-le2){return [int64](1GB)}
 return [int64](4GB)
}
function Start-RepositoryScheduledProcess {
 param($Specification)
 if($script:memorySamples-lt3){throw 'worker-started-before-memory-recovery'}
 $script:workerLaunchCount++
 $script:launchedOnMemorySample=$script:memorySamples
 $process=[pscustomobject]@{ExitCode=0}
 $process|Add-Member ScriptMethod WaitForExit {$script:waitCalls++}
 $process|Add-Member ScriptMethod Dispose {$script:disposeCalls++}
 [pscustomobject]@{name=$Specification.name;specification=$Specification;process=$process;
  root_process_id=101;started_at=(Get-RepositoryUtcNow);tracked_process_ids=@(101);
  active=$true;completed=$false;exit_code=$null;peak_working_set_bytes=[int64]0;
  peak_managed_memory_bytes=[int64]0;pressure_terminated=$false}
}
function Get-RepositoryProcessSnapshot {return @{fixture='process-snapshot'}}
function Get-ManagedSolverProcessSample {
 param([int[]]$RootProcessIds,[int[]]$TrackedProcessIds,$ProcessSnapshot)
 $script:processSamples++
 if($RootProcessIds.Count-ne1-or$RootProcessIds[0]-ne101-or$ProcessSnapshot.fixture-ne'process-snapshot'){throw 'wrong-worker-sampled'}
 [pscustomobject]@{tracked_process_ids=@(101);active_process_ids=@();
  working_set_bytes=[int64](16MB);managed_memory_bytes=[int64](16MB)}
}
$simion='fixture-launcher.exe';$name='primary';$rfDriveKernelLua='unused';$continuationUnits=@{};$continuationPredecessor=$null
$flyArguments=@('a','b','c','d','e','f','g')
$batchRuns=@(@{batch=@{index=1;particle_id_min=1;particle_id_max=1};lua_config='unused';fly2='unused'})
$batchState=[pscustomobject]@{runs=$batchRuns};$firstSpecification=$null;$replanAction=$null;$pendingRuns=$batchRuns
""" + block + """
$receipt=Get-Content -Raw $resourceUsage|ConvertFrom-Json
$pauses=@($receipt.scheduler_receipt.launch_pause_events|Where-Object {$_.reason-eq'available_memory_below_dynamic_admission'})
if($pauses.Count-lt1-or$wave.processes.Count-ne1-or$wave.processes[0].exit_code-ne0){throw 'missing-wait-or-completion'}
if($script:workerLaunchCount-ne1-or$script:launchedOnMemorySample-ne3-or$script:processSamples-ne1-or
   $script:waitCalls-ne1-or$script:disposeCalls-ne1){throw 'dispatch-or-completion-contract-changed'}
"""
            )
            result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script],
                                    cwd=REPO_ROOT, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", timeout=30, check=False,
                                    env=dict(os.environ, SIMULATION_PYTHON_EXE=sys.executable))
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_refine_returns_same_facade_grant_to_light_after_terminal_step(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        start = source.index("    $hostExecutionLease=Update-HostResourceStage -Lease $hostExecutionLease -Stage pa_refine")
        end = source.index("    if($RetentionClass-ne'compact'){", start)
        block = source[start:end]
        facade = REPO_ROOT / "tools/repository/host_execution_lease.ps1"
        for scenario in ("success", "failure", "inherited_light"):
            with self.subTest(scenario=scenario):
                script = f". '{facade}'\n$scenario='{scenario}'\n" + r'''
$script:events=@();$script:heavy=$false;$script:terminal=$false
$flyPhysics=@{refine_args=@('--nogui','--noprompt','refine','quad_monolithic.pa#')}
$hostExecutionLease=@{token='same-token';role='SIMION';stage='prepare';state_path='unused';
    inherited=($scenario-eq'inherited_light');status='acquired';reason=''}
function Invoke-HostResourceTransaction {
 param($StatePath,$Request)
 if($Request.token-ne'same-token'){throw 'token-changed'}
 if($Request.operation-eq'inherit'){
   if($Request.ContainsKey('budget')-and$Request.budget.heavy_stage-and-not$script:heavy){throw 'inherited-light-cannot-upgrade'}
   if($Request.ContainsKey('require_heavy_stage')-and-not$script:heavy){throw 'solver-without-heavy'}
   return @{}
 }
 if($Request.operation-ne'transition'){throw 'unexpected-operation'}
 if($Request.stage-eq'prepare'-and-not$script:terminal){throw 'released-before-terminal'}
 $script:heavy=[bool]$Request.budget.heavy_stage
 $script:events+="transition:$($Request.stage):$($script:heavy)"
 return @{status='acquired';reason=''}
}
function Invoke-SimionStep($name,$arguments){
 Assert-HostResourceHeavyStage -Lease $hostExecutionLease
 $script:events+="solver:$name"
 $script:terminal=$true
 if($scenario-eq'failure'){throw 'refine-fixture-failure'}
}
$caught=''
try {
''' + block + r'''
} catch {$caught=$_.Exception.Message}
if($scenario-eq'inherited_light'){
 if($caught-ne'inherited-light-cannot-upgrade'-or$script:events.Count-ne0){throw 'inherited-upgrade-bypassed'}
}else{
 if(($script:events-join',')-ne'transition:pa_refine:True,solver:refine,transition:prepare:False'){throw 'wrong-boundaries'}
 if($script:heavy-or$hostExecutionLease.stage-ne'prepare'){throw 'heavy-permission-not-returned'}
 if($scenario-eq'failure'-and$caught-ne'refine-fixture-failure'){throw 'failure-swallowed'}
 if($scenario-eq'success'-and$caught){throw $caught}
}
'''
                result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                                        cwd=REPO_ROOT, capture_output=True, timeout=20, check=False,
                                        env=dict(os.environ, SIMULATION_PYTHON_EXE=sys.executable))
                self.assertEqual(result.returncode, 0, repr(result.stdout) + repr(result.stderr))

    def test_simion_refine_and_flight_are_the_explicit_heavy_stages(self) -> None:
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertEqual(source.count("Enter-HostResourceStage -Role SIMION"), 1)
        self.assertEqual(source.count("Update-HostResourceStage -Lease $hostExecutionLease"), 4)
        self.assertLess(source.index("-Stage prepare -RunId"), source.index("  $codeRoot=Join-Path"))
        self.assertLess(source.index("-Stage flight `"), source.index("$primary=Invoke-TransportCase"))
        self.assertLess(source.rindex("$control=Invoke-TransportCase"), source.index("-Stage postprocess `"))
        policy = json.loads((REPO_ROOT / "src/msplatform/execution/resources/host_resource_policy.json").read_text(encoding="utf-8"))
        for stage in ("pa_refine", "flight"):
            self.assertTrue(policy["profiles"][policy["stages"]["SIMION/" + stage]]["heavy_stage"])
        self.assertNotIn("SIMION/prepare", policy["stages"])
        self.assertFalse(policy["profiles"][policy["stages"]["SIMION/postprocess"]]["heavy_stage"])

    def test_segmented_voltage_binding_uses_resolved_dynamic_electrodes(self) -> None:
        lua = (REPO_ROOT / "src/msplatform/adapters/simion/resources/simion_transport.lua").read_text(encoding="utf-8")
        runner = RUNNER.read_text(encoding="utf-8")
        self.assertIn("adj_elect[electrode_id] = voltage", lua)
        self.assertIn("electrode_id <= 1000", lua)
        self.assertIn("$design.segmentation.segmented_rod_array", runner)
        self.assertIn("zero_axial_drop_rf_on", runner)
        self.assertNotIn("--segmented-rods", runner)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is unavailable")
    def test_bare_and_shell_bind_only_the_actual_native_electrodes(self) -> None:
        from tests.components.rf_multipole_ion_optics.domain.test_simion_geometry import resolved_design,shell
        runner=RUNNER.read_text(encoding="utf-8")
        block=runner[runner.index("  $electrodesById=[ordered]@{}"):runner.index("  $normalizedGem=")]
        for enclosure in (None,shell()):
            for segmented in (False,True):
                design=resolved_design(enclosure,segmented=segmented)
                document=json.dumps(design)
                script="$ErrorActionPreference='Stop'\n$design='"+document+"'|ConvertFrom-Json -Depth 50\n"+"""
$geometry=$design.geometry_mm;$drive=$design.drive;$static=$design.static_electrodes_V
$rectangular=$false;$segmentedRodGeometry=($null-ne$design.segmentation.segmented_rod_array)
"""+block+"""
@{basis=$paBasisElectrodeIds;rod_lua=$rodLua;static_lua=$staticLua;static_count=@($staticRows).Count}|ConvertTo-Json -Compress
"""
                result=subprocess.run([shutil.which("pwsh"),"-NoProfile","-Command",script],cwd=REPO_ROOT,capture_output=True,text=True,timeout=90)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)
                binding=json.loads(result.stdout)
                expected=list(range(1,(5 if segmented else 3)+(1 if enclosure else 0)))
                self.assertEqual(binding["basis"],expected)
                self.assertEqual(binding["static_count"],1 if enclosure else 0)
                self.assertIn("rod_electrodes={",binding["rod_lua"])
                self.assertNotIn("output_electrode",binding["static_lua"])

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 is unavailable")
    def test_open_mechanical_exit_serializes_no_physical_aperture(self) -> None:
        runner=RUNNER.read_text(encoding="utf-8")
        start=runner.index("mechanical_exit_aperture_radius_lua=")+len("mechanical_exit_aperture_radius_lua=")
        block="$mechanicalRadiusLua="+runner[start:runner.index(";\n",start)]+"\n"
        self.assertIn("$flyPhysics.mechanical_exit_aperture_radius_lua",runner)
        for enabled,radius,expected in ((True,None,"nil"),(True,3.6,"3.6"),(False,None,"nil")):
            document=json.dumps({"aperture_radius_mm":radius} if enabled else {})
            script="$ErrorActionPreference='Stop'; Set-StrictMode -Version Latest;\n$mechanicalExitEnabled=$"+str(enabled).lower()+"\n$exitObservation='"+document+"'|ConvertFrom-Json\n"+block+"Write-Output $mechanicalRadiusLua"
            result=subprocess.run([shutil.which("pwsh"),"-NoProfile","-Command",script],cwd=REPO_ROOT,capture_output=True,text=True,timeout=90)
            self.assertEqual(result.returncode,0,result.stdout+result.stderr)
            self.assertEqual(result.stdout.strip(),expected)

    def test_segmented_rf_program_collapses_shared_pa_electrodes(self) -> None:
        runner = RUNNER.read_text(encoding="utf-8")
        self.assertIn("$electrodesById=[ordered]@{}", runner)
        self.assertIn("$electrodesById.Contains($electrodeId)", runner)
        self.assertIn("$electrodesById[[object]$electrodeId]", runner)
        self.assertIn(
            "RF electrode $electrodeId has inconsistent group or common-mode voltage.",
            runner,
        )
        self.assertIn("$electrodesById.Values|Sort-Object electrode_id", runner)

    def test_fractional_field_uses_original_checkpoint_and_rejects_old_cache_protocol(self) -> None:
        runner = RUNNER.read_text(encoding="utf-8")
        for token in (
            "simion_field_checkpoint_support.ps1",
            "Read-RfSimionFieldCheckpoint",
            "Protect-RfSimionFieldCheckpoint",
            "Write-RfSimionFieldCheckpoint",
            "SIMION_PA_BASIS_POLICY_UNSUPPORTED",
            "SIMION GEM must declare exactly one PA surface mode.",
        ):
            self.assertIn(token, runner)
        self.assertNotIn("function Get-VerifiedPaBasisFiles", runner)
        self.assertNotIn("function Get-TextSha256", runner)
        self.assertNotIn("Remove-Item -LiteralPath $paBasisCacheDir", runner)
        self.assertNotIn("-ItemType HardLink", runner)
        self.assertNotIn("Invoke-CommonPaFamilyCache", runner)
        self.assertLess(
            runner.index("Protect-RfSimionFieldCheckpoint -Checkpoint"),
            runner.index("Invoke-SimionStep 'build_runtime_iob'"),
        )

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_volume_source_freezes_receipt_and_preserves_particle_bytes(self) -> None:
        import copy

        from msplatform.components.rf_multipole.source_validation import validate_source
        from msplatform.inputs.rf_runtime import resolve_runtime_profile

        runtime = resolve_runtime_profile(REPO_ROOT, "rf_multipole_ion_optics",
                                          "octupole_no_acceleration_full_length_volume_snapshot_n100")
        selected = runtime["particle_source"]
        original = Path(selected["path"])
        recorded = Path(selected["recorded_source_receipt"]["path"])
        physical = Path(selected["volume_snapshot_receipt"]["path"])
        originals = {path: path.read_bytes() for path in (original, recorded, physical)}
        support = REPO_ROOT / "src/msplatform/execution/resources/run_artifact_support.ps1"
        source = RUNNER.read_text(encoding="utf-8")
        block = source[source.index("  $phaseInputs=$null"):source.index("  $sourceFamily=$null")]

        def quote(value):
            return "'" + str(value).replace("'", "''") + "'"

        for label, rejection in (
            ("valid", None),
            ("physical_missing", "Run input is missing"),
            ("physical_hash", "Frozen volume-source receipt differs from the selected source authority"),
            ("typed_missing", "Recorded finite RF requires the selected typed particle table and recorded receipt"),
            ("recorded_hash", "Frozen recorded-source receipt differs from the selected source authority"),
        ):
            with self.subTest(label=label), tempfile.TemporaryDirectory() as temporary:
                root = Path(temporary)
                inputs = root / "inputs"
                inputs.mkdir()
                binding = copy.deepcopy(selected)
                if label == "physical_missing":
                    binding["volume_snapshot_receipt"]["path"] = str(root / "absent.receipt.json")
                elif label == "physical_hash":
                    binding["volume_snapshot_receipt"]["sha256"] = "0" * 64
                elif label == "typed_missing":
                    del binding["recorded_source_receipt"]
                elif label == "recorded_hash":
                    binding["recorded_source_receipt"]["sha256"] = "0" * 64
                request = root / "runtime.json"
                request.write_text(json.dumps({"particle_source": binding}), encoding="utf-8")
                script = root / "freeze.ps1"
                script.write_text(
                    "$ErrorActionPreference='Stop';Set-StrictMode -Version Latest\n"
                    + ". " + quote(support) + "\n"
                    + "$inputDir=" + quote(inputs) + ";$sourceExtension='.parquet';"
                    + "$particleSource=Join-Path $inputDir 'particle_source.parquet';"
                    + "$particleSourceInput=" + quote(original) + ";$hasReleaseSpec=$false;"
                    + "$resolvedRuntimeDocument=Get-Content -Raw " + quote(request) + "|ConvertFrom-Json\n"
                    + "try {\n" + block
                    + "\n} catch { [Console]::Error.WriteLine($_.Exception.Message); exit 1 }\n"
                    + "'VOLUME_SOURCE_ACCEPTED'\n", encoding="utf-8",
                )
                result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-File", str(script)],
                                        cwd=root, capture_output=True, encoding="utf-8", timeout=30)
                self.assertEqual(result.returncode == 0, rejection is None, result.stdout + result.stderr)
                self.assertEqual("VOLUME_SOURCE_ACCEPTED" in result.stdout, rejection is None)
                frozen = inputs / "particle_source.parquet"
                frozen_recorded = inputs / "particle_source_recorded_receipt.json"
                frozen_physical = inputs / "particle_source_volume_snapshot_receipt.json"
                if rejection is None:
                    for current, author in ((frozen, original), (frozen_recorded, recorded), (frozen_physical, physical)):
                        self.assertEqual(current.read_bytes(), originals[author])
                    metadata = validate_source(
                        frozen, runtime["design_profile_resolution"]["resolved_design"], solver="simion",
                        recorded_source_receipt_path=frozen_recorded,
                        expected_recorded_receipt_sha256=binding["recorded_source_receipt"]["sha256"],
                        volume_snapshot_receipt_path=frozen_physical,
                    )
                    self.assertTrue(metadata["source_volume_snapshot"])
                    self.assertEqual(metadata["source_sha256"], binding["sha256"])
                    self.assertEqual(metadata["particle_count"], 100)
                else:
                    self.assertIn(rejection, result.stderr)
                    if label != "physical_hash":
                        self.assertFalse(frozen_physical.exists())
                    else:
                        self.assertEqual(frozen_physical.read_bytes(), originals[physical])
                    self.assertFalse((inputs / "particle_source_metadata.json").exists())
                    self.assertFalse((root / "results").exists())
                self.assertEqual({path: path.read_bytes() for path in originals}, originals)

    def test_build_and_fly_are_serialized_without_nested_reentry(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        watchdog = "\n".join(
            (REPO_ROOT / "src/msplatform/execution/resources" / name).read_text(encoding="utf-8")
            for name in ("resource_process_support.ps1", "simion_dispatch_support.ps1")
        )
        self.assertIn("Invoke-ResourceBudgetedProcess", source)
        self.assertIn("Start-Process @startArguments", watchdog)
        self.assertIn("$record.process.WaitForExit", watchdog)
        self.assertIn("Start-Sleep -Milliseconds 500", source)
        self.assertIn("'--nogui','--noprompt','fly'", source)
        self.assertNotIn("simion_run_fly.lua", source)

    def test_unknown_observed_writer_keeps_owner_protection(self):
        command = r"""
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($args[0],[ref]$tokens,[ref]$errors)
$owner=@($ast.EndBlock.Statements|Where-Object{$_-is[Management.Automation.Language.TryStatementAst]-and$_.CatchClauses.Count-and$_.CatchClauses[0].Extent.Text.Contains('$simionRunFailure=$_')})[-1]
$tail=$owner.CatchClauses[0].Extent.Text+'finally'+$owner.Finally.Extent.Text
$script:writerCompletionUnknown=$false;$resourceBudgetExceeded=$false;$summary='inert';$hostExecutionOutcome='failed'
$ResultPath='external';$physicalRunDir='run';$phaseName='flight';$phaseTimings=@{};$runTimer=[Diagnostics.Stopwatch]::StartNew()
function Set-RfRunPhase($Next) {}
$script:events=[Collections.Generic.List[string]]::new()
function Write-RunJson {param($Path,$Value,[switch]$Atomic,$Depth) if($Path-ne'inert'-or$Value.status-ne'writer_completion_unknown'-or$Value.failure_reason-ne'primary'){throw 'missing summary'};$script:events.Add('result')}
function Complete-FailedRun {throw 'published terminal'}
function Remove-RunPackageExecutionAlias {$script:events.Add('alias')}
function Exit-HostExecutionLease {$script:events.Add('host')}
foreach($data in @("`$e.Data['simion_first_batch_drain_error']='drain failed'", "`$e.Data['simion_wave_writer_completion_confirmed']=`$false;`$e.Data['simion_wave_drain_error']='drain failed'")){
 $script:events.Clear();$script:writerCompletionUnknown=$false
 try{. ([scriptblock]::Create("try{`$e=[Exception]::new('primary');$data;throw `$e}"+$tail))}catch{if($_.Exception.Message-ne'primary'){throw}}
 if(($script:events-join',')-ne'result'){throw 'unknown writer protection released'}
}
exit 0
"""
        command = command.replace("$args[0]", "'" + str(RUNNER).replace("'", "''") + "'")
        result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", command], cwd=REPO_ROOT, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_default_dispatch_retains_first_observed_batch_before_parallel_replan(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        discover = "msplatform.execution.resource_profile discover"
        schedule = "msplatform.execution.simion_dispatch"
        self.assertIn(discover, source)
        self.assertIn("--profiles $resourceProfiles", source)
        self.assertLess(source.index(discover), source.index(schedule))
        self.assertIn("initial_observation", source)
        self.assertIn("$automaticDispatch=[pscustomobject]@{kind='automatic';field_kind='rf';independent_particles=$true}", source)
        self.assertIn("Invoke-SimionBatchPhase", source)
        self.assertIn("--observed-initial-peak-bytes", source)
        self.assertIn("--first-batch-completed", source)
        self.assertNotIn("RESOURCE_CALIBRATION_ONLY", source)
        self.assertIn("& $python @batchArguments | Out-Null", source)
        self.assertNotIn("maximum_process_tree_working_set_bytes=[int64]", source)
        self.assertNotIn("$request[$name]=[int]$automaticDispatch.$name", source)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_incomplete_typed_wave_cannot_start_the_public_merge(self) -> None:
        command = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($env:RF_TEST_RUNNER,[ref]$tokens,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$owner=@($ast.FindAll({param($n)
  $n-is[Management.Automation.Language.StringConstantExpressionAst]-and$n.Value-eq'msplatform.io.rf_simion_observations'
},$true))
if($owner.Count-ne1){throw 'Ambiguous canonical observation merge'}
$loop=$owner[0]
while($null-ne$loop-and$loop-isnot[Management.Automation.Language.ForEachStatementAst]){$loop=$loop.Parent}
if($null-eq$loop){throw 'Missing the actual observation merge loop'}
$name='primary';$python='Invoke-FixtureMerge'
function Invoke-FixtureMerge {throw 'merge-called-with-incomplete-wave'}
$root=$env:RF_TEST_TEMP
$merges=@(@{output=(Join-Path $root 'combined.parquet');role='state'})
$available=New-Item -ItemType File -Path (Join-Path $root 'batch_01.parquet')
$batchRuns=@(
  @{state=$available.FullName;batch=@{particle_id_min=1;particle_id_max=1;simion_particle_id_offset=0}},
  @{state=(Join-Path $root 'batch_02.parquet');batch=@{particle_id_min=2;particle_id_max=2;simion_particle_id_offset=1}}
)
try{. ([scriptblock]::Create($loop.Extent.Text))}
catch{if($_.Exception.Message-notlike'*Parquet is incomplete across batches*'){throw};exit 0}
throw 'incomplete wave was accepted'
"""
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", command],
                                    cwd=REPO_ROOT, env={**os.environ, "RF_TEST_RUNNER": str(RUNNER),
                                                       "RF_TEST_TEMP": directory},
                                    capture_output=True, text=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_scheduler_rejects_reused_process_ids(self) -> None:
        support = (REPO_ROOT / "src/msplatform/execution/resources/resource_process_support.ps1").read_text(
            encoding="utf-8"
        )
        self.assertIn("TrackedProcessStartedAtUtcTicks", support)
        self.assertIn("tracked_process_started_at_utc_ticks", support)
        self.assertIn("$staleProcessIds", support)

    def test_governed_profile_is_the_only_physical_entry(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        for token in ("ProjectId", "DesignProfileId", "ParticleSourcePath"):
            self.assertIn(token, source)
        for legacy in (
            "ProjectRoot",
            "ResolvedDesignPath",
            "ParticleMassAmu",
            "Adapter",
            "FieldScreenRunId",
            "AxialAccelerationContractPath",
            "EntranceConnectorLengthMm",
            "ExitConnectorLengthMm",
            "EndplateAcceleration",
        ):
            self.assertNotIn(legacy, source)
        self.assertIn("msplatform.applications.rf_profile_authoring", source)
        self.assertIn("msplatform.components.rf_multipole.design_request_files", source)
        self.assertIn("msplatform.components.rf_multipole.source_validation", source)

    def test_typed_mode_is_forwarded_to_both_solver_compilers(self) -> None:
        for runner_name in (
            "run_finite_3d_transport.ps1",
            "run_simion_finite_3d_transport.ps1",
        ):
            source = (FINITE_RUNNERS[runner_name]).read_text(encoding="utf-8")
            self.assertIn("$profile.profile.mode_id", source)
            self.assertIn("$profile.paths.operating_mode_registry", source)
            self.assertIn("--operating-mode-registry", source)
            self.assertIn("--mode-id", source)
            self.assertIn("operating_mode_registry=$modeRegistry", source)
            self.assertIn("operating_mode_id=$modeId", source)

    def test_tool_paths_are_numerical_runtime_parameters(self) -> None:
        source = RUNNER.read_text(encoding="utf-8").replace("\\", "/")
        template_support = (
            REPO_ROOT / "src/msplatform/applications/resources/rf_simion_run_inputs.ps1"
        ).read_text(encoding="utf-8")
        self.assertIn("[string]$SimionExe", source)
        self.assertNotIn("[string]$TemplateIob", source)
        self.assertIn(
            "src/msplatform/applications/resources/rf_simion_run_inputs.ps1", source
        )
        self.assertIn("Copy-RegisteredMultipoleSimionLayout", source)
        self.assertIn("msplatform.applications.simion_layout_materialization", template_support)
        self.assertIn("build_simion_runtime_iob.lua", source)
        self.assertIn("simion_layout_template_reference", source)
        self.assertIn("simion_layout_template_con", source)
        self.assertNotIn("C:\\Program Files\\SIMION-2020", source)

    def test_manifest_lifecycle_preserves_partial_outputs(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        self.assertEqual(source.count("Write-RfStoreWorkerCompletion -Request $storeRequest"), 2)
        self.assertNotIn("Complete-RunArtifactPowerShellOwner", source)
        self.assertNotIn("Complete-FailedRun", source)
        for output in (
            'simion_summary__$primaryName.json',
            'simion_summary__$controlName.json',
            'particle_states__$primaryName.parquet',
            'particle_states__$controlName.parquet',
            'trajectory_samples__$primaryName.parquet',
            'trajectory_samples__$controlName.parquet',
        ):
            self.assertIn(output, source)

    def test_census_and_handoff_are_exact_resolved_projections(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        self.assertIn("$interfaces.exit.handoff_plane_z_mm", source)
        self.assertIn("$interfaces.exit.census_plane_z_mm", source)
        self.assertIn("handoff_plane_mm=$handoffPlaneMm", source)
        self.assertIn("census_plane_mm=$censusPlaneMm", source)

    def test_gem_z_spacing_maps_to_the_flight_axis_controls(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        self.assertIn("DefaultParameterSetName='Profile'", source)
        for axis in ("X", "Y", "Z"):
            self.assertIn(
                f"ParameterSetName='AnisotropicCell')]\n"
                f"  [ValidateScript({{[double]::IsFinite($_) -and $_ -gt 0}})][double]$CellMm{axis}",
                source,
            )
            self.assertIn(f"--cell-mm-{axis.lower()} $resolvedCellMm{axis}", source)
        self.assertIn("trajectory_plane_step_mm=$resolvedCellMmZ", source)
        self.assertIn("axial_axis='x'", source)
        self.assertIn('axial_axis="$($flyPhysics.axial_axis)"', source)
        self.assertIn("maps GEM +z to flight +x", source)

    def test_runner_accepts_small_positive_and_large_exploration_numerics(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        parameter_block = source[: source.index(")\n\nSet-StrictMode")] + ")\n'BOUND'\n"
        with tempfile.TemporaryDirectory() as directory:
            probe = Path(directory) / "parameter_probe.ps1"
            probe.write_text(parameter_block, encoding="utf-8")
            result = subprocess.run(
                [
                    "pwsh", "-NoProfile", "-NonInteractive", "-File", str(probe),
                    "-ProjectId", "probe", "-RuntimeProfileId", "probe",
                    "-DesignProfileId", "probe", "-ParticleSourcePath", "probe",
                    "-EngineeringBudgetPath", "probe", "-CellMm", "0.000001",
                    "-MaximumTimeUs", "0.000001", "-TrajectoryQuality", "10001",
                    "-StoreWorkerRequest", "probe", "-LayoutTemplateReferencePath", "probe",
                ],
                cwd=REPO_ROOT,
                check=False,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20,
            )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("BOUND", result.stdout)

    def test_solver_numerics_artifact_excludes_dispatch_control(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        self.assertIn("simion_execution_batch_plan.json", source)
        self.assertNotIn("solverNumericsDocument.execution_batching", source)

    def test_final_run_id_is_always_forwarded_to_budget_authorization(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        self.assertNotIn("$runIdWasExplicit", source)
        self.assertIn("$budgetArguments+=@('--run-id',$RunId)", source)
        self.assertIn("authorized_run_id", source)
        self.assertLess(
            source.index("authorized_run_id"),
            source.index("Invoke-SimionStep 'gem2pa'"),
        )

    def test_pa_grid_budget_is_audited_before_simion_starts(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        for token in (
            "Get-SimionPaGridAudit",
            "maximum_pa_grid_points",
            "simion_grid_audit.json",
            "multipole_simion_pa_grid_audit",
            "SIMION PA grid point budget exceeded",
        ):
            self.assertIn(token, source)
        audit = source.index(
            "$gridAuditDocument=Get-SimionPaGridAudit -GemPath $gem"
        )
        persisted = source.index(
            "Set-Content -LiteralPath $gridAudit -Encoding UTF8",
            audit,
        )
        rejected = source.index("if($gridAuditDocument.status-eq'FAIL')", persisted)
        simion_start = source.index("Invoke-SimionStep 'gem2pa'")
        self.assertLess(audit, persisted)
        self.assertLess(persisted, rejected)
        self.assertLess(rejected, simion_start)
        self.assertIn("simion_grid_audit=$gridAudit", source)

    def test_pa_grid_budget_accepts_below_cap_and_rejects_over_cap(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        start = source.index("function Get-SimionPaGridAudit")
        end = source.index("\n$python=", start)
        audit_function = source[start:end]
        with tempfile.TemporaryDirectory() as directory:
            gem = Path(directory) / "anisotropic.gem"
            gem.write_text(
                "pa_define(101, 41, 51, planar, non-mirrored)\n",
                encoding="ascii",
            )

            def audit(maximum: int | None) -> dict:
                maximum_argument = "$null" if maximum is None else str(maximum)
                command = (
                    f"{audit_function}\n"
                    f"Get-SimionPaGridAudit -GemPath '{gem}' "
                    f"-MaximumPaGridPoints {maximum_argument} | "
                    "ConvertTo-Json -Compress"
                )
                result = subprocess.run(
                    [
                        "pwsh",
                        "-NoProfile",
                        "-NonInteractive",
                        "-Command",
                        command,
                    ],
                    cwd=REPO_ROOT,
                    check=False,
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=20,
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                return json.loads(result.stdout)

            grid_points = 101 * 41 * 51
            below_cap = audit(grid_points + 1)
            self.assertEqual(below_cap["status"], "PASS")
            self.assertEqual(below_cap["grid_points"], grid_points)
            self.assertEqual(
                below_cap["maximum_pa_grid_points"],
                grid_points + 1,
            )
            over_cap = audit(grid_points - 1)
            self.assertEqual(over_cap["status"], "FAIL")
            self.assertEqual(over_cap["grid_points"], grid_points)
            unconfigured = audit(None)
            self.assertEqual(unconfigured["status"], "NOT_CONFIGURED")
            self.assertIsNone(unconfigured["maximum_pa_grid_points"])

    def test_rejected_handoff_writes_a_unique_terminal_event(self) -> None:
        program = (REPO_ROOT / "src/msplatform/adapters/simion/resources/simion_transport.lua").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "write_particle_state(ion_number, 'terminal', 'lost', "
            "'acceptance_aperture', handoff)",
            program,
        )
        self.assertIn("inside_handoff_aperture(handoff)", program)
        self.assertIn("handoff_aperture.radius_mm", program)
        self.assertIn("terminal_written[ion_number] = true", program)
        self.assertIn("if terminal_written[particle] then return end", program)
        self.assertIn(
            "if previous_state[particle] then "
            "finalize_particle(particle, previous_state[particle]) end",
            program,
        )

    def test_raw_and_paired_transmission_cannot_diverge(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        metrics = (REPO_ROOT / "src/msplatform/analysis/rf_transport_metrics.py").read_text(
            encoding="utf-8"
        )
        self.assertIn("msplatform.analysis.rf_transport_metrics", source)
        self.assertIn("def _handoff_transmission", metrics)
        self.assertIn('row["event"] == "handoff"', metrics)
        self.assertNotIn("Import-Csv", source)

    def test_waveform_and_all_drive_scalars_come_from_resolved_design(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        lua = (REPO_ROOT / "src/msplatform/adapters/simion/resources/simion_transport.lua").read_text(encoding="utf-8")
        for field in (
            "waveform",
            "rf_amplitude_V_zero_to_peak_per_group",
            "dc_amplitude_V_per_group",
            "common_mode_offset_V",
            "frequency_Hz",
            "phase_rad",
        ):
            self.assertIn(field, source)
        self.assertIn("transport_waveform == 'sine'", lua)
        self.assertIn("transport_waveform == 'cosine'", lua)
        kernel = (REPO_ROOT / "src/msplatform/adapters/simion/resources/rf_drive.lua").read_text(encoding="utf-8")
        self.assertIn("RF drive waveform must be sine or cosine", kernel)
        self.assertIn("config.waveform == 'sine' and math.sin or math.cos", kernel)

    def test_mechanically_segmented_rods_always_receive_full_length_rf(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        comsol = (REPO_ROOT / "src/msplatform/adapters/comsol/matlab/solve_finite_3d_transport.m").read_text(
            encoding="utf-8"
        )
        self.assertIn(
            "$segmentedRodGeometry=($null-ne$design.segmentation.segmented_rod_array)",
            source,
        )
        self.assertIn("if($segmentedRodGeometry){", source)
        self.assertIn(
            "$segmented=($axialTopology-eq'segmented_rod_axial_acceleration')",
            source,
        )
        self.assertIn(
            "segmentedRodGeometry = isfield(design.segmentation,'segmented_rod_array')",
            comsol,
        )
        self.assertIn("if segmentedRodGeometry", comsol)
        self.assertIn(
            "segmentedAccelerationEnabled = strcmp("
            "axialTopology,'segmented_rod_axial_acceleration');",
            comsol,
        )

    def test_comsol_uses_the_single_frozen_enclosure_projector(self) -> None:
        comsol=(REPO_ROOT/"src/msplatform/adapters/comsol/matlab/solve_finite_3d_transport.m").read_text(encoding="utf-8")
        helper=(REPO_ROOT/"src/msplatform/adapters/comsol/matlab/build_multipole_enclosure.m").read_text(encoding="utf-8")
        self.assertIn("build_multipole_enclosure(geom,enclosureLayout.bodies,'enclosure')",comsol)
        self.assertIn("create_comsol_cylindrical_shell",helper)
        for field in ("inner_radius_mm","outer_radius_mm","z_max_mm","z_min_mm"):
            self.assertIn("body."+field,helper)
        self.assertNotIn("cylindrical_grounded_shield_through",comsol)
        self.assertIn("domain.radius_mm",comsol)
        self.assertIn("contract.ground_V==0",comsol)
        self.assertNotIn("exit_outer_endcap_aperture_plate_connector_V",comsol)

    def test_metrics_are_unqualified_without_explicit_evidence(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        self.assertIn("$qualification='UNQUALIFIED'", source)
        self.assertIn("rf_transport_evidence", source)
        self.assertIn("rf_axial_acceleration", source)
        self.assertIn("msplatform.analysis.rf_transport_metrics", source)
        self.assertNotIn("function ConvertTo-TransportMetricCase", source)
        self.assertNotIn("MinimumRfTransmission", source)
        self.assertNotIn("MinimumImprovementOverZeroRf", source)

    def test_validator_output_is_not_returned_as_case_data(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        self.assertIn("--output $stateReport|Out-Null", source)
        self.assertIn("return Get-Content -LiteralPath $caseSummary", source)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_finite_simion_refuses_retired_comsol_predecessor_parameter(self) -> None:
        # Finite calculations are independent; the separate comparison owner
        # validates both selected manifests after calculation.
        # Compare PowerShell's structured binding error, not localized console prose.
        script = """
$ErrorActionPreference = 'Stop'
try {
    & $env:MSPLATFORM_RF_RETIRED_COMMAND -ReferenceComsolRunId retired
} catch {
    [pscustomobject]@{
        error_id = $_.FullyQualifiedErrorId.Split(',')[0]
        parameter = $_.Exception.ParameterName
    } | ConvertTo-Json -Compress
    exit 1
}
"""
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-NonInteractive",
                "-Command", script], cwd=directory, capture_output=True, text=True,
                encoding="utf-8", errors="replace", timeout=30,
                env={**os.environ, "MSPLATFORM_RF_RETIRED_COMMAND": str(RUNNER)})
        self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
        self.assertEqual(json.loads(result.stdout), {
            "error_id": "NamedParameterNotFound", "parameter": "ReferenceComsolRunId",
        })

    def test_project_wrappers_are_thin_profile_consumers(self) -> None:
        wrapper_path = REPO_ROOT / "src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1"
        wrapper = wrapper_path.read_text(encoding="utf-8-sig")
        self.assertIn("RuntimeProfileId", wrapper)
        self.assertIn("ParameterSetName='Profile'", wrapper)
        self.assertIn("rf_store_worker.ps1", wrapper)
        self.assertNotIn("AxialAccelerationContractPath", wrapper)

    def test_5ev_projection_requires_and_consumes_explicit_operating_point(self) -> None:
        runner = RUNNER.read_text(encoding="utf-8")
        self.assertIn("$sourceProjectionArguments", runner)
        self.assertIn("--expected-source-family-sha256", runner)
        self.assertGreaterEqual(runner.count("--source-family"), 2)
        self.assertGreaterEqual(runner.count("--operating-point"), 2)
        project = REPO_ROOT / "src/msplatform/components/rf_multipole/variants/quadrupole"
        resolved_path = project / "config" / "resolved_design_official.json"
        family_path = project / "config" / "interface_readiness_particle_source.json"
        resolved = json.loads(resolved_path.read_text(encoding="utf-8"))
        speed = math.sqrt(
            2.0 * 5.0 * ELEMENTARY_CHARGE_C / (100.0 * AMU_KG)
        )
        with tempfile.TemporaryDirectory() as directory:
            source = Path(directory) / "source.csv"
            with source.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(
                    stream, fieldnames=COLUMNS, lineterminator="\n"
                )
                writer.writeheader()
                for particle_id in range(1, 101):
                    writer.writerow(
                        {
                            "particle_id": particle_id,
                            "birth_time_s": "0",
                            "x_mm": "0",
                            "y_mm": "0",
                            "z_mm": resolved["interfaces_mm"]["entrance"][
                                "release_plane_z_mm"
                            ],
                            "vx_m_s": "0",
                            "vy_m_s": "0",
                            "vz_m_s": format(speed, ".17g"),
                            "mass_amu": "100",
                            "charge_state": "1",
                        }
                    )
            with self.assertRaisesRegex(
                ValueError, "resolved closed interval"
            ):
                render_canonical_source(source, resolved_path)
            fly, states, count = render_canonical_source(
                source,
                resolved_path,
                source_family_path=family_path,
                operating_point_id="rf_to_oatof_100amu_5eV",
                expected_source_family_sha256=hashlib.sha256(
                    family_path.read_bytes()
                ).hexdigest(),
            )
            self.assertEqual(count, 100)
            self.assertIn("ke=5", fly)
            self.assertIn("ke=5", states)
            with self.assertRaisesRegex(ValueError, "requires both"):
                render_canonical_source(
                    source,
                    resolved_path,
                    source_family_path=family_path,
                )
            with self.assertRaisesRegex(ValueError, "differs from the frozen"):
                render_canonical_source(
                    source,
                    resolved_path,
                    source_family_path=family_path,
                    operating_point_id="rf_to_oatof_100amu_5eV",
                    expected_source_family_sha256="0" * 64,
                )

            class DriftingSourceFamily:
                def __init__(self) -> None:
                    self.read_count = 0

                def read_bytes(self) -> bytes:
                    self.read_count += 1
                    return (
                        family_path.read_bytes()
                        if self.read_count == 1
                        else b'{"schema_version":1,"operating_points":{}}'
                    )

            drifting_family = DriftingSourceFamily()
            _, _, drift_count = render_canonical_source(
                source,
                resolved_path,
                source_family_path=drifting_family,  # type: ignore[arg-type]
                operating_point_id="rf_to_oatof_100amu_5eV",
                expected_source_family_sha256=hashlib.sha256(
                    family_path.read_bytes()
                ).hexdigest(),
            )
            self.assertEqual(drift_count, 100)
            self.assertEqual(drifting_family.read_count, 1)

            fly, states, count = render_canonical_source(
                source, resolved_path, source_family_path=family_path,
                operating_point_id="rf_to_oatof_100amu_5eV",
                expected_source_family_sha256=hashlib.sha256(family_path.read_bytes()).hexdigest(),
                particle_id_min=21, particle_id_max=40,
            )
            self.assertEqual(count, 20)
            self.assertIn("[21]", states)
            self.assertIn("[40]", states)
            self.assertNotIn("[20]", states)
            self.assertEqual(fly.count("standard_beam"), 20)
            _, local_states, _ = render_canonical_source(
                source, resolved_path, source_family_path=family_path,
                operating_point_id="rf_to_oatof_100amu_5eV",
                expected_source_family_sha256=hashlib.sha256(family_path.read_bytes()).hexdigest(),
                particle_id_min=21, particle_id_max=40, simion_particle_id_offset=20,
            )
            self.assertIn("[1]", local_states)
            self.assertIn("[20]", local_states)
            self.assertNotIn("[21]", local_states)
            with self.assertRaisesRegex(ValueError, "offset exceeds"):
                render_canonical_source(
                    source, resolved_path, source_family_path=family_path,
                    operating_point_id="rf_to_oatof_100amu_5eV",
                    expected_source_family_sha256=hashlib.sha256(family_path.read_bytes()).hexdigest(),
                    particle_id_min=21, particle_id_max=40, simion_particle_id_offset=21,
                )
            with self.assertRaisesRegex(ValueError, "batch interval"):
                render_canonical_source(
                    source, resolved_path, source_family_path=family_path,
                    operating_point_id="rf_to_oatof_100amu_5eV",
                    expected_source_family_sha256=hashlib.sha256(family_path.read_bytes()).hexdigest(),
                    particle_id_min=1,
                )

    def test_primary_only_case_set_skips_control_and_records_null_control(self) -> None:
        runner = RUNNER.read_text(encoding="utf-8")
        self.assertIn(
            "[ValidateSet('primary_and_zero_axial_control','primary_and_rf_off_energy_control','primary_only')]",
            runner,
        )
        self.assertIn("if($CaseSet-eq'primary_and_zero_axial_control')", runner)
        self.assertIn("elseif($CaseSet-eq'primary_and_rf_off_energy_control')", runner)
        self.assertIn("$control=Invoke-TransportCase $controlName 0 1", runner)
        self.assertIn("--metric-kind rf_off_energy_control", runner)
        self.assertIn("case_set=$CaseSet", runner)

    def test_parallel_batching_is_single_wave_and_revalidates_the_merged_state(self) -> None:
        runner = RUNNER.read_text(encoding="utf-8")
        support = (REPO_ROOT / "src/msplatform/execution/resources/simion_dispatch_support.ps1").read_text(encoding="utf-8")
        self.assertIn("msplatform.execution.partitioning", runner)
        self.assertIn("SIMION shared single-wave batch plan differs from the canonical source.", runner)
        self.assertIn("--particle-id-min", runner)
        self.assertIn("Invoke-SimionBatchPhase", runner)
        self.assertIn("SIMION shared single-wave batch plan", runner)
        self.assertIn("SIMION $name particle-state contract failed.", runner)
        self.assertNotIn("--merge-rebase-csv", runner)
        self.assertIn("msplatform.io.rf_simion_observations", runner)
        self.assertIn("--merge-summaries", runner)
        self.assertIn(
            "'--observed-initial-peak-bytes',([string]$initialObservation.observed_peak_process_tree_working_set_bytes)",
            runner,
        )
        self.assertIn(
            "--from-dispatch-plan $dispatchPlan",
            runner,
        )
        self.assertNotIn("Add-Content -LiteralPath $caseState", runner)
        self.assertIn("execution_wave", support)
        self.assertIn("$control=$null;$controlName=$null", runner)
        self.assertIn(
            "Primary-only SIMION runs cannot consume a paired-case evidence contract.",
            runner,
        )
        self.assertIn("--metric-kind primary", runner)
        self.assertIn("$controlTransmission=$null", runner)
        self.assertIn('"simion_summary__$primaryName.json"', runner)
        self.assertIn("Primary SIMION case did not produce a transmission.", runner)
        self.assertIn("if($CaseSet-ne'primary_only')", runner)
        self.assertIn(
            "Paired SIMION case set did not produce a control transmission.", runner
        )

    def test_field_solve_uses_stationary_entry_not_native_transport(self):
        source = RUNNER.read_text(encoding="utf-8-sig")
        self.assertIn("[ValidateSet('transport')][string]$StopStage", source)
        self.assertNotIn("StopStage-eq'field_solve'", source)
        from msplatform.applications.rf_transport import _finite_arguments
        with tempfile.TemporaryDirectory() as directory:
            runtime = Path(directory) / "runtime.json"
            runtime.write_text(json.dumps(dict(
                project_id="rf_multipole_ion_optics", runtime_profile_id="field", design_profile_id="quad",
                engineering_budget=dict(path="budget.json"), stop_stage="field_solve",
                particle_source=dict(path="source.csv"),
                solver_numerics=dict(simion=dict(values=dict(
                    trajectory=dict(rf_steps_per_period=80, maximum_global_time_us=1.0),
                    cell_mm_xyz=[0.4, 0.4, 0.4], trajectory_quality=10))))), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "rf-stationary"):
                _finite_arguments(dict(ResolvedRuntimeProfilePath=runtime), "simion", json.loads(runtime.read_bytes()))


if __name__ == "__main__":
    unittest.main()
