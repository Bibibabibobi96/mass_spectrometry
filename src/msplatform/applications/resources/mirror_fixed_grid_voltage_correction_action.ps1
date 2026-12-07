[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$PackagePath
)

function Resolve-FixedGridSecantL1Inputs {
  param([string]$Python,[string]$SourceCorrectionPath,[string]$SecantDirectory)
  $code = 'import json,sys; from msplatform.components.multi_reflection_tof.fixed_grid_voltage_correction import _source_gamma_operator_id; print(_source_gamma_operator_id(json.loads(open(sys.argv[1],encoding="utf-8-sig").read())))'
  $lines = @(& $Python -I -B -X utf8 -c $code $SourceCorrectionPath 2>&1)
  if ($LASTEXITCODE -ne 0) {
    throw "Source gamma operator validation failed before endpoint selection: $($lines -join [Environment]::NewLine)"
  }
  $operator = ($lines -join [Environment]::NewLine).Trim()
  switch ($operator) {
    'native_simion_transverse_l1_mean_directional_trace_half_v1' {
      $analysis = Join-Path $SecantDirectory 'results/native_transverse_l1.json'
      $probe = Join-Path $SecantDirectory 'results/native_transverse_l1_probe_contract.json'
      if (-not (Test-Path -LiteralPath $analysis -PathType Leaf) -or
          -not (Test-Path -LiteralPath $probe -PathType Leaf)) {
        throw 'Native gamma operator requires secant native L1 and its frozen probe contract.'
      }
      return @{ analysis=$analysis; probe=$probe }
    }
    'sampled_fixed_operating_field_l1_mean_directional_trace_half_v1' {
      return @{ analysis=(Join-Path $SecantDirectory 'results/fixed_operating_field_l1.json'); probe=$null }
    }
    default { throw "Unsupported source gamma operator identity: $operator" }
  }
}

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$projectId = 'multi_reflection_tof'
$package = Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
$actionInputs = $package['parameters']
$CoarseRefinementRunPath = [string]$actionInputs['CoarseRefinementRunPath']
$FixedGridRunPath = [string]$actionInputs['FixedGridRunPath']
$NativeL1RunPath = [string]$actionInputs['NativeL1RunPath']
$GammaGradientSourceRunPath = [string]$actionInputs['GammaGradientSourceRunPath']
$SourceCorrectionRunPath = [string]$actionInputs['SourceCorrectionRunPath']
$SecantFixedGridRunPath = [string]$actionInputs['SecantFixedGridRunPath']
$physicalModelPath = [string]$actionInputs['PhysicalModelPath']
$fixedPhysicalModelPath = [string]$actionInputs['FixedPhysicalModelPath']
$secantPhysicalModelPath = [string]$actionInputs['SecantPhysicalModelPath']
$gammaGradientSourcePath = [string]$actionInputs['GammaGradientSourcePath']
$sourceCorrectionResult = [string]$actionInputs['SourceCorrectionPath']
$workspaceRoot = $package['workspace_root']
$repoRoot = $workspaceRoot
$artifactRoot = $package['artifact_root']
$python = $package['python_exe']
$RunId = $package['run_id']
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python 3.11 environment is missing: $python" }
$packageRootText = & $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if ($LASTEXITCODE -ne 0) { throw 'Installed msplatform package is unavailable.' }
$packageRoot = (Resolve-Path -LiteralPath $packageRootText).Path

