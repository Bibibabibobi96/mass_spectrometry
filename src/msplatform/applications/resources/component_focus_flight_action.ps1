[CmdletBinding()]
param([Parameter(Mandatory)][string]$PackagePath,[Parameter(Mandatory)][string]$RunId,[Parameter(Mandatory)][string]$PABuildRunPath,[Parameter(Mandatory)][string]$RuntimeControllerPath,[Parameter(Mandatory)][string]$CampaignPath,[Parameter(Mandatory)][string]$ReleaseSpecPath,[Parameter(Mandatory)][string]$WorkspaceRoot,[Parameter(Mandatory)][string]$ArtifactRoot,[Parameter(Mandatory)][string]$EventsWire,[string]$PythonExe='',[ValidateSet('native','zone1_ideal','zone2_ideal','full_ideal')][string]$FieldMode='native',[string]$SimionExe='')
# Store-stage scientific action, not a public run/lifecycle entrypoint.
Set-StrictMode -Version Latest;$ErrorActionPreference='Stop'
$workspaceRoot=(Resolve-Path -LiteralPath $WorkspaceRoot).Path;$artifactRoot=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ArtifactRoot)
$python=if($PythonExe){[IO.Path]::GetFullPath($PythonExe)}elseif($env:SIMULATION_PYTHON_EXE){[IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE)}else{throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required'}
$packageRootText=& $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if($LASTEXITCODE-ne0){throw 'Installed msplatform package is unavailable.'};$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$entryPackageRoot=Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
if(-not[string]::Equals($packageRoot,[IO.Path]::GetFullPath($entryPackageRoot),[StringComparison]::OrdinalIgnoreCase)){throw 'Selected Python msplatform package differs from the entry package.'}
$repoRoot=Split-Path -Parent $packageRoot
$executionResources=Join-Path $packageRoot 'execution/resources';$simionResources=Join-Path $packageRoot 'adapters/simion/resources'
. (Join-Path $executionResources 'require_powershell7.ps1');. (Join-Path $executionResources 'run_artifact_support.ps1')
$pathContext=Resolve-WorkspacePaths -SourceRoot $workspaceRoot -ArtifactRoot $artifactRoot -Python $python;$artifactRoot=[string]$pathContext.artifact_root;$componentArtifactRoot=Resolve-RunArtifactRoot -ArtifactRoot $artifactRoot -OwnerKind component -OwnerId orthogonal_accelerator -Python $python
$hostContext=@{workspace=$workspaceRoot;python_executable=$python;host_state_path=[string]$pathContext.host_resource_state_path;policy_path=(Join-Path $executionResources 'host_resource_policy.json')};. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
if(-not$SimionExe){$SimionExe=Join-Path $env:ProgramFiles 'SIMION-2020\simion.exe'};if(-not(Test-Path $SimionExe)){throw 'SIMION executable is missing'}

. (Join-Path $PSScriptRoot 'focus_python.ps1')
. (Join-Path $executionResources 'resource_process_support.ps1')
function Invoke-OaFocusNativeFly {
 param([string]$SimionExe,[string]$Solver,[string]$RunDir,[string]$Logs,[string]$RunId,
       $TrajectoryQuality,[string]$Fly,[string]$Iob,[string]$EventsWire)
 $selected=(Resolve-Path -LiteralPath $SimionExe).Path
 if([IO.Path]::GetFileName($selected)-ine'simion.exe'-or-not(Test-Path -LiteralPath $selected -PathType Leaf)){
   throw 'Focus Fly requires the selected SIMION executable'
 }
 if(-not[IO.Path]::IsPathFullyQualified($EventsWire)){throw 'Focus Fly requires the explicit private events wire path'}
 $wire=[IO.Path]::GetFullPath($EventsWire)
 if(Test-Path -LiteralPath $wire){throw 'Focus Fly private events wire already exists'}
 $usage=Join-Path $Logs 'focus_fly_process.json'
 if(Test-Path -LiteralPath $usage){throw 'Focus Fly process receipt already exists'}
 $argv=@('--nogui','--noprompt','fly','--trajectory-quality',[string]$TrajectoryQuality,
          '--particles',(ConvertTo-GateProcessArgument $Fly),'--programs','1',
          '--retain-trajectories','0',(ConvertTo-GateProcessArgument $Iob))
 $operation=@{run_id=$RunId;role='SIMION';stage='oa_focus_fly'}
 # The existing outer action owns the heavy lease and budget. Observe the actual Fly child here.
 $active=Join-Path ([IO.Path]::GetDirectoryName($wire)) 'fly-writer-active'
 [IO.File]::Open($active,[IO.FileMode]::CreateNew,[IO.FileAccess]::Write,[IO.FileShare]::None).Dispose()
 $observed=Invoke-ResourceBudgetedProcess -Limits $null -RunDir $RunDir -UsagePath $usage `
   -FilePath $selected -ArgumentList $argv -WorkingDirectory $Solver `
   -RedirectStandardOutput (Join-Path $Logs 'focus.log') -RedirectStandardError (Join-Path $Logs 'focus.stderr.log') `
   -Environment @{MSPLATFORM_OA_FOCUS_EVENTS_WIRE=$wire} -RequireImmutableInputDrain -ProcessObservationMetadata $operation `
   -OnStartFailure ({ [IO.File]::Delete($active) }.GetNewClosure())
 if(-not(Test-Path -LiteralPath $usage -PathType Leaf)){throw 'Focus Fly process receipt is missing'}
 $receipt=Get-Content -LiteralPath $usage -Raw -Encoding utf8|ConvertFrom-Json -AsHashtable
 $start=$receipt.process_start;$stop=$receipt.last_process_observation;$sample=$stop.sample
 if($observed.root_process_id-le0-or$observed.root_process_started_at_utc_ticks-le0-or
    $start.identity_status-cne'known'-or$start.actual_image_status-cne'known'-or
    -not[string]::Equals($start.requested_executable,$selected,[StringComparison]::OrdinalIgnoreCase)-or
    -not[string]::Equals($start.actual_image_path,$selected,[StringComparison]::OrdinalIgnoreCase)-or
    $start.operation.run_id-cne$RunId-or$start.operation.role-cne$operation.role-or
    $start.operation.stage-cne$operation.stage-or
    $start.root_process_id-ne$observed.root_process_id-or
    $start.root_process_started_at_utc_ticks-ne$observed.root_process_started_at_utc_ticks-or
    $stop.root_process_id-ne$observed.root_process_id-or
    $stop.root_process_started_at_utc_ticks-ne$observed.root_process_started_at_utc_ticks-or
    $stop.wait_phase-cne'immutable_drain_confirmed_empty'-or$stop.wait_reason-cne'confirmed_empty'-or
    $stop.root_exit_confirmed-isnot[bool]-or-not$stop.root_exit_confirmed-or
    $sample.ancestry_complete-isnot[bool]-or-not$sample.ancestry_complete-or
    @($sample.active_process_ids).Count-ne0-or@($sample.unknown_ancestry_process_ids).Count-ne0){
   throw 'Focus Fly native process stop is unverified'
 }
 [IO.File]::Delete($active)
 if($observed.exit_code-ne0-or$observed.resource_budget_exceeded){throw 'SIMION flight failed'}
}
$family=(Resolve-Path $PABuildRunPath).Path;$paManifest=Get-Content -LiteralPath (Join-Path $family 'run_manifest.json') -Raw -Encoding UTF8|ConvertFrom-Json;$paStatus=[string]$paManifest.status;if($paStatus-notin@('success','checkpoint')){throw 'Provider focus-PA manifest is neither reusable success nor retained runtime checkpoint'};& $python -I -B -c 'from msplatform.execution.manifest_verification import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)' (Join-Path $family 'run_manifest.json') --require-status $paStatus --require-project orthogonal_accelerator --require-mode component_focus_pa_build;if($LASTEXITCODE-ne0){throw 'Provider focus-PA manifest verification failed'}
$result=Get-Content -Raw (Join-Path $family 'results\component_focus_pa_result.json')|ConvertFrom-Json;$disposition=if($null-ne$result.PSObject.Properties['disposition']){[string]$result.disposition}else{''};$published=(@('published','hit')-contains$disposition)-or($result.status-eq'published'-and$result.action_required-eq'complete');if(-not$published){throw 'Focus PA is not a published cache generation'}
 $plan=Join-Path $family 'results\component_focus_pa_plan.json';if(-not(Test-Path $plan)){throw 'Provider focus PA plan is missing'};$planDocument=Get-Content -Raw $plan|ConvertFrom-Json -Depth 30;$electrodeCount=[int]$planDocument.electrode_count;$generation=(Resolve-Path $result.generation_directory).Path;$manifestPath=if(Test-Path -LiteralPath (Join-Path $generation 'cache_manifest.json')){Join-Path $generation 'cache_manifest.json'}else{Join-Path $generation 'focus_manifest.json'};$manifest=Get-Content -Raw $manifestPath|ConvertFrom-Json;$expectedNames=@('orthogonal_accelerator_focus.pa#')+@(0..$electrodeCount|ForEach-Object{"orthogonal_accelerator_focus.pa$_"})+@(1..$electrodeCount|ForEach-Object{"orthogonal_accelerator_focus.response$_.pa"})+@('orthogonal_accelerator_focus.standalone_responses.json');$expectedNames=@($expectedNames|Sort-Object);if((@($manifest.files|ForEach-Object{$_.name})-join ',')-ne($expectedNames-join ',')){throw 'Published provider cache inventory lacks its exact standalone response bank'};$controller=(Resolve-Path -LiteralPath $RuntimeControllerPath).Path;if([IO.Path]::GetFullPath($controller).StartsWith([IO.Path]::GetFullPath($generation)+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)){throw 'Flight refuses a controller inside the published cache generation'};$runtimeDirectory=Split-Path -Parent $controller;$runtimeNames=@(Get-ChildItem -LiteralPath $runtimeDirectory -File|ForEach-Object{$_.Name}|Sort-Object);$expectedRuntimeNames=@(0..$electrodeCount|ForEach-Object{"orthogonal_accelerator_focus.pa$_"});if(($runtimeNames-join ',')-ne(($expectedRuntimeNames|Sort-Object)-join ',')){throw 'Private runtime family inventory differs from the provider electrode namespace'}
$campaign=(Resolve-Path -LiteralPath $CampaignPath).Path;$package=Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8|ConvertFrom-Json
if(-not[IO.Path]::IsPathFullyQualified($EventsWire)){throw 'Focus requires an absolute events wire path'}
$wireDir=Get-Item -LiteralPath ([IO.Path]::GetDirectoryName([IO.Path]::GetFullPath($EventsWire)))
$workRoot=Get-Item -LiteralPath (Join-Path $artifactRoot 'work')
if(-not $wireDir.PSIsContainer -or ($wireDir.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
   -not $workRoot.PSIsContainer -or ($workRoot.Attributes -band [IO.FileAttributes]::ReparsePoint) -or
   $wireDir.Parent.FullName-ine$workRoot.FullName -or $wireDir.FullName-ine(Get-Location).ProviderPath -or
   [IO.Path]::GetFileName($EventsWire)-cne'events.csv'){
 throw 'Focus requires a private owner-created native wire directory'
}
try{$run=$package.run_dir;$inputs=$package.input_dir;$solver=Join-Path $run 'simion';$results=$package.result_dir;$logs=$package.log_dir
 New-Item -ItemType Directory -Path $solver -Force|Out-Null
 $campaignTemplate=Join-Path $inputs 'campaign_template.json';$runCampaign=Join-Path $inputs 'campaign.json';Copy-VerifiedRunInput $campaign $campaignTemplate|Out-Null;Copy-VerifiedRunInput $plan (Join-Path $inputs 'component_focus_pa_plan.json')|Out-Null;Copy-VerifiedRunInput (Join-Path $simionResources 'scientific_event_csv.lua') (Join-Path $solver 'component_focus.scientific_event_csv.lua')|Out-Null;Copy-VerifiedRunInput (Join-Path $simionResources 'component_focus.lua') (Join-Path $solver 'component_focus.lua')|Out-Null;Copy-VerifiedRunInput (Join-Path $simionResources 'build_component_focus_iob.lua') (Join-Path $solver 'build_component_focus_iob.lua')|Out-Null
 $releaseSpec=Join-Path $inputs 'release_spec.json';$c=Get-Content -Raw $campaignTemplate|ConvertFrom-Json;Copy-VerifiedRunInput (Resolve-Path -LiteralPath $ReleaseSpecPath).Path $releaseSpec|Out-Null;$c.release_spec=(Get-Content -Raw $releaseSpec|ConvertFrom-Json);$c|ConvertTo-Json -Depth 12|Set-Content $runCampaign -Encoding utf8;$p=Get-Content -Raw (Join-Path $inputs 'component_focus_pa_plan.json')|ConvertFrom-Json;$paSpan=@($p.numerical_domain.span_mm);$storedSpan=@($p.numerical_domain.stored_span_mm);if($paSpan.Count-ne3-or$storedSpan.Count-ne3){throw 'Provider PA span metadata is invalid'};for($i=0;$i-lt3;$i++){if([double]$paSpan[$i]-ne[double]$manifest.identity.grid_phase.pa_span_mm[$i]-or[double]$storedSpan[$i]-ne[double]$manifest.identity.grid_phase.stored_span_mm[$i]){throw 'Published PA span differs from provider plan'}};$resolvedProjection=$c.simion_projection.PSObject.Copy();$resolvedProjection.local_pa_span_mm=@($paSpan);$resolvedProjection.local_exit_z_mm=[double]$p.numerical_domain.local_exit_z_mm;$projectionPath=Join-Path $inputs 'resolved_projection.json';$resolvedProjection|ConvertTo-Json -Depth 12|Set-Content $projectionPath -Encoding utf8;$originX=[double]$p.numerical_domain.iob_origin_mm[0];$originY=[double]$p.numerical_domain.iob_origin_mm[1]+[double]$c.operating_point.instance_center_y_mm;$originZ=[double]$p.numerical_domain.iob_origin_mm[2];$focusPython=Initialize-FocusFrozenPython -PackageRoot $packageRoot -RunConfig $package.run_config -Python $python -CampaignPath $runCampaign -InputNames @('campaign_template.json','campaign.json','component_focus_pa_plan.json','release_spec.json','resolved_projection.json');$release=Join-Path $inputs 'release.parquet';$releaseReceipt=Join-Path $inputs 'release_receipt.json';Invoke-FocusFrozenPython -Python $python -CodeRoot $focusPython.code_root -OriginsPath $focusPython.origins_path -Module msplatform.particle_release.cylinder -Arguments @('--materialize',$releaseSpec,'--state-table',$release,'--receipt',$releaseReceipt);if($LASTEXITCODE-ne0){throw 'Common ion release failed'}
 $fly=Join-Path $solver 'component_focus_input.fly2';$sourceStates=Join-Path $solver 'component_focus.source_states.lua';$sourceReceipt=Join-Path $results 'source_projection.json';Invoke-FocusFrozenPython -Python $python -CodeRoot $focusPython.code_root -OriginsPath $focusPython.origins_path -Module msplatform.applications.oa_focus_flight -Arguments @('--release-receipt',$releaseReceipt,'--campaign',$runCampaign,'--provider-plan',(Join-Path $inputs 'component_focus_pa_plan.json'),'--resolved-projection',$projectionPath,'--fly2',$fly,'--source-states',$sourceStates,'--receipt',$sourceReceipt);if($LASTEXITCODE-ne0){throw 'SIMION source projection failed'}
 $frozenConfig=Get-Content -LiteralPath $package.run_config -Raw -Encoding utf8|ConvertFrom-Json -AsHashtable;$frozenConfig.inputs['release.parquet']=Join-Path (Split-Path -Parent $package.run_config) 'inputs/release.parquet';$frozenConfig|ConvertTo-Json -Depth 100|Set-Content -LiteralPath $package.run_config -Encoding utf8
 $testPlaneLibrary=Join-Path (Split-Path -Parent $SimionExe) 'examples\test_plane\testplanelib.lua';if(-not(Test-Path -LiteralPath $testPlaneLibrary -PathType Leaf)){throw 'SIMION official test_plane library is required'};Copy-VerifiedRunInput $testPlaneLibrary (Join-Path $solver 'testplanelib.lua')|Out-Null
 $op=Join-Path $solver 'component_focus.operating_point.lua';$volts=($c.operating_point.electrode_voltages_v|ForEach-Object{[string]$_}) -join ',';@("return { voltages={ $volts }, field_mode='$FieldMode', trajectory_quality=$($c.numerics.trajectory_quality), maximum_step_us=$($c.numerics.maximum_step_us), particle_count=$($c.release_spec.particle_count), focus_plane_tolerance_mm=$($c.acceptance.focus_plane_tolerance_mm), local_exit_z_mm=$($p.numerical_domain.local_exit_z_mm), focus_plane_offset_from_exit_mm=$($c.operating_point.focus_plane_offset_from_exit_mm), focus_plane_local_z_mm=$($p.numerical_domain.focus_plane_local_z_mm), grid1_local_z_mm=$($p.layout.local_exit_z_mm + $p.layout.gap_2_mm), repeller_local_z_mm=$($p.layout.local_repeller_z_mm) }")|Set-Content $op -Encoding ascii
 $seed=Join-Path $simionResources '1_instance_seed.iob';$iob=Join-Path $solver 'component_focus.iob';&$SimionExe --nogui --noprompt lua (Join-Path $solver 'build_component_focus_iob.lua') -- $seed $controller $iob (Join-Path $solver 'component_focus.lua') $fly $originX $originY $originZ 2>&1|Tee-Object (Join-Path $logs 'iob_build.log');if($LASTEXITCODE-ne0){throw 'IOB build failed'}
 Invoke-OaFocusNativeFly -SimionExe $SimionExe -Solver $solver -RunDir $run -Logs $logs -RunId $RunId -TrajectoryQuality ($c.numerics.trajectory_quality) -Fly $fly -Iob $iob -EventsWire $EventsWire
 $events=(Resolve-Path -LiteralPath $EventsWire).Path
 if((Get-Item -LiteralPath $events).Length-le0){throw 'SIMION did not produce component-focus observations'}
 $analysis=Join-Path $results 'focus_analysis.json'
 $observationTable=Join-Path $results 'focus_observations.parquet'
 Invoke-FocusFrozenPython -Python $python -CodeRoot $focusPython.code_root -OriginsPath $focusPython.origins_path -Module msplatform.applications.oa_focus_results -Arguments @('--component-contract',(Join-Path $focusPython.code_root 'src/msplatform/components/orthogonal_accelerator/component_contract.json'),'--events',$events,'--release-receipt',$releaseReceipt,'--campaign',$runCampaign,'--output',$analysis,'--observations',$observationTable)
   $analysisExit=$LASTEXITCODE
   if($analysisExit-ne0-and-not(Test-Path -LiteralPath $analysis)){throw 'Component focus analysis did not produce evidence'}
   $analysisResult=Get-Content -Raw -LiteralPath $analysis|ConvertFrom-Json
   if($analysisResult.status-notin@('candidate_complete','candidate_incomplete')-or
      -not(Test-Path -LiteralPath $observationTable -PathType Leaf)){throw 'Component focus analysis evidence is invalid'}
 $storeAssetId=if($null-ne$result.PSObject.Properties['store_asset_id']){[string]$result.store_asset_id}else{''}
 $cacheManifest=if(Test-Path -LiteralPath (Join-Path $generation 'cache_manifest.json')){Join-Path $generation 'cache_manifest.json'}else{Join-Path $generation 'focus_manifest.json'}
 $summary=Join-Path $run 'summary.json';@{schema_version=1;role='orthogonal_accelerator_component_focus';status=[string]$analysisResult.status;qualification='candidate_prototype_numeric_component_focus_only';cache_key=$result.cache_key;generation_sha256=$result.generation_sha256;pa_build_run_manifest_sha256=(Get-FileHash (Join-Path $family 'run_manifest.json') -Algorithm SHA256).Hash;cache_manifest_sha256=(Get-FileHash $cacheManifest -Algorithm SHA256).Hash;store_asset_id=$storeAssetId;runtime_controller_path=$controller;runtime_controller_bytes=(Get-Item -LiteralPath $controller).Length;pa_cache_policy='published_standalone_responses__shared_private_native_fast_adjust_family'}|ConvertTo-Json|Set-Content $summary -Encoding utf8
 $outputs=@($summary,$analysis,$focusPython.origins_path,$sourceReceipt,$releaseReceipt,$fly,$sourceStates,$iob,$observationTable,(Join-Path $logs 'focus.log'),(Join-Path $logs 'focus.stderr.log'),(Join-Path $logs 'focus_fly_process.json'),(Join-Path $solver 'component_focus.lua'),(Join-Path $solver 'component_focus.scientific_event_csv.lua'),(Join-Path $solver 'component_focus.operating_point.lua'),(Join-Path $solver 'testplanelib.lua'))
 Write-RunJson -Path (Join-Path $results 'action_publication.json') -Depth 8 -Value ([ordered]@{schema_version=1;role='oa_focus_action_publication';outputs=$outputs})
}catch{throw
}
