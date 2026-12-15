"""Thin interface CLI boundaries; public owner fault behavior is tested elsewhere."""
import csv
import json
import math
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

PROJECT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
CLI = PROJECT.parents[3] / "src/msplatform/applications/resources/rf_interface_comsol_stage.ps1"
PROFILES = PROJECT / "config/execution_profiles.json"


def literal(value):
    return "'" + str(value).replace("'", "''") + "'"


@unittest.skipUnless(shutil.which("pwsh"), "PowerShell7 required")
class InterfacePublicOwnerTests(unittest.TestCase):
    def run_ps(self, command):
        result = subprocess.run(["pwsh", "-NoProfile", "-NonInteractive", "-Command", command], cwd=PROJECT.parents[3],
                                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=40)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result.stdout

    def test_limits_reader_and_actual_launcher_forwarding(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            launcher = root / "src/msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1"
            launcher.parent.mkdir(parents=True)
            launcher.write_text("param($HostContextJson,$WorkingDirectory,$ComsolLauncherPath,$MatlabRootPath,$TaskScript,$ReportPath,$StartupAttempts,$Limits,$ResourceBudgets,$RunId,$RunDir,$UsagePath,$CompletionPath,$TrackedScratch)\n"
                                "if($Limits.wall_clock_seconds-ne17-or$ResourceBudgets.solver.memory_bytes-ne4096-or$StartupAttempts-ne1){throw 'budget transport differs'}\n"
                                "if(-not$UsagePath-or-not$CompletionPath){throw 'completion/usage not forwarded'}\n"
                                "if($TaskScript-like'*gui*'){foreach($name in @('RFQUAD_COMSOL_MODEL_PATH','RFQUAD_SOLVER_RAW_METADATA_PATH','RFQUAD_GUI_RUN_ROOT','RFQUAD_GUI_OBSERVATION_ROOT')){if([Environment]::GetEnvironmentVariable($name,'Process')-notlike'*execution*'){throw 'GUI execution projection missing'}};}\n"
                                "if($env:RFQUAD_RUN_CONFIG-cne(Join-Path $ExecutionProjection 'rf_run_configuration.json')){throw 'actual launcher did not get projected private config'}\n"
                                "if($IsWindows){$locked=$false;try{$w=[IO.File]::Open($runConfigDraft,[IO.FileMode]::Open,[IO.FileAccess]::Write);$w.Dispose()}catch [IO.IOException]{$locked=$true};if(-not$locked){throw 'private config was not held'}}\n"
                                "if($env:RF_INERT_UNKNOWN-eq'1'){throw 'inert unknown process stop'}\n"
                                "$code=if($env:RF_INERT_NONZERO-eq'1'){7}else{0}\n"
                                "$token='fixture';$receipt=@{role='comsol_launcher_completion';run_id=$RunId;host_release=@{inherited=$false;token=$token;error=$null;result=@{token=$token;status='released'}};operations=@(@{observation=@{exit_confirmed=$true;returncode=$code;process_id=$PID;process_started_at_utc_ticks=1}})}\n"
                                "$receipt|ConvertTo-Json -Depth 10|Set-Content -LiteralPath $CompletionPath\n"
                                "$global:LASTEXITCODE=$code\n", encoding="utf-8")
            resolver = PROJECT.parents[3] / "src/msplatform/adapters/comsol/launcher/resolve_comsol_64.ps1"
            (launcher.parent / "resolve_comsol_64.ps1").write_text(resolver.read_text(encoding="utf-8") +
                "\nfunction Get-Comsol64Launcher { if($env:RF_INERT_ERROR-eq'1'){Write-Error 'inert interface resolver failure'}; Join-Path $PSScriptRoot 'inert.exe' }\n"
                "function Get-MatlabR2025bRoot { $PSScriptRoot }\n", encoding="utf-8")
            (root / "raw.json").write_text('{"release_files":[{"relative_path":"runtime/particle_001.txt"}]}', encoding="utf-8")
            limits = root / "limits.json"
            limits.write_text(json.dumps(dict(wall_clock_seconds=17, transient_run_directory_bytes=8192,
                                              process_tree_working_set_bytes=4096, minimum_system_available_memory_bytes=1024)), encoding="utf-8")
            command = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$t=$null;$e=$null;$ast=[Management.Automation.Language.Parser]::ParseFile(CLI,[ref]$t,[ref]$e)
if($e.Count){throw 'entry parse error'}
$engineAst=[Management.Automation.Language.Parser]::ParseFile(ENGINE,[ref]$t,[ref]$e)
. (Join-Path $PWD 'src/msplatform/execution/resources/rf_store_worker.ps1')
foreach($name in @('Read-InterfaceExecutionLimits','Read-InterfaceStoppedNativeReceipt','Invoke-InterfaceComsolTask')){
 $selectedAst=if($name-eq'Invoke-InterfaceComsolTask'){$engineAst}else{$ast}
 $function=$selectedAst.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq$name},$true)
 . ([ScriptBlock]::Create($function.Extent.Text))
}
$Limits=Read-InterfaceExecutionLimits LIMITS
try{$null=Read-InterfaceExecutionLimits MISSING;throw 'missing accepted'}catch{if($_.Exception.Message-cne'Interface execution LimitsPath is missing.'){throw}}
function Get-RunNativeExecutionContext {param($Package,$Paths,$Tool); $script:requestedPaths=$Paths; @{environment=@{};projected_paths=@($Paths|ForEach-Object{([string]$_).Replace($repoRoot,(Join-Path $repoRoot 'execution'))})}}
$repoRoot=ROOT;$packageRoot=(Join-Path ROOT 'src/msplatform');$logDir=ROOT;$RunId='fixture';$StartupAttempts=1
$script:HostResourceExecutionContext=@{workspace=ROOT;python_executable=PYTHON;host_state_path=(Join-Path ROOT 'state.sqlite3');policy_path=(Join-Path ROOT 'host-policy.json')}
$private=Join-Path ROOT 'private';$null=New-Item -ItemType Directory -Path $private
$runConfigDraft=Join-Path $private 'rf_run_configuration.json';'{}'|Set-Content -LiteralPath $runConfigDraft
$ExecutionProjection=Join-Path (Join-Path ROOT 'execution') 'private'
$package=@{artifact_run_dir=ROOT;run_config='owner/config.json'};$ResourceBudgets=@{solver=@{memory_bytes=4096}}
$state=@{calls=[Collections.Generic.List[object]]::new();timer=[Diagnostics.Stopwatch]::StartNew()};$global:LASTEXITCODE=0
Invoke-InterfaceComsolTask -Task 'frozen/task.m' -Report 'report.txt' -Stage native -State $state -RunConfigPath $runConfigDraft -TrackedScratch $private
$env:RFQUAD_COMSOL_MODEL_PATH=Join-Path ROOT 'model.mph';$env:RFQUAD_SOLVER_RAW_METADATA_PATH=Join-Path ROOT 'raw.json';[Environment]::SetEnvironmentVariable(('RFQUAD_GUI_RUN_'+'R'+'OOT'),ROOT,'Process')
Remove-Item Env:RFQUAD_RUN_CONFIG -ErrorAction SilentlyContinue
$observationName='RFQUAD_GUI_OBSERVATION_'+'R'+'OOT'
[Environment]::SetEnvironmentVariable($observationName,$null,'Process')
$missing=$false;try{Invoke-InterfaceComsolTask -Task 'frozen/gui.m' -Report 'gui.txt' -Stage gui -State $state -RunConfigPath $runConfigDraft -TrackedScratch $private}catch{if($_.Exception.Message-cne('GUI native path is missing: '+$observationName)){throw};$missing=$true}
if(-not$missing-or$state.calls.Count-ne1){throw 'missing owned observation output reached native'}
[Environment]::SetEnvironmentVariable($observationName,(Join-Path ROOT 'results'),'Process')
Invoke-InterfaceComsolTask -Task 'frozen/gui.m' -Report 'gui.txt' -Stage gui -State $state -RunConfigPath $runConfigDraft -TrackedScratch $private
if($script:requestedPaths.Count-ne8-or$script:requestedPaths[-1]-cne(Join-Path ROOT 'runtime/particle_001.txt')){throw 'GUI referenced file plan incomplete'}
if(@($script:requestedPaths|Select-Object -Unique).Count-ne$script:requestedPaths.Count){throw 'GUI native input/output path plan contains a duplicate'}
if($script:requestedPaths[6]-cne(Join-Path ROOT 'results')-or[Environment]::GetEnvironmentVariable($observationName,'Process')-cne(Join-Path (Join-Path ROOT 'execution') 'results')){throw 'owned observation root was not projected by the actual native context'}
if($state.calls.Count-ne2-or@($state.calls|Where-Object{-not$_.wrapper_returned}).Count){throw 'actual wrapper return facts missing'}
$env:RF_INERT_ERROR='1';$failure=$false
try{Invoke-InterfaceComsolTask -Task 'frozen/task.m' -Report 'report.txt' -Stage native -State $state -RunConfigPath $runConfigDraft -TrackedScratch $private}catch{if($_.Exception.Message-notmatch'inert interface resolver failure'){throw};$failure=$true}
if(-not$failure-or$state.calls.Count-ne3-or$state.calls[2].wrapper_returned-or$state.calls[2].wrapper_error-notmatch'inert interface resolver failure'){throw 'interface nonterminating error was not captured before native return'}
$env:RF_INERT_ERROR='0';$env:RF_INERT_NONZERO='1';$failure=$null
try{Invoke-InterfaceComsolTask -Task 'frozen/task.m' -Report 'report.txt' -Stage native -State $state -RunConfigPath $runConfigDraft -TrackedScratch $private}catch{$failure=$_}
if($null-eq$failure-or$failure.Exception.Message-cne'COMSOL native launcher failed.'-or$state.ContainsKey('configuration_guard')){throw 'known nonzero did not preserve primary failure and release private configuration'}
Remove-Item -LiteralPath (Join-Path ROOT 'native_completion.json')
$env:RF_INERT_UNKNOWN='1';$failure=$null
try{Invoke-InterfaceComsolTask -Task 'frozen/task.m' -Report 'report.txt' -Stage native -State $state -RunConfigPath $runConfigDraft -TrackedScratch $private}catch{$failure=$_}
if($null-eq$failure-or$failure.Exception.Message-cne'inert unknown process stop'-or-not$state.writer_unknown-or-not$state.configuration_guard.CanRead){throw 'unknown stop did not preserve private configuration and primary error'}

