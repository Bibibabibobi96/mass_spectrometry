"""Actual GUI report/normal/analyze consumer wiring; vendor and owner boundaries explicit."""
import json
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
CLI = PROJECT.parents[3] / "src/msplatform/applications/resources/rf_interface_comsol_stage.ps1"


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


def observation_fixture(root, *, accepted=True):
    value = dict(role="rf_interface_gui_parity", status="PASS" if accepted else "FAIL",
                 scientific_result="NOT_EVALUATED", numerical_equivalence_status="NOT_EVALUATED",
                 gui_operation_completed=True, original_acceptance_verified=accepted,
                 source_binding_verified=True, observed_state_parity_verified=False,
                 native_birth_echo_unavailable_saved_observation=True, particle_ids=[41, 9], particles=2,
                 original_acceptance=dict(particles=2, expected_particles=2, hits=1 if accepted else 0,
                                          expected_hits=1),
                 terminal_outcomes=[dict(status="unknown"), dict(status="transmitted")],
                 common_stored_time_count=4, compared_finite_state_count=5,
                 maximum_position_error_mm=3e-4, maximum_velocity_error_m_s=0.03,
                 rms_position_component_error_mm=1e-4, rms_velocity_component_error_m_s=0.01,
                 active_mask_difference_count=1, terminal_observation_difference_count=1,
                 project_outcome_difference_count=1,
                 snapshot_files=["gui_observations_saved.mat", "gui_observations_computed.mat"])
    root.mkdir(parents=True, exist_ok=True)
    for name in value['snapshot_files']:
        # The PS reader verifies declared roles/presence; real MAT roundtrip is
        # tested in RfInterfaceGuiParityTest, not forged by this file sentinel.
        (root / name).write_bytes(b"TEST_ONLY opaque presence sentinel")
    (root / "gui_verification.json").write_text(json.dumps(value), encoding="utf-8")
    return value


def run_command(command):
    return subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
                          capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
                          cwd=PROJECT.parents[3])


READER = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$t=$null;$e=$null;$ast=[Management.Automation.Language.Parser]::ParseFile(ENTRY,[ref]$t,[ref]$e)
if($e.Count){throw 'actual CLI parse failed'}
$f=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Read-InterfaceGuiParityReport'},$true)
. ([scriptblock]::Create($f.Extent.Text))
$summaryFunction=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-ceq'Get-InterfaceGuiSummary'},$true)
. ([scriptblock]::Create($summaryFunction.Extent.Text))
"""


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell7 required")
class InterfaceGuiParityReportTests(unittest.TestCase):
    def test_real_report_reader_and_normal_consumer_separate_diagnostics_from_acceptance(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            observation_fixture(root / 'results')
            report = root / 'logs' / 'report.txt'
            report.parent.mkdir()
            report.write_text('TEST_ONLY damaged textual report; JSON/observations remain', encoding='utf-8')
            command = READER + r"""
