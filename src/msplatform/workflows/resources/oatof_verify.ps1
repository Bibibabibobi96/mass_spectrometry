[CmdletBinding()]
param(
  [string]$SimionExe = 'C:\Program Files\SIMION-2020\simion.exe',
  [string]$PythonExe = '',
  [string[]]$SelectedTestModules = @(),
  [switch]$PreflightOnly,
  [switch]$PreflightValidated,
  [switch]$ParameterizedGeometrySmoke,
  [switch]$CandidateComsolSync,
  [switch]$CandidateCadReport,
  [switch]$RecordedReleaseVerification,
  [string]$CandidateModelPath,
  [string]$CandidateContractPath,
  [string]$CandidateCadAssemblyPath,
  [string]$CandidateCadReportPath,
  [string]$StoreRoot = '',
  [string]$HostContextPath = '',
  [int64]$SmokeReserveBytes = 0
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..\..')).Path
$packageRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$projectRoot = Join-Path $repoRoot 'src/msplatform/components/single_reflection_oa_tof'
$testRoot = Join-Path $repoRoot 'tests/components/single_reflection_oa_tof_mass_analyzer'
$partitionOptions = @('SelectedTestModules','PreflightOnly','PreflightValidated')
$activitySwitches = @('ParameterizedGeometrySmoke','CandidateComsolSync','CandidateCadReport','RecordedReleaseVerification')
$requestedActivities = @($activitySwitches | Where-Object { $PSBoundParameters.ContainsKey($_) })
if ($requestedActivities.Count -gt 1) { throw 'Select at most one explicitly named OA activity.' }
if (($requestedActivities.Count -and @($partitionOptions | Where-Object { $PSBoundParameters.ContainsKey($_) }).Count) -or
    ($PreflightOnly -and ($PreflightValidated -or $SelectedTestModules.Count)) -or
    ($PreflightValidated -and -not $SelectedTestModules.Count)) {
  throw 'Static Owner preflight and selected test modules require the default Static activity.'
}
$testModules = @($SelectedTestModules | Sort-Object -Unique)
if ($testModules.Count -ne $SelectedTestModules.Count -or @($testModules | Where-Object {
  $_ -notmatch '^tests\.(components\.single_reflection_oa_tof_mass_analyzer|workflows\.single_reflection)\.[A-Za-z0-9_.]+$' -or
  -not (Test-Path -LiteralPath (Join-Path $repoRoot ($_.Replace('.', '/')+'.py')) -PathType Leaf)
}).Count) { throw 'OA-TOF test partition contains duplicate, foreign or missing modules.' }
$savedPythonPath = $env:PYTHONPATH
$hostExecutionLease = $null
$hostRole = if ($RecordedReleaseVerification -or $CandidateComsolSync) {
  'COMSOL'
} elseif ($ParameterizedGeometrySmoke) {
  'SIMION'
} else {
  'GATE'
}
$hostStage = 'prepare'
try {
$env:PYTHONPATH = (@((Join-Path $repoRoot 'src'),$repoRoot,(Join-Path $testRoot ''),(Join-Path $testRoot 'analysis'),(Join-Path $testRoot 'simion'),$savedPythonPath) | Where-Object { $_ }) -join [IO.Path]::PathSeparator
$workspaceRoot = Split-Path -Parent $repoRoot
$artifactRootPath = Join-Path $workspaceRoot 'artifacts'
$python = if ($PythonExe) { [IO.Path]::GetFullPath($PythonExe) } elseif ($env:SIMULATION_PYTHON_EXE) { [IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE) } else { throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required' }
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python 3.11 runtime missing: $python" }
$executionResources = Join-Path $repoRoot 'src/msplatform/execution/resources'
. (Join-Path $executionResources 'workspace_paths.ps1')
$hostState = if ($env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH) { $env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH } else { Resolve-PlatformArtifactPath -ArtifactRoot $artifactRootPath -RelativePath @('host_resources.sqlite3') -Python $python }
$componentArtifactRoot = Resolve-RunArtifactRoot -ArtifactRoot $artifactRootPath -OwnerKind component -OwnerId single_reflection_oa_tof_mass_analyzer -Python $python
$hostContext = @{workspace=$workspaceRoot;python_executable=$python;host_state_path=$hostState;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
$hostExecutionLease = Enter-HostExecutionLease -Role $hostRole -Stage $hostStage
$gateTimer = [Diagnostics.Stopwatch]::StartNew()
if (-not $PreflightValidated) {
. (Join-Path $repoRoot 'src/msplatform/workflows/resources/oatof_lifecycle_preflight.ps1')

& $python -m msplatform.workflows.oa_tof_design.resolve_geometry --check
if ($LASTEXITCODE -ne 0) { throw 'Resolved-geometry gate failed.' }
& $python -m msplatform.workflows.oa_tof_design.sync_geometry_contract --check
if ($LASTEXITCODE -ne 0) { throw 'Generated-input freshness gate failed.' }
& $python -m msplatform.components.orthogonal_accelerator.accelerator_time_focus --self-test
if ($LASTEXITCODE -ne 0) { throw 'Accelerator theory self-test failed.' }
& $python -m unittest `
  tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_oatof_longitudinal_theory.OatofLongitudinalTheoryTest.test_current_baseline_reproduces_uncoupled_reflectron `
  tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_oatof_longitudinal_theory.OatofLongitudinalTheoryTest.test_reflectron_derivatives_match_independent_finite_difference `
  tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_oatof_longitudinal_theory.OatofLongitudinalTheoryTest.test_coupled_time_retains_accelerator_time
if ($LASTEXITCODE -ne 0) { throw 'Independent reflectron and joint longitudinal theory tests failed.' }
& $python -m msplatform.components.orthogonal_accelerator.accelerator_time_focus `
  (Join-Path $projectRoot 'config\candidates\accelerator_grid_aligned_strict_focus.json') | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Accelerator theory contract gate failed.' }
& $python -c "import json,sys;from msplatform.assembly.models.oa_tof.accelerator_reflectron import derive;result,rows=derive(json.load(open(sys.argv[1],encoding='utf-8')));print('COUPLED_LONGITUDINAL_CONTRACT=COMPUTED QUALIFICATION=DIAGNOSTIC_ONLY SAMPLES='+str(len(rows)))" `
  (Join-Path $projectRoot 'config\candidates\oatof_longitudinal_coupled_reference.json') | Out-Null
if ($LASTEXITCODE -ne 0) { throw 'Coupled longitudinal theory contract gate failed.' }
& (Join-Path $repoRoot 'src/msplatform/workflows/resources/verify_geometry_contract.ps1') -SkipRuntime -SimionExe $SimionExe -PythonExe $python
if ($LASTEXITCODE -ne 0) { throw 'Static cross-solver geometry gate failed.' }
}
if ($PreflightOnly) {
  'OA_STATIC_PREFLIGHT=PASS PYTHON_TESTS=DEFERRED'
  return
}
if (-not $testModules.Count) {
  $testModules = @(Get-ChildItem -LiteralPath (Join-Path $testRoot '') -Filter 'test_*.py' -File -Recurse | ForEach-Object {
    $_.FullName.Substring($repoRoot.Length + 1).Replace('\','.') -replace '\.py$',''
  } | Sort-Object -Unique)
}
& $python -m tools.repository.gate_unittest @testModules
if (-not $? -or $LASTEXITCODE -ne 0) { throw 'Python analysis tests failed.' }
if ($SelectedTestModules.Count) {
  "OA_TEST_PARTITION=PASS PREFLIGHT_PREVALIDATED=$([bool]$PreflightValidated) FULL_PROJECT_GATE=False"
  return
}

if ($ParameterizedGeometrySmoke -or $CandidateComsolSync -or $CandidateCadReport) {
  if ($ParameterizedGeometrySmoke) {
    if (-not $StoreRoot -or -not $HostContextPath -or $SmokeReserveBytes -le 0) {
      throw 'Candidate SIMION geometry requires explicit StoreRoot, HostContextPath and positive SmokeReserveBytes.'
    }
    $storeRoot = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($StoreRoot)
    $hostContextPath = (Resolve-Path -LiteralPath $HostContextPath).Path
    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    $runId = "${stamp}__gate__simion__native-ideal-grid__smoke"
    # Standalone orchestration yields to the child lifecycle; inherited grants stay owned by the parent.
    if ($null -ne $hostExecutionLease -and -not $hostExecutionLease.inherited) {
      Exit-HostExecutionLease -Lease $hostExecutionLease
      $hostExecutionLease = $null
    }
    & $python -I -B -m msplatform.workflows.parameterized_geometry_smoke `
      --artifact-project-root $componentArtifactRoot --science-root $projectRoot --store-root $storeRoot `
      --host-context $hostContextPath --run-id $runId --simion-exe $SimionExe --reserve-bytes $SmokeReserveBytes
    if ($LASTEXITCODE -ne 0) { throw 'Candidate SIMION geometry build failed.' }
    if ($null -eq $hostExecutionLease) {
      $hostExecutionLease = Enter-HostExecutionLease -Role $hostRole -Stage prepare
    }
  }
  elseif ($CandidateComsolSync) {
    if (-not $CandidateModelPath) { throw 'COMSOL Candidate requires -CandidateModelPath.' }
    $candidateModel = [IO.Path]::GetFullPath($CandidateModelPath)
    if (-not (Test-Path -LiteralPath $candidateModel -PathType Leaf) -or
        [IO.Path]::GetExtension($candidateModel) -ne '.mph') {
      throw "COMSOL candidate MPH is invalid: $candidateModel"
    }
    $stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
    $runId = "${stamp}__gate__comsol__candidate-sync"
    $runDir = Join-Path $componentArtifactRoot "runs\$runId"
    $logDir = Join-Path $runDir 'logs'
    New-Item -ItemType Directory -Path $logDir -Force | Out-Null
    $report = Join-Path $logDir 'comsol_sync_report.txt'
    $oldModelPath = $env:OATOF_COMSOL_MODEL_PATH
    $oldContractPath = $env:OATOF_CONTRACT_PATH
    try {
      $env:OATOF_COMSOL_MODEL_PATH = $candidateModel
      if ($CandidateContractPath) {
        $candidateContract = [IO.Path]::GetFullPath($CandidateContractPath)
        if (-not (Test-Path -LiteralPath $candidateContract -PathType Leaf)) {
          throw "COMSOL candidate contract is invalid: $candidateContract"
        }
        $env:OATOF_CONTRACT_PATH = $candidateContract
      }
      else {
        Remove-Item Env:OATOF_CONTRACT_PATH -ErrorAction SilentlyContinue
      }
      # Standalone orchestration yields to the child lifecycle; inherited grants stay owned by the parent.
      if ($null -ne $hostExecutionLease -and -not $hostExecutionLease.inherited) {
        Exit-HostExecutionLease -Lease $hostExecutionLease
        $hostExecutionLease = $null
      }
      . (Join-Path (Split-Path -Parent ((Join-Path $repoRoot 'src\msplatform\adapters\comsol\launcher\run_comsol_r2025b.ps1'))) 'resolve_comsol_64.ps1')
      $comsolLauncherParameters=Get-ComsolLauncherParameters -HostContext $script:HostResourceExecutionContext -WorkingDirectory $script:HostResourceExecutionContext.workspace
      & (Join-Path $repoRoot 'src\msplatform\adapters\comsol\launcher\run_comsol_r2025b.ps1') @comsolLauncherParameters `
        -TaskScript (Join-Path $repoRoot 'src/msplatform/adapters/comsol/matlab/verify_oatof_comsol_sync.m') `
        -ReportPath $report
      if ($LASTEXITCODE -ne 0) { throw 'Candidate COMSOL MPH gate failed.' }
      if ($null -eq $hostExecutionLease) {
        $hostExecutionLease = Enter-HostExecutionLease -Role $hostRole -Stage prepare
      }
    }
    finally {
      if ($null -eq $oldModelPath) { Remove-Item Env:OATOF_COMSOL_MODEL_PATH -ErrorAction SilentlyContinue }
      else { $env:OATOF_COMSOL_MODEL_PATH = $oldModelPath }
      if ($null -eq $oldContractPath) { Remove-Item Env:OATOF_CONTRACT_PATH -ErrorAction SilentlyContinue }
      else { $env:OATOF_CONTRACT_PATH = $oldContractPath }
    }
    $runConfig = Join-Path $runDir 'run_config.json'
    [ordered]@{schema_version=1;run_id=$runId;project='single_reflection_oa_tof_mass_analyzer';mode='comsol_candidate_sync_gate';project_root=$projectRoot;inputs=[ordered]@{candidate_model=$candidateModel}} |
      ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $runConfig -Encoding UTF8
    $summary = Join-Path $runDir 'summary.json'
    [ordered]@{schema_version=1;role='oa_tof_comsol_candidate_gate_summary';status='success'} |
      ConvertTo-Json | Set-Content -LiteralPath $summary -Encoding UTF8
    & $python -c 'from msplatform.execution.manifest_publication import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)' --run-config $runConfig --status success --software 'COMSOL 6.4 via MATLAB R2025b' --output $report --output $summary
    if ($LASTEXITCODE -ne 0) { throw 'COMSOL candidate gate manifest failed.' }
  }
  else {
    if (-not $CandidateCadAssemblyPath -or -not $CandidateCadReportPath) {
      throw 'CAD Candidate requires -CandidateCadAssemblyPath and -CandidateCadReportPath.'
    }
    $assembly = [IO.Path]::GetFullPath($CandidateCadAssemblyPath)
    $reportPath = [IO.Path]::GetFullPath($CandidateCadReportPath)
    if (-not (Test-Path -LiteralPath $assembly -PathType Leaf)) { throw "CAD candidate assembly is missing: $assembly" }
    if (-not (Test-Path -LiteralPath $reportPath -PathType Leaf)) { throw "CAD candidate report is missing: $reportPath" }
    $cad = Get-Content -LiteralPath $reportPath -Raw -Encoding UTF8 | ConvertFrom-Json
    if ($cad.solidWorks.solidWorksRevision -notmatch '^30\.') { throw 'CAD candidate was not built by SolidWorks 2022.' }
    if ($cad.solidWorks.partCount -ne $cad.solidWorks.assembly.componentCount) { throw 'CAD candidate part/component counts differ.' }
    if ($cad.solidWorks.assembly.saveErrors -ne 0 -or $cad.solidWorks.assembly.saveWarnings -ne 0) {
      throw 'CAD candidate assembly report contains save errors or warnings.'
    }
    if (($cad.solidWorks.parts | Measure-Object -Property saveErrors -Maximum).Maximum -ne 0 -or
        ($cad.solidWorks.parts | Measure-Object -Property saveWarnings -Maximum).Maximum -ne 0) {
      throw 'CAD candidate part report contains save errors or warnings.'
    }
    "CAD_CANDIDATE_STATUS=PASS COMPONENTS=$($cad.solidWorks.assembly.componentCount)"
  }
}
elseif ($RecordedReleaseVerification) {
  Assert-OaTofFormalAssetsReadable -ProjectRoot $projectRoot
  & $python -m msplatform.execution.verify_artifact_layout `
    (Join-Path $workspaceRoot 'artifacts\components') --formal-only --repository-root $repoRoot
  if ($LASTEXITCODE -ne 0) { throw 'Recorded release asset-manifest structure verification failed.' }
  & (Join-Path $repoRoot 'tools\repository\verify_toolchain.ps1')
  if ($LASTEXITCODE -ne 0) { throw 'Toolchain gate failed.' }

  $recordedReleaseModel = Join-Path $componentArtifactRoot 'formal\comsol\single_reflection_oa_tof_mass_analyzer__model.mph'
  $recordedReleaseStamp = Get-Date -Format 'yyyyMMdd_HHmmss'
  $recordedReleaseRunId = "${recordedReleaseStamp}__gate__comsol__recorded-release-sync"
  $recordedReleaseRunDir = Join-Path $componentArtifactRoot "runs\$recordedReleaseRunId"
  $recordedReleaseLogDir = Join-Path $recordedReleaseRunDir 'logs'
  New-Item -ItemType Directory -Path $recordedReleaseLogDir -Force | Out-Null
  $comsolReport = Join-Path $recordedReleaseLogDir 'comsol_sync_report.txt'
  $oldModelPath = $env:OATOF_COMSOL_MODEL_PATH
  $oldContractPath = $env:OATOF_CONTRACT_PATH
  try {
    $env:OATOF_COMSOL_MODEL_PATH = $recordedReleaseModel
    Remove-Item Env:OATOF_CONTRACT_PATH -ErrorAction SilentlyContinue
    # Standalone orchestration yields to the child lifecycle; inherited grants stay owned by the parent.
    if ($null -ne $hostExecutionLease -and -not $hostExecutionLease.inherited) {
      Exit-HostExecutionLease -Lease $hostExecutionLease
      $hostExecutionLease = $null
    }
    . (Join-Path (Split-Path -Parent ((Join-Path $repoRoot 'src\msplatform\adapters\comsol\launcher\run_comsol_r2025b.ps1'))) 'resolve_comsol_64.ps1')
    $comsolLauncherParameters=Get-ComsolLauncherParameters -HostContext $script:HostResourceExecutionContext -WorkingDirectory $script:HostResourceExecutionContext.workspace
    & (Join-Path $repoRoot 'src\msplatform\adapters\comsol\launcher\run_comsol_r2025b.ps1') @comsolLauncherParameters `
      -TaskScript (Join-Path $repoRoot 'src/msplatform/adapters/comsol/matlab/verify_oatof_comsol_sync.m') `
      -ReportPath $comsolReport
    if ($LASTEXITCODE -ne 0) { throw 'Recorded release COMSOL GUI-equivalent MPH verification failed.' }
    if ($null -eq $hostExecutionLease) {
      $hostExecutionLease = Enter-HostExecutionLease -Role $hostRole -Stage prepare
    }
  }
  finally {
    if ($null -eq $oldModelPath) { Remove-Item Env:OATOF_COMSOL_MODEL_PATH -ErrorAction SilentlyContinue }
    else { $env:OATOF_COMSOL_MODEL_PATH = $oldModelPath }
    if ($null -eq $oldContractPath) { Remove-Item Env:OATOF_CONTRACT_PATH -ErrorAction SilentlyContinue }
    else { $env:OATOF_CONTRACT_PATH = $oldContractPath }
  }
  $recordedReleaseRunConfig = Join-Path $recordedReleaseRunDir 'run_config.json'
  [ordered]@{schema_version=1;run_id=$recordedReleaseRunId;project='single_reflection_oa_tof_mass_analyzer';mode='comsol_recorded_release_sync';project_root=$projectRoot;inputs=[ordered]@{recorded_release_model=$recordedReleaseModel}} |
    ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $recordedReleaseRunConfig -Encoding UTF8
  $recordedReleaseSummary = Join-Path $recordedReleaseRunDir 'summary.json'
  [ordered]@{schema_version=1;role='oa_tof_comsol_recorded_release_sync_summary';status='success'} |
    ConvertTo-Json | Set-Content -LiteralPath $recordedReleaseSummary -Encoding UTF8
  & $python -c 'from msplatform.execution.manifest_publication import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)' --run-config $recordedReleaseRunConfig --status success --software 'COMSOL 6.4 via MATLAB R2025b' --output $comsolReport --output $recordedReleaseSummary
  if ($LASTEXITCODE -ne 0) { throw 'Recorded release COMSOL manifest publication failed.' }

  & (Join-Path $repoRoot 'src/msplatform/workflows/resources/verify_geometry_contract.ps1') -SimionExe $SimionExe
  if ($LASTEXITCODE -ne 0) { throw 'Recorded release runtime/CAD/COMSOL verification failed.' }

  & (Join-Path $packageRoot 'workflows/resources/verify_reference_analysis.ps1') `
    -WorkspaceRoot $workspaceRoot -ArtifactRootPath $artifactRootPath -ScienceRoot $projectRoot -PythonExe $python
  if ($LASTEXITCODE -ne 0) { throw 'Recorded release Python analysis consistency check failed.' }
}

$gateTimer.Stop()
$activity = if ($requestedActivities.Count) { $requestedActivities[0] } else { 'StaticOwner' }
"PROJECT_ACTIVITY=PASS PROJECT=single_reflection_oa_tof_mass_analyzer ACTIVITY=$activity ELAPSED_SECONDS=$([Math]::Round($gateTimer.Elapsed.TotalSeconds, 3))"
} finally {
  $env:PYTHONPATH = $savedPythonPath
  if ($null -ne $hostExecutionLease) {
    Exit-HostExecutionLease -Lease $hostExecutionLease
  }
}
