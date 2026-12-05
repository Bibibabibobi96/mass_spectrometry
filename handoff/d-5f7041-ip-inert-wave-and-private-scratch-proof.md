# Read-only inputs; bounded Windows inert IP scheduler proof

Run in two distinct fresh temporary workspaces, own SQLite only, no inherited token, no solver. The Python child writes synthetic rows only. The pressure arm modifies only the local test's memory telemetry; the real scheduler acts only on its own spawned Python. No repository changes or product gates. PowerShell file includes final LF, 6494B SHA e6fbaabb519897ef9fbe54bbf133a73c69e7a18aa4ba207b5f01d89ac40ee103; Python includes final LF, 1615B SHA 1a3cba2de1c1b28bdaad889d5859f6b8d7ffe328414667c48d62de61fc39f2c7. The plan builder has been exercised; Windows lifecycle is not yet verified.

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
if(-not $IsWindows){throw 'Windows-only proof; no Linux workaround for the host scheduler.'}
$ctx=@{workspace=$Root;python_executable=$Python;host_state_path=(Join-Path $Root 'test-state.sqlite3');policy_path=$Policy}
. (Join-Path $ExecutionResources 'host_execution_lease.ps1') -HostContext $ctx
. (Join-Path $ExecutionResources 'simion_dispatch_support.ps1')
$run=Join-Path $Root 'run'
$private=Join-Path $Root 'private'
$null=New-Item -ItemType Directory -Path $run,$private
$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=$ctx.host_state_path
# Refuse inherited grant; isolated process only and private SQLite, never use a real active host grant.
if($env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN){throw 'Unexpected inherited host token'}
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
$launches=[Collections.Generic.List[object]]::new()
$callbacks=[Collections.Generic.List[object]]::new()
$stdout=Join-Path $run 'worker.out'
$usagePath=Join-Path $run 'usage.json'
$lease=Enter-HostExecutionLease -Role SIMION -Stage mrtof_flight -RunId 'ip-sample-inert-stop' -StatePath $ctx.host_state_path
if($lease.inherited){throw 'Fixture requires an actual independently acquired lease'}
# Register via the real host adapter; don't infer registration from a PID alone.
$register={param($record)
  $null=Register-HostResourceProcess -Lease $lease -ProcessId $record.root_process_id
  $born=[int64]$lease.registered_work_processes[[string]$record.root_process_id]
  if($born-le0-or[math]::Abs($born-[int64]$record.root_process_started_at_utc_ticks)-ge10){throw 'Launch/CIM birth mismatch'}
  $launches.Add(@{pid=[int]$record.root_process_id;born=[int64]$record.root_process_started_at_utc_ticks})
}
$check={param($record)
  $key=[string]$record.root_process_id
  if(-not$record.completed-or$record.pressure_terminated-or[int]$record.exit_code-ne0-or
     -not$lease.registered_work_processes.ContainsKey($key)){throw 'Invalid natural callback for checkpoint'}
  if(Test-ManagedRootProcessIsLive -ProcessId $record.root_process_id -ExpectedStartedAtUtcTicks $record.root_process_started_at_utc_ticks){throw 'Callback fired with live registered worker'}
  if(-not (Get-Content -LiteralPath (Join-Path $private 'samples.csv') -Tail 1).Equals('1,0.4,0,1.29,2,0,1,2')){throw 'Observed output missed final line'}
  $held=Invoke-HostResourceTransaction -StatePath $lease.state_path -Request @{operation='inherit';token=$lease.token}
  if($held.status-cne'acquired'-or$held.token-cne$lease.token){throw 'Callback must still belong to the outer active lease'}
  if($callbacks.Count){throw "Duplicate callbacks"}
  $callbacks.Add(@{pid=[int]$record.root_process_id;born=[int64]$record.root_process_started_at_utc_ticks;last_row='1,0.4,0,1.29,2,0,1,2'})
}
# This is the only substituted telemetry in pressure, not worker/exit/clock/lease.
if($Arm-eq'pressure'){
  function Get-RepositoryAvailableMemoryBytes {
    foreach($child in $launches){
      if((Test-Path -LiteralPath (Join-Path $private ("ready-"+$child.pid)) -PathType Leaf)-and
          (Test-ManagedRootProcessIsLive -ProcessId $child.pid -ExpectedStartedAtUtcTicks $child.born)){return [int64]0}
    }
    return [int64](8GB)
  }
}
$spec=[pscustomobject]@{
  name='inert-ip-writer';file_path=$Python;working_directory=$run
  argument_list=[string[]]@('-I',('"{0}"'-f$Worker));stdout=$stdout;stderr=(Join-Path $run 'worker.err')
  environment=@{IP_TEST_PRIVATE=$private;IP_TEST_ARM=$Arm}
  scheduler_batch=[pscustomobject]@{index=1;count=1;particle_id_min=1;particle_id_max=1}
  on_started=$register
}
$wave=$null;$release=$null;$primary=$null
try{
  $wave=Invoke-SimionBatchPhase -DispatchPlanPath $plan -RunDir $run -TrackedScratch $private -UsagePath $usagePath -PrepareRemaining {param($ignored) [pscustomobject]@{pending=@($spec)}} -OnProcessCompleted $check
} catch {$primary=$_;throw} finally {
  # Only the actual outer token transition yields host release.
  # A still-active/unknown writer must never be treated as a successful release.
  if(@($launches|Where-Object{Test-ManagedRootProcessIsLive -ProcessId $_.pid -ExpectedStartedAtUtcTicks $_.born}).Count-eq0){
    $release=Exit-HostResourceStage -Lease $lease -PassThru
  }
  if($null-ne$release){
    if($release.status-cne'released'-or$release.token-cne$lease.token){throw 'Actual outer lease not released'}
  }elseif($null-eq$primary){throw 'Owner has no actual release evidence'}
}
$usage=Get-Content $usagePath -Raw|ConvertFrom-Json
if($usage.peak_run_directory_measurement_scope-cne'run_directory_and_tracked_scratch'-or[int64]$usage.peak_run_directory_bytes-lt 2097152){throw 'Private two MiB counted incorrectly'}
if($Arm-eq'natural'){
  if($wave.resource_budget_exceeded-or$callbacks.Count-ne1-or$launches.Count-ne1){throw 'Natural callback inventory differs'}
}else{
  if(-not$wave.resource_budget_exceeded-or$callbacks.Count-ne0-or$launches.Count-ne2-or
     $usage.scheduler_receipt.danger_termination_attempt_count-ne1){throw 'Pressure callback inventory differs'}
  if((Get-Content -LiteralPath (Join-Path $private 'samples.csv') -Raw).Contains('1,0.4,0,1.29,2,0,1,2')){throw 'Killed worker produced a final row'}
}
@{callbacks=@($callbacks);launches=@($launches);usage=$usage;outer_release=$release}|ConvertTo-Json -Depth 20

```

```python
"""Only inert Python writes; no solver import or executable."""
from pathlib import Path
import os
import time
import sys
import subprocess

root = Path(os.environ["IP_TEST_PRIVATE"])
arm = os.environ["IP_TEST_ARM"]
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
