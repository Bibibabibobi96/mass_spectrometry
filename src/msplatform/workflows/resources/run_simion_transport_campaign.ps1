[CmdletBinding(DefaultParameterSetName = 'One')]
param(
  [Parameter(Mandatory = $true)]
  [string]$CampaignPath,
  [Parameter(Mandatory = $true, ParameterSetName = 'One')]
  [Parameter(Mandatory = $true, ParameterSetName = 'Diff')]
  [string]$ExperimentId,
  [Parameter(Mandatory = $true, ParameterSetName = 'All')]
  [switch]$All,
  [Parameter(Mandatory = $true, ParameterSetName = 'Status')]
  [switch]$Status,
  [Parameter(Mandatory = $true, ParameterSetName = 'Diff')]
  [string]$SemanticDiffAgainst,
  [switch]$DryRun,
  [string]$DryRunOutput = '',
  [string]$RepoRoot = '',
  [string]$WorkspaceRoot = '',
  [string]$ArtifactRootPath = '',
  [string]$PythonExe = '',
  [string]$SimionExe = '',
  [string]$HistoricalWorkspaceRoot = '',
  [string]$ResolvedRuntimeProfilePath = '',
  [string]$StoreWorkerRequest=''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$script:campaignFailed=$false
$python = if ($PythonExe) {[IO.Path]::GetFullPath($PythonExe)} elseif ($env:SIMULATION_PYTHON_EXE) {[IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE)} else {throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required'}
$packageRootText=& $python -I -B -c 'from importlib.resources import files;print(files("msplatform"))'
if($LASTEXITCODE-ne0){throw 'Installed msplatform package is unavailable.'}
$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$repo=if($RepoRoot){[IO.Path]::GetFullPath($RepoRoot)}else{Split-Path -Parent $packageRoot}
$storeRequest=if($StoreWorkerRequest){Get-Content -LiteralPath $StoreWorkerRequest -Raw -Encoding UTF8|ConvertFrom-Json}else{
  @{role='rf_store_campaign_request';source_root=$repo;workspace=$WorkspaceRoot;artifact_root=''}
}
if($storeRequest.role-cne'rf_store_campaign_request'){throw 'RF Store campaign request differs.'}
. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')

function Get-AnalysisPreflight {
  param([string]$Python,[string]$Repository,[string]$Workspace,[string]$Campaign)
  $storeArguments=if($StoreWorkerRequest){@('--artifact-store-root',$storeRequest.artifact_root)}else{@()}
  $json=@(& $Python -m msplatform.workflows.rf_campaign_analysis `
    --campaign-preflight $Campaign --repo-root $Repository --workspace-root $Workspace @storeArguments)
  if($LASTEXITCODE-ne 0){throw 'Campaign analysis preflight failed.'}
  return ($json-join "`n")|ConvertFrom-Json
}

function Invoke-StoreAnalysisLifecycle {
  param([object]$Plan,[object]$Preflight,[string]$Repository,[string]$Workspace,[string]$Python)
  if([string]$Plan.status-eq'COMPLETE'){
    Write-Host "MULTIPOLE_CAMPAIGN_ANALYSIS=COMPLETE RUN=$([string]$Plan.analysis_run_id)";return
  }
  if([string]$Plan.status-eq'PENDING'){
    Write-Host "MULTIPOLE_CAMPAIGN_ANALYSIS=PENDING RUN=$([string]$Plan.analysis_run_id)";return
  }
  if([string]$Plan.status-eq'FAILED'){throw "Campaign analysis is failed closed: $($Plan.reason)"}
  if([string]$Plan.status-ne'READY'){throw "Unknown campaign analysis state: $($Plan.status)"}
  $request=$storeRequest
  $directory=Join-Path ([IO.Path]::GetTempPath()) ('rf-campaign-analysis-'+[guid]::NewGuid())
  New-Item -ItemType Directory -Path $directory|Out-Null
  try{
    $planPath=Join-Path $directory 'plan.json';$preflightPath=Join-Path $directory 'preflight.json'
    Write-RunJson -Path $planPath -Value $Plan -Depth 64
    Write-RunJson -Path $preflightPath -Value $Preflight -Depth 64
    & $Python -m msplatform.workflows.rf_native_transport campaign-analysis `
      --workspace $request.workspace --execution-environment $request.execution_environment `
      --environment-profile $request.environment_profile --artifact-root $request.artifact_root `
      -PlanPath $planPath -PreflightPath $preflightPath -RunId ([string]$Plan.analysis_run_id)
    if($LASTEXITCODE-ne0){throw "Campaign analysis failed: $($Plan.analysis_run_id)"}
  }finally{Remove-Item -LiteralPath $directory -Recurse -Force -ErrorAction SilentlyContinue}
}

$workspaceSupport = Join-Path $packageRoot 'execution/resources/workspace_paths.ps1'
. $workspaceSupport
$pathArguments = @{SourceRoot = $repo; Python = $python}
if ($ArtifactRootPath) {$pathArguments.ArtifactRoot = $ArtifactRootPath}
elseif ($WorkspaceRoot) {$pathArguments.ArtifactRoot = Join-Path ([IO.Path]::GetFullPath($WorkspaceRoot)) 'artifacts'}
$workspacePaths = Resolve-WorkspacePaths @pathArguments
$workspace = Split-Path -Parent $workspacePaths.artifact_root
# Pure input location uses the same project API as resolution/status/analysis.
# This grants no output, cleanup, solver or external-code permission.
Push-Location $repo
try {
  $resolvedInput=@(& $python -B -c 'from pathlib import Path; import sys; from msplatform.workflows.rf_runtime_profiles import resolve_campaign_path; print(resolve_campaign_path(Path(sys.argv[1]), Path(sys.argv[2])))' $repo $CampaignPath)
  if($LASTEXITCODE-ne0){throw 'Campaign input path could not be resolved.'}
  $candidate=($resolvedInput-join "`n").Trim()
} finally {Pop-Location}
$campaignReadGuard=[IO.File]::Open($candidate,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
try {
$campaign = Get-Content -LiteralPath $candidate -Raw -Encoding UTF8 | ConvertFrom-Json
if ([int]$campaign.schema_version -ne 7 -or
  [string]$campaign.role -ne 'multipole_transport_experiment_campaign') {
  throw 'Campaign identity differs.'
}
$python = if ($PythonExe) {[IO.Path]::GetFullPath($PythonExe)} elseif ($env:SIMULATION_PYTHON_EXE) {[IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE)} else {throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required'}
if ($PSCmdlet.ParameterSetName -eq 'Status') {
  $storeArguments=if($StoreWorkerRequest){@('--artifact-store-root',$storeRequest.artifact_root)}else{@()}
  & $python -m msplatform.workflows.rf_campaign_status --repo-root $repo --campaign $candidate --workspace-root $workspace @storeArguments
  if ($LASTEXITCODE -ne 0) {throw 'Campaign status verification failed.'}
  $preflight=Get-AnalysisPreflight $python $repo $workspace $candidate
  foreach($plan in @($preflight.analyses)){
    $display=if([string]$plan.status-eq'COMPLETE'){'COMPLETE'}elseif([string]$plan.status-eq'FAILED'){'FAILED'}else{'PENDING'}
    Write-Host ('MULTIPOLE_CAMPAIGN_ANALYSIS_STATUS={0} CAPABILITY={1} RUN={2} REASON={3}' -f `
      $display,[string]$plan.capability_id,[string]$plan.analysis_run_id,[string]$plan.reason)
  }
  return
}
if ($PSCmdlet.ParameterSetName -eq 'Diff') {
  & $python -m msplatform.workflows.rf_runtime_profiles --repo-root $repo `
    --campaign-path $candidate --semantic-diff-experiment-ids $ExperimentId $SemanticDiffAgainst
  if ($LASTEXITCODE -ne 0) {throw 'Campaign semantic diff could not resolve both experiments.'}
  return
}
$selected = if ($PSCmdlet.ParameterSetName -eq 'All') {@($campaign.experiments)} else {
  @($campaign.experiments | Where-Object {[string]$_.experiment_id -eq $ExperimentId})
}
if (@($selected).Count -eq 0) {throw "Campaign experiment is missing: $ExperimentId"}
if ($PSCmdlet.ParameterSetName -eq 'One' -and @($selected).Count -ne 1) {
  throw "Campaign experiment identity is not unique: $ExperimentId"
}

$preflight=Get-AnalysisPreflight $python $repo $workspace $candidate
foreach($plan in @($preflight.analyses)){
  if([string]$plan.status-eq'FAILED'){throw "Campaign analysis is failed closed: $($plan.reason)"}
}
$resolved = @()
$boundCampaignSha=if($ResolvedRuntimeProfilePath){(Get-FileHash -LiteralPath $candidate -Algorithm SHA256).Hash}else{$null}
try {
  foreach ($experiment in $selected) {
    $snapshot = Join-Path ([IO.Path]::GetTempPath()) ('multipole_campaign_preflight_{0}.json' -f [guid]::NewGuid())
    if($ResolvedRuntimeProfilePath){
      if($selected.Count-ne1){throw 'A compiled runtime binds exactly one campaign experiment.'}
      Copy-Item -LiteralPath $ResolvedRuntimeProfilePath -Destination $snapshot
    }else{
    & $python -m msplatform.workflows.rf_runtime_profiles --repo-root $repo `
      --project-id ([string]$experiment.project_id) --campaign-path $candidate `
      --experiment-id ([string]$experiment.experiment_id) --output $snapshot
    if ($LASTEXITCODE -ne 0) {throw "Campaign preflight failed: $($experiment.experiment_id)"}
    }
    $profile = Get-Content -LiteralPath $snapshot -Raw -Encoding UTF8 | ConvertFrom-Json
    if($ResolvedRuntimeProfilePath-and[string]$profile.campaign.sha256-ine$boundCampaignSha){throw 'Compiled runtime campaign binding differs.'}
    $scope = $profile.engineering_budget.inline_contract.pilot_authorization.scope
    if ([string]$profile.project_id -ne [string]$experiment.project_id -or
      [string]$profile.runtime_profile_id -ne [string]$experiment.experiment_id -or
      [string]$scope.authorized_run_id -ne [string]$experiment.authorized_run_id -or
      (@($scope.allowed_solvers)-join ',')-cne[string]$experiment.solver) {
      throw "Campaign preflight identity differs: $($experiment.experiment_id)"
    }
    $resolved += [pscustomobject]@{experiment=$experiment;snapshot=$snapshot;profile=$profile}
  }

  if(-not$DryRun-and-not$StoreWorkerRequest){throw 'Campaign execution requires the Python ArtifactStore entry.'}
  if ($DryRun -and -not [string]::IsNullOrWhiteSpace($DryRunOutput)) {
    $dryRunPath = [IO.Path]::GetFullPath($DryRunOutput)
    $dryRunParent = Split-Path -Parent $dryRunPath
    if (-not (Test-Path -LiteralPath $dryRunParent -PathType Container)) {
      throw "DryRunOutput parent directory is missing: $dryRunParent"
    }
    [ordered]@{
      schema_version = 1
      role = 'multipole_campaign_resolved_execution_plan'
      campaign_path = $candidate
      campaign_id = [string]$campaign.campaign_id
      experiments = @($resolved | ForEach-Object { $_.profile })
    } | ConvertTo-Json -Depth 100 | Set-Content -LiteralPath $dryRunPath -Encoding UTF8
  }

  foreach ($item in $resolved) {
    $experiment = $item.experiment
    if ($DryRun) {
      $caseSet = if ([string]$experiment.solver-eq'comsol') {"comsol_stage_$($experiment.stop_stage)"} elseif ($experiment.PSObject.Properties.Name -contains 'case_set' -and
        -not [string]::IsNullOrWhiteSpace([string]$experiment.case_set)) {
        [string]$experiment.case_set
      } else {
        'primary_and_zero_axial_control'
      }
      Write-Host ('MULTIPOLE_CAMPAIGN=DRY_RUN CAMPAIGN={0} EXPERIMENT={1} RUN={2} CASE_SET={3}' -f `
        [string]$campaign.campaign_id,[string]$experiment.experiment_id,
        [string]$experiment.authorized_run_id,$caseSet)
      continue
    }
    Write-Host ('MULTIPOLE_CAMPAIGN=START CAMPAIGN={0} EXPERIMENT={1} RUN={2}' -f `
      [string]$campaign.campaign_id,[string]$experiment.experiment_id,[string]$experiment.authorized_run_id)
    $solver=[string]$experiment.solver
    $storeArguments=@("finite-$solver",'--workspace',$storeRequest.workspace,
      '--execution-environment',$storeRequest.execution_environment,'--environment-profile',$storeRequest.environment_profile,
      '--artifact-root',$storeRequest.artifact_root,'-ResolvedRuntimeProfilePath',$item.snapshot,
      '-RunId',[string]$experiment.authorized_run_id,'-PythonExe',$python)
    if ($SimionExe-and$solver-eq'simion') {$storeArguments+=@('-SimionExe',$SimionExe)}
    if ($HistoricalWorkspaceRoot-and$solver-eq'simion') {$storeArguments+=@('-HistoricalWorkspaceRoot',$HistoricalWorkspaceRoot)}
    & $python -m msplatform.workflows.rf_native_transport @storeArguments
    if($LASTEXITCODE-ne0){throw "Campaign experiment failed: $($experiment.experiment_id)"}
    Write-Host ('MULTIPOLE_CAMPAIGN=PASS CAMPAIGN={0} EXPERIMENT={1}' -f `
      [string]$campaign.campaign_id,[string]$experiment.experiment_id)
    $preflight=Get-AnalysisPreflight $python $repo $workspace $candidate
    foreach($plan in @($preflight.analyses)){
      Invoke-StoreAnalysisLifecycle $plan $preflight $repo $workspace $python
    }
  }
} finally {
  foreach ($item in $resolved) {Remove-Item -LiteralPath $item.snapshot -Force -ErrorAction SilentlyContinue}
}

Write-Host ('MULTIPOLE_CAMPAIGN=COMPLETE CAMPAIGN={0} EXPERIMENTS={1}' -f `
  [string]$campaign.campaign_id,$resolved.Count)
} catch {Write-Error $_;$script:campaignFailed=$true} finally {$campaignReadGuard.Dispose()}
if($script:campaignFailed){exit 1}
