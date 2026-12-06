[CmdletBinding()]
param(
  [ValidateSet('Core', 'Static')][string]$Level = 'Static',
  [string]$PythonExe = '',
  [string]$LuaExe = '',
  [string[]]$ChangedTestModules = @(),
  [string[]]$SelectedTestModules = @(),
  [switch]$PreflightOnly,
  [switch]$PreflightValidated,
  [switch]$OwnerContractsPrevalidated
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$projectRoot = Join-Path $repoRoot 'src/msplatform/components/multi_reflection_tof'
$testRoot = Join-Path $repoRoot 'tests/components/multi_reflection_tof'
. (Join-Path $repoRoot 'src\msplatform\execution\resources\require_powershell7.ps1')
$lease = $null
$savedPythonPath = $env:PYTHONPATH
$savedNoBytecode = $env:PYTHONDONTWRITEBYTECODE
$savedSimionExe = $env:SIMION_EXE
try {
  if (($PreflightOnly -and $SelectedTestModules.Count) -or
      (($PreflightOnly -or $SelectedTestModules.Count) -and $Level -ne 'Static') -or
      (($PreflightOnly -or $SelectedTestModules.Count) -and $ChangedTestModules.Count) -or
      ($PreflightValidated -and -not $SelectedTestModules.Count)) {
    throw 'Static preflight and selected test modules are mutually exclusive with other modes.'
  }
  $python = if ($PythonExe) {
    (Resolve-Path -LiteralPath $PythonExe -ErrorAction Stop).Path
  } elseif ($env:SIMULATION_PYTHON_EXE) {
    [IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE)
  } else {
    throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required'
  }
  if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw "Python 3.11 runtime missing: $python"
  }
  $env:PYTHONPATH = @((Join-Path $repoRoot 'src'), $repoRoot) -join [IO.Path]::PathSeparator
  $env:PYTHONDONTWRITEBYTECODE = '1'
  Remove-Item Env:SIMION_EXE -ErrorAction SilentlyContinue
  $executionResources = Join-Path $repoRoot 'src/msplatform/execution/resources'
  . (Join-Path $executionResources 'workspace_paths.ps1')
  $hostState = if ($env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH) { $env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH } else { Resolve-PlatformArtifactPath -ArtifactRoot (Join-Path (Split-Path -Parent $repoRoot) 'artifacts') -RelativePath host_resources.sqlite3 -Python $python }
  $hostContext = @{workspace=(Split-Path -Parent $repoRoot);python_executable=$python;host_state_path=$hostState;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}
  . (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
  $lease = Enter-HostExecutionLease -Role GATE

  Push-Location $repoRoot
  try {
    & $python -c "import sys; raise SystemExit(0 if sys.version_info[:2] == (3, 11) else 1)"
    if ($LASTEXITCODE -ne 0) { throw 'MR-TOF requires Python 3.11.' }
    if (-not ($PreflightValidated -or $OwnerContractsPrevalidated)) {
      & $python -m tools.repository.owner_contracts --validate-owners
      if ($LASTEXITCODE -ne 0) { throw 'MR-TOF owner source contracts are invalid.' }
    } elseif ($OwnerContractsPrevalidated) {
      'OWNER_CONTRACTS=PREVALIDATED'
    }

    if ($PreflightOnly) {
      Write-Output 'MRTOF_PYTHON_TESTS=DEFERRED REASON=repository_gate_partition'
    } elseif ($SelectedTestModules.Count) {
      $testModules = @($SelectedTestModules | Sort-Object -Unique)
      if ($testModules.Count -ne $SelectedTestModules.Count -or @($testModules | Where-Object {
        $_ -notmatch '^tests\.(?:components|assembly)\.multi_reflection_tof\.[A-Za-z0-9_.]+$'
      }).Count) { throw 'MR-TOF test partition has duplicate or foreign modules.' }
      & $python -m tools.repository.gate_unittest @testModules
      if ($LASTEXITCODE -ne 0) { throw 'MR-TOF test partition failed.' }
      Write-Output "MRTOF_TEST_PARTITION=PASS PREFLIGHT_PREVALIDATED=$([bool]$PreflightValidated) FULL_PROJECT_GATE=False"
      return
    } elseif ($Level -eq 'Core') {
      $coreTests = @(
        'tests.components.multi_reflection_tof.analysis.test_drift_phase_contract',
        'tests.components.multi_reflection_tof.analysis.test_prism_analytic',
        'tests.components.multi_reflection_tof.analysis.test_native_corridor_plan',
        'tests.components.multi_reflection_tof.analysis.test_native_corridor_freeze'
      )
      $coreTests = @($coreTests + $ChangedTestModules | Sort-Object -Unique)
      Write-Output "PROJECT_TEST_MODULES=$($coreTests -join ',')"
      & $python -m tools.repository.gate_unittest @coreTests
      if ($LASTEXITCODE -ne 0) { throw 'MR-TOF core contract tests failed.' }
    } else {
      $testModules = @(@(
        Get-ChildItem -LiteralPath ($testRoot) -Filter 'test_*.py' -File -Recurse |
          ForEach-Object {
            $_.FullName.Substring($repoRoot.Length + 1, $_.FullName.Length - $repoRoot.Length - 4).Replace('\', '.')
          }
      ) + $ChangedTestModules | Sort-Object -Unique)
      & $python -m tools.repository.gate_unittest @testModules
      if ($LASTEXITCODE -ne 0) { throw 'MR-TOF solver-free Python tests failed.' }
    }
  } finally {
    Pop-Location
  }

  $parseErrors = @()
  $runnerPaths = @(
    Get-Item -LiteralPath $PSCommandPath
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/mr_condition.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/mr_workpoint_iteration.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/mr_workpoint_assessment.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/build_mr_native_family.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/mr_mirror_geometry_action.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/dual_stripe_operating_seed_action.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/mirror_fixed_grid_voltage_correction_action.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/mirror_exact_k_operating_point_action.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/single_center_timestep_convergence_action.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/freeze_bunch_pulse_schedule_action.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/run_native_analyzer_coarse_raw.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/run_native_corridor_qualification.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/run_native_corridor_response_bank.ps1')
    Get-Item -LiteralPath (Join-Path $repoRoot 'src/msplatform/applications/resources/run_corridor_field_provider.ps1')
  )
  $runnerPaths | ForEach-Object {
    $tokens = $null
    $fileErrors = $null
    [Management.Automation.Language.Parser]::ParseFile(
      $_.FullName, [ref]$tokens, [ref]$fileErrors
    ) | Out-Null
    if ($fileErrors) { $parseErrors += $fileErrors }
  }
  if ($parseErrors.Count -gt 0) {
    throw "MR-TOF PowerShell syntax gate failed: $($parseErrors -join '; ')"
  }

  if ($LuaExe -and -not (Test-Path -LiteralPath $LuaExe -PathType Leaf)) {
    throw "Explicit Lua executable is missing: $LuaExe"
  }
  if (-not $LuaExe) {
    foreach ($commandName in @('lua', 'lua5.1')) {
      $candidate = Get-Command -Name $commandName -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
      if ($candidate) { $LuaExe = $candidate.Source; break }
    }
  }
  if (-not $LuaExe -and $env:ProgramFiles) {
    $installedLua = Join-Path $env:ProgramFiles 'SIMION-2020\lua.exe'
    if (Test-Path -LiteralPath $installedLua -PathType Leaf) { $LuaExe = $installedLua }
  }
  if ($LuaExe) {
    Push-Location $repoRoot
    try {
      foreach ($name in @(
        'test_mr_transport_plane_events.lua',
        'test_mr_electrode_voltages.lua',
        'test_mirror_cycle_counter.lua'
      )) {
        & $LuaExe (Join-Path $testRoot "simion\$name") $repoRoot
        if ($LASTEXITCODE -ne 0) { throw "MR-TOF plain-Lua regression failed: $name" }
      }
    } finally {
      Pop-Location
    }
  } else {
    Write-Output 'MRTOF_PLAIN_LUA=SKIP REASON=Lua_runtime_unavailable'
  }

  if ($PreflightOnly) { 'MRTOF_STATIC_PREFLIGHT=PASS PYTHON_TESTS=DEFERRED' }
  else { "PROJECT_GATE=PASS PROJECT=multi_reflection_tof LEVEL=$Level COMMERCIAL_SOLVER_EXECUTED=false" }
} finally {
  $env:PYTHONPATH = $savedPythonPath
  $env:PYTHONDONTWRITEBYTECODE = $savedNoBytecode
  if ($null -eq $savedSimionExe) {
    Remove-Item Env:SIMION_EXE -ErrorAction SilentlyContinue
  } else {
    $env:SIMION_EXE = $savedSimionExe
  }
  if ($null -ne $lease) { Exit-HostExecutionLease -Lease $lease }
}
