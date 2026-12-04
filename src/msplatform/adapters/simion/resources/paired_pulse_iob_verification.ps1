Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Confirm-PulseIobVerification {
  param([ValidateSet('after_build','after_first_fly')][string]$Operation,$Case,$BuildResult,
    [string]$Phase,[string]$RunDirectory,[string]$SimionExe,$Limits,[string]$Python,[string]$RepoRoot)
  if(-not(Get-Command Assert-PairedPulseCapability -CommandType Function -ErrorAction SilentlyContinue)){throw 'Pulse IOB verification requires its authenticated managed phase.'}
  Assert-PairedPulseCapability -ExpectedPhase baseline
  $context=@{Python=$Python;RepoRoot=$RepoRoot;RunDirectory=$RunDirectory}
  $name=[string]$Case.case_id
  if($Operation-eq'after_first_fly'){
    $null=Invoke-FrontendRuntimePython @context -Name "$Phase.$name.controls-after" -Arguments @('-c',
      'import json,sys;from msplatform.execution.retention import verify_record;[verify_record("saved pulse control",r) for r in json.loads(sys.argv[1])]',
      (ConvertTo-Json -InputObject @($Case.control_records) -Depth 100 -Compress))
    return
  }
  $buildLog=Join-Path $RunDirectory "logs/$Phase.$name.assembly.stdout.log"
  if(-not(Get-Content -LiteralPath $buildLog -Raw).Contains('PAIRED_ACCELERATOR_PULSE_IOB_BUILD=PASS')){
    throw 'Pulse IOB build completion marker missing.'
  }
  $reopenLog=Join-Path $RunDirectory "logs/$Phase.$name.reopen.stdout.log"
  $reopenPaths=@([string]$Case.working_directory,[string]$Case.iob_path)+@($Case.reopen_arguments|Where-Object{[IO.Path]::IsPathFullyQualified([string]$_)})
  $reopenContext=Get-RunNativeExecutionContext -Package $package -Paths $reopenPaths -Tool SIMION
  $reopenProjected=Project-RunPath -Paths (@([string]$Case.working_directory)+[string[]]$Case.reopen_arguments) -ArtifactRunDir $package.artifact_run_dir -RunDir $reopenContext.run_dir -Python $Python
  $script:writersStopped=$false
  try{
  $checked=Invoke-ResourceBudgetedProcess -Limits $Limits -RunDir $RunDirectory -FilePath $SimionExe `
    -ArgumentList ([string[]]$reopenProjected[1..($reopenProjected.Count-1)]) -WorkingDirectory $reopenProjected[0] -Environment $reopenContext.environment `
    -UsagePath (Join-Path $RunDirectory "logs/$Phase.$name.reopen.usage.json") `
    -RedirectStandardOutput $reopenLog -RedirectStandardError (Join-Path $RunDirectory "logs/$Phase.$name.reopen.stderr.log")
    Add-FrontendNativeOperation -NativeOperations $nativeOperations -NativeResourceReleaseId ([string]$lease.token) -OperationId "$Phase.$name.reopen" -ProcessRecord $checked
    $script:writersStopped=$true
  }catch{
    Add-FrontendNativeOperation -NativeOperations $nativeOperations -NativeResourceReleaseId ([string]$lease.token) -OperationId "$Phase.$name.reopen" -ExceptionData $_.Exception.Data
    $script:writersStopped=($_.Exception.Data.Contains('observed_process_exit_confirmed')-and[bool]$_.Exception.Data['observed_process_exit_confirmed'])
    if(-not$writersStopped){$script:writerUnknown=$true}
    throw
  }
  if($checked.resource_budget_exceeded-or$checked.exit_code-ne0-or
      -not(Get-Content -LiteralPath $reopenLog -Raw).Contains('PAIRED_ACCELERATOR_PULSE_IOB_VERIFY=PASS')){
    throw 'Saved pulse IOB independent reopen failed.'
  }
  $binding=Invoke-FrontendRuntimePython @context -Name "$Phase.$name.bind-controls" -Json -Arguments @('-c',
    'import json,sys;from pathlib import Path;from msplatform.execution.retention import verify_record;from msplatform.execution.retention import file_record;records=json.loads(sys.argv[1]);[verify_record("prepared pulse control",r) for r in records];print(json.dumps(dict(control_records=records+[file_record(Path(sys.argv[2]))],iob_reopen_record=file_record(Path(sys.argv[3])))))',
    (ConvertTo-Json -InputObject @($Case.control_records) -Depth 100 -Compress),$Case.iob_path,$reopenLog)
  $Case|Add-Member -NotePropertyName control_records -NotePropertyValue @($binding.control_records) -Force
  $Case|Add-Member -NotePropertyName iob_reopen_record -NotePropertyValue $binding.iob_reopen_record -Force
  Write-RunJson -Path $Case.receipt_path -Value $Case -Depth 100
}
