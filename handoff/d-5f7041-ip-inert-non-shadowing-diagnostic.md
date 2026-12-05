# Windows IP inert direct interpreter diagnostic, isolated PowerShell names

Pinned execution and the prior exact isolated ordinary installation are 5f7041f77ef51cd663da3128a32ad6b8b0297d90. This is diagnostic only, never acceptance of a later release. The diagnostic uses no commercial solver or real memory pressure. Check isolated empty local temp root, no inherited or active production grant, same exact packages. First natural only; any failure stops before pressure. Only artificial writer uses the pinned Python's resolved base executable; application and scheduler continue using the installed package interpreter. Reject incorrect PID, birth, parent and executable. Retain the primary failure if cleanup also fails. Shared test state uses fixture-specific names so dispatcher-local variables cannot shadow it; no change to dispatch or lease code.

PowerShell, 11,822 bytes LF with final LF, SHA256 `0d45f8e6ca0f60f8bf7d55fc2e6571184506cb32953415b59239dc197cc5e690`.

```powershell
# IP sample stop/usage HOLD. Run only on a Windows isolated PowerShell 7 process.
[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$ExecutionResources,
  [Parameter(Mandatory)][string]$Python,
  [Parameter(Mandatory)][string]$Root,
  [Parameter(Mandatory)][string]$Policy,
  [Parameter(Mandatory)][string]$Worker,
  [ValidateSet('natural','pressure')][string]$Arm='natural'
)
$ErrorActionPreference='Stop'
$ipFixtureArm=$Arm
if(-not $IsWindows){throw 'Windows-only proof; no Linux workaround for the host scheduler.'}
$ctx=@{workspace=$Root;python_executable=$Python;host_state_path=(Join-Path $Root 'test-state.sqlite3');policy_path=$Policy}
. (Join-Path $ExecutionResources 'host_execution_lease.ps1') -HostContext $ctx
. (Join-Path $ExecutionResources 'simion_dispatch_support.ps1')
$run=Join-Path $Root 'run'
$ipFixturePrivateRoot=Join-Path $Root 'private'
$null=New-Item -ItemType Directory -Path $run,$ipFixturePrivateRoot
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=$ctx.host_state_path
# Refuse inherited grant; isolated process only and private SQLite, never use a real active host grant.
if($env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN){throw 'Unexpected inherited host token'}
# Only the inert stdlib worker uses the direct base executable. Plan/Store and
# resource scheduler calls stay on the admitted installed interpreter ($Python).
$baseOutput=@(& $Python -I -c 'from pathlib import Path; import sys; print(Path(sys._base_executable).resolve(strict=True))')
if($LASTEXITCODE-ne0-or$baseOutput.Count-ne1-or-not[IO.Path]::IsPathFullyQualified([string]$baseOutput[0])){
  throw 'Cannot resolve the direct stdlib test interpreter from the admitted Python'
}
$ipFixtureDirectPython=(Resolve-Path -LiteralPath ([string]$baseOutput[0])).Path
if(-not(Test-Path -LiteralPath $ipFixtureDirectPython -PathType Leaf)){throw 'Direct stdlib test interpreter is not a file'}
$plan=Join-Path $run 'dispatch.json'
$planCode=@'
import json,sys
from pathlib import Path
from msplatform.execution.simion_dispatch import plan_simion_dispatch
p=plan_simion_dispatch(dict(solver="SIMION",field_kind="electrostatic",particle_count=1,independent_particles=True), [],
    available_memory_bytes=8*1024**3,total_physical_memory_bytes=16*1024**3,logical_processors=4)
p["estimation"]=dict(kind="exact_resource_profile",per_process_memory_budget_bytes=1024**2,per_process_cpu_percent=1.)
p["limits"].update(maximum_concurrency=1,launch_stagger_seconds=1,memory_critical_seconds=1,memory_recovery_stable_seconds=1,
    maximum_memory_recovery_attempts=1,maximum_memory_danger_termination_attempts=1)
Path(sys.argv[1]).write_text(json.dumps(p),encoding="utf-8")
'@
& $Python -I -c $planCode $plan
if($LASTEXITCODE-ne0){throw 'Cannot form the real dispatcher input plan'}
$ipFixtureRegisteredIdentities=[Collections.Generic.List[object]]::new()
$ipFixtureStartedIdentities=[Collections.Generic.List[object]]::new()
$ipFixtureLaunchNonce=[guid]::NewGuid().ToString('N')
$ipFixtureNaturalCallbacks=[Collections.Generic.List[object]]::new()
$stdout=Join-Path $run 'worker.out'
$usagePath=Join-Path $run 'usage.json'
$ipFixtureLease=Enter-HostExecutionLease -Role SIMION -Stage mrtof_flight -RunId 'ip-sample-inert-stop' -StatePath $ctx.host_state_path
if($ipFixtureLease.inherited){throw 'Fixture requires an actual independently acquired lease'}
# Capture the launched root before registration. Refuse to infer success on quick exit.
function Get-IpInertLaunchSnapshot($Record) {
  $chain=[Collections.Generic.List[object]]::new()
  $target=[int]$Record.root_process_id
  for($depth=0;$depth-lt 8-and$target-gt0;$depth++){
    $entry=Get-CimInstance Win32_Process -Filter ("ProcessId = {0}" -f $target)
    if($null-eq$entry){break}
    $chain.Add(@{pid=[int]$entry.ProcessId;parent_pid=[int]$entry.ParentProcessId;
      birth=[int64]$entry.CreationDate.ToUniversalTime().Ticks})
    if($target-eq$PID-or[int]$entry.ParentProcessId-eq$target){break}
    $target=[int]$entry.ParentProcessId
  }
  $Record.process.Refresh()
  return @{owner_pid=$PID;root_pid=[int]$Record.root_process_id;
    root_birth=[int64]$Record.root_process_started_at_utc_ticks;
    has_exited=[bool]$Record.process.HasExited;chain=$chain.ToArray()}
}
$ipFixtureRegister={param($record)
  $identity=@{pid=[int]$record.root_process_id;born=[int64]$record.root_process_started_at_utc_ticks}
  $ipFixtureStartedIdentities.Add($identity)
  $hello=Join-Path $ipFixturePrivateRoot ("launch-hello-"+$identity.pid+".json")
  $deadline=[DateTime]::UtcNow.AddSeconds(15)
  while(-not (Test-Path -LiteralPath $hello -PathType Leaf)){
    $record.process.Refresh()
    if($record.process.HasExited-or[DateTime]::UtcNow-ge$deadline){
      $snapshot=Get-IpInertLaunchSnapshot $record
      $observedHellos=@(Get-ChildItem -LiteralPath $ipFixturePrivateRoot -Filter 'launch-hello-*.json' -File | ForEach-Object {
        try{
          $doc=Get-Content -LiteralPath $_.FullName -Raw|ConvertFrom-Json
          @{file=$_.Name;actual_pid=$doc.pid;actual_parent_pid=$doc.parent_pid;
            actual_birth=$doc.started_at_utc_ticks;actual_executable=$doc.executable}
        }catch{@{file=$_.Name;unreadable=$true}}
      })
      $details=@{expected=$snapshot;observed_hellos=$observedHellos;worker_executable=$ipFixtureDirectPython}
      throw ("Inert worker did not reach its exact pre-register barrier: {0}" -f ($details|ConvertTo-Json -Depth 10 -Compress))
    }
    Start-Sleep -Milliseconds 30
  }
  $greeting=Get-Content -LiteralPath $hello -Raw|ConvertFrom-Json
  if([int]$greeting.pid-ne$identity.pid-or[int]$greeting.parent_pid-ne$PID-or[string]$greeting.nonce-cne$ipFixtureLaunchNonce-or
     [int64]$greeting.started_at_utc_ticks-ne$identity.born-or
     -not[string]::Equals([string]$greeting.executable,$ipFixtureDirectPython,[StringComparison]::OrdinalIgnoreCase)){
    $mismatch=@{expected_pid=$identity.pid;expected_parent=$PID;expected_birth=$identity.born;
      actual_pid=$greeting.pid;actual_parent=$greeting.parent_pid;actual_birth=$greeting.started_at_utc_ticks;
      expected_executable=$ipFixtureDirectPython;actual_executable=$greeting.executable}
    throw ("Worker hello differs from launched identity: {0}"-f($mismatch|ConvertTo-Json -Compress))
  }
  $before=Get-IpInertLaunchSnapshot $record
  if($before.has_exited){throw 'Worker left launch barrier before registration'}
  try{
    $null=Register-HostResourceProcess -Lease $ipFixtureLease -ProcessId $identity.pid
  }catch{
    $after=Get-IpInertLaunchSnapshot $record
    $_.Exception.Data['ip_fixture_launch_before']=($before | ConvertTo-Json -Depth 10 -Compress)
    $_.Exception.Data['ip_fixture_launch_after']=($after | ConvertTo-Json -Depth 10 -Compress)
    Write-Warning ("IP INERT REGISTRATION BEFORE {0} AFTER {1}"-f
      $_.Exception.Data['ip_fixture_launch_before'],$_.Exception.Data['ip_fixture_launch_after'])
    throw
  }
  $born=[int64]$ipFixtureLease.registered_work_processes[[string]$identity.pid]
  if($born-le0-or[math]::Abs($born-$identity.born)-ge10){throw 'Launch/CIM birth mismatch'}
  $ipFixtureRegisteredIdentities.Add($identity)
  # Match batch_process_owner's nonce + exact PID/creation ACK; this fixture
  # additionally gates the writer itself, not just the next owner action.
  $ack=Join-Path $ipFixturePrivateRoot ("launch-ack-"+$identity.pid+".json")
  $pending=$ack+'.tmp'
  $reply=@{pid=$identity.pid;started_at_utc_ticks=$identity.born;nonce=$ipFixtureLaunchNonce}
  [IO.File]::WriteAllText($pending,($reply | ConvertTo-Json -Compress))
  [IO.File]::Move($pending,$ack)
}
$ipFixtureNaturalCheckpoint={param($record)
  $key=[string]$record.root_process_id
  if(-not$record.completed-or$record.pressure_terminated-or[int]$record.exit_code-ne0-or
     -not$ipFixtureLease.registered_work_processes.ContainsKey($key)){throw 'Invalid natural callback for checkpoint'}
  if(Test-ManagedRootProcessIsLive -ProcessId $record.root_process_id -ExpectedStartedAtUtcTicks $record.root_process_started_at_utc_ticks){throw 'Callback fired with live registered worker'}
  if(-not (Get-Content -LiteralPath (Join-Path $ipFixturePrivateRoot 'samples.csv') -Tail 1).Equals('1,0.4,0,1.29,2,0,1,2')){throw 'Observed output missed final line'}
  $held=Invoke-HostResourceTransaction -StatePath $ipFixtureLease.state_path -Request @{operation='inherit';token=$ipFixtureLease.token}
  if($held.status-cne'acquired'-or$held.token-cne$ipFixtureLease.token){throw 'Callback must still belong to the outer active lease'}
  if($ipFixtureNaturalCallbacks.Count){throw "Duplicate callbacks"}
  $ipFixtureNaturalCallbacks.Add(@{pid=[int]$record.root_process_id;born=[int64]$record.root_process_started_at_utc_ticks;last_row='1,0.4,0,1.29,2,0,1,2'})
}
# This is the only substituted telemetry in pressure, not worker/exit/clock/lease.
if($ipFixtureArm-eq'pressure'){
  function Get-RepositoryAvailableMemoryBytes {
    foreach($child in $ipFixtureRegisteredIdentities){
      if((Test-Path -LiteralPath (Join-Path $ipFixturePrivateRoot ("ready-"+$child.pid)) -PathType Leaf)-and
          (Test-ManagedRootProcessIsLive -ProcessId $child.pid -ExpectedStartedAtUtcTicks $child.born)){return [int64]0}
    }
    return [int64](8GB)
  }
}
$ipFixturePendingSpecification=[pscustomobject]@{
  name='inert-ip-writer';file_path=$ipFixtureDirectPython;working_directory=$run
  argument_list=[string[]]@('-I',('"{0}"'-f$Worker));stdout=$stdout;stderr=(Join-Path $run 'worker.err')
  environment=@{IP_TEST_PRIVATE=$ipFixturePrivateRoot;IP_TEST_ARM=$ipFixtureArm;IP_TEST_NONCE=$ipFixtureLaunchNonce}
  scheduler_batch=[pscustomobject]@{index=1;count=1;particle_id_min=1;particle_id_max=1}
  on_started=$ipFixtureRegister
}
$wave=$null;$release=$null;$primary=$null
try{
  $wave=Invoke-SimionBatchPhase -DispatchPlanPath $plan -RunDir $run -TrackedScratch $ipFixturePrivateRoot -UsagePath $usagePath -PrepareRemaining {param($ignored) [pscustomobject]@{pending=@($ipFixturePendingSpecification)}} -OnProcessCompleted $ipFixtureNaturalCheckpoint
} catch {$primary=$_;throw} finally {
  # Only the actual outer token transition yields host release.
  # A still-active/unknown writer must never be treated as a successful release.
  try{
    if(@($ipFixtureStartedIdentities|Where-Object{Test-ManagedRootProcessIsLive -ProcessId $_.pid -ExpectedStartedAtUtcTicks $_.born}).Count-eq0){
      $release=Exit-HostResourceStage -Lease $ipFixtureLease -PassThru
    }
    if($null-eq$release-or$release.status-cne'released'-or$release.token-cne$ipFixtureLease.token){
      throw 'No exact outer lease release evidence; unresolved writer or rejected release'
    }
  }catch{
    if($null-eq$primary){throw}
    $primary.Exception.Data['ip_fixture_cleanup_error']=$_.Exception.Message
    Write-Warning -WarningAction Continue ("Inert cleanup also failed (primary retained): {0}" -f $_.Exception.Message)
  }
}
$usage=Get-Content $usagePath -Raw|ConvertFrom-Json
if($usage.peak_run_directory_measurement_scope-cne'run_directory_and_tracked_scratch'-or[int64]$usage.peak_run_directory_bytes-lt 2097152){throw 'Private two MiB counted incorrectly'}
if($ipFixtureArm-eq'natural'){
  if($wave.resource_budget_exceeded-or$ipFixtureNaturalCallbacks.Count-ne1-or$ipFixtureRegisteredIdentities.Count-ne1){throw 'Natural callback inventory differs'}
}else{
  if(-not$wave.resource_budget_exceeded-or$ipFixtureNaturalCallbacks.Count-ne0-or$ipFixtureRegisteredIdentities.Count-ne2-or
     $usage.scheduler_receipt.danger_termination_attempt_count-ne1){throw 'Pressure callback inventory differs'}
  if((Get-Content -LiteralPath (Join-Path $ipFixturePrivateRoot 'samples.csv') -Raw).Contains('1,0.4,0,1.29,2,0,1,2')){throw 'Killed worker produced a final row'}
}
@{callbacks=@($ipFixtureNaturalCallbacks);launches=@($ipFixtureRegisteredIdentities);usage=$usage;outer_release=$release}|ConvertTo-Json -Depth 20
```

