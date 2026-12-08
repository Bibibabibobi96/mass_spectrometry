[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$ConditionPath,
  [Parameter(Mandatory)][string]$ContextPath,
  [Parameter(Mandatory)][string]$RunId,
  [Parameter(Mandatory)][string]$WorkspaceRoot,
  [Parameter(Mandatory)][string]$ArtifactRoot,
  [string]$ProviderReusePath='',
  [Parameter(Mandatory)][string]$CompositionPlanPath,
  [string]$LocalScopePath='',
  [string]$StripeReuseRunManifest='',
  [string]$ContinuationReuseRunManifest='',
  [string]$AssessmentReuseRunManifest='',
  [string]$QualifiedWorkpointRunPath='',
  [string]$AcceleratorRuntimeCheckpoint='',
  [string]$WorkpointResumeInitialManifest='',
  [string]$WorkpointResumeParentCheckpoint='',
  [string]$WorkpointResumeSuccessfulChildManifest='',
  [Parameter(Mandatory)][string]$PythonExe,
  [Parameter(Mandatory)][string]$StoreRoot,
  [Parameter(Mandatory)][string]$PackagePath,
  [Parameter(Mandatory)][string]$NativeFamilyManifestJson,
  [Parameter(Mandatory)][string]$NativeFamilyReceiptPath,
  [string]$SimionExe='',
  [ValidateSet('complete','prepare','resume','finalize')][string]$Phase='complete',
  [string]$ConditionStatePath='',
  [string]$ConditionAssessmentStatePath='',
  [string]$ConditionWorkpointStatePath='',
  [switch]$WorkpointStoreHandoff,
  [string]$CoverageRunManifest='',
  [string]$ContinuationRunManifest=''
)

