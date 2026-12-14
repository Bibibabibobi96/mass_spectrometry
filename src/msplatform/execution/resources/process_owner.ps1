<# JSON transport to the one installed host/process owner. No scientific policy. #>
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
[Console]::InputEncoding=[Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$control=$null
if($env:MSPLATFORM_STORE_WORKER_ACK_PIPE-ceq'1'){
  Remove-Item Env:MSPLATFORM_STORE_WORKER_ACK_PIPE
  $pipe=[IO.StreamReader]::new([Console]::OpenStandardInput(),[Console]::InputEncoding)
  $request=$pipe.ReadLine()|ConvertFrom-Json -AsHashtable
  if(-not$request.ContainsKey('native_artifact')-or$request.require_store_worker_ack-ne$true){
    throw 'Store worker acknowledgement requires the original protected process owner.'
  }
  $control=$pipe.ReadLineAsync() # EOF is denial, never positive authority.
}else{$request=[Console]::In.ReadToEnd()|ConvertFrom-Json -AsHashtable}
$windowStyle=if($request.ContainsKey('window_style')){$request.window_style}else{'Hidden'}
if($windowStyle-isnot[string]-or@('Hidden','Normal')-cnotcontains$windowStyle){throw 'window_style requires exactly Hidden or Normal'}
$metering=@{}
if($request.ContainsKey('run_in_native_work')){
  if($request.run_in_native_work-isnot[bool]){throw 'run_in_native_work requires a boolean'}
  if($request.run_in_native_work){
    if(-not$request.ContainsKey('native_artifact')){throw 'Private native process work requires a protected Store owner.'}
    if($request.working_directory-isnot[string]-or-not$request.working_directory){
      throw 'Private native process work requires its exact working directory.'
    }
    $metering.TrackedScratch=$request.working_directory
  }
}
. (Join-Path $PSScriptRoot 'host_execution_lease.ps1') -HostContext $request.context
. (Join-Path $PSScriptRoot 'resource_process_support.ps1')
$lease=$null;$failure=$null;$observation=$null;$release=$null
$native=$null;$bindingId=$null;$parentStarted=$null;$script:nativeNeverStarted=$false
function Write-NativeControlJson($Path,$Value,[switch]$NoOverwrite){
  $temporary="$Path.tmp"
  [IO.File]::WriteAllText($temporary,($Value|ConvertTo-Json -Depth 30 -Compress),[Text.UTF8Encoding]::new($false))
  for($attempt=0;$attempt-lt100;$attempt++){
    try{[IO.File]::Move($temporary,$Path,(-not$NoOverwrite));return}
    catch [IO.IOException]{if($attempt-eq99){throw};Start-Sleep -Milliseconds 20}
  }
}
function Test-StoreWorkerControlEof {
  return $control.IsCompletedSuccessfully-and$null-eq$control.GetAwaiter().GetResult()
}
function Test-NativeParentAlive {
  try{$p=Get-Process -Id ([int]$native.parent_pid) -ErrorAction Stop
    return $p.StartTime.ToUniversalTime().Ticks-eq$parentStarted
  }catch{return $false}
}
$guards=[Collections.Generic.List[string]]::new()
try{
  if($request.ContainsKey('child_owns_host_grants')){
    if($request.child_owns_host_grants-isnot[bool]-or-not$request.child_owns_host_grants-or
       $request.role-cne'GATE'-or$null-eq$request.limits-or-not$request.ContainsKey('native_artifact')-or
       $env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN-or$request.environment['MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN']){
      throw 'A grant-owning child requires a bounded protected GATE wrapper without an inherited token.'
    }
    # Keep this wrapper registered to its own light lease, but do not lend
    # that grant to a provider that acquires the individual solver grants.
    $budget=Get-HostResourceBudget -Role $request.role -Stage $request.stage
    $lease=Enter-HostResourceStage -Role $request.role -Stage $request.stage -RunId $request.run_id -Budget $budget -NoEnvironment
  }else{
    $lease=Enter-HostExecutionLease -Role $request.role -Stage $request.stage -RunId $request.run_id
  }
  if($request.ContainsKey('native_artifact')){
    $native=$request.native_artifact
    if($lease.inherited){throw 'Protected native operation requires its own non-inherited host owner.'}
    if($native.nonce-cnotmatch'^[a-f0-9]{32}$'){throw 'Invalid native control nonce.'}
    $parentStarted=(Get-Process -Id ([int]$native.parent_pid) -ErrorAction Stop).StartTime.ToUniversalTime().Ticks
    $hostControl=@{nonce=$native.nonce;token=$lease.token;inherited=$false}
    if($null-ne$control){
      $hostControl.owner_pid=$lease.owner_pid
      $hostControl.owner_started=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks
    }
    Write-NativeControlJson $native.host $hostControl
    while(-not(Test-Path -LiteralPath $native.ack -PathType Leaf)){
      if($(if($null-ne$control){Test-StoreWorkerControlEof}else{-not(Test-NativeParentAlive)})){
        throw 'Native controller exited before launch authorization.'
      }
      Start-Sleep -Milliseconds 30
    }
    $ack=Get-Content -LiteralPath $native.ack -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    if($ack.nonce-cne$native.nonce-or-not$ack.binding_id){throw 'Native launch authorization differs.'}
    $bindingId=[string]$ack.binding_id
  }
  $protected=$request.ContainsKey('immutable_input_records')-and@($request.immutable_input_records).Count-gt0
  if($protected){
    . (Join-Path $PSScriptRoot 'payload_file_support.ps1') -UnbufferedIdentityReader {
      param([string]$Source,[int64]$Length)
      $digest=& $request.context.python_executable -I -B -c 'from msplatform.io.file_identity import file_sha256_unbuffered;import sys;print(file_sha256_unbuffered(sys.argv[1]))' $Source
      if($LASTEXITCODE-ne0){throw 'Immutable input unbuffered identity verification failed.'}
      $digest
    }
    foreach($record in $request.immutable_input_records){
      if(-not[IO.Path]::IsPathFullyQualified([string]$record.path)-or$record.exists-isnot[bool]-or-not$record.exists-or
         $record.bytes-is[bool]-or$record.bytes-isnot[long]-and$record.bytes-isnot[int]-or$record.bytes-lt0-or
         [string]$record.sha256-cnotmatch'^[A-Fa-f0-9]{64}$'){throw 'Invalid immutable input record.'}
      $guard=Protect-ImmutablePaSource -Source $record.path -ExpectedBytes $record.bytes -ExpectedSha256 $record.sha256
      if(-not$guard.already_protected){$guards.Add([string]$guard.path)}
    }
  }
  $limits=if($null-eq$request.limits){$null}else{[pscustomobject]$request.limits}
  $onStarted=$null;$onStartFailure=$null
  if($null-ne$control){
    if($request.environment.Keys -icontains 'MSPLATFORM_STORE_WORKER_ACK'){
      throw 'Store worker ACK capability cannot be supplied by the caller.'
    }
    $request.environment.MSPLATFORM_STORE_WORKER_ACK=@{nonce=$native.nonce;binding_id=$bindingId;
      worker=$native.worker;worker_ack=$native.'worker-ack';parent_pid=$native.parent_pid;parent_started=$parentStarted;
      owner_pid=$hostControl.owner_pid;owner_started=$hostControl.owner_started}|ConvertTo-Json -Compress
    $startup=@{registered=$false}
    $metering.OnPendingStartFailure={param($Process,$Handle,$Reason)
      if($startup.registered){
        # After registration Python alone writes the ACK. A real EOF means
        # it cannot authorize later; an existing or unreadable ACK may be positive.
        if(-not(Test-StoreWorkerControlEof)){return}
        try{
          $attributes=[IO.File]::GetAttributes($native.'worker-ack')
          if(-not($attributes -band [IO.FileAttributes]::Directory)){return}
        }catch [IO.FileNotFoundException]{}
      }else{
        if(Test-Path -LiteralPath $native.worker -PathType Leaf){return}
        try{
          Write-NativeControlJson $native.worker @{nonce=$native.nonce;binding_id=$bindingId;registration='denied';error=$Reason} -NoOverwrite
          return
        }catch{if(Test-Path -LiteralPath $native.worker -PathType Leaf){return}}
      }
      if($null-eq$Handle-or$Handle.IsClosed-or$Handle.IsInvalid-or
          -not[object]::ReferenceEquals($Handle,$Process.SafeHandle)){throw 'Original pending worker handle is unavailable.'}
      if(-not$Process.HasExited){$Process.Kill()}
      # The original root handle plus family drain still run below.
    }
  }
  if($null-ne$native){
    $onStartFailure={$script:nativeNeverStarted=$true}
    $onStarted={param($Process,$Started)
      $registration='registered'
      try{
        $null=Register-HostResourceProcess -Lease $lease -ProcessId $Process.Id
        $registered=[int64]$lease.registered_work_processes[[string]$Process.Id]
      }catch{
        $registrationFailure=$_
        try{$Process.Refresh();$confirmedExited=[bool]$Process.HasExited}catch{$confirmedExited=$false}
        if(-not$confirmedExited){throw $registrationFailure}
        $registration='quick_exit';$registered=[int64]$Started
      }
      $worker=@{nonce=$native.nonce;binding_id=$bindingId;
        process_id=[int]$Process.Id;started_at_utc_ticks=$registered;registration=$registration}
      if($null-ne$control){$worker.actual_started_at_utc_ticks=$Started}
      Write-NativeControlJson $native.worker $worker
      if($null-ne$control){$startup.registered=$registration-eq'registered'}
      while($registration-eq'registered'-and-not(Test-Path -LiteralPath $native.'worker-ack' -PathType Leaf)){
        if($null-ne$control){
          if(Test-StoreWorkerControlEof){throw 'Controller closed before Store worker acknowledgement.'}
        }elseif(-not(Test-NativeParentAlive)){break}
        Start-Sleep -Milliseconds 30
      }
      if($registration-eq'registered'-and(Test-Path -LiteralPath $native.'worker-ack' -PathType Leaf)){
        $workerAck=Get-Content -LiteralPath $native.'worker-ack' -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
        if($null-ne$control){
          Assert-RepositoryStoreWorkerAckIdentity $workerAck $native.nonce $bindingId $Process.Id $Started
        }elseif($workerAck.nonce-cne$native.nonce-or$workerAck.binding_id-cne$bindingId){
          throw 'Native worker acknowledgement differs.'
        }
      }
    }
  }
  $observation=Invoke-ResourceBudgetedProcess -Limits $limits -RunDir $request.run_directory `
    -UsagePath $request.usage_path -FilePath $request.executable -ArgumentList @($request.argument_line) `
    -WorkingDirectory $request.working_directory -RedirectStandardOutput $request.stdout_path `
    -RedirectStandardError $request.stderr_path -Environment $request.environment -WindowStyle $windowStyle -RequireImmutableInputDrain:($protected-or$null-ne$native) `
    -ProcessObservationMetadata @{run_id=$request.run_id;role=$request.role;stage=$request.stage} -OnStarted $onStarted -OnStartFailure $onStartFailure @metering
}catch{
  $failure=@{type=$_.Exception.GetType().FullName;message=$_.Exception.Message;data=@{}}
  foreach($key in $_.Exception.Data.Keys){$failure.data[[string]$key]=$_.Exception.Data[$key]}
}finally{
  foreach($path in $guards){
    try{$null=Unprotect-ImmutablePaSource -Source $path}
    catch{if($null-eq$failure){$failure=@{type=$_.Exception.GetType().FullName;message=$_.Exception.Message;data=@{}}}
      else{$failure.data['immutable_input_release_error']=$_.Exception.Message}}
  }
  if($null-ne$lease){
    $release=@{inherited=[bool]$lease.inherited;token=[string]$lease.token;result=$null;error=$null
      admission_wait_seconds=[double]$lease.admission_wait_seconds;initial_wait_reason=[string]$lease.initial_wait_reason}
    try{$release.result=Exit-HostResourceStage -Lease $lease -PassThru}
    catch{$release.error=$_.Exception.Message}
  }
}
$envelope=@{observation=$observation;error=$failure;host_release=$release}
if($null-ne$native-and$bindingId){
  $durable=@{nonce=$native.nonce;binding_id=$bindingId;receipt=$envelope}
  if($script:nativeNeverStarted){$durable.not_started=@{operation_id=$request.native_artifact_operation_id;reason='os_start_failed'}}
  Write-NativeControlJson $native.receipt $durable
}
[Console]::Out.WriteLine('EXECUTION_PROCESS_RESULT='+($envelope|ConvertTo-Json -Depth 24 -Compress))
if($null-ne$failure-or$null-eq$release-or$release.error-or
  (-not$release.inherited-and($null-eq$release.result-or$release.result.status-ne'released'))){exit 1}
exit 0