Python, unchanged 3,118 bytes LF with final LF, SHA256 `c67c37ca32515386045877b7735ff81a9eebd43ff1576051bd8517ff6d6fcee9`.

```python
"""Only inert Python writes; no solver import or executable."""
from pathlib import Path
import json
import os
import time
import sys
import subprocess

root = Path(os.environ["IP_TEST_PRIVATE"])
arm = os.environ["IP_TEST_ARM"]
nonce = os.environ["IP_TEST_NONCE"]
pid = os.getpid()
if os.name == "nt":
    import ctypes
    from ctypes import wintypes

    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.GetCurrentProcess.restype = wintypes.HANDLE
    k.GetProcessTimes.argtypes = [wintypes.HANDLE, *([ctypes.POINTER(wintypes.FILETIME)] * 4)]
    times = [wintypes.FILETIME() for _ in range(4)]
    if not k.GetProcessTimes(k.GetCurrentProcess(), *(ctypes.byref(t) for t in times)):
        raise ctypes.WinError(ctypes.get_last_error())
    # FILETIME epoch is 1601; DateTime ticks count from year 1.
    born = (times[0].dwHighDateTime << 32) + times[0].dwLowDateTime + 504911232000000000
else:
    # Only for the portable fixture self-check; not a Windows receipt.
    born = int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19])
identity = dict(pid=pid, nonce=nonce, started_at_utc_ticks=born)
hello = root / f"launch-hello-{pid}.json"
pending = hello.with_suffix(".tmp")
hello_record = dict(identity, parent_pid=os.getppid(), executable=str(Path(sys.executable).resolve(strict=True)))
pending.write_text(json.dumps(hello_record), encoding="utf-8")
pending.replace(hello)
ack = root / f"launch-ack-{pid}.json"
deadline = time.monotonic() + 30
while not ack.is_file():
    if time.monotonic() >= deadline:
        sys.exit(93)  # A missed handshake is never a stopped writer qualification.
    time.sleep(0.02)
if json.loads(ack.read_text(encoding="utf-8")) != identity:
    sys.exit(94)
# Keep the private file alive through meter collection; use no memory pressure.
with (root / "padding.bin").open("wb") as stream:
    stream.write(bytes(2 * 1024 * 1024))
with (root / "samples.csv").open("w", encoding="ascii", newline="") as stream:
    stream.write("particle_id,t_us,x_mm,y_mm,z_mm,vx_mm_us,vy_mm_us,vz_mm_us\n")
    stream.write("1,0.2,0,1.25,2,0,1,2\n")
    stream.flush()
    (root / ("ready-" + str(os.getpid()))).touch()
    if arm == "pressure":
        # Exit 91 means the real scheduler did not stop us; this is never PASS.
        time.sleep(20)
        sys.exit(91)
    if arm != "natural":
        sys.exit(92)
    # This child appends only the last row after its parent exits. This checks
    # the existing generic launcher process-tree guard, not SIMION semantics.
with (root / "child-armed").open("w", encoding="ascii") as marker:
    marker.write(str(os.getpid()))
script = """
from pathlib import Path
import time,sys
root=Path(sys.argv[1])
time.sleep(2)
with (root/'samples.csv').open('a',encoding='ascii',newline='') as stream:
    stream.write('1,0.4,0,1.29,2,0,1,2\\n')
(root/'child-done').touch()
"""
subprocess.Popen([sys.executable, "-I", "-c", script, str(root)], close_fds=True)
# Keep child observable (with actual parent still resident during ≥1 poll)
# before letting parent exit first.
time.sleep(0.9)
print("INERT_PARENT_NATURAL_EXIT",flush=True)
```
