[CmdletBinding()]
param(
  [Parameter(Mandatory)][ValidateSet('apertured_tube_electron_impact_ion_source', 'transverse_helical_filament_wehnelt_electron_gun', IgnoreCase = $false)][string]$Component,
  [string]$PythonExe = '',
  [switch]$RuffHandledByParent
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$componentRoot = "src/msplatform/components/$Component"
$testRoot = "tests/components/$Component"
$label, $model = if ($Component -ceq 'apertured_tube_electron_impact_ion_source') {
  'EI-source', 'ei_model.py'
} else {
  'Wehnelt', 'wehnelt_model.py'
}
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$executionResources = Join-Path $repoRoot 'src/msplatform/execution/resources'
. (Join-Path $executionResources 'require_powershell7.ps1')
if (-not $PythonExe) {
  $PythonExe = if ($env:SIMULATION_PYTHON_EXE) { $env:SIMULATION_PYTHON_EXE } else { throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required' }
}
$PythonExe = (Resolve-Path -LiteralPath $PythonExe -ErrorAction Stop).Path
. (Join-Path $executionResources 'workspace_paths.ps1')
$hostState = if ($env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH) { $env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH } else { Resolve-PlatformArtifactPath -ArtifactRoot (Join-Path (Split-Path -Parent $repoRoot) 'artifacts') -RelativePath host_resources.sqlite3 -Python $PythonExe }
$hostContext = @{workspace=(Split-Path -Parent $repoRoot);python_executable=$PythonExe;host_state_path=$hostState;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
$hostExecutionLease = Enter-HostExecutionLease -Role GATE
try {
  Push-Location $repoRoot
  try {
    & $PythonExe -m "msplatform.components.$Component.resolve_contract" `
      --baseline "$componentRoot/config/baseline.json" `
      --modes "$componentRoot/config/numerical_modes.json" `
      --mode build_only_smoke `
      --evidence-particle-count 1 `
      --check "$componentRoot/config/resolved_model.json"
    if ($LASTEXITCODE -ne 0) {
      throw "$label resolved contract is invalid or stale."
    }

    $legacyProjectRoot = Join-Path $repoRoot "projects/$Component"
    if (Test-Path -LiteralPath $legacyProjectRoot) {
      throw "Retired $label project tree remains active: $legacyProjectRoot"
    }

    & $PythonExe -m tools.repository.gate_unittest discover `
      -s $testRoot -p 'test_*.py'
    if ($LASTEXITCODE -ne 0) {
      throw "$label static tests failed."
    }

    if ($RuffHandledByParent) {
      "RUFF=HANDLED_BY_PARENT PROJECT=$Component"
    } else {
      & $PythonExe -m ruff check `
        $componentRoot `
        "src/msplatform/adapters/comsol/$model" `
        $testRoot
      if ($LASTEXITCODE -ne 0) {
        throw "$label Ruff checks failed."
      }
    }

  } finally {
    Pop-Location
  }

  Write-Output "PROJECT_GATE=PASS PROJECT=$Component LEVEL=Static"
} finally {
  if ($null -ne $hostExecutionLease) {
    Exit-HostExecutionLease -Lease $hostExecutionLease
  }
}
