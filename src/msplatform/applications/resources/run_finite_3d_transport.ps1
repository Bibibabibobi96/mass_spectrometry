[CmdletBinding(DefaultParameterSetName="Profile")]
param(
  [Parameter(Mandatory=$true,ParameterSetName="Run")][string]$ProjectId,
  [Parameter(Mandatory=$true,ParameterSetName="Run")][Parameter(Mandatory=$true,ParameterSetName="Profile")][string]$RuntimeProfileId,
  [Parameter(Mandatory=$true,ParameterSetName="Run")][string]$DesignProfileId,
  [Parameter(Mandatory=$true,ParameterSetName="Run")][string]$ParticleSourcePath,
  [Parameter(Mandatory=$true,ParameterSetName="Run")][Parameter(ParameterSetName="Analyze")][string]$EngineeringBudgetPath,
  [string]$EvidenceContractPath='',
  [string]$RunId='',
  [string]$PythonExe='',
  [ValidateRange(1,9)][int]$MeshAutoLevel=6,
  [double]$WorkingRegionMaximumElementSizeMm=[double]::NaN,
  [double]$MinimumElementSizeMm=[double]::NaN,
  [ValidateRange(4,10000)][int]$RfStepsPerPeriod=80,
  [ValidateRange(0.001,1000000)][double]$MaximumTimeUs=80.0,
  [ValidateSet('compact','qualification','solver_review')][string]$RetentionClass='compact',
  [string]$RetentionReason='',
  [string]$SourceFamilyPath='',
  [string]$OperatingPointId='',
  [ValidateSet('transport','mesh_build')][string]$StopStage='transport',
  [string]$ResolvedRuntimeProfilePath='',
  [Parameter(Mandatory=$true)][string]$StoreWorkerRequest,
  [Parameter(Mandatory,ParameterSetName='Analyze')][switch]$AnalyzeOnly,
  [Parameter(ParameterSetName='Analyze')][switch]$ReextractFromModel,
  [Parameter(Mandatory,ParameterSetName='Analyze')][string]$ParentManifestPath,
  [string]$ResultPath='',
  [string]$ArtifactRootPath=''
)

Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
if($AnalyzeOnly-and[string]::IsNullOrWhiteSpace($EngineeringBudgetPath)){throw 'AnalyzeOnly requires an explicit EngineeringBudgetPath for its new analysis payload; parent native commitment is not a fallback.'}
$initialPythonPath=$env:PYTHONPATH
$python=if($PythonExe){[IO.Path]::GetFullPath($PythonExe)}elseif($env:SIMULATION_PYTHON_EXE){[IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE)}else{throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required'}
$packageRootText=& $python -I -B -c 'from importlib.resources import files;print(files("msplatform"))'
if($LASTEXITCODE-ne0){throw 'Installed msplatform package is unavailable.'}
$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$repoRoot=Split-Path -Parent $packageRoot
$executionResources=Join-Path $packageRoot 'execution/resources'
. (Join-Path $executionResources 'workspace_paths.ps1')
. (Join-Path $executionResources 'run_artifact_support.ps1')
. (Join-Path $PSScriptRoot '../../execution/resources/rf_store_worker.ps1')
$storeRequest=Read-RfStoreWorkerRequest -Path $StoreWorkerRequest
$package=New-RfStoreWorkerPackage -Request $storeRequest
$ResultPath=[string]$storeRequest.result_path
$pathContext=$storeRequest.package.path_context
$workspacePaths=$pathContext
$workspaceRoot=[string]$pathContext.workspace
$hostState=[string]$pathContext.host_resource_state_path
$hostContext=@{workspace=$workspaceRoot;python_executable=$python;host_state_path=$hostState;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}
$projectArtifactRoot=$null
if(-not$AnalyzeOnly){. (Join-Path $PSScriptRoot '../../adapters/comsol/launcher/rf_mesh_report.ps1')}
if(-not [double]::IsNaN($WorkingRegionMaximumElementSizeMm) -and $WorkingRegionMaximumElementSizeMm-le 0){
  throw 'WorkingRegionMaximumElementSizeMm must be positive when supplied.'
}
. (Join-Path $executionResources 'resource_process_support.ps1')
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext

function Close-FiniteComsolStage {
  param([Collections.IDictionary]$State)
  if($null-eq$State.host_lease){return}
  $lease=$State.host_lease
  try{$actual=Exit-HostResourceStage -Lease $lease -PassThru}catch{$State.writer_unknown=$true;throw}
  if(-not$lease.inherited-and($null-eq$actual-or$actual.status-cne'released'-or$actual.token-cne$lease.token)){
    $State.writer_unknown=$true;throw 'COMSOL host release is unconfirmed.'
  }
  if($lease.inherited-and$null-ne$actual){$State.writer_unknown=$true;throw 'Inherited COMSOL stage returned an invented release.'}
  if($State.Contains('analysis_operations')-and$State.analysis_operations.Count){
    $State.analysis_host_release=@{host_release=@{inherited=[bool]$lease.inherited;token=[string]$lease.token;result=$actual;error=$null}}
  }
  $State.host_lease=$null
}

function Get-FiniteComsolWriterCompletion {
  param([Collections.IDictionary]$State,[string]$RunId)
  if(-not$State.native_attempted){return @{operations=@();resource_releases=@()}}
  if($null-eq$State.wrapper_observation){throw 'COMSOL wrapper process completion is unknown.'}
  $receipt=Get-Content -LiteralPath $State.launcher_receipt -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  if($receipt.schema_version-ne1-or$receipt.role-cne'comsol_launcher_completion'-or$receipt.run_id-cne$RunId){throw 'COMSOL launcher receipt identity differs.'}
  if($null-ne$receipt.host_release.error){throw "COMSOL host release failed: $($receipt.host_release.error)"}
  if($receipt.operations-isnot[array]){throw 'COMSOL launcher operations are not an array.'}
  $operations=@(@{operation_id='comsol-wrapper';observation=$State.wrapper_observation;resource_release_id='comsol'})
  $operations+=@($receipt.operations|ForEach-Object{
    @{operation_id=('comsol-'+$_.operation_id);observation=$_.observation;resource_release_id='comsol'}
  })
  $releases=[Collections.Generic.List[object]]::new()
  Add-RfStoreResourceRelease -ResourceReleases $releases -ReleaseId 'comsol' -Receipt @{host_release=$receipt.host_release}
  $completion=@{operations=$operations;resource_releases=@($releases.ToArray())}
  return $completion
}

function Publish-FiniteComsolReleaseMapping {
  param([Collections.IDictionary]$Mapping,[string]$Status)
  # A stopped failure can still own the original saved solution and its exact mapping.
  $rawSaved=$false
  if(Test-Path -LiteralPath $Mapping.report -PathType Leaf){
    $text=Get-Content -LiteralPath $Mapping.report -Raw -Encoding UTF8
    $rawSaved=$text-cmatch'(?m)^CHECKPOINT=PRIMARY_PARTICLE_CASE_COMPLETE\r?$'-and
      $text-cmatch'(?m)^CHECKPOINT=CONTROL_PARTICLE_CASE_COMPLETE\r?$'-and
      $text-cmatch'(?m)^TIMING_PERSIST_SECONDS=[0-9.eE+\-]+ RAW_SOLUTION_PERSISTED=true\r?$'
  }
  if(-not$rawSaved){
    if($Status-ceq'success'){throw 'Finite COMSOL transport did not prove its original raw solution.'}
    return
  }
  if(-not(Test-Path -LiteralPath $Mapping.model -PathType Leaf)-or
     -not(Test-Path -LiteralPath $Mapping.private -PathType Leaf)){
    throw 'Finite COMSOL stopped raw solution lacks its original model or release mapping.'
  }
  $convert='import sys;from pathlib import Path;from msplatform.io.comsol_finite_observations import publish_release_mapping_wire;publish_release_mapping_wire(Path(sys.argv[1]),Path(sys.argv[2]))'
  Invoke-RunToolRootContext -RepoRoot $Mapping.code_root -Operation {
    & $Mapping.python -B -c $convert $Mapping.private $Mapping.target
    if($LASTEXITCODE-ne0){throw 'Finite COMSOL typed release mapping publication failed.'}
  }
  Remove-Item -LiteralPath $Mapping.private -Force
  return [string]$Mapping.target
}

function Write-FiniteComsolCompletion {
  param([Collections.IDictionary]$Context,[Collections.IDictionary]$State,[string]$RunId,
    [string]$Status,[Collections.IDictionary]$Summary,[string[]]$Outputs=@(),[string[]]$Required=@(),$OriginalFailure=$null)
  if(-not$Summary.Contains('execution_status')){$Summary.execution_status=$Status}
  if(-not$Summary.Contains('data_validity')){$Summary.data_validity=if($Status-eq'success'){'valid'}else{'unknown'}}
  if(-not$Summary.Contains('scientific_result')){$Summary.scientific_result=if($Summary.Contains('qualification_status')){$Summary.qualification_status}else{'NOT_EVALUATED'}}
  $Summary.phase_timings_seconds=$State.phase_timings
  $Summary.total_elapsed_seconds=$State.timer.Elapsed.TotalSeconds
  if($State.Contains('saved_extraction')){$Summary.saved_solution_extraction=$State.saved_extraction}
  try{
    if($State.writer_unknown){throw 'COMSOL host release is unconfirmed; preserve its original resources.'}
    $completion=Get-FiniteComsolWriterCompletion -State $State -RunId $RunId
    Close-FiniteComsolStage -State $State
    if($State.Contains('analysis_operations')-and$State.analysis_operations.Count){
      $completion.operations=@($completion.operations)+@($State.analysis_operations.ToArray())
      $releases=[Collections.Generic.List[object]]::new()
      foreach($item in $completion.resource_releases){$releases.Add($item)}
      Add-RfStoreResourceRelease -ResourceReleases $releases -ReleaseId 'analysis-python' -Receipt $State.analysis_host_release
      $completion.resource_releases=@($releases.ToArray())
    }
    if($State.Contains('release_mapping')-and$State.native_attempted){
      $Mapping=$State.release_mapping
      $WriterCompletion=$completion
      if(-not@($WriterCompletion.operations|Where-Object operation_id -CEQ 'comsol-wrapper').Count){
        throw 'Finite COMSOL release mapping requires an observed native wrapper.'
      }
      $verify='import json,sys;from msplatform.contracts.native_process_receipt import validate_writer_completion;d=json.load(sys.stdin);ops=d["operations"];validate_writer_completion(writers_stopped=True,expected_operation_ids=tuple(item["operation_id"] for item in ops),operations=ops,resource_releases=d["resource_releases"],powershell_owner=True,require_process_identity=True)'
      Invoke-RunToolRootContext -RepoRoot $Mapping.code_root -Operation {
        $WriterCompletion|ConvertTo-Json -Compress -Depth 100|& $Mapping.python -B -c $verify
        if($LASTEXITCODE-ne0){throw 'Finite COMSOL release mapping writer completion is unconfirmed.'}
      }
    }
    # Private wires may remain on a fast failure. Their exact paths are
    # disposable only after native completion was proved, never native evidence.
    if($State.Contains('private_wire_paths')){
      foreach($wire in $State.private_wire_paths){Remove-Item -LiteralPath $wire -Force -ErrorAction SilentlyContinue}
    }
  }
  catch{
    $State.writer_unknown=$true
    $Summary.secondary_errors=@($_.Exception.Message)
    $Summary.execution_status='writer_completion_unknown';$Summary.recovery_action='inspect_writer_completion'
    $Summary.failure_reason=if($null-ne$OriginalFailure){$OriginalFailure.Exception.Message}else{$_.Exception.Message}
    throw
  }
  if($State.Contains('release_mapping')){
    try{
      $mapping=Publish-FiniteComsolReleaseMapping -Mapping $State.release_mapping -Status $Status
      if($mapping){$Outputs+=@($mapping);$Required+=@($mapping)}
    }catch{
      if($null-eq$OriginalFailure){throw}
      $OriginalFailure.Exception.Data['release_mapping_error']=$_.Exception.Message
    }
  }
  $State.finalization_started=$true
  Write-RfStoreWorkerCompletion -Request $Context -Status $Status -Summary $Summary -OutputPaths $Outputs `
    -RequiredOutputPaths $Required -WriterCompletion $completion -WritersStopped $true -OriginalFailure $OriginalFailure
}



function Add-FiniteComsolRuntimeMember {
  param($Members,[string]$Relative,[IO.FileInfo]$Source,[switch]$Verify)
  if($Members.ContainsKey($Relative)){
    $selected=$Members[$Relative]
    if($selected.path-cne$Relative-or$selected.source-cne$Source.FullName){
      throw "Finite COMSOL runtime sources collide at: $Relative"
    }
    if($Verify){$selected.verify=$true}
    return
  }
  $Members.Add($Relative,[ordered]@{path=$Relative;source=$Source.FullName;bytes=[int64]$Source.Length;verify=[bool]$Verify})
}

function Get-FiniteComsolRuntimeMembers {
  param([string[]]$AdditionalPaths=@())
  $members=[Collections.Generic.Dictionary[string,object]]::new([StringComparer]::OrdinalIgnoreCase)
  Get-ChildItem -LiteralPath $packageRoot -Recurse -File|Where-Object{
    $_.Extension -in @('.py','.json','.ps1','.m','.lua')
  }|ForEach-Object{
    $relative='src/msplatform/'+[IO.Path]::GetRelativePath($packageRoot,$_.FullName).Replace('\','/')
    Add-FiniteComsolRuntimeMember -Members $members -Relative $relative -Source $_
  }
  foreach($relative in $AdditionalPaths){
    $source=Get-Item -LiteralPath (Join-Path $packageRoot ($relative -replace '^src/msplatform/?',''))
    Add-FiniteComsolRuntimeMember -Members $members -Relative $relative -Source $source -Verify
  }
  $members.Values|Sort-Object { $_.source }
}

function Copy-FiniteComsolRuntime {
  param([string]$InputDir,[object[]]$Members)
  $codeRoot=Join-Path $InputDir 'code'
  foreach($member in $Members){
    $destination=Join-Path $codeRoot $member.path
    if($member.verify){
      Copy-VerifiedRunInput -Source $member.source -Destination $destination|Out-Null
    }else{
      New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destination)|Out-Null
      Copy-Item -LiteralPath $member.source -Destination $destination
    }
    if((Get-Item -LiteralPath $destination).Length-ne$member.bytes){
      throw "Finite COMSOL runtime member length changed after inventory: $($member.path)"
    }
  }
  $codeInventory=Join-Path $inputDir 'code_inventory.json'
  $resolvedCodeRoot=(Resolve-Path -LiteralPath $codeRoot).Path
  $inventory=@(foreach($member in $Members){
    $destination=Join-Path $resolvedCodeRoot $member.path
    [ordered]@{path=$member.path;sha256=(Get-FileHash -LiteralPath $destination -Algorithm SHA256).Hash}
  })
  [ordered]@{schema_version=1;role='frozen_code_inventory';files=$inventory}|
    ConvertTo-Json -Depth 5|Set-Content -LiteralPath $codeInventory -Encoding UTF8

  # Reuse the frozen-package verifier: neither installed core nor missing resources
  # may supply a dependency absent from this exact recorded source closure.
  . (Join-Path $codeRoot 'src/msplatform/execution/resources/frozen_python_package.ps1')
  $frozenPackage=[pscustomobject]@{
    code_root=$resolvedCodeRoot
    package_roots=@(Get-RunPythonImportRoots -RepoRoot $codeRoot)
    files=@($inventory|ForEach-Object{[pscustomobject]@{
      relative_path=$_.path;path=(Join-Path $codeRoot $_.path);sha256=$_.sha256
    }})
  }
  if(-not(Test-Path -LiteralPath (Join-Path $codeRoot 'src/msplatform/__init__.py') -PathType Leaf)){
    throw 'Canonical scientific core is absent from the new frozen runtime.'
  }
  $coreModules=@($inventory|Where-Object{$_.path-like'src/msplatform/*.py'}|ForEach-Object{
    ([string]$_.path).Substring(4).Replace('/','.').Replace('.__init__.py','').Replace('.py','')
  })
  Assert-FrozenPythonPackage -Package $frozenPackage
  . (Get-FrozenPythonPackageFile -Package $frozenPackage -RelativePath 'src/msplatform/execution/resources/frozen_python_package.ps1')
  # Bound Win32 command-line size without dropping any required module probe.
  for($moduleOffset=0;$moduleOffset-lt$coreModules.Count;$moduleOffset+=100){
    $moduleEnd=[Math]::Min($moduleOffset+99,$coreModules.Count-1)
    Invoke-IsolatedFrozenPythonModule -Python $python -Package $frozenPackage -Module msplatform `
      -Arguments @('--help') -RequiredModuleNames @($coreModules[$moduleOffset..$moduleEnd]) -ForbiddenRoots @($repoRoot) -ProbeOnly|Out-Null
  }

  return @{code_root=$codeRoot;inventory_path=$codeInventory;files=$inventory}
}
function Invoke-FiniteComsolAnalysis {
  param([Collections.IDictionary]$OwnerContext,[Collections.IDictionary]$OwnerState,
    [string]$RunId,[string]$ProjectId,[string]$DesignProfileId,[string]$Python,
    [string]$RepoRoot,[string]$CodeRoot,[string]$Resolved,[string]$Numerics,
    [string]$ParticleSource,[string]$SourceMetadata,[string]$Events,[string]$PrimaryState,[string]$ControlState,[string]$Evidence,
    [string]$AxialTopology,[string]$ResolvedHash,[string]$ResultDir,[string]$Summary,
    [string[]]$NativeOutputs=@(),[string[]]$Required=@(),[pscustomobject]$AnalysisLimits=$null,[switch]$RecordedCsv)
  $workerPackage=$OwnerContext;$workerState=$OwnerState
  $workerState.phase='analysis';$analysisStart=$workerState.timer.Elapsed.TotalSeconds;$workerState.analysis_started_at=$analysisStart
  Write-Output "MULTIPOLE_COMSOL_WORKFLOW_RESULT=$($workerPackage.result_path)"
  # This local binding invokes the existing public observer; it owns no loop,
  # scheduler or process registry. Normal transport preserves its original call.
  $invokePython={
    param([string]$Name,[string[]]$Arguments)
    if($null-eq$AnalysisLimits){& $python @Arguments;return [int]$LASTEXITCODE}
    Invoke-FiniteComsolAnalysisProcess -Name $Name -Arguments $Arguments -RunDirectory $workerPackage.run_directory `
      -CodeRoot $codeRoot -Python $python -AnalysisLimits $AnalysisLimits -State $workerState
  }
  $metrics=Join-Path $ResultDir 'finite_3d_transport_metrics.json'
  $pairedMetrics=Join-Path $ResultDir 'paired_axial_drive_metrics.json'
  $evaluation=Join-Path $ResultDir 'evidence_evaluation.json'
  $exitStatePlot=Join-Path $ResultDir 'exit_state_diagnostics.png'
  $exitStatePlotManifest=Join-Path $ResultDir 'exit_state_diagnostics.json'
  Push-Location $codeRoot
  try{
    $env:PYTHONPATH=(@(Get-RunPythonImportRoots -RepoRoot $codeRoot)-join[IO.Path]::PathSeparator)
    $metricArguments=@('-B','-m','msplatform.applications.rf_transport_analysis',
      '--events',$events,'--primary-state',$primaryState,'--control-state',$controlState,'--particle-source',$ParticleSource,
      '--particle-source-metadata',$SourceMetadata,'--resolved-design',$resolved,'--numerics',$numerics,'--output',$metrics)
    if($RecordedCsv){$metricArguments+='--recorded-csv'}
    $exit=& $invokePython 'metrics' $metricArguments
    if($exit-ne 0){throw 'Python COMSOL transport metrics analysis failed.'}
  }finally{Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue;Pop-Location}
  if(-not(Test-Path -LiteralPath $metrics -PathType Leaf)){
    throw 'Python COMSOL transport metrics did not create finite_3d_transport_metrics.json.'}
  Push-Location $codeRoot
  try{
    $env:PYTHONPATH=(@(Get-RunPythonImportRoots -RepoRoot $codeRoot)-join[IO.Path]::PathSeparator)
    $exitStatePlotLabel=$ProjectId.Replace('_',' ')
    $exit=& $invokePython 'exit_plot' @('-B','-m','msplatform.applications.rf_exit_diagnostic',
      '--series',"$exitStatePlotLabel=$primaryState=$RunId",'--output',$exitStatePlot,'--manifest',$exitStatePlotManifest,
      '--title',"$exitStatePlotLabel exit-state diagnostic",'--purpose','Regular single-run multipole exit-state diagnostic',
      '--allow-no-exit','--repo-root',$repoRoot)
    if($exit-ne 0){throw 'COMSOL exit-state diagnostic plot failed.'}
  }finally{Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue;Pop-Location}
  $exitStatePlotDocument=Get-Content -LiteralPath $exitStatePlotManifest -Raw -Encoding UTF8|ConvertFrom-Json
  $exitStatePlotStatus=[string]$exitStatePlotDocument.status
  $exitStatePlotReason=$exitStatePlotDocument.reason
  if($exitStatePlotStatus-eq'created'){
    if(-not(Test-Path -LiteralPath $exitStatePlot -PathType Leaf)){throw 'Created exit-state diagnostic PNG is missing.'}
  }elseif($exitStatePlotStatus-eq'not_applicable'){
    if([string]::IsNullOrWhiteSpace([string]$exitStatePlotReason)-or$null-ne$exitStatePlotDocument.figure-or
      (Test-Path -LiteralPath $exitStatePlot -PathType Leaf)){throw 'Invalid not-applicable exit-state diagnostic.'}
  }else{throw 'Exit-state diagnostic manifest has an unsupported status.'}
  if($axialTopology-ne'none'){
  Push-Location $codeRoot
    try{
      $env:PYTHONPATH=(@(Get-RunPythonImportRoots -RepoRoot $codeRoot)-join[IO.Path]::PathSeparator)
      $pairedArgs=@('-B','-m','msplatform.analysis.rf_axial_acceleration',
        '--accelerated-state',$primaryState,'--control-state',$controlState,'--resolved-contract',$resolved,'--output',$pairedMetrics)
      if([IO.Path]::GetExtension($primaryState)-ieq'.parquet'-and[IO.Path]::GetExtension($controlState)-ieq'.parquet'){
        $pairedArgs+=@('--state-format','rf_transport_parquet_v1')
      }
      $exit=& $invokePython 'paired' $pairedArgs
      if($exit-ne 0){throw 'COMSOL paired axial-drive metrics analysis failed.'}
    }finally{Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue;Pop-Location}
  }
  $qualification='UNQUALIFIED';$scientificFailedChecks=@()
  if($evidence){
    $evidenceDocument=Get-Content -LiteralPath $evidence -Raw -Encoding UTF8|ConvertFrom-Json
    $evidenceMetrics=if([string]$evidenceDocument.evaluation-eq'axial_drop_vs_zero_drop'){
      if($axialTopology-eq'none'){throw 'Axial-drop evidence requires an axial-drive design profile.'}
      $pairedMetrics
    }else{$metrics}
    Push-Location $codeRoot
    try{
      $env:PYTHONPATH=(@(Get-RunPythonImportRoots -RepoRoot $codeRoot)-join[IO.Path]::PathSeparator)
      $evidenceExit=& $invokePython 'evidence' @('-B','-m','msplatform.applications.rf_transport_evidence',
        '--metrics',$evidenceMetrics,'--evidence',$evidence,'--project-id',$ProjectId,'--design-profile-id',$DesignProfileId,'--output',$evaluation)
    }finally{Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue;Pop-Location}
    if(-not(Test-Path -LiteralPath $evaluation -PathType Leaf)){throw 'COMSOL evidence evaluation did not create its decision.'}
    $decision=Get-Content -LiteralPath $evaluation -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    if($decision.role-cne'multipole_transport_evidence_evaluation'-or$decision.project_id-cne$ProjectId-or
       $decision.design_profile_id-cne$DesignProfileId-or$decision.checks-isnot[Collections.IDictionary]-or
       @($decision.checks.Values|Where-Object{$_-isnot[bool]}).Count){throw 'COMSOL evidence decision identity or checks are invalid.'}
    if($evidenceExit-eq1-and$decision.status-ceq'FAIL'){
      $scientificFailedChecks=@($decision.checks.Keys|Where-Object{-not$decision.checks[$_]}|Sort-Object)
      if(-not$scientificFailedChecks.Count){throw 'COMSOL FAIL decision has no failed check.'}
      $qualification='FAIL'
    }elseif($evidenceExit-eq0-and$decision.status-ceq'PASS'){$qualification='PASS'}
    else{throw 'COMSOL evidence evaluation process/status mismatch.'}
  }
  $result=Get-Content -LiteralPath $metrics -Raw -Encoding UTF8|ConvertFrom-Json
  $primary=$result.cases.PSObject.Properties[[string]$result.primary_case_id].Value
  $control=$result.cases.PSObject.Properties[[string]$result.control_case_id].Value
  [ordered]@{schema_version=1;role='multipole_finite_3d_transport_summary';status='success';
    qualification_status=$qualification;project_id=$ProjectId;design_profile_id=$DesignProfileId;
    parent_resolved_design_sha256=$resolvedHash;primary_transmission=$primary.transmission_fraction;
    control_transmission=$control.transmission_fraction;model_level='L3';
    exit_state_plot_status=$exitStatePlotStatus;exit_state_plot_reason=$exitStatePlotReason}|
    ConvertTo-Json -Depth 5|Set-Content -LiteralPath $summary -Encoding UTF8
  $outputs=@($metrics,$exitStatePlot,$exitStatePlotManifest,$summary)+@($NativeOutputs)
  if(Test-Path -LiteralPath $pairedMetrics){$outputs+=$pairedMetrics}
  if(Test-Path -LiteralPath $evaluation){$outputs+=$evaluation}
  $outputs=@($outputs|Where-Object{Test-Path -LiteralPath $_ -PathType Leaf})
  $workerState.phase_timings.analysis=$workerState.timer.Elapsed.TotalSeconds-$analysisStart
  $summaryDocument=Get-Content -LiteralPath $summary -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $status='success';$scientificError=$null
  if($scientificFailedChecks.Count){
    $status='failed'
    $reason='Scientific evidence FAIL: '+($scientificFailedChecks-join', ')
    $summaryDocument.execution_status='completed';$summaryDocument.data_validity='valid';$summaryDocument.scientific_result='FAIL'
    $summaryDocument.failure_stage='scientific_evaluation';$summaryDocument.failure_reason=$reason
    $summaryDocument.scientific_failed_checks=$scientificFailedChecks
    $summaryDocument.recovery_action='inspect_negative_result_or_start_explicit_new_study'
    $scientificError=[Management.Automation.ErrorRecord]::new([InvalidOperationException]::new($reason),
      'ScientificEvidenceThresholdsNotMet',[Management.Automation.ErrorCategory]::InvalidResult,$evaluation)
  }
  $null=Write-FiniteComsolCompletion -Context $storeRequest -State $workerState -RunId $RunId -Status $status -Summary $summaryDocument -Outputs $outputs -Required $Required -OriginalFailure $scientificError
  if($null-ne$scientificError){throw $scientificError}
  Write-Output "MULTIPOLE_COMSOL_RESOLVED=PASS PROJECT=$ProjectId PROFILE=$DesignProfileId RUN_ID=$RunId PARENT_SHA256=$resolvedHash QUALIFICATION=$qualification"
}

function Get-FiniteComsolAnalysisSource {
  param([string]$ManifestPath,[string]$Python,[string]$RepoRoot,[switch]$ReextractFromModel)
  $code=@'
import json,re,sys
from pathlib import Path
from msplatform.execution.retention import file_record
from msplatform.io.manifest_records import require_completed_terminal_publication
from msplatform.contracts.stage_wire import request_stage_action
from msplatform.io.file_identity import file_sha256
def frozen_matlab_prefix(inventory):
    # Select only a declared, already verified inventory; never search a checkout.
    # Incomplete current evidence cannot fall through to a legacy closure.
    prefixes=('src/msplatform/backends/comsol/matlab/', 'src/msplatform/adapters/comsol/matlab/')
    entries=inventory.get('files')
    if not isinstance(entries,list):raise ValueError('frozen COMSOL code inventory files are missing')
    selected={prefix for prefix in prefixes for entry in entries
              if isinstance(entry,dict) and isinstance(entry.get('path'),str) and entry['path'].startswith(prefix)}
    if len(selected)!=1:raise ValueError('frozen COMSOL code inventory layout is missing or mixed')
    return selected.pop()

def admit(path,reextract,allow_cold=True,require_native_payload=True):
    path=path.resolve(strict=True);root=path.parent
    require_completed_terminal_publication(path)
    owner=json.loads(path.read_text(encoding='utf-8-sig'))
    if path.name!='run_manifest.json' or owner.get('schema_version') not in (1,2) or owner.get('role')!='simulation_run_manifest':
        raise ValueError('analysis parent requires its actual run_manifest.json')
    if owner.get('status') not in ('success','failed') or owner.get('project')!='rf_multipole_ion_optics':
        raise ValueError('analysis parent must be a sealed RF success/failed owner')
    def verify_small(record,expected=None):
        p=Path(record['path']).resolve(strict=True)
        if expected is not None and p!=expected:raise ValueError('parent bound path differs')
        if p.stat().st_size!=record['bytes'] or file_sha256(p).upper()!=record['sha256'].upper():raise ValueError('parent small identity differs')
        return p
    config_path=verify_small(owner['run_config'],root/'run_config.json')
    config=json.loads(config_path.read_text(encoding='utf-8-sig'))
    cold_child=config.get('mode')=='finite_comsol_analysis' and config.get('parameters',{}).get('reextract_from_model') is True
    if config.get('project')!=owner['project'] or config.get('run_id')!=root.name:
        raise ValueError('analysis parent identity differs')
    if not cold_child and (config.get('mode')!='resolved_design_transport' or config.get('role')!='multipole_resolved_comsol_run_config'):
        raise ValueError('analysis parent is not the frozen finite COMSOL transport owner')
    if not cold_child and config.get('parameters',{}).get('stop_stage')!='transport':raise ValueError('analysis requires transport exports, not a field/mesh-only run')
    def bound_output(name):
        target=(root/name).resolve();matches=[r for r in owner['outputs'] if Path(r.get('path','')).resolve()==target]
        if len(matches)!=1:raise ValueError('parent output is absent or ambiguous: '+name)
        r=matches[0]
        if not target.is_file() or target.stat().st_size!=r['bytes']:raise ValueError('parent export stat differs: '+name)
        return r
    def bound_input(key):
        p=Path(config['inputs'][key]).resolve(strict=True)
        values=[r for r in owner['inputs'].values() if isinstance(r,dict) and Path(r.get('path','')).resolve()==p]
        if not values or any((r.get('bytes'),r.get('sha256'))!=(values[0].get('bytes'),values[0].get('sha256')) for r in values):
            raise ValueError('parent scientific input is unbound: '+key)
        if not p.is_file() or p.stat().st_size!=values[0]['bytes']:raise ValueError('parent input stat differs: '+key)
        return values[0]
    table_format=config.get('parameters',{}).get('transport_table_format')
    if table_format not in (None,'rf_transport_parquet_v1'):
        raise ValueError('COMSOL finite transport table format differs')
    def typed_exports(saved_request=None):
        receipt=json.loads(verify_small(bound_output('results/finite_transport_tables.json')).read_text(encoding='utf-8-sig'))
        names={'events':'particle_events.parquet','trajectories':'trajectory_samples.parquet',
               'primary_canonical':'particle_state__primary.parquet','control_canonical':'particle_state__control.parquet'}
        if ((receipt.get('schema_version'),receipt.get('role'),receipt.get('format'))!=(1,'comsol_finite_transport_tables',table_format)
                or set(receipt['tables'])!=set(names) or set(receipt['wire_paths'])!=set(names)
                or any(Path(row.get('path','')).suffix.lower()=='.csv' for row in owner['outputs'])):
            raise ValueError('COMSOL finite typed publication identity differs')
        wires={'events':'events.csv','trajectories':'trajectories.csv','primary_canonical':'primary_state.csv','control_canonical':'control_state.csv'}
        scratch=Path(receipt['wire_paths']['events']).resolve().parent
        work=Path(config['paths']['artifact_root']).resolve()/'work'
        if (scratch.parent!=work or len(scratch.name)!=32 or any(c not in '0123456789abcdef' for c in scratch.name)
                or scratch.is_relative_to(root) or any(Path(receipt['wire_paths'][key]).resolve()!=scratch/name
                                                       for key,name in wires.items())):
            raise ValueError('COMSOL finite private wire path differs')
        exports={}
        for key,name in names.items():
            manifest_record=bound_output('results/'+name)
            declared=receipt['tables'][key]
            if (Path(declared['path']).resolve(),declared['bytes'],declared['sha256'].upper())!=(
                    Path(manifest_record['path']).resolve(),manifest_record['bytes'],manifest_record['sha256'].upper()):
                raise ValueError('COMSOL finite typed table identity differs: '+key)
            if key!='trajectories':
                verify_small(manifest_record)
            exports[key]=manifest_record
        if saved_request is not None:
            declared=receipt['saved_extraction_request']
            if (Path(declared['path']).resolve(),declared['bytes'],declared['sha256'].upper())!=(
                    Path(saved_request['path']).resolve(),saved_request['bytes'],saved_request['sha256'].upper()):
                raise ValueError('COMSOL finite typed saved request identity differs')
            request=json.loads(verify_small(saved_request).read_text(encoding='utf-8-sig'))
            if {key:Path(value).resolve() for key,value in request['context']['outputs'].items()}!={
                    key:Path(value).resolve() for key,value in receipt['wire_paths'].items()}:
                raise ValueError('COMSOL finite saved request private outputs differ')
        elif 'saved_extraction_request' in receipt:
            raise ValueError('COMSOL finite transport cannot borrow a saved extraction receipt')
        return dict(events=exports['events'],primary_state=exports['primary_canonical'],control_state=exports['control_canonical'])
    def frozen_entrypoint(inventory):
        request_document=json.loads(verify_small(bound_input('execution_request')).read_text(encoding='utf-8-sig'))
        _,prepared=request_stage_action(request_document)
        entry=prepared.get('entrypoint')
        if prepared.get('owner_kind')!='powershell' or not isinstance(entry,dict):
            raise ValueError('parent lacks its original PowerShell entrypoint')
        source=verify_small(entry)
        relative=source.relative_to(root/'inputs/code').as_posix()
        # Compare bound frozen records only. Never invoke a worker in the parent archive.
        historical_worker = 'src/msplatform/workflows/resources/run_finite_3d_transport.ps1'
        managed_workers = ('src/msplatform/adapters/comsol/launcher/run_finite_3d_transport.ps1',
                           'src/msplatform/applications/resources/run_finite_3d_transport.ps1')
        if relative != historical_worker and relative not in managed_workers:
            raise ValueError('parent frozen PowerShell source identity is unsupported')
        if relative in managed_workers and request_document['schema_version'] != 2:
            raise ValueError('current finite worker source requires current managed-stage wire')
        entries=[row for row in inventory['files'] if row['path']==relative]
        if len(entries)!=1 or entries[0]['sha256'].upper()!=entry['sha256'].upper():
            raise ValueError('parent original PowerShell differs from its frozen code inventory')
        return relative,entry
    completion_record=bound_output('results/execution_completion.json')
    completion=json.loads(verify_small(completion_record).read_text(encoding='utf-8-sig'))
    if completion.get('run_id')!=root.name or completion.get('project')!=owner['project']:raise ValueError('parent completion identity differs')
    if cold_child:
        if not allow_cold or reextract:raise ValueError('Cold CSV child can only be reanalyzed, not used as another native model owner')
        original_record=config['provenance']['parent_manifest_record']
        original=verify_small(original_record)
        native=admit(original,True,False,False)
        inventory_record=bound_input('code_inventory')
        inventory=json.loads(verify_small(inventory_record).read_text(encoding='utf-8-sig'))
        matlab_prefix=frozen_matlab_prefix(inventory)
        entry_relative,entry_record=frozen_entrypoint(inventory)
        required_sources=(entry_relative,
                          *(matlab_prefix+name for name in ('reextract_finite_3d_transport.m',
                            'export_finite_3d_particle_outputs.m','validate_finite_extraction_context.m')))
        for relative in required_sources:
            matches=[entry for entry in inventory['files'] if entry['path']==relative]
            frozen_path=root/'inputs/code'/relative
            if len(matches)!=1 or file_sha256(frozen_path).upper()!=matches[0]['sha256'].upper():raise ValueError('Cold child frozen consumer/helper identity differs: '+relative)
        # Reuse only this exact newly published cold-child format, never generic lineage.
        request_record=bound_input('saved_extraction_request')
        request=json.loads(verify_small(request_record).read_text(encoding='utf-8-sig'))
        task_record=bound_input('saved_extraction_task')
        task_text=verify_small(task_record).read_text(encoding='utf-8-sig')
        if 'receipt=reextract_finite_3d_transport(request,fid);' not in task_text or 'receipt.native_solves==0 && ~receipt.parent_model_saved' not in task_text:
            raise ValueError('Cold child frozen task is not the supported saved-solution reader')
        for key, record in (('model_path',native['exports']['model']),('mapping_path',native['exports']['mapping']),('source_path',native['inputs']['particle_source'])):
            if Path(request[key]).resolve()!=Path(record['path']).resolve():raise ValueError('Cold child original native dependency differs: '+key)
        for key in ('multipole_resolved_design','solver_numerics','particle_source_metadata','engineering_budget'):
            record=bound_input(key)
            if (record['bytes'],record['sha256'].upper())!=(native['inputs'][key]['bytes'],native['inputs'][key]['sha256'].upper()):raise ValueError('Cold child frozen science differs: '+key)
        inputs={key:bound_input(key) for key in ('multipole_resolved_design','solver_numerics','particle_source_metadata','engineering_budget')}
        inputs['particle_source']=native['inputs']['particle_source']
        if bool(config['inputs'].get('evidence_contract'))!=('evidence_contract' in native['inputs']):raise ValueError('Cold child evidence authority differs from native parent')
        if config['inputs'].get('evidence_contract'):
            record=bound_input('evidence_contract');expected=native['inputs']['evidence_contract']
            if (record['bytes'],record['sha256'].upper())!=(expected['bytes'],expected['sha256'].upper()):raise ValueError('Cold child frozen evidence differs from native parent')
            inputs['evidence_contract']=record
        report_record=bound_output('logs/comsol_saved_extraction.txt')
        report=verify_small(report_record).read_text(encoding='utf-8-sig')
        if not all(re.search('^'+re.escape(token)+r'\s*$',report,re.M) for token in ('TASK=MULTIPOLE_FINITE_SAVED_EXTRACTION','CHECKPOINT=PARTICLE_EXPORT_COMPLETE','NATIVE_SOLVES=0','PARENT_MODEL_SAVED=false','STATUS=PASS')):
            raise ValueError('SAVED_EXTRACTION_STAGE_EVIDENCE_MISSING: actual completed extraction report required')
        operations=completion.get('writer_completion',{}).get('operations',[])
        if not any(item.get('operation_id')=='comsol-wrapper' and item.get('observation',{}).get('exit_confirmed') is True and item['observation'].get('returncode')==0 for item in operations):
            raise ValueError('SAVED_EXTRACTION_STAGE_EVIDENCE_MISSING: real successful commercial wrapper completion required')
        if table_format:
            exports=typed_exports(request_record)
        else:
            exports={name:bound_output('results/'+filename) for name,filename in (('events','particle_events.csv'),('primary_state','particle_state__primary.csv'),('control_state','particle_state__control.csv'))}
            for name, output in (('events','events'),('primary_state','primary_canonical'),('control_state','control_canonical')):
                if Path(request['context']['outputs'][output]).resolve()!=Path(exports[name]['path']).resolve():raise ValueError('Cold child exported path differs from frozen request')
        return dict(manifest_record=file_record(path),config_record=owner['run_config'],config=config,inputs=inputs,exports=exports,completion=completion,recorded_csv=not table_format,
            stage_evidence=dict(basis='completed_saved_extraction_child_bound_task_report_and_original_native_owner',native_report_record=report_record,task_record=task_record,original_native_stage=native['stage_evidence']),
            ancestor_references=[dict(manifest_record=native['manifest_record'],protected_paths=[record['path'] for record in native['inputs'].values()])],ancestor_completion=native['completion'])
    inputs={name:bound_input(name) for name in ('multipole_resolved_design','solver_numerics','particle_source','particle_source_metadata','engineering_budget')}
    if config['inputs'].get('evidence_contract'):inputs['evidence_contract']=bound_input('evidence_contract')
    report_record=bound_output('logs/comsol_finite_3d_transport.txt')
    report=verify_small(report_record).read_text(encoding='utf-8-sig')
    task_record=bound_input('comsol_task')
    inventory_record=bound_input('code_inventory')
    inventory=json.loads(verify_small(inventory_record).read_text(encoding='utf-8-sig'))
    matlab_prefix=frozen_matlab_prefix(inventory)
    task_relative=matlab_prefix+'solve_finite_3d_transport.m'
    task=verify_small(task_record,root/'inputs/code'/task_relative)
    entries=[entry for entry in inventory['files'] if entry['path']==task_relative]
    if len(entries)!=1 or entries[0]['sha256'].upper()!=task_record['sha256'].upper():raise ValueError('parent frozen producer task differs from its code inventory')
    # Derive only these frozen normal finite producer families; no current defaults.
    compact=re.sub(r'\s+','',task.read_text(encoding='utf-8-sig'))
    case_positions=[compact.find(token) for token in ("solve_particle_case(model,cpt,'on',","solve_particle_case(model,cpt,'zero',")]
    raw_save=compact.find('model.save(modelPath);',max(case_positions))
    if any(pos<0 for pos in case_positions) or case_positions!=sorted(case_positions) or raw_save<case_positions[-1]:
        raise ValueError('TRANSPORT_STAGE_EVIDENCE_MISSING: frozen physical cases/raw-save control sequence unsupported')
    if not re.search(r'^TASK=MULTIPOLE_FINITE_3D_TRANSPORT\s*$',report,re.M):raise ValueError('TRANSPORT_STAGE_EVIDENCE_MISSING: original native task differs')
    statuses=re.findall(r'^STATUS=(PASS|FAIL)\s*$',report,re.M)
    whole_pass=bool(statuses) and statuses[-1]=='PASS' and bool(re.search(r'^MODEL_SAVED=true\s*$',report,re.M))
    raw_complete=all(re.search(pattern,report,re.M) for pattern in (
        r'^CHECKPOINT=PRIMARY_PARTICLE_CASE_COMPLETE\s*$',r'^CHECKPOINT=CONTROL_PARTICLE_CASE_COMPLETE\s*$',
        r'^TIMING_PERSIST_SECONDS=[0-9.eE+\-]+ RAW_SOLUTION_PERSISTED=true\s*$'))
    helper_token='export_finite_3d_particle_outputs(model,source,sourceMetadata,extractionContext,fid);'
    helper_call=compact.find(helper_token)
    helper_record=None
    if helper_call>=0:
        helper_relative=matlab_prefix+'export_finite_3d_particle_outputs.m'
        helper_path=root/'inputs/code'/helper_relative
        helper_entries=[entry for entry in inventory['files'] if entry['path']==helper_relative]
        if len(helper_entries)!=1:raise ValueError('TRANSPORT_STAGE_EVIDENCE_MISSING: frozen export helper absent from inventory')
        helper_record=file_record(helper_path)
        if helper_record['sha256'].upper()!=helper_entries[0]['sha256'].upper():raise ValueError('parent frozen export helper differs from inventory')
        helper=re.sub(r'\s+','',helper_path.read_text(encoding='utf-8-sig'))
        ordered=('writetable(events,eventsPath);','write_canonical_particle_state(pdOn,source,primaryCanonicalStatePath,','write_canonical_particle_state(pdZero,source,controlCanonicalStatePath,')
        points=[helper.find(token) for token in ordered]
        marker=compact.find("fprintf(fid,'CHECKPOINT=PARTICLE_EXPORT_COMPLETE\\n');")
        final_save=compact.rfind('model.save(modelPath);')
        passed_site=compact.rfind("fprintf(fid,'ELECTRODE_COUNT=%d\\nMODEL_SAVED=true\\nSTATUS=PASS\\n'")
        known_export=raw_save<helper_call<final_save<passed_site and all(point>=0 for point in points) and points==sorted(points)
        export_complete=known_export and marker>helper_call and bool(re.search(r'^CHECKPOINT=PARTICLE_EXPORT_COMPLETE\s*$',report,re.M))
    else:
        sequence=('writetable(events,eventsPath);','write_canonical_particle_state(pdOn,source,primaryCanonicalStatePath,','write_canonical_particle_state(pdZero,source,controlCanonicalStatePath,')
        points=[compact.find(token) for token in sequence]
        save=compact.rfind('model.save(modelPath);')
        passed=compact.rfind("fprintf(fid,'ELECTRODE_COUNT=%d\\nMODEL_SAVED=true\\nSTATUS=PASS\\n'")
        known_export=all(point>=0 for point in points) and points==sorted(points) and points[-1]<save<passed
        export_site=compact.find("fprintf(fid,'TIMING_NATIVE_EXPORT_SECONDS=")
        export_complete=(known_export and points[-1]<export_site<passed and raw_complete and all(re.search(pattern,report,re.M) for pattern in (
          r'^TIMING_EXTRACT_SECONDS=[0-9.eE+\-]+ RETAINED_SAMPLES=[0-9]+\s*$',r'^TIMING_NATIVE_EXPORT_SECONDS=[0-9.eE+\-]+\s*$')))
    from msplatform.io.comsol_finite_observations import RELEASE_MAPPING_FORMAT
    mapping_format=config.get('parameters',{}).get('release_mapping_format')
    current_mapping=bool(re.search(r'^RELEASE_MAPPING_WIRE=complete_cohort_v1\s*$',report,re.M))
    if current_mapping and "RELEASE_MAPPING_WIRE=complete_cohort_v1" not in compact:
        raise ValueError('Frozen finite release mapping marker is not produced by its original task')
    if ((current_mapping and mapping_format!=RELEASE_MAPPING_FORMAT) or
            (not current_mapping and mapping_format is not None)):
        raise ValueError('Frozen finite release mapping format differs from the original producer')
    if reextract:
        mapping_name='release_source_mapping.parquet' if current_mapping else 'release_source_mapping.json'
        if "solutionTag=['sol_'label];" not in compact or "datasetTag=['pd_'label'_temp'];" not in compact or "dataset.set('solution',solutionTag);" not in compact:
            raise ValueError('SAVED_SOLUTION_TAG_BINDING_MISSING: original finite solution/dataset names cannot be proven')
        if not (raw_complete or (whole_pass and known_export)):
            raise ValueError('RAW_SOLUTION_STAGE_EVIDENCE_MISSING: both physical cases and original raw save must be proven; do not solve implicitly')
        try:
            if require_native_payload:
                exports={'model':bound_output('results/finite_3d_transport.mph'),'mapping':bound_output('results/'+mapping_name)}
            else:
                exports={}
                for key,name in (('model','results/finite_3d_transport.mph'),('mapping','results/'+mapping_name)):
                    matches=[record for record in owner['outputs'] if Path(record.get('path','')).resolve()==(root/name).resolve()]
                    if len(matches)!=1:raise ValueError('Original extraction dependency record absent: '+key)
                    exports[key]=matches[0]
        except ValueError as error:
            raise ValueError('SAVED_SOLUTION_REEXTRACTION_DEPENDENCY_MISSING: original MPH and complete native release mapping required; '+str(error)) from error
        if require_native_payload:verify_small(exports['mapping']) # No native payload dependency for already exported CSV child.
        if current_mapping:
            exports['mapping']=dict(exports['mapping'],format=RELEASE_MAPPING_FORMAT)
        stage_basis='frozen_producer_two_cases_and_raw_save' if raw_complete else 'frozen_producer_whole_native_PASS_MODEL_SAVED'
    else:
        if not known_export or not (whole_pass or export_complete):
            raise ValueError('TRANSPORT_STAGE_EVIDENCE_MISSING: neither native task PASS/MODEL_SAVED nor proven completed exports; validated saved-solution re-extraction is required, not implicit solve')
        stage_basis='frozen_producer_post_export_record_and_case_completions' if export_complete else 'frozen_producer_whole_native_PASS_MODEL_SAVED_and_bound_exports'
        try:
            if table_format:
                exports=typed_exports()
            else:
                exports={name:bound_output('results/'+filename) for name,filename in (
                    ('events','particle_events.csv'),('primary_state','particle_state__primary.csv'),('control_state','particle_state__control.csv'))}
        except ValueError as error:
            code='TYPED_EXPORTS_INCOMPLETE_REEXTRACTION_REQUIRED' if table_format else 'CSV_EXPORTS_INCOMPLETE_REEXTRACTION_REQUIRED'
            raise ValueError(code+': AnalyzeOnly will not solve or load MPH; '+str(error)) from error
    stage_evidence=dict(native_report_record=report_record,comsol_task_record=task_record,code_inventory_record=inventory_record,basis=stage_basis)
    if helper_record is not None:stage_evidence['export_helper_record']=helper_record
    _entry_relative,entry_record=frozen_entrypoint(inventory)
    stage_evidence['workflow_entrypoint_record']=entry_record
    return dict(manifest_record=file_record(path),config_record=owner['run_config'],config=config,
        inputs=inputs,exports=exports,completion=completion,stage_evidence=stage_evidence,
        recorded_csv=not table_format and not reextract)
print(json.dumps(admit(Path(sys.argv[1]),sys.argv[2]=='1')))
'@
  $text=Invoke-RunToolRootContext -RepoRoot $RepoRoot -Operation {
    & $Python -B -c $code $ManifestPath ([int][bool]$ReextractFromModel)
    if($LASTEXITCODE-ne0){throw 'Finite COMSOL analysis parent admission failed; inspect the exact preceding reason.'}
  }
  return ($text-join"`n")|ConvertFrom-Json -AsHashtable -Depth 100
}

function Get-FiniteComsolPrivateWork {
  param($Package)
  $scratch=[string]$Package.native_work
  if(-not$scratch-or-not[IO.Path]::IsPathFullyQualified($scratch)-or-not(Test-Path -LiteralPath $scratch -PathType Container)){
    throw 'COMSOL finite transport requires ArtifactStore private native work.'
  }
  $null=Assert-ExecutionPathCapacity (Get-ExecutionPathCapacity -RunDirectory $scratch -ExpectedExecutionRelativePaths @(
    'events.csv','trajectories.csv','primary_state.csv','control_state.csv','finite_source_wire.csv',
    'saved_extraction_source_wire.csv','saved_extraction_native_request.json','saved_extraction_release_mapping.json'))
  return $scratch
}
function New-FiniteComsolWirePaths {
  param([string]$Directory)
  $null=New-Item -ItemType Directory -Path $Directory -Force
  return @{events=(Join-Path $Directory 'events.csv');trajectories=(Join-Path $Directory 'trajectories.csv');
    primary_canonical=(Join-Path $Directory 'primary_state.csv');control_canonical=(Join-Path $Directory 'control_state.csv')}
}
function Invoke-FiniteComsolAnalysisProcess {
  param([string]$Name,[string[]]$Arguments,[string]$RunDirectory,[string]$CodeRoot,[string]$Python,$AnalysisLimits,$State)
  if($null-eq$State['host_lease']-or$null-eq$AnalysisLimits){throw 'COMSOL analysis process requires an admitted budget and live lease.'}
  if($null-eq$State['analysis_operations']){$State.analysis_operations=[Collections.Generic.List[object]]::new()}
  if($null-eq$State['analysis_usage_paths']){$State.analysis_usage_paths=[Collections.Generic.List[object]]::new()}
    $usage=Join-Path $RunDirectory ('results/analysis_'+$Name+'_resource_usage.json')
    $stdout=Join-Path $RunDirectory ('logs/analysis_'+$Name+'.stdout.log')
    $stderr=Join-Path $RunDirectory ('logs/analysis_'+$Name+'.stderr.log')
    $State.analysis_usage_paths.Add(@{case_name=('analysis_'+$Name);path=$usage})
    # These closed analysis argv values contain files, normalized repo directory
    # and diagnostic text; preserve spaces/quotes through Start-Process transport.
    $nativeArguments=@($Arguments|ForEach-Object{'"'+([string]$_).Replace('"','\"')+'"'})
    try{
      $meter=@{}
      if($Name-ceq'transport_tables'){$meter=@{TrackedScratch=$State.native_work}}
      $physicalRun=if($State.Contains('artifact_run_dir')){$State.artifact_run_dir}else{$RunDirectory}
      $process=Invoke-ResourceBudgetedProcess -Limits $AnalysisLimits -RunDir $physicalRun -UsagePath $usage @meter `
        -FilePath $python -ArgumentList $nativeArguments -WorkingDirectory $codeRoot `
        -Environment @{PYTHONPATH=(@(Get-RunPythonImportRoots -RepoRoot $codeRoot)-join[IO.Path]::PathSeparator);PYTHONNOUSERSITE='1';PYTHONDONTWRITEBYTECODE='1';SIMULATION_PYTHON_EXE=$python} `
        -RedirectStandardOutput $stdout -RedirectStandardError $stderr
      $observation=@{exit_confirmed=$true;returncode=[int]$process.exit_code;process_id=[int]$process.root_process_id;process_started_at_utc_ticks=[long]$process.root_process_started_at_utc_ticks}
    }catch{
      $data=$_.Exception.Data
      if($data.Contains('observed_process_exit_confirmed')){
        if(-not[bool]$data['observed_process_exit_confirmed']-or-not$data.Contains('observed_process_id')-or
           -not$data.Contains('observed_process_started_at_utc_ticks')-or-not$data.Contains('observed_process_returncode')-or
           [long]$data['observed_process_id']-le0-or[long]$data['observed_process_started_at_utc_ticks']-le0-or$null-eq$data['observed_process_returncode']){$State.writer_unknown=$true}
        else{
          $observation=@{exit_confirmed=[bool]$data['observed_process_exit_confirmed'];returncode=[int]$data['observed_process_returncode'];
            process_id=[int]$data['observed_process_id'];process_started_at_utc_ticks=[long]$data['observed_process_started_at_utc_ticks']}
          $State.analysis_operations.Add(@{operation_id=('python-analysis-'+$Name);observation=$observation;resource_release_id='analysis-python'})
        }
      }else{$State.writer_unknown=$true}
      throw
    }
    $State.analysis_operations.Add(@{operation_id=('python-analysis-'+$Name);observation=$observation;resource_release_id='analysis-python'})
    if(Test-Path -LiteralPath $stdout){Get-Content -LiteralPath $stdout|Write-Host}
    if(Test-Path -LiteralPath $stderr){Get-Content -LiteralPath $stderr|Write-Host}
    if($process.resource_budget_exceeded){throw 'Analysis process stopped by existing physical-danger policy; inspect its resource usage.'}
    return [int]$process.exit_code
}
function Publish-FiniteComsolTables {
  param([Collections.IDictionary]$Wires,[string]$ResultDir,[string]$CodeRoot,[string]$Python,[string]$SavedRequest='',$AnalysisLimits,$State)
  $arguments=@('-B','-m','msplatform.io.comsol_finite_observations','--output',$ResultDir,
    '--events',$Wires.events,'--trajectories',$Wires.trajectories,
    '--primary-canonical',$Wires.primary_canonical,'--control-canonical',$Wires.control_canonical)
  if($SavedRequest){$arguments+=@('--saved-request',$SavedRequest)}
  $exit=Invoke-FiniteComsolAnalysisProcess -Name 'transport_tables' -Arguments $arguments -RunDirectory (Split-Path -Parent $ResultDir) `
    -CodeRoot $CodeRoot -Python $Python -AnalysisLimits $AnalysisLimits -State $State
  if($exit-ne0){throw "COMSOL finite typed table publication failed (exit $exit)."}
  $receipt=Join-Path $ResultDir 'finite_transport_tables.json'
  $tables=(Get-Content -LiteralPath $receipt -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable).tables
  return @{exports=@{events=$tables.events;primary_state=$tables.primary_canonical;control_state=$tables.control_canonical};
    budget_usage=(Join-Path $ResultDir 'analysis_transport_tables_resource_usage.json');
    outputs=@($receipt)+@($tables.Values|ForEach-Object path)}
}
function Get-FiniteComsolSourceWire {
  param([string]$SourcePath,[string]$MetadataPath,[string]$WirePath,[string]$CodeRoot,[string]$Python)
  $meta=Get-Content -LiteralPath $MetadataPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  if($meta['source_storage_format']-ne'release_state_parquet_v1'){
    $isArchivedCsv=$null-eq$meta['source_storage_format']-and$meta.role-eq'multipole_canonical_particle_source_metadata'-and$meta.schema_version-eq1
    if([IO.Path]::GetExtension($SourcePath)-ine'.csv'-or
      (-not$isArchivedCsv-and$meta['source_storage_format']-ne'csv')-or
      (Get-FileHash -LiteralPath $SourcePath -Algorithm SHA256).Hash-ine[string]$meta.source_sha256){
      throw 'COMSOL RF source differs from its admitted storage format or preflight hash.'
    }
    return $SourcePath
  }
  $scriptText='import sys;from pathlib import Path;from msplatform.adapters.comsol.rf_source_wire import materialize_rf_source_wire;materialize_rf_source_wire(Path(sys.argv[1]),sys.argv[2],Path(sys.argv[3]))'
  Invoke-RunToolRootContext -RepoRoot $CodeRoot -Operation {
    & $Python -B -c $scriptText $SourcePath ([string]$meta.source_sha256) $WirePath
    if($LASTEXITCODE-ne0){throw 'COMSOL private RF source wire could not be prepared.'}
  }
  return $WirePath
}

function Invoke-FiniteComsolSavedExtraction {
  param([Collections.IDictionary]$Context,[Collections.IDictionary]$State,[Collections.IDictionary]$Source,
    [Collections.IDictionary]$Frozen,[string]$CodeRoot,[string]$Python,[string]$RunId,[pscustomobject]$Limits)
  $persistentRunDirectory=[string]$Context.run_directory
  if(-not$State.Contains('launcher_receipt')-or-not$State.launcher_receipt){$State.launcher_receipt=Join-Path $Context.run_directory 'logs/comsol_launcher_completion.json'}
  $inputDir=Join-Path $Context.run_directory 'inputs';$resultDir=Join-Path $Context.run_directory 'results'
  $request=Join-Path $inputDir 'saved_extraction_request.json'
  $report=Join-Path $Context.run_directory 'logs/comsol_saved_extraction.txt'
  $usage=Join-Path $resultDir 'saved_extraction_resource_usage.json'
  $State.native_work=Get-FiniteComsolPrivateWork $Context.package
  $State.artifact_run_dir=[string]$Context.package.artifact_run_dir
  $State.artifact_run_dir=[string]$Context.package.artifact_run_dir
  $outputs=New-FiniteComsolWirePaths -Directory $State.native_work
  $binding=Join-Path $inputDir 'saved_extraction_binding.json'
  Write-RunJson -Path $binding -Value @{outputs=$outputs;model_path=$Source.exports.model.path;
    mapping_path=$Source.exports.mapping.path;mapping_sha256=$Source.exports.mapping.sha256;mapping_format=$Source.exports.mapping['format'];source_path=$Source.inputs.particle_source.path;
    source_metadata_path=$Frozen.particle_source_metadata;resolved_path=$Frozen.multipole_resolved_design;numerics_path=$Frozen.solver_numerics} -Depth 20
  $task=Join-Path $inputDir 'reextract_saved_finite_solution.m'
  $State.launcher_receipt=Join-Path $Context.run_directory 'logs/comsol_launcher_completion.json'
  $launcher=Join-Path $CodeRoot 'src/msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1'
  $budgetsPath=Join-Path $inputDir 'saved_extraction_host_budgets.json'
  $nativeRequest=Join-Path $State.native_work 'saved_extraction_native_request.json'
  $nativeMapping=Join-Path $State.native_work 'saved_extraction_release_mapping.json'
  $typedMapping=$Source.exports.mapping['format']-ceq'comsol_finite_release_mapping_parquet_v1'
  $bootstrap=Join-Path $CodeRoot 'src/msplatform/adapters/comsol/matlab/comsolstartup.m'
  $stdout=Join-Path $Context.run_directory 'logs/saved_extraction.stdout.log'
  $stderr=Join-Path $Context.run_directory 'logs/saved_extraction.stderr.log'
  $savedWirePath=Join-Path $State.native_work 'saved_extraction_source_wire.csv'
  $savedSourceWire=Get-FiniteComsolSourceWire -SourcePath $Source.inputs.particle_source.path -MetadataPath $Frozen.particle_source_metadata -WirePath $savedWirePath -CodeRoot $CodeRoot -Python $Python
  $nativePaths=@($launcher,$bootstrap,$task,$request,$nativeRequest,$binding,$report,$State.launcher_receipt,$budgetsPath,$CodeRoot,$stdout,$stderr,$usage,
    $Source.exports.model.path,$Source.exports.mapping.path,$Source.inputs.particle_source.path,$Frozen.particle_source_metadata)+@($outputs.Values)
  if($savedSourceWire-ceq$savedWirePath){$nativePaths+=@($savedSourceWire)}
  if($typedMapping){$nativePaths+=@($nativeMapping)}
  $native=Get-RunNativeExecutionContext -Package $Context.package -Paths $nativePaths -Tool COMSOL
  $Context.run_directory=[string]$Context.package.run_dir
  $nativeMap=@{};for($index=0;$index-lt$nativePaths.Count;$index++){$nativeMap[$nativePaths[$index]]=$native.projected_paths[$index]}
  $projection=@"
import json,sys
from pathlib import Path
from msplatform.components.rf_multipole.finite_extraction import project_finite_extraction_science
read=lambda p:json.loads(Path(p).read_text(encoding='utf-8-sig'))
from msplatform.io.comsol_finite_observations import RELEASE_MAPPING_FORMAT, read_release_mapping
from msplatform.io.file_identity import file_sha256
binding=read(sys.argv[1]); mapping_path=Path(binding['mapping_path'])
if file_sha256(mapping_path).casefold()!=binding['mapping_sha256'].casefold():
    raise ValueError('Original finite release mapping FileRecord differs')
if binding['mapping_format']==RELEASE_MAPPING_FORMAT:
    mapping=read_release_mapping(mapping_path)
    Path(sys.argv[3]).write_text(json.dumps(mapping,allow_nan=False),encoding='utf-8')
elif binding['mapping_format'] is None:
    mapping=read(mapping_path)
else:
    raise ValueError('Original finite release mapping format is unsupported')
if mapping.get('native_scope')!='complete_cohort':raise ValueError('Original complete native release mapping required')
metadata=read(binding['source_metadata_path'])
context=project_finite_extraction_science(read(binding['resolved_path']),read(binding['numerics_path']),metadata)
for name in ('native_order','source_ids','source_birth_s'):
    if not isinstance(mapping.get(name),list) or not mapping[name]:raise ValueError('Original release mapping missing '+name)
    context[name]=mapping[name]
count=len(context['source_ids'])
if any(isinstance(value,bool) or not isinstance(value,int) or value<=0 for name in ('source_ids','native_order') for value in context[name]):
    raise ValueError('Original mapping must preserve exact positive integer identities/permutation')
if count!=metadata['particle_count'] or len(set(context['source_ids']))!=count or sorted(context['native_order'])!=list(range(1,count+1)) or len(context['source_birth_s'])!=count:
    raise ValueError('Original native release mapping does not close the mother cohort')
context.update(solution_on='sol_on',solution_zero='sol_zero',dataset_on='pd_on_temp',dataset_zero='pd_zero_temp',outputs=binding['outputs'])
request={key:binding[key] for key in ('model_path','source_path','source_metadata_path','mapping_path')}
request['context']=context
Path(sys.argv[2]).write_text(json.dumps(request,allow_nan=False),encoding='utf-8')
"@
  Invoke-RunToolRootContext -RepoRoot $nativeMap[$CodeRoot] -Operation {
    & $Python -B -c $projection $nativeMap[$binding] $nativeMap[$nativeRequest] $nativeMap[$nativeMapping]
    if($LASTEXITCODE-ne0){throw 'Saved extraction context cannot be projected from original frozen authority.'}
  }
  $task=Join-Path $inputDir 'reextract_saved_finite_solution.m'
  $matlab=@"
% Frozen per-run task: the saved-solution reader never solves or saves the original.
addpath(fullfile(fileparts(mfilename('fullpath')),'code','src','msplatform','adapters','comsol','matlab'));
fid=fopen(getenv('COMSOL_BOOTSTRAP_REPORT'),'w');assert(fid>=0,'Cold report unavailable.');
cleanup=onCleanup(@()fclose(fid));
fprintf(fid,'TASK=MULTIPOLE_FINITE_SAVED_EXTRACTION\n');
try
 request=jsondecode(fileread(getenv('RF_FINITE_REEXTRACTION_REQUEST')));
 receipt=reextract_finite_3d_transport(request,fid);
 fprintf(fid,'EXTRACTION_RECEIPT_JSON=%s\n',jsonencode(receipt));
 assert(receipt.native_solves==0 && ~receipt.parent_model_saved,'Cold reader changed original model.');
 fprintf(fid,'CHECKPOINT=PARTICLE_EXPORT_COMPLETE\nNATIVE_SOLVES=0\nPARENT_MODEL_SAVED=false\nSTATUS=PASS\n');
catch exception
 fprintf(fid,'STATUS=FAIL\nERROR=%s\n',getReport(exception,'extended','hyperlinks','off'));rethrow(exception);
end
"@
  Set-Content -LiteralPath $task -Value $matlab -Encoding UTF8
  $configPath=[string]$Context.package.configuration_contribution
  $config=Get-Content -LiteralPath $configPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $config.inputs.saved_extraction_request=$request;$config.inputs.saved_extraction_task=$task
  $config.provenance.referenced_model=$Source.exports.model;$config.provenance.release_mapping=$Source.exports.mapping
  $State.phase='saved_extraction';$start=$State.timer.Elapsed.TotalSeconds
  $State.usage_path=$usage
  $launcher=Join-Path $CodeRoot 'src/msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1'
  $budgets=@{};foreach($stage in @('prepare','solver','postprocess')){
    $budget=Get-HostResourceBudget -Role COMSOL -Stage $stage
    $budget.memory_bytes=[long]$Limits.process_tree_working_set_bytes;$budgets[$stage]=$budget
  }
  $budgetsPath=Join-Path $inputDir 'saved_extraction_host_budgets.json'
  Write-RunJson -Path $budgetsPath -Value $budgets -Depth 20
  $config.inputs.saved_extraction_host_budgets=$budgetsPath
  Write-RunJson -Atomic -Path $configPath -Value $config -Depth 100
  # Persistent request/config keep owner identities. This disposable native-only
  # envelope is projected once and removed only after actual writers are stopped.
  $persistentRequest=Get-Content -LiteralPath $nativeRequest -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $executionRequest=Get-Content -LiteralPath $nativeRequest -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  foreach($key in @('model_path','source_path','source_metadata_path','mapping_path')){$executionRequest[$key]=$nativeMap[$executionRequest[$key]]}
  $executionRequest.source_path=$nativeMap[$savedSourceWire]
  if($typedMapping){$executionRequest.mapping_path=$nativeMap[$nativeMapping]}
  foreach($name in @('native_order','source_ids','source_birth_s')){$persistentRequest.context.Remove($name)}

  foreach($key in @($executionRequest.context.outputs.Keys)){$executionRequest.context.outputs[$key]=$nativeMap[$executionRequest.context.outputs[$key]]}
  Write-RunJson -Path $nativeRequest -Value $executionRequest -Depth 100
  foreach($key in @($persistentRequest.context.outputs.Keys)){$persistentRequest.context.outputs[$key]=$outputs[$key]}
  Write-RunJson -Path $request -Value $persistentRequest -Depth 100
  $nativeEnvironment=@{};foreach($key in $native.environment.Keys){$nativeEnvironment[$key]=$native.environment[$key]}
  $nativeEnvironment.RF_FINITE_REEXTRACTION_REQUEST=$nativeMap[$nativeRequest]
  $nativeEnvironment.SIMULATION_PYTHON_EXE=$Python
  $nativeStopped=$false
  $quote={param($value) "'"+([string]$value).Replace("'","''")+"'"}
  . (Join-Path (Split-Path -Parent $launcher) 'resolve_comsol_64.ps1')
  $comsolLauncherParameters=Get-ComsolLauncherParameters -HostContext $script:HostResourceExecutionContext -WorkingDirectory $nativeMap[$CodeRoot]
  $command="& $(& $quote $nativeMap[$launcher]) -HostContextJson $(& $quote $comsolLauncherParameters.HostContextJson) -WorkingDirectory $(& $quote $comsolLauncherParameters.WorkingDirectory) -ComsolLauncherPath $(& $quote $comsolLauncherParameters.ComsolLauncherPath) -MatlabRootPath $(& $quote $comsolLauncherParameters.MatlabRootPath) -TaskScript $(& $quote $nativeMap[$task]) -ReportPath $(& $quote $nativeMap[$report]) -StartupAttempts 1 -RunId $(& $quote $RunId) -RunDir $(& $quote $Context.run_directory) -CompletionPath $(& $quote $nativeMap[$State.launcher_receipt]) -ResourceBudgets (Get-Content -LiteralPath $(& $quote $nativeMap[$budgetsPath]) -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable)"
  $encoded=[Convert]::ToBase64String([Text.Encoding]::Unicode.GetBytes($command))
  try{
    try{
      $State.native_attempted=$true
      $process=Invoke-ResourceBudgetedProcess -Limits $Limits -RunDir $State.artifact_run_dir -TrackedScratch $State.native_work -UsagePath $usage `
        -FilePath (Get-Process -Id $PID).Path -ArgumentList @('-NoProfile','-NonInteractive','-EncodedCommand',$encoded) -WorkingDirectory $nativeMap[$CodeRoot] -Environment $nativeEnvironment `
        -RedirectStandardOutput $nativeMap[$stdout] -RedirectStandardError $nativeMap[$stderr]
      $State.wrapper_observation=@{exit_confirmed=$true;returncode=[int]$process.exit_code;process_id=[int]$process.root_process_id;process_started_at_utc_ticks=[long]$process.root_process_started_at_utc_ticks}
    }catch{
      $data=$_.Exception.Data
      if($data.Contains('observed_process_exit_confirmed')-and$data.Contains('observed_process_returncode')-and
         $data.Contains('observed_process_id')-and$data.Contains('observed_process_started_at_utc_ticks')){
        $State.wrapper_observation=@{exit_confirmed=$data['observed_process_exit_confirmed'];returncode=$data['observed_process_returncode'];
          process_id=$data['observed_process_id'];process_started_at_utc_ticks=$data['observed_process_started_at_utc_ticks']}
      }
      throw
    }
    try{$null=Get-FiniteComsolWriterCompletion -State $State -RunId $RunId;$nativeStopped=$true}catch{
      if($process.exit_code-ne0){
        $detail=@(Get-Content -LiteralPath (Join-Path $Context.run_directory 'logs/saved_extraction.stderr.log') -Tail 60 -ErrorAction SilentlyContinue)-join"`n"
        $primary=[InvalidOperationException]::new("Saved-solution extraction failed; no solve was requested. Report=$report`n$detail")
        $primary.Data['writer_completion_error']=$_.Exception.Message;throw $primary
      }
      throw
    }
    if($process.resource_budget_exceeded-or$process.exit_code-ne0){throw "Saved-solution extraction failed; no solve was requested. Report=$report"}
    $text=Get-Content -LiteralPath $report -Raw -Encoding UTF8
    foreach($token in @('TASK=MULTIPOLE_FINITE_SAVED_EXTRACTION','CHECKPOINT=PARTICLE_EXPORT_COMPLETE','NATIVE_SOLVES=0','PARENT_MODEL_SAVED=false','STATUS=PASS')){
      if($text-notmatch('(?m)^'+[regex]::Escape($token)+'\r?$')){throw "Saved-solution extraction report missing actual fact: $token"}
    }
    foreach($path in $outputs.Values){if(-not(Test-Path -LiteralPath $path -PathType Leaf)){throw "Saved-solution extraction output missing: $path"}}
    $State.host_lease=Enter-HostResourceStage -StatePath $Context.package.path_context.host_resource_state_path -Role COMSOL -Stage postprocess -RunId $RunId -Budget $budgets.postprocess
    $typed=Publish-FiniteComsolTables -Wires $outputs -ResultDir $resultDir -CodeRoot $nativeMap[$CodeRoot] -Python $Python -SavedRequest $request -AnalysisLimits $Limits -State $State
    $State.saved_extraction=@{completed=$true;commercial_model_load=$true;native_solves=0;parent_model_saved=$false;report_path=$report;source_model_record=$Source.exports.model}
    return @{code_root=$nativeMap[$CodeRoot];exports=$typed.exports;outputs=@($typed.outputs)+@($report,$usage,$typed.budget_usage);required=@($report,$typed.budget_usage)+@($typed.outputs)}
  }finally{
    $Context.run_directory=$persistentRunDirectory
    $State.phase_timings.saved_extraction=$State.timer.Elapsed.TotalSeconds-$start
    if(($nativeStopped-and-not$State.writer_unknown)-or-not$State.native_attempted){
      foreach($wire in $outputs.Values){Remove-Item -LiteralPath $wire -Force -ErrorAction SilentlyContinue}
      Remove-Item -LiteralPath $nativeRequest -Force -ErrorAction SilentlyContinue
      if($typedMapping){Remove-Item -LiteralPath $nativeMapping -Force -ErrorAction SilentlyContinue}
      if($savedSourceWire-ceq$savedWirePath){Remove-Item -LiteralPath $savedWirePath -Force -ErrorAction SilentlyContinue}
    }
  }
}

function Invoke-FiniteComsolAnalysisChild {
  param([string]$ParentManifestPath,[string]$EngineeringBudgetPath,[string]$Python,[string]$RepoRoot,[string]$RunId,[string]$ResultPath,
    [string]$RetentionClass,[string]$RetentionReason,[switch]$ReextractFromModel)
  $parent=(Resolve-Path -LiteralPath $ParentManifestPath).Path
  $reader=Enter-RunTerminalConsumptionGuard -RunDirectory (Split-Path -Parent $parent)
  $package=New-RfStoreWorkerPackage -Request $storeRequest
  $context=$package
  $failure=$null
  $state=@{native_attempted=$false;wrapper_observation=$null;launcher_receipt=$null;host_lease=$null;
    writer_unknown=$false;finalization_started=$false;usage_path=$null;phase='prepare';phase_timings=@{};timer=[Diagnostics.Stopwatch]::StartNew()}
  $names=@('PYTHONPATH','SIMULATION_PYTHON_EXE','MASS_SPECTROMETRY_ARTIFACT_ROOT','MASS_SPECTROMETRY_EXECUTION_ROOT','MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH','MASS_SPECTROMETRY_RUN_DIRECTORY','MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY','RF_FINITE_REEXTRACTION_REQUEST')
  $saved=Save-RunEnvironment -Names $names
  try{
    $env:SIMULATION_PYTHON_EXE=$Python
    $source=Get-FiniteComsolAnalysisSource -ManifestPath $parent -Python $Python -RepoRoot $RepoRoot -ReextractFromModel:$ReextractFromModel
    $config=$source.config;$projectId=[string]$config.project
    $paths=$storeRequest.package.path_context
    $env:MASS_SPECTROMETRY_ARTIFACT_ROOT=[string]$paths.artifact_root
    $env:MASS_SPECTROMETRY_EXECUTION_ROOT=[string]$paths.execution_root
    $env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=[string]$paths.host_resource_state_path
    if(-not$RunId){$RunId=(Get-Date -Format yyyyMMdd_HHmmss)+$(if($ReextractFromModel){'__analysis__comsol__rf-finite-reextract'}else{'__analysis__python__rf-finite-comsol'})}
    $analysisBudgetPath=(Resolve-Path -LiteralPath $EngineeringBudgetPath).Path
    Assert-RfStoreFileRecord $source.inputs.engineering_budget
    Assert-RfStoreFileRecord $source.inputs.particle_source_metadata
    $budgetCode='import json,sys;from pathlib import Path;from msplatform.inputs.rf_budget import validate_analysis_budget;read=lambda p:json.loads(Path(p).read_text(encoding="utf-8-sig"));print(json.dumps(validate_analysis_budget(read(sys.argv[1]),parent_config=read(sys.argv[2]),parent_budget=read(sys.argv[3]),source_metadata=read(sys.argv[4]),retention_class=sys.argv[5],run_id=sys.argv[6])))'
    $budgetText=Invoke-RunToolRootContext -RepoRoot $RepoRoot -Operation {
      & $Python -B -c $budgetCode $analysisBudgetPath $source.config_record.path $source.inputs.engineering_budget.path `
        $source.inputs.particle_source_metadata.path $RetentionClass $RunId
      if($LASTEXITCODE-ne0){throw 'Analysis engineering budget differs from frozen parent authority.'}
    }
    $analysisBudget=($budgetText-join"`n")|ConvertFrom-Json -AsHashtable -Depth 100
    $analysisAdditional=@()
    if($ReextractFromModel){
      $analysisAdditional=@('src/msplatform/execution/resources/host_execution_lease.ps1','src/msplatform/execution/host_resource_scheduler.py','src/msplatform/contracts/__init__.py','src/msplatform/contracts/native_process_receipt.py','src/msplatform/execution/resources/host_resource_policy.json','src/msplatform/execution/resources/require_powershell7.ps1','src/msplatform/execution/resources/resource_process_support.ps1')
    }
    $runtimeMembers=@(Get-FiniteComsolRuntimeMembers -AdditionalPaths $analysisAdditional)
    [long]$codeBytes=0
    $inventoryTemplate=@(foreach($member in $runtimeMembers){
      $codeBytes+=$member.bytes
      [ordered]@{path=$member.path;sha256=('0'*64)}
    })
    $inventoryDocument=[ordered]@{schema_version=1;role='frozen_code_inventory';files=$inventoryTemplate}
    [long]$inventoryBytes=[Text.Encoding]::UTF8.GetByteCount(($inventoryDocument|ConvertTo-Json -Depth 5)+[Environment]::NewLine)
    [long]$inputBytes=[long]$source.manifest_record.bytes+[long](Get-Item -LiteralPath $analysisBudgetPath).Length
    foreach($key in $source.inputs.Keys){if($key-ne'particle_source'){$inputBytes+=[long]$source.inputs[$key].bytes}}
    # Explicit analysis authorization bounds new results/closeout conservatively;
    # old native models and CSV references contribute no new payload bytes.
    [long]$resultAndCloseout=[long]$analysisBudget.limits.compact_final_retained_bytes
    [long]$requiredNew=$codeBytes+$inputBytes+$inventoryBytes+$resultAndCloseout
    [long]$commitment=[long]$analysisBudget.limits.transient_run_directory_bytes
    if($commitment-lt$requiredNew){
      $state.admission_failure=@{reason='new_payload_budget_insufficient';required_new_bytes=$requiredNew;authorized_new_bytes=$commitment}
      throw "Analysis new-payload budget is insufficient: required=$requiredNew (code=$codeBytes inputs=$inputBytes inventory=$inventoryBytes results_and_closeout=$resultAndCloseout), authorized=$commitment; referenced native/CSV new bytes=0."
    }
    $forecast=@{copied_source_bytes=$codeBytes;frozen_small_input_bytes=$inputBytes;code_inventory_bytes=$inventoryBytes;
      result_and_closeout_allowance_bytes=$resultAndCloseout;required_new_bytes=$requiredNew;committed_new_bytes=$commitment;
      referenced_native_and_csv_new_bytes=0;authority='explicit analysis engineering budget; no parent native commitment'}
    $references=@(@{manifest_record=$source.manifest_record;protected_paths=@($source.exports.Values|ForEach-Object path)+@($source.inputs.Values|ForEach-Object path)})
    if($source.Contains('ancestor_references')){$references+=@($source.ancestor_references)}
    $copied=Copy-FiniteComsolRuntime -InputDir $package.input_dir -Members $runtimeMembers
    $frozen=@{}
    foreach($key in $source.inputs.Keys){
      if($key-eq'particle_source'){continue} # Protected source CSV is consumed once, never copied/rehashed.
      $destination=Join-Path $package.input_dir ($key+'.json')
      Assert-RfStoreFileRecord $source.inputs[$key]
      $null=Copy-VerifiedRunInput -Source $source.inputs[$key].path -Destination $destination
      $frozen[$key]=$destination
    }
    $analysisBudgetFrozen=Join-Path $package.input_dir 'analysis_engineering_budget.json'
    $null=Copy-VerifiedRunInput -Source $analysisBudgetPath -Destination $analysisBudgetFrozen
    Write-RunJson -Path (Join-Path $package.result_dir 'analysis_payload_forecast.json') -Value $forecast -Depth 20
    $parentManifestCopy=Join-Path $package.input_dir 'parent_run_manifest.json'
    $null=Copy-VerifiedRunInput -Source $parent -Destination $parentManifestCopy
    $privateWork=Get-FiniteComsolPrivateWork $package
    if(-not$package.Contains('configuration_contribution')-or
       [string]$package.configuration_contribution-cne(Join-Path $privateWork 'rf_run_configuration.json')){
      throw 'COMSOL finite analysis requires the private Store configuration contribution.'
    }
    $child=@{role='multipole_finite_comsol_analysis_config';run_id=$RunId;inputs=@{}}
    foreach($key in $frozen.Keys){$child.inputs[$key]=Convert-RfStoreWorkerPath $context $frozen[$key]}
    $child.inputs.code_inventory=Convert-RfStoreWorkerPath $context $copied.inventory_path
    $child.inputs.parent_manifest=Convert-RfStoreWorkerPath $context $parentManifestCopy
    $child.inputs.analysis_engineering_budget=Convert-RfStoreWorkerPath $context $analysisBudgetFrozen
    $child.parameters=@{analysis_only=$true;reextract_from_model=[bool]$ReextractFromModel;runtime_profile_id=$config.parameters.runtime_profile_id;design_profile_id=$config.parameters.design_profile_id}
    if($ReextractFromModel){$child.parameters.transport_table_format='rf_transport_parquet_v1'}
    $child.provenance=@{parent_resolved_design_sha256=(Get-Content -LiteralPath $frozen.multipole_resolved_design -Raw -Encoding UTF8|ConvertFrom-Json).resolved_sha256;parent_manifest_record=$source.manifest_record;referenced_exports=$source.exports;particle_source_record=$source.inputs.particle_source;native_transport_stage=$source.stage_evidence}
    Write-RunJson -Atomic -Path $package.configuration_contribution -Value $child -Depth 100
    $state.phase_timings.prepare=$state.timer.Elapsed.TotalSeconds
    $analysisExports=$source.exports;$analysisCodeRoot=$copied.code_root
    $nativeOutputs=@();$nativeRequired=@()
    if($ReextractFromModel){
      $extractionContext=@{run_directory=$package.run_directory;package=$package}
      $cold=Invoke-FiniteComsolSavedExtraction -Context $extractionContext -State $state -Source $source -Frozen $frozen -CodeRoot $copied.code_root `
        -Python $Python -RunId $RunId -Limits ([pscustomobject]$analysisBudget.limits)
      $analysisExports=$cold.exports;$analysisCodeRoot=$cold.code_root;$nativeOutputs=$cold.outputs;$nativeRequired=$cold.required
    }
    $hostBudget=Get-HostResourceBudget -Role COMSOL -Stage postprocess
    $hostBudget.memory_bytes=[long]$analysisBudget.limits.process_tree_working_set_bytes
    if($null-eq$state.host_lease){$state.host_lease=Enter-HostResourceStage -StatePath $paths.host_resource_state_path -Role COMSOL -Stage postprocess -RunId $RunId -Budget $hostBudget}
    $design=Get-Content -LiteralPath $frozen.multipole_resolved_design -Raw -Encoding UTF8|ConvertFrom-Json
    $axial=[string]$design.axial_drive.topology
    $evidence=if($frozen.Contains('evidence_contract')){$frozen.evidence_contract}else{''}
    Invoke-FiniteComsolAnalysis -OwnerContext $context -OwnerState $state -RunId $RunId -ProjectId $projectId `
      -DesignProfileId $config.parameters.design_profile_id -Python $Python -RepoRoot $RepoRoot -CodeRoot $analysisCodeRoot `
      -Resolved $frozen.multipole_resolved_design -Numerics $frozen.solver_numerics -ParticleSource $source.inputs.particle_source.path -SourceMetadata $frozen.particle_source_metadata -Events $analysisExports.events.path `
      -PrimaryState $analysisExports.primary_state.path -ControlState $analysisExports.control_state.path -Evidence $evidence `
      -AxialTopology $axial -ResolvedHash $design.resolved_sha256 -ResultDir $package.result_dir -Summary $package.summary -NativeOutputs $nativeOutputs -Required $nativeRequired -AnalysisLimits ([pscustomobject]$analysisBudget.limits) `
      -RecordedCsv:(!$ReextractFromModel -and [bool]$source.recorded_csv)
  }catch{
    $failure=$_
    if($state.phase-eq'analysis'){$state.phase_timings.analysis=$state.timer.Elapsed.TotalSeconds-$state.analysis_started_at}
    if(-not$state.finalization_started){
      $failed=@{schema_version=1;role='multipole_finite_3d_transport_summary';failure_stage=$state.phase;
        failure_reason=$failure.Exception.Message;recovery_action='repair_analysis_and_create_new_analysis_child'}
      if($state.Contains('admission_failure')){$failed.admission_failure=$state.admission_failure}
      try{$null=Write-FiniteComsolCompletion -Context $storeRequest -State $state -RunId $RunId -Status failed -Summary $failed -OriginalFailure $failure `
        -Outputs @((Get-ChildItem -LiteralPath $package.result_dir -File|ForEach-Object FullName)) -Required @($package.summary)}catch{$failure.Exception.Data['failure_closure_error']=$_.Exception.Message}
    }
    throw $failure
  }finally{
    try{
      if(-not$state.writer_unknown){$reader.Dispose()}
    }finally{Restore-RunEnvironment -Names $names -Snapshot $saved}
  }
}

if($AnalyzeOnly){
  $overrides=@('EvidenceContractPath','MeshAutoLevel','WorkingRegionMaximumElementSizeMm','MinimumElementSizeMm','RfStepsPerPeriod','MaximumTimeUs','SourceFamilyPath','OperatingPointId','StopStage','ResolvedRuntimeProfilePath')
  if(@($overrides|Where-Object{$PSBoundParameters.ContainsKey($_)}).Count){throw 'AnalyzeOnly uses parent frozen scientific authority; scientific overrides are not accepted.'}
  Invoke-FiniteComsolAnalysisChild -ParentManifestPath $ParentManifestPath -EngineeringBudgetPath $EngineeringBudgetPath -Python $python -RepoRoot $repoRoot -RunId $RunId `
    -ResultPath $ResultPath -RetentionClass $RetentionClass -RetentionReason $RetentionReason -ReextractFromModel:$ReextractFromModel
  return
}

$particleSourceInput=(Resolve-Path -LiteralPath $ParticleSourcePath).Path
$engineeringBudgetInput=(Resolve-Path -LiteralPath $EngineeringBudgetPath).Path
$hasSourceFamily=-not[string]::IsNullOrWhiteSpace($SourceFamilyPath)
$hasOperatingPoint=-not[string]::IsNullOrWhiteSpace($OperatingPointId)
if($hasSourceFamily-ne$hasOperatingPoint){
  throw 'SourceFamilyPath and OperatingPointId must be supplied together.'
}
$sourceFamilyInput=if($hasSourceFamily){(Resolve-Path -LiteralPath $SourceFamilyPath).Path}else{$null}
& $python -I -B -c 'import sys; from msplatform.inputs.rf_design import require_rf_component_id; require_rf_component_id(sys.argv[1])' $ProjectId
if($LASTEXITCODE-ne 0){throw "Component identity differs from the installed RF component: $ProjectId"}
if([string]::IsNullOrWhiteSpace($RunId)){
  $RunId=(Get-Date -Format 'yyyyMMdd_HHmmss')+"__sim__comsol__$($ProjectId.Replace('_','-'))-$($DesignProfileId.Replace('_','-'))__resolved-l3"
}
$budgetPreflight=Join-Path ([IO.Path]::GetTempPath()) ("multipole_budget_{0}.json"-f[guid]::NewGuid())
try{
  Push-Location $repoRoot
  try{
    & $python -m msplatform.applications.rf_resource_budget --repo-root $repoRoot `
      --budget $engineeringBudgetInput --project-id $ProjectId --solver comsol `
      --runtime-profile-id $RuntimeProfileId --design-profile-id $DesignProfileId `
      --particle-source $particleSourceInput --retention-class $RetentionClass `
      --output $budgetPreflight `
      @($(if($ResolvedRuntimeProfilePath){'--resolved-runtime-profile';$ResolvedRuntimeProfilePath}))
  }finally{Pop-Location}
  if($LASTEXITCODE-ne 0){throw 'COMSOL resource-budget preflight failed.'}
  $resolvedBudget=Get-Content -LiteralPath $budgetPreflight -Raw -Encoding UTF8|ConvertFrom-Json
  if($resolvedBudget.PSObject.Properties.Name-notcontains'stop_stage'){
    throw 'COMSOL resolved resource budget omits the runtime-profile stop stage.'
  }
  $authorizedStopStage=[string]$resolvedBudget.stop_stage
  if($authorizedStopStage-notin@('transport','mesh_build')){
    throw 'COMSOL resolved resource budget has an unsupported runtime-profile stop stage.'
  }
  if($StopStage-ne$authorizedStopStage){
    throw 'COMSOL StopStage differs from the authorized runtime profile.'
  }
  $authorizedNumerics=$resolvedBudget.solver_numerics
  $authorizedBackend=[string]$authorizedNumerics.stationary_linear_solver_backend
  if($authorizedBackend-notin@('mumps','pardiso','cg_amg')){
    throw 'COMSOL runtime profile has an unsupported stationary linear-solver backend.'
  }
  $hasIterativeSolver=$authorizedNumerics.PSObject.Properties.Name-contains'stationary_iterative_solver'
  if($authorizedBackend-eq'cg_amg'){
    if(-not$hasIterativeSolver){
      throw 'CG-AMG runtime profile omits stationary_iterative_solver.'
    }
    $authorizedIterativeSolver=$authorizedNumerics.stationary_iterative_solver
    $iterativeKeys=@($authorizedIterativeSolver.PSObject.Properties.Name|Sort-Object)
    if(($iterativeKeys-join',')-ne'error_check_mode,maximum_iterations,relative_tolerance'){
      throw 'CG-AMG stationary_iterative_solver fields differ.'
    }
    $authorizedRelativeTolerance=[double]$authorizedIterativeSolver.relative_tolerance
    $authorizedMaximumIterations=[double]$authorizedIterativeSolver.maximum_iterations
    $authorizedErrorCheck=[string]$authorizedIterativeSolver.error_check_mode
    if([double]::IsNaN($authorizedRelativeTolerance)-or
      [double]::IsInfinity($authorizedRelativeTolerance)-or
      $authorizedRelativeTolerance-le 0-or$authorizedRelativeTolerance-ge 1-or
      [double]::IsNaN($authorizedMaximumIterations)-or
      [double]::IsInfinity($authorizedMaximumIterations)-or
      $authorizedMaximumIterations-lt 1-or
      $authorizedMaximumIterations-ne[math]::Truncate($authorizedMaximumIterations)-or
      $authorizedErrorCheck-ne'on'){
      throw 'CG-AMG stationary_iterative_solver values are invalid.'
    }
  }else{
    if($hasIterativeSolver){
      throw 'Direct stationary solver profiles forbid stationary_iterative_solver.'
    }
    $authorizedIterativeSolver=$null
  }
  if($authorizedNumerics.PSObject.Properties.Name-notcontains'electric_potential_element_order'){
    throw 'COMSOL runtime profile omits the required electric-potential element order.'
  }
  $authorizedElementOrder=[string]$authorizedNumerics.electric_potential_element_order
  if($authorizedElementOrder-notin@('linear','quadratic')){
    throw 'COMSOL runtime profile has an unsupported electric-potential element order.'
  }
  $maximumMeshCells=$null
  if($resolvedBudget.limits.PSObject.Properties.Name-contains'maximum_mesh_cells'){
    $maximumMeshCells=[int64]$resolvedBudget.limits.maximum_mesh_cells
  }
  $authorizedHmin=if($authorizedNumerics.mesh.PSObject.Properties.Name -contains 'minimum_element_size_mm'){$authorizedNumerics.mesh.minimum_element_size_mm}else{$null}
  if($null-ne$authorizedHmin-and([double]::IsNaN([double]$authorizedHmin)-or[double]::IsInfinity([double]$authorizedHmin)-or[double]$authorizedHmin-le0)){
    throw 'COMSOL authorized minimum element size must be positive finite.'
  }
  $authorizedHmax=$authorizedNumerics.mesh.working_region_maximum_element_size_mm
  if(($null-eq$authorizedHmin)-ne[double]::IsNaN($MinimumElementSizeMm)-or
    ($null-ne$authorizedHmin-and[double]$authorizedHmin-ne$MinimumElementSizeMm)-or
    ($null-ne$authorizedHmin-and$null-ne$authorizedHmax-and[double]$authorizedHmin-gt[double]$authorizedHmax)){
    throw 'COMSOL minimum element size differs from the authorized runtime profile.'
  }
  if([int]$authorizedNumerics.mesh.global_auto_level-ne$MeshAutoLevel-or
    [int]$authorizedNumerics.trajectory.rf_steps_per_period-ne$RfStepsPerPeriod-or
    [double]$authorizedNumerics.trajectory.maximum_global_time_us-ne$MaximumTimeUs-or
    ($null-eq$authorizedHmax)-ne[double]::IsNaN($WorkingRegionMaximumElementSizeMm)-or
    ($null-ne$authorizedHmax-and[double]$authorizedHmax-ne$WorkingRegionMaximumElementSizeMm)){
    throw 'COMSOL numerical arguments differ from the authorized runtime profile.'
  }
}finally{
  Remove-Item -LiteralPath $budgetPreflight -Force -ErrorAction SilentlyContinue
}
$hostRuntimeSourcePaths=@(
  'src/msplatform/execution/resources/host_execution_lease.ps1','src/msplatform/execution/host_resource_scheduler.py','src/msplatform/contracts/__init__.py','src/msplatform/contracts/native_process_receipt.py',
  'src/msplatform/execution/resources/host_resource_policy.json','src/msplatform/execution/resources/require_powershell7.ps1','src/msplatform/execution/resources/resource_process_support.ps1')
$analysisSourcePaths=@('src/msplatform/analysis/particle_census.py','src/msplatform/adapters/simion/native_completion.py')
$entryScriptHash=(Get-FileHash -LiteralPath $PSCommandPath -Algorithm SHA256).Hash
$workerPackage=$package;$comsolRunFailure=$null
$resourceBudgetExceeded=$false
$workerState=@{native_attempted=$false;wrapper_observation=$null;launcher_receipt=$null;host_lease=$null;
  writer_unknown=$false;finalization_started=$false;usage_path=$null;phase='prepare';phase_timings=@{};timer=[Diagnostics.Stopwatch]::StartNew()}
$environmentNames=@('PYTHONPATH','SIMULATION_PYTHON_EXE','MULTIPOLE_RESOLVED_DESIGN','MULTIPOLE_SOLVER_NUMERICS','MULTIPOLE_L3_PARTICLE_SOURCE',
 'MULTIPOLE_L3_PARTICLE_SOURCE_METADATA','MULTIPOLE_L3_RUNTIME_DIR','MULTIPOLE_L3_EVENTS','MULTIPOLE_L3_TRAJECTORIES','MULTIPOLE_L3_METRICS','MULTIPOLE_L3_PLOT','MULTIPOLE_L3_MODEL',
 'MULTIPOLE_L3_PRIMARY_CANONICAL_STATE','MULTIPOLE_L3_CONTROL_CANONICAL_STATE',
 'MULTIPOLE_L3_SOLVER_PROGRESS_DIR','MULTIPOLE_L3_STOP_STAGE','MULTIPOLE_L3_FIELD_SAMPLE_POINTS','MULTIPOLE_L3_FIELD_SAMPLES','MULTIPOLE_L3_MAXIMUM_MESH_CELLS','MULTIPOLE_FINITE_EXTRACTION_SCIENCE')
$env:PYTHONPATH=$initialPythonPath
$oldEnvironment=Save-RunEnvironment -Names $environmentNames
$env:SIMULATION_PYTHON_EXE=$python
try{
$runDir=$package.run_dir;$inputDir=$package.input_dir;$resultDir=$package.result_dir
$logDir=$package.log_dir;$summary=$package.summary
$workerState.native_work=Get-FiniteComsolPrivateWork $workerPackage
if(-not$package.ContainsKey('configuration_contribution')-or
   [string]$package.configuration_contribution-cne(Join-Path $workerState.native_work 'rf_run_configuration.json')){
  throw 'COMSOL finite execution requires its Store-owned private configuration.'
}
$runtimeDir=Join-Path $logDir 'runtime'
$solverProgressDir=Join-Path $logDir 'solver_progress'
New-Item -ItemType Directory -Force -Path $runtimeDir|Out-Null
New-Item -ItemType Directory -Force -Path $solverProgressDir|Out-Null
$hostContext.host_state_path=[string]$workspacePaths.host_resource_state_path
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
$hostExecutionOutcome='failed'
$workerState.host_lease=Enter-HostExecutionLease -StatePath $workspacePaths.host_resource_state_path -Role COMSOL -Stage prepare -RunId $RunId
$comsolRunFailure=$null

  $runtimeMembers=@(Get-FiniteComsolRuntimeMembers -AdditionalPaths @($hostRuntimeSourcePaths+$analysisSourcePaths))
  $copied=Copy-FiniteComsolRuntime -InputDir $inputDir -Members $runtimeMembers
  $codeRoot=$copied.code_root;$codeInventory=$copied.inventory_path;$inventory=$copied.files
  $executionCapacityPaths=@($inventory|ForEach-Object{'inputs/code/'+$_.path})

  $profileResolution=Join-Path $inputDir 'design_profile_resolution.json'
  $engineeringBudget=Join-Path $inputDir 'engineering_budget.json'
  Copy-Item -LiteralPath $engineeringBudgetInput -Destination $engineeringBudget
  $ownerSource=Join-Path $codeRoot 'src/msplatform/applications/resources/run_finite_3d_transport.ps1'
  $ownerEntry=@($inventory|Where-Object{$_.path-ceq'src/msplatform/applications/resources/run_finite_3d_transport.ps1'})
  if($ownerEntry.Count-ne1-or$ownerEntry[0].sha256-ine$entryScriptHash){throw 'Frozen COMSOL owner differs from the launched source.'}

  $compiledRuntime=$null
  if($ResolvedRuntimeProfilePath){
    $compiledRuntime=Get-Content -LiteralPath $ResolvedRuntimeProfilePath -Raw -Encoding UTF8|ConvertFrom-Json -Depth 100
    if($compiledRuntime.project_id-ne$ProjectId-or$compiledRuntime.design_profile_id-ne$DesignProfileId-or$compiledRuntime.runtime_profile_id-ne$RuntimeProfileId){throw 'Compiled COMSOL runtime identity differs.'}
    if(@($compiledRuntime.design_profile_resolution.PSObject.Properties.Name) -match '^(candidate_request(?:_sha256)?|registry_path|descriptor_path)$'){
      throw 'Compiled COMSOL runtime contains a retired design-request field.'
    }
    Write-RunJson -Path $profileResolution -Value $compiledRuntime.design_profile_resolution -Depth 100
  }else{
  Push-Location $codeRoot
  try{
    $env:PYTHONPATH=(@(Get-RunPythonImportRoots -RepoRoot $codeRoot)-join[IO.Path]::PathSeparator)
    & $python -m msplatform.applications.rf_profile_authoring --repo-root $repoRoot --project-id $ProjectId `
      --design-profile-id $DesignProfileId --output $profileResolution
    if($LASTEXITCODE-ne 0){throw 'Governed design profile resolution failed.'}
  }finally{Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue;Pop-Location}
  }
  $profile=Get-Content -LiteralPath $profileResolution -Raw -Encoding UTF8|ConvertFrom-Json
  $identity=$profile.profile.identity
  $profiles=Join-Path $inputDir 'design_profiles.json'
  $request=Join-Path $inputDir 'multipole_design_request.json'
  $variables=Join-Path $inputDir 'design_variables.json';$envelope=Join-Path $inputDir 'optimization_envelope.json'
  $modeRegistry=$null;$modeId=$null
  Copy-Item -LiteralPath $profile.profiles_path -Destination $profiles
  if($null-ne$compiledRuntime){
    if($null-eq$profile.PSObject.Properties['input_definitions']){throw 'Compiled COMSOL runtime omits its resolved design input definitions.'}
    Write-RunJson -Path $request -Value $profile.input_definitions.design_request -Depth 100
    Write-RunJson -Path $variables -Value $profile.input_definitions.design_variables -Depth 100
    Write-RunJson -Path $envelope -Value $profile.input_definitions.optimization_envelope -Depth 100
  }else{
  Copy-Item -LiteralPath $profile.paths.design_request -Destination $request
  Copy-Item -LiteralPath $profile.paths.design_variables -Destination $variables
  Copy-Item -LiteralPath $profile.paths.optimization_envelope -Destination $envelope
  }
  if($profile.profile.PSObject.Properties.Name-contains'mode_id'){
    $modeId=[string]$profile.profile.mode_id
    if(-not($profile.paths.PSObject.Properties.Name-contains'operating_mode_registry')){
      throw 'Typed design profile is missing its resolved operating-mode registry path.'
    }
    $modeRegistry=Join-Path $inputDir 'operating_modes.json'
    if($null-ne$compiledRuntime){Write-RunJson -Path $modeRegistry -Value $profile.input_definitions.operating_mode_registry -Depth 100}
    else{Copy-Item -LiteralPath $profile.paths.operating_mode_registry -Destination $modeRegistry}
  }

  $resolved=Join-Path $inputDir 'multipole_resolved_design.json'
  if($null-ne$compiledRuntime){
    Write-RunJson -Path $resolved -Value $compiledRuntime.design_profile_resolution.resolved_design -Depth 100
  }else{
  Push-Location $codeRoot
  try{
    $env:PYTHONPATH=(@(Get-RunPythonImportRoots -RepoRoot $codeRoot)-join[IO.Path]::PathSeparator)
    $compileArguments=@('-m','msplatform.components.rf_multipole.design_request_files',
      '--request',$request,'--design-variables',$variables,
      '--optimization-envelope',$envelope,'--output',$resolved,
      '--provenance-root',$inputDir,'--project-id',$ProjectId,
      '--radial-order-n',([string][int]$identity.radial_order_n),
      '--electrode-count',([string][int]$identity.electrode_count))
    if($modeRegistry){
      $compileArguments+=@('--operating-mode-registry',$modeRegistry,'--mode-id',$modeId)
    }
    & $python @compileArguments
    if($LASTEXITCODE-ne 0){throw 'Governed multipole design compilation failed.'}
  }finally{Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue;Pop-Location}
  }
  $design=Get-Content -LiteralPath $resolved -Raw -Encoding UTF8|ConvertFrom-Json
  $resolvedHash=[string]$design.resolved_sha256
  $expectedResolvedHash=[string]$resolvedBudget.expected_run_parent_resolved_design_sha256
  if($expectedResolvedHash-and$resolvedHash-ne$expectedResolvedHash){
    throw "Compiled resolved design differs from the authorized run identity: expected=$expectedResolvedHash actual=$resolvedHash"
  }
  $axialTopology=[string]$design.axial_drive.topology
  $sourceExtension=if([IO.Path]::GetExtension($particleSourceInput)-ieq'.parquet'){'.parquet'}else{'.csv'}
  $particleSource=Join-Path $inputDir ('particle_source'+$sourceExtension)
  $phaseInputs=$null;$recordedSource=$null;$recordedSourceReceipt=$null
  if($null-ne$compiledRuntime-and$compiledRuntime.particle_source.PSObject.Properties.Name-contains'matched_source'){
    $phaseInputs=Copy-RfMatchedSourceInputs -Binding $compiledRuntime.particle_source.matched_source -InputDirectory $inputDir
    $particleSource=$phaseInputs.source
  }elseif($null-ne$compiledRuntime-and$compiledRuntime.particle_source.PSObject.Properties.Name-contains'recorded_source_receipt'){
    $recordedSource=$compiledRuntime.particle_source
    $receiptBinding=$recordedSource.recorded_source_receipt
    if([string]$recordedSource.canonical_table_format-cne'release_state_parquet_v1'-or
        [IO.Path]::GetFullPath([string]$recordedSource.path)-ne[IO.Path]::GetFullPath($particleSourceInput)-or
        -not$receiptBinding.path-or-not$receiptBinding.sha256){
      throw 'Resolved COMSOL recorded particle table or receipt binding differs.'
    }
    $particleSource=Join-Path $inputDir 'particle_source.parquet'
    $sourceIdentity=$null
    Copy-VerifiedRunInput -Source $particleSourceInput -Destination $particleSource -VerifiedIdentity ([ref]$sourceIdentity)|Out-Null
    if([string]$sourceIdentity.sha256-ine[string]$recordedSource.sha256){
      throw 'Resolved COMSOL recorded particle table differs from its frozen identity.'
    }
    $recordedSourceReceipt=Join-Path $inputDir 'particle_source_recorded_receipt.json'
    $receiptIdentity=$null
    Copy-VerifiedRunInput -Source ([string]$receiptBinding.path) -Destination $recordedSourceReceipt -VerifiedIdentity ([ref]$receiptIdentity)|Out-Null
    if([string]$receiptIdentity.sha256-ine[string]$receiptBinding.sha256){
      throw 'Resolved COMSOL recorded particle receipt differs from its frozen identity.'
    }
  }else{
    Copy-Item -LiteralPath $particleSourceInput -Destination $particleSource
  }
  $volumeSnapshotReceipt=$null;$volumeReceiptIdentity=$null
  if($null-ne$compiledRuntime-and$compiledRuntime.particle_source.PSObject.Properties.Name-contains'volume_snapshot_receipt'){
    $volumeBinding=$compiledRuntime.particle_source.volume_snapshot_receipt
    if($null-eq$volumeBinding-or-not($volumeBinding.PSObject.Properties.Name-contains'path')-or-not($volumeBinding.PSObject.Properties.Name-contains'sha256')){throw 'Resolved COMSOL volume receipt binding is invalid.'}
    $volumeSnapshotReceipt=Join-Path $inputDir 'particle_source_volume_snapshot_receipt.json'
    Copy-VerifiedRunInput -Source ([string]$volumeBinding.path) -Destination $volumeSnapshotReceipt -VerifiedIdentity ([ref]$volumeReceiptIdentity)|Out-Null
    if([string]$volumeReceiptIdentity.sha256-ne[string]$volumeBinding.sha256){throw 'Resolved COMSOL volume receipt differs from its frozen identity.'}
  }
  $sourceFamily=$null;$sourceFamilySha=$null
  if($sourceFamilyInput){
    $sourceFamily=Join-Path $inputDir 'particle_source_family.json'
    Copy-Item -LiteralPath $sourceFamilyInput -Destination $sourceFamily
    $sourceFamilySha=(Get-FileHash -LiteralPath $sourceFamily -Algorithm SHA256).Hash
  }
  $sourceMetadata=Join-Path $inputDir 'particle_source_metadata.json'
  Push-Location $codeRoot
  try{
    $env:PYTHONPATH=(@(Get-RunPythonImportRoots -RepoRoot $codeRoot)-join[IO.Path]::PathSeparator)
    $preflightArguments=@('-m','msplatform.components.rf_multipole.source_validation',
      '--source',$particleSource,'--resolved-design',$resolved,'--output',$sourceMetadata,'--solver','comsol')
    if($sourceFamily){
      $preflightArguments+=@('--source-family',$sourceFamily,
        '--operating-point',$OperatingPointId,
        '--expected-source-family-sha256',$sourceFamilySha)
    }
    if($phaseInputs){
      $preflightArguments+=$phaseInputs.preflight_arguments
    }
    if($recordedSourceReceipt){
      $preflightArguments+=@('--recorded-source-receipt',$recordedSourceReceipt,
        '--expected-recorded-receipt-sha256',([string]$receiptIdentity.sha256))
    }
    if($volumeSnapshotReceipt){$preflightArguments+=@('--volume-snapshot-receipt',$volumeSnapshotReceipt)}
    & $python @preflightArguments
    if($LASTEXITCODE-ne 0){throw 'Canonical particle source preflight failed.'}
  }finally{Remove-Item Env:PYTHONPATH -ErrorAction SilentlyContinue;Pop-Location}
  $sourceMeta=Get-Content -LiteralPath $sourceMetadata -Raw -Encoding UTF8|ConvertFrom-Json
  if($null-ne$recordedSource-and([string]$sourceMeta.source_storage_format-cne[string]$recordedSource.canonical_table_format-or
      [string]$sourceMeta.source_sha256-ine[string]$recordedSource.sha256-or
      [int]$sourceMeta.particle_count-ne[int]$recordedSource.particle_count)){
    throw 'COMSOL recorded particle table preflight differs from the frozen source binding.'
  }
  if($sourceFamily){
    $binding=$sourceMeta.operating_point_binding
    if($null-eq$binding -or
      [string]$binding.operating_point_id-ne$OperatingPointId -or
      [string]$binding.source_family_sha256-ne$sourceFamilySha
    ){throw 'Canonical particle source operating-point binding differs from the frozen runner input.'}
  }elseif($null-ne$sourceMeta.operating_point_binding){
    throw 'Canonical particle source reported an unexpected operating-point binding.'
  }

  $numerics=Join-Path $inputDir 'solver_numerics.json'
  $solverNumericsDocument=[ordered]@{schema_version=1;role='multipole_comsol_solver_numerics';
    stationary_linear_solver_backend=$authorizedBackend;
    electric_potential_element_order=$authorizedElementOrder;
    mesh=$authorizedNumerics.mesh;
    trajectory=$authorizedNumerics.trajectory}
  if($authorizedBackend-eq'cg_amg'){
    $solverNumericsDocument.stationary_iterative_solver=$authorizedIterativeSolver
  }
  $solverNumericsDocument|
    ConvertTo-Json -Depth 5|Set-Content -LiteralPath $numerics -Encoding UTF8
  $evidence=$null
  if(-not[string]::IsNullOrWhiteSpace($EvidenceContractPath)){
    $evidence=Join-Path $inputDir 'evidence_contract.json'
    Copy-Item -LiteralPath ([IO.Path]::GetFullPath($EvidenceContractPath)) -Destination $evidence
  }

  $extractionScience=Join-Path $inputDir 'finite_extraction_science.json'
  $projectScience='import json,sys;from pathlib import Path;from msplatform.components.rf_multipole.finite_extraction import project_finite_extraction_science;read=lambda p:json.loads(Path(p).read_text(encoding="utf-8-sig"));Path(sys.argv[4]).write_text(json.dumps(project_finite_extraction_science(read(sys.argv[1]),read(sys.argv[2]),read(sys.argv[3])),allow_nan=False),encoding="utf-8")'
  Invoke-RunToolRootContext -RepoRoot $codeRoot -Operation {
    & $python -B -c $projectScience $resolved $numerics $sourceMetadata $extractionScience
    if($LASTEXITCODE-ne0){throw 'Frozen finite extraction science projection failed.'}
  }
  $workerState.artifact_run_dir=[string]$workerPackage.artifact_run_dir
  $sourceWirePath=Join-Path $workerState.native_work 'finite_source_wire.csv'
  $outputs=New-FiniteComsolWirePaths -Directory $workerState.native_work
  $workerState.private_wire_paths=@($outputs.Values)+@($sourceWirePath)
  $metrics=Join-Path $resultDir 'finite_3d_transport_metrics.json'
  $plot=Join-Path $resultDir 'finite_3d_transport.png'
  $model=Join-Path $resultDir 'finite_3d_transport.mph'
  $report=Join-Path $logDir 'comsol_finite_3d_transport.txt';$evaluation=Join-Path $resultDir 'evidence_evaluation.json'
  if($StopStage-ceq'transport'){
    $workerState.release_mapping=@{private=(Join-Path $workerState.native_work 'release_source_mapping.json');
      target=(Join-Path $resultDir 'release_source_mapping.parquet');report=$report;model=$model;code_root=$codeRoot;python=$python}
  }
  $task=Join-Path $codeRoot 'src\msplatform\adapters\comsol\matlab\solve_finite_3d_transport.m'
  $configDocument=[ordered]@{schema_version=2;role='multipole_resolved_comsol_run_config';run_id=$RunId;project=$ProjectId;
    mode='resolved_design_transport';project_root=$profile.project_root;
    artifact_retention=[ordered]@{policy_version=1;class=$RetentionClass;
      reason=$(if($RetentionClass-eq'compact'){$null}else{$RetentionReason})};
    provenance=[ordered]@{parent_resolved_design_sha256=$resolvedHash;particle_source_sha256=$sourceMeta.source_sha256;
      source_family_sha256=$sourceFamilySha;volume_snapshot_receipt_origin=$(if($volumeSnapshotReceipt){$volumeBinding}else{$null});volume_snapshot_receipt_sha256=$(if($volumeReceiptIdentity){[string]$volumeReceiptIdentity.sha256}else{$null});operating_point_id=$(if($sourceFamily){$OperatingPointId}else{$null});
      particle_source_operating_point_binding=$sourceMeta.operating_point_binding};
    inputs=[ordered]@{design_profiles=$profiles;
      engineering_budget=$engineeringBudget;
      design_profile_resolution=$profileResolution;design_request=$request;design_variables=$variables;
      optimization_envelope=$envelope;operating_mode_registry=$modeRegistry;
      multipole_resolved_design=$resolved;particle_source=$particleSource;
      particle_source_metadata=$sourceMetadata;particle_source_family=$sourceFamily;particle_source_volume_snapshot_receipt=$volumeSnapshotReceipt;
      solver_numerics=$numerics;finite_extraction_science=$extractionScience;code_inventory=$codeInventory;
      evidence_contract=$evidence;comsol_task=$task};
    parameters=[ordered]@{model_level='L3';runtime_profile_id=$RuntimeProfileId;design_profile_id=$DesignProfileId;
      operating_mode_id=$modeId;
      operating_point_id=$(if($sourceFamily){$OperatingPointId}else{$null});mesh_convergence=$false;
      stop_stage=$StopStage}}
  if($StopStage-eq'transport'){
    $configDocument.parameters.transport_table_format='rf_transport_parquet_v1'
    $configDocument.parameters.release_mapping_format='comsol_finite_release_mapping_parquet_v1'
  }
  if($recordedSourceReceipt){
    $configDocument.inputs.particle_source_recorded_receipt=$recordedSourceReceipt
    $configDocument.provenance.particle_source_recorded_receipt_sha256=[string]$receiptIdentity.sha256
  }
  if($phaseInputs){
    $proof=$sourceMeta.phase_matched_source
    $configDocument.provenance.particle_source_authority_sha256=[string]$proof.baseline_source_sha256
    $configDocument.provenance.particle_source_phase_proof_sha256=[string]$proof.proof_sha256
    $configDocument.provenance.particle_source_phase_matched=$true
    if($null-ne$proof.target_kinetic_energy_eV){
      $configDocument.provenance.particle_source_target_kinetic_energy_eV=$proof.target_kinetic_energy_eV
      $configDocument.provenance.particle_source_direction_and_birth_time_preserved=$true
    }
    $configDocument.inputs.particle_source_authority=$phaseInputs.baseline_source
    $configDocument.inputs.particle_source_phase_proof=$phaseInputs.proof
    if($phaseInputs.ContainsKey('n1000_reference')){
      $configDocument.inputs.particle_source_n1000_reference=$phaseInputs.n1000_reference
    }
  }
  foreach($key in @($configDocument.inputs.Keys)){
    if($configDocument.inputs[$key]-is[string]){$configDocument.inputs[$key]=Convert-RfStoreWorkerPath $workerPackage $configDocument.inputs[$key]}
  }
  # The worker contributes science only; the Python owner retains paths and request inputs.
  Write-RunJson -Atomic -Path $package.configuration_contribution -Value $configDocument -Depth 100

  $resourceUsage=Join-Path $resultDir 'resource_usage.json'
  $workerState.usage_path=$resourceUsage
  $workerState.launcher_receipt=Join-Path $logDir 'comsol_launcher_completion.json'
  $workerState.phase_timings.prepare=$workerState.timer.Elapsed.TotalSeconds
  $workerState.phase='native';$nativeStart=$workerState.timer.Elapsed.TotalSeconds
  try{
    $env:SIMULATION_PYTHON_EXE=$python
    $env:MULTIPOLE_FINITE_EXTRACTION_SCIENCE=$extractionScience
    $env:MULTIPOLE_RESOLVED_DESIGN=$resolved;$env:MULTIPOLE_SOLVER_NUMERICS=$numerics
    $solverSourceWire=Get-FiniteComsolSourceWire -SourcePath $particleSource -MetadataPath $sourceMetadata -WirePath $sourceWirePath -CodeRoot $codeRoot -Python $python
    $env:MULTIPOLE_L3_PARTICLE_SOURCE=$solverSourceWire;$env:MULTIPOLE_L3_PARTICLE_SOURCE_METADATA=$sourceMetadata
    $env:MULTIPOLE_L3_RUNTIME_DIR=$runtimeDir;$env:MULTIPOLE_L3_EVENTS=$outputs.events
    $env:MULTIPOLE_L3_TRAJECTORIES=$outputs.trajectories;$env:MULTIPOLE_L3_METRICS=$metrics
    $env:MULTIPOLE_L3_PLOT=$plot;$env:MULTIPOLE_L3_MODEL=$model
    $env:MULTIPOLE_L3_PRIMARY_CANONICAL_STATE=$outputs.primary_canonical
    $env:MULTIPOLE_L3_CONTROL_CANONICAL_STATE=$outputs.control_canonical
    $env:MULTIPOLE_L3_SOLVER_PROGRESS_DIR=$solverProgressDir
    $env:MULTIPOLE_L3_STOP_STAGE=$StopStage
    $env:MULTIPOLE_L3_MAXIMUM_MESH_CELLS=if($null-ne$maximumMeshCells){[string]$maximumMeshCells}else{''}
    $pwsh=(Get-Process -Id $PID).Path
    if($workerState.host_lease.inherited){
      # A child may inherit a heavy owner, but cannot release or upgrade someone else's light grant.
      Assert-HostResourceHeavyStage -Lease $workerState.host_lease
    }else{
      Close-FiniteComsolStage -State $workerState
    }
    try{
      $workerState.native_attempted=$true
      . (Join-Path $codeRoot 'src/msplatform/adapters/comsol/launcher/resolve_comsol_64.ps1')
      $comsolLauncherParameters=Get-ComsolLauncherParameters -HostContext $script:HostResourceExecutionContext -WorkingDirectory $codeRoot
      $solverProcess=Invoke-ResourceBudgetedProcess -Limits $resolvedBudget.limits `
        -RunDir $workerState.artifact_run_dir -TrackedScratch $workerState.native_work -UsagePath $resourceUsage -FilePath $pwsh -ArgumentList @(
          '-NoProfile','-NonInteractive','-File',(Join-Path $codeRoot 'src\msplatform\adapters\comsol\launcher\run_comsol_r2025b.ps1'),
          '-HostContextJson',$comsolLauncherParameters.HostContextJson,'-WorkingDirectory',$comsolLauncherParameters.WorkingDirectory,
          '-ComsolLauncherPath',$comsolLauncherParameters.ComsolLauncherPath,'-MatlabRootPath',$comsolLauncherParameters.MatlabRootPath,
          '-TaskScript',$task,'-ReportPath',$report,'-StartupAttempts','1','-RunId',$RunId,'-CompletionPath',$workerState.launcher_receipt)
      $workerState.wrapper_observation=@{exit_confirmed=$true;returncode=[int]$solverProcess.exit_code;
        process_id=[int]$solverProcess.root_process_id;process_started_at_utc_ticks=[long]$solverProcess.root_process_started_at_utc_ticks}
    }catch{
      $data=$_.Exception.Data
      if($data.Contains('observed_process_exit_confirmed')-and$data.Contains('observed_process_returncode')-and
         $data.Contains('observed_process_id')-and$data.Contains('observed_process_started_at_utc_ticks')){
        $workerState.wrapper_observation=@{exit_confirmed=$data['observed_process_exit_confirmed'];returncode=$data['observed_process_returncode'];
          process_id=$data['observed_process_id'];process_started_at_utc_ticks=$data['observed_process_started_at_utc_ticks']}
      }
      throw
    }
    try{$null=Get-FiniteComsolWriterCompletion -State $workerState -RunId $RunId}
    catch{
      $proofFailure=$_
      if($solverProcess.resource_budget_exceeded-or$solverProcess.exit_code-ne0){
        $resourceBudgetExceeded=[bool]$solverProcess.resource_budget_exceeded
        $nativeReason=@(Get-Content -LiteralPath $report -Tail 60 -ErrorAction SilentlyContinue)-join "`n"
        $primaryMessage=if($resourceBudgetExceeded){'COMSOL resource budget exceeded.'}else{"COMSOL finite 3D multipole transport failed. Report=$report`n$nativeReason"}
        $primary=[InvalidOperationException]::new($primaryMessage)
        $primary.Data['writer_completion_error']=$proofFailure.Exception.Message
        throw $primary
      }
      throw
    }
    if($solverSourceWire-ceq$sourceWirePath){Remove-Item -LiteralPath $sourceWirePath -Force -ErrorAction SilentlyContinue}
    if($null-eq$workerState.host_lease){$workerState.host_lease=Enter-HostExecutionLease -StatePath $workspacePaths.host_resource_state_path -Role COMSOL -Stage postprocess -RunId $RunId}
    if($solverProcess.resource_budget_exceeded){
      $resourceBudgetExceeded=$true
      throw 'COMSOL resource budget exceeded.'
    }
    if($null-ne$maximumMeshCells){
      try{
        $meshCells=Assert-MultipoleMeshCellBudgetReport -Path $report `
          -MaximumMeshCells $maximumMeshCells
      }catch{
        if([string]$_.Exception.Data['limit_name']-eq'maximum_mesh_cells'){
          $resourceBudgetExceeded=$true
          $usage=Get-Content -LiteralPath $resourceUsage -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
          $usage.status='resource_budget_exceeded'
          $usage.failure_class='resource_budget_exceeded'
          $usage.limit_name='maximum_mesh_cells'
          $usage.mesh_cells=[int64]$_.Exception.Data['measured_value']
          Write-ResourceUsage -Usage $usage -Path $resourceUsage
        }
        throw
      }
    }
    if($solverProcess.exit_code-ne 0){
      $nativeReason=@(Get-Content -LiteralPath $report -Tail 60 -ErrorAction SilentlyContinue)-join "`n"
      throw "COMSOL finite 3D multipole transport failed. Report=$report`n$nativeReason"
    }
  }finally{$workerState.phase_timings.native=$workerState.timer.Elapsed.TotalSeconds-$nativeStart}
  $workerState.phase='analysis';$analysisStart=$workerState.timer.Elapsed.TotalSeconds
  if($StopStage-eq'mesh_build'){
    try{
      $expectedMeshStrategy='selected_region_free_tetrahedral'
      if($solverNumericsDocument.mesh.PSObject.Properties.Name-contains'strategy'){
        $expectedMeshStrategy=[string]$solverNumericsDocument.mesh.strategy
      }
      $meshCells=Assert-MultipoleMeshBuildReport -Path $report -ExpectedMeshStrategy $expectedMeshStrategy
    }catch{
      if([string]$_.Exception.Data['limit_name']-eq'maximum_mesh_cells'){
        $resourceBudgetExceeded=$true
        $usage=Get-Content -LiteralPath $resourceUsage -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
        $usage.status='resource_budget_exceeded'
        $usage.failure_class='resource_budget_exceeded'
        $usage.limit_name='maximum_mesh_cells'
        $usage.mesh_cells=[int64]$_.Exception.Data['measured_value']
        Write-ResourceUsage -Usage $usage -Path $resourceUsage
      }
      throw
    }
    $summaryDocument=[ordered]@{schema_version=1;role='multipole_finite_3d_transport_summary';status='success';
      qualification_status='UNQUALIFIED_MESH_BUILD_DIAGNOSTIC_ONLY';project_id=$ProjectId;
      design_profile_id=$DesignProfileId;parent_resolved_design_sha256=$resolvedHash;
      model_level='L3';stop_stage='mesh_build';field_physics_created=0;field_studies_created=0;
      field_solutions_created=0;particle_physics_created=0;particle_studies_created=0}
    if($null-ne$maximumMeshCells){
      $summaryDocument.mesh_cells=$meshCells
      $summaryDocument.maximum_mesh_cells=$maximumMeshCells
    }
    $summaryDocument|ConvertTo-Json -Depth 5|Set-Content -LiteralPath $summary -Encoding UTF8
    $outputs=@($report,$summary,$resourceUsage)|Where-Object{Test-Path -LiteralPath $_ -PathType Leaf}
    $outputs+=@(Get-ChildItem -LiteralPath $solverProgressDir -File|ForEach-Object{$_.FullName})
    $workerState.phase_timings.analysis=$workerState.timer.Elapsed.TotalSeconds-$analysisStart
    $summaryDocument=Get-Content -LiteralPath $summary -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    $null=Write-FiniteComsolCompletion -Context $storeRequest -State $workerState -RunId $RunId -Status success -Summary $summaryDocument -Outputs $outputs -Required @($report)
    $hostExecutionOutcome='success'
    Write-Output "MULTIPOLE_COMSOL_RESOLVED=PASS PROJECT=$ProjectId PROFILE=$DesignProfileId RUN_ID=$RunId STOP_STAGE=mesh_build QUALIFICATION=UNQUALIFIED"
    return
  }
  try{
    $typed=Publish-FiniteComsolTables -Wires $outputs -ResultDir $resultDir -CodeRoot $codeRoot -Python $python -AnalysisLimits $resolvedBudget.limits -State $workerState
  }finally{
    if(-not$workerState.writer_unknown){foreach($wire in $outputs.Values){Remove-Item -LiteralPath $wire -Force -ErrorAction SilentlyContinue}}
  }
  $analysisNativeOutputs=@($plot,$model,
    $resourceUsage,$report,$typed.budget_usage)+@($typed.outputs)
  $analysisNativeOutputs+=@(Get-ChildItem -LiteralPath $solverProgressDir -File|ForEach-Object FullName)
  Invoke-FiniteComsolAnalysis -OwnerContext $workerPackage -OwnerState $workerState -RunId $RunId -ProjectId $ProjectId `
    -DesignProfileId $DesignProfileId -Python $python -RepoRoot $repoRoot -CodeRoot $codeRoot -Resolved $resolved `
    -Numerics $numerics -ParticleSource $particleSource -SourceMetadata $sourceMetadata -Events $typed.exports.events.path -PrimaryState $typed.exports.primary_state.path -ControlState $typed.exports.control_state.path -Evidence $evidence `
    -AxialTopology $axialTopology -ResolvedHash $resolvedHash -ResultDir $resultDir -Summary $summary -NativeOutputs $analysisNativeOutputs -Required (@($report,$typed.budget_usage)+@($typed.outputs))
  $hostExecutionOutcome='success'

}catch{
  $comsolRunFailure=$_
  if($workerState.phase-eq'analysis'){$workerState.phase_timings.analysis=$workerState.timer.Elapsed.TotalSeconds-$analysisStart}
  elseif($workerState.phase-eq'prepare'){$workerState.phase_timings.prepare=$workerState.timer.Elapsed.TotalSeconds}
  if($workerState.finalization_started){throw $comsolRunFailure}
  $hostExecutionOutcome=if($resourceBudgetExceeded){'interrupted'}else{'failed'}
  if($null-ne$workerPackage){
    $failedSummary=[ordered]@{schema_version=1;role='multipole_finite_3d_transport_summary';failure_stage=$workerState.phase;
      failure_reason=$comsolRunFailure.Exception.Message;recovery_action='inspect_failure'}
    $failureOutputs=@(foreach($directory in @($resultDir,$logDir)){
      if(Test-Path -LiteralPath $directory){
        Get-ChildItem -LiteralPath $directory -Recurse -File|
          Select-Object -ExpandProperty FullName
      }
    })
    try{$null=Write-FiniteComsolCompletion -Context $storeRequest -State $workerState -RunId $RunId -Status $hostExecutionOutcome -Summary $failedSummary -Outputs $failureOutputs -OriginalFailure $comsolRunFailure}
    catch{$comsolRunFailure.Exception.Data['failure_closure_error']=$_.Exception.Message;Write-Warning "COMSOL failure closure also failed: $($_.Exception.Message)"}
  }
  throw $comsolRunFailure
}finally{
  Restore-RunEnvironment -Names $environmentNames -Snapshot $oldEnvironment
  $env:PYTHONPATH=$initialPythonPath
}
