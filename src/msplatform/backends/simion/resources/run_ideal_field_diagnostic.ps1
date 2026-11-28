[CmdletBinding(DefaultParameterSetName='Run')]
param(
  [Parameter(Mandatory = $true)][string]$WorkspaceRoot,
  [Parameter(Mandatory = $true)][string]$ArtifactRootPath,
  [Parameter(Mandatory = $true,ParameterSetName='Run')][string]$ScienceRoot,
  [Parameter(Mandatory = $true)][string]$StoreRoot,
  [Parameter(Mandatory = $true)][string]$HostContext,
  [Parameter(Mandatory = $true)][long]$ReserveBytes,
  [int]$N = 100,
  [int]$Seed = 20260713,
  [int]$TrajectoryQuality = 8,
  [string]$SimionExe = 'C:\Program Files\SIMION-2020\simion.exe',
  [string]$OutputDir = '',
  [string]$RunId = '',
  [Parameter(ParameterSetName='Analyze')][string]$SourceRunPath = '',
  [Parameter(Mandatory = $true,ParameterSetName='Analyze')][switch]$AnalyzeOnly
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$workspaceRoot = (Resolve-Path -LiteralPath $WorkspaceRoot).Path
$artifactRootPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ArtifactRootPath)
$storeRoot = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($StoreRoot)
$hostContextPath = (Resolve-Path -LiteralPath $HostContext).Path
$python = if ($env:SIMULATION_PYTHON_EXE) { (Resolve-Path -LiteralPath $env:SIMULATION_PYTHON_EXE).Path }
  else { throw 'Explicit SIMULATION_PYTHON_EXE is required' }
$packageRoot = Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $PSScriptRoot))
. (Join-Path $packageRoot 'execution/resources/workspace_paths.ps1')
if ($OutputDir) { throw 'OutputDir is retired; ArtifactStore owns the diagnostic publication path.' }
Push-Location -LiteralPath $workspaceRoot
try {
  if ($AnalyzeOnly) {
    $source = (Resolve-Path -LiteralPath $SourceRunPath).Path
    if ($PSBoundParameters.ContainsKey('N') -or $PSBoundParameters.ContainsKey('Seed')) {
      $sourceConfig = Get-Content -LiteralPath (Join-Path $source 'run_config.json') -Raw -Encoding UTF8 | ConvertFrom-Json
      if (($PSBoundParameters.ContainsKey('N') -and $N -ne $sourceConfig.particles) -or
          ($PSBoundParameters.ContainsKey('Seed') -and $Seed -ne $sourceConfig.seed)) {
        throw 'AnalyzeOnly must retain the source run particle count and seed.'
      }
    }
    & $python -I -B -m msplatform.workflows.historical_field_diagnostic --matrix `
      --source-manifest (Join-Path $source 'run_manifest.json') --store-root $storeRoot --budget-bytes $ReserveBytes
  } else {
    if (-not $RunId) { $RunId = (Get-Date -Format 'yyyyMMdd_HHmmss') + "__test__simion__ideal-field-matrix__n${N}" }
    $componentRoot = (Resolve-Path -LiteralPath $ScienceRoot).Path
    $artifactProjectRoot = Resolve-RunArtifactRoot -ArtifactRoot $artifactRootPath -OwnerKind component -OwnerId single_reflection_oa_tof_mass_analyzer -Python $python
    & $python -I -B -m msplatform.workflows.ideal_field_diagnostic `
      --artifact-project-root $artifactProjectRoot --science-root $componentRoot --store-root $storeRoot `
      --host-context $hostContextPath --run-id $RunId --particle-count $N --seed $Seed `
      --trajectory-quality $TrajectoryQuality --simion-exe $SimionExe --reserve-bytes $ReserveBytes
  }
  if ($LASTEXITCODE -ne 0) { throw 'Ideal-field diagnostic Store workflow failed.' }
} finally {
  Pop-Location
}
