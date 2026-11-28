[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$BaselineManifest,
  [string]$Stripe1PerturbationManifest = '',
  [string]$Stripe2PerturbationManifest = '',
  [string]$Prism1PerturbationManifest = '',
  [string]$Prism2PerturbationManifest = '',
  [string]$PriorWorkpointManifest = '',
  [pscustomobject]$CapacityWorkflowSession = $null,
  [string]$ContractPath = '',
  [string]$RunId = '',
  [Parameter(Mandatory)][string]$WorkspaceRoot,
  [Parameter(Mandatory)][string]$ArtifactRoot,
  [Parameter(Mandatory)][string]$PythonExe,
  [Parameter(Mandatory)][string]$PackagePath
)

# Production analysis entry: reads five completed flights; never launches SIMION.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$workspaceRoot = (Resolve-Path -LiteralPath $WorkspaceRoot).Path
$artifactWorkspaceRoot = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ArtifactRoot)
$repoRoot = $workspaceRoot
$python = [IO.Path]::GetFullPath($PythonExe)
$packageRootText = & $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if ($LASTEXITCODE -ne 0 -or [string]::IsNullOrWhiteSpace([string]$packageRootText)) { throw 'Installed msplatform package is unavailable.' }
$packageRoot = (Resolve-Path -LiteralPath ([string]$packageRootText).Trim()).Path
. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')
$project = 'multi_reflection_tof'
$contract = if ($ContractPath) { (Resolve-Path -LiteralPath $ContractPath).Path } else { Join-Path $packageRoot 'components\multi_reflection_tof\simion_candidate_two_zone.json' }
$perturbationPaths = @($Stripe1PerturbationManifest, $Stripe2PerturbationManifest, $Prism1PerturbationManifest, $Prism2PerturbationManifest)
$hasAllPerturbations = @($perturbationPaths | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }).Count -eq 4
$hasAnyPerturbation = @($perturbationPaths | Where-Object { -not [string]::IsNullOrWhiteSpace($_) }).Count -gt 0
$hasPrior = -not [string]::IsNullOrWhiteSpace($PriorWorkpointManifest)
if (($hasPrior -and $hasAnyPerturbation) -or (-not $hasPrior -and -not $hasAllPerturbations)) {
  throw 'Supply either PriorWorkpointManifest or all four perturbation manifests.'
}
if (-not $RunId) { $RunId = (Get-Date -Format 'yyyyMMdd_HHmmss') + '__analysis__python__mrtof-downstream-fixed-grid-workpoint' }
$package=Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8|ConvertFrom-Json
$terminalized=$false
$lease=$null
$capacitySession=$package.capacity_session
if($null-ne$CapacityWorkflowSession-and([string]$CapacityWorkflowSession.status-ne'active'-or
   [string]$CapacityWorkflowSession.lease_id-ne[string]$capacitySession.lease_id)){throw 'Fixed-grid Store capacity identity differs.'}
