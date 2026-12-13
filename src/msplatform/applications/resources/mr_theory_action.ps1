# Shared Store transport for exactly two solver-neutral MR theory workers.
[CmdletBinding()]
param([Parameter(Mandatory)][string]$PackagePath)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$package = Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
$actionInputs = $package['parameters']
$action = [string]$actionInputs['TheoryAction']
if (@('mirror_exact_k_operating_point','dual_stripe_operating_seed') -cnotcontains $action) {
  throw 'MR theory transport requires its fixed exact-K or stripe action.'
}
$isExactK = $action -ceq 'mirror_exact_k_operating_point'
$parentKeys = @('MirrorRunManifest','ExactKRunManifest','FixedGridRunManifest','ExistingOperatingSeedManifest')
$selected = @($parentKeys | Where-Object { -not [string]::IsNullOrWhiteSpace([string]$actionInputs[$_]) })
if ($selected.Count -ne 1 -or ($isExactK -and $selected[0] -cne 'MirrorRunManifest')) {
  throw 'MR theory action requires exactly one supported parent manifest.'
}
$parent = $selected[0]
$authorityOnly = $parent -ceq 'ExistingOperatingSeedManifest'
$parentInput = switch ($parent) {
  'MirrorRunManifest' { 'parent_mirror_run_manifest' }
  'ExactKRunManifest' { 'parent_exact_k_run_manifest' }
  'FixedGridRunManifest' { 'parent_fixed_grid_run_manifest' }
  'ExistingOperatingSeedManifest' { 'parent_operating_seed_run_manifest' }
}
if ($isExactK) {
  $worker = 'msplatform.applications.mr_exact_k'
  $log = 'exact_k_operating_point.log'
  $stage = 'exact_k_operating_point'
  $marker = 'MRTOF_MIRROR_EXACT_K_OPERATING_POINT'
  $summaryRole = 'mrtof_exact_k_mirror_energy_operating_point'
  $parameters = [ordered]@{
    lifecycle_stage = 'solver_neutral_stripe_on_exact_k_energy_selection'
    governing_equation = 'T_D_stripe_on(E_z,v1(E_z),v2(E_z))/T_0=K after analytic 5-eV-turn and kappa-prime elimination'
    solver_execution = 'none'
    geometry_change = 'none'
    voltage_publication = 'receipt_only__not_simion_authority'
  }
} else {
  $worker = 'msplatform.applications.mr_stripe_seed'
  $log = 'dual_stripe_operating_seed.log'
  $summaryRole = if ($authorityOnly) { 'mrtof_fixed_stripe_geometry_parameter_authority' } else { 'mrtof_dual_stripe_paper_theory_instance_specific_operating_seed' }
  $mode,$qualification,$stage,$marker = switch ($parent) {
    'MirrorRunManifest' { 'dual_stripe_paper_theory_instance_seed','analytic_manufactured_basis_voltage_inverse__finite_3d_tuning_pending','analytic_basis_voltage_inverse','MRTOF_DUAL_STRIPE_OPERATING_SEED' }
    'ExactKRunManifest' { 'dual_stripe_exact_k_downstream_seed','solver_neutral_nominal_initialization__P1_P2_and_finite_3d_pending','exact_k_analytic_basis_voltage_inverse','MRTOF_DUAL_STRIPE_EXACT_K_OPERATING_SEED' }
    'FixedGridRunManifest' { 'dual_stripe_fixed_grid_native_downstream_seed','solver_neutral_real_3d_mirror_handoff__P1_P2_and_full_flight_pending','fixed_grid_native_period_basis_voltage_inverse','MRTOF_DUAL_STRIPE_FIXED_GRID_OPERATING_SEED' }
    'ExistingOperatingSeedManifest' { 'fixed_stripe_parameter_authority','solver_neutral_parameter_authority__not_an_operating_point','parameter_authority_derivation','MRTOF_FIXED_STRIPE_PARAMETER_AUTHORITY' }
  }
  $parameters = [ordered]@{lifecycle_stage=$mode;solver_execution='none';qualification=$qualification}
}
$workspaceRoot = $package['workspace_root']
$python = $package['python_exe']
$RunId = $package['run_id']
$ContractPath = [string]$actionInputs['ContractPath']
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python 3.11 environment is missing: $python" }
$packageRootText = & $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if ($LASTEXITCODE -ne 0) { throw 'Installed msplatform package is unavailable.' }
$packageRoot = (Resolve-Path -LiteralPath $packageRootText).Path
$contract = if ($ContractPath) { (Resolve-Path -LiteralPath $ContractPath).Path } else { Join-Path $packageRoot 'components\multi_reflection_tof\config\mr_physical_model_v2.json' }
$parentManifest = (Resolve-Path -LiteralPath $actionInputs[$parent]).Path

