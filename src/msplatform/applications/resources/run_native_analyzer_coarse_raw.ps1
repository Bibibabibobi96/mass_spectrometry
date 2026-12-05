[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$AcceleratorComponentContractPath,
  [Parameter(Mandatory)][string]$AcceleratorGeometryProfileId,
  [Parameter(Mandatory)][string]$WorkspaceRoot,
  [Parameter(Mandatory)][string]$ArtifactRoot,
  [Parameter(Mandatory)][string]$StoreRoot,
  [Parameter(Mandatory)][string]$PythonExe,
  [string]$ContractPath='',
  [string]$RunId='',
  [string]$SimionExe='',
  [string]$PackagePath='',
  [string]$PreparedIdentityPath='',
  [string]$PreparedGemPath=''
)

Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$projectId='multi_reflection_tof'
$workspaceRoot=(Resolve-Path -LiteralPath $WorkspaceRoot).Path
$artifactRoot=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ArtifactRoot)
$storeRoot=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($StoreRoot)
$python=[IO.Path]::GetFullPath($PythonExe)
$simion=if($SimionExe){[IO.Path]::GetFullPath($SimionExe)}else{Join-Path $env:ProgramFiles 'SIMION-2020\simion.exe'}
$packageRootText=& $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if($LASTEXITCODE-ne0){throw 'Installed msplatform package is unavailable.'}
$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$simionResources=Join-Path $packageRoot 'adapters/simion/resources'
$repoRoot=$workspaceRoot
$contract=if($ContractPath){[IO.Path]::GetFullPath($ContractPath)}else{Join-Path $packageRoot 'components\multi_reflection_tof\config\mr_physical_model_v2.json'}
if(-not$RunId){$RunId=(Get-Date -Format 'yyyyMMdd_HHmmss')+'__build__simion__mrtof-symmetric-coarse-raw'}
. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')
$pathContext=Resolve-WorkspacePaths -SourceRoot $workspaceRoot -ArtifactRoot $artifactRoot -Python $python
$executionResources=Join-Path $packageRoot 'execution/resources'
$hostContext=@{workspace=$workspaceRoot;python_executable=$python;host_state_path=[string]$pathContext.host_resource_state_path;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}

if(-not$PackagePath){
  $arguments=@('-I','-B','-m','msplatform.applications.pa_family_worker','--action','run-coarse-raw',
    '--store-root',$storeRoot,'--workspace-root',$workspaceRoot,'--artifact-root',$artifactRoot,
    '--python-exe',$python,'--powershell-exe',(Get-Process -Id $PID).Path,
    '--host-state-path',[string]$pathContext.host_resource_state_path,
    '--policy-path',(Join-Path $executionResources 'host_resource_policy.json'),
    '--execution-root',(Join-Path $workspaceRoot 'artifacts\platform\execution_aliases'),
    '--accelerator-contract',$AcceleratorComponentContractPath,
    '--accelerator-profile-id',$AcceleratorGeometryProfileId,'--run-id',$RunId,
    '--simion-exe',$simion,'--contract',$contract)
  & $python @arguments
  if($LASTEXITCODE-ne0){throw 'Managed coarse-raw Store stage failed.'}
  return
}

. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
. (Join-Path $simionResources 'short_pa_path_support.ps1')
$package=Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8|ConvertFrom-Json
$runConfig=[string]$package.run_config;$summary=[string]$package.summary;$resultDir=[string]$package.result_dir
$identity=[IO.Path]::GetFullPath($PreparedIdentityPath);$gem=[IO.Path]::GetFullPath($PreparedGemPath)
foreach($path in @($identity,$gem,$AcceleratorComponentContractPath,$contract,$simion)){
  if(-not(Test-Path -LiteralPath $path -PathType Leaf)){throw "Required coarse-raw input is missing: $path"}
}

