import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[2] / "src/msplatform/execution/resources"
PWSH = shutil.which("pwsh")

_FIXTURE = r"""
param($Support,$Workspace)
. $Support
$run=New-Item -ItemType Directory -Path (Join-Path $Workspace run)
$scratch=New-Item -ItemType Directory -Path (Join-Path $Workspace run-native)
$outside=New-Item -ItemType Directory -Path (Join-Path $Workspace other)
$runPath=$run.FullName
$scratchPath=$scratch.FullName
$runFile=Join-Path $runPath payload
$scratchFile=Join-Path $scratchPath transient
$usagePath=Join-Path $Workspace usage.json
$script:clock=[datetimeoffset]'2026-12-04T01:00:00Z'
function Get-RepositoryUtcNow {return $script:clock}
function Get-RepositoryAvailableMemoryBytes {return [int64]10000}
function Get-SystemCpuPercent {return [double]0}
function Write-RepositorySchedulerEvent {}
function Assert-HostResourceHeavyStage {}
function Set-Bytes($path,$count){[IO.File]::WriteAllBytes($path,[byte[]]::new($count))}
function Assert-Bytes($actual,$expected){
  if([int64]$actual-ne$expected){throw "Expected $expected bytes, got $actual"}
}
function Reject-Meter($runInput,$scratchInput,$expected){
  try{
    $null=New-RepositoryScratchMeter -RunDir $runInput -TrackedScratch $scratchInput
    throw 'accepted bad metering roots'
  }catch{if($_.Exception.Message-notlike"*$expected*"){throw}}
}
Set-Bytes (Join-Path $outside.FullName large) 800
$linkKind=if($IsWindows){'Junction'}else{'SymbolicLink'}
$null=New-Item -ItemType $linkKind -Path (Join-Path $scratchPath no-walk) -Target $outside.FullName
$null=New-Item -ItemType $linkKind -Path (Join-Path $runPath no-double-count) -Target $scratchPath
$alias=New-Item -ItemType $linkKind -Path (Join-Path $Workspace alias) -Target $outside.FullName
Reject-Meter $runPath $runPath 'must not overlap'
Reject-Meter $runPath (Join-Path $runPath child) 'must not overlap'
Reject-Meter $runPath 'relative' 'canonical absolute'
Reject-Meter $runPath ($scratchPath+[IO.Path]::DirectorySeparatorChar) 'canonical absolute'
Reject-Meter $runPath $alias.FullName 'not links'
$null=New-Item -ItemType Directory -Path (Join-Path $outside.FullName child)
Reject-Meter $runPath (Join-Path $alias.FullName child) 'not links'
if($IsWindows){
  $otherVolume=if($runPath.StartsWith('Z:')){'Y:\scratch'}else{'Z:\scratch'}
  Reject-Meter $runPath $otherVolume 'same volume'
}else{
  $null=New-Item -ItemType SymbolicLink -Path (Join-Path $scratchPath no-file-link) -Target (Join-Path $outside.FullName large)
}

$script:HostResourcePolicyPath=Join-Path $Workspace policy.json
@{memory_critical_seconds=2;memory_critical_reserve_bytes=1}|ConvertTo-Json|
  Set-Content -LiteralPath $script:HostResourcePolicyPath
$limits=[pscustomobject]@{
  wall_clock_seconds=600;process_tree_working_set_bytes=1000
  minimum_system_available_memory_bytes=1;transient_run_directory_bytes=1000
}
$obs=New-RepositoryProcessObservation -Limits $limits -RunDir $runPath -UsagePath $usagePath -TrackedScratch $scratchPath
$proc=[pscustomobject]@{working_set_bytes=1;ancestry_complete=$true}
Set-Bytes $runFile 100
Set-Bytes $scratchFile 1
$null=Update-RepositoryProcessObservation -Observation $obs -Sample $proc
Assert-Bytes $obs.usage.peak_run_directory_bytes 101
$script:clock=$script:clock.AddMilliseconds(500)
Set-Bytes $scratchFile 999  # Too early to rescan.
$null=Update-RepositoryProcessObservation -Observation $obs -Sample $proc
Assert-Bytes $obs.usage.peak_run_directory_bytes 101
$script:clock=$script:clock.AddMilliseconds(29500)
Set-Bytes $runFile 1
Set-Bytes $scratchFile 120
$null=Update-RepositoryProcessObservation -Observation $obs -Sample $proc
Assert-Bytes $obs.usage.peak_run_directory_bytes 121  # Not 100+120.
$script:clock=$script:clock.AddMilliseconds(500)
Set-Bytes $scratchFile 130
$null=Update-RepositoryProcessObservation -Observation $obs -Sample $proc -Final
Assert-Bytes $obs.usage.peak_run_directory_bytes 131
$null=Complete-ResourceUsage -RunDir $runPath -UsagePath $usagePath
$usage=Get-Content -LiteralPath $usagePath -Raw|ConvertFrom-Json
Assert-Bytes $usage.final_retained_bytes 1
Assert-Bytes $usage.peak_run_directory_bytes 131
if($usage.peak_run_directory_measurement_scope-ne'run_directory_and_tracked_scratch'){throw 'missing disk scope'}

$planPath=Join-Path $Workspace plan.json
@{role='simion_repository_dispatch_plan';particle_count=1;estimation=@{kind='fixture'};limits=@{
 maximum_concurrency=1;launch_stagger_seconds=1;memory_critical_seconds=1;
 memory_recovery_stable_seconds=1;maximum_memory_recovery_attempts=1;
 maximum_memory_danger_termination_attempts=1;memory_critical_reserve_bytes=1;
 memory_admission_reserve_bytes=2;minimum_process_cpu_percent=1;cpu_admission_percent=95
}}|ConvertTo-Json -Depth 10|Set-Content -LiteralPath $planPath
$complete=[pscustomobject]@{name='first';completed=$true;exit_code=0;
 peak_working_set_bytes=1;peak_managed_memory_bytes=1;specification=[pscustomobject]@{scheduler_batch=[pscustomobject]@{count=1}}}
$callback={param($record) Remove-Item -LiteralPath $scratchFile}
# A completed first observation can bypass the polling loop entirely.
Set-Bytes $runFile 4
Set-Bytes $scratchFile 500
$wave=Invoke-ResourceBudgetedProcesses -DispatchPlanPath $planPath -RunDir $runPath -UsagePath $usagePath -ExistingProcessRecords @($complete) -TrackedScratch $scratchPath -OnProcessCompleted $callback
if($wave.processes.Count-ne1){throw 'missing first completion'}
$usage=Get-Content -LiteralPath $usagePath -Raw|ConvertFrom-Json
Assert-Bytes $usage.peak_run_directory_bytes 504
if(Test-Path -LiteralPath $scratchFile){throw 'callback did not remove scratch file'}

# A live scheduled wave samples at t=0, t=30, before the first checkpoint,
# and at wave end. Vary run and scratch independently to expose added maxima.
$script:clock=[datetimeoffset]'2026-12-04T03:00:00Z'
$script:waveStart=$script:clock
$script:polls=0
function Get-RepositoryProcessSnapshot {return @()}
function Get-ManagedSolverProcessSample {
  param($RootProcessIds,$TrackedProcessIds,$ProcessSnapshot)
  $script:polls++
  return [pscustomobject]@{tracked_process_ids=@(1);working_set_bytes=1;managed_memory_bytes=1}
}
function Test-RepositoryManagedProcessIsActive {return $script:polls-lt63}
function Start-Sleep {
  param($Milliseconds)
  $script:clock=$script:clock.AddMilliseconds($Milliseconds)
  switch(($script:clock-$script:waveStart).TotalSeconds){
    0.5 {Set-Bytes $scratchFile 600}
    1 {Set-Bytes $scratchFile 1}
    30 {Set-Bytes $runFile 1;Set-Bytes $scratchFile 150}
    31 {Set-Bytes $scratchFile 140}
  }
}
$handle=[pscustomobject]@{ExitCode=0}
$handle|Add-Member -MemberType ScriptMethod -Name WaitForExit -Value {}
$handle|Add-Member -MemberType ScriptMethod -Name Dispose -Value {}
$live=[pscustomobject]@{name='live';completed=$false;exit_code=$null;active=$true;
 process=$handle;root_process_id=1;tracked_process_ids=@(1);pressure_terminated=$false;
 started_at=$script:clock;peak_working_set_bytes=1;peak_managed_memory_bytes=1;specification=[pscustomobject]@{scheduler_batch=[pscustomobject]@{count=1}}}
Set-Bytes $runFile 100
Set-Bytes $scratchFile 1
$wave=Invoke-ResourceBudgetedProcesses -DispatchPlanPath $planPath -RunDir $runPath -UsagePath $usagePath -ExistingProcessRecords @($live) -TrackedScratch $scratchPath -OnProcessCompleted $callback
$usage=Get-Content -LiteralPath $usagePath -Raw|ConvertFrom-Json
Assert-Bytes $usage.peak_run_directory_bytes 151
if($script:polls-ne63-or$wave.processes.Count-ne1){throw 'missing managed lifecycle'}

# Preparation failure retains the same meter through the drain before cleanup.
function Start-InitialObservationProcess {param($DispatchPlanPath,$ProcessSpecification,$ScratchMeter)
 return [pscustomobject]@{resource_budget_exceeded=$false;completed_naturally=$true;exit_code=0;process_record=$complete}
}
Set-Bytes $scratchFile 41
try{
 $null=Invoke-SimionBatchPhase -DispatchPlanPath $planPath -RunDir $runPath -UsagePath $usagePath -TrackedScratch $scratchPath -FirstSpecification @{} -Replan {} -PrepareRemaining {Set-Bytes $scratchFile 82;throw 'preparation failed'} -OnProcessCompleted $callback
 throw 'preparation failure was swallowed'
}catch{
 if($_.Exception.Message-ne'preparation failed'-or-not$_.Exception.Data['simion_wave_writer_completion_confirmed']){throw}
}
$usage=Get-Content -LiteralPath $usagePath -Raw|ConvertFrom-Json
Assert-Bytes $usage.peak_run_directory_bytes 83

# Nothing new is recursively tracked for callers who do not opt in.
Set-Bytes $scratchFile 1000
$null=Invoke-ResourceBudgetedProcesses -DispatchPlanPath $planPath -RunDir $runPath -UsagePath $usagePath -ExistingProcessRecords @($complete)
$usage=Get-Content -LiteralPath $usagePath -Raw|ConvertFrom-Json
if($usage.PSObject.Properties['peak_run_directory_measurement_scope']){throw 'plain wave opted in implicitly'}
Assert-Bytes $usage.peak_run_directory_bytes 1
"""


