param(
  [Parameter(Mandatory=$true)][string]$PreparedRuntime,
  [Parameter(Mandatory=$true)][string]$SimionExe,
  [Parameter(Mandatory=$true)][string]$RuntimeReportPath
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$runtimeRoot = (Resolve-Path -LiteralPath $PreparedRuntime).Path
$runtimeIob = Join-Path $runtimeRoot 'oatof_ideal_grounded.iob'
$runtimeResolved = Join-Path $runtimeRoot 'oatof_resolved.lua'
& (Join-Path $PSScriptRoot 'verify_iob_runtime_contract.ps1') `
  -IobPath $runtimeIob -ExpectedTrajectoryQuality 8 -ExpectedInstances 4 -SimionExe $SimionExe
if ($LASTEXITCODE -ne 0) { throw 'Prepared diagnostic IOB validation failed.' }
Push-Location -LiteralPath $runtimeRoot
try {
  & $SimionExe --nogui lua (Join-Path $PSScriptRoot 'verify_oatof_runtime.lua') `
    $RuntimeReportPath $runtimeIob $runtimeResolved
  if ($LASTEXITCODE -ne 0 -or -not (Select-String -LiteralPath $RuntimeReportPath -Pattern '^STATUS=PASS$' -Quiet)) {
    throw 'Prepared diagnostic runtime geometry validation failed.'
  }
} finally { Pop-Location }
Write-Output 'PREPARED_RUNTIME_GEOMETRY=PASS'
