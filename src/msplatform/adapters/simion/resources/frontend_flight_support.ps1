Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot '../../../execution/resources/run_paths.ps1')

function Add-FrontendNativeOperation {
  <# Transport the public process owner's facts before scientific callbacks. #>
  [CmdletBinding(DefaultParameterSetName='Record')]
  param([Parameter(Mandatory)]$NativeOperations,[Parameter(Mandatory)][string]$NativeResourceReleaseId,
    [Parameter(Mandatory)][string]$OperationId,
    [Parameter(Mandatory,ParameterSetName='Record')]$ProcessRecord,
    [Parameter(Mandatory,ParameterSetName='Exception')][Collections.IDictionary]$ExceptionData)
  if($null-eq$NativeOperations){return}
  if($PSCmdlet.ParameterSetName-eq'Exception'){
    if(-not$ExceptionData.Contains('observed_process_exit_confirmed')){return}
    $confirmed=$ExceptionData['observed_process_exit_confirmed'];$code=$ExceptionData['observed_process_returncode']
    $id=$ExceptionData['observed_process_id'];$birth=$ExceptionData['observed_process_started_at_utc_ticks']
  }else{
    $code=$ProcessRecord.exit_code;$id=$ProcessRecord.root_process_id;$birth=$ProcessRecord.root_process_started_at_utc_ticks
    $confirmed=$null-ne$code
    if(($ProcessRecord-is[Collections.IDictionary]-and$ProcessRecord.Contains('completed'))-or
       $ProcessRecord.PSObject.Properties.Name-contains'completed'){$confirmed=[bool]$ProcessRecord.completed}
  }
  if($confirmed-and(($id-isnot[int]-and$id-isnot[long])-or[long]$id-le0-or
      ($birth-isnot[int]-and$birth-isnot[long])-or[long]$birth-le0-or
      ($code-isnot[int]-and$code-isnot[long]))){throw 'Frontend native completion lacks actual process identity/exit evidence.'}
  if($null-ne$id-and$null-ne$birth-and[long]$id-gt0-and[long]$birth-gt0){
    foreach($operation in $NativeOperations){
      if($operation.observation.process_id-eq$id-and$operation.observation.process_started_at_utc_ticks-eq$birth){return}
    }
  }
  $NativeOperations.Add(@{operation_id=($OperationId+'.'+[string]$id+'.'+[string]$birth);
    observation=@{exit_confirmed=[bool]$confirmed;returncode=$code;process_id=$id;process_started_at_utc_ticks=$birth};
    resource_release_id=$NativeResourceReleaseId})|Out-Null
}

function Invoke-FrontendRuntimePython {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$RepoRoot,
    [Parameter(Mandatory)][string]$RunDirectory,
    [Parameter(Mandatory)][string]$Name,
    [Parameter(Mandatory)][string[]]$Arguments,
    [switch]$Json
  )
  $stdout=Join-Path $RunDirectory ('logs/'+$Name+'.stdout.log')
  $stderr=Join-Path $RunDirectory ('logs/'+$Name+'.stderr.log')
  Invoke-RunToolRootContext -RepoRoot $RepoRoot -Operation {
    & $Python -B @Arguments 1>$stdout 2>$stderr
    if($LASTEXITCODE-ne0){throw "Frontend runtime failed: $Name; see $stderr"}
  }
  if($Json){return Get-Content -LiteralPath $stdout -Raw|ConvertFrom-Json -Depth 100}
  Get-Content -LiteralPath $stdout|Write-Host
}