class TrackedScratchMeteringTests(unittest.TestCase):
    @unittest.skipUnless(PWSH, "PowerShell unavailable (fixture needs no vendor software)")
    def test_real_files_cadence_peak_checkpoints_drain_and_retained(self):
        with tempfile.TemporaryDirectory() as scratch:
            path = Path(scratch) / "fixture.ps1"
            path.write_text(_FIXTURE, encoding="utf-8")
            proc = subprocess.run(
                [PWSH, "-NoProfile", "-File", str(path), str(ROOT / "simion_dispatch_support.ps1"), scratch],
                cwd=scratch, capture_output=True, text=True, timeout=45,
            )
            self.assertEqual(proc.returncode, 0, proc.stdout + proc.stderr)

    def test_disk_sampling_is_opt_in_and_only_dispatch_cadence_and_boundaries(self):
        process = (ROOT / "resource_process_support.ps1").read_text()
        dispatch = (ROOT / "simion_dispatch_support.ps1").read_text()
        path_validation = process.split("function New-RepositoryScratchMeter", 1)[1].split(
            "function Get-RepositoryMeterTreeBytes", 1
        )[0]
        self.assertIn("[IO.Path]::IsPathFullyQualified", path_validation)
        self.assertIn("Get-RepositoryMeterVolume", path_validation)
        self.assertIn("must not overlap", path_validation)
        traversal = process.split("function Get-RepositoryMeterTreeBytes", 1)[1].split(
            "function Measure-RepositoryScratchMeter", 1
        )[0]
        self.assertIn("Assert-RepositoryMeterDirectory -Path $Path", traversal)
        self.assertIn("[IO.FileAttributes]::ReparsePoint", traversal)
        self.assertNotIn("-Recurse", traversal)
        peak = process.split("function Measure-RepositoryScratchMeter", 1)[1].split(
            "function Get-RepositoryUtcNow", 1
        )[0]
        self.assertIn(".TotalSeconds-lt$IntervalSeconds", peak)
        self.assertIn("[int64]$Meter.peak_bytes,[int64]$total", peak)
        self.assertIn("-IntervalSeconds $Observation.directory_interval_seconds -Force:$Final", process)
        self.assertEqual(dispatch.count("-IntervalSeconds $directoryInterval"), 2)
        scheduled = dispatch.split("function Invoke-ResourceBudgetedProcesses", 1)[1]
        for checkpoint in scheduled.split("try{$null = & $OnProcessCompleted $record}")[:-1]:
            self.assertIn("Measure-RepositoryScratchMeter", checkpoint)
            self.assertIn("-Force", checkpoint[-350:])
        self.assertIn("$drainArgs.ScratchMeter=$ScratchMeter", scheduled)
        self.assertIn("Get-RunDirectoryBytes -RunDir $RunDir", scheduled)
        retained = process.split("function Complete-ResourceUsage", 1)[1]
        self.assertIn("Get-RepositoryMeterTreeBytes -Path $RunDir", retained)
        self.assertNotIn("scratch_dir", retained)
