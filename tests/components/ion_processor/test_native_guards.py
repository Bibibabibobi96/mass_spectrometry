from tests.components.ion_processor.test_support.manifest_fixture import publish_fixture_manifest
"""Real public file guards around inert temporary families; no solver execution."""
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from msplatform.components.ion_processor.native_geometry import native_projection

PROJECT = Path(__file__).resolve().parents[3] / "src/msplatform/components/ion_processor"
REPO = PROJECT.parents[3]
HARNESS = r'''param($Repo,$Runner,$Directory,$Mode)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
. (Join-Path $Repo 'src/msplatform/adapters/simion/resources/short_pa_path_support.ps1')
$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
foreach($name in @('Enter-IonProcessorNativeFlightGuards','Complete-IonProcessorNativeFlightGuards')){
 $node=$ast.Find({param($a) $a-is[Management.Automation.Language.FunctionDefinitionAst]-and$a.Name-eq$name},$true)
 Invoke-Expression $node.Extent.Text
}
function Write-RunJson {param($Path,$Value) $Value|ConvertTo-Json -Depth 20|Set-Content -LiteralPath $Path -Encoding utf8}
$prefix=Join-Path $Directory 'processor.pa'
$model=Get-Content (Join-Path $Directory 'resolved_model.json') -Raw|ConvertFrom-Json
$expectedCount=$model.native_projection.electrode_ids.Count+3
foreach($suffix in (@('#','0','-surf')+@($model.native_projection.electrode_ids|ForEach-Object{[string]$_}))){[IO.File]::WriteAllText($prefix+$suffix,'inert fixture '+$suffix)}
$controller=$prefix+'0'
$record=@{path=$controller;bytes=(Get-Item $controller).Length;sha256=(Get-FileHash $controller -Algorithm SHA256).Hash}
$context=@{records=[Collections.Generic.List[object]]::new();status='acquiring';error=$null}
$outer=$null
if($Mode-eq'outer'){$outer=Protect-ImmutablePaSource -Source $controller -ExpectedBytes $record.bytes -ExpectedSha256 $record.sha256}
$originalHash=(Get-Command Get-ImmutablePaSourceVerificationSha256).ScriptBlock
$script:hashCount=0
$script:injectFailure=$false
function Get-ImmutablePaSourceVerificationSha256 {
 param($Stream,$Length)
 $script:hashCount++
 & $originalHash -Stream $Stream -Length $Length
}
if($Mode-eq'acquisition'){
 $record.sha256='0'*64
 $caught=$false
 try {Enter-IonProcessorNativeFlightGuards $model $record $context} catch {$caught=$true}
 if(-not$caught){throw 'acquisition mismatch accepted'}
}else{
 Enter-IonProcessorNativeFlightGuards $model $record $context -FreshBuild:($Mode-eq'fresh')
 if($context.records.Count-ne$expectedCount){throw 'family did not derive response count from frozen projection'}
 foreach($entry in $context.records){
  $blocked=$false
  try {$writer=[IO.File]::Open($entry.path,'Open','Write','ReadWrite');$writer.Dispose()} catch {$blocked=$true}
  if(-not$blocked){throw 'family member remained writable'}
 }
}
if($Mode-eq'drift'){Unprotect-ImmutablePaSource -Source ($prefix+'1')|Out-Null;Protect-ImmutablePaSource -Source ($prefix+'1')|Out-Null}
$verification=Join-Path $Directory 'verification.json'
$completionFailed=$false
try {Complete-IonProcessorNativeFlightGuards $context $verification} catch {$completionFailed=$true}
if($completionFailed-ne($Mode-in@('drift','acquisition'))){throw 'completion failed-closed outcome differs'}
$report=Get-Content $verification -Raw|ConvertFrom-Json
if($report.status-ne$(if($completionFailed){'failed'}else{'verified'})){throw 'receipt does not report measured outcome'}
if($Mode-ne'acquisition'-and$report.records.Count-ne$expectedCount){throw 'receipt omitted native family members'}
if($Mode-notin@('acquisition','drift')-and$script:hashCount-ne($expectedCount-$(if($Mode-eq'outer'){1}else{0}))){throw "duplicate identity reads: $script:hashCount"}
if($Mode-eq'drift'){
 $replacement=$global:MassSpectrometryImmutablePaSourceGuards[[IO.Path]::GetFullPath($prefix+'1')]
 if($null-eq$replacement){throw 'completion released a replacement guard owned by another acquisition'}
 $blocked=$false;try{$w=[IO.File]::Open(($prefix+'1'),'Open','Write','ReadWrite');$w.Dispose()}catch{$blocked=$true}
 if(-not$blocked){throw 'replacement guard is not live'}
 Unprotect-ImmutablePaSource -Source ($prefix+'1')|Out-Null
}
if($Mode-eq'outer'){
 if(-not$global:MassSpectrometryImmutablePaSourceGuards.ContainsKey($controller)){throw 'borrowed outer guard released'}
 Unprotect-ImmutablePaSource -Source $controller|Out-Null
}
if($global:MassSpectrometryImmutablePaSourceGuards.Count){throw 'owned file guard leaked'}
'GUARD_FIXTURE_PASS'
'''

HEALTHY_FORMAL_FAILURE_HARNESS = r'''param($Runner,$Directory)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
if($ast.Extent.Text-notmatch'Invoke-SimionBatchPhase'){throw 'owner does not use public batch phase'}
if($ast.Extent.Text-match'Wait-IonProcessorExistingFormalProcesses'){throw 'owner retains replaced drain implementation'}
if($ast.Extent.Text-match'Stop-ManagedSolverProcesses'){throw 'owner must not terminate healthy workers'}
'HEALTHY_FORMAL_FAILURE_PASS'
'''