""".replace('ENGINE', literal(PROJECT.parents[3] / 'src/msplatform/adapters/comsol/launcher/rf_interface_task.ps1')).replace('CLI', literal(CLI)).replace('LIMITS', literal(limits)).replace('MISSING', literal(root/'absent.json')).replace('ROOT', literal(root)).replace('PYTHON', literal(sys.executable))
            self.run_ps(command)

    def test_frozen_metrics_and_state_contract_execute_actual_cli_modules(self):
        from msplatform.components.rf_multipole.event_table import PARTICLE_STATE_COLUMNS
        from msplatform.adapters.simion.rf_ion11_source import read_ion11_source_states as ion11_sources
        repo = PROJECT.parents[3]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            ions = root / "ions.ion"
            ions.write_text("0.25,100,1,0,0,0,0,0,2,1,3\n", encoding="utf-8")
            expected = ion11_sources(ions)[1]
            rows = []
            for event in ("source", "terminal"):
                row = {key: 0 for key in PARTICLE_STATE_COLUMNS}
                row.update(expected)
                row.update(particle_id=1, event=event, status="alive" if event == "source" else "transmitted",
                           terminal_reason="none" if event == "source" else "acceptance_surface")
                if event == "terminal":
                    row.update(time_us=1.25, elapsed_time_us=1.)
                row["rf_phase_rad"] = (2 * math.pi * 1.1e6 * row["time_us"] * 1e-6) % (2 * math.pi)
                if event == "terminal":
                    row.update(acceptance_status="accepted", acceptance_reason="none")
                rows.append(row)
            from msplatform.io.comsol_deterministic_release_mapping import FORMAT, publish_wire
            from msplatform.io.rf_transport_observations import publish_state_wire

            scratch = root / "work"
            scratch.mkdir()
            state = scratch / "state.csv"
            with state.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=(*PARTICLE_STATE_COLUMNS, "acceptance_status", "acceptance_reason"))
                writer.writeheader()
                writer.writerows(rows)
            typed = root / "run/results/state.parquet"
            typed.parent.mkdir(parents=True)
            publish_state_wire(state, typed, solver="COMSOL", prepared_count=1)
            (root / "raw.json").write_text(json.dumps(dict(role='rf_quadrupole_comsol_raw_solver_metadata',
                                                         release_mapping_format=FORMAT)), encoding='utf-8')
            mapping_wire = scratch/'release_mapping_wire.json'
            mapping_wire.write_text(json.dumps(dict(native_scope='complete_cohort', native_order=1, source_ids=1,
                source_birth_s=.25e-6,source_weights=1.,source_color=3,release_group_count=1,
                source_initial_position_mm=[0.,0.,0.],source_initial_velocity_m_s=[0.,0.,1.],
                release_files=[dict(relative_path='runtime/particle_001.txt',source_rows=1,birth_s=.25e-6)])))
            publish_wire(mapping_wire, typed.with_name('mapping.parquet'))
            command = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$repoRoot=REPO;$python=PYTHON
. (Join-Path $repoRoot 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $repoRoot 'src/msplatform/execution/resources/frozen_python_package.ps1')
. (Join-Path $repoRoot 'src/msplatform/execution/resources/rf_store_worker.ps1')
$t=$null;$e=$null;$ast=[Management.Automation.Language.Parser]::ParseFile(ENTRY,[ref]$t,[ref]$e)
$list=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$frozenPythonRelativePaths'},$true)
Invoke-Expression $list.Extent.Text
$frozenPythonPackage=New-FrozenPythonPackage -Python $python -SourceRoot $repoRoot -CodeRoot (Join-Path ROOT 'frozen') -RelativePaths $frozenPythonRelativePaths
$rawMetadataPath=Join-Path ROOT 'raw.json';$particleStatePath=Join-Path ROOT 'run/results/state.parquet';$summaryPath=Join-Path ROOT 'metrics.json'
$rawSourceEvidence=@{record=(New-RfStoreFileRecord $rawMetadataPath);mapping=(New-RfStoreFileRecord (Join-Path ROOT 'run/results/mapping.parquet'))}
$particleTable=Join-Path ROOT 'ions.ion';$stateContractReport=Join-Path ROOT 'contract.json';$frozenInterface=Join-Path $repoRoot 'src/msplatform/components/rf_multipole/variants/quadrupole/config/interface_contract.json'
$resolved=@{drive=@{frequency_Hz=1100000.;phase_rad=0.}}
foreach($name in @('metricsExecution','stateContractExecution')){
 $statement=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq('$'+$name)},$true)
 Invoke-Expression $statement.Extent.Text
 $execution=Get-Variable $name -ValueOnly
 if(-not$execution.module_invoked-or$execution.working_directory-ne$frozenPythonPackage.code_root-or$execution.third_party.Count-ne1 -or $execution.third_party[0].name-cne'pyarrow'){throw 'unexpected module environment'}
 foreach($module in $execution.frozen_modules){if(-not$module.origin.StartsWith($frozenPythonPackage.code_root+[IO.Path]::DirectorySeparatorChar)){throw 'active module fallback'}}
 $execution|ConvertTo-Json -Depth 20|Set-Content (Join-Path ROOT ($name+'.json')) -Encoding utf8
}
""".replace('REPO', literal(repo)).replace('PYTHON', literal(sys.executable)).replace('ENTRY', literal(CLI)).replace('ROOT', literal(root))
            self.run_ps(command)
            self.assertEqual(json.loads((root/"metrics.json").read_text())["hits"], 1)
            self.assertEqual(json.loads((root/"contract.json").read_text())["status"], "PASS")
            for name in ("metricsExecution", "stateContractExecution"):
                execution = json.loads((root/(name+".json")).read_text(encoding="utf-8-sig"))
                self.assertTrue(execution["module_invoked"])
                self.assertEqual([item["name"] for item in execution["third_party"]], ["pyarrow"])
                print("FROZEN_EXECUTION_PROVENANCE=" + json.dumps({key: execution[key] for key in
                      ("module", "module_invoked", "working_directory", "frozen_modules", "third_party", "python_no_user_site")}))

    def test_inherited_receipts_aggregate_via_actual_public_owner_helpers(self):
        repo = PROJECT.parents[3]
        with tempfile.TemporaryDirectory() as directory:
            command = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path REPO 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path REPO 'src/msplatform/execution/resources/rf_store_worker.ps1')
