[CmdletBinding()]
param(
  [string]$PythonExe = '',
  [string[]]$SelectedTestModules = @(),
  [switch]$PreflightOnly,
  [switch]$PreflightValidated
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$projectRoot = Join-Path $repoRoot 'src/msplatform/components/single_reflection_oa_tof'
$testRoot = Join-Path $repoRoot 'tests/components/single_reflection_oa_tof_mass_analyzer'
if (($PreflightOnly -and ($PreflightValidated -or $SelectedTestModules.Count)) -or
    ($PreflightValidated -and -not $SelectedTestModules.Count)) {
  throw 'OA software preflight and selected test modules require distinct options.'
}
$testModules = @($SelectedTestModules | Sort-Object -Unique)
if ($testModules.Count -ne $SelectedTestModules.Count -or @($testModules | Where-Object {
  $_ -notmatch '^tests\.(components\.single_reflection_oa_tof_mass_analyzer|assembly\.single_reflection)\.[A-Za-z0-9_.]+$' -or
  -not (Test-Path -LiteralPath (Join-Path $repoRoot ($_.Replace('.', '/')+'.py')) -PathType Leaf)
}).Count) { throw 'OA-TOF test partition contains duplicate, foreign or missing modules.' }
$savedPythonPath = $env:PYTHONPATH
$hostExecutionLease = $null
$hostRole = 'GATE'
$hostStage = 'prepare'
Push-Location -LiteralPath $repoRoot
try {
$env:PYTHONPATH = (@((Join-Path $repoRoot 'src'),$repoRoot,(Join-Path $testRoot ''),(Join-Path $testRoot 'analysis'),(Join-Path $testRoot 'simion')) | Where-Object { $_ }) -join [IO.Path]::PathSeparator
$workspaceRoot = Split-Path -Parent $repoRoot
$artifactRootPath = Join-Path $workspaceRoot 'artifacts'
$python = if ($PythonExe) { [IO.Path]::GetFullPath($PythonExe) } elseif ($env:SIMULATION_PYTHON_EXE) { [IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE) } else { throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required' }
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python 3.11 runtime missing: $python" }
$executionResources = Join-Path $repoRoot 'src/msplatform/execution/resources'
. (Join-Path $executionResources 'workspace_paths.ps1')
$hostState = if ($env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH) { $env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH } else { Resolve-PlatformArtifactPath -ArtifactRoot $artifactRootPath -RelativePath @('host_resources.sqlite3') -Python $python }
$hostContext = @{workspace=$workspaceRoot;python_executable=$python;host_state_path=$hostState;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
$hostExecutionLease = Enter-HostExecutionLease -Role $hostRole -Stage $hostStage
$gateTimer = [Diagnostics.Stopwatch]::StartNew()
if (-not $PreflightOnly -and -not $testModules.Count) {
  $testModules = @(Get-ChildItem -LiteralPath (Join-Path $testRoot '') -Filter 'test_*.py' -File -Recurse | ForEach-Object {
    $_.FullName.Substring($repoRoot.Length + 1).Replace('\','.') -replace '\.py$',''
  } | Sort-Object -Unique)
}
if (-not $PreflightValidated) {
& $python -m msplatform.applications.oa_design --check
if ($LASTEXITCODE -ne 0) { throw 'Resolved-geometry gate failed.' }
& $python -m msplatform.components.orthogonal_accelerator.accelerator_time_focus --self-test
if ($LASTEXITCODE -ne 0) { throw 'Accelerator theory self-test failed.' }
if ('tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_oatof_longitudinal_theory' -notin $testModules) {
  & $python -m unittest `
    tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_oatof_longitudinal_theory.OatofLongitudinalTheoryTest.test_current_baseline_reproduces_uncoupled_reflectron `
    tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_oatof_longitudinal_theory.OatofLongitudinalTheoryTest.test_reflectron_derivatives_match_independent_finite_difference `
    tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_oatof_longitudinal_theory.OatofLongitudinalTheoryTest.test_coupled_time_retains_accelerator_time
  if ($LASTEXITCODE -ne 0) { throw 'Independent reflectron and joint longitudinal theory tests failed.' }
}
& $python -m msplatform.components.orthogonal_accelerator.accelerator_time_focus `
  (Join-Path $projectRoot 'config\validation\accelerator_grid_aligned_strict_focus.json') | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Accelerator theory contract gate failed.' }
& $python -c "import json,sys;from msplatform.assembly.models.oa_tof.accelerator_reflectron import derive;result,rows=derive(json.load(open(sys.argv[1],encoding='utf-8')));print('COUPLED_LONGITUDINAL_CONTRACT=COMPUTED QUALIFICATION=DIAGNOSTIC_ONLY SAMPLES='+str(len(rows)))" `
  (Join-Path $projectRoot 'config\validation\oatof_longitudinal_coupled_reference.json') | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Coupled longitudinal theory contract gate failed.' }
& (Join-Path $repoRoot 'tools/repository/verify_oa_geometry.ps1') -PythonExe $python
if ($LASTEXITCODE -ne 0) { throw 'Static cross-solver geometry gate failed.' }
}
if ($PreflightOnly) {
  'OA_STATIC_PREFLIGHT=PASS PYTHON_TESTS=DEFERRED'
  return
}
& $python -m tools.repository.gate_unittest @testModules
if (-not $? -or $LASTEXITCODE -ne 0) { throw 'Python analysis tests failed.' }
if ($SelectedTestModules.Count) {
  "OA_TEST_PARTITION=PASS PREFLIGHT_PREVALIDATED=$([bool]$PreflightValidated) FULL_PROJECT_GATE=False"
  return
}

$gateTimer.Stop()
"PROJECT_ACTIVITY=PASS PROJECT=single_reflection_oa_tof_mass_analyzer ACTIVITY=StaticOwner ELAPSED_SECONDS=$([Math]::Round($gateTimer.Elapsed.TotalSeconds, 3))"
} finally {
  Pop-Location
  $env:PYTHONPATH = $savedPythonPath
  if ($null -ne $hostExecutionLease) {
    Exit-HostExecutionLease -Lease $hostExecutionLease
  }
}
