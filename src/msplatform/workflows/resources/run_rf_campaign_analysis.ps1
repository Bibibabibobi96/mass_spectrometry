param(
  [Parameter(Mandatory=$true)][string]$PlanPath,
  [Parameter(Mandatory=$true)][string]$PreflightPath,
  [Parameter(Mandatory=$true)][string]$StoreWorkerRequest
)
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'rf_store_worker.ps1')
$storeRequest=Read-RfStoreWorkerRequest -Path $StoreWorkerRequest
$repoRoot=[string]$storeRequest.package.path_context.source_root
$python=[string]$storeRequest.package.path_context.python_executable
if(-not$python){$python=$storeRequest.package.path_context.python}
. (Join-Path $repoRoot 'msplatform/execution/resources/run_artifact_support.ps1')
$plan=Get-Content -LiteralPath $PlanPath -Raw -Encoding UTF8|ConvertFrom-Json
$preflight=Get-Content -LiteralPath $PreflightPath -Raw -Encoding UTF8|ConvertFrom-Json
if([string]$plan.status-ne'READY'){throw "Campaign analysis is not ready: $($plan.status)"}
$plotModule='msplatform.applications.rf_exit_diagnostic'
if([string]$plan.consumer.plot_module-ne$plotModule){throw 'Campaign exit diagnostic owner differs from the installed application.'}
$package=New-RfStoreWorkerPackage -Request $storeRequest
try{
  $outputs=[ordered]@{}
  foreach($property in $plan.fixed_output_roles.PSObject.Properties){
    $path=[IO.Path]::GetFullPath((Join-Path $package.run_dir ([string]$property.Value)))
    if(-not$path.StartsWith($package.result_dir+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)){
      throw "Analysis output escapes results: $($property.Name)"
    }
    $outputs[$property.Name]=$path
  }
  $inputs=[ordered]@{
    campaign=Copy-VerifiedRunInput -Source ([string]$preflight.campaign_path) -Destination (Join-Path $package.input_dir 'campaign.json')
    analysis_capability_catalog=Copy-VerifiedRunInput -Source ([string]$preflight.catalog_path) -Destination (Join-Path $package.input_dir 'analysis_capabilities.json')
  }
  foreach($property in $plan.consumer.PSObject.Properties){
    $source=Join-Path $repoRoot ('msplatform\'+([string]$property.Value-replace'\.','\')+'.py')
    $inputs[$property.Name]=Copy-VerifiedRunInput -Source $source -Destination (Join-Path $package.input_dir ("$($property.Name).py"))
  }
  $analysisArgs=@('-m',[string]$plan.consumer.analysis_module)
  $plotArgs=@('-m',$plotModule)
  for($index=0;$index-lt@($plan.sources).Count;$index+=1){
    $source=@($plan.sources)[$index];$number=$index+1;$label=[string]$source.experiment_id
    $manifest=Copy-VerifiedRunInput -Source ([string]$source.run_manifest_path) -Destination (Join-Path $package.input_dir ("source_{0:D3}_run_manifest.json"-f$number))
    $figure=Copy-VerifiedRunInput -Source ([string]$source.figure_manifest_path) -Destination (Join-Path $package.input_dir ("source_{0:D3}_figure_manifest.json"-f$number))
    $state=Copy-VerifiedRunInput -Source ([string]$source.state_path) -Destination (Join-Path $package.input_dir ("source_{0:D3}_state.csv"-f$number))
    if((Get-FileHash -LiteralPath $state -Algorithm SHA256).Hash-cne[string]$source.state_sha256){throw "Frozen source state SHA-256 differs: $label"}
    $inputs[("source_{0:D3}_run_manifest"-f$number)]=$manifest
    $inputs[("source_{0:D3}_figure_manifest"-f$number)]=$figure
    $inputs[("source_{0:D3}_state"-f$number)]=$state
    $analysisArgs+=@('--series',$label,$manifest)
    $plotArgs+=@('--series',("{0}={1}={2}"-f$label,$state,$source.run_id))
  }
  $analysisArgs+=@('--baseline-label',[string]$plan.baseline_experiment_id,'--output',$outputs.metrics,'--markdown',$outputs.report)
  $plotArgs+=@('--output',$outputs.figure,'--manifest',$outputs.figure_manifest,'--title',[string]$plan.fixed_settings.title,
    '--purpose',[string]$plan.fixed_settings.purpose,'--bin-count',[string]$plan.parameters.bin_count,
    '--dpi',[string]$plan.parameters.dpi,'--repo-root',$repoRoot)
  $config=Get-Content -LiteralPath $package.run_config -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $config.inputs=$inputs
  $config.inputs.execution_request=$storeRequest.package.execution_request
  $config.inputs.store_worker_request=$StoreWorkerRequest
  $config.parameters=[ordered]@{lifecycle_stage='analysis';campaign_id=[string]$preflight.campaign_id;
    capability_id=[string]$plan.capability_id;baseline_experiment_id=[string]$plan.baseline_experiment_id;
    experiment_ids=@($plan.experiment_ids);analysis_parameters=$plan.parameters;claim_class=[string]$plan.claim_class}
  $config.provenance=[ordered]@{campaign_sha256=[string]$preflight.campaign_sha256;
    analysis_capability_catalog_sha256=[string]$preflight.catalog_sha256}
  Write-RunJson -Path $package.run_config -Depth 12 -Value $config
  Push-Location $repoRoot
  try{
    & $python @analysisArgs;if($LASTEXITCODE-ne0){throw 'Campaign metrics analysis failed.'}
    & $python @plotArgs;if($LASTEXITCODE-ne0){throw 'Campaign exit-state comparison plot failed.'}
  }finally{Pop-Location}
  $summary=[ordered]@{schema_version=1;role='multipole_campaign_analysis_summary';status='success';
    project_id=[string]$plan.project_id;campaign_id=[string]$preflight.campaign_id;capability_id=[string]$plan.capability_id;
    claim_class=[string]$plan.claim_class;source_run_count=@($plan.sources).Count;baseline_experiment_id=[string]$plan.baseline_experiment_id}
  Write-RunJson -Path $package.summary -Depth 8 -Value $summary
  Write-RfStoreWorkerCompletion -Request $storeRequest -Status success -Summary $summary `
    -OutputPaths @($package.summary)+@($outputs.Values) -RequiredOutputPaths @($package.summary)+@($outputs.Values) `
    -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped $true
}catch{
  $failure=$_
  $summary=@{schema_version=1;role='multipole_campaign_analysis_summary';status='failed';failure_reason=$failure.Exception.Message}
  Write-RfStoreWorkerCompletion -Request $storeRequest -Status failed -Summary $summary `
    -OutputPaths @((Get-ChildItem -LiteralPath $package.result_dir,$package.log_dir -File -ErrorAction SilentlyContinue|ForEach-Object FullName)) `
    -RequiredOutputPaths @() -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped $true -OriginalFailure $failure
  throw
}
Write-Host "MULTIPOLE_CAMPAIGN_ANALYSIS=COMPLETE RUN=$($storeRequest.run_id)"