$sourceGuards=[Collections.Generic.List[object]]::new()
function Protect-FixedGridSourceRun {
  param([Parameter(Mandatory)][string]$RunPath)
  $ancestor=(Resolve-Path -LiteralPath $RunPath).Path
  [void]$sourceGuards.Add((Enter-RunTerminalConsumptionGuard -RunDirectory $ancestor))
  $manifestPath=Join-Path $ancestor 'run_manifest.json'
  $manifest=Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8|ConvertFrom-Json
  $records=@($manifest.outputs)+@($manifest.inputs.PSObject.Properties|ForEach-Object{$_.Value})+@($manifest.run_config)
  foreach($record in @($manifestPath)+@($records)){
    $path=if($record-is[string]){$record}elseif([IO.Path]::IsPathRooted([string]$record.path)){[string]$record.path}else{Join-Path $ancestor ([string]$record.path)}
    if(Test-Path -LiteralPath $path -PathType Leaf){[void]$sourceGuards.Add([IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read))}
  }
}
$failureStage='freeze_inputs'
try {
  $protectedInputRuns=@($BaselineManifest,$PriorWorkpointManifest)+$perturbationPaths|
    Where-Object{-not[string]::IsNullOrWhiteSpace($_)}|ForEach-Object{Split-Path -Parent (Resolve-Path -LiteralPath $_).Path}
  foreach($run in $protectedInputRuns){Protect-FixedGridSourceRun -RunPath $run}
  $startupPath=Join-Path $package.result_dir 'artifact_capacity_gate_startup.json'
  Write-RunJson -Path $startupPath -Depth 14 -Value @{session=$capacitySession;source_guard_count=$sourceGuards.Count;owner='parent_store'}

  $failureStage='freeze_inputs'
  $frozenContract = Copy-VerifiedRunInput -Source $contract -Destination (Join-Path $package.input_dir 'contract.json')
  $definitionPath = Join-Path $package.input_dir 'workpoint_definition.json'
  if ($hasPrior) {
    $definition = [ordered]@{
      schema_version = 1
      role = 'mrtof_downstream_transported_jacobian_definition'
      contract = $frozenContract
      baseline_manifest = (Resolve-Path -LiteralPath $BaselineManifest).Path
      prior_workpoint_manifest = (Resolve-Path -LiteralPath $PriorWorkpointManifest).Path
    }
  } else {
    $definition = [ordered]@{
      schema_version = 1
      role = 'mrtof_downstream_fixed_grid_workpoint_definition'
      contract = $frozenContract
      baseline_manifest = (Resolve-Path -LiteralPath $BaselineManifest).Path
      perturbation_manifests = [ordered]@{
        stripe_1_voltage_v = (Resolve-Path -LiteralPath $Stripe1PerturbationManifest).Path
        stripe_2_voltage_v = (Resolve-Path -LiteralPath $Stripe2PerturbationManifest).Path
        prism_1_voltage_v = (Resolve-Path -LiteralPath $Prism1PerturbationManifest).Path
        prism_2_voltage_v = (Resolve-Path -LiteralPath $Prism2PerturbationManifest).Path
      }
    }
  }
  Write-RunJson -Path $definitionPath -Value $definition
  $sourcePaths = @(
    'src/msplatform/workflows/mr_design/fixed_grid_workpoint.py',
    'src/msplatform/workflows/resources/run_downstream_fixed_grid_workpoint.ps1',
    'src/msplatform/components/multi_reflection_tof/joint_mirror_stripe_l0.py',
    'src/msplatform/components/multi_reflection_tof/prism_workpoint_math.py',
    'src/msplatform/components/multi_reflection_tof/candidate_contract.py',
    'src/msplatform/io/file_identity.py',
    'src/msplatform/execution/manifest_verification.py',
    'src/msplatform/execution/resources/run_artifact_support.ps1'
  )
  $sourceCopies = @{}
  foreach ($relative in $sourcePaths) {
    $source = Join-Path $packageRoot $relative.Replace('src/msplatform/', '')
    $sourceCopies[$source] = Copy-VerifiedRunInput -Source $source `
      -Destination (Join-Path $package.input_dir ([IO.Path]::GetFileName($relative)))
  }
  $configuration = Get-Content -LiteralPath $package.run_config -Raw | ConvertFrom-Json -AsHashtable
  $configuration.parameters = [ordered]@{
    solver_execution = 'none'
    consumer_projection_id = 'mrtof_downstream_workpoint_observation'
    consumed_scope = 'run_config_and_two_trial_json_outputs__not_full_PA_verification'
    numerical_authority = 'contract.downstream_fixed_grid_workpoint_profile'
    jacobian_source = if ($hasPrior) { 'transported_prior_fine_grid_audit' } else { 'four_same_problem_perturbation_flights' }
  }
  foreach ($file in Get-ChildItem -LiteralPath $package.input_dir -File) { $configuration.inputs[$file.Name] = $file.FullName }
  Write-RunJson -Path $package.run_config -Value $configuration
  $failureStage = 'audit_five_trials'
  $proposalPath = Join-Path $package.result_dir 'downstream_fixed_grid_workpoint.json'
  $analysisLog = Join-Path $package.log_dir 'downstream_fixed_grid_workpoint.log'
  $lease = Enter-HostExecutionLease -Role GATE -Stage downstream_workpoint_audit -RunId $RunId
  & $python -I -B -m msplatform.workflows.mr_design.fixed_grid_workpoint `
    --definition $definitionPath --output $proposalPath --freeze-input-dir (Join-Path $package.input_dir 'trials') `
    2>&1 | Tee-Object -FilePath $analysisLog
  if ($LASTEXITCODE -ne 0) { throw 'Downstream fixed-grid workpoint audit failed.' }
  foreach ($pair in $sourceCopies.GetEnumerator()) {
    if (-not (Test-RunFilesIdentical -Left $pair.Key -Right $pair.Value)) { throw "Source changed during audit: $($pair.Key)" }
  }
  $index = 0
  foreach ($file in Get-ChildItem -LiteralPath (Join-Path $package.input_dir 'trials') -Recurse -File) {
    $index += 1
    $configuration.inputs[('trial_projection_{0:D2}' -f $index)] = $file.FullName
  }
  $proposal = Get-Content -LiteralPath $proposalPath -Raw | ConvertFrom-Json -AsHashtable
  $configuration.parameters.consumed_trials = $proposal.consumed_trials
  $configuration.parameters.resolved_numerics = $proposal.resolved_numerics
  Write-RunJson -Path $package.run_config -Depth 18 -Value $configuration
  Write-RunJson -Path $package.summary -Depth 12 -Value ([ordered]@{
    schema_version = 1; role = 'mrtof_downstream_fixed_grid_workpoint_summary'; status = 'success'
    qualification = $proposal.qualification
    target_drift_period_ratio = $proposal.target_drift_period_ratio
    classification = $proposal.classification
    proposed_voltages_v = $proposal.proposed_voltages_v
    trust_scale = $proposal.trust_scale
    jacobian_use = if ($proposal.ContainsKey('jacobian_use')) { $proposal.jacobian_use } else { 'measured_same_problem_forward_stencil' }
    required_next_action = 'reuse_response_fields_and_validate_proposal_with_real_center_flight'
  })
  $terminalized=$true
  Write-Host "MRTOF_DOWNSTREAM_WORKPOINT=PASS RUN_ID=$RunId PROPOSAL=$proposalPath"
} catch {
  Write-RunJson -Path $package.summary -Depth 20 -Value ([ordered]@{schema_version=1
    role='mrtof_downstream_fixed_grid_workpoint_summary';status='failed';failure_stage=$failureStage;reason=$_.Exception.Message})
  $terminalized=$true
  throw
} finally {
  if(-not$terminalized){
    Write-RunJson -Path $package.summary -Depth 20 -Value ([ordered]@{schema_version=1
      role='mrtof_downstream_fixed_grid_workpoint_summary';status='interrupted';failure_stage=$failureStage;reason='Workpoint audit interrupted.'})
  }
  if($lease){Exit-HostExecutionLease -Lease $lease}
  foreach($guard in $sourceGuards){$guard.Dispose()}
}
