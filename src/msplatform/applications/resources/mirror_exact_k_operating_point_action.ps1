[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$PackagePath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$projectId = 'multi_reflection_tof'
$package = Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
$actionInputs = $package['parameters']
$workspaceRoot = $package['workspace_root']
$repoRoot = $workspaceRoot
$artifactRoot = $package['artifact_root']
$python = $package['python_exe']
$RunId = $package['run_id']
$ContractPath = [string]$actionInputs['ContractPath']
$MirrorRunManifest = [string]$actionInputs['MirrorRunManifest']
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python 3.11 environment is missing: $python" }
$packageRootText = & $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if ($LASTEXITCODE -ne 0) { throw 'Installed msplatform package is unavailable.' }
$packageRoot = (Resolve-Path -LiteralPath $packageRootText).Path
$contract = if ($ContractPath) {
  (Resolve-Path -LiteralPath $ContractPath).Path
} else {
  Join-Path $packageRoot 'components\multi_reflection_tof\config\mr_physical_model_v2.json'
}
$parentManifest = (Resolve-Path -LiteralPath $MirrorRunManifest).Path

$executionResources = Join-Path $packageRoot 'execution/resources'
$hostState = if ($env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH) { $env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH } else { Resolve-PlatformArtifactPath -ArtifactRoot (Join-Path $workspaceRoot 'artifacts') -RelativePath host_resources.sqlite3 -Python $python }
$hostContext = @{workspace=$workspaceRoot;python_executable=$python;host_state_path=$hostState;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
. (Join-Path $executionResources 'run_artifact_support.ps1')
$inputDir = $package['input_dir']
$resultDir = $package['result_dir']
$logDir = $package['log_dir']
$runConfig = $package['run_config']
$summary = $package['summary']
$failureStage = 'preflight'

function Invoke-ProjectPython {
  param([Parameter(Mandatory)][string[]]$Arguments, [Parameter(Mandatory)][string]$LogPath)
  Push-Location -LiteralPath $workspaceRoot
  $savedOpenBlasThreads = $env:OPENBLAS_NUM_THREADS
  $savedOmpThreads = $env:OMP_NUM_THREADS
  $savedMklThreads = $env:MKL_NUM_THREADS
  $savedNumExprThreads = $env:NUMEXPR_NUM_THREADS
  try {
    # The outer energy-node pool owns CPU parallelism.  Keep numerical kernels
    # single-threaded so each worker does not create a nested BLAS/OpenMP pool.
    $env:OPENBLAS_NUM_THREADS = '1'
    $env:OMP_NUM_THREADS = '1'
    $env:MKL_NUM_THREADS = '1'
    $env:NUMEXPR_NUM_THREADS = '1'
    & $python -I -B @Arguments 2>&1 | Tee-Object -FilePath $LogPath
    if ($LASTEXITCODE -ne 0) { throw "MR-TOF Python stage failed: $($Arguments -join ' ')" }
  } finally {
    $env:OPENBLAS_NUM_THREADS = $savedOpenBlasThreads
    $env:OMP_NUM_THREADS = $savedOmpThreads
    $env:MKL_NUM_THREADS = $savedMklThreads
    $env:NUMEXPR_NUM_THREADS = $savedNumExprThreads
    Pop-Location
  }
}

try {
  $failureStage = 'freeze_inputs'
  $frozenContract = Copy-VerifiedRunInput -Source $contract `
    -Destination (Join-Path $inputDir 'mr_physical_model_v2.json')
  $frozenParentManifest = Copy-VerifiedRunInput -Source $parentManifest `
    -Destination (Join-Path $inputDir 'parent_mirror_run_manifest.json')
  $sourcePaths = @(
    'src\msplatform\execution\manifest_verification.py',
    # Current record-validation provenance; execution still uses the selected current package.
    'src\msplatform\__init__.py',
    'src\msplatform\io\__init__.py',
    'src\msplatform\execution\__init__.py',
    'src\msplatform\io\file_identity.py',
    'src\msplatform\io\manifest_records.py',
    'src\msplatform\execution\retention.py',
    'src\msplatform\execution\context.py',
    'src\msplatform\execution\recovery.py',
    'src\msplatform\contracts\__init__.py',
    'src\msplatform\contracts\machine_contracts.py',
    'src\msplatform\execution\artifact_retention.py',
    'src\msplatform\execution\manifest_publication.py',
    'src\msplatform\execution\recorded_file_removal.py',
    'src\msplatform\execution\file_lock.py',
    'src\msplatform\execution\terminal_publication.py',
    'src\msplatform\execution\artifact_naming.py',
    'src\msplatform\execution\resources\__init__.py',
    'src\msplatform\execution\resources\artifact_retention.json',
    'src\msplatform\execution\resources\host_execution_lease.ps1',
    'src\msplatform\execution\host_resource_scheduler.py',
    'src\msplatform\execution\resources\host_resource_policy.json',
    'src\msplatform\components\multi_reflection_tof\dual_stripe_l0.py',
    'src\msplatform\contracts\drift_phase_contract.py',
    'src\msplatform\components\multi_reflection_tof\joint_mirror_stripe_l0.py',
    'src\msplatform\components\multi_reflection_tof\mirror_family_receipt.py',
    'src\msplatform\components\multi_reflection_tof\mirror_exact_k.py',
    'src\msplatform\results\mr_exact_k_records.py',
    'src\msplatform\applications\mr_exact_k.py',
    'src\msplatform\inputs\mr_physical_model.py',
    'src\msplatform\components\multi_reflection_tof\physical_model.py',
    'src\msplatform\applications\mr_physical_model.py',
    'src\msplatform\results\mr_physical_model.py',
    'src\msplatform\io\strict_json.py',
    'src\msplatform\components\multi_reflection_tof\stripe_shape_selection.py',
    'src\msplatform\components\multi_reflection_tof\mirror_geometry_parameters.py',
    'src\msplatform\components\multi_reflection_tof\mirror_l0.py',
    'src\msplatform\components\multi_reflection_tof\mirror_l1.py',
    'src\msplatform\components\multi_reflection_tof\resolved_geometry.py',
    'src\msplatform\components\multi_reflection_tof\accelerator_requirements.py',
    'src\msplatform\components\orthogonal_accelerator\two_zone_geometry.py',
    'src\msplatform\components\orthogonal_accelerator\accelerator_time_focus.py',
    'src\msplatform\components\multi_reflection_tof\geometry_contract.py',
    'src\msplatform\contracts\rigid_transform.py',
    'src\msplatform\adapters\simion\mr_geometry.py',
    'src\msplatform\adapters\simion\two_zone_electrodes.py',
    'src\msplatform\adapters\simion\rectangular_accelerator.py',
    'src\msplatform\adapters\simion\bare_three_zone_electrodes.py',
    'src\msplatform\components\multi_reflection_tof\physical_model.py',
    'src\msplatform\applications\resources\mirror_exact_k_operating_point_action.ps1'
  )
  $configuration = Get-Content -LiteralPath $runConfig -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
  $configuration.inputs = [ordered]@{
    physical_model = $frozenContract
    parent_mirror_run_manifest = $frozenParentManifest
  }
  $sourceChecks = @()
  for ($index = 0; $index -lt $sourcePaths.Count; $index++) {
    $source = Join-Path $packageRoot ($sourcePaths[$index] -replace '^src\\msplatform\\', '')
    $destination = Join-Path $inputDir (Join-Path 'source' $sourcePaths[$index])
    $frozen = Copy-VerifiedRunInput -Source $source -Destination $destination
    $configuration.inputs[('analytic_source_{0:D2}' -f ($index + 1))] = $frozen
    $sourceChecks += [pscustomobject]@{ source = $source; frozen = $frozen }
  }
  $configuration.parameters = [ordered]@{
    lifecycle_stage = 'solver_neutral_stripe_on_exact_k_energy_selection'
    governing_equation = 'T_D_stripe_on(E_z,v1(E_z),v2(E_z))/T_0=K after analytic 5-eV-turn and kappa-prime elimination'
    solver_execution = 'none'
    geometry_change = 'none'
    voltage_publication = 'receipt_only__not_simion_authority'
  }
  Write-RunJson -Path $runConfig -Value $configuration
  foreach ($pair in $sourceChecks) {
    if (-not (Test-RunFilesIdentical -Left $pair.source -Right $pair.frozen)) {
      throw "Frozen analytic source differs before execution: $($pair.source)"
    }
  }

  $failureStage = 'exact_k_operating_point'
  $theoryLease = $null
  try {
    $theoryLease = Enter-HostExecutionLease -Role GATE -Stage theory_compute -RunId $RunId
    Invoke-ProjectPython -LogPath (Join-Path $logDir 'exact_k_operating_point.log') -Arguments @(
      '-m', 'msplatform.applications.mr_exact_k',
      '--package', $PackagePath
    )
  } finally {
    if ($theoryLease) { Exit-HostExecutionLease -Lease $theoryLease }
  }
  foreach ($pair in $sourceChecks) {
    if (-not (Test-RunFilesIdentical -Left $pair.source -Right $pair.frozen)) {
      throw "Analytic source changed during execution: $($pair.source)"
    }
  }

  Write-Host "MRTOF_MIRROR_EXACT_K_OPERATING_POINT=PASS RUN_ID=$RunId SUMMARY=$summary"
} catch {
  Write-RunJson -Path $summary -Depth 12 -Value ([ordered]@{
    schema_version = 1
    role = 'mrtof_exact_k_mirror_energy_operating_point'
    status = 'failed'
    failure_stage = $failureStage
    reason = $_.Exception.Message
  })
  throw
}