function Invoke-RootPython([string[]]$Arguments){
  $lines=@(& $python -I -B @Arguments)
  if($LASTEXITCODE-ne0){throw "Python stage failed: $($Arguments-join' ')"}
  return $lines
}
function Invoke-StoreProbe([string]$Identity,[string]$Names){
  return ((@(Invoke-RootPython @('-m','msplatform.applications.pa_family_worker','--action','store-probe','--store-root',$storeRoot,'--identity',$Identity,'--filenames',$Names))-join"`n")|ConvertFrom-Json -Depth 40)
}
function Invoke-StorePublish([string]$Identity,[string]$Names,[string]$Source,[string]$Evidence,[string]$PinReason){
  return ((@(Invoke-RootPython @('-m','msplatform.applications.pa_family_worker','--action','store-publish','--store-root',$storeRoot,'--identity',$Identity,'--filenames',$Names,'--source-directory',$Source,'--verification-evidence',$Evidence,'--pin-reason',$PinReason))-join"`n")|ConvertFrom-Json -Depth 40)
}
function Copy-StoreMembers([string]$Identity,[string]$Names,[string]$Destination){
  return ((@(Invoke-RootPython @('-m','msplatform.applications.pa_family_worker','--action','store-materialize','--store-root',$storeRoot,'--identity',$Identity,'--filenames',$Names,'--destination-directory',$Destination))-join"`n")|ConvertFrom-Json -Depth 40)
}
function Get-MemberInventorySha([string]$Directory,[string]$Names){
  $code='import json,sys;from msplatform.adapters.simion.pa_family_records import pa_family_inventory;from msplatform.io.file_identity import canonical_json_sha256;print(canonical_json_sha256(pa_family_inventory(sys.argv[1],sys.argv[2].split(","))))'
  return [string](Invoke-RootPython @('-c',$code,$Directory,$Names))
}
function Write-NativeReopenEvidence([string]$CacheKey,[string]$InventorySha,[string]$Verifier,[string]$Log,[string]$Output){
  Write-RunJson -Path $Output -Depth 10 -Value ([ordered]@{
    schema_version=1;role='simion_pa_family_verification';status='pass';cache_key=$CacheKey;inventory_sha256=$InventorySha
    solver_release='SIMION 2020';verifier_path=$Verifier;verifier_sha256=(Get-FileHash -LiteralPath $Verifier -Algorithm SHA256).Hash
    verification_output_path=$Log;verification_output_sha256=(Get-FileHash -LiteralPath $Log -Algorithm SHA256).Hash
  })
}

