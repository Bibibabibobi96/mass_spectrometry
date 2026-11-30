[CmdletBinding()]
param(
  [Parameter(Mandatory = $true)][string]$WorkspaceRoot,
  [Parameter(Mandatory = $true)][string]$ArtifactRootPath,
  [Parameter(Mandatory = $true)][string]$ScienceRoot,
  [Parameter(Mandatory = $true)][string]$StoreRoot,
  [Parameter(Mandatory = $true)][string]$HostContext,
  [Parameter(Mandatory = $true)][long]$ReserveBytes,
  [string]$PythonExe = '',
  [string]$RunId = ((Get-Date -Format 'yyyyMMdd_HHmmss') + '__analysis__cross__recorded-release-diagnostics'),
  [string]$SimionExe = 'C:\Program Files\SIMION-2020\simion.exe'
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$workspaceRoot = (Resolve-Path -LiteralPath $WorkspaceRoot).Path
$artifactRootPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ArtifactRootPath)
$projectRoot = (Resolve-Path -LiteralPath $ScienceRoot).Path
$storeRoot = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($StoreRoot)
$hostContextPath = (Resolve-Path -LiteralPath $HostContext).Path
$python = if ($PythonExe) { [IO.Path]::GetFullPath($PythonExe) }
  elseif ($env:SIMULATION_PYTHON_EXE) { [IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE) }
  else { throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required' }
$packageRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
. (Join-Path $packageRoot 'execution/resources/workspace_paths.ps1')
$artifactProjectRoot = Resolve-RunArtifactRoot -ArtifactRoot $artifactRootPath -OwnerKind component -OwnerId single_reflection_oa_tof_mass_analyzer -Python $python
Push-Location -LiteralPath $workspaceRoot
try {
  & $python -I -B -m msplatform.workflows.oa_recorded_release_diagnostics `
    --artifact-project-root $artifactProjectRoot --science-root $projectRoot `
    --store-root $storeRoot --host-context $hostContextPath --run-id $RunId `
    --simion-exe $SimionExe --reserve-bytes $ReserveBytes
  if ($LASTEXITCODE -ne 0) { throw 'Cross-solver diagnostics Store workflow failed.' }
} finally {
  Pop-Location
}
