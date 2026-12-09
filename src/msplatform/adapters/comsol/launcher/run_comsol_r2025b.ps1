param(
    [Parameter(Mandatory = $true)][string]$HostContextJson,
    [Parameter(Mandatory = $true)][string]$WorkingDirectory,
    [string]$ComsolLauncherPath = '',
    [string]$MatlabRootPath = '',
    [Parameter(Mandatory = $true)]
    [string]$TaskScript,

    [Parameter(Mandatory = $true)]
    [string]$ReportPath,

    [ValidateRange(1, 3)]
    [int]$StartupAttempts = 2,

    [ValidateRange(1, 30)]
    [int]$StartupRetryDelaySeconds = 5,

    [ValidateRange(10, 3600)]
    [int]$StartupReportTimeoutSeconds = 120,

    [ValidateSet('stop', 'warn')]
    [string]$StartupReportTimeoutAction = 'warn',

    [ValidateRange(0, 64)]
    [int]$ProcessorCount = 0,

    [ValidateSet('auto', 'scalable', 'native')]
    [string]$Allocator = 'auto',

    [ValidateSet('auto', 'off', 'matrix', 'vector', 'on')]
    [string]$AssemblyScalabilityMode = 'auto',

    [hashtable]$ResourceBudgets = @{},

    [string]$RunId = '',
    [pscustomobject]$Limits = $null,
    [string]$RunDir = '',
    [string]$UsagePath = '',
    [string]$CompletionPath = '',
    [string]$TrackedScratch = '',
    [string]$MeterRunDir = '',
    [switch]$UseManagedJob
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
if ($PSVersionTable.PSEdition -ne 'Core' -or $PSVersionTable.PSVersion.Major -ne 7) {
    throw "This launcher requires PowerShell Core 7."
}
$hostContext = ConvertFrom-Json -InputObject $HostContextJson -AsHashtable
if ($hostContext -isnot [hashtable] -or
    @(Compare-Object @('workspace','python_executable','host_state_path','policy_path') @($hostContext.Keys)).Count) {
    throw 'HostContextJson must contain exactly the existing four execution host fields.'
}
foreach ($path in @($WorkingDirectory) + @(@($ComsolLauncherPath,$MatlabRootPath) | Where-Object { $_ })) {
    if (-not [IO.Path]::IsPathFullyQualified($path)) { throw 'COMSOL launch paths must be absolute.' }
}
$WorkingDirectory = [IO.Path]::GetFullPath($WorkingDirectory)
if (-not (Test-Path -LiteralPath $WorkingDirectory -PathType Container)) {
    throw 'COMSOL working directory is unavailable.'
}
$executionResources = Join-Path $PSScriptRoot '../../../execution/resources'
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
. (Join-Path $executionResources 'resource_process_support.ps1')
if($UseManagedJob){
    if($StartupAttempts-ne1-or-not$CompletionPath){throw 'Job execution requires one declared attempt and completion receipt.'}
    . (Join-Path $executionResources 'windows_job_support.ps1')
}
foreach ($stageName in $ResourceBudgets.Keys) {
    if ($stageName -notin @('prepare', 'solver', 'postprocess')) {
        throw "Unknown COMSOL resource stage: $stageName"
    }
}
$stageBudgets = @{}
foreach ($stageName in @('prepare', 'solver', 'postprocess')) {
    $stageBudgets[$stageName] = if ($ResourceBudgets.ContainsKey($stageName)) {
        $ResourceBudgets[$stageName]
    } else {
        Get-HostResourceBudget -Role COMSOL -Stage $stageName
    }
}
# Isolate managed LiveLink sessions; cleanup ownership still requires exact
# process ancestry and creation identities, not this session lock.
$solverBudget = @{}
foreach ($entry in $stageBudgets.solver.GetEnumerator()) { $solverBudget[$entry.Key] = $entry.Value }
$solverBudget.exclusive_resources = @(
    @($solverBudget.exclusive_resources) + 'comsol-server-session' | Select-Object -Unique
)
$stageBudgets.solver = $solverBudget
$completionFile = if ($CompletionPath) { [IO.Path]::GetFullPath($CompletionPath) } else { '' }
if ($completionFile -and (Test-Path -LiteralPath $completionFile)) {
    throw "COMSOL completion receipt already exists: $completionFile"
}
$launcherCompletions = [Collections.Generic.List[object]]::new()
$taskFailure = $null
$runtimeStorage = @{owned=$false;run_directory=$null;temporary_directory=$null;recovery_directory=$null}
$ownedDirectories = [ordered]@{}
$resourceLease = Enter-HostResourceStage -Role COMSOL -Stage prepare `
    -Budget $stageBudgets.prepare -RunId $RunId
try {
$bootstrapDir = Join-Path $PSScriptRoot '../matlab'
$failureClassifier = Join-Path $PSScriptRoot 'livelink_failure_classification.ps1'
. (Join-Path $PSScriptRoot 'resolve_comsol_64.ps1')
$launcher = if ($ComsolLauncherPath) { [IO.Path]::GetFullPath($ComsolLauncherPath) } else { Get-Comsol64Launcher }
$matlabRoot = if ($MatlabRootPath) { [IO.Path]::GetFullPath($MatlabRootPath) } else { Get-MatlabR2025bRoot }
Write-Output ('COMSOL_DEPLOYMENT=' + (@{comsol_launcher=$launcher;matlab_root=$matlabRoot;working_directory=$WorkingDirectory} | ConvertTo-Json -Compress))

if (-not (Test-Path -LiteralPath $launcher -PathType Leaf)) {
    throw "COMSOL MATLAB launcher not found: $launcher"
}
if (-not (Test-Path -LiteralPath $matlabRoot -PathType Container)) {
    throw "MATLAB R2025b root not found: $matlabRoot"
}
. $failureClassifier

if ($RunDir) {
    # Do not probe (create files in) vendor profile or Windows temp directories.
    . (Join-Path $PSScriptRoot 'livelink_environment.ps1')
    # Consume the caller's existing native execution representation, not a new alias.
    $storageRoot = [IO.Path]::GetFullPath($RunDir)
    $runtimeStorage.run_directory = $storageRoot
    $runtimeStorage.temporary_directory = Join-Path $storageRoot 'comsol_tmp'
    $runtimeStorage.recovery_directory = Join-Path $storageRoot 'comsol_recovery'
    $ownedDirectories = [ordered]@{
        '-tmpdir' = $runtimeStorage.temporary_directory
        '-recoverydir' = $runtimeStorage.recovery_directory
        '-prefsdir' = Join-Path $storageRoot 'comsol_prefs'
        '-configuration' = Join-Path $storageRoot 'comsol_configuration'
        '-data' = Join-Path $storageRoot 'comsol_workspace'
        matlab_preferences = Join-Path $storageRoot 'matlab_prefs'
    }
    foreach ($storagePath in @($storageRoot) + @($ownedDirectories.Values)) {
        $existing = Get-Item -LiteralPath $storagePath -Force -ErrorAction SilentlyContinue
        if ($existing -and ($existing.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
            throw "COMSOL storage cannot be a reparse point: $storagePath"
        }
        $null = [IO.Directory]::CreateDirectory($storagePath)
    }
    Assert-ComsolRuntimeWriteAccess -Paths @($ownedDirectories.Values)
    $runtimeStorage.owned = $true
}

function Get-ComsolServerProcessIds {
    return @(Get-Process -Name 'comsolmphserver' -ErrorAction SilentlyContinue |
        ForEach-Object { [int]$_.Id })
}

function Stop-ComsolAttemptServers {
    param([int]$RootProcessId, [hashtable]$Observation, [string]$Reason)
    try {
        $sample = Get-ManagedSolverProcessSample -RootProcessIds @($RootProcessId) `
            -RootProcessStartedAtUtcTicks @{([string]$RootProcessId)=$Observation.tracked_ticks[[string]$RootProcessId]} `
            -TrackedProcessIds @($Observation.tracked_ticks.Keys | ForEach-Object {[int]$_}) `
            -TrackedProcessStartedAtUtcTicks $Observation.tracked_ticks
        foreach ($identity in $sample.tracked_process_started_at_utc_ticks.GetEnumerator()) {
            if (-not $Observation.tracked_ticks.ContainsKey([string]$identity.Key)) {
                $Observation.tracked_ticks[[string]$identity.Key]=$identity.Value
            }
        }
    } catch {
        # Existing exact identities remain usable; absent ancestry is never ownership.
        Write-Warning "COMSOL_CLEANUP_OBSERVATION_UNAVAILABLE ERROR=$($_.Exception.Message)" -WarningAction Continue
    }
    $attemptIds = @(Get-ComsolServerProcessIds | Where-Object {$Observation.tracked_ticks.ContainsKey([string]$_)})
    foreach ($processId in $attemptIds) {
        if (Test-ManagedRootProcessIsLive -ProcessId $processId `
                -ExpectedStartedAtUtcTicks ([int64]$Observation.tracked_ticks[[string]$processId])) {
            Stop-ManagedSolverProcesses -ProcessIds @($processId) -ExpectedStartedAtUtcTicks $Observation.tracked_ticks
            if ($Reason -eq 'task completion') {
                Write-Verbose "Stopped completed attempt-local COMSOL server PID $processId."
            } else {
                Write-Warning "Stopped attempt-local COMSOL server PID $processId after $Reason."
            }
        }
    }
}

function Start-ComsolLauncherProcess {
    param([string]$FilePath, [string[]]$Arguments)
    if($UseManagedJob){
        return Start-RepositoryJobProcess -FilePath $FilePath -Arguments $Arguments `
            -WorkingDirectory $WorkingDirectory -Lease $resourceLease -RunDirectory $RunDir
    }
    $startInfo = [Diagnostics.ProcessStartInfo]::new()
    $startInfo.FileName = $FilePath
    $startInfo.WorkingDirectory = $WorkingDirectory
    $startInfo.UseShellExecute = $false
    $startInfo.CreateNoWindow = $true
    $startInfo.RedirectStandardOutput = $true
    $startInfo.RedirectStandardError = $true
    foreach ($argument in $Arguments) { [void]$startInfo.ArgumentList.Add($argument) }
    return [Diagnostics.Process]::Start($startInfo)
}