function New-FrontendFlightSpecification {
  [CmdletBinding()]
  param([Parameter(Mandatory)]$Case,[Parameter(Mandatory)][string]$SimionExe,
    [Parameter(Mandatory)]$Package,[string]$RepoRoot='')
  if([int]$Case.count-lt1-or[int]$Case.simion_particle_id_offset-ne0-or[int]$Case.merge_offset-ne0){
    throw 'Frontend case must retain original particle IDs without rebasing.'
  }
  if(($Case-is[Collections.IDictionary]-and$Case.Contains('iob_validation_module'))-or$Case.PSObject.Properties.Name-contains'iob_validation_module'){
    $null=Invoke-FrontendRuntimePython -Python $Package.python -RepoRoot $RepoRoot -RunDirectory $Package.artifact_run_dir `
      -Name ([string]$Case.case_id+'.preflight') -Arguments @('-m',[string]$Case.iob_validation_module,'verify-case',
        '--run',$Package.artifact_run_dir,'--case',(Join-Path ([string]$Case.working_directory) 'case_metadata.json'),
        '--validation-stage','preflight') -Json
  }
  $range=if(($Case-is[Collections.IDictionary]-and$Case.Contains('source_row_range'))-or
      $Case.PSObject.Properties.Name-contains'source_row_range'){@($Case.source_row_range)}
    else{@($Case.expected_particle_ids[0],$Case.expected_particle_ids[-1])}
  $paths=@([string]$Case.working_directory,[string]$Case.iob_path)+@($Case.fly_arguments|Where-Object{[IO.Path]::IsPathFullyQualified([string]$_)})
  $execution=Get-RunNativeExecutionContext -Package $Package -Paths $paths -Tool SIMION
  $arguments=Project-RunPath -Paths ([string[]]$Case.fly_arguments) -ArtifactRunDir $Package.artifact_run_dir -RunDir $execution.run_dir -Python $Package.python
  $environment=$Case.environment|ConvertTo-Json -Compress|ConvertFrom-Json -AsHashtable
  foreach($key in $execution.environment.Keys){$environment[$key]=$execution.environment[$key]}
  return [pscustomobject]@{
    name=[string]$Case.case_id
    scheduler_batch=[pscustomobject]@{index=[int]$Case.index;count=[int]$Case.count;particle_id_min=[int]$range[0];particle_id_max=[int]$range[-1]}
    file_path=$SimionExe;working_directory=[string]$execution.projected_paths[0]
    environment=$environment
    stdout=[string]$Case.stdout;stderr=[string]$Case.stderr;argument_list=[string[]]$arguments
  }
}

function Write-FrontendBatchCheckpoint {
  <# Retain a small natural-exit fact; the stopped owner binds it once at terminal publication. #>
  param([Parameter(Mandatory)]$Record,[Parameter(Mandatory)][string]$Phase,
    [Parameter(Mandatory)][string]$RunDirectory,[Parameter(Mandatory)][string]$RunConfig,
    [Parameter(Mandatory)][string]$WorkbenchReceiptPath,[Parameter(Mandatory)][string]$DispatchPlanPath,
    [Parameter(Mandatory)][string]$Python,[Parameter(Mandatory)][string]$RepoRoot)
  if($null-eq$Record.exit_code-or[int]$Record.exit_code-ne0){return}
  if(-not(Test-Path -LiteralPath $WorkbenchReceiptPath -PathType Leaf)-or
     -not(Test-Path -LiteralPath $DispatchPlanPath -PathType Leaf)){return}
  $workbench=Get-Content -LiteralPath $WorkbenchReceiptPath -Raw|ConvertFrom-Json -Depth 100
  $cases=@($workbench.batches|Where-Object{[string]$_.case_id-ceq[string]$Record.name})
  if($cases.Count-ne1){return} # Replanning may have failed before the final case existed.
  $case=$cases[0]
  if([string]$Record.name-cnotmatch'^[A-Za-z0-9_-]+$'-or$Phase-cnotmatch'^[a-z][a-z0-9_]*$'){throw 'Invalid frontend checkpoint identity.'}
  $stdout=[string]$Record.specification.stdout
  if(-not(Test-Path -LiteralPath $stdout -PathType Leaf)){throw 'Completed frontend batch has no stdout.'}
  $directory=Join-Path $RunDirectory "results/frontend_batch_completion/$Phase"
  New-Item -ItemType Directory -Path $directory -Force|Out-Null
  $receipt=Join-Path $directory ($Record.name+'.json')
  $range=@($case.source_row_range)
  if($range.Count-ne2){throw 'Completed frontend batch lacks its source row range.'}
  $fact=[ordered]@{schema_version=1;role='frontend_batch_natural_completion';
    phase=$Phase;case_id=[string]$Record.name;exit_code=0;natural_exit=$true;
    stdout_relative_path=[IO.Path]::GetRelativePath($RunDirectory,$stdout);
    count=[int]$case.count;source_row_range=@([int]$range[0],[int]$range[1])}
  if($Record.PSObject.Properties.Name-contains'observed_process_cpu_percent'){
    $fact.resource_observation=@{peak_bytes=[long]$Record.peak_managed_memory_bytes;
      process_cpu_percent=[double]$Record.observed_process_cpu_percent;
      background_cpu_percent=[double]$Record.observed_background_cpu_percent}
  }
  if($case.PSObject.Properties.Name-contains'control_records'){
    $controls=@($case.control_records|ForEach-Object{[string]$_.path})+@([string]$case.iob_path,[string]$case.iob_reopen_record.path)
  }else{
    $controls=@(foreach($kind in @('program','particles','build_spec','iob')){
      $item=$case.outputs.$kind
      if($null-eq$item){throw "Completed frontend batch lacks $kind."}
      [string]$item.path
    })
  }
  foreach($path in $controls){
    if(-not(Test-Path -LiteralPath $path -PathType Leaf)){throw "Completed frontend batch lacks control $path."}
  }
  Write-RunJson -Path $receipt -Value $fact -Atomic
}

function Invoke-FrontendIobBuild {
  [CmdletBinding()]
  param(
    $NativeOperations=$null,[string]$NativeResourceReleaseId='simion',
    [Parameter(Mandatory)]$Package,
    [Parameter(Mandatory)]$Case,[Parameter(Mandatory)][string]$Phase,
    [Parameter(Mandatory)][string]$RunDirectory,
    [Parameter(Mandatory)][string]$SimionExe,[Parameter(Mandatory)]$Limits,
    [string]$Python='', [string]$RepoRoot='', [scriptblock]$IobVerification=$null
  )
  $name=[string]$Case.case_id
  $paths=@([string]$Case.working_directory,[string]$Case.iob_path)+@($Case.iob_builder_arguments|Where-Object{[IO.Path]::IsPathFullyQualified([string]$_)})
  if(($Case-is[Collections.IDictionary]-and$Case.Contains('generated_paths'))-or$Case.PSObject.Properties.Name-contains'generated_paths'){$paths+=@($Case.generated_paths)}
  foreach($key in @('program_path','particle_input')){
    if(($Case-is[Collections.IDictionary]-and$Case.Contains($key))-or$Case.PSObject.Properties.Name-contains$key){$paths+=@([string]$Case.$key)}
  }
  foreach($key in @('control_records','seed_records','iob_pa_guard_records')){
    if(($Case-is[Collections.IDictionary]-and$Case.Contains($key))-or$Case.PSObject.Properties.Name-contains$key){$paths+=@($Case.$key|ForEach-Object{[string]$_.path})}
  }
  if(($Case-is[Collections.IDictionary]-and$Case.Contains('seed_placeholder_record'))-or$Case.PSObject.Properties.Name-contains'seed_placeholder_record'){$paths+=@([string]$Case.seed_placeholder_record.path)}
  $execution=Get-RunNativeExecutionContext -Package $Package -Paths $paths -Tool SIMION
  $arguments=Project-RunPath -Paths ([string[]]$Case.iob_builder_arguments) -ArtifactRunDir $Package.artifact_run_dir -RunDir $execution.run_dir -Python $Package.python
  $nativeReturned=$false
  $nativeAttempted=$false
  try {
  $nativeAttempted=$true
  $result=Invoke-ResourceBudgetedProcess -Limits $Limits -RunDir $RunDirectory -FilePath $SimionExe `
    -ArgumentList ([string[]]$arguments) -WorkingDirectory ([string]$execution.projected_paths[0]) -Environment $execution.environment `
    -UsagePath (Join-Path $RunDirectory "logs/$Phase.$name.assembly.resource_usage.json") `
    -RedirectStandardOutput (Join-Path $RunDirectory "logs/$Phase.$name.assembly.stdout.log") `
    -RedirectStandardError (Join-Path $RunDirectory "logs/$Phase.$name.assembly.stderr.log")
  $nativeReturned=$true
  if($null-ne$NativeOperations){Add-FrontendNativeOperation -NativeOperations $NativeOperations -NativeResourceReleaseId $NativeResourceReleaseId -OperationId ($Phase+'.iob.'+$name) -ProcessRecord $result}
  if($result.resource_budget_exceeded-or[int]$result.exit_code-ne0-or-not(Test-Path -LiteralPath ([string]$Case.iob_path))){
    throw "Frontend IOB assembly failed: $Phase/$name"
  }
  if($IobVerification){
    Invoke-RunToolRootContext -RepoRoot $RepoRoot -Environment $execution.environment -Operation {
      & $IobVerification -Operation after_build -Case $Case -BuildResult $result -Phase $Phase -RunDirectory $RunDirectory `
        -SimionExe $SimionExe -Limits $Limits -Python $Python -RepoRoot $RepoRoot
    }
  }
  } catch {
    if($null-ne$NativeOperations){Add-FrontendNativeOperation -NativeOperations $NativeOperations -NativeResourceReleaseId $NativeResourceReleaseId -OperationId ($Phase+'.iob.'+$name) -ExceptionData $_.Exception.Data}
    # This helper also builds the first IOB before a batch wave exists. Carry
    # an unknown native builder/inspector to the same owner release boundary.
    if(($nativeAttempted-and-not$nativeReturned-and(-not$_.Exception.Data.Contains('observed_process_exit_confirmed')-or
         $_.Exception.Data['observed_process_exit_confirmed']-isnot[bool]-or-not[bool]$_.Exception.Data['observed_process_exit_confirmed']))-or
       ($_.Exception.Data.Contains('observed_process_exit_confirmed')-and-not[bool]$_.Exception.Data['observed_process_exit_confirmed'])){
      $_.Exception.Data['simion_wave_writer_completion_confirmed']=$false
    }
    throw
  }
}
