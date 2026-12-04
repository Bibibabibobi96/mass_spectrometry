# Internal SIMION process/temporary-directory transport; dot-source from the OA–MR application.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-SimionStage {
  param([string]$Stage,[string[]]$Arguments,[Parameter(Mandatory)]$ResourceLease,[bool]$RegisterHostProcess=$true,[hashtable]$Environment=@{})
  $start=[Diagnostics.ProcessStartInfo]::new()
  $start.FileName=$simion
  $start.WorkingDirectory=$solverDir
  $start.UseShellExecute=$false
  $start.CreateNoWindow=$true
  $start.RedirectStandardOutput=$true
  $start.RedirectStandardError=$true
  $start.StandardOutputEncoding=[Text.UTF8Encoding]::new($false)
  $start.StandardErrorEncoding=[Text.UTF8Encoding]::new($false)
  foreach($argument in $Arguments){$start.ArgumentList.Add($argument)}
  foreach($entry in $Environment.GetEnumerator()){$start.Environment[[string]$entry.Key]=[string]$entry.Value}
  $process=[Diagnostics.Process]::Start($start)
  $writerCompletion.stopped=$false
  $nativeObservation=@{exit_confirmed=$false;returncode=$null;process_id=[int]$process.Id;process_started_at_utc_ticks=[long]$process.StartTime.ToUniversalTime().Ticks}
  $nativeOperations.Add(@{operation_id=$Stage;resource_release_id='simion';observation=$nativeObservation})
  $nativeCompletion=@{role='powershell_process_completion';process_id=$nativeObservation.process_id;process_started_at_utc_ticks=$nativeObservation.process_started_at_utc_ticks;exit_confirmed=$false;returncode=$null;stdout_drained=$false;stderr_drained=$false}
  $logWriter=$null
  try{
    $logWriter=[IO.StreamWriter]::new((Join-Path $logDir "$Stage.log"),$false,[Text.UTF8Encoding]::new($false))
    $logWriter.AutoFlush=$true
    $streams=@(
      [pscustomobject]@{Reader=$process.StandardOutput;Pending=$process.StandardOutput.ReadLineAsync();Done=$false},
      [pscustomobject]@{Reader=$process.StandardError;Pending=$process.StandardError.ReadLineAsync();Done=$false}
    )
    $elapsed=[Diagnostics.Stopwatch]::StartNew()
    $nextHeartbeat=30.0
    $lastKeyEvent='process_started'
    $reportedError=$false
    $errorPattern='(?i)^\s*error,|Failed saving PA|Aborting PA updates'
    $importantPattern='(?i)^MRTOF_TRANSPORT:|^MRTOF_NATIVE_FAST_ADJUST (begin|complete)\b|^MRTOF_EVENT (turn|slow_turn|drift_phase_candidate|target_k|target_k_phase_sample|detector|terminal|splat|accelerator_safe_exit|accelerator_reentry)\b|status,Flying particles\.|Fly completed\.|\b(?:loading|loaded)\b.*\.pa|(?:^|[ _])(?:PASS|FAIL|ERROR|STOP)(?:\b|=)'
    Write-Host "SIMION_STAGE=START STAGE=$Stage PID=$($process.Id)"
    if($RegisterHostProcess-and-not$process.HasExited){
      try{Register-HostResourceProcess -Lease $ResourceLease -ProcessId $process.Id}
      catch{
        if(-not$process.HasExited-or-not$_.Exception.Message.Contains('registered process must be a live descendant')){throw}
        Write-Host "HOST_RESOURCE_PROCESS=COMPLETED_BEFORE_REGISTRATION STAGE=$Stage PID=$($process.Id)"
      }
    }elseif($RegisterHostProcess){
      Write-Host "HOST_RESOURCE_PROCESS=COMPLETED_BEFORE_REGISTRATION STAGE=$Stage PID=$($process.Id)"
    }
    # Both pipes always have an outstanding read.  Process completed lines on
    # this runspace; callbacks on .NET worker threads cannot safely run PS code.
    while(-not($streams[0].Done-and$streams[1].Done)-or-not$process.HasExited){
      $progressed=$false
      foreach($stream in $streams){
        if($stream.Done-or-not$stream.Pending.IsCompleted){continue}
        $line=$stream.Pending.GetAwaiter().GetResult()
        $progressed=$true
        if($null-eq$line){$stream.Done=$true;continue}
        $logWriter.WriteLine($line)
        if($line-match$errorPattern){$reportedError=$true}
        if($line-match$errorPattern-or$line-match$importantPattern){
          $lastKeyEvent=$line
          Write-Host $line
        }
        $stream.Pending=$stream.Reader.ReadLineAsync()
      }
      if($elapsed.Elapsed.TotalSeconds-ge$nextHeartbeat){
        $process.Refresh()
        $cpuSeconds=$process.TotalProcessorTime.TotalSeconds
        Write-Host ("SIMION_STAGE=RUNNING STAGE={0} ELAPSED_S={1:F1} CPU_S={2:F1} LAST_KEY_EVENT={3}" -f $Stage,$elapsed.Elapsed.TotalSeconds,$cpuSeconds,$lastKeyEvent)
        $nextHeartbeat=$elapsed.Elapsed.TotalSeconds+30.0
      }
      if(-not$progressed){Start-Sleep -Milliseconds 20}
    }
    $process.WaitForExit()
    $nativePhaseTimings[$Stage]=$elapsed.Elapsed.TotalSeconds
    $writerCompletion.stopped=$true
    $nativeObservation.exit_confirmed=$true;$nativeObservation.returncode=[int]$process.ExitCode
    $nativeCompletion.exit_confirmed=$true;$nativeCompletion.returncode=[int]$process.ExitCode
    $nativeCompletion.stdout_drained=[bool]$streams[0].Done;$nativeCompletion.stderr_drained=[bool]$streams[1].Done
    Write-Host ("SIMION_STAGE=EXIT STAGE={0} EXIT_CODE={1} ELAPSED_S={2:F1}" -f $Stage,$process.ExitCode,$elapsed.Elapsed.TotalSeconds)
    if($process.ExitCode-ne 0){throw "SIMION stage failed: $Stage"}
    # SIMION can report a guarded PA save failure while returning exit zero.
    if($reportedError){
      throw "SIMION stage reported an error despite exit zero: $Stage"
    }
    return @{observation=$nativeObservation;managed_process_completion=$nativeCompletion}
  }catch{
    $_.Exception.Data['native_operation_observation']=@{observation=$nativeObservation;managed_process_completion=$nativeCompletion}
    throw
  }finally{if($null-ne$logWriter){$logWriter.Dispose()};$process.Dispose()}
}
function Remove-TemporarySolverDirectory {
  param([string]$Path)
  if([string]::IsNullOrWhiteSpace($Path)-or-not(Test-Path -LiteralPath $Path)){return}
  $resolved=[IO.Path]::GetFullPath($Path)
  $temporaryRoot=[IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd([IO.Path]::DirectorySeparatorChar)+[IO.Path]::DirectorySeparatorChar
  if(-not$resolved.StartsWith($temporaryRoot,[StringComparison]::OrdinalIgnoreCase)){throw "Refusing to remove non-temporary solver directory: $resolved"}
  for($attempt=1;$attempt-le8;$attempt++){
    try{
      Remove-Item -LiteralPath $resolved -Recurse -Force -ErrorAction Stop
      return
    }catch{
      if($attempt-eq8){throw}
      # SIMION may release its final mapped PA handle shortly after the child
      # process exits.  Retry only this verified temporary directory; never
      # widen the deletion target or hide a persistent cleanup failure.
      [GC]::Collect()
      [GC]::WaitForPendingFinalizers()
      Start-Sleep -Milliseconds (250*$attempt)
    }
  }
}
