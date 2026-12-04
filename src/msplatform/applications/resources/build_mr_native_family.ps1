# Build one current MR native family inside the supplied Store-owned stage.
#Requires -Version 7.0
[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$PackagePath,
  [Parameter(Mandatory)][string]$BankGenerationDirectory,
  [Parameter(Mandatory)][string]$CacheKey,
  [Parameter(Mandatory)][string]$GenerationSha256,
  [Parameter(Mandatory)][string]$PythonExe,
  [Parameter(Mandatory)][string]$HostContextJson
)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$hostContext=ConvertFrom-Json $HostContextJson -AsHashtable
$package=Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8|ConvertFrom-Json
$runRoot=[IO.Path]::GetFullPath([string]$package.artifact_run_dir)
$runId=Split-Path -Leaf $runRoot
$python=$PythonExe
$packageRootText=& $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if($LASTEXITCODE-ne0){throw 'Installed scientific package is unavailable.'}
$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$repoRoot=Split-Path -Parent $packageRoot
$executionResources=Join-Path $packageRoot 'execution/resources'
. (Join-Path $executionResources 'run_artifact_support.ps1')
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
$simionResources=Join-Path $packageRoot 'adapters/simion/resources'
. (Join-Path $simionResources 'native_corridor_runtime_support.ps1')
. (Join-Path $PSScriptRoot 'pa_family_source_lease.ps1')
# Invoke-SimionStage is the existing technical PID/pipe-drain transport. It
# selects no OA geometry, particle cohort, field, or scientific operation.
. (Join-Path $simionResources 'oa_mr_transport.ps1')
$simion=[string]$hostContext.tools.simion
$canonicalSolverDir=Join-Path $runRoot 'runtime/native_corridor_family'
$solverDir=Join-Path ([string]$package.run_dir) 'runtime/native_corridor_family'
$logDir=[string]$package.log_dir
$nativeOperations=[Collections.Generic.List[object]]::new()
$writerCompletion=@{stopped=$true}
$nativePhaseTimings=@{}
$lease=$null;$failure=$null;$runtimeSession=$null
try {
  $null=New-Item -ItemType Directory -Path $solverDir
  $lease=Enter-HostExecutionLease -Role SIMION -Stage prepare -RunId $runId
  $family=New-NativeCorridorRuntimeFamily -BankGenerationDirectory $BankGenerationDirectory `
    -StoreRoot ([string]$package.capacity_session.artifact_root) -CacheKey $CacheKey `
    -GenerationSha256 $GenerationSha256 -DestinationDirectory $solverDir -Python $python `
    -RepoRoot $repoRoot -SimionExe $simion -ResourceLease $lease -RunId $runId `
    -ClaimSource {param($SourceArguments) Get-NativeFastAdjustRuntimeSource @SourceArguments -RetainSourceClaim} `
    -ReleaseSource {param($Source) Close-NativeFastAdjustRuntimeSource -Source $Source} `
    -InvokeNativeOperation {param($ArgumentList,$OperationId)
      Invoke-SimionStage -Stage $OperationId -Arguments $ArgumentList -ResourceLease $lease
    }
  $lease=$family.resource_lease
  $runtimeSession=[pscustomobject]@{directory=$canonicalSolverDir;owner_run_directory=$runRoot}
  Protect-ManagedNativeFamily -Session $runtimeSession -FreshGeneration
  $family.receipt.controller_path=Join-Path $canonicalSolverDir 'mrtof_analyzer_corridor.pa0'
  $members=@()
  foreach($index in 0..8){
    $path=Join-Path $canonicalSolverDir ('mrtof_analyzer_corridor.pa'+$index)
    $file=Get-Item -LiteralPath $path
    if($file.Attributes-band[IO.FileAttributes]::ReparsePoint-or$file.PSIsContainer){throw 'Native array must be a direct regular file.'}
    $members+=,@{name=$file.Name;bytes=[int64]$file.Length}
  }
  if(@(Get-ChildItem -LiteralPath $solverDir -Force).Count-ne9){throw 'Native family contains an unexpected member.'}
  Write-RunJson -Path (Join-Path $package.result_dir 'native_family.json') -Depth 30 -Value @{
    schema_version=1;role='mrtof_native_runtime_family';status='prepared';run_id=$runId
    runtime_receipt=$family.receipt;members=$members
  }
  Write-RunJson -Path $package.summary -Depth 20 -Value @{
    schema_version=1;role='mrtof_native_runtime_family_summary';status='success';run_id=$runId
    cache_key=$CacheKey;generation_sha256=$GenerationSha256;member_count=9
  }
} catch {
  $failure=$_
  Write-RunJson -Path $package.summary -Depth 20 -Value @{
    schema_version=1;role='mrtof_native_runtime_family_summary';status='failed';run_id=$runId;reason=$_.Exception.Message
  }
  throw
} finally {
  if($null-ne$runtimeSession){Suspend-NativeCorridorRuntimeSession -Session $runtimeSession}
  if($null-ne$lease){
    try {
      $released=Exit-HostResourceStage -Lease $lease -PassThru
      if($lease.inherited-or$null-eq$released-or$released.status-ne'released'-or$released.token-ne$lease.token){throw 'Native family host lease release is unconfirmed.'}
    } catch {if($null-ne$failure){Write-Warning "Host release failed after native failure: $_"}else{throw}}
  }
}
