<# Optional creation-time Job transport. Imported only by explicitly selected owners. #>
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'

function Start-RepositoryJobProcess {
  [CmdletBinding()]
  param([Parameter(Mandatory)][string]$FilePath,[string[]]$Arguments,
    [Parameter(Mandatory)][string]$WorkingDirectory,[Parameter(Mandatory)]$Lease,
    [Parameter(Mandatory)][string]$RunDirectory)
  if(-not$env:MASS_SPECTROMETRY_NATIVE_JOB_CONTROL){throw 'Job process requires its Store controller.'}
  if($Lease.inherited){throw 'Job process requires its actual non-inherited Host owner.'}
  $native=$env:MASS_SPECTROMETRY_NATIVE_JOB_CONTROL|ConvertFrom-Json -AsHashtable
  if($native.nonce-cnotmatch'^[a-f0-9]{32}$'){throw 'Job control nonce differs.'}
  if(Test-Path -LiteralPath $native.host){throw 'Job host handshake cannot be reused.'}
  Write-NativeJobJson $native.host @{nonce=$native.nonce;token=$Lease.token;inherited=$false}
  while(-not(Test-Path -LiteralPath $native.ack)){
    $controller=Get-Process -Id $native.parent_pid -ErrorAction Stop
    if($controller.HasExited){throw 'Job Store controller exited before binding.'}
    Start-Sleep -Milliseconds 20
  }
  $binding=Get-Content -LiteralPath $native.ack -Raw|ConvertFrom-Json -AsHashtable
  if($binding.nonce-cne$native.nonce-or-not$binding.binding_id){throw 'Job Store binding ACK differs.'}
  $directory=Join-Path $RunDirectory ('logs/job-'+$native.nonce)
  $null=[IO.Directory]::CreateDirectory($directory)
  $request=Join-Path $directory 'request.json'
  $parent=Get-Process -Id $PID
  Write-NativeJobJson $request @{directory=$directory;nonce=$native.nonce;binding_id=$binding.binding_id;
    argv=@($FilePath)+@($Arguments);cwd=$WorkingDirectory;parent_pid=$PID;
    parent_started_at_utc_ticks=$parent.StartTime.ToUniversalTime().Ticks}
  $start=[Diagnostics.ProcessStartInfo]::new()
  $start.FileName=$script:HostResourceExecutionContext.python_executable
  $start.WorkingDirectory=$WorkingDirectory;$start.UseShellExecute=$false;$start.CreateNoWindow=$true
  $start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
  foreach($arg in @('-I','-B',(Join-Path $PSScriptRoot '../windows_job_worker.py'),$request)){$start.ArgumentList.Add($arg)}
  $helper=[Diagnostics.Process]::Start($start)
  $script:RepositoryJobState=@{native=$native;binding_id=$binding.binding_id;directory=$directory;helper=$helper}
  Write-NativeJobJson $native.job_owner @{nonce=$native.nonce;binding_id=$binding.binding_id;
    helper_pid=$helper.Id;helper_started=$helper.StartTime.ToUniversalTime().Ticks;directory=$directory}
  try{
    while(-not(Test-Path -LiteralPath (Join-Path $directory 'started.json'))){
      if($helper.HasExited){throw 'Job worker exited before suspended identity publication.'}
      Start-Sleep -Milliseconds 20
    }
    $worker=Get-Content -LiteralPath (Join-Path $directory 'started.json') -Raw|ConvertFrom-Json -AsHashtable
    if($worker.nonce-cne$native.nonce-or$worker.binding_id-cne$binding.binding_id){throw 'Job suspended identity differs.'}
    $exact=Get-HostResourceNativeProcessCreationTicks -ProcessId $worker.process_id
    if([int64]$exact-ne[int64]$worker.started_at_utc_ticks){throw 'Job native creation identity differs.'}
    $null=Register-HostResourceProcess -Lease $Lease -ProcessId $worker.process_id
    $registered=[int64]$Lease.registered_work_processes[[string]$worker.process_id]
    if([math]::Abs($registered-[int64]$worker.started_at_utc_ticks)-ge10){throw 'Job Host creation identity differs.'}
    Write-NativeJobJson $native.worker @{nonce=$native.nonce;binding_id=$binding.binding_id;
      process_id=[int]$worker.process_id;started_at_utc_ticks=$registered;registration='registered';
      job_started_at_utc_ticks=[int64]$worker.started_at_utc_ticks}
    while(-not(Test-Path -LiteralPath $native.'worker-ack')){
      $controller=Get-Process -Id $native.parent_pid -ErrorAction Stop
      if($controller.HasExited){throw 'Job Store controller exited before worker ACK.'}
      Start-Sleep -Milliseconds 20
    }
    $ack=Get-Content -LiteralPath $native.'worker-ack' -Raw|ConvertFrom-Json -AsHashtable
    if($ack.nonce-cne$native.nonce-or$ack.binding_id-cne$binding.binding_id-or
       $ack.process_id-ne$worker.process_id-or$ack.started_at_utc_ticks-ne$registered-or
       $ack.job_started_at_utc_ticks-ne$worker.started_at_utc_ticks){throw 'Job Store worker ACK differs.'}
    Write-NativeJobJson (Join-Path $directory 'ack.json') @{nonce=$native.nonce;binding_id=$binding.binding_id;
      process_id=[int]$worker.process_id;started_at_utc_ticks=[int64]$worker.started_at_utc_ticks}
    $proxy=[pscustomobject]@{Helper=$helper;Id=[int]$worker.process_id;
      StartTime=[datetime]::new([int64]$worker.started_at_utc_ticks,[DateTimeKind]::Utc);
      StandardOutput=$helper.StandardOutput;StandardError=$helper.StandardError}
    $proxy|Add-Member ScriptProperty HasExited {$this.Helper.HasExited}
    $proxy|Add-Member ScriptProperty ExitCode {$this.Helper.ExitCode}
    $proxy|Add-Member ScriptMethod Refresh {$this.Helper.Refresh()}
    $proxy|Add-Member ScriptMethod WaitForExit {param([int]$Milliseconds=-1)
      if($Milliseconds-lt0){$this.Helper.WaitForExit()}else{$this.Helper.WaitForExit($Milliseconds)}}
    $proxy|Add-Member ScriptMethod Kill {param([bool]$EntireTree=$true)$this.Helper.Kill($EntireTree)}
    $proxy|Add-Member ScriptMethod Dispose {$this.Helper.Dispose()}
    return $proxy
  }catch{
    # Denied ACK: original helper owns the suspended Job and confirms drain.
    Write-NativeJobJson (Join-Path $directory 'ack.json') @{error='owner_registration_failed'}
    $helper.WaitForExit()
    throw
  }
}

