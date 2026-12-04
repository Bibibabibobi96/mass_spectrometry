<# RF mass transport only: the inner solver owns its heavy grant and Job. #>
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
[Console]::InputEncoding=[Text.UTF8Encoding]::new($false)
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$request=[Console]::In.ReadToEnd()|ConvertFrom-Json -AsHashtable
$guards=[Collections.Generic.List[string]]::new()
. (Join-Path $PSScriptRoot 'windows_job_support.ps1')
try{
if($request.ContainsKey('immutable_input_records')){
  . (Join-Path $PSScriptRoot 'payload_file_support.ps1') -UnbufferedIdentityReader {
    param([string]$Source,[int64]$Length)
    $digest=& $request.context.python_executable -I -B -c 'from msplatform.io.file_identity import file_sha256_unbuffered;import sys;print(file_sha256_unbuffered(sys.argv[1]))' $Source
    if($LASTEXITCODE-ne0){throw 'Job immutable input identity verification failed.'}
    $digest
  }
  foreach($record in $request.immutable_input_records){
    $guard=Protect-ImmutablePaSource -Source $record.path -ExpectedBytes $record.bytes -ExpectedSha256 $record.sha256
    if(-not$guard.already_protected){$guards.Add([string]$guard.path)}
  }
}
$start=[Diagnostics.ProcessStartInfo]::new()
$start.FileName=$request.executable;$start.Arguments=$request.argument_line
$start.WorkingDirectory=$request.working_directory;$start.UseShellExecute=$false;$start.CreateNoWindow=$true
$start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
foreach($key in $request.environment.Keys){$start.Environment[$key]=[string]$request.environment[$key]}
$start.Environment['MASS_SPECTROMETRY_NATIVE_JOB_CONTROL']=$request.native_artifact|ConvertTo-Json -Depth 10 -Compress
$worker=[Diagnostics.Process]::Start($start)
$out=$worker.StandardOutput.ReadToEndAsync();$err=$worker.StandardError.ReadToEndAsync()
$worker.WaitForExit()
$stdout=$out.GetAwaiter().GetResult();$stderr=$err.GetAwaiter().GetResult()
[IO.File]::WriteAllText($request.stdout_path,$stdout,[Text.UTF8Encoding]::new($false))
[IO.File]::WriteAllText($request.stderr_path,$stderr,[Text.UTF8Encoding]::new($false))
$ownerPath=$request.native_artifact.job_owner
if(Test-Path -LiteralPath $ownerPath){
  $owner=Get-Content -LiteralPath $ownerPath -Raw|ConvertFrom-Json -AsHashtable
  if($owner.nonce-cne$request.native_artifact.nonce){throw 'Job helper owner identity differs.'}
  # Outer transport exit is not writer closure. Wait the exact helper handle;
  # it owns the Job and cannot return success before kernel active count is zero.
  $helper=Get-Process -Id $owner.helper_pid -ErrorAction SilentlyContinue
  if($null-ne$helper){
    try{
      if($helper.StartTime.ToUniversalTime().Ticks-ne$owner.helper_started){throw 'Job helper PID reused.'}
      $helper.WaitForExit()
    }finally{$helper.Dispose()}
  }
}
if(-not(Test-Path -LiteralPath $request.native_artifact.receipt)){throw 'RF Job writer has no complete stop/release receipt.'}
$durable=Get-Content -LiteralPath $request.native_artifact.receipt -Raw|ConvertFrom-Json -AsHashtable
[Console]::Out.WriteLine('EXECUTION_PROCESS_RESULT='+($durable.receipt|ConvertTo-Json -Depth 30 -Compress))
exit $worker.ExitCode
}finally{
  # Store binding retention does not replace an OS-held immutable-input guard.
  # A missing receipt is not a stopped writer. Keep guards until the original
  # Job worker publishes actual kernel-empty facts (formal release is separate).
  if($guards.Count-gt0-and(Test-Path -LiteralPath $request.native_artifact.host)){
    $stopped=Join-Path $request.run_directory ('logs/job-'+$request.native_artifact.nonce+'/stopped.json')
    $confirmed=$false;$lastWarning=[datetime]::MinValue
    while(-not$confirmed){
      try{
        if(Test-Path -LiteralPath $stopped){
          $fact=Get-Content -LiteralPath $stopped -Raw|ConvertFrom-Json -AsHashtable
          $binding=Get-Content -LiteralPath $request.native_artifact.ack -Raw|ConvertFrom-Json -AsHashtable
          $job=$fact.job
          $confirmed=Test-RepositoryJobStopProof -Job $job -Native $request.native_artifact -Binding $binding
        }
      }catch{$confirmed=$false}
      if(-not$confirmed){
        if(([datetime]::UtcNow-$lastWarning).TotalSeconds-ge30){
          [Console]::Error.WriteLine('JOB_INPUT_GUARD=retained; original Job writer closure unknown')
          $lastWarning=[datetime]::UtcNow
        }
        Start-Sleep -Milliseconds 100
      }
    }
  }
  foreach($source in $guards){$null=Unprotect-ImmutablePaSource -Source $source}
}