$lease=$null
try{
  $probe=Invoke-StoreProbe $identity 'mrtof_analyzer.pa#'
  $plan=Get-Content -LiteralPath $identity -Raw -Encoding UTF8|ConvertFrom-Json -Depth 20
  $fallbackIdentity=Join-Path $resultDir 'global_fallback_identity.json'
  Write-RunJson -Path $fallbackIdentity -Depth 20 -Value ([ordered]@{
    geometry=[ordered]@{role='mrtof_symmetric_global_collision_fallback';source_coarse_raw_cache_key=[string]$probe.cache_key;grid_shape=@($plan.geometry.grid_shape)}
    gem=[ordered]@{source='published_symmetric_coarse_raw_geometry'}
    basis_namespace=[ordered]@{artifact_role='low_priority_collision_geometry_only__native_corridor_is_field_authority'}
    mesh=[ordered]@{mm_per_gu=@($plan.mesh.mm_per_gu)};grid_phase=$plan.grid_phase;surface='none';simion_identity=$plan.simion_identity
    refine_policy=[ordered]@{operation='byte_identical_standalone_name_copy';refine_performed=$false}
    builder_identity=[ordered]@{short_pa_path_support_sha256=(Get-FileHash -LiteralPath (Join-Path $simionResources 'short_pa_path_support.ps1') -Algorithm SHA256).Hash}
  })
  $fallbackProbe=Invoke-StoreProbe $fallbackIdentity 'mrtof_analyzer_global_fallback.pa'
  $verifyLog=Join-Path $resultDir 'coarse_raw_verify.log';$evidence=Join-Path $resultDir 'coarse_raw_verification.json'
  if($probe.disposition-eq'hit'){
    $publication=$probe
  }elseif($probe.disposition-eq'miss'){
    $rawBuild=Join-Path $resultDir 'coarse_raw_build';New-Item -ItemType Directory -Path $rawBuild|Out-Null
    $raw=Join-Path $rawBuild 'mrtof_analyzer.pa#'
    $lease=Enter-HostExecutionLease -Role SIMION -Stage prepare -RunId $RunId
    & (Join-Path $simionResources 'run_gem2pa.ps1') -SimionExe $simion -GemPath $gem -OutputPaPath $raw
    Exit-HostExecutionLease -Lease $lease -Outcome success -RunId $RunId;$lease=$null
    $shape=@($plan.geometry.grid_shape);$verifier=Join-Path $simionResources 'verify_native_analyzer_coarse_raw.lua'
    New-Item -ItemType File -Force -Path $verifyLog|Out-Null
    $lease=Enter-HostExecutionLease -Role SIMION -Stage prepare -RunId $RunId
    & $simion --nogui --noprompt lua $verifier $raw $shape[0] $shape[1] $shape[2] 2>&1|Tee-Object -LiteralPath $verifyLog|Out-Host
    if($LASTEXITCODE-ne0){throw 'Coarse raw verification failed.'}
    Exit-HostExecutionLease -Lease $lease -Outcome success -RunId $RunId;$lease=$null
    Write-NativeReopenEvidence ([string]$probe.cache_key) (Get-MemberInventorySha $rawBuild 'mrtof_analyzer.pa#') $verifier $verifyLog $evidence
    $publication=Invoke-StorePublish $identity 'mrtof_analyzer.pa#' $rawBuild $evidence 'MR-TOF symmetric full-domain 1 mm boundary source'
  }else{throw "Coarse raw cache is not usable: $($probe.detail)"}
  $rawMaterialized=Copy-StoreMembers $identity 'mrtof_analyzer.pa#' (Join-Path $resultDir 'coarse_raw_input')
  $rawGeneration=Join-Path ([string]$rawMaterialized.destination_directory) 'mrtof_analyzer.pa#'
  $rawRecord=@($rawMaterialized.files|Where-Object name -CEQ 'mrtof_analyzer.pa#')
  if($rawRecord.Count-ne1){throw 'Published coarse raw manifest has no unique raw member.'}
  $fallbackVerifyLog=Join-Path $resultDir 'global_fallback_verify.log';$fallbackEvidence=Join-Path $resultDir 'global_fallback_verification.json'
  if($fallbackProbe.disposition-eq'hit'){
    $fallbackPublication=$fallbackProbe
  }elseif($fallbackProbe.disposition-eq'miss'){
    $fallbackBuild=Join-Path $resultDir 'global_fallback_build';New-Item -ItemType Directory -Path $fallbackBuild|Out-Null
    $fallbackPa=Join-Path $fallbackBuild 'mrtof_analyzer_global_fallback.pa'
    New-ShortPaCopy -Source $rawGeneration -Destination $fallbackPa -ExpectedBytes ([int64]$rawRecord[0].bytes) -ExpectedSha256 ([string]$rawRecord[0].sha256)|Out-Null
    Publish-ShortPaCopyDestination -Path $fallbackPa|Out-Null
    $shape=@($plan.geometry.grid_shape);$verifier=Join-Path $simionResources 'verify_native_analyzer_coarse_raw.lua'
    New-Item -ItemType File -Force -Path $fallbackVerifyLog|Out-Null
    $lease=Enter-HostExecutionLease -Role SIMION -Stage prepare -RunId $RunId
    & $simion --nogui --noprompt lua $verifier $fallbackPa $shape[0] $shape[1] $shape[2] 2>&1|Tee-Object -LiteralPath $fallbackVerifyLog|Out-Host
    if($LASTEXITCODE-ne0){throw 'Global collision fallback verification failed.'}
    Exit-HostExecutionLease -Lease $lease -Outcome success -RunId $RunId;$lease=$null
    Write-NativeReopenEvidence ([string]$fallbackProbe.cache_key) (Get-MemberInventorySha $fallbackBuild 'mrtof_analyzer_global_fallback.pa') $verifier $fallbackVerifyLog $fallbackEvidence
    $fallbackPublication=Invoke-StorePublish $fallbackIdentity 'mrtof_analyzer_global_fallback.pa' $fallbackBuild $fallbackEvidence 'MR-TOF symmetric full-domain 1 mm collision fallback'
  }else{throw "Global fallback cache is not usable: $($fallbackProbe.detail)"}
  $publicationPath=Join-Path $resultDir 'pa_family_cache_publication.json';Write-RunJson -Path $publicationPath -Depth 30 -Value $publication
  $fallbackPublicationPath=Join-Path $resultDir 'global_fallback_cache_publication.json';Write-RunJson -Path $fallbackPublicationPath -Depth 30 -Value $fallbackPublication
  Write-RunJson -Path $summary -Depth 10 -Value ([ordered]@{
    schema_version=1;role='mrtof_symmetric_coarse_raw';status='success';cache_key=[string]$publication.cache_key
    generation_sha256=[string]$publication.generation_sha256;reused=($probe.disposition-eq'hit')
    global_fallback_cache_key=[string]$fallbackPublication.cache_key;global_fallback_generation_sha256=[string]$fallbackPublication.generation_sha256
    global_fallback_role='low_priority_collision_geometry_only'
  })
  Write-Host "MRTOF_SYMMETRIC_COARSE_RAW=PASS RUN_ID=$RunId CACHE_KEY=$($publication.cache_key)"
}catch{
  Write-RunJson -Path $summary -Depth 10 -Value ([ordered]@{schema_version=1;role='mrtof_symmetric_coarse_raw';status='failed';failure_stage='build_or_publish';failure_reason=$_.Exception.Message})
  throw
}finally{
  if($null-ne$lease){Exit-HostExecutionLease -Lease $lease -Outcome failed -RunId $RunId}
}