# Store-stage scientific action, not a public run/lifecycle entrypoint.
# The condition uses published Stripe, coverage and continuation results before workpoint assessment.
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$project='multi_reflection_tof'
$workspaceRoot=(Resolve-Path -LiteralPath $WorkspaceRoot).Path;$artifactRoot=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ArtifactRoot)
$python=if($PythonExe){[IO.Path]::GetFullPath($PythonExe)}elseif($env:SIMULATION_PYTHON_EXE){[IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE)}else{throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required'}
$packageRootText=& $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if($LASTEXITCODE-ne0){throw 'Installed msplatform package is unavailable.'};$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$entryPackageRoot=Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if(-not[string]::Equals($packageRoot,[IO.Path]::GetFullPath($entryPackageRoot),[StringComparison]::OrdinalIgnoreCase)){throw 'Selected Python msplatform package differs from the entry package.'}
$repoRoot=Split-Path -Parent $packageRoot
$simionResources=Join-Path $packageRoot 'adapters/simion/resources'
$conditionSource=(Resolve-Path -LiteralPath $ConditionPath).Path
$contextSource=(Resolve-Path -LiteralPath $ContextPath).Path
$contextDirectory=Split-Path -Parent $contextSource
$compositionPlanSource=(Resolve-Path -LiteralPath $CompositionPlanPath).Path
$localScopeSource=if($LocalScopePath){(Resolve-Path -LiteralPath $LocalScopePath).Path}else{''}
if(-not(Test-Path -LiteralPath $compositionPlanSource -PathType Leaf)){throw 'CompositionPlanPath must be a file.'}
if($localScopeSource-and-not(Test-Path -LiteralPath $localScopeSource -PathType Leaf)){throw 'LocalScopePath must be a file.'}

. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')
$storeRoot=(Resolve-Path -LiteralPath $StoreRoot).Path

function Resolve-ContextPath {
  param([Parameter(Mandatory)][string]$Value)
  $candidate=if([IO.Path]::IsPathRooted($Value)){$Value}else{Join-Path $contextDirectory $Value}
  return (Resolve-Path -LiteralPath $candidate).Path
}

function Assert-ReusedStripeAndContinuation {
  param(
    [Parameter(Mandatory)][string]$StripeManifestPath,
    [Parameter(Mandatory)][string]$ContinuationManifestPath,
    [Parameter(Mandatory)][double]$ExpectedK,
    [Parameter(Mandatory)][double]$ExpectedAcceleratorY
  )
  $stripePath=(Resolve-Path -LiteralPath $StripeManifestPath).Path
  $stripe=Get-Content -LiteralPath $stripePath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  if($stripe.project-ne$project-or$stripe.mode-ne'dual_stripe_fixed_grid_native_downstream_seed'-or
     $stripe.status-ne'success'-or[string]::IsNullOrWhiteSpace([string]$stripe.run_id)){
    throw 'Reused Stripe manifest is not a successful fixed-grid operating seed.'
  }
  $continuationPath=(Resolve-Path -LiteralPath $ContinuationManifestPath).Path
  $continuation=Get-Content -LiteralPath $continuationPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  if($continuation.project-ne$project-or$continuation.mode-ne'two_prism_segmented_voltage_branch_continuation'-or
     $continuation.status-ne'success'){
    throw 'Reused continuation manifest is not a successful segmented continuation.'
  }
  $summaryPath=Join-Path (Split-Path -Parent $continuationPath) 'summary.json'
  if(-not(Test-Path -LiteralPath $summaryPath -PathType Leaf)){throw 'Reused continuation summary is missing.'}
  $summary=Get-Content -LiteralPath $summaryPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $pair=$summary.inputs.accelerator_exit_source_receipt.pair_identity
  if($summary.role-ne'mrtof_two_prism_segmented_voltage_branch_continuation'-or
     $summary.status-ne'continuation_complete'-or
     $summary.continuation.joint_root_tolerance_reached-ne$true-or
     @($summary.continuation.joint_root_candidates).Count-ne1-or
     $pair-isnot[Collections.IDictionary]-or
     [double]$pair.target_drift_period_ratio-ne$ExpectedK-or
     [double]$pair.accelerator_y_anchor_mm-ne$ExpectedAcceleratorY-or
     [string]$summary.inputs.stripe_seed.source_stripe_run_id-ne[string]$stripe.run_id){
    throw 'Reused Stripe and continuation do not form the requested qualified K/y pair.'
  }
  return [ordered]@{stripe_manifest=$stripePath;continuation_manifest=$continuationPath}
}

function Assert-ReusedAssessment {
  param(
    [Parameter(Mandatory)][string]$AssessmentManifestPath,
    [Parameter(Mandatory)][double]$ExpectedK,
    [Parameter(Mandatory)][double]$ExpectedAcceleratorY,
    [Parameter(Mandatory)][string]$ExpectedProviderReceipt,
    [Parameter(Mandatory)][double]$ExpectedSourceYOffset
  )
  $manifestPath=(Resolve-Path -LiteralPath $AssessmentManifestPath).Path
  $manifest=Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  if($manifest.project-ne$project-or$manifest.mode-ne'mr_workpoint_assessment'-or
     $manifest.status-ne'success'){
    throw 'Reused workpoint assessment manifest is not a successful assessment.'
  }
  $summaryPath=Join-Path (Split-Path -Parent $manifestPath) 'summary.json'
  if(-not(Test-Path -LiteralPath $summaryPath -PathType Leaf)){throw 'Reused workpoint assessment summary is missing.'}
  $summary=Get-Content -LiteralPath $summaryPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $outcome=[string]$summary.workflow_outcome
  if($summary.role-ne'mrtof_workpoint_assessment_summary'-or$summary.status-ne'success'-or
     ($outcome-ne'within_tolerance'-and$outcome-notlike'warning_*__continue_parameter_scan')){
    throw 'Reused workpoint assessment summary has an unsupported terminal outcome.'
  }
  $workpointManifestPath=(Resolve-Path -LiteralPath ([string]$summary.workpoint_run_manifest)).Path
  $workpointManifest=Get-Content -LiteralPath $workpointManifestPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  if($workpointManifest.project-ne$project-or$workpointManifest.mode-ne'downstream_fixed_grid_workpoint_iteration'-or
     $workpointManifest.status-notin@('checkpoint','success')){
    throw 'Reused assessment has an invalid workpoint manifest.'
  }
  $workpointRun=Split-Path -Parent $workpointManifestPath
  $workpointConfig=Get-Content -LiteralPath (Join-Path $workpointRun 'run_config.json') -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $workpointContractPath=(Resolve-Path -LiteralPath ([string]$workpointConfig.inputs.contract)).Path
  $workpointContract=Get-Content -LiteralPath $workpointContractPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $recovery=$workpointConfig.parameters.native_recovery_problem
  if([double]$workpointContract.nominal.target_drift_period_ratio-ne$ExpectedK-or
     [double]$workpointContract.accelerator.focus_y_anchor.project_y_mm-ne$ExpectedAcceleratorY){
    throw 'Reused assessment K or accelerator_y differs from the requested condition.'
  }
  $providerReceipt=(Resolve-Path -LiteralPath ([string]$recovery.accelerator_provider_receipt)).Path
  $expectedReceipt=(Resolve-Path -LiteralPath $ExpectedProviderReceipt).Path
  if(-not[string]::Equals($providerReceipt,$expectedReceipt,[StringComparison]::OrdinalIgnoreCase)-or
     [math]::Abs([double]$recovery.source_y_offset_mm-$ExpectedSourceYOffset)-gt1e-12){
    throw 'Reused assessment provider receipt or source y offset differs from the requested condition.'
  }
  return [ordered]@{
    manifest=$manifestPath;summary=$summary;workpoint_manifest=$workpointManifestPath
  }
}

function Complete-PhysicalConditionWarning {
  param(
    [Parameter(Mandatory)]$Package,
    [Parameter(Mandatory)][string]$Outcome,
    [Parameter(Mandatory)][string]$Stage,
    [Parameter(Mandatory)][string]$Reason,
    [Parameter(Mandatory)]$Provider,
    [Parameter(Mandatory)][string]$ProviderManifest,
    [Parameter(Mandatory)][string]$ProviderReceipt,
    [AllowNull()][string]$SafeExitRun,
    [Parameter(Mandatory)][double]$SlowEnergy,
    [Parameter(Mandatory)][double]$SourceYOffset,
    [Parameter(Mandatory)][double]$K,
    [Parameter(Mandatory)][double]$AcceleratorY,
    [Parameter(Mandatory)]$ChildRunManifests
  )
  if($Outcome-notlike'warning_*__continue_parameter_scan'){
    throw 'Physical condition warning outcome must request the next campaign condition.'
  }
  Write-RunJson -Path $Package.summary -Depth 20 -Value ([ordered]@{
    schema_version=1;role='mr_condition_summary';status='success'
    workflow_outcome=$Outcome;K=$K;accelerator_y_mm=$AcceleratorY
    condition_disposition='physical_nonqualification'
    physical_nonqualification=[ordered]@{stage=$Stage;reason=$Reason}
    provider_run_manifest=$ProviderManifest;provider_runtime_receipt=$ProviderReceipt
    accelerator_safe_exit_run_directory=$SafeExitRun
    provider_release_slow_energy_per_charge_v=$SlowEnergy
    provider_required_source_y_offset_mm=$SourceYOffset
    provider_exit_energy_acceptance=$Provider.exit_energy_acceptance
    child_run_manifests=$ChildRunManifests
  })

}

function Get-OaFocusFileRecord {
  param([Parameter(Mandatory)][string]$Path)
  $source=(Resolve-Path -LiteralPath $Path).Path
  if([IO.Path]::GetExtension($source)-ne'.json'){throw 'OA focus author capture accepts only explicit JSON evidence; native PA payloads are not hashed.'}
  return [ordered]@{path=$source;exists=$true;bytes=(Get-Item -LiteralPath $source).Length;sha256=(Get-FileHash -LiteralPath $source -Algorithm SHA256).Hash;retention_role='required_evidence'}
}

function Assert-ProviderAuthority {
  param(
    [Parameter(Mandatory)][string]$ManifestPath,
    [Parameter(Mandatory)][string]$ReceiptPath,
    [Parameter(Mandatory)][double]$ExpectedSlowEnergyPerChargeV,
    [Parameter(Mandatory)]$ExpectedRelease
  )
  $manifest=Get-Content -LiteralPath $ManifestPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  if($manifest.project-ne'orthogonal_accelerator'-or$manifest.mode-ne'component_focus_mr_handoff'-or
     $manifest.status-ne'success'-or[string]::IsNullOrWhiteSpace([string]$manifest.run_id)){
    throw 'OA provider manifest is not a successful independent focus-to-MR handoff.'
  }
  $receiptSource=(Resolve-Path -LiteralPath $ReceiptPath).Path
  $receiptBindings=@($manifest.outputs|Where-Object{
    $bound=[string]$_.path
    if(-not[IO.Path]::IsPathRooted($bound)){$bound=Join-Path (Split-Path -Parent $ManifestPath) $bound}
    [string]::Equals([IO.Path]::GetFullPath($bound),$receiptSource,[StringComparison]::OrdinalIgnoreCase)
  })
  if($receiptBindings.Count-ne1-or[long]$receiptBindings[0].bytes-ne(Get-Item -LiteralPath $receiptSource).Length-or
     [string]$receiptBindings[0].sha256-ne(Get-FileHash -LiteralPath $receiptSource -Algorithm SHA256).Hash){
    throw 'OA-to-MR handoff receipt is not its exact successful producer output.'
  }
  $receipt=Get-Content -LiteralPath $ReceiptPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $projection=$receipt.mrtof_projection;$accepted=$projection.accepted_release
  $energyAcceptance=$projection.provider_exit_energy_acceptance
  $transverseTolerance=[double]$energyAcceptance.tolerances.maximum_exit_transverse_energy_error_per_charge_v
  $velocityBiasTolerance=[double]$energyAcceptance.tolerances.maximum_exit_transverse_velocity_bias_mm_per_us
  if($receipt.role-ne'orthogonal_accelerator_mrtof_runtime_receipt'-or
     $receipt.status-ne'published_standalone_response_bank'-or$projection-isnot[Collections.IDictionary]-or
     $accepted-isnot[Collections.IDictionary]-or$energyAcceptance-isnot[Collections.IDictionary]-or
     $energyAcceptance.passed-ne$true-or-not[double]::IsFinite($transverseTolerance)-or
     $transverseTolerance-lt0-or-not[double]::IsFinite($velocityBiasTolerance)-or
     $velocityBiasTolerance-lt0-or$energyAcceptance.center_particle.transverse_energy_passed-ne$true-or
     $energyAcceptance.center_particle.transverse_velocity_bias_passed-ne$true-or
     $energyAcceptance.cohort.transverse_energy_passed-ne$true-or
     $energyAcceptance.cohort.transverse_velocity_bias_passed-ne$true){
    throw 'OA provider runtime receipt lacks the accepted MR-TOF release authority.'
  }
  $slow=[double]$accepted.slow_energy_center_per_charge_v
  $width=[double]$accepted.slow_energy_full_width_per_charge_v
  $mass=[double]$accepted.mass_th;$charge=[int]$accepted.charge_e
  $direction=@($accepted.nominal_direction)
  $angularWidth=[double]$accepted.angular_full_width_deg
  $acceptedGeometry=$accepted.geometry
  $offset=[double]$projection.required_source_y_offset_from_accelerator_axis_mm
  $expectedCharge=[int]$ExpectedRelease.species.charge_state
  $expectedWidth=[double]$ExpectedRelease.sampling.kinetic_energy.full_width_ev/[math]::Abs($expectedCharge)
  $expectedMass=[double]$ExpectedRelease.species.mass_amu
  $expectedDirection=@($ExpectedRelease.sampling.nominal_direction)
  $expectedAngularWidth=[double]$ExpectedRelease.sampling.angular_full_width_deg
  $expectedCenter=@($ExpectedRelease.geometry.center_mm)
  if(-not[double]::IsFinite($slow)-or[math]::Abs($slow-$ExpectedSlowEnergyPerChargeV)-gt1e-12-or
     -not[double]::IsFinite($width)-or$width-lt0-or-not[double]::IsFinite($mass)-or$mass-le0-or
     $charge-ne$expectedCharge-or[math]::Abs($width-$expectedWidth)-gt1e-12-or
     [math]::Abs($mass-$expectedMass)-gt1e-12-or$direction.Count-ne3-or
     $expectedDirection.Count-ne3-or-not[double]::IsFinite($angularWidth)-or
     [math]::Abs($angularWidth-$expectedAngularWidth)-gt1e-12-or$angularWidth-ne0-or
     $acceptedGeometry.shape-ne'cylinder'-or$acceptedGeometry.axis-ne'y'-or
     [double]$acceptedGeometry.radius_mm-ne0.5-or[double]$acceptedGeometry.height_mm-ne1.0-or
     @($acceptedGeometry.center_mm).Count-ne3-or$expectedCenter.Count-ne3-or
     -not[double]::IsFinite($offset)){
    throw 'OA provider accepted release differs from the exact-K Stripe seed.'
  }
  for($index=0;$index-lt3;$index++){
    if(-not[double]::IsFinite([double]$direction[$index])-or
       [math]::Abs([double]$direction[$index]-[double]$expectedDirection[$index])-gt1e-12){
      throw 'OA provider direction differs from the run-local release spec.'
    }
    if([math]::Abs([double]$acceptedGeometry.center_mm[$index]-[double]$expectedCenter[$index])-gt1e-12){
      throw 'OA provider geometry differs from the run-local release spec.'
    }
  }
  return [ordered]@{manifest=$manifest;receipt=$receipt;slow_energy=$slow;source_y_offset=$offset
    exit_energy_acceptance=$energyAcceptance}
}

if($RunId-notmatch'^(?<stamp>\d{8}_\d{6})__'){throw 'RunId must begin with YYYYMMDD_HHMMSS__.'}
$stamp=[string]$Matches.stamp
$condition=Get-Content -LiteralPath $conditionSource -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
$context=Get-Content -LiteralPath $contextSource -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
if($condition.schema_version-ne1-or$condition.role-ne'mr_condition_input'){
  throw 'Condition identity is invalid.'
}
if($context.schema_version-ne3-or$context.role-ne'mr_condition_context'){
  throw 'Condition context identity is invalid.'
}
$reuseArguments=@(@($StripeReuseRunManifest,$ContinuationReuseRunManifest)|Where-Object{-not[string]::IsNullOrWhiteSpace($_)})
if($reuseArguments.Count-ne0-and$reuseArguments.Count-ne2){
  throw 'StripeReuseRunManifest and ContinuationReuseRunManifest must be supplied together.'
}
if($AssessmentReuseRunManifest-and($reuseArguments.Count-ne2-or-not$ProviderReusePath)){
  throw 'AssessmentReuseRunManifest requires Stripe/Continuation reuse and ProviderReusePath.'
}
$workpointResumeArguments=@(@(
  $WorkpointResumeInitialManifest,$WorkpointResumeParentCheckpoint,$WorkpointResumeSuccessfulChildManifest
)|Where-Object{-not[string]::IsNullOrWhiteSpace($_)})
if($workpointResumeArguments.Count-ne0-and$workpointResumeArguments.Count-ne3){
  throw 'Workpoint resume requires initial manifest, parent checkpoint, and successful child together.'
}
if($workpointResumeArguments.Count-eq3-and($reuseArguments.Count-ne2-or$AssessmentReuseRunManifest)){
  throw 'Workpoint resume requires Stripe/Continuation reuse and cannot reuse a completed assessment.'
}
if($QualifiedWorkpointRunPath-and-not$WorkpointStoreHandoff-and(
   $reuseArguments.Count-ne2-or$AssessmentReuseRunManifest-or$workpointResumeArguments.Count-ne0)){
  throw 'Qualified workpoint reuse requires Stripe/Continuation reuse and excludes assessment or checkpoint resume.'
}
if($Phase-eq'prepare'-and$reuseArguments.Count-ne0){throw 'Phased prism execution is only for a new coverage/continuation pair.'}
if($Phase-eq'resume'-and(-not$ConditionStatePath-or-not$CoverageRunManifest-or-not$ContinuationRunManifest)){
  throw 'Condition resume requires its frozen state and both Store child manifests.'
}
$k=[double]$condition.K;$acceleratorY=[double]$condition.accelerator_y
if(-not[double]::IsFinite($k)-or-not[double]::IsFinite($acceleratorY)){throw 'Condition K and accelerator y must be finite.'}

$baseContract=Resolve-ContextPath -Value ([string]$context.contract_path)
$fixedMirrorManifest=Resolve-ContextPath -Value ([string]$context.fixed_grid_mirror_run_manifest)
if([IO.Path]::GetFileName($fixedMirrorManifest)-ne'run_manifest.json'){
  throw 'fixed_grid_mirror_run_manifest must name run_manifest.json.'
}
$mirrorRun=Split-Path -Parent $fixedMirrorManifest
$mirrorPeriod=Join-Path $mirrorRun 'results\mirror_real_field_period_comparison.json'
if(-not(Test-Path -LiteralPath $mirrorPeriod -PathType Leaf)){throw 'Fixed-grid mirror period evidence is missing.'}
$geometryRun=Resolve-ContextPath -Value ([string]$context.geometry_review_run_path)
$nativeBank=Resolve-ContextPath -Value ([string]$context.native_corridor_bank_run_path)
$nativeBundle=Resolve-ContextPath -Value ([string]$context.native_system_runtime_bundle_path)
$nativeFamilyManifest=ConvertFrom-Json $NativeFamilyManifestJson -AsHashtable
$nativeFamilyReceipt=Get-Content -LiteralPath $NativeFamilyReceiptPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
if($nativeFamilyManifest.path-ne$context.native_family_manifest.path-or
   [int64]$nativeFamilyManifest.bytes-ne[int64]$context.native_family_manifest.bytes-or
   $nativeFamilyManifest.sha256-ne$context.native_family_manifest.sha256){
  throw 'Condition family differs from its declared Store producer.'
}
$sourceDefinition=Resolve-ContextPath -Value ([string]$context.source_definition_path)
$oaBaseReleaseSpec=Resolve-ContextPath -Value ([string]$context.oa_base_release_spec_path)
$oaRequest=Resolve-ContextPath -Value ([string]$context.oa_request_path)
$oaComponentContract=Resolve-ContextPath -Value ([string]$context.accelerator_component_contract_path)
$oaGeometryProfileId=[string]$context.accelerator_geometry_profile_id
if([string]::IsNullOrWhiteSpace($oaGeometryProfileId)-or$oaGeometryProfileId-ne$oaGeometryProfileId.Trim()){
  throw 'Current condition construction requires an explicit OA geometry profile ID.'
}

$package=Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8|ConvertFrom-Json
$failureStage='freeze_inputs'
try{
  if($Phase-eq'finalize'){
    $assessmentState=Get-Content -LiteralPath $ConditionAssessmentStatePath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    if($assessmentState.Contains('final_summary')){
      Write-RunJson -Path $package.summary -Depth 30 -Value $assessmentState.final_summary
      return
    }
    foreach($name in @('providerManifest','acceleratorReceipt','provider','slowEnergy','sourceYOffset','k','acceleratorY',
      'stripeManifest','safeExitManifest','safeExitRun','coverageManifest','continuationManifest','workpointManifest')){
      if(-not$assessmentState.Contains($name)){throw "Condition assessment state lacks $name."}
      Set-Variable -Name $name -Value $assessmentState[$name]
    }
    $assessmentManifest=[string]$assessmentState.assessment_manifest.path
    $assessmentSummary=$assessmentState.assessment_summary
  }
  if($Phase-ne'finalize'){
  $frozenCondition=Copy-VerifiedRunInput -Source $conditionSource -Destination (Join-Path $package.input_dir 'condition.json')
  $frozenContext=Copy-VerifiedRunInput -Source $contextSource -Destination (Join-Path $package.input_dir 'context.json')
  $frozenOaComponentContract=Copy-VerifiedRunInput -Source $oaComponentContract -Destination (Join-Path $package.input_dir 'oa_component_contract.json')
  $CompositionPlanPath=Copy-VerifiedRunInput -Source $compositionPlanSource -Destination (Join-Path $package.input_dir 'composition_plan.json')
  $LocalScopePath=if($localScopeSource){Copy-VerifiedRunInput -Source $localScopeSource -Destination (Join-Path $package.input_dir 'local_scope.json')}else{''}
  $conditionContract=Copy-VerifiedRunInput -Source $baseContract -Destination (Join-Path $package.input_dir 'condition_contract.json')
  $contract=Get-Content -LiteralPath $conditionContract -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $contract.nominal.target_drift_period_ratio=$k
  $contract.accelerator.focus_y_anchor.project_y_mm=$acceleratorY
  Write-RunJson -Path $conditionContract -Depth 100 -Value $contract
  $runConfig=Get-Content -LiteralPath $package.run_config -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  # Add scientific bindings without dropping the managed execution request
  # or the earlier phase's already declared evidence.
  $runConfig.inputs.condition=$frozenCondition
  $runConfig.inputs.context=$frozenContext
  $runConfig.inputs.condition_contract=$conditionContract
  $runConfig.inputs.native_family_manifest=[string]$nativeFamilyManifest.path
  if($ConditionWorkpointStatePath){$runConfig.inputs.condition_workpoint_handoff=$ConditionWorkpointStatePath}
  $runConfig.inputs.accelerator_component_contract=$frozenOaComponentContract
  $runConfig.inputs.composition_plan=$CompositionPlanPath
  if($LocalScopePath){$runConfig.inputs.local_scope=$LocalScopePath}
  $runConfig.parameters.K=$k
  $runConfig.parameters.accelerator_y_mm=$acceleratorY
  $runConfig.parameters.execution='strict_serial_existing_runners'
  Write-RunJson -Path $package.run_config -Depth 12 -Value $runConfig

  $reusedPair=$null
  if($Phase-eq'resume'){
    $state=Get-Content -LiteralPath $ConditionStatePath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    foreach($name in @('conditionContract','frozenOaComponentContract','oaGeometryProfileId','stripeManifest','stripeRun',
      'slowEnergy','providerManifest','acceleratorReceipt','provider','sourceYOffset','conditionSourceDefinition',
      'nativeBank','nativeBundle','geometryRun','mirrorRun','safeExitManifest','safeExitRun',
      'CompositionPlanPath','LocalScopePath')){
      if(-not$state.Contains($name)){throw "Condition state lacks $name."}
      Set-Variable -Name $name -Value $state[$name]
    }
    $coverageManifest=[string]$CoverageRunManifest
    $continuationManifest=[string]$ContinuationRunManifest
  }else{
  if($reuseArguments.Count-eq2){
    $failureStage='reuse_stripe_continuation'
    $reusedPair=Assert-ReusedStripeAndContinuation -StripeManifestPath $StripeReuseRunManifest `
      -ContinuationManifestPath $ContinuationReuseRunManifest -ExpectedK $k -ExpectedAcceleratorY $acceleratorY
    $stripeManifest=[string]$reusedPair.stripe_manifest
  }else{
    $failureStage='fixed_grid_stripe_seed'
    $stripeId=$stamp+'__analysis__python__mrtof-condition-stripe'
    $stripeRequest=Join-Path $package.input_dir 'stripe_store_request.json'
    $stripeResultPath=Join-Path $package.input_dir 'stripe_store_result.json'
    Write-RunJson -Path $stripeRequest -Depth 20 -Value ([ordered]@{
      accelerator_contract=$frozenOaComponentContract;accelerator_geometry_profile_id=$oaGeometryProfileId
      fixed_grid_manifest=$fixedMirrorManifest;contract=$conditionContract
    })
    if([string]::IsNullOrWhiteSpace($env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON)-or
       [string]::IsNullOrWhiteSpace($env:MASS_SPECTROMETRY_EXECUTION_ROOT)){
      throw 'Stripe calculation requires the admitted managed host context and execution root.'
    }
    $stripeHost=$env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON|ConvertFrom-Json -AsHashtable
    foreach($name in @('workspace','python_executable','host_state_path','policy_path')){
      if([string]::IsNullOrWhiteSpace([string]$stripeHost[$name])){throw "Admitted Stripe host context lacks $name."}
    }
    $stripeHost['powershell_executable']=(Get-Process -Id $PID).Path
    $stripeHost['execution_root']=$env:MASS_SPECTROMETRY_EXECUTION_ROOT
    # Preserve the prior enrolled child policy; the condition policy owns its own actions.
    $stripeHost['stage_policy_path']=Join-Path $packageRoot 'components/multi_reflection_tof/config/mr_calculation_policy.json'
    $stripeHost['tools']=if($SimionExe){@{simion=$SimionExe}}else{@{}}
    $stripeHostPath=Join-Path $package.input_dir 'stripe_execution_context.json'
    Write-RunJson -Path $stripeHostPath -Depth 20 -Value $stripeHost
    $stripeSourcePath=Join-Path $package.input_dir 'stripe_submission_source.json'
    Write-RunJson -Path $stripeSourcePath -Depth 20 -Value ([ordered]@{
      role='mr_stripe_submission_source';outer_action_run_id=$RunId
      admitted_host_context=($env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON|ConvertFrom-Json -AsHashtable)
      execution_root=$env:MASS_SPECTROMETRY_EXECUTION_ROOT;host_context_path=$stripeHostPath
      request_path=$stripeRequest;requested_run_id=$stripeId
    })
    $runConfig.inputs.stripe_calculation_request=$stripeRequest
    $runConfig.inputs.stripe_execution_context=$stripeHostPath
    $runConfig.inputs.stripe_submission_source=$stripeSourcePath
    Write-RunJson -Path $package.run_config -Depth 20 -Value $runConfig
    $stripeArgv=@('-I','-B','-m','msplatform.applications.mr_analysis',
      $stripeRequest,$storeRoot,$stripeHostPath,$stripeId,$stripeResultPath)
    & $python @stripeArgv|Out-Host
    if($LASTEXITCODE-ne0){throw 'Store-owned dual-Stripe seed failed.'}
    $stripeResult=Get-Content -LiteralPath $stripeResultPath -Raw -Encoding UTF8|ConvertFrom-Json
    $stripeManifest=[string]$stripeResult.manifest.path
  }
  $stripeRun=Split-Path -Parent $stripeManifest

  $stripeSummary=Get-Content -LiteralPath (Join-Path $stripeRun 'summary.json') -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $slowEnergy=[double]$stripeSummary.selected_seed.selected_exact_K_slow_energy_per_charge_v
  if(-not[double]::IsFinite($slowEnergy)-or$slowEnergy-le0){throw 'Stripe seed lacks a positive exact-K slow release energy.'}

  $failureStage='k_specific_oa_provider'
  $releaseSpec=Copy-VerifiedRunInput -Source $oaBaseReleaseSpec -Destination (Join-Path $package.input_dir 'oa_release_spec.json')
  $release=Get-Content -LiteralPath $releaseSpec -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  if($release.role-ne'repository_particle_release'-or$release.sampling.kinetic_energy-isnot[Collections.IDictionary]){
    throw 'OA base release spec is not a repository ion release.'
  }
  if($release.geometry.shape-ne'cylinder'-or$release.geometry.axis-ne'y'-or
     [double]$release.geometry.radius_mm-ne0.5-or[double]$release.geometry.height_mm-ne1.0){
    throw 'OA base release must be the shared y-height 1 mm, x-z radius 0.5 mm cylinder.'
  }
  $charge=[int]$release.species.charge_state
  if($charge-eq0){throw 'OA base release spec has zero charge.'}
  $release.sampling.kinetic_energy.center_ev=$slowEnergy*[math]::Abs($charge)
  $release.sampling.nominal_direction=@(0.0,1.0,0.0)
  $release.sampling.angular_full_width_deg=0.0
  Write-RunJson -Path $releaseSpec -Depth 30 -Value $release
  $frozenOaRequest=Copy-VerifiedRunInput -Source $oaRequest -Destination (Join-Path $package.input_dir 'oa_request.json')

  $acceleratorReceipt=$null;$providerManifest=$null
  if($ProviderReusePath){
    $reusePath=(Resolve-Path -LiteralPath $ProviderReusePath).Path
    $reuse=Get-Content -LiteralPath $reusePath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    if($reuse.role-ne'mr_condition_provider_reference'-or[double]$reuse.K-ne$k){
      throw 'OA provider reuse entry belongs to a different K.'
    }
    $providerManifest=(Resolve-Path -LiteralPath ([string]$reuse.manifest.path)).Path
    $acceleratorReceipt=(Resolve-Path -LiteralPath ([string]$reuse.runtime_receipt.path)).Path
  }else{
    # Ordinary explicit scientific composition; each calculation owns its one Store result.
    $providerId=$stamp+'__sim__simion__mrtof-condition-oa-provider'
    if([string]::IsNullOrWhiteSpace($env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON)-or
       [string]::IsNullOrWhiteSpace($env:MASS_SPECTROMETRY_EXECUTION_ROOT)){
      throw 'OA focus calculations require the admitted managed host context and execution root.'
    }
    $focusHost=$env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON|ConvertFrom-Json -AsHashtable
    foreach($name in @('workspace','python_executable','host_state_path','policy_path')){
      if([string]::IsNullOrWhiteSpace([string]$focusHost[$name])){throw "Admitted OA focus host context lacks $name."}
    }
    if(-not$SimionExe-and$focusHost.ContainsKey('tools')){$SimionExe=[string]$focusHost.tools.simion}
    if(-not$SimionExe){throw 'OA focus calculations require the explicitly admitted SIMION executable.'}
    $focusHost.powershell_executable=(Get-Process -Id $PID).Path
    $focusHost.execution_root=$env:MASS_SPECTROMETRY_EXECUTION_ROOT
    $focusHost.stage_policy_path=Join-Path $packageRoot 'components/orthogonal_accelerator/config/component_focus_store_policy.json'
    $focusHost.tools=@{simion=$SimionExe}
    $focusHostPath=Join-Path $package.input_dir 'oa_focus_execution_context.json'
    Write-RunJson -Path $focusHostPath -Depth 20 -Value $focusHost
    $focusDesignPath=Join-Path $package.input_dir 'oa_focus_design.json'
    $focusDesignCode='from pathlib import Path; import sys; from msplatform.applications.oa_focus_model import prepare_focus_design; from msplatform.execution.recorded_file_removal import write_json_atomic; request, release, output = map(Path, sys.argv[1:]); write_json_atomic(output, prepare_focus_design(request, release))'
    & $python -I -B -c $focusDesignCode $frozenOaRequest $releaseSpec $focusDesignPath|Out-Host
    if($LASTEXITCODE-ne0){throw 'Explicit OA two-zone focus design failed.'}
    $focusDesign=Get-Content -LiteralPath $focusDesignPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    $focusCampaign=Join-Path $package.input_dir 'oa_focus_campaign.json'
    Write-RunJson -Path $focusCampaign -Depth 30 -Value $focusDesign.campaign
    $controllerRequest=Join-Path $package.input_dir 'oa_focus_controller_request.json'
    $controllerInputs=[ordered]@{campaign=(Get-OaFocusFileRecord $focusCampaign);mesh_mm_per_gu=$focusDesign.mesh_mm_per_gu;materialize_private_runtime=$true}
    if($AcceleratorRuntimeCheckpoint){$controllerInputs.runtime_checkpoint=Get-OaFocusFileRecord $AcceleratorRuntimeCheckpoint}
    Write-RunJson -Path $controllerRequest -Depth 20 -Value $controllerInputs
    $controllerResultPath=Join-Path $package.input_dir 'oa_focus_controller_result.json'
    & $python -I -B -m msplatform.cli oa-focus-controller --request $controllerRequest --artifact-root $storeRoot --host-context $focusHostPath --run-id ($providerId+'__pa') --output $controllerResultPath|Out-Host
    if($LASTEXITCODE-ne0){throw 'Independent OA response-bank controller failed.'}
    $controllerResult=Get-Content -LiteralPath $controllerResultPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    $paManifest=[string]$controllerResult.manifest.path
    $paRun=Split-Path -Parent $paManifest
    $paResult=Get-Content -LiteralPath (Join-Path $paRun 'results/component_focus_pa_result.json') -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    $flightRequest=Join-Path $package.input_dir 'oa_focus_flight_request.json'
    $flightInputs=[ordered]@{pa_build_manifest=(Get-OaFocusFileRecord $paManifest);runtime_controller=[string]$paResult.runtime_controller_path;campaign=(Get-OaFocusFileRecord $focusCampaign);release_spec=(Get-OaFocusFileRecord $releaseSpec)}
    Write-RunJson -Path $flightRequest -Depth 20 -Value $flightInputs
    $flightResultPath=Join-Path $package.input_dir 'oa_focus_flight_result.json'
    & $python -I -B -m msplatform.cli oa-focus-flight --request $flightRequest --artifact-root $storeRoot --host-context $focusHostPath --run-id ($providerId+'__n100') --output $flightResultPath|Out-Host
    if($LASTEXITCODE-ne0){throw 'Independent original-birth OA focus flight failed.'}
    $flightResult=Get-Content -LiteralPath $flightResultPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    $acceptedManifest=[string]$flightResult.manifest.path
    $acceptedCampaign=$focusCampaign
    $initialSummary=Get-Content -LiteralPath (Join-Path (Split-Path -Parent $acceptedManifest) 'summary.json') -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    if([string]$initialSummary.status-ne'candidate_complete'){
      $contrastRequest=Join-Path $package.input_dir 'oa_focus_contrast_request.json'
      $contrastInputs=[ordered]@{pa_build_manifest=$flightInputs.pa_build_manifest;runtime_controller=$flightInputs.runtime_controller;campaign=$flightInputs.campaign;release_spec=$flightInputs.release_spec;native_flight_manifest=(Get-OaFocusFileRecord $acceptedManifest)}
      Write-RunJson -Path $contrastRequest -Depth 20 -Value $contrastInputs
      $contrastResultPath=Join-Path $package.input_dir 'oa_focus_contrast_result.json'
      & $python -I -B -m msplatform.cli oa-focus-field-contrast --request $contrastRequest --artifact-root $storeRoot --host-context $focusHostPath --run-id ($providerId+'__field-contrast__r01') --contrast-run-prefix $providerId --output $contrastResultPath|Out-Host
      if($LASTEXITCODE-ne0){throw 'Independent same-birth OA field contrast failed.'}
      $adjustmentRequest=Join-Path $package.input_dir 'oa_focus_adjustment_request.json'
      $adjustmentInputs=[ordered]@{pa_build_manifest=$flightInputs.pa_build_manifest;runtime_controller=$flightInputs.runtime_controller;campaign=$flightInputs.campaign;release_spec=$flightInputs.release_spec;initial_flight_manifest=(Get-OaFocusFileRecord $acceptedManifest);maximum_trials=7}
      Write-RunJson -Path $adjustmentRequest -Depth 20 -Value $adjustmentInputs
      $adjustmentResultPath=Join-Path $package.input_dir 'oa_focus_adjustment_result.json'
      & $python -I -B -m msplatform.cli oa-focus-adjustment --request $adjustmentRequest --artifact-root $storeRoot --host-context $focusHostPath --run-id ($providerId+'__fast-adjust__r01') --trial-run-prefix $providerId --output $adjustmentResultPath|Out-Host
      if($LASTEXITCODE-ne0){throw 'Independent bounded OA Fast-Adjust calculation failed.'}
      $adjustmentResult=Get-Content -LiteralPath $adjustmentResultPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
      $adjustmentRun=Split-Path -Parent ([string]$adjustmentResult.manifest.path)
      $adjustmentSummary=Get-Content -LiteralPath (Join-Path $adjustmentRun 'summary.json') -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
      if([string]$adjustmentSummary.status-ne'accepted'){
        throw 'Provider bounded Fast-Adjust exhausted without passing the complete N=100 transport and exit-energy gates; MR runtime receipt is withheld'
      }
      $adjustmentReceipt=Get-Content -LiteralPath (Join-Path $adjustmentRun 'results/component_focus_fast_adjust_receipt.json') -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
      $acceptedManifest=Join-Path ([string]$adjustmentReceipt.accepted_trial.run_directory) 'run_manifest.json'
      $acceptedCampaign=Join-Path $adjustmentRun 'results/accepted_campaign.json'
    }
    $handoffRequest=Join-Path $package.input_dir 'oa_focus_handoff_request.json'
    Write-RunJson -Path $handoffRequest -Depth 20 -Value ([ordered]@{
      pa_build_manifest=$flightInputs.pa_build_manifest;runtime_controller=$flightInputs.runtime_controller
      campaign=(Get-OaFocusFileRecord $acceptedCampaign);release_spec=$flightInputs.release_spec
      accepted_flight_manifest=(Get-OaFocusFileRecord $acceptedManifest)
    })
    $providerResultPath=Join-Path $package.input_dir 'oa_provider_result.json'
    & $python -I -B -m msplatform.cli oa-focus-mr-handoff --request $handoffRequest --artifact-root $storeRoot --host-context $focusHostPath --run-id ($providerId+'__handoff') --output $providerResultPath|Out-Host
    if($LASTEXITCODE-ne0){throw 'Independent accepted OA-to-MR scientific handoff failed.'}
    $providerResult=Get-Content -LiteralPath $providerResultPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    $providerRun=(Resolve-Path -LiteralPath ([string]$providerResult.run_directory)).Path
    $providerManifest=(Resolve-Path -LiteralPath ([string]$providerResult.manifest.path)).Path
    $acceleratorReceipt=Join-Path $providerRun 'results/mrtof_runtime_receipt.json'
    $focusConfig=Get-Content -LiteralPath $package.run_config -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    foreach($binding in @(@('oa_focus_design',$focusDesignPath),@('oa_focus_campaign',$focusCampaign),@('oa_focus_host_context',$focusHostPath),@('oa_focus_controller_request',$controllerRequest),@('oa_focus_flight_request',$flightRequest),@('oa_focus_handoff_request',$handoffRequest))){$focusConfig.inputs[$binding[0]]=$binding[1]}
    if($null-ne(Get-Variable contrastRequest -ErrorAction SilentlyContinue)){$focusConfig.inputs.oa_focus_contrast_request=$contrastRequest;$focusConfig.inputs.oa_focus_adjustment_request=$adjustmentRequest}
    Write-RunJson -Path $package.run_config -Depth 100 -Value $focusConfig

  }
  $provider=Assert-ProviderAuthority -ManifestPath $providerManifest -ReceiptPath $acceleratorReceipt `
    -ExpectedSlowEnergyPerChargeV $slowEnergy -ExpectedRelease $release
  $sourceYOffset=[double]$provider.source_y_offset

  # Keep the already published MR fallback/corridor/detector and replace only
  # the standalone accelerator binding.  This writes one small identity file;
  # it does not copy, build, or Refine a PA.
  $failureStage='bind_provider_accelerator'
  $bankPublication=Get-Content -LiteralPath (Join-Path $nativeBank 'results\pa_family_cache_publication.json') -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $nativeIdentityPath=Join-Path ([IO.Path]::GetTempPath()) ('mrtof_native_provider_identity_'+[guid]::NewGuid().ToString('N')+'.json')
  $providerBoundBundle=Join-Path $package.input_dir 'native_system_runtime_bundle.json'
  try{
    $runtime=$nativeFamilyReceipt.runtime_receipt
    if($runtime.cache_key-ne$bankPublication.cache_key-or$runtime.generation_sha256-ne$bankPublication.generation_sha256){
      throw 'Native family differs from the selected response bank.'
    }
    Write-RunJson -Path $nativeIdentityPath -Depth 20 -Value $runtime
    & $python -I -B -m msplatform.applications.oa_mr_runtime rebind-accelerator `
      --native-corridor-runtime-receipt $nativeIdentityPath --base-bundle $nativeBundle `
      --accelerator-provider-receipt $acceleratorReceipt --bundle-output $providerBoundBundle
    if($LASTEXITCODE-ne0){throw 'OA provider accelerator binding failed.'}
  }finally{Remove-Item -LiteralPath $nativeIdentityPath -Force -ErrorAction SilentlyContinue}
  $nativeBundle=$providerBoundBundle

  $conditionSourceDefinition=Copy-VerifiedRunInput -Source $sourceDefinition -Destination (Join-Path $package.input_dir 'condition_source_definition.json')
  $sourceDefinitionData=Get-Content -LiteralPath $conditionSourceDefinition -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $sourceDefinitionData.source_y_offset_mm=$sourceYOffset
  $sourceDefinitionData.kinetic_energy_center_ev=$slowEnergy*[math]::Abs($charge)
  $sourceDefinitionData.nominal_direction_workbench=@(0.0,1.0,0.0)
  $sourceDefinitionData.angular_full_width_deg=0.0
  Write-RunJson -Path $conditionSourceDefinition -Depth 30 -Value $sourceDefinitionData
  $runConfig=Get-Content -LiteralPath $package.run_config -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $runConfig.inputs.oa_release_spec=$releaseSpec;$runConfig.inputs.oa_request=$frozenOaRequest
  $runConfig.inputs.condition_source_definition=$conditionSourceDefinition
  $runConfig.parameters.accelerator_source_y_offset_mm=$sourceYOffset
  $runConfig.parameters.accelerator_source_y_offset_authority='provider_receipt.mrtof_projection.required_source_y_offset_from_accelerator_axis_mm'
  Write-RunJson -Path $package.run_config -Depth 12 -Value $runConfig

  $safeExitManifest=$null;$safeExitRun=$null;$coverageManifest=$null
  if($null-ne$reusedPair){
    $continuationManifest=[string]$reusedPair.continuation_manifest
  }else{
    $failureStage='accelerator_safe_exit'
    $safeExitId=$stamp+'__sim__simion__mrtof-condition-safe-exit'
    $safeExitRequest=[ordered]@{
      run_id=$safeExitId;repository_root=$workspaceRoot
      accelerator_component_contract_path=$frozenOaComponentContract;accelerator_geometry_profile_id=$oaGeometryProfileId
      mirror_run_path=$mirrorRun;stripe_run_path=$stripeRun
      accelerator_provider_receipt_path=$acceleratorReceipt;native_corridor_bank_run_path=$nativeBank
      composition_plan_path=$CompositionPlanPath;native_system_runtime_bundle_path=$nativeBundle
      native_family_manifest=$nativeFamilyManifest
      prism1_voltage_v=[double]$context.accelerator_safe_exit.prism_1_placeholder_v
      prism2_voltage_v=[double]$context.accelerator_safe_exit.prism_2_placeholder_v
      accelerator_safe_exit_only=$true;accelerator_source_y_offset_mm=$sourceYOffset
      accelerator_y_anchor_mm=$acceleratorY;contract_path=$conditionContract
    }
    if($LocalScopePath){$safeExitRequest.local_scope_path=$LocalScopePath}
    $safeExitRequestPath=Join-Path $package.input_dir ($safeExitId+'_oa_mr_request.json')
    $safeExitResultPath=Join-Path $package.result_dir ($safeExitId+'_oa_mr_store_result.json')
    Write-RunJson -Path $safeExitRequestPath -Depth 100 -Value $safeExitRequest
    $brokerDirectory=$env:MASS_SPECTROMETRY_OA_MR_BROKER_DIRECTORY
    if(-not$brokerDirectory){throw 'Safe-exit lacks its parent OA–MR scientific-action broker.'}
    $safeExitBrokerRequest=Join-Path $brokerDirectory ($safeExitId+'.request.json')
    $safeExitBrokerPending=$safeExitBrokerRequest+'.pending'
    Write-RunJson -Path $safeExitBrokerPending -Depth 20 -Value ([ordered]@{
      request_path=$safeExitRequestPath;output_path=$safeExitResultPath})
    Move-Item -LiteralPath $safeExitBrokerPending -Destination $safeExitBrokerRequest
    Wait-RunBrokerResult -RequestPath $safeExitBrokerRequest -ResultPath $safeExitResultPath
    $safeExitResult=Get-Content -LiteralPath $safeExitResultPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    if($safeExitResult.status-ne'success'){throw "Safe-exit scientific action failed: $safeExitId"}
    if([string]$safeExitResult.run_id-ne$safeExitId){throw 'Safe-exit Store result run identity differs.'}
    if($safeExitResult.manifest-isnot[Collections.IDictionary] -or
       [string]::IsNullOrWhiteSpace([string]$safeExitResult.manifest.path) -or
       [string]::IsNullOrWhiteSpace([string]$safeExitResult.run_directory)){
      throw 'Safe-exit Store result lacks its manifest and run directory receipt.'
    }
    $safeExitManifest=(Resolve-Path -LiteralPath ([string]$safeExitResult.manifest.path)).Path
    $safeExitRun=(Resolve-Path -LiteralPath ([string]$safeExitResult.run_directory)).Path
    if(-not(Test-Path -LiteralPath $safeExitManifest -PathType Leaf) -or
       -not(Test-Path -LiteralPath $safeExitRun -PathType Container)){throw 'Safe-exit Store receipt paths have the wrong file types.'}
    $storePrefix=$storeRoot.TrimEnd('\','/')+[IO.Path]::DirectorySeparatorChar
    if(-not$safeExitManifest.StartsWith($storePrefix,[StringComparison]::OrdinalIgnoreCase) -or
       -not$safeExitRun.StartsWith($storePrefix,[StringComparison]::OrdinalIgnoreCase) -or
       [IO.Path]::GetFileName($safeExitManifest)-ne'run_manifest.json' -or
       -not[string]::Equals((Split-Path -Parent $safeExitManifest),$safeExitRun,[StringComparison]::OrdinalIgnoreCase)){
      throw 'Safe-exit Store receipt does not identify one run manifest inside the selected Store.'
    }
    $safeExitManifestData=Get-Content -LiteralPath $safeExitManifest -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    if([string]$safeExitManifestData.run_id-ne$safeExitId -or $safeExitManifestData.project-ne'instrument_assembly' -or
       $safeExitManifestData.mode-ne'oa_mr' -or $safeExitManifestData.status-ne'success'){
      throw 'Safe-exit Store manifest identity or terminal status differs.'
    }

    if($Phase-eq'prepare'){
      Write-RunJson -Path $ConditionStatePath -Depth 100 -Value ([ordered]@{
        schema_version=1;role='mrtof_native_condition_prism_handoff'
        conditionContract=$conditionContract;frozenOaComponentContract=$frozenOaComponentContract
        oaGeometryProfileId=$oaGeometryProfileId;stripeManifest=$stripeManifest;stripeRun=$stripeRun
        slowEnergy=$slowEnergy;providerManifest=$providerManifest;acceleratorReceipt=$acceleratorReceipt
        provider=$provider;sourceYOffset=$sourceYOffset;conditionSourceDefinition=$conditionSourceDefinition
        nativeBank=$nativeBank;nativeBundle=$nativeBundle
        geometryRun=$geometryRun;mirrorRun=$mirrorRun;safeExitManifest=$safeExitManifest;safeExitRun=$safeExitRun
        CompositionPlanPath=$CompositionPlanPath;LocalScopePath=$LocalScopePath
      })
      return
    }

    throw 'New prism coverage/continuation requires the outer condition Store scope.'
  }
  }
  $continuationSummary=Get-Content -LiteralPath (Join-Path (Split-Path -Parent $continuationManifest) 'summary.json') -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  if($continuationSummary.role-ne'mrtof_two_prism_segmented_voltage_branch_continuation'-or
     $continuationSummary.status-ne'continuation_complete'-or
     $continuationSummary.continuation-isnot[Collections.IDictionary]-or
     $continuationSummary.continuation.joint_root_tolerance_reached-isnot[bool]){
    throw 'Continuation child did not publish a supported qualification result.'
  }
  $continuationCandidates=@($continuationSummary.continuation.joint_root_candidates)
  $continuationQualified=[bool]$continuationSummary.continuation.joint_root_tolerance_reached
  if(($continuationQualified-and$continuationCandidates.Count-ne1)-or
     (-not$continuationQualified-and$continuationCandidates.Count-ne0)){
    throw 'Continuation child root qualification is internally inconsistent.'
  }
  if(-not$continuationQualified){
    $failureStage='publish_physical_nonqualification'
    Complete-PhysicalConditionWarning -Package $package `
      -Outcome 'warning_prism_continuation_not_qualified__continue_parameter_scan' `
      -Stage 'pair_specific_continuation' -Reason 'Continuation completed without a tolerance-qualified joint prism root.' `
      -Provider $provider -ProviderManifest $providerManifest -ProviderReceipt $acceleratorReceipt -SafeExitRun $safeExitRun `
      -SlowEnergy $slowEnergy -SourceYOffset $sourceYOffset -K $k -AcceleratorY $acceleratorY `
      -ChildRunManifests ([ordered]@{stripe=$stripeManifest;accelerator_safe_exit=$safeExitManifest;coverage=$coverageManifest;continuation=$continuationManifest})
    return
  }

  if($AssessmentReuseRunManifest){
    $failureStage='reuse_workpoint_assessment'
    $reusedAssessment=Assert-ReusedAssessment -AssessmentManifestPath $AssessmentReuseRunManifest `
      -ExpectedK $k -ExpectedAcceleratorY $acceleratorY -ExpectedProviderReceipt $acceleratorReceipt `
      -ExpectedSourceYOffset $sourceYOffset
    $assessmentManifest=[string]$reusedAssessment.manifest
    $assessmentSummary=$reusedAssessment.summary
    $workpointManifest=[string]$reusedAssessment.workpoint_manifest
  }else{
    if($QualifiedWorkpointRunPath){
      $failureStage='reuse_n1_workpoint'
      $workpointRun=(Resolve-Path -LiteralPath $QualifiedWorkpointRunPath).Path
      $workpointManifest=Join-Path $workpointRun 'run_manifest.json'
      $workpointManifestData=Get-Content -LiteralPath $workpointManifest -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
      $workpointSummary=Get-Content -LiteralPath (Join-Path $workpointRun 'summary.json') -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
      if($WorkpointStoreHandoff-and-not(Test-Path -LiteralPath (Join-Path $workpointRun 'results\best_physical_workpoint_handoff.json') -PathType Leaf)){
        if($workpointManifestData.status-eq'success'-and$workpointSummary.scientific_status-eq'checkpoint'-and
           $workpointSummary['external_interruption']-is[bool]-and-not$workpointSummary['external_interruption']){
          $classify='import sys; from pathlib import Path; from msplatform.io.strict_json import load_json_object; from msplatform.applications.mr_workpoint_control import workpoint_checkpoint_outcome; print(workpoint_checkpoint_outcome(load_json_object(Path(sys.argv[1]))))'
          $disposition=(& $python -I -B -c $classify (Join-Path $workpointRun 'summary.json')) -join "`n"
          if($LASTEXITCODE-ne0-or$disposition-cne'nonqualified'){
            throw 'N=1 iteration did not publish a qualified physical workpoint or a scientific nonqualification.'
          }
          Complete-PhysicalConditionWarning -Package $package `
            -Outcome 'warning_n1_workpoint_not_qualified__continue_parameter_scan' `
            -Stage 'n1_workpoint' -Reason ([string]$workpointSummary.reason) `
            -Provider $provider -ProviderManifest $providerManifest -ProviderReceipt $acceleratorReceipt -SafeExitRun $safeExitRun `
            -SlowEnergy $slowEnergy -SourceYOffset $sourceYOffset -K $k -AcceleratorY $acceleratorY `
            -ChildRunManifests ([ordered]@{stripe=$stripeManifest;accelerator_safe_exit=$safeExitManifest;coverage=$coverageManifest;continuation=$continuationManifest;workpoint=$workpointManifest})
          return
        }
        throw 'N=1 iteration did not publish a summary or a qualified physical workpoint.'
      }
      $workpointContractPath=Join-Path $workpointRun 'inputs\contract.json'
      $workpointHandoffPath=Join-Path $workpointRun 'results\best_physical_workpoint_handoff.json'
      $workpointContract=Get-Content -LiteralPath $workpointContractPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
      $workpointHandoff=Get-Content -LiteralPath $workpointHandoffPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
      if($workpointManifestData.project-ne$project-or
         $workpointManifestData.mode-ne'downstream_fixed_grid_workpoint_iteration'-or
         $workpointManifestData.status-ne'success'-or
         $workpointManifestData.inputs.native_family_manifest.path-ne$nativeFamilyManifest.path-or
         [int64]$workpointManifestData.inputs.native_family_manifest.bytes-ne[int64]$nativeFamilyManifest.bytes-or
         $workpointManifestData.inputs.native_family_manifest.sha256-ne$nativeFamilyManifest.sha256-or
         [double]$workpointContract.nominal.target_drift_period_ratio-ne$k-or
         [double]$workpointContract.accelerator.focus_y_anchor.project_y_mm-ne$acceleratorY-or
         $workpointHandoff.role-ne'mrtof_best_physical_workpoint_handoff'-or
         $workpointHandoff.status-ne'within_tolerance'-or
         $workpointHandoff.qualification-ne'workpoint_bunch_screening_authorized'){
        throw 'Qualified N=1 workpoint does not match this K/y condition.'
      }
    }else{
      $failureStage='n1_workpoint'
      $workpointId=$stamp+'__sim__simion__mrtof-condition-n1-workpoint'
      $workpointArgs=@{
      AcceleratorComponentContractPath=$frozenOaComponentContract;AcceleratorGeometryProfileId=$oaGeometryProfileId
      NativeCorridorBankRunPath=$nativeBank
      GeometryReviewRunPath=$geometryRun;MirrorRunPath=$mirrorRun;StripeRunPath=$stripeRun
      AcceleratorProviderReceiptPath=$acceleratorReceipt;NativeSystemRuntimeBundlePath=$nativeBundle
      CompositionPlanPath=$CompositionPlanPath;LocalScopePath=$LocalScopePath
      AcceleratorSourceYOffsetMm=$sourceYOffset;AcceleratorYAnchorMm=$acceleratorY
      RetainBaselineGuiWorkbench=$true;ContractPath=$conditionContract;RunId=$workpointId
      }
      $workpointArgs.WorkspaceRoot=$workspaceRoot;$workpointArgs.ArtifactRoot=$artifactRoot
      $workpointArgs.NativeFamilyManifest=$nativeFamilyManifest
      if($workpointResumeArguments.Count-eq3){
      $workpointArgs.InitialWorkpointManifest=(Resolve-Path -LiteralPath $WorkpointResumeInitialManifest).Path
      $workpointArgs.ResumeParentCheckpoint=(Resolve-Path -LiteralPath $WorkpointResumeParentCheckpoint).Path
      $workpointArgs.ResumeSuccessfulChildManifest=(Resolve-Path -LiteralPath $WorkpointResumeSuccessfulChildManifest).Path
      }else{
      $workpointArgs.ContinuationRunManifest=$continuationManifest
      }
      $workpointArgs.PythonExe=$python;if($SimionExe){$workpointArgs.SimionExe=$SimionExe}
      if(-not$ConditionWorkpointStatePath){throw 'Workpoint Store handoff path is missing.'}
      Write-RunJson -Path $ConditionWorkpointStatePath -Depth 100 -Value ([ordered]@{
        schema_version=1;role='mrtof_native_condition_workpoint_handoff';workpoint_arguments=$workpointArgs
        conditionContract=$conditionContract;frozenOaComponentContract=$frozenOaComponentContract
        oaGeometryProfileId=$oaGeometryProfileId;stripeManifest=$stripeManifest;stripeRun=$stripeRun
        slowEnergy=$slowEnergy;providerManifest=$providerManifest;acceleratorReceipt=$acceleratorReceipt
        provider=$provider;sourceYOffset=$sourceYOffset;conditionSourceDefinition=$conditionSourceDefinition
        nativeBank=$nativeBank;nativeBundle=$nativeBundle
        geometryRun=$geometryRun;mirrorRun=$mirrorRun;safeExitManifest=$safeExitManifest;safeExitRun=$safeExitRun
        coverageManifest=$coverageManifest;continuationManifest=$continuationManifest
        CompositionPlanPath=$CompositionPlanPath;LocalScopePath=$LocalScopePath
      })
      return
    }

    $failureStage='workpoint_assessment'
    $assessmentId=$stamp+'__sim__simion__mrtof-condition-assessment'
    $assessmentArgs=@{
      AcceleratorComponentContractPath=$frozenOaComponentContract;AcceleratorGeometryProfileId=$oaGeometryProfileId
      QualifiedWorkpointRunPath=$workpointRun;GeometryReviewRunPath=$geometryRun
      MirrorRunPath=$mirrorRun;StripeRunPath=$stripeRun;AcceleratorProviderReceiptPath=$acceleratorReceipt
      NativeCorridorBankRunPath=$nativeBank;NativeSystemRuntimeBundlePath=$nativeBundle
      SourceDefinitionPath=$conditionSourceDefinition;AcceleratorYAnchorMm=$acceleratorY
      CompositionPlanPath=$CompositionPlanPath;LocalScopePath=$LocalScopePath
      ContractPath=$conditionContract;RunId=$assessmentId
    }
    $assessmentArgs.WorkspaceRoot=$workspaceRoot;$assessmentArgs.ArtifactRoot=$artifactRoot
    $assessmentArgs.NativeFamilyManifest=$nativeFamilyManifest
    $assessmentArgs.PythonExe=$python;if($SimionExe){$assessmentArgs.SimionExe=$SimionExe}
    if(-not$ConditionAssessmentStatePath){throw 'Workpoint assessment Store handoff path is missing.'}
    Write-RunJson -Path $ConditionAssessmentStatePath -Depth 100 -Value ([ordered]@{
      schema_version=1;role='mrtof_condition_assessment_handoff';assessment_arguments=$assessmentArgs
      providerManifest=$providerManifest;acceleratorReceipt=$acceleratorReceipt;provider=$provider
      slowEnergy=$slowEnergy;sourceYOffset=$sourceYOffset;k=$k;acceleratorY=$acceleratorY
      stripeManifest=$stripeManifest;safeExitManifest=$safeExitManifest;safeExitRun=$safeExitRun;coverageManifest=$coverageManifest
      continuationManifest=$continuationManifest;workpointManifest=$workpointManifest
    })
    return
  }
  }
  $failureStage='publish'
  Write-RunJson -Path $package.summary -Depth 20 -Value ([ordered]@{
    schema_version=1;role='mr_condition_summary';status='success'
    workflow_outcome=[string]$assessmentSummary.workflow_outcome;K=$k;accelerator_y_mm=$acceleratorY
    provider_run_manifest=$providerManifest;provider_runtime_receipt=$acceleratorReceipt
    provider_release_slow_energy_per_charge_v=$slowEnergy
    provider_required_source_y_offset_mm=$sourceYOffset
    provider_exit_energy_acceptance=$provider.exit_energy_acceptance
    stripe_run_manifest=$stripeManifest;accelerator_safe_exit_run_manifest=$safeExitManifest
    accelerator_safe_exit_run_directory=$safeExitRun
    coverage_run_manifest=$coverageManifest;continuation_run_manifest=$continuationManifest
    workpoint_run_manifest=$workpointManifest;assessment_run_manifest=$assessmentManifest
  })
}catch{
  Write-RunJson -Path $package.summary -Depth 20 -Value ([ordered]@{
    schema_version=1;role='mr_condition_summary';status='failed'
    failure_stage=$failureStage;reason=$_.Exception.Message
  })
  throw
}
