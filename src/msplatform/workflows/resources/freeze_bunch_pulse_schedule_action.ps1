[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$PackagePath
)

Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$projectId='multi_reflection_tof'
$package=Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
$studyArguments=$package['arguments']
$BunchSourceRunManifest=[string]$studyArguments['BunchSourceRunManifest']
$StaticPilotRunManifest=[string]$studyArguments['StaticPilotRunManifest']
$PilotTrialReceiptPath=[string]$studyArguments['PilotTrialReceiptPath']
$PilotLogPath=[string]$studyArguments['PilotLogPath']
$GuardUs=[double]$studyArguments['GuardUs']
$PulseOffTimeUs=if($null-ne$studyArguments['PulseOffTimeUs']){[double]$studyArguments['PulseOffTimeUs']}else{$null}
$workspaceRoot=$package['workspace_root']
$repoRoot=$workspaceRoot
$artifactRoot=$package['artifact_root']
$python=$package['python_exe']
$RunId=$package['run_id']
if(-not(Test-Path -LiteralPath $python -PathType Leaf)){throw "Python 3.11 environment is missing: $python"}
$packageRootText=& $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if($LASTEXITCODE-ne0){throw 'Installed msplatform package is unavailable.'}
$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$sourceManifest=(Resolve-Path -LiteralPath $BunchSourceRunManifest).Path
$pilotManifest=(Resolve-Path -LiteralPath $StaticPilotRunManifest).Path
$pilotReceipt=(Resolve-Path -LiteralPath $PilotTrialReceiptPath).Path
$pilotLog=(Resolve-Path -LiteralPath $PilotLogPath).Path
$sourceRun=Split-Path -Parent $sourceManifest
$pilotRun=Split-Path -Parent $pilotManifest

. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')

function Get-VerifiedOutputRecord {
  param(
    [Parameter(Mandatory)][object[]]$Records,
    [Parameter(Mandatory)][string]$Path,
    [Parameter(Mandatory)][string]$Label
  )
  $resolved=[IO.Path]::GetFullPath($Path)
  $matches=@($Records|Where-Object{
    $_.exists -and -not[string]::IsNullOrWhiteSpace([string]$_.path) -and
    [IO.Path]::GetFullPath([string]$_.path)-eq$resolved
  })
  if($matches.Count-ne 1){throw "Verified run manifest must bind exactly one $Label output."}
  $record=$matches[0]
  if((Get-FileHash -LiteralPath $resolved -Algorithm SHA256).Hash-ne([string]$record.sha256).ToUpperInvariant()){
    throw "$Label differs from its verified run manifest."
  }
  return $record
}

