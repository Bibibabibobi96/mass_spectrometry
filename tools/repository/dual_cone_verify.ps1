[CmdletBinding()]
param(
  [string]$PythonExe = '',
  [switch]$RuffHandledByParent
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$componentRoot = 'src/msplatform/components/dual_cone_tandem_quadrupole'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$powerShellPreflight = Join-Path $repoRoot 'src\msplatform\execution\resources\require_powershell7.ps1'
if (-not (Test-Path -LiteralPath $powerShellPreflight -PathType Leaf)) {
  throw "Missing PowerShell 7 preflight: $powerShellPreflight"
}
. $powerShellPreflight
$executionResources = Join-Path $repoRoot 'src/msplatform/execution/resources'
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
    & $PythonExe -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 11) else 1)"
    if ($LASTEXITCODE -ne 0) {
      throw 'Dual-cone interface requires Python 3.11.'
    }

    & $PythonExe -m msplatform.components.dual_cone_tandem_quadrupole.geometry `
      --baseline (Join-Path $repoRoot "$componentRoot\config\baseline.json") `
      --check (Join-Path $repoRoot "$componentRoot\config\resolved_geometry.json")
    if ($LASTEXITCODE -ne 0) {
      throw 'Dual-cone resolved geometry is invalid or stale.'
    }

    $requiredComponentFiles = @(
      'config\gas_flow_science.json',
      'config\comsol_solver_numerics.json',
      'config\gas_field_interface.json',
      'config\uniform_rear_gas_field.json',
      'config\ion_transport_science.json',
      'config\simion_solver_numerics.json'
    )
    $requiredCoreFiles = @(
      'src/msplatform/applications/dual_cone_trajectory_projection.py',
      'src/msplatform/adapters/comsol/matlab/build_and_solve_axisymmetric_gas_flow.m',
      'src/msplatform/adapters/comsol/matlab/run_axisymmetric_gas_flow.m',
      'src/msplatform/adapters/simion/dual_cone_input_files.py',
      'src/msplatform/inputs/sds_preparation.py',
      'src/msplatform/applications/sds_preparation.py',
      'src/msplatform/adapters/simion/resources/dual_cone_gas_assisted_transport.lua',
      'src/msplatform/adapters/comsol/gas_flow.py',
      'src/msplatform/adapters/comsol/native_execution.py',
      'src/msplatform/results/gas_field.py',
      'src\msplatform\components\dual_cone_tandem_quadrupole\geometry.py',
      'src\msplatform\contracts\gas_field.py',
      'src\msplatform\components\dual_cone_tandem_quadrupole\gas_field_validation.py',
      'src\msplatform\components\dual_cone_tandem_quadrupole\gas_field.py',
      'src\msplatform\adapters\simion\gas_runtime.py',
      'src\msplatform\adapters\simion\resources\collision_sds_binding.lua',
      'src\msplatform\adapters\simion\dual_cone_geometry.py'
    )
    foreach ($relativePath in $requiredCoreFiles) {
      $requiredPath = Join-Path $repoRoot $relativePath
      if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
        throw "Dual-cone core authority file is missing: $relativePath"
      }
    }
    foreach ($relativePath in $requiredComponentFiles) {
      $requiredPath = Join-Path $repoRoot "$componentRoot/$relativePath"
      if (-not (Test-Path -LiteralPath $requiredPath -PathType Leaf)) {
        throw "Dual-cone authority file is missing: $relativePath"
      }
    }

    $legacyProjectRoot = Join-Path $repoRoot 'projects/dual_cone_tandem_quadrupole'
    if (Test-Path -LiteralPath $legacyProjectRoot) {
      throw "Retired dual-cone project tree remains active: $legacyProjectRoot"
    }

    & $PythonExe -m tools.repository.gate_unittest discover `
      -s tests/components/dual_cone_tandem_quadrupole -p 'test_*.py'
    if ($LASTEXITCODE -ne 0) {
      throw 'Dual-cone interface static tests failed.'
    }

    if ($RuffHandledByParent) {
      'RUFF=HANDLED_BY_PARENT PROJECT=dual_cone_tandem_quadrupole'
    } else {
      & $PythonExe -m ruff check `
        $componentRoot `
        src/msplatform/adapters/simion/dual_cone_geometry.py `
        src/msplatform/adapters/simion/dual_cone_input_files.py `
        src/msplatform/inputs/sds_preparation.py `
        src/msplatform/applications/sds_preparation.py `
        src/msplatform/adapters/simion/dual_cone_transport_operations.py `
        src/msplatform/adapters/simion/dual_cone_model_projection.py `
        src/msplatform/adapters/simion/dual_cone_stage_operations.py `
        src/msplatform/adapters/comsol/gas_flow.py `
        src/msplatform/inputs/sds_collision_source.py `
        src/msplatform/applications/sds_collision_source.py `
        src/msplatform/applications/dual_cone_native.py `
        src/msplatform/results/dual_cone_stage_source.py `
        tests/components/dual_cone_tandem_quadrupole
      if ($LASTEXITCODE -ne 0) {
        throw 'Dual-cone interface Ruff checks failed.'
      }
    }

  } finally {
    Pop-Location
  }

  Write-Output 'PROJECT_GATE=PASS PROJECT=dual_cone_tandem_quadrupole LEVEL=Static'
} finally {
  if ($null -ne $hostExecutionLease) {
    Exit-HostExecutionLease -Lease $hostExecutionLease
  }
}
