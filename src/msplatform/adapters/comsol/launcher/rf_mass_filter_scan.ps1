# Concrete RF+DC mass-filter COMSOL scan invocation, under the existing managed worker.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-RfMassFilterComsolScan {
  param(
    [Parameter(Mandatory)][string]$PackageRoot,
    [Parameter(Mandatory)][Collections.IDictionary]$HostContext,
    [Parameter(Mandatory)][string]$ScanConfig,
    [Parameter(Mandatory)][string]$TaskScript,
    [Parameter(Mandatory)][string]$ReportPath,
    [Parameter(Mandatory)][string]$RunId,
    [Parameter(Mandatory)][string]$RunDir,
    [Parameter(Mandatory)][string]$CompletionPath,
    [Parameter(Mandatory)][string]$TrackedScratch,
    [Parameter(Mandatory)][string]$MeterRunDir,
    [Parameter(Mandatory)][pscustomobject]$Limits,
    [Parameter(Mandatory)][string]$UsagePath,
    [Parameter(Mandatory)][ref]$NativeAttempted
  )
  $names=@('RFQUAD_SCAN_CONFIG','COMSOL_BOOTSTRAP_REPORT','RFQUAD_MASS_FILTER_NATIVE_WORK')
  $environment=Save-RunEnvironment -Names $names
  try {
    $env:RFQUAD_SCAN_CONFIG=$ScanConfig;$env:COMSOL_BOOTSTRAP_REPORT=$ReportPath
    $env:RFQUAD_MASS_FILTER_NATIVE_WORK=$TrackedScratch
    . (Join-Path $PackageRoot 'adapters/comsol/launcher/resolve_comsol_64.ps1')
    $comsolLauncherParameters=Get-ComsolLauncherParameters -HostContext $HostContext -WorkingDirectory $HostContext.workspace
    $NativeAttempted.Value=$true
    & (Join-Path $PackageRoot 'adapters/comsol/launcher/run_comsol_r2025b.ps1') @comsolLauncherParameters `
      -TaskScript $TaskScript -ReportPath $ReportPath -RunId $RunId -RunDir $RunDir -CompletionPath $CompletionPath `
      -TrackedScratch $TrackedScratch -MeterRunDir $MeterRunDir -Limits $Limits -UsagePath $UsagePath `
      -StartupAttempts 1 -StartupReportTimeoutSeconds 1200 -UseManagedJob
    if($LASTEXITCODE-ne 0){throw 'COMSOL RF+DC mass-filter scan failed.'}
  } finally { Restore-RunEnvironment -Names $names -Snapshot $environment }
}
