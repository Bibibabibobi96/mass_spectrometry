[CmdletBinding()]
param([Parameter(Mandatory)][string]$PhaseSpec,[Parameter(Mandatory)][string]$Python)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$packageRoot=Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
# Store-bound exact worker identity is mandatory before creating files or native work.
$started=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks
& $Python -I -B -c 'import sys;from pathlib import Path;from msplatform.execution.paired_pulse_worker import authenticate_phase;authenticate_phase(Path(sys.argv[1]),int(sys.argv[2]),int(sys.argv[3]))' $PhaseSpec $PID $started
if($LASTEXITCODE-ne0){throw 'Paired pulse requires its exact active managed Store phase capability.'}
$spec=Get-Content -LiteralPath $PhaseSpec -Raw|ConvertFrom-Json -AsHashtable -Depth 100
$env:MASS_SPECTROMETRY_PAIRED_PULSE_PHASE_SPEC=$PhaseSpec
$Phase=[string]$spec.phase;$RunId=[string]$spec.run_id;$Request=[string]$spec.request
$RepoRoot=[string]$spec.repository_root;$SimionExe=[string]$spec.simion_exe
$executionResources=Join-Path $packageRoot 'execution/resources'
. (Join-Path $executionResources 'run_artifact_support.ps1')
$hostContext=$env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON|ConvertFrom-Json -AsHashtable
$pathContext=@{host_resource_state_path=[string]$hostContext.host_state_path;execution_root=$env:MASS_SPECTROMETRY_EXECUTION_ROOT}
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
. (Join-Path $executionResources 'resource_process_support.ps1')
. (Join-Path $packageRoot 'adapters/simion/resources/short_pa_path_support.ps1')
. (Join-Path $executionResources 'dependencies.ps1')
. (Join-Path $packageRoot 'adapters/simion/resources/frontend_flight_support.ps1')
. (Join-Path $packageRoot 'adapters/simion/resources/paired_pulse_iob_verification.ps1')
$artifactRunDir=[IO.Path]::GetFullPath($env:MASS_SPECTROMETRY_RUN_DIRECTORY)
$executionRunDir=[IO.Path]::GetFullPath($env:MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY)
$package=@{python=$Python;run_dir=$executionRunDir;artifact_run_dir=$artifactRunDir;input_dir=(Join-Path $executionRunDir 'inputs');result_dir=(Join-Path $executionRunDir 'results');log_dir=(Join-Path $executionRunDir 'logs');run_config=(Join-Path $artifactRunDir 'run_config.json');execution_alias=$(if($executionRunDir-ne$artifactRunDir){$executionRunDir}else{$null});execution_path_capacity=$null;native_path_preparation=@{calls=0;elapsed_seconds=0.;transport_bytes=0}}
$lease=$null;$paGuards=@();$frozen=$null;$writerUnknown=$false;$hostReleaseUnknown=$false;$writersStopped=$true;$failure=$null
$nativeExecuted=$false;$stage=$Phase
$nativeOperations=[Collections.Generic.List[object]]::new();$resourceReleases=[Collections.Generic.List[object]]::new()
$phaseTimings=[ordered]@{};$runClock=[Diagnostics.Stopwatch]::StartNew();$stageClock=[Diagnostics.Stopwatch]::StartNew()
$header="import json,sys; from pathlib import Path; from msplatform.applications.paired_accelerator_pulse import prepare_managed_pulse_phase, materialize_simion_continuation, plan_simion_replay_continuation; from msplatform.adapters.simion.paired_pulse import collect_simion_batches; from msplatform.adapters.comsol.paired_pulse import materialize_comsol_task; "
function Assert-PairedPulseCapability {
  param([Parameter(Mandatory)][string]$ExpectedPhase)
  $currentStarted=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks
  & $Python -I -B -c 'import sys;from pathlib import Path;from msplatform.execution.paired_pulse_worker import authenticate_phase;s=authenticate_phase(Path(sys.argv[1]),int(sys.argv[2]),int(sys.argv[3]));assert s["phase"]==sys.argv[4] and not s["adopt"]' $PhaseSpec $PID $currentStarted $ExpectedPhase
  if($LASTEXITCODE-ne0){throw 'Native pulse leaf requires its exact active managed phase.'}
}
function Close-PairedHostStage {
  if(-not$lease){return}
  $token=[string]$lease.token
  try{$released=Exit-HostResourceStage -Lease $lease -PassThru}catch{$script:writerUnknown=$true;$script:hostReleaseUnknown=$true;throw}
  # Inherited stages restore their environment without releasing the parent grant.
  if(-not$lease.inherited-and($null-eq$released-or$released.status-ne'released'-or$released.token-ne$token)){$script:writerUnknown=$true;$script:hostReleaseUnknown=$true;throw 'Paired host release is unconfirmed.'}
  if(@($nativeOperations|Where-Object resource_release_id -eq $token).Count){
    Add-RunArtifactResourceRelease -ResourceReleases $resourceReleases -ReleaseId $token -Receipt @{host_release=@{inherited=[bool]$lease.inherited;token=$token;result=$released;error=$null}}
  }
  $script:lease=$null
}
function Set-PairedStage([string]$Name){
  if($stage){$phaseTimings[$stage]=[double]$stageClock.Elapsed.TotalSeconds}
  $script:stage=$Name;$stageClock.Restart()
}