class NativeGuardTests(unittest.TestCase):
    def test_preparation_and_template_observation_keep_unknown_writer_protection(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory)/"prepare_observation.ps1"
            script.write_text(r'''param($Repo,$Runner,$Root,$Python)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $Repo 'src/msplatform/adapters/simion/resources/short_pa_path_support.ps1')
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $Repo 'src/msplatform/execution/resources/workspace_paths.ps1')
$errors=$null;$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$preparation=$ast.Find({param($a)$a-is[Management.Automation.Language.ForEachStatementAst]-and$a.Extent.Text-match'ION_PROCESSOR_STAGE='},$true)
$template=$ast.Find({param($a)$a-is[Management.Automation.Language.IfStatementAst]-and$a.Clauses[0].Item1.Extent.Text-eq'$iobPreparation.requires_vendor_templates'-and$a.Extent.Text-match'batch_iob_template_resource_usage.json'},$true)
$owner=$ast.Find({param($a)$a-is[Management.Automation.Language.TryStatementAst]-and$a.Finally-and$a.Finally.Extent.Text-match'ion_processor_observation_error'},$true)
if($null-eq$preparation-or$null-eq$template-or$null-eq$owner.Finally){throw 'production preparation/template/owner boundary missing'}
function Get-HostResourceBudget {param($Role,$Stage) @{}}
function Update-HostResourceStage {param($Lease,$Stage,$Budget,$RetainedMemoryBytes) $Lease}
function Set-IonProcessorRunStage {param($Context,$Stage)}
function Exit-HostResourceStage {$script:forbiddenClosures++;throw 'unknown host owner released'}
function Exit-ArtifactWorkflowCapacitySession {$script:forbiddenClosures++;throw 'unknown capacity owner released'}
function Apply-RunArtifactRetention {$script:forbiddenClosures++;throw 'unknown outputs terminalized'}
function Invoke-ResourceBudgetedProcess {
 if($script:mode-in@('success','nonzero')){return [pscustomobject]@{exit_code=$(if($script:mode-eq'success'){0}else{7});root_process_id=$PID;root_process_started_at_utc_ticks=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks}}
 $nativeException=[InvalidOperationException]::new('ORIGINAL_NATIVE_OBSERVATION_FAILURE')
 if($script:mode-ne'missing'){$nativeException.Data['observed_process_exit_confirmed']=($script:mode-eq'confirmed')}
 if($script:mode-eq'confirmed'){
  $nativeException.Data['observed_process_id']=$PID
  $nativeException.Data['observed_process_started_at_utc_ticks']=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks
  $nativeException.Data['observed_process_returncode']=0
 }
 throw $nativeException
}
$run=$Root;$solver=$Root;$RunId='inert-fixture';$SimionExe='must-not-launch'
$package=[pscustomobject]@{result_dir=$Root;log_dir=$Root;run_dir=$Root;artifact_run_dir=$Root;summary=(Join-Path $Root 'summary.json');python=$Python;execution_alias=$null;execution_path_capacity=$null}
$pathEnvironmentNames=@('PYTHONPATH');$savedPathEnvironment=Save-RunEnvironment -Names $pathEnvironmentNames
$nativeContext=Get-RunNativeExecutionContext -Package $package -Paths @($Root)
$profile=@{limits=@{};native_field_query_memory_bytes=1}
$commands=@(@{name='workbench';stage='prepare';arguments=@('--inert')})
$pa=Join-Path $Root 'processor.pa0';[IO.File]::WriteAllText($pa,'inert native field')
$paRecord=@{path=$pa;bytes=(Get-Item $pa).Length;sha256=(Get-FileHash $pa -Algorithm SHA256).Hash}
$iobPreparation=@{requires_vendor_templates=$true;native_pa0_record=$paRecord;script=(Join-Path $Root 'inert-template.lua')}
foreach($kind in @('prepare','template')){foreach($script:mode in @('success','nonzero','confirmed','unknown','missing')){
 $writersStopped=$true;$nativeCompleted=$false;$analysisCodeGuard=$null;$caught=$null;$script:forbiddenClosures=0;$lease=@{token='inert-lease';inherited=$false};$capacity=@{}
 $nativeOperations=[Collections.Generic.List[object]]::new();$ownerContext=$null
 $runObservation=@{stage='native_preparation';timer=[Diagnostics.Stopwatch]::StartNew()}
 $continuationReadGuards=@{streams=@()};$continuationFieldGuards=@{records=[Collections.Generic.List[object]]::new()}
 if($kind-eq'prepare'){
  $source=Protect-ImmutablePaSource -Source $pa -ExpectedBytes $paRecord.bytes -ExpectedSha256 $paRecord.sha256
  $continuationFieldGuards.records.Add(@{path=$pa;owns_guard=(-not$source.already_protected)})
 }
 try {
  try{. ([scriptblock]::Create($(if($kind-eq'prepare'){$preparation.Extent.Text}else{$template.Extent.Text})))}catch{$caught=$_}
  $known=$script:mode-in@('success','nonzero','confirmed')
  if($writersStopped-ne$known){throw "wrong stop fact for $kind/$script:mode : $caught"}
  if(($null-eq$caught)-ne($script:mode-eq'success')){throw "wrong outcome for $kind/$script:mode : $caught"}
  if($script:mode-in@('confirmed','unknown','missing')-and$caught.Exception.Message-ne'ORIGINAL_NATIVE_OBSERVATION_FAILURE'){throw 'primary observation failure was replaced'}
  $held=$global:MassSpectrometryImmutablePaSourceGuards.ContainsKey($pa)
  if($held-ne($kind-eq'prepare'-or-not$known)){throw 'local template guard release did not follow actual stop fact'}
  if(-not$known){
   $primaryRunFailure=$caught;$runObservation=@{stage='native_preparation';timer=[Diagnostics.Stopwatch]::StartNew()};$failureStage='native_preparation';$failureReason=$caught.Exception.Message;$savedPythonPath=$env:PYTHONPATH
   Push-Location .
   . ([scriptblock]::Create('try {} finally '+$owner.Finally.Extent.Text))
   if($script:forbiddenClosures){throw 'unknown preparation writer reached owner closure'}
   $completion=Get-Content (Join-Path $package.result_dir 'native_flight_completion.json') -Raw|ConvertFrom-Json
   if($completion.native_completed-or$completion.writers_stopped){throw 'unknown preparation writer published completion'}
   if(-not$global:MassSpectrometryImmutablePaSourceGuards.ContainsKey($pa)){throw 'unknown preparation writer lost its owner guard'}
   $blocked=$false;try{$writer=[IO.File]::Open($pa,'Open','Write','ReadWrite');$writer.Dispose()}catch{$blocked=$true}
   if(-not$blocked){throw 'unknown preparation writer lost its real PA protection'}
   if($primaryRunFailure.Exception.Message-ne'ORIGINAL_NATIVE_OBSERVATION_FAILURE'){throw 'owner closure replaced primary error'}
  }
 } finally {
  if($global:MassSpectrometryImmutablePaSourceGuards.ContainsKey($pa)){Unprotect-ImmutablePaSource -Source $pa|Out-Null}
 }
}}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO),
                                     str(REPO/"src/msplatform/applications/resources/ion_processor_native_stage.ps1"), directory, sys.executable],
                                    cwd=REPO, timeout=30, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_explicit_field_and_partial_replay_acquire_one_real_source_guard(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory)/"combined_field_owner.ps1"
            script.write_text(r'''param($Repo,$Runner,$Root)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $Repo 'src/msplatform/adapters/simion/resources/short_pa_path_support.ps1')
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$errors=$null;$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$definition=$ast.Find({param($a)$a-is[Management.Automation.Language.FunctionDefinitionAst]-and$a.Name-eq'Protect-IonProcessorPreviousField'},$true)
Invoke-Expression $definition.Extent.Text
$calls=@($ast.FindAll({param($a)$a-is[Management.Automation.Language.CommandAst]-and$a.GetCommandName()-eq'Protect-IonProcessorPreviousField'},$true)|Sort-Object {$_.Extent.StartOffset})
if($calls.Count-ne2){throw 'expected the normal and partial field-consumption branches'}
$normal=$calls[0].Parent.Parent.Parent;$partial=$calls[1].Parent.Parent.Parent
if($normal-isnot[Management.Automation.Language.IfStatementAst]-or$partial-isnot[Management.Automation.Language.IfStatementAst]){throw 'field owner calls lost their production branches'}
# Keep the real OS lock and payload verifier; only shorten contention failure.
$actualPublicationGuard=(Get-Command Enter-RunTerminalConsumptionGuard).ScriptBlock
function Enter-RunTerminalConsumptionGuard {param($RunDirectory)
 $script:guardCalls++
 & $actualPublicationGuard -RunDirectory $RunDirectory -TimeoutSeconds 0
}
$source=Join-Path $Root 'source';$folder=Join-Path $source 'simion'
$run=Join-Path $Root 'child';$inputs=Join-Path $run 'inputs'
New-Item -ItemType Directory -Path $folder,$inputs -Force|Out-Null
$records=@();foreach($suffix in @('#','0','1','2','-surf')){
 $path=Join-Path $folder ('processor.pa'+$suffix);[IO.File]::WriteAllText($path,'inert field '+$suffix)
 $records+=@{path=$path;bytes=(Get-Item $path).Length;sha256=(Get-FileHash $path -Algorithm SHA256).Hash}
}
Set-Content (Join-Path $source 'run_config.json') '{}'
$manifest=Join-Path $source 'run_manifest.json'
@{project='ion_processor';status='success';inputs=@{};outputs=$records}|ConvertTo-Json -Depth 10|Set-Content $manifest
@{native_projection=@{electrode_ids=@(1,2)};native_field=@{source_manifest=$manifest;source_manifest_sha256=(Get-FileHash $manifest -Algorithm SHA256).Hash}}|ConvertTo-Json -Depth 10|Set-Content (Join-Path $inputs 'resolved_model.json')
$package=@{input_dir=$inputs};$continuationFieldRun=$source
$pythonContext=@{projected_paths=@($Root,$Root);environment=@{}}
# Adoption's pure Python projection has separate behavior tests. This fixture
# executes both real owner branches and their real source/PA guards without Fly.
$python={$script:adoptCalls++;$global:LASTEXITCODE=0}
foreach($case in @(@{partial=$false;explicit=$true;missing=0},@{partial=$true;explicit=$true;missing=1},@{partial=$true;explicit=$false;missing=1},@{partial=$true;explicit=$true;missing=0})){
 $wholeUnitReplay=$case.partial;$partialReplayCount=$case.missing;$ResourceProfileStoreRoot=$Root
 $NativeFieldRun=if($case.explicit){$source}else{''}
 $continuationFieldGuards=@{records=[Collections.Generic.List[object]]::new();manifest_stream=$null;run_config_stream=$null;publication_guard=$null}
 $script:guardCalls=0;$script:adoptCalls=0
 try {
  . ([scriptblock]::Create($normal.Extent.Text))
  . ([scriptblock]::Create($partial.Extent.Text))
  $expected=if(-not$case.partial-or$case.missing){1}else{0}
  if($script:guardCalls-ne$expected-or$script:adoptCalls-ne[int]($case.missing-gt0)){throw 'normal/partial explicit-field source acquired more than once or adoption differed'}
  if($continuationFieldGuards.records.Count-ne(5*$expected)){throw 'actual guarded family differs'}
  foreach($path in @($records.path)+@($manifest,(Join-Path $source 'run_config.json'))){
   $blocked=$false;try{$writer=[IO.File]::Open($path,'Open','Write','ReadWrite');$writer.Dispose()}catch{$blocked=$true}
   if($blocked-ne[bool]$expected){throw 'real source protection differs from actual consumption'}
  }
 } finally {
  foreach($entry in $continuationFieldGuards.records){if($entry.owns_guard){Unprotect-ImmutablePaSource -Source $entry.path|Out-Null}}
  foreach($key in @('manifest_stream','run_config_stream','publication_guard')){if($null-ne$continuationFieldGuards[$key]){$continuationFieldGuards[$key].Dispose()}}
 }
 if($global:MassSpectrometryImmutablePaSourceGuards.Count){throw 'source PA guard leaked'}
}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO),
                                     str(REPO/"src/msplatform/applications/resources/ion_processor_native_stage.ps1"), directory],
                                    cwd=REPO, timeout=30, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_partial_adopted_field_keeps_external_guard_without_fresh_write(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory)/"field_owner.ps1"
            script.write_text(r'''param($Runner,$Root)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$errors=$null;$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$calls=@($ast.FindAll({param($a)$a-is[Management.Automation.Language.CommandAst]-and$a.GetCommandName()-eq'Enter-IonProcessorNativeFlightGuards'},$true))
if($calls.Count-ne1){throw 'fresh field guard owner call is not unique'}
$node=$calls[0].Parent.Parent.Parent
if($node-isnot[Management.Automation.Language.IfStatementAst]){throw 'fresh field guard lacks its owner branch'}
$run=$Root;New-Item -ItemType Directory -Path (Join-Path $Root 'inputs')|Out-Null
Set-Content (Join-Path $Root 'inputs/resolved_model.json') '{}'
function Protect-ImmutablePaSource {param($Source) return @{path=$Source;bytes=1;sha256=('A'*64)}}
function Enter-IonProcessorNativeFlightGuards {
 param($ResolvedModel,$Pa0Record,$Context,[switch]$FreshBuild)
 if(-not$FreshBuild){throw 'newly built family was not persisted before protection'}
 $script:freshCalls++
}
foreach($case in @(@{native='';templates=$false},@{native='explicit-parent';templates=$false},@{native='';templates=$true})){
 $NativeFieldRun=$case.native;$partialContinuation=$true;$nativeFlightGuardContext=$null;$script:freshCalls=0
 $resolvedModel=@{native_field=@{directory=$Root;source_manifest=$null}};$dispatchArguments=@()
 if(-not$case.templates){$resolvedModel.native_field.source_manifest='published-parent'}
 $iobPreparation=@{requires_vendor_templates=$case.templates;native_pa0_record=@{path='owned-by-field-provider'}}
 . ([scriptblock]::Create($node.Extent.Text))
 if($script:freshCalls-ne[int]$case.templates){throw 'adopted external family entered fresh writable guard or fresh family was skipped'}
 if(-not$case.templates-and$null-ne$nativeFlightGuardContext){throw 'external family acquired a second guard context'}
}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script),
                                     str(REPO/"src/msplatform/applications/resources/ion_processor_native_stage.ps1"), directory],
                                    cwd=REPO, timeout=30, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


    def test_observation_reports_stage_durations_failure_and_recovery(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as temporary:
            script = Path(temporary) / "observation.ps1"
            script.write_text(r'''param($Runner,$Root)
$ErrorActionPreference='Stop';$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
foreach($name in @('Set-IonProcessorRunStage','Set-IonProcessorRunObservation')){
 $node=$ast.Find({param($a)$a-is[Management.Automation.Language.FunctionDefinitionAst]-and$a.Name-eq$name},$true)
 Invoke-Expression $node.Extent.Text
}
$context=@{timer=[Diagnostics.Stopwatch]::StartNew();stage='prepare';stage_started_seconds=0.0;phase_durations_seconds=[ordered]@{}}
Set-IonProcessorRunStage -Context $context -Stage flight
$summary=@{execution_status='failed';data_validity='unknown';science_status='unknown'}
Set-IonProcessorRunObservation -Summary $summary -Context $context -Run $Root -NativeCompleted $false -WritersStopped $true -FailureStage flight -FailureReason 'worker sentinel'
if($summary.failure_stage-ne'flight'-or$summary.failure_reason-ne'worker sentinel'-or$summary.recovery_action-notmatch'explicit whole-unit replay from the sealed current producer'-or$summary.result_path-ne(Join-Path $Root 'run_manifest.json')-or$summary.phase_durations_seconds.Count-ne2-or$summary.total_elapsed_seconds-lt0){throw 'failure observation incomplete'}
Set-IonProcessorRunObservation -Summary $summary -Context $context -Run $Root -NativeCompleted $false -WritersStopped $false -FailureStage flight
if($summary.recovery_action-notmatch'confirm native writer completion'){throw 'unknown writer authorized recovery'}
Set-IonProcessorRunObservation -Summary $summary -Context $context -Run $Root -NativeCompleted $true -WritersStopped $true
if($null-ne$summary.failure_stage-or$summary.recovery_action-ne'none'){throw 'success observation retained failure'}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO / "src/msplatform/applications/resources/ion_processor_native_stage.ps1"), temporary],
                cwd=REPO, timeout=30, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_owner_preserves_primary_error_when_observation_also_fails(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory)/"finalization.ps1"
            script.write_text(r'''param($Runner,$Root,$Repo)
$ErrorActionPreference='Stop';$errors=$null
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$node=$ast.Find({param($a)$a-is[Management.Automation.Language.TryStatementAst]-and$null-ne$a.Finally-and$a.Finally.Extent.Text-match'ion_processor_observation_error'},$true)
if($null-eq$node){throw 'owner finalization missing'}
$body=$node.Finally.Extent.Text; $body=$body.Substring(1,$body.Length-2)
function Set-IonProcessorRunStage {param($Context,$Stage)}
function Set-IonProcessorRunObservation {param($Summary,$Context,$Run,$NativeCompleted,$WritersStopped,$FailureStage,$FailureReason) throw 'finalization sentinel'}
$runObservation=@{stage='finalization';timer=[Diagnostics.Stopwatch]::StartNew()};$failureStage='';$failureReason=''
$configPath=Join-Path $Root 'run_config.json';Set-Content $configPath '{"inputs":{}}'
$summaryPath=Join-Path $Root 'summary.json';Set-Content $summaryPath '{"status":"failed"}'
$writersStopped=$true;$lease=$null;$analysisCodeGuard=$null;$package=[pscustomobject]@{result_dir=$Root;run_config=$configPath;run_dir=$Root;artifact_run_dir=$Root;summary=$summaryPath;execution_alias=$null;execution_path_capacity=$null;native_path_preparation=@{calls=0;elapsed_seconds=0.0;transport_bytes=0}};$capacity=$null;$runSucceeded=$false;$nativeCompleted=$false
$nativeOperations=[Collections.Generic.List[object]]::new();$ownerContext=@{result_path=(Join-Path $Root 'result.json')};$run=$Root
$continuationReadGuards=@{streams=@()};$continuationFieldGuards=@{records=@();manifest_stream=$null}
$savedPythonPath=$env:PYTHONPATH;$python='fixture';$repoRoot=$Root
$pathEnvironmentNames=@('PYTHONPATH');$savedPathEnvironment=Save-RunEnvironment -Names $pathEnvironmentNames
function Write-RunJson {param($Path,$Value) $Value|ConvertTo-Json -Depth 32|Set-Content $Path}
$caught=$null;Push-Location $Root
try {
 try {throw 'original science sentinel'} catch {$primaryRunFailure=$_;throw} finally {& ([scriptblock]::Create($body))}
}catch{$caught=$_}
if($caught.Exception.Message-ne'original science sentinel'){throw 'primary error was replaced'}
if($caught.Exception.Data['ion_processor_observation_error']-notmatch'finalization sentinel'){throw 'secondary error was not retained'}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO/"src/msplatform/applications/resources/ion_processor_native_stage.ps1"), directory, str(REPO)],
                                    cwd=REPO, timeout=30, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_continuation_source_files_are_locked_before_identity_validation(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory)/"source_guard.ps1"
            script.write_text(r'''param($Runner,$Root)
$ErrorActionPreference='Stop';$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$node=$ast.Find({param($a)$a-is[Management.Automation.Language.FunctionDefinitionAst]-and$a.Name-eq'Protect-IonProcessorContinuationInputs'},$true)
Invoke-Expression $node.Extent.Text
New-Item -ItemType Directory -Force -Path (Join-Path $Root 'simion_batch_0001'),(Join-Path $Root 'simion'),(Join-Path $Root 'results')|Out-Null
$csv=Join-Path $Root 'simion_batch_0001/events.csv';$archive=Join-Path $Root 'results/merged_worker_csv_batch_0001.zip'
$sample=Join-Path $Root 'simion/native_field_samples.csv'
$gas=Join-Path $Root 'simion/gas_field.lua';$binding=Join-Path $Root 'simion/collision_hs1_gas.lua'
$typed=@('native_batch_events_0001.parquet','native_batch_samples_0001.parquet','native_batch_completion_0001.json') |
 ForEach-Object {Join-Path $Root ('results/'+$_)}
$evidence=@($csv,$sample,$gas,$binding)+$typed
foreach($path in ($evidence+@($archive))){[IO.File]::WriteAllText($path,'inert')}
$config=Join-Path $Root 'run_config.json';$manifest=Join-Path $Root 'run_manifest.json'
[IO.File]::WriteAllText($config,'{}')
$outputs=@(($evidence+@($archive))|ForEach-Object {@{path=$_}})
@{inputs=@{};outputs=$outputs;run_config=@{path='run_config.json'}}|ConvertTo-Json -Depth 8|Set-Content $manifest
$context=@{streams=[Collections.Generic.List[object]]::new()}
Protect-IonProcessorContinuationInputs -Predecessor $Root -Context $context
$protected=$evidence+@($manifest,$config)
try {
 foreach($path in $protected){
  $stream=@($context.streams|Where-Object Name -eq $path)
  if($stream.Count-ne1-or-not$stream[0].CanRead-or$stream[0].CanWrite){throw 'continuation source is not held read-only'}
  $blocked=$false
  try{[IO.File]::Open($path,'Open','Write','ReadWrite').Dispose()}catch [IO.IOException]{$blocked=$true}
  if(-not$blocked){throw 'continuation source remained writable'}
 }
 if(@($context.streams|Where-Object Name -eq $archive).Count){throw 'retired worker ZIP was held as current evidence'}
 [IO.File]::Open($archive,'Open','Write','ReadWrite').Dispose()
} finally {
 foreach($stream in $context.streams){$stream.Dispose()}
}
foreach($path in $protected){[IO.File]::Open($path,'Open','Write','ReadWrite').Dispose()}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO/"src/msplatform/applications/resources/ion_processor_native_stage.ps1"), directory],
                                    cwd=REPO, timeout=30, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_public_batch_phase_receives_only_missing_original_units(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory)/"pending.ps1"
            script.write_text(r'''param($Runner,$Root)
$ErrorActionPreference='Stop';$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$node=$ast.Find({param($a)$a-is[Management.Automation.Language.AssignmentStatementAst]-and$a.Left.Extent.Text-eq'$prepareRemaining'},$true)
if($null-eq$node-or$ast.Extent.Text-notmatch'Invoke-SimionBatchPhase.*-PrepareRemaining \$prepareRemaining'){throw 'public phase not wired'}
$batchPlanPath=Join-Path $Root 'batches.json'
@{batches=@(@{index=1;count=2},@{index=2;count=2},@{index=3;count=2})}|ConvertTo-Json -Depth 5|Set-Content $batchPlanPath
$observedIndex=$null;$wholeUnitReplay=$true;$replayKeys=@('batch_0002')
function New-IonProcessorProcessSpecification {param($Batch) return @{name=('batch_'+$Batch.index);scheduler_batch=$Batch}}
Invoke-Expression $node.Extent.Text
$result=& $prepareRemaining $null
if(@($result.pending).Count-ne1-or$result.pending[0].scheduler_batch.index-ne2-or$result.pending[0].scheduler_batch.count-ne2){throw 'missing batch selection differs'}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO/"src/msplatform/applications/resources/ion_processor_native_stage.ps1"), directory],
                                    cwd=REPO, timeout=30, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_continuation_rechecks_frozen_science_before_reuse(self) -> None:
        import copy
        from msplatform.execution.retention import file_record
        from msplatform.execution.terminal_publication import publish_terminal_state
        from msplatform.results.ip_continuation import IP_FLIGHT_COMPLETION
        from msplatform.applications import ip_batch_continuation as continuation
        from msplatform.applications import ip_native_preparation as functional
        from tests.components.ion_processor.test_batching import BatchingTests

        fixture = BatchingTests("runTest")
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        for name in ("processor.gem", "runtime.lua", "processor.fly2", "source_states.lua"):
            (fixture.run/"simion"/name).write_text("inert frozen "+name, encoding="utf-8")
        parent = Path(fixture.temp.name)/"parent"
        shutil.copytree(fixture.run, parent)
        flight = parent / IP_FLIGHT_COMPLETION
        functional.write_json(flight, dict(schema_version=1, role="ion_processor_flight_completion",
            native_completed=False, writers_stopped=True))
        profile = parent / "inputs/runtime_profiles.json"
        run_config = parent / "run_config.json"
        manifest = dict(schema_version=2, role="simulation_run_manifest", project=functional.PROJECT,
            mode="native_electrode_functional", run_id=parent.name, status="failed",
            run_config=file_record(run_config), inputs={"runtime_profiles": file_record(profile)},
            outputs=[file_record(path) for path in parent.rglob("*")
                     if path.is_file() and path not in {profile, run_config}])
        publish_terminal_state(parent, {"status": "failed"}, manifest)
        before = {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()}
        _, actual = continuation.validate_continuation_science(fixture.run, parent)
        self.assertEqual(actual, fixture.config)
        for key in ("baseline", "numerics", "source", "native_operating_point",
                    "native_projection", "native_timing", "coordinate_transform"):
            changed = copy.deepcopy(fixture.config)
            changed[key] = {"changed_frozen_science": True}
            functional.write_json(fixture.run/"inputs/resolved_model.json", changed)
            with self.subTest(key=key), self.assertRaisesRegex(ValueError, "scientific identity differs: "+key):
                continuation.validate_continuation_science(fixture.run, parent)
        fixture.save_config()
        for name in ("gas_field.lua", "collision_hs1_gas.lua"):
            target = fixture.run / "simion" / name
            original = target.read_bytes()
            try:
                target.write_bytes(original + b" changed")
                with self.subTest(name=name), self.assertRaisesRegex(ValueError, "native input differs: " + name):
                    continuation.validate_continuation_science(fixture.run, parent)
            finally:
                target.write_bytes(original)
        for name in ("gas_field.lua", "collision_hs1_gas.lua"):
            target = parent / "simion" / name
            original = target.read_bytes()
            try:
                target.write_bytes(bytes([original[0] ^ 1]) + original[1:])
                with self.subTest(tampered=name), self.assertRaisesRegex(AssertionError, "manifest IP predecessor .* SHA-256 changed"):
                    continuation.validate_continuation_science(fixture.run, parent)
                target.unlink()
                with self.subTest(missing=name), self.assertRaisesRegex(AssertionError, "manifest IP predecessor .* is missing"):
                    continuation.validate_continuation_science(fixture.run, parent)
            finally:
                target.write_bytes(original)
        (fixture.run/"simion/processor.fly2").write_text("changed source transport", encoding="utf-8")
        with self.assertRaisesRegex(ValueError, "native input differs: processor.fly2"):
            continuation.validate_continuation_science(fixture.run, parent)
        self.assertEqual(before, {path: path.read_bytes() for path in parent.rglob("*") if path.is_file()})

    def test_partial_recovery_calibrates_original_715_particle_unit(self) -> None:
        from msplatform.execution.simion_dispatch import plan_simion_dispatch
        from tests.simion.test_resource_scheduler import ResourceSchedulerTests, GIB

        counts = [500, 715, 715, 714, 714, 714, 714, 214]
        batches = []
        start = 1
        for index, count in enumerate(counts, 1):
            batches.append(dict(index=index, count=count, particle_id_min=start,
                particle_id_max=start+count-1, simion_particle_id_offset=start-1))
            start += count
        initial = plan_simion_dispatch(ResourceSchedulerTests().request(), [],
            available_memory_bytes=10*GIB, total_physical_memory_bytes=20*GIB, logical_processors=8)
        initial['limits']['launch_stagger_seconds'] = 1
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / 'run'
            (root/'inputs/partial_batch_replay').mkdir(parents=True)
            (root/'results').mkdir()
            fixed = dict(role='simion_single_wave_particle_batch_plan', coverage='complete_population',
                         particle_count=5000, batches=batches)
            (root/'inputs/partial_batch_replay/batch_plan.json').write_text(json.dumps(fixed), encoding='utf-8')
            (root/'results/dispatch.json').write_text(json.dumps(initial), encoding='utf-8')
            (root/'results/profiles.json').write_text('[]', encoding='utf-8')
            (root/'results/covering_profiles.json').write_text(json.dumps([
                ResourceSchedulerTests.profile(peak=GIB, cpu=80, observed_batch_work_units=715)]), encoding='utf-8')
            script = root/'fixed_recovery.ps1'
            script.write_text(r'''param($Runner,$Repo,$Root,$Python)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$errors=$null;$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$run=$Root;$ipWorkRoot=Join-Path (Split-Path -Parent $Root) 'native-work';New-Item -ItemType Directory -Path $ipWorkRoot|Out-Null
$dispatchPath=Join-Path $Root 'results/dispatch.json';$batchPlanPath=Join-Path $Root 'results/batches.json';$profilesPath=Join-Path $Root 'results/profiles.json'
$wholeUnitReplay=$true;$partialPlan=@{units=@(1..8|ForEach-Object{
 @{key=('batch_{0:D4}'-f$_);action=$(if($_-in@(2,4,8)){'replay'}else{'reuse'})}
})}
$python=$Python
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $Repo 'tools/repository/resource_budget_support.ps1')
# Only host measurements and the vendor command adapter are fixture data.
# The real public phase, process launcher, executor and natural exits run.
function Assert-HostResourceHeavyStage {}
function Get-SystemCpuPercent {[double]0}
function Get-RepositoryAvailableMemoryBytes {[int64](10GB)}
function Get-RepositoryProcessSnapshot {}
function Get-ManagedSolverProcessSample {
 param($RootProcessIds,$TrackedProcessIds,$ProcessSnapshot,$RootProcessStartedAtUtcTicks,$TrackedProcessStartedAtUtcTicks)
 $live=@(Get-Process -Id $RootProcessIds -ErrorAction SilentlyContinue)
 [pscustomobject]@{tracked_process_ids=@($RootProcessIds);active_process_ids=@($live|ForEach-Object Id);
   working_set_bytes=[long]1MB;managed_memory_bytes=[long]1MB;total_processor_time_ticks=[long]0}
}
function Invoke-PreparedPython {param($Arguments)
 if($Arguments[1]-ne'msplatform.execution.simion_dispatch'){throw 'fixed partition was rematerialized'}
 Invoke-RunToolRootContext -RepoRoot $Repo -Operation {
  & $python @Arguments|Out-Host
  if($LASTEXITCODE-ne0){throw 'real scheduler failed'}
 }
}
$baseDispatch=Get-Content $dispatchPath -Raw
$worker=Join-Path $Root 'inert_worker.ps1'
@'
param($Index,$First,$Last)
Start-Sleep -Seconds 3
Write-Output "$Index,$First,$Last"
'@|Set-Content $worker
function New-IonProcessorProcessSpecification {param($Batch)
 return [pscustomobject]@{name=('batch_{0:D4}'-f[int]$Batch.index);scheduler_batch=$Batch;
  file_path=(Get-Process -Id $PID).Path;working_directory=$Root;environment=@{};
  argument_list=@('-NoProfile','-File',$worker,[string]$Batch.index,[string]$Batch.particle_id_min,[string]$Batch.particle_id_max);
  stdout=(Join-Path $Root "$scenario.$($Batch.index).out");stderr=(Join-Path $Root "$scenario.$($Batch.index).err")}
}
function Start-InitialObservationProcess {param($DispatchPlanPath,$ProcessSpecification)
 $record=Start-RepositoryScheduledProcess -Specification $ProcessSpecification
 $script:observedPid=$record.root_process_id
 return [pscustomobject]@{resource_budget_exceeded=$false;completed_naturally=$false;exit_code=$null;
  observed_peak_process_tree_working_set_bytes=[long]1GB;observed_process_cpu_percent=$scenarioCpu;
  observed_background_cpu_percent=0;available_memory_bytes=[long]10GB;total_physical_memory_bytes=[long]20GB;process_record=$record}
}
$setup=$ast.Find({param($a)$a-is[Management.Automation.Language.IfStatementAst]-and$a.Clauses[0].Item1.Extent.Text-eq'$wholeUnitReplay'-and$a.Extent.Text.Contains('$fixedArguments=')},$true)
$emptyProfilesPath=$profilesPath;$profilesPath=Join-Path $Root 'results/covering_profiles.json'
Invoke-Expression $setup.Extent.Text
$covered=Get-Content $dispatchPath -Raw|ConvertFrom-Json
if($covered.estimation.kind-ne'exact_resource_profile'-or$covered.estimation.observed_batch_work_units-ne715-or$covered.limits.maximum_concurrency-ne1){throw 'IP ignored a covering original-unit profile or over-admitted CPU'}
$profilesPath=$emptyProfilesPath
Write-Output 'IP_FIXED_RECOVERY_PROFILE=PASS OBSERVED_WORK_UNITS=715 EXTRA_OBSERVATION=not_required'
foreach($scenario in @('ample','cpu_tight')){
 $scenarioCpu=if($scenario-eq'ample'){20}else{80}
 Set-Content $dispatchPath $baseDispatch
Invoke-Expression $setup.Extent.Text
$dispatch=Get-Content $dispatchPath -Raw|ConvertFrom-Json;$initial=Get-Content $batchPlanPath -Raw|ConvertFrom-Json
$unknown=$dispatch.estimation.kind-eq'initial_observation';$firstSpecification=$null;$replan=$null
$selection=$ast.Find({param($a)$a-is[Management.Automation.Language.IfStatementAst]-and$a.Clauses[0].Item1.Extent.Text-eq'$unknown'},$true)
Invoke-Expression $selection.Extent.Text
if($observedIndex-ne2-or$firstSpecification.scheduler_batch.count-ne715){throw 'bootstrap size replaced original missing unit'}
$pendingAssignment=$ast.Find({param($a)$a-is[Management.Automation.Language.AssignmentStatementAst]-and$a.Left.Extent.Text-eq'$prepareRemaining'},$true)
Invoke-Expression $pendingAssignment.Extent.Text
$script:completed=@();$script:completedRecords=@()
$checkpoint={param($record)$script:completed+=@($record.specification.scheduler_batch.index);$script:completedRecords+=@($record)}
$usagePath=Join-Path $Root "$scenario.usage.json"
$waveAssignment=$ast.Find({param($a)$a-is[Management.Automation.Language.AssignmentStatementAst]-and$a.Left.Extent.Text-eq'$wave'-and$a.Extent.Text.Contains('Invoke-SimionBatchPhase')},$true)
Invoke-Expression $waveAssignment.Extent.Text
$calibrated=Get-Content $dispatchPath -Raw|ConvertFrom-Json
if($calibrated.estimation.kind-ne'observed_batch'){throw 'missing-unit capacity was not observed'}
$usage=Get-Content $usagePath -Raw|ConvertFrom-Json
$peak=$usage.execution_wave.peak_concurrency
if($scenario-eq'ample'-and($calibrated.limits.maximum_concurrency-le1-or$peak-le1)){throw 'sufficient measured resources did not execute overlapping missing units'}
if($scenario-eq'cpu_tight'-and($calibrated.limits.maximum_concurrency-ne1-or$peak-ne1)){throw 'CPU-limited fixed recovery over-admitted'}
if($wave.resource_budget_exceeded-or($script:completed|Sort-Object)-join','-ne'2,4,8'){throw 'completed unit reran, missing unit skipped or observed batch repeated'}
$firstRecord=@($script:completedRecords|Where-Object{$_.specification.scheduler_batch.index-eq2})
if($firstRecord.Count-ne1-or$firstRecord[0].root_process_id-ne$script:observedPid){throw 'live observed process was relaunched instead of retained'}
foreach($record in $script:completedRecords){
 $batch=$record.specification.scheduler_batch
 $expected="$($batch.index),$($batch.particle_id_min),$($batch.particle_id_max)"
 if((Get-Content $record.specification.stdout -Raw).Trim()-ne$expected-or$record.exit_code-ne0){throw 'original ID interval or natural exit differs'}
}
$before=Get-Content (Join-Path $Root 'inputs/partial_batch_replay/batch_plan.json') -Raw
if((Get-Content $batchPlanPath -Raw)-cne$before){throw 'original full partition changed'}
Write-Output "IP_FIXED_RECOVERY=PASS SCENARIO=$scenario PEAK_CONCURRENCY=$peak REPLAYED=2,4,8 REUSED=1,3,5,6,7 OBSERVED_BATCH=2 OBSERVED_COUNT=715"
}
exit 0
''', encoding='utf-8')
            result = subprocess.run(['pwsh', '-NoProfile', '-File', str(script),
                str(REPO/'src/msplatform/applications/resources/ion_processor_native_stage.ps1'), str(REPO), str(root), sys.executable],
                cwd=REPO, capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('SCENARIO=ample', result.stdout)
            self.assertIn('SCENARIO=cpu_tight PEAK_CONCURRENCY=1', result.stdout)
            for line in result.stdout.splitlines():
                if line.startswith('IP_FIXED_RECOVERY'):
                    print(line)


    def test_all_reused_partial_batches_take_real_zero_native_owner_branch(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory)/"all_reused.ps1"
            script.write_text(r'''param($Runner,$Root,$Repo,$PythonRuntime)