$executionResources = Join-Path $packageRoot 'execution/resources'
. (Join-Path $executionResources 'run_artifact_support.ps1')
$hostState = if ($env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH) { $env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH } else { Resolve-PlatformArtifactPath -ArtifactRoot (Join-Path $workspaceRoot 'artifacts') -RelativePath host_resources.sqlite3 -Python $python }
$hostContext = @{workspace=$workspaceRoot;python_executable=$python;host_state_path=$hostState;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
$inputDir = $package['input_dir']
$sourceDir = Join-Path $inputDir 'source'
$runConfig = $package['run_config']
$summary = $package['summary']
$failureStage = 'freeze_inputs'
try {
  $configuration = Get-Content -LiteralPath $runConfig -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
  if (-not $authorityOnly) {
    $configuration.inputs.physical_model = Copy-VerifiedRunInput -Source $contract -Destination (Join-Path $inputDir 'mr_physical_model_v2.json')
  }
  $configuration.inputs[$parentInput] = Copy-VerifiedRunInput -Source $parentManifest -Destination (Join-Path $inputDir "$parentInput.json")
  if (-not $authorityOnly -and -not $isExactK) {
    if (-not $actionInputs['AcceleratorComponentContractPath'] -or -not $actionInputs['AcceleratorGeometryProfileId']) {
      throw 'Geometry construction requires explicit OA component contract and profile ID.'
    }
    $configuration.inputs.accelerator_component_contract = Copy-VerifiedRunInput -Source $actionInputs['AcceleratorComponentContractPath'] -Destination (Join-Path $inputDir 'oa_component_contract.json')
  }

  # These lists are the order and bytes authorities for the existing receipt slots.
  $sourcePaths = if ($isExactK) {
    @(
      'src\msplatform\execution\manifest_verification.py',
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
      'src\msplatform\contracts\artifact_naming.py',
      'src\msplatform\execution\resources\__init__.py',
      'src\msplatform\execution\resources\artifact_retention.json',
      'src\msplatform\execution\resources\host_execution_lease.ps1',
      'src\msplatform\execution\host_resource_scheduler.py',
      'src\msplatform\contracts\native_process_receipt.py',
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
      'src\msplatform\applications\mr_geometry_admission.py',
      'src\msplatform\adapters\simion\mr_geometry.py',
      'src\msplatform\adapters\simion\gem_primitives.py',
      'src\msplatform\adapters\simion\two_zone_electrodes.py',
      'src\msplatform\adapters\simion\rectangular_accelerator.py',
      'src\msplatform\adapters\simion\bare_three_zone_electrodes.py',
      'src\msplatform\execution\resources\run_artifact_support.ps1',
      'src\msplatform\applications\resources\mr_theory_action.ps1'
    )
  } else {
    @(
      'src\msplatform\io\file_identity.py',
      'src\msplatform\execution\manifest_verification.py',
      'src\msplatform\components\multi_reflection_tof\dual_stripe_l0.py',
      'src\msplatform\components\multi_reflection_tof\stripe_operating_seed.py',
      'src\msplatform\applications\mr_stripe_seed.py',
      'src\msplatform\results\mr_stripe_records.py',
      'src\msplatform\components\multi_reflection_tof\fixed_grid_mirror_stripe_handoff.py',
      'src\msplatform\contracts\machine_contracts.py',
      'src\msplatform\contracts\drift_phase_contract.py',
      'src\msplatform\components\multi_reflection_tof\joint_mirror_stripe_l0.py',
      'src\msplatform\components\multi_reflection_tof\mirror_family_receipt.py',
      'src\msplatform\components\multi_reflection_tof\mirror_exact_k.py',
      'src\msplatform\results\mr_exact_k_records.py',
      'src\msplatform\applications\mr_exact_k.py',
      'src\msplatform\io\strict_json.py',
      'src\msplatform\inputs\mr_physical_model.py',
      'src\msplatform\components\multi_reflection_tof\physical_model.py',
      'src\msplatform\applications\mr_physical_model.py',
      'src\msplatform\results\mr_physical_model.py',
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
      'src\msplatform\applications\mr_geometry_admission.py',
      'src\msplatform\adapters\simion\mr_geometry.py',
      'src\msplatform\adapters\simion\gem_primitives.py',
      'src\msplatform\adapters\simion\two_zone_electrodes.py',
      'src\msplatform\adapters\simion\rectangular_accelerator.py',
      'src\msplatform\adapters\simion\bare_three_zone_electrodes.py',
      'src\msplatform\components\multi_reflection_tof\physical_model.py',
      'src\msplatform\components\multi_reflection_tof\prism_handoff.py',
      'src\msplatform\applications\resources\mr_theory_action.ps1',
      'src\msplatform\applications\mr_native_dual_stripe.py',
      'src\msplatform\execution\resources\run_artifact_support.ps1'
    )
  }
  $sourceChecks = @()
  for ($index = 0; $index -lt $sourcePaths.Count; $index++) {
    $source = Join-Path $packageRoot ($sourcePaths[$index] -replace '^src\\msplatform\\', '')
    $destination = if ($isExactK) { Join-Path $sourceDir $sourcePaths[$index] } else {
      Join-Path $sourceDir (('source_{0:D2}' -f ($index + 1)) + [IO.Path]::GetExtension($source))
    }
    $frozen = Copy-VerifiedRunInput -Source $source -Destination $destination
    $configuration.inputs[('analytic_source_{0:D2}' -f ($index + 1))] = $frozen
    $sourceChecks += [pscustomobject]@{ source = $source; frozen = $frozen }
  }
  foreach ($key in $parameters.Keys) { $configuration.parameters[$key] = $parameters[$key] }
  Write-RunJson -Path $runConfig -Atomic -Value $configuration
  foreach ($pair in $sourceChecks) {
    if (-not (Test-RunFilesIdentical -Left $pair.source -Right $pair.frozen)) { throw "Frozen analytic source differs before execution: $($pair.source)" }
  }

  $failureStage = $stage
  $theoryLease = $null
  try {
    if (-not $authorityOnly) { $theoryLease = Enter-HostExecutionLease -Role GATE -Stage theory_compute -RunId $RunId }
    Invoke-IsolatedSingleThreadPython -PythonExe $python -WorkingDirectory $workspaceRoot `
      -StageLabel 'MR-TOF Python stage' -LogPath (Join-Path $package['log_dir'] $log) -Arguments @('-m', $worker, '--package', $PackagePath)
  } finally {
    if ($theoryLease) { Exit-HostExecutionLease -Lease $theoryLease }
  }
  foreach ($pair in $sourceChecks) {
    if (-not (Test-RunFilesIdentical -Left $pair.source -Right $pair.frozen)) { throw "Analytic source changed during execution: $($pair.source)" }
  }
  Write-Host "$marker=PASS RUN_ID=$RunId SUMMARY=$summary"
} catch {
  Write-RunJson -Path $summary -Depth 12 -Value ([ordered]@{
    schema_version = 1
    role = $summaryRole
    status = 'failed'
    failure_stage = $failureStage
    reason = $_.Exception.Message
  })
  throw
}
