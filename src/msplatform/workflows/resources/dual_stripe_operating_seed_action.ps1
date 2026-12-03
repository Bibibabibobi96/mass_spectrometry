[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$PackagePath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$projectId = 'multi_reflection_tof'
$package = Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
$studyArguments = $package['arguments']
$AcceleratorComponentContractPath = [string]$studyArguments['AcceleratorComponentContractPath']
$AcceleratorGeometryProfileId = [string]$studyArguments['AcceleratorGeometryProfileId']
$MirrorRunManifest = [string]$studyArguments['MirrorRunManifest']
$ExactKRunManifest = [string]$studyArguments['ExactKRunManifest']
$FixedGridRunManifest = [string]$studyArguments['FixedGridRunManifest']
$ExistingOperatingSeedManifest = [string]$studyArguments['ExistingOperatingSeedManifest']
$ContractPath = [string]$studyArguments['ContractPath']
$RunId = $package['run_id']
$authorityOnly = -not [string]::IsNullOrWhiteSpace($ExistingOperatingSeedManifest)
$exactKMode = -not [string]::IsNullOrWhiteSpace($ExactKRunManifest)
$fixedGridMode = -not [string]::IsNullOrWhiteSpace($FixedGridRunManifest)
$inputModeCount = [int]$authorityOnly +
  [int](-not [string]::IsNullOrWhiteSpace($MirrorRunManifest)) +
  [int]$exactKMode + [int]$fixedGridMode
if ($inputModeCount -ne 1) { throw 'Specify exactly one input: MirrorRunManifest, ExactKRunManifest, FixedGridRunManifest, or ExistingOperatingSeedManifest.' }
$workspaceRoot = $package['workspace_root']
$repoRoot = $workspaceRoot
$artifactRoot = $package['artifact_root']
$python = $package['python_exe']
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python 3.11 environment is missing: $python" }
$packageRootText = & $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if ($LASTEXITCODE -ne 0) { throw 'Installed msplatform package is unavailable.' }
$packageRoot = (Resolve-Path -LiteralPath $packageRootText).Path
$contract = if ($ContractPath) { (Resolve-Path -LiteralPath $ContractPath).Path } else { Join-Path $packageRoot 'components\multi_reflection_tof\simion_candidate_two_zone.json' }
$parentManifest = if ($authorityOnly) {
  (Resolve-Path -LiteralPath $ExistingOperatingSeedManifest).Path
} elseif ($exactKMode) {
  (Resolve-Path -LiteralPath $ExactKRunManifest).Path
} elseif ($fixedGridMode) {
  (Resolve-Path -LiteralPath $FixedGridRunManifest).Path
} else {
  (Resolve-Path -LiteralPath $MirrorRunManifest).Path
}
$runMode = if ($authorityOnly) { 'fixed_stripe_parameter_authority' } elseif ($exactKMode) { 'dual_stripe_exact_k_downstream_seed' } elseif ($fixedGridMode) { 'dual_stripe_fixed_grid_native_downstream_seed' } else { 'dual_stripe_paper_theory_instance_seed' }
$qualification = if ($authorityOnly) {
  'solver_neutral_parameter_authority__not_an_operating_point'
} elseif ($exactKMode) {
  'solver_neutral_nominal_initialization__P1_P2_and_finite_3d_pending'
} elseif ($fixedGridMode) {
  'solver_neutral_real_3d_mirror_handoff__P1_P2_and_full_flight_pending'
} else {
  'analytic_manufactured_basis_voltage_inverse__finite_3d_tuning_pending'
}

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
  if ($authorityOnly) {
    $frozenParentManifest = Copy-VerifiedRunInput -Source $parentManifest -Destination (Join-Path $inputDir 'parent_operating_seed_run_manifest.json')
    $frozenContract = $null
  } elseif ($exactKMode) {
    $frozenContract = Copy-VerifiedRunInput -Source $contract -Destination (Join-Path $inputDir 'simion_candidate_two_zone.json')
    $frozenParentManifest = Copy-VerifiedRunInput -Source $parentManifest -Destination (Join-Path $inputDir 'parent_exact_k_run_manifest.json')
  } elseif ($fixedGridMode) {
    $frozenContract = Copy-VerifiedRunInput -Source $contract -Destination (Join-Path $inputDir 'simion_candidate_two_zone.json')
    $frozenParentManifest = Copy-VerifiedRunInput -Source $parentManifest -Destination (Join-Path $inputDir 'parent_fixed_grid_run_manifest.json')
  } else {
    $frozenContract = Copy-VerifiedRunInput -Source $contract -Destination (Join-Path $inputDir 'simion_candidate_two_zone.json')
    $frozenParentManifest = Copy-VerifiedRunInput -Source $parentManifest -Destination (Join-Path $inputDir 'parent_mirror_run_manifest.json')
  }
  if (-not $authorityOnly) {
    if (-not $AcceleratorComponentContractPath -or -not $AcceleratorGeometryProfileId) { throw 'Geometry construction requires explicit OA component contract and profile ID.' }
    $frozenOaComponentContract = Copy-VerifiedRunInput -Source $AcceleratorComponentContractPath -Destination (Join-Path $inputDir 'oa_component_contract.json')
  }
  $sourceDir = Join-Path $inputDir 'source'
  New-Item -ItemType Directory -Path $sourceDir -Force | Out-Null
  $sourcePaths = @(
    'src\msplatform\io\file_identity.py',
    'src\msplatform\execution\manifest_verification.py',
    'src\msplatform\components\multi_reflection_tof\dual_stripe_l0.py',
    'src\msplatform\workflows\mr_design\dual_stripe_operating_seed.py',
    'src\msplatform\components\multi_reflection_tof\fixed_grid_mirror_stripe_handoff.py',
    'src\msplatform\contracts\machine_contracts.py',
    'src\msplatform\contracts\drift_phase_contract.py',
    'src\msplatform\components\multi_reflection_tof\joint_mirror_stripe_l0.py',
    'src\msplatform\components\multi_reflection_tof\mirror_family_receipt.py',
    'src\msplatform\components\multi_reflection_tof\physical_model.py',
    'src\msplatform\workflows\mr_design\mirror_exact_k_operating_point.py',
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
    'src\msplatform\backends\simion\mr_geometry.py',
    'src\msplatform\backends\simion\two_zone_candidate.py',
    'src\msplatform\backends\simion\rectangular_accelerator.py',
    'src\msplatform\backends\simion\bare_three_zone_component.py',
    'src\msplatform\components\multi_reflection_tof\candidate_contract.py',
    'src\msplatform\components\multi_reflection_tof\prism_handoff.py',
    'src\msplatform\workflows\resources\dual_stripe_operating_seed_action.ps1',
    'src\msplatform\workflows\mr_design\__init__.py'
  )
  $sourceInputs = [ordered]@{}
  $sourceChecks = @()
  for ($index = 0; $index -lt $sourcePaths.Count; $index++) {
    $source = Join-Path $packageRoot ($sourcePaths[$index] -replace '^src\\msplatform\\', '')
    $destination = Join-Path $sourceDir (('source_{0:D2}' -f ($index + 1)) + [IO.Path]::GetExtension($source))
    $sourceInputs[('analytic_source_{0:D2}' -f ($index + 1))] = Copy-VerifiedRunInput -Source $source -Destination $destination
    $sourceChecks += [pscustomobject]@{ source = $source; frozen = $destination }
  }
  $configuration = Get-Content -LiteralPath $runConfig -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
  $configuration.inputs = [ordered]@{}
  if ($authorityOnly) {
    $configuration.inputs.parent_operating_seed_run_manifest = $frozenParentManifest
  } elseif ($exactKMode) {
    $configuration.inputs.downstream_contract = $frozenContract
    $configuration.inputs.parent_exact_k_run_manifest = $frozenParentManifest
  } elseif ($fixedGridMode) {
    $configuration.inputs.downstream_contract = $frozenContract
    $configuration.inputs.parent_fixed_grid_run_manifest = $frozenParentManifest
  } else {
    $configuration.inputs.downstream_contract = $frozenContract
    $configuration.inputs.parent_mirror_run_manifest = $frozenParentManifest
  }
  if (-not $authorityOnly) { $configuration.inputs.accelerator_component_contract = $frozenOaComponentContract }
  foreach ($entry in $sourceInputs.GetEnumerator()) { $configuration.inputs[$entry.Key] = $entry.Value }
  $configuration.parameters = [ordered]@{
    lifecycle_stage = $runMode
    solver_execution = 'none'
    qualification = $qualification
  }
  Write-RunJson -Path $runConfig -Value $configuration
  foreach ($pair in $sourceChecks) {
    if (-not (Test-RunFilesIdentical -Left $pair.source -Right $pair.frozen)) { throw "Frozen analytic source differs before execution: $($pair.source)" }
  }

  $failureStage = if ($authorityOnly) { 'parameter_authority_derivation' } elseif ($exactKMode) { 'exact_k_analytic_basis_voltage_inverse' } elseif ($fixedGridMode) { 'fixed_grid_native_period_basis_voltage_inverse' } else { 'analytic_basis_voltage_inverse' }
  $logPath = Join-Path $logDir 'dual_stripe_operating_seed.log'
  $pythonArguments = if ($authorityOnly) {
    @(
      '-m', 'msplatform.workflows.mr_design.dual_stripe_operating_seed',
      '--source-operating-seed-manifest', $frozenParentManifest,
      '--output', $summary
    )
  } elseif ($exactKMode) {
    @(
      '-m', 'msplatform.workflows.mr_design.dual_stripe_operating_seed',
      '--exact-k-manifest', $frozenParentManifest,
      '--downstream-contract', $frozenContract,
      '--output', $summary
    )
  } elseif ($fixedGridMode) {
    @(
      '-m', 'msplatform.workflows.mr_design.dual_stripe_operating_seed',
      '--fixed-grid-manifest', $frozenParentManifest,
      '--downstream-contract', $frozenContract,
      '--output', $summary
    )
  } else {
    @(
      '-m', 'msplatform.workflows.mr_design.dual_stripe_operating_seed',
      '--mirror-manifest', $frozenParentManifest,
      '--downstream-contract', $frozenContract,
      '--output', $summary
    )
  }
  if (-not $authorityOnly) { $pythonArguments += @('--accelerator-component-contract', $frozenOaComponentContract, '--accelerator-geometry-profile-id', $AcceleratorGeometryProfileId) }
  $theoryLease = $null
  try {
    if (-not $authorityOnly) {
      $theoryLease = Enter-HostExecutionLease -Role GATE -Stage theory_compute -RunId $RunId
    }
    Invoke-ProjectPython -LogPath $logPath -Arguments $pythonArguments
  } finally {
    if ($theoryLease) { Exit-HostExecutionLease -Lease $theoryLease }
  }
  foreach ($pair in $sourceChecks) {
    if (-not (Test-RunFilesIdentical -Left $pair.source -Right $pair.frozen)) { throw "Analytic source changed during execution: $($pair.source)" }
  }

  $marker = if ($authorityOnly) { 'MRTOF_FIXED_STRIPE_PARAMETER_AUTHORITY' } elseif ($exactKMode) { 'MRTOF_DUAL_STRIPE_EXACT_K_OPERATING_SEED' } elseif ($fixedGridMode) { 'MRTOF_DUAL_STRIPE_FIXED_GRID_OPERATING_SEED' } else { 'MRTOF_DUAL_STRIPE_OPERATING_SEED' }
  Write-Host "$marker=PASS RUN_ID=$RunId SUMMARY=$summary"
} catch {
  $summaryRole = if ($authorityOnly) { 'mrtof_fixed_stripe_geometry_parameter_authority' } else { 'mrtof_dual_stripe_paper_theory_instance_specific_operating_seed' }
  Write-RunJson -Path $summary -Depth 12 -Value ([ordered]@{
    schema_version = 1
    role = $summaryRole
    status = 'failed'
    failure_stage = $failureStage
    reason = $_.Exception.Message
  })
  throw
}