$ErrorActionPreference='Stop';$errors=$null
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $Repo 'src/msplatform/execution/resources/workspace_paths.ps1')
$pathContext=@{host_resource_state_path=(Join-Path $Root 'host.sqlite3')}
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$node=$ast.Find({param($a)$a-is[Management.Automation.Language.IfStatementAst]-and$a.Extent.Text.StartsWith('if($wholeUnitReplay-and$partialReplayCount-eq0)')},$true)
if($null-eq$node){throw 'missing continuation branch'}
$run=$Root;$repoRoot=$Root;$python='pythonFixture';$wholeUnitReplay=$true;$partialReplayCount=0
$NativeWorkDirectory=Join-Path $Root 'native-work'
$predecessor='parent';$package=[pscustomobject]@{result_dir=(Join-Path $Root 'results');artifact_run_dir=$Root;run_dir=$Root;execution_alias=$null;execution_path_capacity=$null;python=$PythonRuntime};$partialPlan=@{units=@(@{action='reuse'},@{action='reuse'})}
New-Item -ItemType Directory -Force -Path $NativeWorkDirectory,$package.result_dir,(Join-Path $Root 'inputs/partial_batch_replay')|Out-Null
Set-Content (Join-Path $Root 'inputs/partial_batch_replay/batch_plan.json') '{}'
function pythonFixture {$global:LASTEXITCODE=0;$script:called=@($args)}
function Enter-HostExecutionLease {param($Role,$Stage,$StatePath) if($Role-ne'SIMION'-or$Stage-ne'postprocess'){throw 'heavy admission'};return @{stage=$Stage}}
function Invoke-ResourceBudgetedProcess {throw 'native process started'}
function Invoke-SimionBatchPhase {throw 'native wave started'}
function Write-RunJson {param($Path,$Value) $Value|ConvertTo-Json -Depth 20|Set-Content -LiteralPath $Path}
Invoke-Expression $node.Extent.Text
if(-not$nativeCompleted-or$lease.stage-ne'postprocess'-or$script:called-notcontains'msplatform.applications.ip_batch_merge'){throw 'all-reuse owner branch failed'}
$workIndex=[Array]::IndexOf($script:called,'--native-work')
if($workIndex-lt0-or$script:called[$workIndex+1]-cne$NativeWorkDirectory){throw 'merge did not receive admitted private work'}
$usage=Get-Content (Join-Path $package.result_dir 'simion_batch_resource_usage.json') -Raw|ConvertFrom-Json
if($usage.execution_wave.process_count-ne0-or$usage.execution_wave.reused_batch_count-ne2){throw 'reuse accounting differs'}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO/"src/msplatform/applications/resources/ion_processor_native_stage.ps1"), directory,str(REPO),sys.executable],
                                    cwd=REPO, timeout=30, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_previous_field_manifest_identity_is_held_against_writers(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory)/"prior_field.ps1"
            script.write_text(r'''param($Repo,$Runner,$Root)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $Repo 'src/msplatform/adapters/simion/resources/short_pa_path_support.ps1')
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$errors=$null;$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$node=$ast.Find({param($a)$a-is[Management.Automation.Language.FunctionDefinitionAst]-and$a.Name-eq'Protect-IonProcessorPreviousField'},$true)
Invoke-Expression $node.Extent.Text
$folder=Join-Path $Root 'simion';New-Item -ItemType Directory -Path $folder|Out-Null
$records=@();foreach($suffix in @('#','0','1','2','-surf')){
 $path=Join-Path $folder ('processor.pa'+$suffix);[IO.File]::WriteAllText($path,'field '+$suffix)
 $records+=@{path=$path;bytes=(Get-Item $path).Length;sha256=(Get-FileHash $path -Algorithm SHA256).Hash}
}
Set-Content (Join-Path $Root 'run_config.json') '{}'
@{project='ion_processor';status='success';inputs=@{};outputs=$records}|ConvertTo-Json -Depth 10|Set-Content (Join-Path $Root 'run_manifest.json')
$context=@{records=[Collections.Generic.List[object]]::new();manifest_stream=$null};$model=@{native_projection=@{electrode_ids=@(1,2)}}
$actualHash=(Get-Command Get-ImmutablePaSourceVerificationSha256).ScriptBlock;$script:payloadReads=@{}
function Get-ImmutablePaSourceVerificationSha256 {param($Stream,$Length)
 if(-not$script:payloadReads.ContainsKey($Stream.Name)){$script:payloadReads[$Stream.Name]=0}
 $script:payloadReads[$Stream.Name]++
 & $actualHash -Stream $Stream -Length $Length
}
Protect-IonProcessorPreviousField -FieldRun $Root -ResolvedModel $model -Context $context
if($context.records.Count-ne5){throw 'field family incomplete'}
if($script:payloadReads.Count-ne5-or@($script:payloadReads.Values|Where-Object{$_-ne1}).Count){throw 'protected family was reread'}
foreach($entry in $context.records){
 $blocked=$false;try{$w=[IO.File]::Open($entry.path,'Open','Write','ReadWrite');$w.Dispose()}catch{$blocked=$true}
 if(-not$blocked){throw 'prior field remained writable'}
}
foreach($entry in $context.records){if($entry.owns_guard){Unprotect-ImmutablePaSource -Source $entry.path|Out-Null}}
$context.manifest_stream.Dispose()
$context.run_config_stream.Dispose();$context.publication_guard.Dispose()
$context.records.Clear()
if($global:MassSpectrometryImmutablePaSourceGuards.Count){throw 'guard leaked'}
$target=Join-Path $folder 'processor.pa1';[IO.File]::WriteAllText($target,'wrong 1')
$caught=$false;try{Protect-IonProcessorPreviousField -FieldRun $Root -ResolvedModel $model -Context $context}catch{$caught=$true}
if(-not$caught-or$global:MassSpectrometryImmutablePaSourceGuards.Count){throw 'corrupt source accepted or failed acquisition leaked'}
$manifest=Get-Content (Join-Path $Root 'run_manifest.json') -Raw|ConvertFrom-Json;$manifest.status='running'
$manifest|ConvertTo-Json -Depth 12|Set-Content (Join-Path $Root 'run_manifest.json')
$caught=$false;try{Protect-IonProcessorPreviousField -FieldRun $Root -ResolvedModel $model -Context $context}catch{$caught=$true}
if(-not$caught){throw 'unknown source writer accepted'}
Set-Content (Join-Path $Root '.run_terminal_publication.json') '{}'
$caught=$false;try{Protect-IonProcessorPreviousField -FieldRun $Root -ResolvedModel $model -Context $context}catch{$caught=$true}
if(-not$caught){throw 'pending source journal accepted'}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO), str(REPO/"src/msplatform/applications/resources/ion_processor_native_stage.ps1"), directory],
                                    cwd=REPO, timeout=30, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_batch_completion_records_observed_exit_for_each_owner(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "completion.ps1"
            script.write_text(r'''param($Runner,$Directory)
$ErrorActionPreference='Stop';$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$node=$ast.Find({param($a)$a-is[Management.Automation.Language.AssignmentStatementAst]-and$a.Left.Extent.Text-eq'$checkpoint'},$true)
if($null-eq$node){throw 'worker checkpoint missing'}
Invoke-Expression $node.Extent.Text
$run=$Directory;$ipWorkRoot=Join-Path $Directory 'native-work';$batchPlanPath=Join-Path $Directory 'batch-plan.json'
$script:calls=[Collections.Generic.List[object]]::new()
function Invoke-PreparedPython {param($Arguments)$script:calls.Add($Arguments)}
$batch=@{index=2;count=3}
$attempt=Join-Path $ipWorkRoot 'ip_batch_0002/attempt-0123456789abcdef0123456789abcdef'
$identity=@{root_process_id=$PID;root_process_started_at_utc_ticks=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks}
$record=@{specification=@{scheduler_batch=$batch};completed=$true;exit_code=0;pressure_terminated=$false;ip_sample_work=$attempt;ip_registered_identity=$identity;root_process_id=$PID;root_process_started_at_utc_ticks=$identity.root_process_started_at_utc_ticks}
& $checkpoint $record
if($script:calls.Count-ne1){throw 'naturally stopped worker did not checkpoint'}
$argsSeen=$script:calls[0]
if(($argsSeen[0..9]-join '|')-cne(@('-m','msplatform.applications.ip_batch_merge','--run',$run,'--batch-plan',$batchPlanPath,'--native-work',$ipWorkRoot,'--checkpoint-attempt',$attempt)-join '|')-or$argsSeen[10]-cne'--worker-fact'){throw 'worker checkpoint dispatch differs'}
$actual=$argsSeen[11]|ConvertFrom-Json
if($actual.process.exit_code-ne0-or-not$actual.process.completed-or$actual.process.pressure_terminated-or$actual.batch.index-ne2-or$actual.batch.count-ne3-or
 $actual.process.root_process_id-ne$identity.root_process_id-or$actual.process.root_process_started_at_utc_ticks-ne$identity.root_process_started_at_utc_ticks-or
 $actual.registered.root_process_id-ne$identity.root_process_id-or$actual.registered.root_process_started_at_utc_ticks-ne$identity.root_process_started_at_utc_ticks){throw 'wrong completion fact'}
$record.exit_code=7;& $checkpoint $record
$record.exit_code=0;$record.pressure_terminated=$true;& $checkpoint $record
$record.pressure_terminated=$false;$record.completed=$false;$caught=$false
try {& $checkpoint $record}catch{$caught=$_.Exception.Message-match'lacks its native owner or batch exit fact'}
if(-not$caught){throw 'uncompleted owner accepted'}
$record.completed=$true;$record.ip_sample_work='';$caught=$false
try {& $checkpoint $record}catch{$caught=$_.Exception.Message-match'lacks its registered private observation attempt'}
if(-not$caught-or$script:calls.Count-ne1){throw 'failed, pressure-stopped or unowned worker authorized a checkpoint'}
if($ast.Extent.Text-notmatch '-OnProcessCompleted \$checkpoint'){throw 'checkpoint not wired to public wave'}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO / "src/msplatform/applications/resources/ion_processor_native_stage.ps1"), directory],
                                    cwd=REPO, timeout=30, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_whole_unit_replay_projects_ancestry_before_stage_and_rechecks_after(self) -> None:
        script = (REPO / "src/msplatform/applications/resources/ion_processor_native_stage.ps1").read_text(encoding="utf-8")
        first = script.index("continuation_protection_paths;print")
        stage = script.index("$package=[pscustomobject]")
        second = script.index("continuation_protection_paths;print", first + 1)
        continuation = script.index("msplatform.applications.ip_batch_continuation")
        self.assertLess(first, stage)
        self.assertLess(stage, second)
        self.assertLess(second, continuation)
        self.assertIn("continuation ancestry changed after Store admission", script)

    def test_completed_populations_have_no_new_native_continuation_entry(self) -> None:
        from msplatform.applications import ip_batch_continuation as continuation
        source=(REPO / "src/msplatform/applications/resources/ion_processor_native_stage.ps1").read_text(encoding="utf-8")
        self.assertNotIn("Invoke-IonProcessorCompletedContinuation",source)
        self.assertNotIn("prepare-continuation",source)
        self.assertFalse(hasattr(continuation,"prepare_completed_reanalysis"))
        self.assertFalse((REPO/"src/msplatform/backends/simion/ip_batching.py").exists())


    def test_analysis_exit_distinguishes_scientific_failure_from_diagnostic_failure(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "analysis_fixture.ps1"
            script.write_text(r'''param($Runner)
$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$node=$ast.Find({param($a)$a-is[Management.Automation.Language.FunctionDefinitionAst]-and$a.Name-eq'Set-IonProcessorAnalysisConclusion'},$true)
Invoke-Expression $node.Extent.Text
foreach($case in @(@{code=0;execution='completed';science='passed';data='valid';diagnostics=$true},@{code=2;execution='completed';science='not_passed';data='valid';diagnostics=$true},@{code=1;execution='analysis_failed';science='unknown';data='unknown';diagnostics=$false})){
 $summary=@{};Set-IonProcessorAnalysisConclusion -Summary $summary -AnalysisExit $case.code -NativeCompleted $true
 if($summary.execution_status-ne$case.execution-or$summary.science_status-ne$case.science-or$summary.data_validity-ne$case.data-or$summary.diagnostics_complete-ne$case.diagnostics-or-not$summary.native_completed-or$summary.analysis_exit_code-ne$case.code){throw 'analysis conclusion differs'}
}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO / "src/msplatform/applications/resources/ion_processor_native_stage.ps1")],
                                    cwd=REPO, timeout=30, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_scientific_negative_summary_is_manifest_bound_after_owner_branch(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as directory:
            run = Path(directory) / "20261029_120000__test__simion__negative-fixture"
            run.mkdir()
            summary = run / "summary.json"
            summary.write_text(json.dumps(dict(role="ion_processor_functional_summary", status="failed", checks={"capture": False})), encoding="utf-8")
            (run / "run_config.json").write_text(json.dumps(dict(schema_version=2, run_id=run.name,
                project="ion_processor", mode="native_electrode_functional",
                project_root=str(run), inputs={}, artifact_retention=dict(policy_version=1, **{"class": "solver_review"}, reason="Fixture"))), encoding="utf-8")
            script = run / "owner_fixture.ps1"
            script.write_text(r'''param($Runner,$SummaryPath)
$ErrorActionPreference='Stop';$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$node=$ast.Find({param($a)$a-is[Management.Automation.Language.FunctionDefinitionAst]-and$a.Name-eq'Set-IonProcessorAnalysisConclusion'},$true)
Invoke-Expression $node.Extent.Text
function Write-RunJson {param($Path,$Value) $Value|ConvertTo-Json -Depth 32|Set-Content -LiteralPath $Path -Encoding utf8}
$text=[IO.File]::ReadAllText($Runner)
$start=$text.IndexOf('$summary=Get-Content $package.summary')
$end=$text.IndexOf("`n} catch {",$start)
if($start-lt0-or$end-lt0){throw 'missing actual summary branch'}
$package=@{summary=$SummaryPath;native_path_preparation=@{calls=0;elapsed_seconds=0;transport_bytes=0}};$analysisExit=2;$nativeCompleted=$true;$finished=$false;$runSucceeded=$true;$run=Split-Path $SummaryPath
try {Invoke-Expression $text.Substring($start,$end-$start);throw 'negative exit was accepted'} catch {
 if($_.Exception.Message-notmatch'Analysis or required diagnostics incomplete'){throw}
}
if(-not$finished){throw 'negative completion state differs'}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO / "src/msplatform/applications/resources/ion_processor_native_stage.ps1"), str(summary)],
                                    cwd=REPO, timeout=30, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            script.unlink()
            manifest = publish_fixture_manifest(run, "failed")
            measured = json.loads(summary.read_text(encoding="utf-8-sig"))
            self.assertEqual((measured["analysis_exit_code"], measured["data_validity"], measured["science_status"]), (2, "valid", "not_passed"))
            self.assertTrue(measured["native_completed"] and measured["diagnostics_complete"])
            self.assertTrue(any(Path(record["path"]).resolve() == summary for record in manifest["outputs"]))

    def test_unknown_writer_finally_does_not_release_or_publish(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory() as directory:
            script = Path(directory) / "unknown_fixture.ps1"
            script.write_text(r'''param($Runner,$Repo)
$ErrorActionPreference='Stop'
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$pathEnvironmentNames=@('MASS_SPECTROMETRY_ARTIFACT_ROOT','MASS_SPECTROMETRY_EXECUTION_ROOT','MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH','MASS_SPECTROMETRY_RUN_DIRECTORY','MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY')
$savedPathEnvironment=Save-RunEnvironment -Names $pathEnvironmentNames
$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Runner,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$node=$ast.Find({param($a)$a-is[Management.Automation.Language.TryStatementAst]-and$a.Finally-and$a.Finally.Extent.Text-match'ion_processor_observation_error'},$true)
if($null-eq$node-or$null-eq$node.Finally){throw 'missing owner finally'}
function Exit-HostResourceStage {throw 'host release was called'}
function Exit-ArtifactWorkflowCapacitySession {throw 'capacity release was called'}
function Apply-RunArtifactRetention {throw 'retention was called'}
function Set-IonProcessorRunStage {param($Context,$Stage)}
$runObservation=@{stage='finalization';timer=[Diagnostics.Stopwatch]::StartNew()};$failureStage='';$failureReason=''
$writersStopped=$false;$nativeCompleted=$false;$analysisCodeGuard=$null;$lease=@{token='inert-lease';inherited=$false};$capacity=@{};$package=@{result_dir=$PSScriptRoot;artifact_run_dir=$PSScriptRoot;summary=(Join-Path $PSScriptRoot 'unused_summary.json')};$ownerContext=$null;$primaryRunFailure=$null;$savedPythonPath=$env:PYTHONPATH
Push-Location .
Invoke-Expression ('try {} finally '+$node.Finally.Extent.Text)
$completion=Get-Content (Join-Path $package.result_dir 'native_flight_completion.json') -Raw|ConvertFrom-Json
if($completion.native_completed-or$completion.writers_stopped-or(Test-Path -LiteralPath $package.summary)){
 throw 'unknown writer published completed science'
}
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO / "src/msplatform/applications/resources/ion_processor_native_stage.ps1"),str(REPO)],
                                    cwd=REPO, timeout=30, capture_output=True, text=True, encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_public_launcher_resolves_project_configuration_before_native_admission(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required")
        with tempfile.TemporaryDirectory(prefix="ip_launcher_inputs_") as directory:
            script = Path(directory) / "launcher_inputs.ps1"
            script.write_text(r'''param($Repo,$Runner,$Python)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$source=Get-Content -LiteralPath $Runner -Raw
$repoRoot=$Repo;$ConfigurationDirectory=''
$packageRoot=Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $Runner))
$env:MASS_SPECTROMETRY_RUN_DIRECTORY=Join-Path $PSScriptRoot 'admitted-run'
$inputs=Join-Path $env:MASS_SPECTROMETRY_RUN_DIRECTORY 'inputs'
New-Item -ItemType Directory -Path $inputs -Force|Out-Null
Copy-Item -LiteralPath (Join-Path $packageRoot 'components/ion_processor/config/runtime_profiles.json') -Destination (Join-Path $inputs 'runtime_profiles.json')
foreach($line in $source -split "\r?\n"){
 if($line-match'^\$(projectRoot|runtimeRegistry|profiles|profile|configurationRoot)='){Invoke-Expression $line}
}
$expected=Join-Path $Repo 'src/msplatform/components/ion_processor/config'
if($configurationRoot-ne$expected){throw "default configuration root differs: $configurationRoot"}
if($profile.profile_id-ne'native_functional'){throw 'runtime profile was not selected'}
$runtimeRegistry=Get-Content (Join-Path $configurationRoot 'runtime_profiles.json') -Raw|ConvertFrom-Json
if($runtimeRegistry.project_id-ne'ion_processor'){throw 'project input identity differs'}
'IP_LAUNCHER_INPUTS=PASS'
''', encoding="utf-8")
            result = subprocess.run([pwsh, "-NoProfile", "-File", str(script), str(REPO),
                str(REPO / "src/msplatform/applications/resources/ion_processor_native_stage.ps1"), sys.executable],
                cwd=directory, timeout=30, capture_output=True, text=True,
                encoding="utf-8", errors="replace")
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("IP_LAUNCHER_INPUTS=PASS", result.stdout)

    def check_mode(self, mode: str) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required for real Windows file-guard fixture")
        with tempfile.TemporaryDirectory(prefix="native_guard_fixture_") as temporary:
            directory = Path(temporary)
            baseline = json.loads((PROJECT / "config/baseline.json").read_text(encoding="utf-8"))
            numerics = json.loads((PROJECT / "config/numerics.json").read_text(encoding="utf-8"))
            model = {"native_projection": native_projection(baseline, numerics)}
            (directory / "resolved_model.json").write_text(json.dumps(model), encoding="utf-8")
            script = directory / "fixture.ps1"
            script.write_text(HARNESS, encoding="utf-8")
            result = subprocess.run([pwsh, "-NoLogo", "-NoProfile", "-File", str(script), str(REPO),
                                     str(REPO / "src/msplatform/applications/resources/ion_processor_native_stage.ps1"), str(directory), mode],
                                    cwd=REPO, timeout=30, capture_output=True, text=True,
                                    encoding="utf-8", errors="replace", check=False)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("GUARD_FIXTURE_PASS", result.stdout)
            receipt = json.loads((directory / "verification.json").read_text(encoding="utf-8-sig"))
            if mode != "acquisition":
                self.assertEqual(len(receipt["records"]), len(model["native_projection"]["electrode_ids"])+3)
            if mode == "drift":
                self.assertEqual(sum(r["verified"] for r in receipt["records"]), len(receipt["records"])-1)
                self.assertIn("protection interrupted", " ".join(receipt["errors"]))

    def test_all_derived_members_guarded_and_verified(self) -> None:
        self.check_mode("success")

    def test_fresh_writable_build_is_persisted_before_guarding(self) -> None:
        self.check_mode("fresh")

    def test_existing_owner_guard_is_preserved(self) -> None:
        self.check_mode("outer")

    def test_identity_drift_records_failure_and_releases_all_owned_guards(self) -> None:
        self.check_mode("drift")

    def test_partial_acquisition_failure_releases_owned_guards(self) -> None:
        self.check_mode("acquisition")

    def test_post_observation_failure_waits_for_healthy_worker_without_stopping_it(self) -> None:
        pwsh = shutil.which("pwsh")
        if pwsh is None:
            self.skipTest("PowerShell 7 required for real healthy-worker failure fixture")
        with tempfile.TemporaryDirectory(prefix="healthy_formal_failure_") as temporary:
            directory = Path(temporary)
            script = directory / "fixture.ps1"
            script.write_text(HEALTHY_FORMAL_FAILURE_HARNESS, encoding="utf-8")
            result = subprocess.run(
                [pwsh, "-NoLogo", "-NoProfile", "-File", str(script),
                 str(REPO / "src/msplatform/applications/resources/ion_processor_native_stage.ps1"), str(directory)],
                cwd=REPO, timeout=30, capture_output=True, text=True,
                encoding="utf-8", errors="replace", check=False,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("HEALTHY_FORMAL_FAILURE_PASS", result.stdout)