$task = (Resolve-Path -LiteralPath $TaskScript).Path
$report = [System.IO.Path]::GetFullPath($ReportPath)
$reportDir = Split-Path -Parent $report
if (-not (Test-Path -LiteralPath $reportDir)) {
    New-Item -ItemType Directory -Path $reportDir -Force | Out-Null
}

$oldMatlabPath = $env:MATLABPATH
$previousChildEnvironment = @{}
$bootstrapProjection = $null
$bootstrapProjectionHandle = $null
try {
    # MATLAB's which() follows the run junction before COMSOL's init calls cd().
    # Give the bootstrap one real short directory while keeping the frozen source
    # and all scientific inputs and outputs in the owning run package.
    if ($env:MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY -and
        [IO.Path]::GetFullPath($env:MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY) -eq $WorkingDirectory) {
        $executionRoot = $env:MASS_SPECTROMETRY_EXECUTION_ROOT
        if (-not $executionRoot -or -not [IO.Path]::IsPathFullyQualified($executionRoot) -or
            -not (Test-Path -LiteralPath $executionRoot -PathType Container)) {
            throw 'The managed COMSOL bootstrap requires its existing short execution root.'
        }
        $startup = Join-Path $bootstrapDir 'comsolstartup.m'
        $projectionDirectory = Join-Path $executionRoot ('comsol_boot_' + [guid]::NewGuid().ToString('N'))
        $null = New-Item -ItemType Directory -Path $projectionDirectory
        $bootstrapProjection = $projectionDirectory
        $projectedStartup = Join-Path $bootstrapProjection 'comsolstartup.m'
        [IO.File]::Copy($startup, $projectedStartup)
        $bootstrapProjectionHandle = [IO.File]::Open($projectedStartup, 'Open', 'Read', 'Read')
        $digest = (Get-FileHash -LiteralPath $startup -Algorithm SHA256).Hash
        if ((Get-FileHash -LiteralPath $projectedStartup -Algorithm SHA256).Hash -ne $digest) {
            throw 'The short COMSOL bootstrap differs from its selected source.'
        }
        $bootstrapDir = $bootstrapProjection
        Write-Output "COMSOL_BOOTSTRAP_PROJECTION=short_physical SHA256=$digest"
    }
    $env:MATLABPATH = if ($oldMatlabPath) { "$bootstrapDir;$oldMatlabPath" } else { $bootstrapDir }
    $env:COMSOL_MATLAB_TASK = $task
    $env:COMSOL_BOOTSTRAP_REPORT = $report
    if ($runtimeStorage.owned) {
        $childEnvironment = @{TEMP=$runtimeStorage.temporary_directory; TMP=$runtimeStorage.temporary_directory;
                              MATLAB_PREFDIR=$ownedDirectories.matlab_preferences}
        foreach ($name in $childEnvironment.Keys) {
            $previousChildEnvironment[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
            Set-Item -LiteralPath "Env:$name" -Value $childEnvironment[$name]
        }
    }

    for ($attempt = 1; $attempt -le $StartupAttempts; $attempt++) {
        if ($attempt -gt 1) {
            Update-HostResourceStage -Lease $resourceLease -Stage prepare `
                -Budget $stageBudgets.prepare -RetainedMemoryBytes 0 | Out-Null
        }
        Remove-Item -LiteralPath $report -Force -ErrorAction SilentlyContinue
        $launcherArguments = @()
        if ($ProcessorCount -gt 0) {
            $launcherArguments += @('-np', [string]$ProcessorCount)
        }
        if ($Allocator -ne 'auto') {
            $launcherArguments += @('-alloc', $Allocator)
        }
        if ($AssemblyScalabilityMode -ne 'auto') {
            $launcherArguments += @('-memoptassem', $AssemblyScalabilityMode)
        }
        foreach ($option in $ownedDirectories.Keys) {
            if ($option.StartsWith('-')) {
                $launcherArguments += @($option, $ownedDirectories[$option])
            }
        }
        $launcherArguments += @(
            '-login', 'auto', 'matlab',
            '-mlroot', $matlabRoot,
            '-nodesktop',
            '-mlnosplash',
            '-mlstartdir', $WorkingDirectory
        )
        Update-HostResourceStage -Lease $resourceLease -Stage solver `
            -Budget $stageBudgets.solver -RetainedMemoryBytes 0 | Out-Null
        $observedRunDir = if ($MeterRunDir) { $MeterRunDir } else { $RunDir }
        $attemptObservation = New-RepositoryProcessObservation -Limits $Limits -RunDir $observedRunDir -UsagePath $UsagePath -TrackedScratch $TrackedScratch
        $launcherProcess = Start-ComsolLauncherProcess -FilePath $launcher `
            -Arguments $launcherArguments
        $launcherCompletion = @{operation_id="launcher-attempt-$attempt";observation=@{exit_confirmed=$false;returncode=$null;
            process_id=[int]$launcherProcess.Id;process_started_at_utc_ticks=$null}}
        $launcherCompletions.Add($launcherCompletion)
        $launcherStartedUtc = $launcherProcess.StartTime.ToUniversalTime()
        $launcherCompletion.observation.process_started_at_utc_ticks = $launcherStartedUtc.Ticks
        $attemptObservation.tracked_ids = @([int]$launcherProcess.Id)
        $attemptObservation.tracked_ticks = @{([string]$launcherProcess.Id)=$launcherStartedUtc.Ticks}
        $attemptObservation.last_sample = $null
        $observeAttempt = {
            try {
                $sample = Get-ManagedSolverProcessSample -RootProcessIds @([int]$launcherProcess.Id) `
                    -RootProcessStartedAtUtcTicks @{([string]$launcherProcess.Id)=$launcherStartedUtc.Ticks} `
                    -TrackedProcessIds $attemptObservation.tracked_ids -TrackedProcessStartedAtUtcTicks $attemptObservation.tracked_ticks
                foreach ($identity in $sample.tracked_process_started_at_utc_ticks.GetEnumerator()) {
                    if (-not $attemptObservation.tracked_ticks.ContainsKey([string]$identity.Key)) {
                        $attemptObservation.tracked_ticks[[string]$identity.Key]=$identity.Value
                    }
                }
                $attemptObservation.tracked_ids = @($attemptObservation.tracked_ticks.Keys | ForEach-Object {[int]$_})
                $attemptObservation.last_sample = $sample
                $observed = Update-RepositoryProcessObservation -Observation $attemptObservation -Sample $sample
            } catch {
                if (-not $attemptObservation.observation_warning_sent) {
                    Write-Warning "RESOURCE_OBSERVATION_WARNING=unavailable ERROR=$($_.Exception.Message)" -WarningAction Continue
                    $attemptObservation.observation_warning_sent = $true
                }
                if (-not $attemptObservation.physical_danger) {
                    $attemptObservation.critical_since = $null
                    return
                }
                $observed = @{physical_danger=$true}
            }
            if ($observed.physical_danger) {
                if($UseManagedJob){
                    $launcherProcess.Kill($true)
                    $launcherProcess.WaitForExit()
                }else{
                    Stop-ManagedSolverProcesses -ProcessIds $attemptObservation.tracked_ids `
                        -ExpectedStartedAtUtcTicks $attemptObservation.tracked_ticks
                }
                throw 'COMSOL_PHYSICAL_MEMORY_DANGER: owned attempt stopped; Compute is not retried.'
            }
        }
        try {
        try {
            if(-not$UseManagedJob){
                Register-HostResourceProcess -Lease $resourceLease -ProcessId $launcherProcess.Id | Out-Null
            }
        } catch {
            # Do not leave an unregistered solver running if ownership publication fails.
            if (-not $launcherProcess.HasExited) {
                $launcherProcess.Kill($true)
                $launcherProcess.WaitForExit()
            }
            Stop-ComsolAttemptServers -RootProcessId $launcherProcess.Id -Observation $attemptObservation -Reason 'resource registration failure'
            throw
        }
        $standardOutputRead = $launcherProcess.StandardOutput.ReadToEndAsync()
        $standardErrorRead = $launcherProcess.StandardError.ReadToEndAsync()
        $reportDeadline = [DateTime]::UtcNow.AddSeconds($StartupReportTimeoutSeconds)
        $reportTimeoutWarned = $false
        while (-not $launcherProcess.HasExited -and
               -not (Test-Path -LiteralPath $report -PathType Leaf)) {
            & $observeAttempt
            if ([DateTime]::UtcNow -ge $reportDeadline) {
                if ($StartupReportTimeoutAction -eq 'stop') { break }
                if (-not $reportTimeoutWarned) {
                    Write-Warning ("COMSOL/MATLAB task report wait exceeded " +
                        "$StartupReportTimeoutSeconds seconds; continuing the same attempt.")
                    $reportTimeoutWarned = $true
                }
            }
            Start-Sleep -Milliseconds 500
            $launcherProcess.Refresh()
        }
        $startupTimedOut = -not $launcherProcess.HasExited -and
            -not (Test-Path -LiteralPath $report -PathType Leaf) -and
            $StartupReportTimeoutAction -eq 'stop'
        if ($startupTimedOut) {
            try { $launcherProcess.Kill($true) } catch {
                Stop-Process -Id $launcherProcess.Id -Force -ErrorAction SilentlyContinue
            }
            $launcherProcess.WaitForExit()
            $launcherExit = 124
            Write-Warning ("COMSOL/MATLAB did not create the task report within " +
                "$StartupReportTimeoutSeconds seconds (attempt $attempt/$StartupAttempts).")
        } else {
            while (-not $launcherProcess.HasExited) {
                & $observeAttempt
                [void]$launcherProcess.WaitForExit(500)
            }
            $launcherExit = $launcherProcess.ExitCode
        }
        $launcherStandardOutput = $standardOutputRead.GetAwaiter().GetResult()
        $launcherStandardError = $standardErrorRead.GetAwaiter().GetResult()
        Receive-HostResourceStage -Lease $resourceLease | Out-Null

        if (Test-Path -LiteralPath $report -PathType Leaf) {
            $reportText = Get-Content -LiteralPath $report -Raw -Encoding UTF8
            $reportText
            if ($launcherExit -eq 0 -and $reportText -match '(?m)^STATUS=PASS$') {
                Stop-ComsolAttemptServers -RootProcessId $launcherProcess.Id -Observation $attemptObservation -Reason 'task completion'
                Update-HostResourceStage -Lease $resourceLease -Stage postprocess `
                    -Budget $stageBudgets.postprocess -RetainedMemoryBytes 0 | Out-Null
                return
            }
            Stop-ComsolAttemptServers -RootProcessId $launcherProcess.Id -Observation $attemptObservation -Reason 'task failure'
            Update-HostResourceStage -Lease $resourceLease -Stage postprocess `
                -Budget $stageBudgets.postprocess -RetainedMemoryBytes 0 | Out-Null
            if ($attempt -lt $StartupAttempts -and
                (Test-ComsolRetryableStartupReport -ReportText $reportText)) {
                $archivedReport = $report + '.startup_retry.' + $attempt + '.' +
                    (Get-Date -Format 'yyyyMMdd_HHmmss')
                Move-Item -LiteralPath $report -Destination $archivedReport
                Write-Warning ("COMSOL server was disconnected during the first model open; " +
                    "archived the report at $archivedReport and retrying a clean startup in " +
                    "$StartupRetryDelaySeconds s (attempt $($attempt + 1)/$StartupAttempts).")
                Start-Sleep -Seconds $StartupRetryDelaySeconds
                continue
            }
            throw "R2025b LiveLink task failed (launcher exit $launcherExit)."
        }

        $launcherLogStem = $report + '.launcher.attempt' + $attempt
        [IO.File]::WriteAllText($launcherLogStem + '.stdout.log', $launcherStandardOutput)
        [IO.File]::WriteAllText($launcherLogStem + '.stderr.log', $launcherStandardError)
        $noReportReason = if ($startupTimedOut) { 'startup report timeout' } `
            else { 'startup without a task report' }
        Stop-ComsolAttemptServers -RootProcessId $launcherProcess.Id -Observation $attemptObservation -Reason $noReportReason
        Update-HostResourceStage -Lease $resourceLease -Stage postprocess `
            -Budget $stageBudgets.postprocess -RetainedMemoryBytes 0 | Out-Null
        if ($StartupReportTimeoutAction -eq 'warn') { break }
        if ($attempt -lt $StartupAttempts) {
            Write-Warning ("COMSOL/MATLAB exited before the task report was created; " +
                "retrying clean startup in $StartupRetryDelaySeconds s " +
                "(attempt $($attempt + 1)/$StartupAttempts).")
            Start-Sleep -Seconds $StartupRetryDelaySeconds
        }
        } finally {
            # A launcher exit is separate from the scheduler's proof that all
            # registered descendants have released their reservation.
            try {
                if ($launcherProcess.HasExited) {
                    $nativeExit = $launcherProcess.ExitCode
                    $launcherCompletion.observation.exit_confirmed = $true
                    $launcherCompletion.observation.returncode = $nativeExit
                }
            } catch {
                Write-Warning "COMSOL_LAUNCHER_EXIT_UNCONFIRMED=$($_.Exception.Message)" -WarningAction Continue
            }
            if ($null -ne $attemptObservation.last_sample -and $null -ne $attemptObservation.usage) {
                try {
                    $null = Update-RepositoryProcessObservation -Observation $attemptObservation -Sample $attemptObservation.last_sample -Final
                    if ($attemptObservation.usage.status -ne 'physical_danger') {
                        $attemptObservation.usage.status = if ($launcherProcess.ExitCode -eq 0) { 'running' } else { 'process_failed' }
                    }
                    Write-ResourceUsage -Usage $attemptObservation.usage -Path $UsagePath
                    Complete-ResourceUsage -RunDir $observedRunDir -UsagePath $UsagePath | Out-Null
                } catch {
                    Write-Warning "RESOURCE_OBSERVATION_WARNING=finalization_failed ERROR=$($_.Exception.Message)" -WarningAction Continue
                }
            }
            # A JVM fatal log belongs to this launcher only after it exits and
            # when the exact PID file was created during this process lifetime.
            # Keep its raw bytes in the scientific owner's normal log inventory.
            try {
                $crashPath = Join-Path $WorkingDirectory "hs_err_pid$($launcherProcess.Id).log"
                if ($launcherProcess.HasExited -and (Test-Path -LiteralPath $crashPath -PathType Leaf)) {
                    $crashFile = Get-Item -LiteralPath $crashPath
                    if ($crashFile.CreationTimeUtc -ge $launcherStartedUtc) {
                        [IO.File]::Move($crashPath, (Join-Path $reportDir $crashFile.Name))
                    }
                }
            } catch {
                # Retain an untransported log and the original task exception.
                Write-Warning "COMSOL_JVM_CRASH_LOG_NOT_MOVED PID=$($launcherProcess.Id) ERROR=$($_.Exception.Message)" `
                    -WarningAction Continue
            }
        }
    }
}
finally {
    $env:MATLABPATH = $oldMatlabPath
    foreach ($name in $previousChildEnvironment.Keys) {
        if ($null -eq $previousChildEnvironment[$name]) {
            Remove-Item -LiteralPath "Env:$name" -ErrorAction SilentlyContinue
        } else {
            Set-Item -LiteralPath "Env:$name" -Value $previousChildEnvironment[$name]
        }
    }
    Remove-Item Env:COMSOL_MATLAB_TASK -ErrorAction SilentlyContinue
    Remove-Item Env:COMSOL_BOOTSTRAP_REPORT -ErrorAction SilentlyContinue
    if ($bootstrapProjectionHandle) { $bootstrapProjectionHandle.Dispose() }
    if ($bootstrapProjection) {
        $unconfirmed = @($launcherCompletions | Where-Object { -not $_.observation.exit_confirmed })
        if ($unconfirmed.Count) {
            Write-Warning "COMSOL_BOOTSTRAP_PROJECTION_RETAINED=$bootstrapProjection REASON=process_exit_unconfirmed"
        } else {
            try {
                [IO.File]::Delete((Join-Path $bootstrapProjection 'comsolstartup.m'))
                if ([IO.Directory]::Exists($bootstrapProjection)) { [IO.Directory]::Delete($bootstrapProjection) }
            } catch { Write-Warning "COMSOL_BOOTSTRAP_PROJECTION_RETAINED=$bootstrapProjection ERROR=$($_.Exception.Message)" }
        }
    }
}

throw "LiveLink task did not create its report after $StartupAttempts clean startup attempts: $report"
} catch {
    $taskFailure = $_
    throw
} finally {
    $hostRelease = @{inherited=[bool]$resourceLease.inherited;token=[string]$resourceLease.token;result=$null;error=$null}
    $closeoutFailure = $null
    try {
        $hostRelease.result = Exit-HostResourceStage -Lease $resourceLease -PassThru
        if ($completionFile -and -not $hostRelease.inherited -and
            ($null -eq $hostRelease.result -or $hostRelease.result.status -ne 'released' -or
             $hostRelease.result.token -ne $hostRelease.token)) {
            throw 'COMSOL_HOST_RELEASE_UNCONFIRMED'
        }
    } catch {
        $hostRelease.error = $_.Exception.Message
        $closeoutFailure = $_
    }
    $jobProof=$null
    if($UseManagedJob){
        try{
            Write-RepositoryJobCompletion -HostRelease $hostRelease
            $jobProof=(Get-Content -LiteralPath (Join-Path $script:RepositoryJobState.directory 'stopped.json') -Raw|ConvertFrom-Json -AsHashtable).job
        }
        catch{if($null-eq$closeoutFailure){$closeoutFailure=$_}}
    }
    if ($completionFile) {
        $temporaryCompletion = $completionFile + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
        try {
            $null = [IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($completionFile))
            $receipt = @{schema_version=1;role='comsol_launcher_completion';run_id=$RunId;operations=@($launcherCompletions.ToArray());host_release=$hostRelease;runtime_storage=$runtimeStorage}
            if($null-ne$jobProof){$receipt.job=$jobProof}
            [IO.File]::WriteAllText($temporaryCompletion, ($receipt | ConvertTo-Json -Depth 30), [Text.UTF8Encoding]::new($false))
            [IO.File]::Move($temporaryCompletion, $completionFile)
        } catch {
            if ($null -eq $closeoutFailure) { $closeoutFailure = $_ }
        } finally {
            if ([IO.File]::Exists($temporaryCompletion)) {
                try { [IO.File]::Delete($temporaryCompletion) } catch {
                    Write-Warning "COMSOL_RECEIPT_TEMP_RETAINED=$temporaryCompletion ERROR=$($_.Exception.Message)" -WarningAction Continue
                }
            }
        }
    }
    if ($null -ne $closeoutFailure) {
        if ($null -ne $taskFailure) {
            $taskFailure.Exception.Data['comsol_closeout_error'] = $closeoutFailure.Exception.Message
            Write-Warning "COMSOL_CLOSEOUT_ERROR=$($closeoutFailure.Exception.Message)" -WarningAction Continue
        } else { throw $closeoutFailure }
    }
}