$runConfig=$package['run_config'];$summary=$package['summary'];$resultDir=$package['result_dir'];$logDir=$package['log_dir']
$failureStage='preflight'
try{
  $failureStage='verify_sources'
  & $python -I -B -c 'from msplatform.execution.manifest_verification import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)' $sourceManifest `
    --require-status success --require-project $projectId --require-mode deterministic_bunch_source_materialization
  if($LASTEXITCODE-ne 0){throw 'Bunch source run manifest failed verification.'}
  & $python -I -B -c 'from msplatform.execution.manifest_verification import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)' $pilotManifest `
    --require-status success --require-project $projectId
  if($LASTEXITCODE-ne 0){throw 'Static pilot run manifest failed verification.'}
  $sourceData=Get-Content -LiteralPath $sourceManifest -Raw -Encoding UTF8|ConvertFrom-Json
  $pilotData=Get-Content -LiteralPath $pilotManifest -Raw -Encoding UTF8|ConvertFrom-Json
  if($pilotData.mode-notin@('finite_3d_two_prism_voltage_trial','finite_3d_bunch_static_pilot')){
    throw "Unsupported static bunch pilot run mode: $($pilotData.mode)"
  }
  $sourceReceiptPath=Join-Path $sourceRun 'results\bunch_source_receipt.json'
  Get-VerifiedOutputRecord -Records @($sourceData.outputs) -Path $sourceReceiptPath -Label 'bunch source receipt'|Out-Null
  Get-VerifiedOutputRecord -Records @($pilotData.outputs) -Path $pilotReceipt -Label 'static pilot trial receipt'|Out-Null
  Get-VerifiedOutputRecord -Records @($pilotData.outputs) -Path $pilotLog -Label 'static pilot log'|Out-Null

  $failureStage='freeze_inputs'
  $frozenSourceManifest=Copy-VerifiedRunInput -Source $sourceManifest -Destination (Join-Path $package['input_dir'] 'bunch_source_run_manifest.json')
  $frozenSourceReceipt=Copy-VerifiedRunInput -Source $sourceReceiptPath -Destination (Join-Path $package['input_dir'] 'bunch_source_receipt.json')
  $frozenPilotManifest=Copy-VerifiedRunInput -Source $pilotManifest -Destination (Join-Path $package['input_dir'] 'static_pilot_run_manifest.json')
  $frozenPilotReceipt=Copy-VerifiedRunInput -Source $pilotReceipt -Destination (Join-Path $package['input_dir'] 'static_pilot_trial_receipt.json')
  $frozenPilotLog=Copy-VerifiedRunInput -Source $pilotLog -Destination (Join-Path $package['input_dir'] 'static_pilot.log')
  $configuration=Get-Content -LiteralPath $runConfig -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $configuration.inputs=[ordered]@{
    bunch_source_run_manifest=$frozenSourceManifest
    bunch_source_receipt=$frozenSourceReceipt
    static_pilot_run_manifest=$frozenPilotManifest
    static_pilot_trial_receipt=$frozenPilotReceipt
    static_pilot_log=$frozenPilotLog
  }
  $configuration.parameters=[ordered]@{
    lifecycle_stage='complete_bunch_safe_exit_schedule_freeze'
    guard_us=$GuardUs
    pulse_off_time_us=$PulseOffTimeUs
    pulse_off_time_authority=$(if($null-eq$PulseOffTimeUs){'cohort_last_safe_exit_plus_guard'}else{'caller_common_envelope_verified_against_this_cohort'})
    guard_authority='mandatory_cli_value_recorded_in_run_config_and_schedule'
    solver_execution='none'
  }
  Write-RunJson -Path $runConfig -Value $configuration

  $failureStage='freeze_schedule'
  $schedule=Join-Path $resultDir 'bunch_global_pulse_schedule.json'
  $log=Join-Path $logDir 'freeze_bunch_pulse_schedule.log'
  Push-Location -LiteralPath $workspaceRoot
  try{
    $freezeArguments=@('-m','msplatform.backends.simion.mr_bunch_source',
      'freeze-schedule','--source-receipt',$frozenSourceReceipt,'--pilot-log',$frozenPilotLog,
      '--pilot-trial-receipt',$frozenPilotReceipt,'--guard-us',([string]::Format([Globalization.CultureInfo]::InvariantCulture,'{0:R}',$GuardUs)),'--output',$schedule)
    if($null-ne$PulseOffTimeUs){$freezeArguments+=@('--pulse-off-time-us',([string]::Format([Globalization.CultureInfo]::InvariantCulture,'{0:R}',[double]$PulseOffTimeUs)))}
    & $python -I -B @freezeArguments 2>&1|Tee-Object -FilePath $log
    if($LASTEXITCODE-ne 0){throw 'Bunch pulse schedule freeze failed.'}
  }finally{Pop-Location}
  $scheduleData=Get-Content -LiteralPath $schedule -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  Write-RunJson -Path $summary -Depth 16 -Value ([ordered]@{
    schema_version=1;role='mrtof_bunch_global_pulse_schedule_run_summary';status='success'
    qualification='complete_static_pilot_cohort_schedule__no_fixed_time_flight'
    schedule=$scheduleData
  })
  Write-Host "MRTOF_BUNCH_PULSE_SCHEDULE_RUN=PASS RUN_ID=$RunId TIME_US=$($scheduleData.pulse_off_time_us)"
}catch{
  Write-RunJson -Path $summary -Depth 12 -Value ([ordered]@{
    schema_version=1
    role='mrtof_bunch_global_pulse_schedule_run_summary'
    status='failed'
    failure_stage=$failureStage
    reason=$_.Exception.Message
  })
  throw
}
