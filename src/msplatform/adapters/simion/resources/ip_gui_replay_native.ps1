[CmdletBinding()]
param(
 [Parameter(Mandatory)][string]$SimionExe,
 [switch]$FieldOnly
)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '../../../execution/resources/require_powershell7.ps1')
$run=$env:MASS_SPECTROMETRY_RUN_DIRECTORY
if(-not$run){throw 'Managed GUI replay run directory is missing'}
$executionPath=Join-Path $run 'inputs/gui_native_execution.json'
$execution=Get-Content -LiteralPath $executionPath -Raw -Encoding UTF8|ConvertFrom-Json
if($execution.native_field_query_memory_bytes-isnot[long]-and$execution.native_field_query_memory_bytes-isnot[int]){throw 'Native query memory declaration must be integer bytes'}
if($execution.native_field_query_memory_bytes-le0){throw 'Native query memory declaration must be positive'}
if(-not(Test-Path -LiteralPath $SimionExe -PathType Leaf)){throw 'SIMION executable missing for private GUI field build'}
$hostContext=$env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON|ConvertFrom-Json -AsHashtable
. (Join-Path $PSScriptRoot '../../../execution/resources/host_execution_lease.ps1') -HostContext $hostContext
. (Join-Path $PSScriptRoot '../../../execution/resources/resource_process_support.ps1')
$solver=Join-Path $run 'simion'
$numerics=Get-Content -LiteralPath (Join-Path $run 'inputs/numerics.json') -Raw -Encoding UTF8|ConvertFrom-Json
$limits=$execution.limits
$commands=@(
 @{name='gem';stage='prepare';arguments=@('--nogui','--noprompt','gem2pa','processor.gem','processor.pa#')},
 @{name='refine';stage='pa_refine';arguments=@('--nogui','--noprompt','refine',"--convergence=$($numerics.refine_convergence_v)",'processor.pa#')},
 @{name='workbench';stage='prepare';arguments=@('--nogui','--noprompt','lua',(Join-Path $solver 'build_gui_workbench.lua'))}
)
if($FieldOnly){
 if(-not$env:MSPLATFORM_IP_FIELD_WIRE_DIR-or-not(Test-Path -LiteralPath $env:MSPLATFORM_IP_FIELD_WIRE_DIR -PathType Container)){
  throw 'Managed GUI field-only operation requires its declared private wire directory'
 }
 $commands=@(@{name='potential_audit';stage='prepare';arguments=@('--nogui','--noprompt','lua',(Join-Path $solver 'probe_native_field.lua'))})
}
$lease=$null;$completed=$false
try{
 $lease=Enter-HostExecutionLease -Role SIMION -Stage prepare
 foreach($command in $commands){
  $stageBudget=Get-HostResourceBudget -Role SIMION -Stage $command.stage
  if($command.name-eq'potential_audit'){$stageBudget.memory_bytes=[long]$execution.native_field_query_memory_bytes}
  $lease=Update-HostResourceStage -Lease $lease -Stage $command.stage -Budget $stageBudget -RetainedMemoryBytes 0
  $result=Invoke-ResourceBudgetedProcess -Limits $limits -RunDir $run -UsagePath (Join-Path $run "results/$($command.name)_resource_usage.json") -FilePath $SimionExe -ArgumentList $command.arguments -WorkingDirectory $solver -RedirectStandardOutput (Join-Path $run "logs/$($command.name).log") -RedirectStandardError (Join-Path $run "logs/$($command.name).stderr.log")
  if($result.exit_code-ne0){throw "Private GUI preparation stage failed: $($command.name)"}
 }
 $completed=$true
}finally{
 if($null-ne$lease){Exit-HostExecutionLease -Lease $lease -Outcome $(if($completed){'success'}else{'failed'}) -RunId (Split-Path -Leaf $run)}
}