$actual=Read-InterfaceGuiParityReport -ExpectedParticleIds @(9,41) -ObservationRoot OBS -ExpectedHits 1
if(-not$actual.source_binding_verified-or-not$actual.native_birth_echo_unavailable_saved_observation-or$actual.observed_state_parity_verified-or$actual.numerical_equivalence_status-cne'NOT_EVALUATED'){throw 'diagnostics promoted or unavailable echo erased'}
# Execute the actual native call operands, report consumer and summary assignment.
# Only the proprietary launcher is inert; stopped-call custody is tested separately.
function Invoke-InterfaceComsolTask {param($Task,$Report,$Stage,$State,$TrackedScratch,$RunConfigPath);if($Stage-cne'gui'-or$Report-cne REPORT){throw 'GUI report binding differs'};$script:called=$true}
$call=$ast.Find({param($n)$n-is[Management.Automation.Language.CommandAst]-and$n.GetCommandName()-eq'Invoke-InterfaceComsolTask'-and$n.Extent.Text.Contains('-Stage gui')},$true)
$consume=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$guiParity'},$true)
$frozenCodeRoot='frozen';$guiVerifyReport=REPORT;$ownerState=@{};$solverSummary=@{hits=1};$package=@{artifact_run_dir=PARENT}
$nativeScratch=PARENT;$configDraft=Join-Path PARENT 'run_config.json';$rawSourceEvidence=@{source_ids=@(9,41)}
. ([scriptblock]::Create($call.Extent.Text))
. ([scriptblock]::Create($consume.Extent.Text))
$summary=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$publicSummary.gui_verification'},$true)
$publicSummary=@{}
$project=[scriptblock]::Create($summary.Extent.Text)
. $project
. (Join-Path REPO 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path REPO 'src/msplatform/execution/resources/rf_store_worker.ps1')
$reportPath=Join-Path OBS 'gui_verification.json'
$original=Get-Content -LiteralPath $reportPath -Raw
$snapshots=@((Join-Path OBS 'gui_observations_saved.mat'),(Join-Path OBS 'gui_observations_computed.mat'))
$snapshotHashes=@(Get-FileHash -LiteralPath $snapshots | ForEach-Object Hash)
$receiptPath=Join-Path OBS 'store_worker_completion.json'
$request=@{package=@{run_dir=PARENT;artifact_run_dir=PARENT;result_dir=OBS};run_id='fixture';result_path=PARENT}
$sizes=@()
foreach($count in @(2,1000)){
 if($count -eq 1000){
  $large=$original|ConvertFrom-Json -AsHashtable
  $large.particles=$count;$large.particle_ids=@(1..$count)
  $large.original_acceptance.particles=$count;$large.original_acceptance.expected_particles=$count
  $large.terminal_outcomes=@(1..$count|ForEach-Object{@{particle_id=$_;status='unknown'}})
  $large.per_particle_diagnostics=@(1..$count|ForEach-Object{@{particle_id=$_;shared_finite_state_count=1}})
  $large|ConvertTo-Json -Depth 32|Set-Content -LiteralPath $reportPath
  $guiParity=Read-InterfaceGuiParityReport -ExpectedParticleIds @(1..$count) -ObservationRoot OBS -ExpectedHits 1
  . $project
 }
 $reportHash=(Get-FileHash -LiteralPath $reportPath).Hash
 $publicSummary | ConvertTo-Json -Depth 32 | Set-Content -LiteralPath (Join-Path PARENT 'summary.json')
 Write-RfStoreWorkerCompletion -Request $request -Status success -Summary $publicSummary -OutputPaths (@($reportPath)+$snapshots) `
    -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped $true
 $receipt=Get-Content -LiteralPath $receiptPath -Raw|ConvertFrom-Json -AsHashtable
 $diskSummary=Get-Content -LiteralPath (Join-Path PARENT 'summary.json') -Raw|ConvertFrom-Json -AsHashtable
 $compact=$diskSummary.gui_verification
 if(-not$script:called-or$compact.observed_state_parity_verified-or-not$compact.original_acceptance_verified-or
    $compact.scientific_result-cne'NOT_EVALUATED'-or$compact.numerical_equivalence_status-cne'NOT_EVALUATED'-or
    $compact.status-cne'PASS'-or$compact.original_acceptance.hits-ne1-or$compact.particles-ne$count-or
    $compact.maximum_velocity_error_m_s-ne0.03-or$compact.active_mask_difference_count-ne1){
  throw 'normal CLI did not preserve distinct GUI acceptance/diagnostics'
 }
 if($compact.report-cne'results/gui_verification.json'-or$receipt.output_paths-notcontains$reportPath-or
    ($compact|ConvertTo-Json -Depth 32 -Compress)-cne($receipt.summary.gui_verification|ConvertTo-Json -Depth 32 -Compress)){
  throw 'worker receipt does not retain the same bounded summary and canonical report'
 }
 if(@('particle_ids','terminal_outcomes','per_particle_diagnostics')|Where-Object{$compact.Contains($_)}){
  throw 'summary copied per-particle evidence'
 }
 if((Get-FileHash -LiteralPath $reportPath).Hash-cne$reportHash-or
    ((Get-FileHash -LiteralPath $snapshots|ForEach-Object Hash)-join',')-cne($snapshotHashes-join',')){
  throw 'summary mutated sealed GUI evidence'
 }
 $sizes+=@((Get-Item -LiteralPath $receiptPath).Length)
}
if($sizes[1]-$sizes[0]-gt16-or$sizes[1]-gt4096){throw 'receipt grows with cohort'}
$original|Set-Content -LiteralPath $reportPath
$unpaired=$original|ConvertFrom-Json -AsHashtable;$unpaired.common_stored_time_count=0;$unpaired.compared_finite_state_count=0
foreach($key in @('maximum_position_error_mm','maximum_velocity_error_m_s','rms_position_component_error_mm','rms_velocity_component_error_m_s')){$unpaired[$key]=@()}
$unpaired|ConvertTo-Json -Depth 32|Set-Content (Join-Path OBS 'gui_verification.json')
$empty=Read-InterfaceGuiParityReport -ExpectedParticleIds @(9,41) -ObservationRoot OBS -ExpectedHits 1
if($empty.observed_state_parity_verified-or$empty.compared_finite_state_count-ne0){throw 'empty shared observation was promoted to equivalence'}
$original|Set-Content (Join-Path OBS 'gui_verification.json')
foreach($kind in @('binding','science','echo','ids','parity','numerical','null_error','acceptance')){
 $bad=$original|ConvertFrom-Json -AsHashtable
 switch($kind){
  'binding'{$bad.source_binding_verified=$false;$expected='*unconfirmed*'}
  'science'{$bad.scientific_result='PASS';$expected='*unconfirmed*'}
  'echo'{$bad.native_birth_echo_unavailable_saved_observation='true';$expected='*unconfirmed*'}
  'ids'{$bad.particle_ids=@(41,88);$expected='*complete original mother*'}
  'parity'{$bad.observed_state_parity_verified=$true;$expected='*unconfirmed*'}
  'numerical'{$bad.numerical_equivalence_status='PASS';$expected='*unconfirmed*'}
  'null_error'{$bad.maximum_position_error_mm=$null;$expected='*diagnostic is invalid*'}
  'acceptance'{$bad.original_acceptance.hits=0;$expected='*acceptance is contradictory*'}
 }
 $bad|ConvertTo-Json -Depth 32|Set-Content (Join-Path OBS 'gui_verification.json')
 $caught=$false;try{$null=Read-InterfaceGuiParityReport -ExpectedParticleIds @(9,41) -ObservationRoot OBS -ExpectedHits 1}catch{if($_.Exception.Message-notlike$expected){throw};$caught=$true}
 if(-not$caught){throw ('invalid report accepted: '+$kind)}
}
$original|Set-Content (Join-Path OBS 'gui_verification.json')
Move-Item -LiteralPath (Join-Path OBS 'gui_verification.json') -Destination (Join-Path OBS 'gui_verification.saved')
$caught=$false;try{$null=Read-InterfaceGuiParityReport -ExpectedParticleIds @(9,41) -ObservationRoot OBS}catch{if($_.Exception.Message-notlike'*retained MAT*without COMSOL*'){throw};$caught=$true}
if(-not$caught){throw 'retained observations did not identify zero-Compute analysis recovery'}
Move-Item -LiteralPath (Join-Path OBS 'gui_verification.saved') -Destination (Join-Path OBS 'gui_verification.json')
Remove-Item -LiteralPath (Join-Path OBS 'gui_observations_computed.mat')
$caught=$false;try{$null=Read-InterfaceGuiParityReport -ExpectedParticleIds @(9,41) -ObservationRoot OBS}catch{if($_.Exception.Message-notlike'*original observations are missing*'){throw};$caught=$true}
if(-not$caught){throw 'missing actual observation accepted'}
"""
            command = command.replace('ENTRY', literal(CLI)).replace('REPORT', literal(report))
            command = command.replace('OBS', literal(root / 'results')).replace('PARENT', literal(root))
            command = command.replace('REPO', literal(PROJECT.parents[3]))
            result = run_command(command)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_existing_analyze_consumer_preserves_failed_acceptance_without_compute(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            observation_fixture(root / 'results', accepted=False)
            (root / 'logs').mkdir()
            (root / 'results/solver_summary.json').write_text(json.dumps(dict(hits=1)), encoding='utf-8')
            receipt = dict(role='comsol_launcher_completion', run_id='fixture',
                           operations=[dict(operation_id='TEST_ONLY_stopped_native_fixture', observation=dict(
                               exit_confirmed=True, returncode=2))],
                           host_release=dict(inherited=False, token='TEST_ONLY_fixture', result={}, error=None))
            (root / 'logs/gui_completion.json').write_text(json.dumps(receipt), encoding='utf-8')
            command = READER + r"""
. (Join-Path REPO 'src/msplatform/execution/resources/rf_store_worker.ps1')
# Select the actual saved-GUI consumer without executing a finalizer or native task.
function Invoke-InterfaceComsolTask {throw 'AnalyzeOnly must not invoke native'}
$block=$ast.Find({param($node)$node-is[Management.Automation.Language.IfStatementAst]-and$node.Clauses[0].Item1.Extent.Text-ceq'$guiIds'-and$node.Extent.Text.Contains('$savedGui=Read-InterfaceGuiParityReport')},$true)
if(-not$block){throw 'actual AnalyzeOnly GUI re-read block is missing'}
$parentRoot=PARENT;$config=@{run_id='fixture'};$result=@{gui_verified=$false;new_solve_calls=0}
$pathContext=@{artifact_root=(Join-Path PARENT 'unrelated-store')}
$guiIds=Join-Path $parentRoot 'protected_gui_ids.json';Set-Content -LiteralPath $guiIds -Value '[9,41]'
$parent=Join-Path $parentRoot 'run_manifest.json'
. ([scriptblock]::Create($block.Extent.Text))
if(-not$result.gui_verification.Contains('terminal_outcomes')-or$result.Contains('parent_gui_report')){
    throw 'detached report format changed'
}
$pathContext.artifact_root=Join-Path PARENT 'store'
$parentRoot=Join-Path $pathContext.artifact_root 'assets/native_stage/component/test-asset/runs/fixture'
$null=New-Item -ItemType Directory -Force -Path $parentRoot
Copy-Item -LiteralPath (Join-Path PARENT 'results'),(Join-Path PARENT 'logs') -Destination $parentRoot -Recurse
$parent=Join-Path $parentRoot 'run_manifest.json'
$guiEvidence=Join-Path $parentRoot 'results/gui_verification.json'
$reportRecord=New-RfStoreFileRecord -Path $guiEvidence
@{outputs=@($reportRecord)}|ConvertTo-Json -Depth 8|Set-Content -LiteralPath $parent
$references=@(@{manifest_record=(New-RfStoreFileRecord -Path $parent)})
. ([scriptblock]::Create($block.Extent.Text))
if($result.gui_verification.Contains('terminal_outcomes')-or
   $result.parent_gui_report.sha256-cne$reportRecord.sha256-or$result.gui_verification.Contains('report')){
    throw 'same-Store postprocess did not select one compact bound report'
}
$original=[IO.File]::ReadAllBytes($guiEvidence)
Add-Content -LiteralPath $guiEvidence -Value ' '
$caught=$false
try{. ([scriptblock]::Create($block.Extent.Text))}catch{if($_.Exception.Message-notlike'*source identity differs*'-and$_.Exception.Message-notlike'*input identity differs*'){throw};$caught=$true}
if(-not$caught){throw 'changed parent GUI report was accepted'}
[IO.File]::WriteAllBytes($guiEvidence,$original)
if($guiWriter.operations.Count-ne1-or$guiWriter.operations[0].observation.returncode-ne2-or-not$guiWriter.operations[0].observation.exit_confirmed){throw 'GUI failed native completion was erased'}
if($guiWriter.resource_releases.Count-ne1-or$guiWriter.resource_releases[0].release_id-cne'saved-gui'-or$guiWriter.resource_releases[0].completion_receipt.host_release.token-cne'TEST_ONLY_fixture'){throw 'GUI release binding differs'}
if($result.gui_verified-or$result.gui_verification.status-cne'FAIL'-or$result.gui_verification.numerical_equivalence_status-cne'NOT_EVALUATED'-or$result.new_solve_calls-ne0){throw 'AnalyzeOnly changed old failed acceptance or invoked Compute'}
$caught=$false;try{$null=Read-InterfaceGuiParityReport -ExpectedParticleIds @(9,41) -ObservationRoot (Join-Path $parentRoot 'results') -ExpectedHits 1}catch{if($_.Exception.Message-notlike'*original count/hit acceptance failed*'){throw};$caught=$true}
if(-not$caught){throw 'normal acceptance failure was hidden'}
"""
            command = command.replace('ENTRY', literal(CLI)).replace('PARENT', literal(root))
            command = command.replace('REPO', literal(PROJECT.parents[3]))
            result = run_command(command)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
