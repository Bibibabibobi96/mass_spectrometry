param(
  [ValidateSet('Freshness','Core','Static')][string]$Level = 'Static',
  [ValidateSet('All','quadrupole','hexapole','octupole')][string]$StructuralVariant = 'All',
  [string]$PythonExe = '',
  [switch]$FreshnessPrevalidated,
  [switch]$PowerShellSyntaxPrevalidated,
  [string[]]$ChangedTestModules = @(),
  [string[]]$SelectedTestModules = @(),
  [switch]$PreflightOnly,
  [switch]$PreflightValidated
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '../..')).Path
$projectRoot = (Resolve-Path (Join-Path $repoRoot 'src/msplatform/components/rf_multipole')).Path
$selectedVariants = if ($StructuralVariant -eq 'All') { @('quadrupole','hexapole','octupole') } else { @($StructuralVariant) }
if (($PreflightOnly -and $SelectedTestModules.Count) -or
    (($PreflightOnly -or $SelectedTestModules.Count) -and $Level -ne 'Static') -or
    ($SelectedTestModules.Count -and $ChangedTestModules.Count) -or
    ($PreflightValidated -and -not $SelectedTestModules.Count)) {
  throw 'Static preflight and selected test modules are mutually exclusive with other modes.'
}

$executionResources = Join-Path $repoRoot 'src/msplatform/execution/resources'
. (Join-Path $executionResources 'require_powershell7.ps1')
$python = if ($PythonExe) { [IO.Path]::GetFullPath($PythonExe) } elseif ($env:SIMULATION_PYTHON_EXE) { [IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE) } else { throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required' }
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python 3.11 runtime missing: $python" }
. (Join-Path $executionResources 'workspace_paths.ps1')
$hostState = if ($env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH) { $env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH } else { Resolve-PlatformArtifactPath -ArtifactRoot (Join-Path (Split-Path -Parent $repoRoot) 'artifacts') -RelativePath @('host_resources.sqlite3') -Python $python }
$hostContext = @{workspace=(Split-Path -Parent $repoRoot);python_executable=$python;host_state_path=$hostState;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
$hostExecutionLease = Enter-HostExecutionLease -Role GATE
try {
if ($FreshnessPrevalidated -and $Level -eq 'Freshness') {
  throw 'FreshnessPrevalidated cannot be combined with Level=Freshness.'
}
if ($PowerShellSyntaxPrevalidated -and -not $FreshnessPrevalidated) {
  throw 'PowerShellSyntaxPrevalidated requires FreshnessPrevalidated from the same completed prerequisite.'
}

if (-not ($FreshnessPrevalidated -or $PreflightValidated)) {
  Push-Location $repoRoot
  try {
    foreach ($variant in $selectedVariants) {
      & $python -m msplatform.applications.rf_design_publication --structural-variant $variant --check
      if ($LASTEXITCODE -ne 0) { throw "Variant publication gate failed: $variant" }
    }
    if ('quadrupole' -in $selectedVariants) {
    & $python -m msplatform.applications.rf_design_publication --check
    if ($LASTEXITCODE -ne 0) { throw 'Resolved-contract gate failed.' }
    & $python -m msplatform.applications.rf_design_publication --profile mass_filter --check
    if ($LASTEXITCODE -ne 0) { throw 'Mass-filter resolved contract gate failed.' }
    & $python -m msplatform.adapters.simion.rf_reference_geometry --check
    if ($LASTEXITCODE -ne 0) { throw 'SIMION geometry publication gate failed.' }
    & $python -m msplatform.components.rf_multipole.official_particle_table --check `
      (Join-Path $projectRoot 'variants\quadrupole\config\particles\official_fixed_100.ion') --check-canonical `
      (Join-Path $projectRoot 'variants\quadrupole\config\particles\official_fixed_100_canonical.parquet') --resolved-design `
      (Join-Path $projectRoot 'variants\quadrupole\config\resolved_design_official.json')
    if ($LASTEXITCODE -ne 0) { throw 'Paired-particle identity gate failed.' }
    }
  } finally { Pop-Location }
} else {
  "MULTIPOLE_FRESHNESS=PREVALIDATED STRUCTURAL_VARIANT=$StructuralVariant"
}
if ($Level -ne 'Core') {
  if ($PowerShellSyntaxPrevalidated -or $PreflightValidated) {
    'MULTIPOLE_POWERSHELL_SYNTAX=PREVALIDATED'
  } else {
    $parseErrors = @()
    $powerShellFiles = @(foreach ($resourceDirectory in @(
      'applications/resources', 'adapters/comsol/launcher',
      'adapters/simion/resources', 'execution/resources'
    )) {
      Get-ChildItem -LiteralPath (Join-Path $repoRoot "src/msplatform/$resourceDirectory") -Filter 'rf_*.ps1' -File
    })
    $powerShellFiles += Get-Item -LiteralPath $PSCommandPath
    $powerShellFiles | ForEach-Object {
      $tokens = $null
      $fileErrors = $null
      [System.Management.Automation.Language.Parser]::ParseFile($_.FullName,[ref]$tokens,[ref]$fileErrors) | Out-Null
      if ($fileErrors) { $parseErrors += $fileErrors }
    }
    if ($parseErrors.Count -gt 0) { throw "PowerShell syntax gate failed: $($parseErrors -join '; ')" }

    "MULTIPOLE_POWERSHELL_SYNTAX=PASS FILES=$($powerShellFiles.Count)"
  }
}
if ($Level -eq 'Freshness') {
  "PROJECT_GATE=PASS PROJECT=rf_multipole_ion_optics LEVEL=$Level STRUCTURAL_VARIANT=$StructuralVariant"
  return
}
if ('quadrupole' -in $selectedVariants -and -not $PreflightValidated) {
Push-Location $repoRoot
try {
  & $python -m msplatform rf-mass-filter-theory `
    --baseline (Join-Path $projectRoot 'variants/quadrupole/config/baseline.json') `
    --mode (Join-Path $projectRoot 'config/modes/quadrupole_mass_filter_reference.json')
} finally { Pop-Location }
if ($LASTEXITCODE -ne 0) { throw 'Quadrupole L0 reference gate failed.' }
Push-Location $repoRoot
try {
  & $python -m `
    msplatform.cli `
    rf-mass-filter-l1 `
    --check-contract
} finally { Pop-Location }
if ($LASTEXITCODE -ne 0) { throw 'Quadrupole mass-filter L1 contract gate failed.' }
& $python (Join-Path $repoRoot 'src/msplatform/analysis/entry_aperture_l0.py') --check
if ($LASTEXITCODE -ne 0) { throw 'Entry-aperture L0 reference gate failed.' }
}
if (($PreflightOnly -or $Level -eq 'Core') -and $ChangedTestModules.Count) {
  $testModules = @($ChangedTestModules | Sort-Object -Unique)
  Write-Output "PROJECT_TEST_MODULES=$($testModules -join ',')"
  Push-Location $repoRoot
  try { & $python -m tools.repository.gate_unittest @testModules } finally { Pop-Location }
  if ($LASTEXITCODE -ne 0) { throw 'Changed RF test modules failed.' }
}
if ($PreflightOnly) {
  'MULTIPOLE_STATIC_PREFLIGHT=PASS PYTHON_TESTS=DEFERRED'
  return
}
if ($SelectedTestModules.Count) {
  $testModules = @($SelectedTestModules | Sort-Object -Unique)
  $testRoots = @($selectedVariants | ForEach-Object {
    $folder = if ($_ -eq 'quadrupole') {'analysis'} else {$_}
    "tests.components.rf_multipole_ion_optics.$folder."
  })
  if ($testModules.Count -ne $SelectedTestModules.Count -or @($testModules | Where-Object {
    $module = $_
    $knownVariant = @($testRoots | Where-Object {$module.StartsWith($_, [StringComparison]::Ordinal)}).Count -eq 1
    # The quadrupole owner also consumes newly discovered, unregistered test
    # roots. Registered domain/other-variant owners retain their own suites.
    $unknownRoot = 'quadrupole' -in $selectedVariants -and
      $module -notmatch '^tests\.components\.rf_multipole_ion_optics\.(analysis|domain|hexapole|octupole)\.'
    $module -notmatch '^tests\.components\.rf_multipole_ion_optics\.[A-Za-z0-9_.]+$' -or
      -not ($knownVariant -or $unknownRoot)
  }).Count) { throw 'RF test partition has duplicate or foreign variant modules.' }
  Push-Location $repoRoot
  try { & $python -m tools.repository.gate_unittest @testModules } finally { Pop-Location }
  if ($LASTEXITCODE -ne 0) { throw "Python variant test partition failed: $StructuralVariant" }
  "MULTIPOLE_TEST_PARTITION=PASS PREFLIGHT_PREVALIDATED=$([bool]$PreflightValidated) FULL_PROJECT_GATE=False"
  return
}
# Core is the no-solver, active-design contract gate.  It deliberately stops
# before the repository-wide RF analysis suite and PowerShell tree parse; those
# broader regressions remain part of Static integration verification.
if ($Level -eq 'Core') {
  "PROJECT_GATE=PASS PROJECT=rf_multipole_ion_optics LEVEL=$Level STRUCTURAL_VARIANT=$StructuralVariant"
  return
}

Push-Location $repoRoot
try {
  $testModules = @($ChangedTestModules)
  foreach ($variant in $selectedVariants) {
    $testDirectory = if ($variant -eq 'quadrupole') { 'analysis' } else { $variant }
    $testModules += @(Get-ChildItem -LiteralPath (Join-Path $repoRoot "tests/components/rf_multipole_ion_optics/$testDirectory") -Filter 'test_*.py' -File -Recurse |
      ForEach-Object {
        $_.FullName.Substring($repoRoot.Length + 1, $_.FullName.Length - $repoRoot.Length - 4).Replace('\', '.')
      })
  }
  $testModules = @($testModules | Sort-Object -Unique)
  & $python -m tools.repository.gate_unittest @testModules
  if ($LASTEXITCODE -ne 0) { throw "Python variant tests failed: $StructuralVariant" }
} finally { Pop-Location }


"PROJECT_GATE=PASS PROJECT=rf_multipole_ion_optics LEVEL=$Level STRUCTURAL_VARIANT=$StructuralVariant"
} finally {
  if ($null -ne $hostExecutionLease) {
    Exit-HostExecutionLease -Lease $hostExecutionLease
  }
}
