[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$FrozenInputDirectory,
  [Parameter(Mandatory)][string]$WorkspaceRoot,
  [Parameter(Mandatory)][string]$ArtifactRoot,
  [Parameter(Mandatory)][string]$StoreRoot,
  [Parameter(Mandatory)][string]$PythonExe,
  [string]$ContractPath='',
  [string]$RunId='',
  [string]$SimionExe='',
  [ValidateRange(0,8)][int]$InternalResponseId=0,
  [string]$InternalBuildDirectory='',
  [string]$InternalScratchDirectory='',
  [string]$InternalCoarseRawGeometryPath='',
  [string]$InternalCoarseBasisDirectory='',
  [string]$InternalCoarseOrigin='',
  [string]$PackagePath=''
)

Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$projectId='multi_reflection_tof'
$workspaceRoot=(Resolve-Path -LiteralPath $WorkspaceRoot).Path
$artifactRoot=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ArtifactRoot)
$storeRoot=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($StoreRoot)
$publishedPinReason='MR-TOF native adjustable analyzer PA family; rebuild only on frozen geometry identity change'
$python=[IO.Path]::GetFullPath($PythonExe)
$simion=if($SimionExe){[IO.Path]::GetFullPath($SimionExe)}else{Join-Path $env:ProgramFiles 'SIMION-2020\simion.exe'}
$packageRootText=& $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if($LASTEXITCODE-ne0){throw 'Installed msplatform package is unavailable.'}
$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$simionResources=Join-Path $packageRoot 'adapters/simion/resources'
$repoRoot=$workspaceRoot
$contract=if($ContractPath){[IO.Path]::GetFullPath($ContractPath)}else{Join-Path $packageRoot 'components\multi_reflection_tof\config\mr_physical_model_v2.json'}
$frozenDirectory=(Resolve-Path -LiteralPath $FrozenInputDirectory).Path
$identityPath=Join-Path $frozenDirectory 'native_corridor_identity.json'
$planPath=Join-Path $frozenDirectory 'native_corridor_plan.json'
$recipePath=Join-Path $frozenDirectory 'native_corridor_response_recipe.json'
$freezeManifestPath=Join-Path $frozenDirectory 'native_corridor_freeze_manifest.json'
$familyMembers=@('mrtof_analyzer_corridor.pa#','mrtof_analyzer_corridor.pa0')+@(1..8|ForEach-Object{'mrtof_analyzer_corridor.pa{0}'-f$_})
foreach($path in @($python,$identityPath,$planPath,$recipePath,$freezeManifestPath)){
  if(-not(Test-Path -LiteralPath $path -PathType Leaf)){throw "Required native-corridor input is missing: $path"}
}
if(-not$RunId){$RunId=(Get-Date -Format 'yyyyMMdd_HHmmss')+'__build__simion__mrtof-native-corridor-qualification'}

. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')
$pathContext=Resolve-WorkspacePaths -SourceRoot $workspaceRoot -ArtifactRoot $artifactRoot -Python $python
$artifactRoot=[string]$pathContext.artifact_root
$executionResources=Join-Path $packageRoot 'execution/resources'
$hostContext=@{workspace=$workspaceRoot;python_executable=$python;host_state_path=[string]$pathContext.host_resource_state_path;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
. (Join-Path $packageRoot 'execution/resources/resource_process_support.ps1')

function Invoke-ProjectPython {
  param([Parameter(Mandatory)][string[]]$Arguments)
  $lines=@(& $python -I -B @Arguments)
  if($LASTEXITCODE-ne0){throw "Python stage failed: $($Arguments -join ' ')"}
  return $lines
}

function Assert-CurrentNativeCorridorBuilder {
  Invoke-ProjectPython -Arguments @('-c','import sys;from pathlib import Path;from msplatform.applications.mr_corridor_preparation import require_current_corridor_builder;require_current_corridor_builder(Path(sys.argv[1]))',$frozenDirectory)|Out-Null
}

function Get-NativeCorridorTransactionArguments {
  param([string]$Owner='',[string]$VerificationEvidence='')
  $arguments=@('-m','msplatform.applications.pa_family_worker','--action','store-advance','--store-root',$storeRoot,
    '--identity',$identityPath,'--filenames',($familyMembers-join','),
    '--pin-reason',$publishedPinReason)
  if($VerificationEvidence){$arguments+=@('--verification-evidence',$VerificationEvidence)}
  return @($arguments)
}

function Enter-NativeCorridorWriterLock {
  param(
    [Parameter(Mandatory)][string]$Root,
    [Parameter(Mandatory)][string]$StoreKey
  )
  $directory=Join-Path ([IO.Path]::GetFullPath($Root)) 'control'
  [IO.Directory]::CreateDirectory($directory)|Out-Null
  $hash=[Security.Cryptography.SHA256]::Create();try{$token=([BitConverter]::ToString($hash.ComputeHash([Text.Encoding]::UTF8.GetBytes($StoreKey))).Replace('-','').ToLowerInvariant())}finally{$hash.Dispose()}
  $path=Join-Path $directory ('pa-family-builder-'+$token+'.lock')
  try{
    return [IO.FileStream]::new($path,[IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
  }catch [IO.IOException] {
    throw "Native-corridor cache key already has an active builder: $StoreKey"
  }
}

function Exit-NativeCorridorWriterLock {
  param([IO.FileStream]$Lock)
  if($null-ne$Lock){$Lock.Dispose()}
}

function Invoke-NativeCorridorTransactionLoop {
  param(
    [Parameter(Mandatory)][scriptblock]$Advance,
    [Parameter(Mandatory)][scriptblock]$Build,
    [Parameter(Mandatory)][scriptblock]$Preverify,
    [Parameter(Mandatory)][scriptblock]$BindEvidence,
    [int]$MaximumTransitions=8
  )
  $transactionVerificationEvidence=''
  $preverificationOutput=''
  for($transition=0;$transition-lt$MaximumTransitions;$transition++){
    $state=&$Advance $transactionVerificationEvidence
    if($null-eq$state){throw 'Native-corridor transaction returned no state.'}
    switch([string]$state.action_required){
      'build' {
        &$Build $state
        $preverificationOutput=[string](&$Preverify $state)
        if([string]::IsNullOrWhiteSpace($preverificationOutput)){
          throw 'Native-corridor preverification returned no output path.'
        }
        $transactionVerificationEvidence=''
      }
      'verify' {
        if([string]::IsNullOrWhiteSpace($preverificationOutput)){
          throw 'Native-corridor payload reached sealed verification without pre-inventory Fast Adjust evidence.'
        }
        $transactionVerificationEvidence=[string](&$BindEvidence $state $preverificationOutput)
        if([string]::IsNullOrWhiteSpace($transactionVerificationEvidence)){
          throw 'Native-corridor verifier returned no evidence path.'
        }
      }
      'complete' {return $state}
      default {throw "Unsupported native-corridor transaction action: $($state.action_required)"}
    }
  }
  throw "Native-corridor transaction did not complete within $MaximumTransitions transitions."
}

function Publish-NativeCorridorBuiltMember {
  param(
    [Parameter(Mandatory)][string]$ScratchPath,
    [Parameter(Mandatory)][string]$DestinationPath
  )
  if(-not(Test-Path -LiteralPath $ScratchPath -PathType Leaf)){throw "Built scratch member is missing: $ScratchPath"}
  if(Test-Path -LiteralPath $DestinationPath){throw "Transaction member already exists and will not be overwritten: $DestinationPath"}
  Move-Item -LiteralPath $ScratchPath -Destination $DestinationPath
}

function Ensure-CoarsePhysicalBasis {
  param(
    [Parameter(Mandatory)][string]$CoarseRawGeometryPath,
    [Parameter(Mandatory)][string]$CoarseBasisDirectory
  )
  $recipe=Get-Content -LiteralPath $recipePath -Raw -Encoding UTF8|ConvertFrom-Json -Depth 30
  $physicalIds=@($recipe.response_recipes|ForEach-Object{@($_.physical_ids)}|ForEach-Object{[int]$_}|Sort-Object -Unique)
  $basisNames=@($recipe.response_recipes|ForEach-Object{@($_.scratch_basis_names)}|ForEach-Object{[string]$_}|Sort-Object -Unique)
  if($physicalIds.Count-eq0-or$basisNames.Count-ne$physicalIds.Count){throw 'Frozen corridor recipe has invalid scratch physical-basis members.'}
  $rawName=Split-Path -Leaf $CoarseRawGeometryPath
  $expectedNames=@($physicalIds|ForEach-Object{$rawName-replace '\.pa#$',(".pa{0}"-f$_)})
  if(Compare-Object @($basisNames|Sort-Object) @($expectedNames|Sort-Object)){throw 'Frozen corridor scratch basis names differ from physical IDs.'}
  $missingIds=@($physicalIds|Where-Object{-not(Test-Path -LiteralPath (Join-Path $CoarseBasisDirectory ($rawName-replace '\.pa#$',(".pa{0}"-f$_))) -PathType Leaf)})
  if($missingIds.Count-ne0){throw "Published coarse donor bank is incomplete: $($missingIds-join ',')"}
}

function Invoke-NativeCorridorResponseMemberBuild {
  param(
    [Parameter(Mandatory)][ValidateRange(1,8)][int]$ResponseId,
    [Parameter(Mandatory)][string]$BuildDirectory,
    [Parameter(Mandatory)][string]$ScratchDirectory,
    [Parameter(Mandatory)][string]$CoarseRawGeometryPath,
    [Parameter(Mandatory)][string]$CoarseBasisDirectory,
    [Parameter(Mandatory)][string]$CoarseOrigin
  )
  $name='mrtof_analyzer_corridor.pa{0}'-f$ResponseId
  $destination=Join-Path ([IO.Path]::GetFullPath($BuildDirectory)) $name
  if(Test-Path -LiteralPath $destination -PathType Leaf){
    Write-Host "MRTOF_NATIVE_CORRIDOR_MEMBER=REUSED ID=$ResponseId PATH=$destination"
    return
  }
  $memberScratch=Join-Path ([IO.Path]::GetFullPath($ScratchDirectory)) ('response-{0:D2}'-f$ResponseId)
  New-Item -ItemType Directory -Force -Path $memberScratch|Out-Null
  $plan=Get-Content -LiteralPath $planPath -Raw -Encoding UTF8|ConvertFrom-Json -Depth 30
  $recipe=Get-Content -LiteralPath $recipePath -Raw -Encoding UTF8|ConvertFrom-Json -Depth 30
  $record=@($recipe.response_recipes|Where-Object{[int]$_.local_id-eq$ResponseId})
  if($record.Count-ne1){throw "Frozen native-corridor recipe lacks exactly one response ID $ResponseId."}
  Ensure-CoarsePhysicalBasis -CoarseRawGeometryPath $CoarseRawGeometryPath -CoarseBasisDirectory $CoarseBasisDirectory
  $coarseOriginValues=@($CoarseOrigin-split','|ForEach-Object{[double]$_.Trim()})
  $corridorOriginValues=@($plan.box_project_mm[0..2]|ForEach-Object{[double]$_})
  if($coarseOriginValues.Count-ne3-or$corridorOriginValues.Count-ne3){throw 'Native-corridor origins must have three axes.'}
  $aliases=@();$lease=$null
  try{
    $scratchAlias=New-RunExecutionAlias -TargetDirectory $memberScratch;$aliases+=@($scratchAlias)
    $sourceAliases=@{}
    $sourcePaths=@($record[0].scratch_basis_names|ForEach-Object{(Resolve-Path -LiteralPath (Join-Path $CoarseBasisDirectory ([string]$_))).Path})
    foreach($directory in @($sourcePaths|ForEach-Object{Split-Path -Parent $_})|Sort-Object -Unique){
      $alias=New-RunExecutionAlias -TargetDirectory $directory;$aliases+=@($alias)
      $sourceAliases[[IO.Path]::GetFullPath($directory)]=[string]$alias.execution_alias
    }
    if(-not(Test-Path -LiteralPath (Join-Path ([IO.Path]::GetFullPath($BuildDirectory)) 'mrtof_analyzer_corridor.pa#') -PathType Leaf)){
      throw 'Native-corridor raw geometry must be complete before response dispatch.'
    }
    $sourceExecution=@($sourcePaths|ForEach-Object{
      Join-Path $sourceAliases[[IO.Path]::GetFullPath((Split-Path -Parent $_))] (Split-Path -Leaf $_)
    })
    $scratchMember=Join-Path ([string]$scratchAlias.execution_alias) $name
    $basis=$sourceExecution-join'|'
    $sourceActive=@($record[0].physical_ids|ForEach-Object{[int]$_})-join','
    $lease=Enter-HostExecutionLease -Role SIMION -Stage dirichlet_response_refine -RunId $RunId
    $responseGem=Join-Path $memberScratch 'prebiased_response.gem'
    Invoke-ProjectPython -Arguments @('-m','msplatform.applications.mr_corridor_preparation','geometry','--accelerator-component-contract',$script:oaComponentContractFrozen,'--accelerator-geometry-profile-id',$script:oaGeometryProfileId,'--contract',$contract,'--frozen-input-manifest',$freezeManifestPath,'--output',$responseGem,'--active-physical-ids',$sourceActive,'--basis-voltage-v','10000')|Out-Null
    $compiledMemberExecution=Join-Path ([string]$scratchAlias.execution_alias) 'prebiased_response.pa#'
    & (Join-Path $simionResources 'run_gem2pa.ps1') -SimionExe $simion `
      -GemPath (Join-Path ([string]$scratchAlias.execution_alias) 'prebiased_response.gem') `
      -OutputPaPath $compiledMemberExecution
    $compiledMember=Join-Path $memberScratch 'prebiased_response.pa#'
    if(-not(Test-Path -LiteralPath $compiledMember -PathType Leaf)){throw "Compiled native-corridor response is missing for ID $ResponseId"}
    $compiledSurface=Join-Path $memberScratch 'prebiased_response.pa-surf'
    $memberPath=Join-Path $memberScratch $name
    Move-Item -LiteralPath $compiledMember -Destination $memberPath
    if([string]$plan.surface_mode-eq'fractional'){
      if(-not(Test-Path -LiteralPath $compiledSurface -PathType Leaf)){throw "Fractional native-corridor response is missing its surface companion for ID $ResponseId"}
      $memberSurface=Join-Path $memberScratch 'mrtof_analyzer_corridor.pa-surf'
      Move-Item -LiteralPath $compiledSurface -Destination $memberSurface
      if(-not(Test-Path -LiteralPath $memberSurface -PathType Leaf)){throw "Renamed fractional surface companion is missing for ID $ResponseId"}
    }elseif(Test-Path -LiteralPath $compiledSurface){
      throw "surface=none unexpectedly produced a surface companion for ID $ResponseId"
    }
    & $simion --nogui --noprompt lua (Join-Path $simionResources 'build_dirichlet_patch_basis.lua') `
      $scratchMember $basis ($coarseOriginValues-join',') ($corridorOriginValues-join',') 'x_mirror_five_faces'
    if($LASTEXITCODE-ne0){throw "Native-corridor response build failed for ID $ResponseId"}
    Publish-NativeCorridorBuiltMember -ScratchPath $memberPath -DestinationPath $destination
    Exit-HostExecutionLease -Lease $lease -Outcome success -RunId $RunId;$lease=$null
    Write-Host "MRTOF_NATIVE_CORRIDOR_MEMBER=BUILT ID=$ResponseId PATH=$destination"
  }finally{
    if($null-ne$lease){Exit-HostExecutionLease -Lease $lease -Outcome failed -RunId $RunId}
    foreach($alias in @($aliases)){Remove-RunExecutionAlias -ExecutionAlias ([string]$alias.execution_alias) -TargetDirectory ([string]$alias.target_directory)}
  }
}

function Invoke-NativeCorridorResponseWave {
  param(
    [Parameter(Mandatory)][int[]]$ResponseIds,
    [Parameter(Mandatory)][string]$BuildDirectory,
    [Parameter(Mandatory)][string]$ScratchDirectory,
    [Parameter(Mandatory)][string]$CoarseRawGeometryPath,
    [Parameter(Mandatory)][string]$CoarseBasisDirectory,
    [Parameter(Mandatory)][string]$CoarseOrigin
  )
  $records=@()
  try{
    foreach($id in $ResponseIds){
      $stdout=Join-Path $resultDir ('native_corridor_response_{0:D2}.stdout.log'-f$id)
      $stderr=Join-Path $resultDir ('native_corridor_response_{0:D2}.stderr.log'-f$id)
      $arguments=@('-NoProfile','-File',$PSCommandPath,'-FrozenInputDirectory',$frozenDirectory,
        '-RunId',$RunId,'-SimionExe',$simion,'-PythonExe',$python,
        '-WorkspaceRoot',$workspaceRoot,'-ArtifactRoot',$artifactRoot,'-StoreRoot',$storeRoot,'-InternalResponseId',([string]$id),
        '-InternalBuildDirectory',$BuildDirectory,'-InternalScratchDirectory',$ScratchDirectory,
        '-InternalCoarseRawGeometryPath',$CoarseRawGeometryPath,'-InternalCoarseBasisDirectory',$CoarseBasisDirectory,
        '-InternalCoarseOrigin',$CoarseOrigin)
      $argumentText=@($arguments|ForEach-Object{ConvertTo-GateProcessArgument ([string]$_)})-join' '
      $process=Start-Process -FilePath (Get-Process -Id $PID).Path -ArgumentList $argumentText `
        -WorkingDirectory $repoRoot -WindowStyle Hidden -RedirectStandardOutput $stdout `
        -RedirectStandardError $stderr -Environment @{
          PYTHONPATH=''
          PYTHONNOUSERSITE='1'
          MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN=''
          MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID=''
          MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE=''
        } -PassThru
      $records+=,[pscustomobject]@{id=$id;process=$process;stdout=$stdout;stderr=$stderr}
      # A worker can fail before the next launch. Preserve already-started workers
      # and do not add further work once that failure is observable.
      $earlyFailures=@($records|Where-Object{$_.process.HasExited-and[int]$_.process.ExitCode-ne0})
      if($earlyFailures.Count){
        throw ('Native-corridor response workers failed before dispatch completed: '+(@($earlyFailures|ForEach-Object{"pa$($_.id)=$($_.process.ExitCode)"})-join', '))
      }
    }
    foreach($record in $records){$record.process.WaitForExit()}
    $failed=@($records|Where-Object{[int]$_.process.ExitCode-ne0})
    if($failed.Count-gt0){
      throw ('Native-corridor response workers failed: '+(@($failed|ForEach-Object{"pa$($_.id)=$($_.process.ExitCode)"})-join', '))
    }
  }finally{
    foreach($record in $records){
      if(-not$record.process.HasExited){
        Write-Warning "Native-corridor response worker pa$($record.id) has not reported a native failure; awaiting natural completion."
        $record.process.WaitForExit()
      }
      $record.process.Dispose()
      $script:nativeCorridorDispatchArtifacts+=@($record.stdout,$record.stderr)
    }
  }
}

function Invoke-NativeCorridorFamilyBuild {
  param(
    [Parameter(Mandatory)][pscustomobject]$State,
    [Parameter(Mandatory)][string]$CacheKey,
    [Parameter(Mandatory)][string]$CoarseRawGeometryPath,
    [Parameter(Mandatory)][string]$CoarseBasisDirectory,
    [Parameter(Mandatory)][string]$CoarseOrigin
  )
  $buildDirectory=[IO.Path]::GetFullPath([string]$State.build_directory)
  $scratchDirectory=[IO.Path]::GetFullPath([string]$State.scratch_directory)
  $missing=@($State.missing_files|ForEach-Object{[string]$_})
  if($missing.Count-eq0){throw 'Build action did not identify missing family members.'}
  foreach($name in $missing){if($name-notin$familyMembers){throw "Transaction requested an unknown family member: $name"}}
  New-Item -ItemType Directory -Force -Path $buildDirectory,$scratchDirectory|Out-Null
  foreach($name in $familyMembers){
    if($name-notin$missing-and-not(Test-Path -LiteralPath (Join-Path $buildDirectory $name) -PathType Leaf)){
      throw "Transaction inventory omitted a missing family member: $name"
    }
  }
  foreach($path in @($contract,$simion,$CoarseRawGeometryPath,$recipePath,$planPath)){
    if(-not(Test-Path -LiteralPath $path -PathType Leaf)){throw "Native-corridor build input is missing: $path"}
  }
  $plan=Get-Content -LiteralPath $planPath -Raw -Encoding UTF8|ConvertFrom-Json -Depth 30
  $recipe=Get-Content -LiteralPath $recipePath -Raw -Encoding UTF8|ConvertFrom-Json -Depth 30
  $recipes=@($recipe.response_recipes|Sort-Object {[int]$_.local_id})
  if([string]$plan.role-ne'mrtof_analyzer_full_flight_native_corridor'-or
     @($plan.response_ids).Count-ne8-or$recipes.Count-ne8){
    throw 'Frozen native-corridor plan or response recipe differs.'
  }
  $coarseOriginValues=@($CoarseOrigin-split','|ForEach-Object{[double]$_.Trim()})
  $corridorOriginValues=@($plan.box_project_mm[0..2]|ForEach-Object{[double]$_})
  if($coarseOriginValues.Count-ne3-or$corridorOriginValues.Count-ne3){throw 'Native-corridor origins must have three axes.'}
  $aliases=@();$lease=$null
  try{
    $buildAlias=New-RunExecutionAlias -TargetDirectory $buildDirectory;$aliases+=@($buildAlias)
    $scratchAlias=New-RunExecutionAlias -TargetDirectory $scratchDirectory;$aliases+=@($scratchAlias)
    $buildExecution=[string]$buildAlias.execution_alias
    $scratchExecution=[string]$scratchAlias.execution_alias
    $lease=Enter-HostExecutionLease -Role SIMION -Stage pa_refine -RunId $RunId
    $buildLog=Join-Path $scratchDirectory 'native_corridor_build.log'
    $rawFinal=Join-Path $buildExecution 'mrtof_analyzer_corridor.pa#'
    if('mrtof_analyzer_corridor.pa#'-in$missing){
      $gem=Join-Path $scratchDirectory 'mrtof_analyzer_corridor.gem'
      $mappedGem=Join-Path $scratchDirectory 'mrtof_analyzer_corridor.local.gem'
      $rawScratch=Join-Path $scratchExecution 'mrtof_analyzer_corridor.pa#'
      Invoke-ProjectPython -Arguments @('-m','msplatform.applications.mr_corridor_preparation','geometry','--accelerator-component-contract',$script:oaComponentContractFrozen,'--accelerator-geometry-profile-id',$script:oaGeometryProfileId,'--contract',$contract,'--frozen-input-manifest',$freezeManifestPath,'--output',$gem)|Out-Null
      $mapping=@($plan.physical_to_local_electrode_id.PSObject.Properties|Sort-Object {[int]$_.Name}|ForEach-Object{"$($_.Name):$($_.Value)"})-join','
      Invoke-ProjectPython -Arguments @('-m','msplatform.applications.mr_corridor_preparation','geometry','--accelerator-component-contract',$script:oaComponentContractFrozen,'--accelerator-geometry-profile-id',$script:oaGeometryProfileId,'--contract',$contract,'--frozen-input-manifest',$freezeManifestPath,'--output',$mappedGem,'--physical-to-local-map',$mapping)|Out-Null
      & (Join-Path $simionResources 'run_gem2pa.ps1') -SimionExe $simion -GemPath $mappedGem -OutputPaPath $rawScratch 2>&1|Set-Content -LiteralPath $buildLog
      Publish-NativeCorridorBuiltMember -ScratchPath (Join-Path $scratchDirectory 'mrtof_analyzer_corridor.pa#') -DestinationPath (Join-Path $buildDirectory 'mrtof_analyzer_corridor.pa#')
    }
    if('mrtof_analyzer_corridor.pa0'-in$missing){
      $controllerDirectory=Join-Path $scratchDirectory 'controller'
      New-Item -ItemType Directory -Force -Path $controllerDirectory|Out-Null
      $controllerAlias=New-RunExecutionAlias -TargetDirectory $controllerDirectory;$aliases+=@($controllerAlias)
      $controllerRaw=Join-Path $controllerDirectory 'mrtof_analyzer_corridor.pa#'
      $controllerRawExecution=Join-Path ([string]$controllerAlias.execution_alias) 'mrtof_analyzer_corridor.pa#'
      $controllerScratch=Join-Path ([string]$controllerAlias.execution_alias) 'mrtof_analyzer_corridor.pa0'
      Copy-Item -LiteralPath (Join-Path $buildDirectory 'mrtof_analyzer_corridor.pa#') -Destination $controllerRaw
      try{
        & $simion --nogui --noprompt lua (Join-Path $simionResources 'assemble_native_fast_adjust_family.lua') --controller $controllerRawExecution $controllerScratch 8 2>&1|Add-Content -LiteralPath $buildLog
        if($LASTEXITCODE-ne0){throw 'Native-corridor controller creation failed.'}
        Publish-NativeCorridorBuiltMember -ScratchPath (Join-Path $controllerDirectory 'mrtof_analyzer_corridor.pa0') -DestinationPath (Join-Path $buildDirectory 'mrtof_analyzer_corridor.pa0')
      }finally{
        Remove-Item -LiteralPath $controllerRaw -Force -ErrorAction SilentlyContinue
      }
    }
    Exit-HostExecutionLease -Lease $lease -Outcome success -RunId $RunId;$lease=$null
    $responseIds=@(1..8|Where-Object{('mrtof_analyzer_corridor.pa{0}'-f$_)-in$missing})
    if($responseIds.Count-gt0){
      Ensure-CoarsePhysicalBasis -CoarseRawGeometryPath $CoarseRawGeometryPath -CoarseBasisDirectory $CoarseBasisDirectory
      Invoke-NativeCorridorResponseWave -ResponseIds $responseIds -BuildDirectory $buildDirectory `
        -ScratchDirectory $scratchDirectory -CoarseRawGeometryPath $CoarseRawGeometryPath `
        -CoarseBasisDirectory $CoarseBasisDirectory -CoarseOrigin $CoarseOrigin
    }
  }finally{
    if($null-ne$lease){Exit-HostExecutionLease -Lease $lease -Outcome failed -RunId $RunId}
    foreach($alias in @($aliases)){Remove-RunExecutionAlias -ExecutionAlias ([string]$alias.execution_alias) -TargetDirectory ([string]$alias.target_directory)}
  }
}

function Invoke-NativeCorridorFamilyPreverification {
  param(
    [Parameter(Mandatory)][pscustomobject]$State,
    [Parameter(Mandatory)][string]$OutputPath
  )
  if(-not(Test-Path -LiteralPath $simion -PathType Leaf)){throw "SIMION executable is missing: $simion"}
  $buildDirectory=[IO.Path]::GetFullPath([string]$State.build_directory)
  $verifier=(Resolve-Path -LiteralPath (Join-Path $simionResources 'verify_native_corridor_family.lua')).Path
  $alias=$null;$lease=$null
  try{
    $alias=New-RunExecutionAlias -TargetDirectory $buildDirectory
    $lease=Enter-HostExecutionLease -Role SIMION -Stage prepare -RunId $RunId
    $controller=Join-Path ([string]$alias.execution_alias) 'mrtof_analyzer_corridor.pa0'
    $lines=@(& $simion --nogui --noprompt lua $verifier $controller 2>&1|Tee-Object -FilePath $OutputPath)
    if($LASTEXITCODE-ne0-or-not(@($lines|ForEach-Object{"$_"})-contains'MRTOF_NATIVE_CORRIDOR_FAMILY_VERIFY=PASS members=pa0..pa8 fast_adjust=verified')){
      throw 'Persisted native-corridor family failed SIMION verification.'
    }
    Exit-HostExecutionLease -Lease $lease -Outcome success -RunId $RunId;$lease=$null
  }finally{
    if($null-ne$lease){Exit-HostExecutionLease -Lease $lease -Outcome failed -RunId $RunId}
    if($null-ne$alias){Remove-RunExecutionAlias -ExecutionAlias ([string]$alias.execution_alias) -TargetDirectory ([string]$alias.target_directory)}
  }
  return (Resolve-Path -LiteralPath $OutputPath).Path
}

function Write-NativeCorridorFamilyVerificationEvidence {
  param(
    [Parameter(Mandatory)][pscustomobject]$State,
    [Parameter(Mandatory)][string]$VerifiedOutputPath,
    [Parameter(Mandatory)][string]$EvidencePath
  )
  if([string]::IsNullOrWhiteSpace([string]$State.inventory_sha256)){
    throw 'Native-corridor verification evidence requires the final sealed inventory identity.'
  }
  $resolvedOutput=(Resolve-Path -LiteralPath $VerifiedOutputPath).Path
  $verifier=(Resolve-Path -LiteralPath (Join-Path $simionResources 'verify_native_corridor_family.lua')).Path
  Write-RunJson -Path $EvidencePath -Depth 10 -Value ([ordered]@{
    schema_version=1;role='simion_pa_family_verification';status='pass'
    cache_key=[string]$State.cache_key;inventory_sha256=[string]$State.inventory_sha256
    solver_release='SIMION 2020';verifier_path=$verifier
    verifier_sha256=(Get-FileHash -LiteralPath $verifier -Algorithm SHA256).Hash.ToUpperInvariant()
    verification_output_path=$resolvedOutput
    verification_output_sha256=(Get-FileHash -LiteralPath $resolvedOutput -Algorithm SHA256).Hash.ToUpperInvariant()
  })
  return (Resolve-Path -LiteralPath $EvidencePath).Path
}

$freezeAuthorityManifest=Get-Content -LiteralPath $freezeManifestPath -Raw -Encoding UTF8|ConvertFrom-Json -Depth 30
  $oaAuthority=$freezeAuthorityManifest.inputs.accelerator_geometry_authority
  if($null-eq$oaAuthority-or@($oaAuthority.source_refs).Count-ne1){throw 'New corridor construction requires complete frozen OA authority; historical fixed data are not upgraded.'}
  $oaRecord=$oaAuthority.source_refs[0]
  Invoke-ProjectPython -Arguments @('-c','import json,sys;from msplatform.io.manifest_records import verify_record;verify_record("OA authority",json.loads(sys.argv[1]))',($oaRecord|ConvertTo-Json -Compress))|Out-Null
  $script:oaComponentContractFrozen=[string]$oaRecord.path
  $script:oaGeometryProfileId=[string]$oaAuthority.geometry_profile_id

if($InternalResponseId-gt0){
  Assert-CurrentNativeCorridorBuilder
  foreach($value in @($InternalBuildDirectory,$InternalScratchDirectory,$InternalCoarseRawGeometryPath,$InternalCoarseBasisDirectory,$InternalCoarseOrigin)){
    if([string]::IsNullOrWhiteSpace($value)){throw 'Internal response worker requires complete transaction paths and coarse origin.'}
  }
  Invoke-NativeCorridorResponseMemberBuild -ResponseId $InternalResponseId `
    -BuildDirectory $InternalBuildDirectory -ScratchDirectory $InternalScratchDirectory `
    -CoarseRawGeometryPath $InternalCoarseRawGeometryPath -CoarseBasisDirectory $InternalCoarseBasisDirectory `
    -CoarseOrigin $InternalCoarseOrigin
  exit 0
}
if(@($InternalBuildDirectory,$InternalScratchDirectory,$InternalCoarseRawGeometryPath,$InternalCoarseBasisDirectory,$InternalCoarseOrigin)|Where-Object{-not[string]::IsNullOrWhiteSpace($_)}){
  throw 'Internal response worker paths are forbidden without InternalResponseId.'
}

if(-not$PackagePath){
  $requestPath=Join-Path ([IO.Path]::GetTempPath()) ('mrtof-corridor-qualification-'+[guid]::NewGuid().ToString('N')+'.json')
  try{
    Write-RunJson -Path $requestPath -Depth 12 -Value ([ordered]@{kind='native_corridor_pa_family_qualification';parameters=[ordered]@{
      FrozenInputDirectory=$frozenDirectory;WorkspaceRoot=$workspaceRoot;ArtifactRoot=$artifactRoot;StoreRoot=$storeRoot;PythonExe=$python
      ContractPath=$contract;RunId=$RunId;SimionExe=$simion
    }})
    & $python -I -B -m msplatform.applications.pa_family_worker --action run-corridor-qualification --store-root $storeRoot `
      --workspace-root $workspaceRoot --artifact-root $artifactRoot --python-exe $python --powershell-exe (Get-Process -Id $PID).Path `
      --host-state-path ([string]$pathContext.host_resource_state_path) --policy-path (Join-Path $executionResources 'host_resource_policy.json') `
      --execution-root (Join-Path $workspaceRoot 'artifacts\platform\execution_aliases') --action-request $requestPath
    if($LASTEXITCODE-ne0){throw 'Managed native-corridor qualification Store stage failed.'}
  }finally{Remove-Item -LiteralPath $requestPath -Force -ErrorAction SilentlyContinue}
  return
}
$managedPackage=Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8|ConvertFrom-Json
$package=[pscustomobject]@{artifact_run_dir=[string]$managedPackage.artifact_run_dir;run_dir=[string]$managedPackage.run_dir;input_dir=[string]$managedPackage.input_dir;result_dir=[string]$managedPackage.result_dir;run_config=[string]$managedPackage.run_config;summary=[string]$managedPackage.summary}
$runConfig=$package.run_config;$summary=$package.summary;$resultDir=$package.result_dir
$publicationPath=Join-Path $resultDir 'pa_family_cache_publication.json'
$verificationLog=Join-Path $resultDir 'native_corridor_family_verification.log'
$verificationEvidence=Join-Path $resultDir 'native_corridor_family_verification.json'
$nativeCorridorDispatchArtifacts=@()
$writerLock=$null;$failureStage='frozen_input_validation';$cacheKey=''
try{
  $freezeManifest=Get-Content -LiteralPath $freezeManifestPath -Raw -Encoding UTF8|ConvertFrom-Json -Depth 20
  if([string]$freezeManifest.role-ne'mrtof_native_corridor_frozen_inputs'-or[string]$freezeManifest.status-ne'frozen'){throw 'Frozen native-corridor package differs.'}

  foreach($record in @($freezeManifest.files)){
    $path=Join-Path $frozenDirectory ([string]$record.name)
    if(-not(Test-Path -LiteralPath $path -PathType Leaf)-or[int64](Get-Item -LiteralPath $path).Length-ne[int64]$record.bytes-or
       (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash-ne[string]$record.sha256){throw "Frozen input identity differs: $path"}
  }
  $probe=(@(Invoke-ProjectPython -Arguments @('-m','msplatform.applications.pa_family_worker','--action','store-probe','--store-root',$storeRoot,'--identity',$identityPath,'--filenames',($familyMembers-join',')))-join"`n")|ConvertFrom-Json -Depth 30
  if([string]$probe.disposition-notin@('hit','miss')){throw "Native-corridor cache is unusable: $($probe.detail)"}
  $cacheKey=[string]$probe.cache_key
  [int64]$remainingPeakBytes=0;$coarseRaw='';$coarseOrigin=''
  if([string]$probe.disposition-eq'miss'){
    Assert-CurrentNativeCorridorBuilder
    $plan=Get-Content -LiteralPath $planPath -Raw -Encoding UTF8|ConvertFrom-Json -Depth 30
    $remainingPeakBytes=[int64]$plan.peak_additional_bytes
    $recipe=Get-Content -LiteralPath $recipePath -Raw -Encoding UTF8|ConvertFrom-Json -Depth 30
    $coarseKey=([string]$recipe.coarse_raw_generation_identity.cache_key).ToUpperInvariant()
    $coarseGeneration=([string]$recipe.coarse_raw_generation_identity.generation_sha256).ToUpperInvariant()
    $coarseResolved=(@(Invoke-ProjectPython -Arguments @('-m','msplatform.applications.pa_family_worker','--action','store-resolve-generation','--store-root',$storeRoot,'--cache-key',$coarseKey,'--generation-sha256',$coarseGeneration))-join"`n")|ConvertFrom-Json -Depth 30
    $coarseGenerationDirectory=[string]$coarseResolved.generation_directory
    $coarseManifest=Get-Content -LiteralPath ([string]$coarseResolved.manifest_path) -Raw -Encoding UTF8|ConvertFrom-Json -Depth 30
    $coarseRaw=Join-Path $coarseGenerationDirectory ([string]$recipe.coarse_raw_member.name)
    if(-not(Test-Path -LiteralPath $coarseRaw -PathType Leaf)){throw "Frozen coarse raw member is missing: $coarseRaw"}
    $coarseOrigin=@($coarseManifest.identity.grid_phase.analyzer_origin_mm)-join','
    $basisCount=@($recipe.response_recipes|ForEach-Object{@($_.scratch_basis_names)}|ForEach-Object{[string]$_}|Sort-Object -Unique).Count
    if($basisCount-le0){throw 'Frozen response recipe has no scratch physical basis.'}
    $remainingPeakBytes+=([int64]$basisCount+1)*[int64](Get-Item -LiteralPath $coarseRaw).Length
    $failureStage='transaction_writer_lock'
    $writerLock=Enter-NativeCorridorWriterLock -Root $storeRoot -StoreKey ([string]$probe.store_key)
  }
  $advance={param($evidence)
    $arguments=Get-NativeCorridorTransactionArguments -VerificationEvidence $evidence
    return ((@(Invoke-ProjectPython -Arguments $arguments)-join"`n")|ConvertFrom-Json -Depth 40)
  }
  $build={param($state)
    $script:failureStage='transaction_build'
    Invoke-NativeCorridorFamilyBuild -State $state -CacheKey $cacheKey -CoarseRawGeometryPath $coarseRaw `
      -CoarseBasisDirectory (Join-Path ([string]$state.scratch_directory) 'coarse-basis') -CoarseOrigin $coarseOrigin
  }
  $preverify={param($state)
    $script:failureStage='transaction_preverify'
    Invoke-NativeCorridorFamilyPreverification -State $state -OutputPath $verificationLog
  }
  $bindEvidence={param($state,$verifiedOutput)
    $script:failureStage='transaction_bind_verification_evidence'
    Write-NativeCorridorFamilyVerificationEvidence -State $state -VerifiedOutputPath $verifiedOutput -EvidencePath $verificationEvidence
  }
  $publication=Invoke-NativeCorridorTransactionLoop -Advance $advance -Build $build -Preverify $preverify -BindEvidence $bindEvidence
  if([string]$publication.status-ne'published'-or[string]$publication.action_required-ne'complete'){throw 'Native-corridor transaction did not publish.'}
  Write-RunJson -Path $publicationPath -Depth 30 -Value $publication
  Write-RunJson -Path $summary -Depth 20 -Value ([ordered]@{schema_version=1;role='mrtof_native_corridor_pa_family_qualification';status='success';qualification='native_family_cached__materialization_iob_equivalence_and_flight_pending';cache_key=$cacheKey;generation_sha256=[string]$publication.generation_sha256})
  $config=Get-Content -LiteralPath $runConfig -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $config.inputs.frozen_input_directory=$frozenDirectory;$config.inputs.frozen_identity=$identityPath;$config.inputs.frozen_plan=$planPath;$config.inputs.frozen_response_recipe=$recipePath;$config.inputs.frozen_manifest=$freezeManifestPath
  $config.parameters=[ordered]@{cache_key=$cache_key;store_root=$storeRoot;transaction_state='published';startup_peak_commitment_bytes=$remainingPeakBytes;remaining_peak_commitment_bytes=0}
  Write-RunJson -Path $runConfig -Depth 30 -Value $config
  Write-Host "MRTOF_NATIVE_CORRIDOR_QUALIFICATION=PASS RUN_ID=$RunId CACHE_KEY=$cacheKey"
}catch{
  Write-RunJson -Path $summary -Depth 20 -Value ([ordered]@{schema_version=1;role='mrtof_native_corridor_pa_family_qualification';status='failed';failure_stage=$failureStage;failure_reason=$_.Exception.Message})
  throw
}finally{
  Exit-NativeCorridorWriterLock -Lock $writerLock
}