$t=$null;$e=$null;$ast=[Management.Automation.Language.Parser]::ParseFile(ENTRY,[ref]$t,[ref]$e)
foreach($name in @('Read-InterfaceStoppedNativeReceipt','Write-InterfaceCompletion')){
 $function=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-ceq$name},$true)
 . ([scriptblock]::Create($function.Extent.Text))
}
$RunId='fixture';$caseRoot=ROOT
$private=Join-Path $caseRoot 'private';$results=Join-Path $caseRoot 'results'
$null=New-Item -ItemType Directory -Path $private,$results
$configDraft=Join-Path $private 'rf_run_configuration.json'
$completionPath=Join-Path $results 'store_worker_completion.json'
$workerPackage=@{result_path=(Join-Path $caseRoot 'result.json');run_directory=$caseRoot;run_dir=$caseRoot;artifact_run_dir=$caseRoot;
    result_dir=$results;configuration_contribution=$configDraft}
$storeRequest=@{run_id=$RunId;package=$workerPackage;result_path=$workerPackage.result_path}
$canonical=Join-Path $caseRoot 'run_config.json'
Write-RunJson -Path $canonical -Value @{inputs=@{};role='untouched-owner'}
$ownerRecord=New-RfStoreFileRecord -Path $canonical
foreach($scenario in @('success','failed','early','unknown','conflicting','failed_as_success')){
 if(Test-Path -LiteralPath $completionPath){Remove-Item -LiteralPath $completionPath}
 if(Test-Path -LiteralPath $configDraft){Remove-Item -LiteralPath $configDraft}
 if($scenario-ne'early'){Write-RunJson -Path $configDraft -Value @{inputs=@{};role='private-fixture';release_mapping_wire=(Join-Path $private 'wire.json')}}
 $ownerState=@{calls=[Collections.Generic.List[object]]::new();timer=[Diagnostics.Stopwatch]::StartNew();prepare_seconds=0.;writer_unknown=$false;finalization_started=$false}
 $rawReceipts=@()
 if($scenario-ne'early'){
  foreach($stage in @('native','gui')){
   $path=Join-Path $caseRoot ($stage+'.json')
   $errorValue=if($scenario-eq'unknown'-and$stage-eq'gui'){'unconfirmed'}else{$null}
   $code=if($scenario-in@('failed','failed_as_success')-and$stage-eq'gui'){7}else{0}
   $inherited=$scenario-ne'failed'
   $token=if($inherited){'actual-parent-grant'}else{'fixture-'+$stage}
   $releaseResult=if(-not$inherited-or($scenario-eq'conflicting'-and$stage-eq'gui')){@{status='released';token=$token}}else{$null}
   $pidValue=if($stage-eq'native'){71}else{72}
   $receipt=@{schema_version=1;role='comsol_launcher_completion';run_id=$RunId;
     host_release=@{inherited=$inherited;token=$token;result=$releaseResult;error=$errorValue};
     operations=@(@{operation_id='attempt-1';observation=@{exit_confirmed=$true;returncode=$code;process_id=$pidValue;process_started_at_utc_ticks=[long](12300+$pidValue)}})}
   $receipt|ConvertTo-Json -Depth 12|Set-Content $path
   $rawReceipts+=New-RfStoreFileRecord -Path $path
   $ownerState.calls.Add(@{stage=$stage;receipt=$path;usage=(Join-Path $caseRoot 'missing');elapsed_seconds=0.;wrapper_returned=$true})
  }
 }
 $status=if($scenario-in@('failed','early')){'failed'}else{'success'}
 $summary=@{}
 Write-InterfaceCompletion -Status $status -Summary $summary
 Assert-RfStoreFileRecord $ownerRecord
 foreach($record in $rawReceipts){Assert-RfStoreFileRecord $record}
 if($scenario-in@('unknown','conflicting','failed_as_success')){
  if(-not$ownerState.writer_unknown-or(Test-Path -LiteralPath $completionPath)){throw ('unconfirmed evidence escaped: '+$scenario)}
  $expected=@{unknown='no stopped receipt';conflicting='host release is unconfirmed';failed_as_success='final operation failed'}
  if($summary.secondary_errors[0]-notlike('*'+$expected[$scenario]+'*')){throw ('wrong failure: '+$summary.secondary_errors[0])}
  $unclosed=Get-Content -LiteralPath $configDraft -Raw|ConvertFrom-Json -AsHashtable
  if(-not$unclosed.ContainsKey('release_mapping_wire')){throw 'unknown private configuration changed'}
  continue
 }
 $actual=Get-Content -LiteralPath $completionPath -Raw|ConvertFrom-Json -AsHashtable
 if($actual.status-cne$status-or-not$actual.writers_stopped-or$actual.output_paths.Count){throw 'terminal facts differ'}
 if($scenario-eq'early'){
  if($actual.ContainsKey('configuration_contribution')){throw 'early failure forged a configuration contribution'}
 }else{
  $facts=$actual.writer_completion
  if($facts.operations.Count-ne2-or(($facts.operations.operation_id-join',')-cne'native-attempt-1,gui-attempt-1')-or
     $facts.operations[0].observation.process_id-ne71-or$facts.operations[1].observation.process_id-ne72-or
     $facts.operations[0].observation.process_started_at_utc_ticks-ne12371-or
     $facts.operations[1].observation.process_started_at_utc_ticks-ne12372){throw 'terminal per-stage operations differ'}
  if($scenario-eq'success'){
   if($facts.resource_releases.Count-ne1-or$facts.resource_releases[0].release_id-cne'actual-parent-grant'-or
      ($facts.operations.resource_release_id-join',')-cne'actual-parent-grant,actual-parent-grant'-or
      ($facts.resource_releases[0].completion_receipt.Keys-join',')-cne'host_release'){throw 'inherited grant aggregation differs'}
  }elseif($facts.resource_releases.Count-ne2-or$actual.writer_completion.operations[1].observation.returncode-ne7){throw 'known failure lost independent stage evidence'}
  if($actual.configuration_contribution.path-cne$configDraft){throw 'terminal receipt points outside private configuration'}
  Assert-RfStoreFileRecord $actual.configuration_contribution
  $sealed=Get-Content -LiteralPath $configDraft -Raw|ConvertFrom-Json -AsHashtable
  if($sealed.ContainsKey('release_mapping_wire')){throw 'terminal configuration retained private wire'}
 }
}
""".replace('REPO', literal(repo)).replace('ENTRY', literal(CLI)).replace('ROOT', literal(directory))
            self.run_ps(command)

    def test_analyze_only_requires_bound_typed_state_and_stopped_original_writer(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            command = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. STORE
$t=$null;$e=$null;$ast=[Management.Automation.Language.Parser]::ParseFile(ENTRY,[ref]$t,[ref]$e)
if($e.Count){throw ($e|Out-String)}
foreach($name in @('Read-InterfaceStoppedNativeReceipt','Get-InterfaceBoundTypedState')){
  $definition=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq$name},$true)
  Invoke-Expression $definition.Extent.Text
}
function Reject([scriptblock]$Work,[string]$Reason){
  try{& $Work;throw 'unexpected_acceptance'}catch{if($_.Exception.Message-notmatch$Reason){throw}}
}
$root=ROOT
$null=New-Item -ItemType Directory (Join-Path $root 'results')
$state=Join-Path $root 'results/particle_state.parquet';[IO.File]::WriteAllText($state,'typed')
$manifest=Join-Path $root 'run_manifest.json'
$receipt=Join-Path $root 'native_completion.json'
$record=New-RfStoreFileRecord $state
function SaveManifest($records){@{outputs=@($records)}|ConvertTo-Json -Depth 7|Set-Content $manifest}
function SaveReceipt($operations,$errorValue=$null,[bool]$Inherited=$false){
  $token='original-owner'
  $released=if($Inherited){$null}else{@{status='released';token=$token}}
  @{role='comsol_launcher_completion';run_id='original';operations=$operations;
    host_release=@{error=$errorValue;inherited=$Inherited;token=$token;result=$released}}|
    ConvertTo-Json -Depth 7|Set-Content $receipt
}
$format=@{transport_table_format='rf_transport_parquet_v1'}
SaveManifest @($record)
if((Get-InterfaceBoundTypedState $manifest $root $format).sha256-cne$record.sha256){throw 'bound SHA changed'}
Reject {Get-InterfaceBoundTypedState $manifest $root @{}} 'published typed COMSOL state'
SaveManifest @($record,$record)
Reject {Get-InterfaceBoundTypedState $manifest $root $format} 'not bound'
SaveManifest @($record)
[IO.File]::WriteAllText($state,'other')
Reject {Get-InterfaceBoundTypedState $manifest $root $format} 'input identity differs'
$obs=@{exit_confirmed=$true;returncode=0;process_id=17;process_started_at_utc_ticks=19}
SaveReceipt @(@{observation=$obs})
$null=Read-InterfaceStoppedNativeReceipt $receipt original
Reject {Read-InterfaceStoppedNativeReceipt $receipt foreign} 'no stopped receipt'
SaveReceipt @(@{observation=$obs}) -Inherited $true
$null=Read-InterfaceStoppedNativeReceipt $receipt original
$invalid=Get-Content -LiteralPath $receipt -Raw|ConvertFrom-Json -AsHashtable
$invalid.host_release.result=@{status='released';token='original-owner'}
$invalid|ConvertTo-Json -Depth 7|Set-Content $receipt
Reject {Read-InterfaceStoppedNativeReceipt $receipt original} 'host release is unconfirmed'
SaveReceipt @(@{observation=$obs}) 'unconfirmed release'
Reject {Read-InterfaceStoppedNativeReceipt $receipt original} 'no stopped receipt'
$obs.exit_confirmed=$false;SaveReceipt @(@{observation=$obs})
Reject {Read-InterfaceStoppedNativeReceipt $receipt original} 'exit identity is unconfirmed'
""".replace("STORE", literal(PROJECT.parents[3] / "src/msplatform/execution/resources/rf_store_worker.ps1"))
            self.run_ps(command.replace("ENTRY", literal(CLI)).replace("ROOT", literal(root)))

    def test_completed_native_summary_uses_actual_stage_facts(self):
        # Pure project aggregation test: public writer/retention behavior has its
        # own real-owner test below. These receipts are explicitly inert inputs.
        with tempfile.TemporaryDirectory() as directory:
            command = r"""
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$t=$null;$e=$null;$ast=[Management.Automation.Language.Parser]::ParseFile(ENTRY,[ref]$t,[ref]$e)
foreach($name in @('Read-InterfaceStoppedNativeReceipt','Write-InterfaceCompletion')){
 $f=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-ceq$name},$true)
 . ([scriptblock]::Create($f.Extent.Text))
}
function Add-RfStoreResourceRelease {param($ResourceReleases,$ReleaseId,$Receipt)}

function Convert-RfStoreWorkerPath {param($Package,$Path);$Path}
function Write-RunJson {param([switch]$Atomic,$Path,$Value,$Depth);$Value|ConvertTo-Json -Depth 64|Set-Content -LiteralPath $Path}
function Write-RfStoreWorkerCompletion {
 param($Request,$Status,$Summary,$OutputPaths,$RequiredOutputPaths,$WriterCompletion,$WritersStopped,$OriginalFailure)
 $script:captured=$Summary
 @{stage='complete'}
}
$root=ROOT;$RunId='inert-aggregation';New-Item -ItemType Directory -Force (Join-Path $root 'results'),(Join-Path $root 'comsol')|Out-Null
$ownerContext=@{run_directory=$root;result_path=(Join-Path $root 'result.json')}
$workerPackage=$ownerContext
$canonical=Join-Path $root 'run_config.json';'{"owner":true}'|Set-Content -LiteralPath $canonical
$private=Join-Path $root 'private';$null=New-Item -ItemType Directory -Path $private
$configDraft=Join-Path $private 'rf_run_configuration.json'
@{inputs=@{};particle_state_wire=(Join-Path $private 'wire.csv')}|ConvertTo-Json|Set-Content -LiteralPath $configDraft
$receipt=Join-Path $root 'receipt.json'
@{schema_version=1;role='comsol_launcher_completion';run_id=$RunId;
  host_release=@{inherited=$false;token='inert-owned';result=@{status='released';token='inert-owned'};error=$null};
  operations=@(@{operation_id='attempt-1';observation=@{exit_confirmed=$true;returncode=0;process_id=71;process_started_at_utc_ticks=[long]12345}})}|
  ConvertTo-Json -Depth 10|Set-Content $receipt
$model=Join-Path $root 'comsol/rf_multipole_ion_optics__model.mph';'inert saved model'|Set-Content $model
$metadata=Join-Path $root 'results/solver_raw_metadata.json'
foreach($case in @('gui_failed','gui_succeeded','metadata_missing')){
 if($case-eq'metadata_missing'){Remove-Item $metadata}else{@{raw_solution_persisted=$true}|ConvertTo-Json|Set-Content $metadata}
 $calls=[Collections.Generic.List[object]]::new()
 $calls.Add(@{stage='native';receipt=$receipt;usage=(Join-Path $root 'absent');wrapper_returned=$true;elapsed_seconds=1.})
 $gui=@{stage='gui';receipt=$receipt;usage=(Join-Path $root 'absent');wrapper_returned=$true;elapsed_seconds=1.}
 if($case-eq'gui_failed'){$gui.wrapper_error='actual stage failed'}
 $calls.Add($gui)
 $ownerState=@{calls=$calls;timer=[Diagnostics.Stopwatch]::StartNew();prepare_seconds=0.;finalization_started=$false;writer_unknown=$false}
 $storeRequest=@{}
 Write-InterfaceCompletion -Status failed -Summary @{role='fixture';failure_stage='comsol_gui_compute_verification'} -Outputs @($model)
 if((Get-Content -LiteralPath $canonical -Raw).Trim()-cne'{"owner":true}'){throw 'closeout overwrote canonical configuration'}
 $closed=Get-Content -LiteralPath $configDraft -Raw|ConvertFrom-Json -AsHashtable
 if($closed.ContainsKey('particle_state_wire')){throw 'closeout still includes private working path'}
 $facts=@($script:captured.completed_computations)
 if($case-eq'metadata_missing'){if($facts.Count){throw 'missing persistence evidence invented completed solve'}}
 else{if($facts.Count-ne1-or$facts[0].gui_verified-ne($case-eq'gui_succeeded')){throw ('GUI fact differs '+$case)}}
 $persisted=Get-Content (Join-Path $root 'summary.json') -Raw|ConvertFrom-Json
 if($persisted.execution_failure_stage-cne'comsol_gui_compute_verification'){throw 'actual GUI failure stage lost before finalization'}
}
""".replace('ENTRY', literal(CLI)).replace('ROOT', literal(directory))
            self.run_ps(command)
    def test_direct_interface_owner_reads_explicit_limits_and_refuses_missing_or_invalid_files(self):
        from msplatform.applications.rf_transport import _limits_from_interface
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/"limits.json"
            with self.assertRaisesRegex(ValueError,"explicit LimitsPath"):
                _limits_from_interface({})
            with self.assertRaises(FileNotFoundError):
                _limits_from_interface({"LimitsPath": path})
            values=dict(wall_clock_seconds=17,transient_run_directory_bytes=8192,
                process_tree_working_set_bytes=4096,minimum_system_available_memory_bytes=1024)
            path.write_text(json.dumps(values),encoding="utf-8")
            self.assertEqual(_limits_from_interface({"LimitsPath": path}),values)
            for field in values:
                for invalid in (0,-1,True,"17"):
                    changed=dict(values);changed[field]=invalid;path.write_text(json.dumps(changed),encoding="utf-8")
                    with self.subTest(field=field,value=invalid),self.assertRaisesRegex(ValueError,"Limits document differs"):
                        _limits_from_interface({"LimitsPath": path})