function Invoke-PulsePython {
  param([string]$Code,[string[]]$Arguments=@())
  Invoke-RunToolRootContext -RepoRoot $frozen.execution_root -Operation {
    $stdout=Join-Path $package.log_dir ($stage+'.python.stdout.json')
    $stderr=Join-Path $package.log_dir ($stage+'.python.stderr.log')
    &$Python -B -c ($header+$Code) @Arguments 1>$stdout 2>$stderr
    if($LASTEXITCODE-ne0){throw ("Paired pulse Python stage failed: "+(Get-Content -LiteralPath $stderr -Raw))}
    return Get-Content -LiteralPath $stdout -Raw|ConvertFrom-Json -AsHashtable -Depth 100
  }
}
function Invoke-PairedPulseBaseline {
  Assert-PairedPulseCapability -ExpectedPhase baseline
  $seed=Join-Path $frozen.execution_root 'src/msplatform/adapters/simion/resources/1_instance_seed.iob'
  $runtimeInputs=@('--plan',$planPath,'--code-root',$frozen.execution_root,'--field-pa',$fieldPa,'--seed-iob',$seed)
  $continuationArguments=@{}
  if($PredecessorManifest){
    Set-PairedStage 'simion_unit_continuation'
    $continuation=Invoke-PulsePython 'print(json.dumps(materialize_simion_continuation(Path(sys.argv[1]),Path(sys.argv[2]),json.loads(Path(sys.argv[3]).read_text(encoding="utf-8-sig")),code_root=Path(sys.argv[4]),field_pa=Path(sys.argv[5]),seed_iob=Path(sys.argv[6]))))' `
      @($planPath,$package.artifact_run_dir,$stagesPath,$frozen.execution_root,$fieldPa,$seed)
    if($null-ne$continuation){
      $null=Copy-VerifiedRunInput -Source $continuation.fixed_dispatch_plan_path -Destination $dispatchPath
      $continuationArguments=@{FixedDispatchPlanPath=$dispatchPath;ContinuationPlanPath=$continuation.continuation_plan_path;ContinuationWorkbench=$continuation.workbench}
      $config=Get-Content -LiteralPath $package.run_config -Raw|ConvertFrom-Json -AsHashtable -Depth 100
      $config.inputs.simion_whole_unit_continuation=$continuation.continuation_record.path
      $reuseIndex=0
      foreach($unit in $continuation.workbench.batches){
        # Bind the actual reused ancestor outputs through this direct parent.
        if(($unit-is[Collections.IDictionary]-and$unit.Contains('continuation_source'))-or
           $unit.PSObject.Properties.Name-contains'continuation_source'){
          foreach($record in $unit.continuation_source.terminal_outputs){$config.inputs["reused_baseline_$reuseIndex"]=$record.path;$reuseIndex++}
        }
      }
      Write-RunJson -Path $package.run_config -Value $config -Depth 100
      if($continuation.field.path-ne$fieldPa){
        $oldField=$continuation.field
        $oldGuard=Protect-ImmutablePaSource -Source $oldField.path -ExpectedBytes $oldField.bytes -ExpectedSha256 $oldField.sha256
        $paGuards+=@([string]$oldGuard.path)
      }
    }
  }
  Set-PairedStage 'simion_flight'
  $workbench=Invoke-FrontendFlightPhase -Package $package -RunDirectory $package.artifact_run_dir -ProjectRunsRoot (Split-Path -Parent $package.artifact_run_dir) `
    -RepoRoot $frozen.execution_root -Python $Python -RuntimeModule msplatform.applications.paired_accelerator_pulse `
    -SimionExe $SimionExe -Limits ([pscustomobject]$budget.limits) -Phase pulse -RuntimeInputArguments $runtimeInputs -WorkbenchReceiptPath $workbenchPath `
    -IobVerification ${function:Confirm-PulseIobVerification} -NativeOperations $nativeOperations -NativeResourceReleaseId ([string]$lease.token) `
    -OnProcessCompleted {param($record) Write-FrontendBatchCheckpoint -Record $record -Phase 'pulse' -RunDirectory $package.artifact_run_dir `
      -RunConfig $package.run_config -WorkbenchReceiptPath $workbenchPath -DispatchPlanPath $dispatchPath -Python $Python -RepoRoot $RepoRoot} @continuationArguments
  if(@($workbench.native_process_records).Count){$nativeExecuted=$true}
  Write-RunJson -Path $workbenchPath -Depth 100 -Value $workbench
  $lease=Update-HostResourceStage -Lease $lease -Stage postprocess -Budget (Get-HostResourceBudget -Role SIMION -Stage postprocess) -RetainedMemoryBytes 0
  Set-PairedStage 'collect_baseline'
  $null=Invoke-PulsePython 'print(json.dumps(collect_simion_batches(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]),phase="baseline")))' `
    @($planPath,$workbenchPath,$package.artifact_run_dir)
}
function Register-PulseInputs {
  $config=Get-Content -LiteralPath $package.run_config -Raw|ConvertFrom-Json -AsHashtable -Depth 100
  foreach($file in Get-ChildItem -LiteralPath $package.input_dir -Recurse -File){
    $relative=[IO.Path]::GetRelativePath($package.input_dir,$file.FullName)
    $config.inputs[$relative]=Join-Path (Join-Path $package.artifact_run_dir 'inputs') $relative
  }
  Write-RunJson -Path $package.run_config -Depth 100 -Value $config
}
try{
  foreach($name in @('inputs','results','logs','comsol','simion')){$null=New-Item -ItemType Directory -Path (Join-Path $executionRunDir $name) -Force}
  $lease=Enter-HostResourceStage -StatePath $pathContext.host_resource_state_path -Role $spec.role -Stage $spec.stage -Budget (Get-HostResourceBudget -Role $spec.role -Stage $spec.stage) -RunId $RunId
  if($Phase-eq'prepare'){
  Set-PairedStage 'freeze_inputs'
  $null=Copy-VerifiedRunInput -Source $Request -Destination (Join-Path $package.input_dir 'request.json')
  if($spec.mode-eq'execute'){$budgetPath=Copy-VerifiedRunInput -Source $spec.execution_budget -Destination (Join-Path $package.input_dir 'execution_budget.json')}
  $frozen=Freeze-ConsumerDependencies -Python $Python -RepoRoot $RepoRoot -CorePackageRoot $packageRoot `
    -ContractPath (Join-Path $packageRoot 'execution/resources/runtime_dependencies.json') `
    -InputDir $package.input_dir -OwnerId instrument_assembly -ConsumerId paired_accelerator_pulse
  $config=Get-Content -LiteralPath $package.run_config -Raw|ConvertFrom-Json -AsHashtable -Depth 100
  $config.inputs.code_inventory=[string]$frozen.code_inventory_path
  $config.inputs.dependency_contract=[string]$frozen.dependency_contract_path
  $config.parameters=@{workflow='paired_accelerator_pulse';request_source_path=$Request;dry_run=($spec.mode-eq'prepare');solver_authorized=($spec.mode-eq'execute')}
  Write-RunJson -Path $package.run_config -Depth 100 -Value $config
  $planPath=Join-Path $package.artifact_run_dir 'inputs/pulse/paired_accelerator_pulse_plan.json'
  Set-PairedStage 'prepare_pulse'
  $plan=Invoke-PulsePython 'print(json.dumps(prepare_managed_pulse_phase(Path(sys.argv[1]),int(sys.argv[2]),int(sys.argv[3]),Path(sys.argv[4]))))' `
    @($PhaseSpec,[string]$PID,[string]$started,(Join-Path $package.artifact_run_dir 'inputs/request.json'))
  Write-RunJson -Path (Join-Path $package.result_dir 'preparation_receipt.json') -Depth 100 -Value @{
    schema_version=1;role='paired_accelerator_pulse_preparation';status='success';native_executed=$false;plan=$planPath;particle_count=$plan.particle_count}

  Write-RunJson -Path (Join-Path $package.input_dir "pulse_frozen_context.json") -Value $frozen -Depth 100
  }else{
    $frozen=Get-Content -LiteralPath (Join-Path $package.input_dir 'pulse_frozen_context.json') -Raw|ConvertFrom-Json -AsHashtable -Depth 100
    $planPath=Join-Path $package.artifact_run_dir 'inputs/pulse/paired_accelerator_pulse_plan.json'
    $plan=Get-Content -LiteralPath $planPath -Raw|ConvertFrom-Json -AsHashtable -Depth 100
    $sourceGuard=Protect-ImmutablePaSource -Source $plan.source_table.path -ExpectedBytes $plan.source_table.bytes -ExpectedSha256 $plan.source_table.sha256
    $paGuards+=@([string]$sourceGuard.path)
    $budget=if($spec.mode-eq'execute'){Get-Content -LiteralPath $spec.execution_budget -Raw|ConvertFrom-Json -AsHashtable -Depth 100}else{$null}
    $stagesPath=Join-Path $package.input_dir 'completed_pulse_stages.json'
    $completed=Get-Content -LiteralPath $stagesPath -Raw|ConvertFrom-Json -AsHashtable -Depth 100
    $PredecessorManifest=[string]$spec.predecessor_manifest
    $workbenchPath=Join-Path $package.result_dir 'pulse_workbench.json';$dispatchPath=Join-Path $package.result_dir 'pulse.dispatch_plan.json'
    $savedParticle=if($null-ne$completed.particle_model){[string]$completed.particle_model.path}else{''}
    if($spec.adopt){
      $null=Invoke-PulsePython 'from msplatform.applications.paired_accelerator_pulse import adopt_phase;print(json.dumps(adopt_phase(Path(sys.argv[1]),sys.argv[2])))' @($package.artifact_run_dir,$Phase)
    }elseif($Phase-eq'baseline'-or$Phase-eq'replay'){
      $field=$plan.input_records.simion_field_source.path|Get-Content -Raw|ConvertFrom-Json -AsHashtable -Depth 100
      $field=$field.field_record;$fieldPa=[string]$field.path
      $guard=Protect-ImmutablePaSource -Source $fieldPa -ExpectedBytes $field.bytes -ExpectedSha256 $field.sha256
      $paGuards+=@([string]$guard.path)
      if($Phase-eq'baseline'){
        . Invoke-PairedPulseBaseline
      }else{
        $workbench=Get-Content -LiteralPath $workbenchPath -Raw|ConvertFrom-Json -Depth 100
        . (Join-Path $packageRoot 'adapters/simion/resources/run_paired_pulse_replay.ps1')
        . Invoke-PairedPulseReplay
      }
    }elseif($Phase-eq'comsol'){
      $tasks=Get-Content -LiteralPath (Join-Path $package.input_dir 'pulse_comsol_task.json') -Raw|ConvertFrom-Json -AsHashtable -Depth 100
      $modelGuards=@{}
      foreach($model in @($plan.model)+$(if($savedParticle){@($completed.particle_model)}else{@()})){
        if(-not$modelGuards.ContainsKey([string]$model.path)){
          $guard=Protect-ImmutablePaSource -Source $model.path -ExpectedBytes $model.bytes -ExpectedSha256 $model.sha256
          $paGuards+=@([string]$guard.path);$modelGuards[[string]$model.path]=$true
        }
      }
      . (Join-Path $packageRoot 'adapters/comsol/launcher/run_paired_pulse.ps1')
      . Invoke-PairedPulseComsol
    }elseif($Phase-eq'comparison'){
      $null=Invoke-PulsePython 'from msplatform.applications.paired_accelerator_pulse import compare_paired_accelerator_pulse;print(json.dumps(compare_paired_accelerator_pulse(*map(Path,sys.argv[1:]))))' @($planPath,(Join-Path $package.artifact_run_dir 'comsol/paired_pulse_observations.parquet'),(Join-Path $package.result_dir 'simion_pulse_baseline.json'),(Join-Path $package.result_dir 'comparison'))
    }else{throw 'Unknown closed paired pulse phase.'}
  }
  Register-PulseInputs
}catch{
  $failure=$_;$data=$failure.Exception.Data
  $writerUnknown=$writerUnknown-or[bool]$data['simion_first_batch_writer_unknown']-or[bool]$data['simion_first_batch_drain_error']-or($data.Contains('simion_wave_writer_completion_confirmed')-and-not[bool]$data['simion_wave_writer_completion_confirmed'])-or($data.Contains('observed_process_exit_confirmed')-and-not[bool]$data['observed_process_exit_confirmed'])
}finally{
  if(-not$writersStopped){$writerUnknown=$true}
  if(-not$writerUnknown){
    try{if($lease){Close-PairedHostStage}}catch{if($failure){$failure.Exception.Data['host_release_error']=$_}else{$failure=$_};$writerUnknown=$true}
    if(-not$writerUnknown){foreach($source in $paGuards){Unprotect-ImmutablePaSource -Source $source}}
  }
  if(-not$failure-and$writerUnknown){try{throw 'Paired pulse writer completion or host release is unconfirmed.'}catch{$failure=$_}}
  if(-not$writerUnknown){try{Register-PulseInputs}catch{if($failure){$failure.Exception.Data['input_binding_error']=$_}else{$failure=$_}}}
  $phaseTimings[$stage]=[double]$stageClock.Elapsed.TotalSeconds
  Write-RunJson -Path (Join-Path $package.result_dir ("paired_pulse_$Phase"+'_native_completion.json')) -Depth 100 -Value @{operations=@($nativeOperations|ForEach-Object{$_});resource_releases=@($resourceReleases|ForEach-Object{$_});writer_completion_unknown=$writerUnknown;host_release_unknown=$hostReleaseUnknown;failure_reason=$(if($failure){$failure.Exception.Message}else{$null});elapsed_seconds=$runClock.Elapsed.TotalSeconds;native_path_preparation=$package.native_path_preparation;phase_timings_seconds=$phaseTimings;failure_stage=$(if($failure){$stage}else{$null});secondary_errors=@(if($failure){foreach($key in @('host_release_error','asset_release_error','input_binding_error','completion_receipt_error','comsol_closeout_error')){if($failure.Exception.Data.Contains($key)){[string]$failure.Exception.Data[$key]}}})}
}
if($failure){throw $failure}