function Write-NativeJobJson {
  param([string]$Path,$Value)
  $temporary=$Path+'.tmp'
  [IO.File]::WriteAllText($temporary,($Value|ConvertTo-Json -Depth 30 -Compress),[Text.UTF8Encoding]::new($false))
  [IO.File]::Move($temporary,$Path,$true)
}

function Test-RepositoryJobStopProof {
  param($Job,$Native,$Binding)
  try{
    $keys=@('schema_version','kind','nonce','binding_id','state','active_processes',
      'process_id','started_at_utc_ticks','root_exit_code')
    if(@(Compare-Object $keys @($Job.Keys)).Count-ne0-or
       -not($Job.schema_version-is[int]-or$Job.schema_version-is[long])-or
       $Job.schema_version-ne1-or$Job.kind-cne'windows_job_v1'-or
       $Job.nonce-cne$Native.nonce-or$Binding.nonce-cne$Native.nonce-or
       $Job.binding_id-cne$Binding.binding_id-or
       -not($Job.active_processes-is[int]-or$Job.active_processes-is[long])-or$Job.active_processes-ne0){return $false}
    if($Job.state-ceq'not_created'){
      return $null-eq$Job.process_id-and$null-eq$Job.started_at_utc_ticks-and$null-eq$Job.root_exit_code-and
        -not(Test-Path -LiteralPath $Native.worker)
    }
    if($Job.state-notin@('created_suspended_drained','resumed_drained')-or
       -not($Job.process_id-is[int]-or$Job.process_id-is[long])-or$Job.process_id-le0-or
       -not($Job.started_at_utc_ticks-is[long])-or$Job.started_at_utc_ticks-le0-or
       -not($Job.root_exit_code-is[int]-or$Job.root_exit_code-is[long])){return $false}
    $worker=Get-Content -LiteralPath $Native.worker -Raw|ConvertFrom-Json -AsHashtable
    return $worker.nonce-ceq$Native.nonce-and$worker.binding_id-ceq$Binding.binding_id-and
      $worker.registration-ceq'registered'-and$worker.process_id-eq$Job.process_id-and
      $worker.job_started_at_utc_ticks-eq$Job.started_at_utc_ticks
  }catch{return $false}
}

function Write-RepositoryJobCompletion {
  param([Parameter(Mandatory)]$HostRelease)
  $state=$script:RepositoryJobState
  if($null-eq$state){throw 'Job was not initialized; no stop proof.'}
  $factPath=Join-Path $state.directory 'stopped.json'
  if(-not(Test-Path -LiteralPath $factPath)){throw 'Job stop proof unavailable; Store remains unconfirmed.'}
  $fact=Get-Content -LiteralPath $factPath -Raw|ConvertFrom-Json -AsHashtable
  $job=$fact.job
  $binding=@{nonce=$state.native.nonce;binding_id=$state.binding_id}
  if(-not(Test-RepositoryJobStopProof -Job $job -Native $state.native -Binding $binding)){
    throw 'Job did not prove its exact process group empty.'
  }
  if($HostRelease.inherited-or$HostRelease.error-or$HostRelease.result.status-cne'released'-or
     $HostRelease.result.token-cne$HostRelease.token){throw 'Job Host release unconfirmed.'}
  $observation=$null;$error=$null
  if($job.state-ceq'not_created'){
    $error=@{type='JobStartFailure';message=$fact.error.message;data=@{job=$job}}
  }else{
    $observation=@{exit_code=[int]$job.root_exit_code;root_process_id=[int]$job.process_id;
      root_process_started_at_utc_ticks=[int64]$job.started_at_utc_ticks;job=$job}
    if($fact.error){$error=@{type=$fact.error.type;message=$fact.error.message;data=@{}}}
  }
  $envelope=@{observation=$observation;error=$error;host_release=$HostRelease}
  $durable=@{nonce=$state.native.nonce;binding_id=$state.binding_id;receipt=$envelope}
  if($job.state-ceq'not_created'){$durable.not_started=@{operation_id='comsol-mass-launcher';reason='os_start_failed'}}
  Write-NativeJobJson $state.native.receipt $durable
}