$executionResources = Join-Path $packageRoot 'execution/resources'
. (Join-Path $executionResources 'run_artifact_support.ps1')
$hostState = if ($env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH) { $env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH } else { Resolve-PlatformArtifactPath -ArtifactRoot (Join-Path $workspaceRoot 'artifacts') -RelativePath host_resources.sqlite3 -Python $python }
$hostContext = @{workspace=$workspaceRoot;python_executable=$python;host_state_path=$hostState;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
$coarse = (Resolve-Path -LiteralPath $CoarseRefinementRunPath).Path
$fixed = (Resolve-Path -LiteralPath $FixedGridRunPath).Path
$nativeL1 = if ([string]::IsNullOrWhiteSpace($NativeL1RunPath)) { $null } else { (Resolve-Path -LiteralPath $NativeL1RunPath).Path }
$gradientSource = if ([string]::IsNullOrWhiteSpace($GammaGradientSourceRunPath)) { $null } else { (Resolve-Path -LiteralPath $GammaGradientSourceRunPath).Path }
$sourceCorrection = if ([string]::IsNullOrWhiteSpace($SourceCorrectionRunPath)) { $null } else { (Resolve-Path -LiteralPath $SourceCorrectionRunPath).Path }
$secantFixed = if ([string]::IsNullOrWhiteSpace($SecantFixedGridRunPath)) { $null } else { (Resolve-Path -LiteralPath $SecantFixedGridRunPath).Path }
if (($null -eq $sourceCorrection) -ne ($null -eq $secantFixed)) {
  throw 'SourceCorrectionRunPath and SecantFixedGridRunPath are required together.'
}
if ($sourceCorrection -and $gradientSource) {
  throw 'GammaGradientSourceRunPath is only valid for the one-point correction workflow.'
}
if ($nativeL1 -and ($gradientSource -or $sourceCorrection)) {
  throw 'NativeL1RunPath is only valid for a fresh one-point native-selector correction.'
}
$inputRoots = @($coarse, $fixed) + $(if ($nativeL1) { @($nativeL1) } else { @() }) + $(if ($gradientSource) { @($gradientSource) } else { @() }) + $(if ($sourceCorrection) { @($sourceCorrection, $secantFixed) } else { @() })
foreach ($root in $inputRoots) {
  & $python -I -B -c 'from msplatform.execution.manifest_verification import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)' `
    (Join-Path $root 'run_manifest.json') --require-status success
  if ($LASTEXITCODE -ne 0) { throw "Input manifest failed: $root" }
}
$runDir = $package['run_dir']
$inputDir = $package['input_dir']
$resultDir = $package['result_dir']
$logDir = $package['log_dir']
$runConfig = $package['run_config']
$summary = $package['summary']
$lease = $null
try {
  $contract = Copy-VerifiedRunInput -Source $physicalModelPath -Destination (Join-Path $inputDir 'mr_physical_model_v2.json')
  $result = Join-Path $resultDir 'fixed_grid_multifidelity_voltage_correction.json'
  Push-Location -LiteralPath $workspaceRoot
  try {
    $arguments = @('-c', 'from msplatform.applications.mr_fixed_grid_correction import execute; raise SystemExit(execute())',
      '--refinement', (Join-Path $coarse 'results\real_3d_mirror_l1_continuous_refinement.json'),
      '--family', (Join-Path $coarse 'inputs\real_3d_mirror_l0_voltage_family.json'),
      '--axis-basis', (Join-Path $coarse 'inputs\real_3d_mirror_axis_response_basis.csv'),
      '--l1-basis', (Join-Path $coarse 'inputs\real_3d_mirror_l1_response_basis.csv'),
      '--sampling-plan', (Join-Path $coarse 'inputs\mirror_l1_response_sampling_plan.json'),
      '--fixed-probe-contract', (Join-Path $fixed 'results\mirror_period_probe_contract.json'),
      '--fixed-period', (Join-Path $fixed 'results\mirror_real_field_period_comparison.json'),
      '--fixed-l1', (Join-Path $fixed 'results\fixed_operating_field_l1.json'),
      '--fixed-project-contract', $fixedPhysicalModelPath,
      '--project-contract', $contract, '--output', $result)
    if ($gradientSource) {
      $arguments += @('--gamma-gradient-source', $gammaGradientSourcePath)
    }
    if ($nativeL1) {
      $arguments += @(
        '--native-l1', (Join-Path $nativeL1 'results\native_transverse_l1.json'),
        '--native-l1-probe', (Join-Path $nativeL1 'results\native_transverse_l1_probe_contract.json')
      )
    }
    if ($sourceCorrection) {
      $secantInputs = Resolve-FixedGridSecantL1Inputs -Python $python `
        -SourceCorrectionPath $sourceCorrectionResult -SecantDirectory $secantFixed
      $arguments += @(
        '--source-correction', $sourceCorrectionResult,
        '--secant-point', (Join-Path $secantFixed 'results\fixed_grid_voltage_point.json'),
        '--secant-probe-contract', (Join-Path $secantFixed 'results\mirror_period_probe_contract.json'),
        '--secant-period', (Join-Path $secantFixed 'results\mirror_real_field_period_comparison.json'),
        '--secant-l1', $secantInputs.analysis,
        '--secant-project-contract', $secantPhysicalModelPath
      )
      if ($secantInputs.probe) {
        $arguments += @('--secant-l1-probe', $secantInputs.probe)
      }
    }
    $lease = Enter-HostExecutionLease -Role GATE -Stage theory_compute -RunId $RunId
    $analysisLog = Join-Path $logDir 'analysis_python.log'
    & $python -I -B @arguments *>&1 | Tee-Object -FilePath $analysisLog
    $pythonExitCode = $LASTEXITCODE
    if ($pythonExitCode -ne 0) { throw "Fixed-grid voltage correction analysis failed; see $analysisLog" }
    Exit-HostExecutionLease -Lease $lease -Outcome success -RunId $RunId
    $lease = $null
  } finally {
    Pop-Location
  }
  $value = Get-Content -LiteralPath $result -Raw | ConvertFrom-Json -Depth 40
  Write-RunJson -Path $summary -Depth 20 -Value ([ordered]@{
    schema_version = 1
    role = 'mrtof_fixed_grid_multifidelity_voltage_correction'
    status = [string]$value.status
    qualification = [string]$value.qualification
    source_mirror_voltages_v = @($value.source_mirror_voltages_v)
    proposed_mirror_voltages_v = if ($value.PSObject.Properties['proposed_mirror_voltages_v'] -and $null -ne $value.proposed_mirror_voltages_v) { @($value.proposed_mirror_voltages_v) } else { $null }
    voltage_correction_v = if ($value.PSObject.Properties['voltage_correction_v'] -and $null -ne $value.voltage_correction_v) { @($value.voltage_correction_v) } else { $null }
    predicted_corrected_normalized_period_slopes_per_v = if ($value.PSObject.Properties['predicted_corrected_normalized_period_slopes_per_v'] -and $null -ne $value.predicted_corrected_normalized_period_slopes_per_v) { @($value.predicted_corrected_normalized_period_slopes_per_v) } else { $null }
    fixed_grid_mean_directional_trace_half = [double]$value.fixed_grid_mean_directional_trace_half
  })
  $config = Get-Content -LiteralPath $runConfig -Raw | ConvertFrom-Json -AsHashtable
  $config.inputs.coarse_refinement_manifest = Join-Path $coarse 'run_manifest.json'
  $config.inputs.fixed_grid_validation_manifest = Join-Path $fixed 'run_manifest.json'
  $config.inputs.native_l1_manifest = if ($nativeL1) { Join-Path $nativeL1 'run_manifest.json' } else { $null }
  $config.inputs.gamma_gradient_source_manifest = if ($gradientSource) { Join-Path $gradientSource 'run_manifest.json' } else { $null }
  $config.inputs.source_correction_manifest = if ($sourceCorrection) { Join-Path $sourceCorrection 'run_manifest.json' } else { $null }
  $config.inputs.secant_fixed_grid_validation_manifest = if ($secantFixed) { Join-Path $secantFixed 'run_manifest.json' } else { $null }
  $config.inputs.physical_model = $contract
  $config.parameters.correction_model = if ($sourceCorrection) { 'rank_one_fixed_minus_coarse_secant_discrepancy' } else { 'local_constant_fixed_minus_coarse_discrepancy' }
  $config.parameters.l0_equation_count = 3
  $config.parameters.mirror_voltage_coordinate_count = 4
  $config.parameters.family_nullity = 1
  $config.parameters.gamma_role = if ($nativeL1) { 'native_SIMION_L1_family_member_selector' } else { 'L1_family_member_selector' }
  Write-RunJson -Path $runConfig -Atomic -Depth 20 -Value $config
  Write-Host "MRTOF_FIXED_GRID_VOLTAGE_CORRECTION=PASS RUN_ID=$RunId"
} catch {
  if ($null -ne $lease) {
    Exit-HostExecutionLease -Lease $lease -Outcome failed -RunId $RunId
    $lease = $null
  }
  Write-RunJson -Path $summary -Depth 12 -Value ([ordered]@{
    schema_version = 1
    role = 'mrtof_fixed_grid_multifidelity_voltage_correction'
    status = 'failed'
    failure_stage = 'analysis'
    reason = $_.Exception.Message
  })
  throw
}
