Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$processResource=Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'src/msplatform/execution/resources/resource_process_support.ps1'
if(-not(Test-Path -LiteralPath $processResource -PathType Leaf)){throw 'Execution process resource is unavailable.'}
. $processResource

function Get-GateResourceDeclaration {
    <# Catalog/item/plan metadata selects an existing public admission profile. #>
    param([Parameter(Mandatory)][string]$Name, $Metadata=$null)
    $values=@{role='GATE';stage=$Name}
    foreach($field in @(@('role','ResourceRole','resource_role'),@('stage','ResourceStage','resource_stage'))){
        foreach($key in @($field[1],$field[2])){
            if($null-ne$Metadata-and(($Metadata-is[Collections.IDictionary]-and$Metadata.Contains($key))-or
                $null-ne$Metadata.PSObject.Properties[$key])){
                if([string]::IsNullOrWhiteSpace([string]$Metadata.$key)){throw 'Explicit gate resource role/stage cannot be empty.'}
                $values[$field[0]]=[string]$Metadata.$key
                break
            }
        }
    }
    if($values.role-notin@('GATE','SIMION')){
        throw 'Invalid gate resource role/stage.'
    }
    if($values.role-ne'GATE'){
        $policy=Get-Content -LiteralPath (Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) 'src/msplatform/execution/resources/host_resource_policy.json') -Raw|ConvertFrom-Json
        if($null-eq$policy.stages.PSObject.Properties[($values.role+'/'+$values.stage)]){
            throw 'Gate native resource stage must be explicitly registered.'
        }
    }
    return $values
}

function Read-GateTestOutcomeEvidence {
    <# Preserve actual unittest outcomes before successful stage logs are removed.
       Invocation receipts distinguish empty suites from missing/truncated evidence. #>
    param([Parameter(Mandatory,ParameterSetName='File')][string]$LogPath,
        [Parameter(Mandatory,ParameterSetName='Lines')][AllowEmptyCollection()][string[]]$Lines,
        [Parameter(Mandatory)][string]$Stage, [switch]$RequireInvocation)
    $rows = [Collections.Generic.List[object]]::new()
    $receipts = [Collections.Generic.List[object]]::new()
    $inputLines = if ($PSCmdlet.ParameterSetName -eq 'File') {
        [IO.File]::ReadLines($LogPath, [Text.Encoding]::UTF8)
    } else { $Lines }
    foreach ($line in $inputLines) {
        $prefix = if ($line.StartsWith('TEST_OUTCOME_JSON=')) { 'TEST_OUTCOME_JSON=' }
            elseif ($line.StartsWith('TEST_OUTCOME_INVOCATION_JSON=')) { 'TEST_OUTCOME_INVOCATION_JSON=' }
            else { continue }
        $entry = $line.Substring($prefix.Length) | ConvertFrom-Json -AsHashtable -Depth 32 -ErrorAction Stop
        if ($entry.schema_version -ne 1 -or -not $entry.invocation_id) {
            throw "Invalid unittest evidence identity in stage $Stage"
        }
        $entry.stage = $Stage
        if ($prefix -eq 'TEST_OUTCOME_JSON=') {
            if ($entry.outcome -notin @('success','failure','error','skip','expected_failure','unexpected_success','not_completed')) {
                throw "Unknown unittest outcome in stage $Stage`: $($entry.outcome)"
            }
            if ($entry.entity_kind -notin @('test','subtest','fixture','loader')) {
                throw "Unknown unittest entity in stage $Stage"
            }
            $rows.Add($entry)
        } else {
            if ($entry.event -notin @('started','completed')) { throw "Unknown unittest receipt event in stage $Stage" }
            $receipts.Add($entry)
        }
    }
    $identities = @(@($receipts | ForEach-Object { $_.invocation_id }) +
        @($rows | ForEach-Object { $_.invocation_id }) | Select-Object -Unique)
    if ($RequireInvocation -and $identities.Count -eq 0) {
        throw "Missing expected unittest invocation evidence in stage $Stage"
    }
    foreach ($identity in $identities) {
        $started = @($receipts | Where-Object { $_.invocation_id -eq $identity -and $_.event -eq 'started' })
        $completed = @($receipts | Where-Object { $_.invocation_id -eq $identity -and $_.event -eq 'completed' })
        $actual = @($rows | Where-Object { $_.invocation_id -eq $identity })
        if ($started.Count -ne 1 -or $completed.Count -ne 1 -or
            -not $completed[0].completed -or $completed[0].record_count -ne $actual.Count -or
            $completed[0].status -notin @('success','failure')) {
            throw "Incomplete unittest evidence for invocation $identity in stage $Stage"
        }
        $counts = $completed[0].outcome_counts
        $testCount = @($actual | Where-Object { $_.entity_kind -in @('test','loader') }).Count
        if ($completed[0].tests_run -isnot [ValueType] -or $completed[0].tests_run -ne $testCount) {
            throw "Unittest tests_run mismatch for invocation $identity in stage $Stage"
        }
        if ($counts -isnot [Collections.IDictionary]) {
            throw "Missing unittest outcome counts for invocation $identity in stage $Stage"
        }
        $observedCounts = @{}
        foreach ($row in $actual) {
            if (-not $observedCounts.ContainsKey($row.outcome)) { $observedCounts[$row.outcome] = 0 }
            $observedCounts[$row.outcome]++
        }
        foreach ($key in @(@($counts.Keys) + @($observedCounts.Keys) | Select-Object -Unique)) {
            if (-not $counts.Contains($key) -or -not $observedCounts.ContainsKey($key) -or
                $counts[$key] -ne $observedCounts[$key]) {
                throw "Unittest outcome count mismatch for invocation $identity in stage $Stage"
            }
        }
        for ($index = 0; $index -lt $actual.Count; $index++) {
            if ($actual[$index].seq -ne ($index + 1)) {
                throw "Invalid unittest evidence sequence for invocation $identity in stage $Stage"
            }
        }
    }
    return @{ outcomes = @($rows); invocations = @($receipts) }
}

function Test-GateItemUnittestCommand {
    param([Parameter(Mandatory)]$Item)
    if ($null -eq $Item.PSObject.Properties['Command'] -and
        -not ($Item -is [Collections.IDictionary] -and $Item.Contains('Command'))) { return $false }
    $command = $Item.Command
    if ($null -eq $command -or $command.runner -ne 'python') { return $false }
    $arguments = @($command.arguments)
    return $arguments.Count -ge 2 -and $arguments[0] -eq '-m' -and $arguments[1] -eq 'tools.repository.gate_unittest'
}

function Write-GateRunSummary {
    param([Parameter(Mandatory)]$Summary)
    $temporary = $Summary.Path + '.' + [guid]::NewGuid().ToString('N') + '.tmp'
    $failure = $null
    try {
        [IO.File]::WriteAllText($temporary,
            ($Summary.Document | ConvertTo-Json -Depth 16),
            [Text.UTF8Encoding]::new($false))
        # Project workaround, matching recorded_file_removal.write_json_atomic:
        # bounded Windows access/sharing retries, never a non-atomic overwrite.
        $delays = @(50, 100, 200, 400)
        $timer = [Diagnostics.Stopwatch]::StartNew()
        $firstFailure = $null
        $firstDetail = $null
        $attempt = 0
        while ($true) {
            if ($attempt -gt 0 -and $timer.Elapsed.TotalMilliseconds -ge 750) {
                $last = $firstFailure.Exception.Data['gate_summary_publication'].last
                Write-Warning ("GATE_SUMMARY_PUBLISH_FAILED SOURCE=$temporary DESTINATION=$($Summary.Path) " +
                    "ATTEMPT=$attempt HRESULT=$($last.hresult) WIN32=$($last.win32_code)") -WarningAction Continue
                throw $firstFailure
            }
            $attempt++
            $attemptStarted = $timer.Elapsed.TotalSeconds
            try {
                [IO.File]::Move($temporary, $Summary.Path, $true)
                break
            } catch {
                $currentFailure = $_
                $base = $_.Exception.GetBaseException()
                $code = $base.HResult -band 65535
                $detail = [ordered]@{
                    source = $temporary; destination = [string]$Summary.Path
                    attempt = $attempt; hresult = $base.HResult; win32_code = $code
                    attempt_started_seconds = $attemptStarted
                    elapsed_seconds = $timer.Elapsed.TotalSeconds
                }
                if ($null -eq $firstFailure) {
                    $firstFailure = $currentFailure
                    $firstDetail = $detail
                }
                $firstFailure.Exception.Data['gate_summary_publication'] = [pscustomobject]@{
                    first = $firstDetail; last = $detail; retry_window_seconds = 0.75
                }
                $retryable = $IsWindows -and ($base.HResult -band -65536) -eq -2147024896 -and
                    $code -in @(5, 32, 33)
                $remaining = 750 - $timer.Elapsed.TotalMilliseconds
                if (-not $retryable -or $attempt -gt $delays.Count -or $remaining -le 0) {
                    Write-Warning ("GATE_SUMMARY_PUBLISH_FAILED SOURCE=$temporary DESTINATION=$($Summary.Path) " +
                        "ATTEMPT=$attempt HRESULT=$($base.HResult) WIN32=$code") -WarningAction Continue
                    throw $firstFailure
                }
                if ($attempt -eq 1) {
                    Write-Warning ("GATE_SUMMARY_PUBLISH_RETRY SOURCE=$temporary DESTINATION=$($Summary.Path) " +
                        "ATTEMPT=$attempt HRESULT=$($base.HResult) WIN32=$code") -WarningAction Continue
                }
                $remaining = 750 - $timer.Elapsed.TotalMilliseconds
                if ($remaining -le 0) { throw $firstFailure }
                Start-Sleep -Milliseconds ([Math]::Min($delays[$attempt - 1], [Math]::Floor($remaining)))
            }
        }
    } catch {
        $failure = $_
        throw
    } finally {
        if ([IO.File]::Exists($temporary)) {
            try { Remove-Item -LiteralPath $temporary -ErrorAction Stop } catch {
                if ($null -eq $failure) { throw }
                $failure.Exception.Data['gate_summary_temporary_cleanup_error'] = $_.Exception.Message
            }
        }
    }
}

function New-GateRunSummary {
    param(
        [Parameter(Mandatory)][object[]]$Items,
        [Parameter(Mandatory)][string]$GateName,
        [Parameter(Mandatory)][string]$PythonExe,
        [Parameter(Mandatory)][string]$RepoRoot,
        [string]$SummaryPath = ''
    )
    if (-not $SummaryPath) {
        $SummaryPath = Join-Path ([IO.Path]::GetTempPath()) (
            'gate_summary_' + [guid]::NewGuid().ToString('N') + '.json')
    }
    $SummaryPath = [IO.Path]::GetFullPath($SummaryPath)
    if (Test-Path -LiteralPath $SummaryPath) {
        throw "Gate summary already exists: $SummaryPath"
    }
    [IO.Directory]::CreateDirectory((Split-Path -Parent $SummaryPath)) | Out-Null
    $stages = @($Items | ForEach-Object {
        $item = $_
        $record = [ordered]@{
            name = [string]$item.Name
            selected = [bool]$item.Run
            selection_reason = [string]$item.Reason
            dependency_profile = $null
            resource_role = 'GATE'; resource_stage = [string]$item.Name
            command = $null
            requires_stages = @()
            status = $(if ($item.Run) { 'PENDING' } else { 'NOT_APPLICABLE' })
            reason_code = $(if ($item.Run) { 'NOT_STARTED' } else { 'NOT_SELECTED' })
            started_at = $null; finished_at = $null; elapsed_seconds = $null
            queue_seconds = $null; resource_wait_seconds = $null; resource_wait_reason = $null
            execution_seconds = $null; cleanup_seconds = $null
            launch_seconds = $null; process_elapsed_seconds = $null
            exit_code = $null; child_exit_code = $null; log_path = $null; log_retained = $false
            error = $null; test_durations = @()
            test_outcomes = @(); test_outcome_invocations = @(); test_evidence_error = $null
        }
        foreach ($field in @('DependencyProfile', 'Command', 'RequiresStages', 'ResourceRole', 'ResourceStage')) {
            if ($null -ne $item.PSObject.Properties[$field] -or
                ($item -is [Collections.IDictionary] -and $item.Contains($field))) {
                $key = @{ DependencyProfile='dependency_profile'; Command='command'; RequiresStages='requires_stages'; ResourceRole='resource_role'; ResourceStage='resource_stage' }[$field]
                if ($field -eq 'RequiresStages') {
                    $record[$key] = @($item.$field | Where-Object { $null -ne $_ })
                } else { $record[$key] = $item.$field }
            }
        }
        [pscustomobject]$record
    })
    $summary = [pscustomobject]@{
        Path = $SummaryPath
        Timer = [Diagnostics.Stopwatch]::StartNew()
        Document = [ordered]@{
            schema_version = 1; gate = $GateName; repository = $RepoRoot
            python_exe = $PythonExe; powershell_version = [string]$PSVersionTable.PSVersion
            started_at = [DateTime]::UtcNow.ToString('o'); finished_at = $null
            elapsed_seconds = $null; status = 'RUNNING'; error = $null
            stages = $stages
        }
    }
    Write-GateRunSummary -Summary $summary
    Write-Host "GATE_SUMMARY_PATH=$SummaryPath"
    return $summary
}

function Set-GateStageResult {
    param($Summary, [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][Collections.IDictionary]$Result)
    if ($null -eq $Summary) { return }
    $record = @($Summary.Document.stages | Where-Object { $_.name -eq $Name })
    if ($record.Count -ne 1) { throw "Unknown or duplicate summary stage: $Name" }
    foreach ($key in $Result.Keys) { $record[0].$key = $Result[$key] }
    Write-GateRunSummary -Summary $Summary
}

function Complete-GateRunSummary {
    param($Summary, $Failure)
    if ($null -eq $Summary) { return }
    $interrupted = ($null -ne $Failure -and
        $Failure.Exception -is [Management.Automation.PipelineStoppedException]) -or
        @($Summary.Document.stages | Where-Object { $_.status -eq 'INTERRUPTED' }).Count -gt 0
    foreach ($stage in $Summary.Document.stages) {
        if ($stage.status -notin @('PENDING', 'RUNNING')) { continue }
        $failedDependencies = @($Summary.Document.stages | Where-Object {
            $_.name -in @($stage.requires_stages) -and $_.status -ne 'PASS'
        })
        $stage.status = if ($interrupted) { 'INTERRUPTED' } else { 'BLOCKED' }
        $stage.reason_code = if ($interrupted) { 'GATE_INTERRUPTED' }
            elseif ($failedDependencies.Count -gt 0) { 'PREREQUISITE_NOT_PASSED' }
            else { 'GATE_ENDED_BEFORE_STAGE_COMPLETED' }
    }
    $Summary.Timer.Stop()
    $Summary.Document.finished_at = [DateTime]::UtcNow.ToString('o')
    $Summary.Document.elapsed_seconds = [Math]::Round($Summary.Timer.Elapsed.TotalSeconds, 6)
    $incomplete = @($Summary.Document.stages | Where-Object {
        $_.selected -and $_.status -ne 'PASS'
    }).Count -gt 0
    $Summary.Document.status = if ($interrupted) { 'INTERRUPTED' }
        elseif ($null -ne $Failure -or $incomplete) { 'FAIL' } else { 'PASS' }
    if ($null -ne $Failure) { $Summary.Document.error = $Failure.Exception.Message }
    try { Write-GateRunSummary -Summary $Summary } catch {
        if ($null -ne $Failure -or $interrupted -or $incomplete) {
            Write-Warning "Gate summary could not be completed; original gate failure is retained: $_"
        } else { throw }
    }
}

function Invoke-RecordedGateStage {
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$Reason,
        [Parameter(Mandatory)][Alias('Action')][scriptblock]$Operation,
        $Summary,
        [string]$ResourceRole='GATE', [string]$ResourceStage=''
    )
    $timer = [Diagnostics.Stopwatch]::StartNew()
    $result = [ordered]@{
        status = 'RUNNING'; reason_code = 'EXECUTING'
        started_at = [DateTime]::UtcNow.ToString('o'); finished_at = $null
        elapsed_seconds = $null; exit_code = $null; error = $null
    }
    $stageFailure = $null
    $timings = @{}
    Set-GateStageResult -Summary $Summary -Name $Name -Result $result
    Write-Output "GATE_STAGE=RUN NAME=$Name REASON=$Reason"
    try {
        Invoke-ResourceBudgetedGateAction -Name $Name -Action $Operation -Timings $timings -ResourceRole $ResourceRole -ResourceStage $ResourceStage
        $result.status = 'PASS'; $result.reason_code = 'COMPLETED'; $result.exit_code = 0
    } catch {
        $stageFailure = $_
        $result.status = if ($_.Exception -is [Management.Automation.PipelineStoppedException]) {
            'INTERRUPTED'
        } else { 'FAIL' }
        $result.reason_code = 'STAGE_EXCEPTION'
        $nativeCode = Get-Variable -Name LASTEXITCODE -ValueOnly -ErrorAction SilentlyContinue
        $result.exit_code = if ($nativeCode) { $nativeCode } else { 1 }
        $result.error = $_.Exception.Message
        throw
    } finally {
        if ($result.status -eq 'RUNNING') {
            # PowerShell pipeline cancellation can bypass catch but still unwind finally.
            $result.status = 'INTERRUPTED'; $result.reason_code = 'STAGE_INTERRUPTED'
        }
        $timer.Stop()
        $result.finished_at = [DateTime]::UtcNow.ToString('o')
        $result.elapsed_seconds = [Math]::Round($timer.Elapsed.TotalSeconds, 6)
        foreach ($key in $timings.Keys) { $result[$key] = $timings[$key] }
        $recordingFailure = $null
        try { Set-GateStageResult -Summary $Summary -Name $Name -Result $result }
        catch { $recordingFailure = $_ }
        # The logged child wrapper owns this sidecar; the parent owns the run summary.
        if (Get-Variable -Name GateStageResultPath -Scope Script -ErrorAction SilentlyContinue) {
            if ($script:GateStageResultPath) {
                try {
                    Write-GateRunSummary -Summary ([pscustomobject]@{
                        Path = $script:GateStageResultPath; Document = $result
                    })
                } catch { if ($null -eq $recordingFailure) { $recordingFailure = $_ } }
            }
        }
        if ($null -ne $recordingFailure) {
            if ($null -ne $stageFailure -or $result.status -eq 'INTERRUPTED') {
                Write-Warning "Stage summary could not be written; original stage failure is retained: $recordingFailure"
            } else { throw $recordingFailure }
        }
    }
    Write-Output "GATE_STAGE=PASS NAME=$Name ELAPSED_SECONDS=$($result.elapsed_seconds)"
}

function Invoke-ResourceBudgetedGateAction {
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][Alias('Action')][scriptblock]$Operation,
        [hashtable]$Timings,
        [string]$ResourceRole='GATE', [string]$ResourceStage=''
    )
    $resource=Get-GateResourceDeclaration -Name $Name -Metadata @{ResourceRole=$ResourceRole;ResourceStage=$(if($ResourceStage){$ResourceStage}else{$Name})}
    $budget = Get-HostResourceBudget -Stage $resource.stage -Role $resource.role
    $waitTimer = [Diagnostics.Stopwatch]::StartNew()
    $admission=@{Role=$resource.role;Stage=$resource.stage;Budget=$budget}
    if(Get-Variable -Name GateResourceWaitTimeoutSeconds -Scope Script -ErrorAction SilentlyContinue){$admission.WaitTimeoutSeconds=$script:GateResourceWaitTimeoutSeconds}
    try { $lease = Enter-HostResourceStage @admission }
    catch {
        if($null-ne$Timings-and$_.Exception.Data.Contains('resource_wait_reason')){
            $Timings.resource_wait_reason=[string]$_.Exception.Data['resource_wait_reason']
        }
        throw
    }
    finally {
        if ($null -ne $Timings) { $Timings.resource_wait_seconds = $waitTimer.Elapsed.TotalSeconds }
    }
    $limitRuffThreads = $Name -in @('ruff_all', 'ruff_changed_python')
    $originalRayonThreads = [Environment]::GetEnvironmentVariable('RAYON_NUM_THREADS', 'Process')
    $originalOutputEncoding = [Console]::OutputEncoding
    $operationFailure = $null
    try {
        if($resource.role-ne'GATE'){Assert-HostResourceHeavyStage -Lease $lease}
        # Child PowerShell processes inherit this code page through Python.
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        # Ruff's registered one-core budget must also bound its native workers.
        if ($limitRuffThreads) { $env:RAYON_NUM_THREADS = '1' }
        $executionTimer = [Diagnostics.Stopwatch]::StartNew()
        try { & $Operation } finally {
            if ($null -ne $Timings) { $Timings.execution_seconds = $executionTimer.Elapsed.TotalSeconds }
        }
    } catch {
        $operationFailure = $_
        throw
    } finally {
        $cleanupTimer = [Diagnostics.Stopwatch]::StartNew()
        try {
            Exit-HostResourceStage -Lease $lease
        } catch {
            if ($null -eq $operationFailure) { throw }
            $operationFailure.Exception.Data['gate_release_error'] = $_.Exception.Message
        } finally {
            [Console]::OutputEncoding = $originalOutputEncoding
            if ($limitRuffThreads) {
                [Environment]::SetEnvironmentVariable('RAYON_NUM_THREADS', $originalRayonThreads, 'Process')
            }
            if ($null -ne $Timings) { $Timings.cleanup_seconds = $cleanupTimer.Elapsed.TotalSeconds }
        }
    }
}

function Resolve-GateConcurrency {
    param([Parameter(Mandatory)][ValidateRange(0, 32)][int]$Requested)
    if ($Requested -gt 0) { return $Requested }
    return [Math]::Max(1, [Math]::Min(8, [Environment]::ProcessorCount))
}

function Remove-GateTemporaryDirectory {
    param(
        [Parameter(Mandatory)][string]$Path,
        [Parameter(Mandatory)][string]$ExpectedNamePrefix
    )
    $resolved = [IO.Path]::GetFullPath($Path)
    $tempRoot = [IO.Path]::GetFullPath([IO.Path]::GetTempPath()).TrimEnd(
        [IO.Path]::DirectorySeparatorChar,
        [IO.Path]::AltDirectorySeparatorChar
    ) + [IO.Path]::DirectorySeparatorChar
    $leaf = Split-Path -Leaf $resolved
    if (-not $resolved.StartsWith(
            $tempRoot,
            [StringComparison]::OrdinalIgnoreCase
        ) -or
        -not $leaf.StartsWith(
            $ExpectedNamePrefix,
            [StringComparison]::Ordinal
        )) {
        throw "Refusing to remove unverified gate temporary directory: $resolved"
    }
    Remove-Item -LiteralPath $resolved -Recurse -Force `
        -ErrorAction SilentlyContinue
}

function Invoke-LoggedGateStage {
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][string]$LogPath,
        [Parameter(Mandatory)][scriptblock]$Action
    )
    $env:PYTHONDONTWRITEBYTECODE = '1'
    $env:RUFF_NO_CACHE = 'true'
    if (-not $env:MPLCONFIGDIR) {
        $env:MPLCONFIGDIR = Join-Path (Split-Path -Parent $LogPath) ("mpl_$Name")
        New-Item -ItemType Directory -Path $env:MPLCONFIGDIR -Force | Out-Null
    }
    $writer = [IO.StreamWriter]::new(
        $LogPath, $false, [Text.UTF8Encoding]::new($false)
    )
    $writer.AutoFlush = $true
    $succeeded = $true
    $previousResultPath = if (Get-Variable -Name GateStageResultPath -Scope Script -ErrorAction SilentlyContinue) {
        $script:GateStageResultPath
    } else { $null }
    $script:GateStageResultPath = $LogPath + '.result.json'
    try {
        & $Action *>&1 | ForEach-Object {
            $writer.WriteLine(($_ | Out-String -Width 4096).TrimEnd())
        }
    } catch {
        $succeeded = $false
        $writer.WriteLine(($_ | Out-String -Width 4096).TrimEnd())
    } finally {
        $writer.Dispose()
        $script:GateStageResultPath = $previousResultPath
    }
    return $succeeded
}

function Invoke-IndependentGateStageGroup {
    param(
        [Parameter(Mandatory)][object[]]$Items,
        [Parameter(Mandatory)][ValidateRange(1, 32)][int]$MaxConcurrency,
        [Parameter(Mandatory)][string]$GateScriptPath,
        [Parameter(Mandatory)][string]$PythonExe,
        [Parameter(Mandatory)][AllowEmptyCollection()][string[]]$ChildBaseArguments,
        [Parameter(Mandatory)][string]$TempNamePrefix,
        [Parameter(Mandatory)][string]$FailureMessage,
        [Parameter(Mandatory)][scriptblock]$InvokeInlineStage,
        [Parameter(Mandatory)][scriptblock]$InvokeSkipStage,
        [hashtable]$RequestPayload,
        [string]$InternalRequestParameter = '',
        [switch]$StopOnFailure,
        $Summary
    )
    # A nested gate consumes its caller's whole-stage reservation. It cannot
    # multiply that reservation by starting simultaneous inheriting children.
    if ($env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN -and $MaxConcurrency -gt 1) {
        $MaxConcurrency = 1
        Write-Output 'GATE_CONCURRENCY=1 REASON=inherited_resource_reservation'
    }
    $selected = @($Items | Where-Object { $_.Run })
    $queueTimer = [Diagnostics.Stopwatch]::StartNew()
    $states = @{}
    if ($null -ne $Summary) {
        foreach ($stage in $Summary.Document.stages) { $states[$stage.name] = $stage.status }
    }
    foreach ($item in $Items) { $states[$item.Name] = if ($item.Run) { 'PENDING' } else { 'NOT_APPLICABLE' } }
    $prerequisiteState = {
        param($item)
        $waiting = $false
        $dependencies = if ($null -ne $item.PSObject.Properties['RequiresStages'] -or
            ($item -is [Collections.IDictionary] -and $item.Contains('RequiresStages'))) { @($item.RequiresStages) } else { @() }
        foreach ($name in $dependencies) {
            if (-not $states.ContainsKey($name)) { return 'PREREQUISITE_MISSING' }
            if ($states[$name] -eq 'NOT_APPLICABLE') { return 'PREREQUISITE_NOT_SELECTED' }
            if ($states[$name] -in @('FAIL', 'INTERRUPTED', 'BLOCKED')) { return 'PREREQUISITE_NOT_PASSED' }
            if ($states[$name] -ne 'PASS') { $waiting = $true }
        }
        if ($waiting) { return 'WAIT' }
        return 'READY'
    }
    $blockStage = {
        param($item, $reason)
        $states[$item.Name] = 'BLOCKED'
        Set-GateStageResult -Summary $Summary -Name $item.Name -Result @{
            status = 'BLOCKED'; reason_code = $reason; finished_at = [DateTime]::UtcNow.ToString('o')
        }
        Write-Output "GATE_STAGE=BLOCKED NAME=$($item.Name) REASON=$reason"
    }
    if ($selected.Count -le 1) {
        foreach ($item in $Items) {
            if ($item.Run) {
                $dependency = & $prerequisiteState $item
                if ($dependency -ne 'READY') {
                    if ($dependency -eq 'WAIT') { $dependency = 'UNRESOLVED_PREREQUISITE' }
                    & $blockStage $item $dependency
                    throw "$FailureMessage`: $($item.Name)=blocked"
                }
                Set-GateStageResult -Summary $Summary -Name $item.Name -Result @{queue_seconds=$queueTimer.Elapsed.TotalSeconds}
                $signals = [Collections.Generic.List[string]]::new()
                $inlineFailure = $null
                try {
                    & $InvokeInlineStage $item | ForEach-Object {
                        $line = [string]$_
                        if ($line.StartsWith('TEST_OUTCOME_JSON=') -or
                            $line.StartsWith('TEST_OUTCOME_INVOCATION_JSON=')) { $signals.Add($line) }
                        else { Write-Output $_ }
                    }
                } catch { $inlineFailure = $_; throw }
                finally {
                    try {
                        $evidence = Read-GateTestOutcomeEvidence -Lines @($signals) -Stage $item.Name `
                            -RequireInvocation:(Test-GateItemUnittestCommand -Item $item)
                        Set-GateStageResult -Summary $Summary -Name $item.Name -Result @{
                            test_outcomes = @($evidence.outcomes)
                            test_outcome_invocations = @($evidence.invocations)
                        }
                    } catch {
                        Set-GateStageResult -Summary $Summary -Name $item.Name -Result @{
                            test_evidence_error = $_.Exception.Message
                        }
                        if ($null -ne $inlineFailure) { Write-Warning "Outcome evidence failure after stage failure: $_" }
                        else {
                            Set-GateStageResult -Summary $Summary -Name $item.Name -Result @{
                                status='FAIL'; reason_code='TEST_EVIDENCE_INVALID'; exit_code=1; error=$_.Exception.Message
                            }
                            throw
                        }
                    }
                }
            }
            else { & $InvokeSkipStage $item }
        }
        return
    }

    $groupRoot = Join-Path ([IO.Path]::GetTempPath()) (
        $TempNamePrefix + [guid]::NewGuid().ToString('N')
    )
    New-Item -ItemType Directory -Path $groupRoot | Out-Null
    Write-Output "GATE_DIAGNOSTICS=TEMPORARY PATH=$groupRoot"
    $groupSucceeded = $false
    $groupFailure = $null
        $originalMatplotlibConfig = [Environment]::GetEnvironmentVariable(
            'MPLCONFIGDIR', 'Process'
        )
        $records = @{}
        $pending = [Collections.Generic.List[object]]::new()
        $itemsByName = @{}
        foreach ($item in $Items) {
            $itemsByName[$item.Name] = $item
            if ($item.Run) { $pending.Add($item) }
        }
        $failed = [ordered]@{}
        $stageErrors = [ordered]@{}
        $reportedCompletions = [Collections.Generic.HashSet[string]]::new(
            [StringComparer]::Ordinal
        )
        $liveOutput = @{ FirstFailureReported = $false }
        # This reporter stays on this call's stack. A dynamic-module closure
        # would hide helpers dot-sourced in the calling gate's script scope.
        $reportCompletions = {
            foreach ($recordName in @($records.Keys)) {
                $record = $records[$recordName]
                $pollNow = [Environment]::TickCount64
                if ($null -eq $record.Result -and
                    ($record.Process.HasExited -or $pollNow - $record.LastLogPoll -ge 200) -and
                    (Test-Path -LiteralPath $record.LogPath -PathType Leaf)) {
                    $record.LastLogPoll = $pollNow
                    $stream = [IO.File]::Open($record.LogPath, [IO.FileMode]::Open,
                        [IO.FileAccess]::Read, [IO.FileShare]::ReadWrite)
                    try {
                        $null = $stream.Seek($record.LogOffset, [IO.SeekOrigin]::Begin)
                        $bytes = [byte[]]::new([int]($stream.Length - $record.LogOffset))
                        $count = $stream.Read($bytes, 0, $bytes.Length)
                        $record.LogOffset += $count
                        if ($count -gt 0) {
                            $chars = [char[]]::new($count)
                            $charCount = $record.LogDecoder.GetChars($bytes, 0, $count, $chars, 0, $false)
                            $record.LogPending += [string]::new($chars, 0, $charCount)
                            while (($lineEnd = $record.LogPending.IndexOf("`n")) -ge 0) {
                                $line = $record.LogPending.Substring(0, $lineEnd).TrimEnd("`r")
                                $record.LogPending = $record.LogPending.Substring($lineEnd + 1)
                                if ($line.Contains('TEST_FAILURE_IMMEDIATE=') -and -not $liveOutput.FirstFailureReported) {
                                    $liveOutput.FirstFailureReported = $true
                                    $record.ShowingFailure = $true
                                    $record.LiveFailureShown = $true
                                    Write-Output "GATE_LIVE_FAILURE NAME=$recordName"
                                }
                                if ($record.ShowingFailure) {
                                    Write-Output $line
                                    if ($line.Contains('TEST_FAILURE_IMMEDIATE_END')) { $record.ShowingFailure = $false }
                                } elseif ($line.Contains('TEST_DURATION_SECONDS=')) { Write-Output $line }
                            }
                        }
                    } finally { $stream.Dispose() }
                }
                if ($record.Process.HasExited -and
                    $reportedCompletions.Add([string]$recordName)) {
                    $record.Process.WaitForExit()
                    $record.Timer.Stop()
                    $elapsed = $record.Timer.Elapsed
                    $result = @{
                        status = $(if ($record.Process.ExitCode -eq 0) { 'PASS' } else { 'FAIL' })
                        reason_code = $(if ($record.Process.ExitCode -eq 0) { 'COMPLETED' } else { 'CHILD_EXIT_NONZERO' })
                        finished_at = [DateTime]::UtcNow.ToString('o')
                        elapsed_seconds = [Math]::Round($elapsed.TotalSeconds, 6)
                        process_elapsed_seconds = [Math]::Round($elapsed.TotalSeconds, 6)
                        exit_code = $record.Process.ExitCode
                        child_exit_code = $record.Process.ExitCode
                        log_path = $record.LogPath
                        log_retained = (Test-Path -LiteralPath $record.LogPath)
                    }
                    $resultPath = $record.LogPath + '.result.json'
                    if (Test-Path -LiteralPath $resultPath -PathType Leaf) {
                        $record.HasResultReceipt = $true
                        $childResult = Get-Content -LiteralPath $resultPath -Raw | ConvertFrom-Json -AsHashtable
                        foreach ($key in $childResult.Keys) {
                            if ($key -notin @('process_elapsed_seconds', 'launch_seconds', 'child_exit_code')) {
                                $result[$key] = $childResult[$key]
                            }
                        }
                        if ($record.Process.ExitCode -ne 0 -and $result.status -eq 'PASS') {
                            $result.status = 'FAIL'; $result.reason_code = 'CHILD_EXIT_NONZERO'
                            $result.exit_code = $record.Process.ExitCode
                        }
                    }
                    if (-not (Test-Path -LiteralPath $record.LogPath -PathType Leaf) -and
                        -not $record.HasResultReceipt) {
                        # Resolve the existing fallback before any dependent becomes ready.
                        Write-Output "GATE_STAGE=FALLBACK NAME=$recordName REASON=missing_stage_log_serial_fallback"
                        $fallbackItem = $itemsByName[$recordName]
                        $inlineSucceeded = Invoke-LoggedGateStage -Name $recordName -LogPath $record.LogPath -Action {
                            & $InvokeInlineStage $fallbackItem
                        }
                        $result.elapsed_seconds = $null
                        if (Test-Path -LiteralPath $resultPath -PathType Leaf) {
                            $fallbackResult = Get-Content -LiteralPath $resultPath -Raw | ConvertFrom-Json -AsHashtable
                            foreach ($key in $fallbackResult.Keys) {
                                if ($key -notin @('process_elapsed_seconds', 'launch_seconds', 'child_exit_code')) {
                                    $result[$key] = $fallbackResult[$key]
                                }
                            }
                        }
                        $result.status = if ($inlineSucceeded) { 'PASS' } else { 'FAIL' }
                        $result.reason_code = if ($inlineSucceeded) { 'SERIAL_FALLBACK_COMPLETED' } else { 'SERIAL_FALLBACK_FAILED' }
                        $result.exit_code = if ($inlineSucceeded) { 0 } else { 1 }
                        $result.log_retained = Test-Path -LiteralPath $record.LogPath
                    }
                    if (Test-Path -LiteralPath $record.LogPath -PathType Leaf) {
                        $testDurations = @(Get-Content -LiteralPath $record.LogPath -Encoding UTF8 | ForEach-Object {
                            if ($_ -match 'TEST_DURATION_SECONDS=([0-9.]+) TEST=(\S+)') {
                                @{ test = $Matches[2]; elapsed_seconds = [double]::Parse($Matches[1], [Globalization.CultureInfo]::InvariantCulture) }
                            }
                        })
                        if ($testDurations.Count -gt 0) { $result.test_durations = $testDurations }
                        try {
                            $evidence = Read-GateTestOutcomeEvidence -LogPath $record.LogPath -Stage $recordName `
                                -RequireInvocation:(Test-GateItemUnittestCommand -Item $itemsByName[$recordName])
                            $result.test_outcomes = @($evidence.outcomes)
                            $result.test_outcome_invocations = @($evidence.invocations)
                        } catch {
                            # Evidence failure cannot turn an existing execution failure into PASS.
                            $result.test_evidence_error = $_.Exception.Message
                            if ($result.status -eq 'PASS') {
                                $result.status = 'FAIL'
                                $result.reason_code = 'TEST_EVIDENCE_INVALID'
                                $result.exit_code = 1
                                $result.error = $_.Exception.Message
                            }
                        }
                    }
                    $record.Result = $result
                    $states[$recordName] = $result.status
                    if ($result.status -ne 'PASS') {
                        $failed[$recordName] = if ($result.reason_code -eq 'SERIAL_FALLBACK_FAILED') {
                            "$recordName=serial_fallback_failed_after_$($record.Process.ExitCode)"
                        } else { "$recordName=$($result.exit_code)" }
                    }
                    Set-GateStageResult -Summary $Summary -Name $recordName -Result $result
                    if ($result.status -ne 'PASS' -and $failed.Count -eq 1 -and -not $liveOutput.FirstFailureReported -and (Test-Path -LiteralPath $record.LogPath -PathType Leaf)) {
                        Write-Output "GATE_FIRST_FAILURE NAME=$recordName DIAGNOSTIC_TAIL_BEGIN"
                        Get-Content -LiteralPath $record.LogPath -Encoding UTF8 -Tail 80
                        Write-Output "GATE_FIRST_FAILURE NAME=$recordName DIAGNOSTIC_TAIL_END"
                    }
                    Write-Output (
                        "GATE_PROCESS=COMPLETE NAME=$recordName " +
                        "EXIT_CODE=$($record.Process.ExitCode) " +
                        "ELAPSED_SECONDS=$([Math]::Round($elapsed.TotalSeconds, 3)) " +
                        'LOG_REPLAY=PENDING'
                    )
                }
            }
        }
        try {
        $env:MPLCONFIGDIR = Join-Path $groupRoot 'matplotlib'
        New-Item -ItemType Directory -Path $env:MPLCONFIGDIR | Out-Null
        Invoke-ResourceBudgetedGateAction -Name 'gate_matplotlib_cache' -Action {
            & $PythonExe -c (
                "import importlib.util; spec=importlib.util.find_spec('matplotlib'); " +
                "spec and __import__('matplotlib.font_manager')"
            )
            if ($LASTEXITCODE -ne 0) {
                throw 'Gate Matplotlib cache initialization failed.'
            }
        }
        Write-Output "GATE_MATPLOTLIB_CACHE=READY PATH=$env:MPLCONFIGDIR"
        $childArguments = [Collections.Generic.List[string]]::new()
        foreach ($argument in $ChildBaseArguments) {
            $childArguments.Add([string]$argument)
        }
        if ($null -ne $RequestPayload) {
            if (-not $InternalRequestParameter) {
                throw 'InternalRequestParameter is required with RequestPayload.'
            }
            $requestPath = Join-Path $groupRoot 'request.json'
            $RequestPayload | ConvertTo-Json -Depth 32 |
                Set-Content -LiteralPath $requestPath -Encoding UTF8
            $childArguments.Add($InternalRequestParameter)
            $childArguments.Add($requestPath)
        }

        while ($pending.Count -gt 0 -or @($records.Values | Where-Object { -not $_.Process.HasExited }).Count -gt 0) {
            & $reportCompletions
            foreach ($candidate in @($pending)) {
                $dependency = & $prerequisiteState $candidate
                if ($dependency -notin @('READY', 'WAIT')) {
                    & $blockStage $candidate $dependency
                    $failed[$candidate.Name] = "$($candidate.Name)=blocked"
                    $null = $pending.Remove($candidate)
                }
            }
            if ($StopOnFailure -and $failed.Count -gt 0) {
                foreach ($candidate in @($pending)) {
                    $dependency = & $prerequisiteState $candidate
                    $reason = if ($dependency -in @('READY', 'WAIT')) { 'FAIL_FAST' } else { $dependency }
                    & $blockStage $candidate $reason
                    $null = $pending.Remove($candidate)
                }
            }
            $running = @($records.Values | Where-Object { $null -eq $_.Result }).Count
            $ready = @($pending | Where-Object { (& $prerequisiteState $_) -eq 'READY' })
            if ($running -ge $MaxConcurrency -or ($ready.Count -eq 0 -and $running -gt 0)) {
                Start-Sleep -Milliseconds 50
                continue
            }
            if ($ready.Count -eq 0) {
                foreach ($candidate in @($pending)) {
                    & $blockStage $candidate 'UNRESOLVED_PREREQUISITE'
                    $failed[$candidate.Name] = "$($candidate.Name)=blocked"
                }
                $pending.Clear()
                break
            }
            $item = $ready[0]
            $null = $pending.Remove($item)
            $index = [array]::IndexOf($Items, $item)
            $logPath = Join-Path $groupRoot (
                '{0:D2}_{1}.log' -f $index, $item.Name
            )
            $arguments = [Collections.Generic.List[string]]::new()
            $arguments.Add('-NoProfile')
            $arguments.Add('-File')
            $arguments.Add($GateScriptPath)
            foreach ($argument in $childArguments) {
                $arguments.Add($argument)
            }
            $arguments.Add('-InternalStage')
            $arguments.Add([string]$item.Name)
            $arguments.Add('-InternalLogPath')
            $arguments.Add($logPath)
            $argumentText = @(
                $arguments | ForEach-Object {
                    ConvertTo-GateProcessArgument ([string]$_)
                }
            ) -join ' '
            Set-GateStageResult -Summary $Summary -Name $item.Name -Result @{
                status = 'RUNNING'; reason_code = 'CHILD_STARTING'
                started_at = [DateTime]::UtcNow.ToString('o'); log_path = $logPath
                queue_seconds = $queueTimer.Elapsed.TotalSeconds
            }
            $states[$item.Name] = 'RUNNING'
            $launchTimer = [Diagnostics.Stopwatch]::StartNew()
            try {
                $process = Start-Process -FilePath (Get-Command pwsh).Source `
                    -ArgumentList $argumentText -WindowStyle Hidden -PassThru
            } catch {
                $launchFailure = $_
                $launchTimer.Stop()
                $states[$item.Name] = 'FAIL'
                $failed[$item.Name] = "$($item.Name)=start_failed"
                $stageErrors[$item.Name] = $launchFailure
                try {
                    Set-GateStageResult -Summary $Summary -Name $item.Name -Result @{
                        status = 'FAIL'; reason_code = 'CHILD_START_FAILED'; error = $launchFailure.Exception.Message
                        finished_at = [DateTime]::UtcNow.ToString('o')
                        elapsed_seconds = $launchTimer.Elapsed.TotalSeconds
                        launch_seconds = $launchTimer.Elapsed.TotalSeconds
                    }
                } catch {
                    Write-Warning "Gate launch failure could not be recorded; original launch failure is retained: $_"
                }
                continue
            }
            $launchSeconds = $launchTimer.Elapsed.TotalSeconds
            $records[$item.Name] = [pscustomobject]@{
                LogPath = $logPath
                Process = $process
                Timer = $launchTimer
                Result = $null
                HasResultReceipt = $false
                LogOffset = [long]0
                LastLogPoll = [long]0
                LogPending = ''
                LogDecoder = [Text.UTF8Encoding]::new($false).GetDecoder()
                ShowingFailure = $false
                LiveFailureShown = $false
            }
            Set-GateStageResult -Summary $Summary -Name $item.Name -Result @{launch_seconds=$launchSeconds}
            Write-Output "GATE_PROCESS=START NAME=$($item.Name) PID=$($process.Id) LOG_PATH=$logPath"
        }
        while (@($records.Values | Where-Object {
            -not $_.Process.HasExited
        }).Count -gt 0) {
            & $reportCompletions
            Start-Sleep -Milliseconds 50
        }
        & $reportCompletions

        $failedRecords = [Collections.Generic.List[object]]::new()
        foreach ($item in $Items) {
            if (-not $item.Run) {
                & $InvokeSkipStage $item
                continue
            }
            if (-not $records.ContainsKey($item.Name)) { continue }
            $record = $records[$item.Name]
            $hasLog = Test-Path -LiteralPath $record.LogPath -PathType Leaf
            if ($hasLog -or $record.HasResultReceipt) {
                if ($hasLog) {
                    $skipLiveTrace = $false
                    Get-Content -LiteralPath $record.LogPath -Encoding UTF8 | ForEach-Object {
                        if ($record.LiveFailureShown -and $_.Contains('TEST_FAILURE_IMMEDIATE=')) {
                            $skipLiveTrace = $true
                        }
                        if (-not $skipLiveTrace -and -not $_.Contains('TEST_DURATION_SECONDS=') -and
                            -not $_.StartsWith('TEST_OUTCOME_JSON=') -and
                            -not $_.StartsWith('TEST_OUTCOME_INVOCATION_JSON=')) { Write-Output $_ }
                        if ($skipLiveTrace -and $_.Contains('TEST_FAILURE_IMMEDIATE_END')) {
                            $skipLiveTrace = $false
                        }
                    }
                }
                if ($record.Result.status -ne 'PASS') {
                    if ($hasLog -and -not $record.LiveFailureShown) {
                        $failedRecords.Add([pscustomobject]@{
                            Name = [string]$item.Name
                            ExitCode = $record.Result.exit_code
                            LogPath = $record.LogPath
                        })
                    }
                }
            }
        }
        if ($failed.Count -gt 0) {
            foreach ($failedRecord in $failedRecords) {
                Write-Output (
                    "GATE_STAGE=FAIL NAME=$($failedRecord.Name) " +
                    "EXIT_CODE=$($failedRecord.ExitCode) DIAGNOSTIC_TAIL_BEGIN"
                )
                Get-Content -LiteralPath $failedRecord.LogPath -Encoding UTF8 -Tail 80
                Write-Output (
                    "GATE_STAGE=FAIL NAME=$($failedRecord.Name) " +
                    'DIAGNOSTIC_TAIL_END'
                )
            }
            if ($stageErrors.Count -gt 0) { throw @($stageErrors.Values)[0] }
            throw "$FailureMessage`: $($failed.Values -join ', ')"
        }
        $groupSucceeded = $true
    } catch {
        # Keep the original stage paths valid, including startup/fallback errors
        # that have no child log of their own.
        $groupFailure = if ($stageErrors.Count -gt 0 -and
            $_.Exception -isnot [Management.Automation.PipelineStoppedException]) { @($stageErrors.Values)[0] } else { $_ }
        try {
            [IO.File]::WriteAllText(
                (Join-Path $groupRoot 'group_failure.log'),
                ($groupFailure | Out-String -Width 4096),
                [Text.UTF8Encoding]::new($false)
            )
        } catch {
            Write-Warning "Could not record gate group failure: $_"
        }
        throw $groupFailure
    } finally {
        # Do not release the work/log directory while a child is alive. An
        # unwind stops future launches but preserves an already-running stage's
        # natural terminal evidence.
        foreach ($record in @($records.Values)) {
            if (-not $record.Process.HasExited) {
                Write-Output "GATE_PROCESS=WAIT PID=$($record.Process.Id) REASON=group_unwinding"
                $record.Process.WaitForExit()
                if (Test-Path -LiteralPath $record.LogPath -PathType Leaf) {
                    Get-Content -LiteralPath $record.LogPath -Encoding UTF8
                }
            }
        }
        $finalizationFailure = $null
        try { & $reportCompletions } catch {
            if ($null -ne $groupFailure) {
                Write-Warning "Gate completion could not be recorded; original group failure is retained: $_"
            } else {
                $finalizationFailure = $_
                $groupSucceeded = $false
            }
        } finally {
            foreach ($record in @($records.Values)) { $record.Process.Dispose() }
            if ($null -eq $originalMatplotlibConfig) {
                Remove-Item Env:MPLCONFIGDIR -ErrorAction SilentlyContinue
            } else {
                $env:MPLCONFIGDIR = $originalMatplotlibConfig
            }
        }
        $cleanupFailure = $null
        try {
            if ($groupSucceeded) {
                Remove-GateTemporaryDirectory -Path $groupRoot `
                    -ExpectedNamePrefix $TempNamePrefix
            }
            if (-not (Test-Path -LiteralPath $groupRoot)) {
                Write-Output "GATE_DIAGNOSTICS=CLEANED PATH=$groupRoot"
            } else {
                # Retain only this group's diagnostic files, not its generated cache.
                Remove-GateTemporaryDirectory -Path (Join-Path $groupRoot 'matplotlib') `
                    -ExpectedNamePrefix 'matplotlib'
                Write-Output "GATE_DIAGNOSTICS=RETAINED PATH=$groupRoot"
                Write-Output (
                    'GATE_DIAGNOSTICS_CLEANUP=AFTER_REVIEW ' +
                    "COMMAND=Remove-GateTemporaryDirectory -Path '$($groupRoot.Replace("'", "''"))' " +
                    "-ExpectedNamePrefix '$($TempNamePrefix.Replace("'", "''"))'"
                )
            }
        } catch {
            $cleanupFailure = $_
            $primaryFailure = if ($null -ne $groupFailure) { $groupFailure } else { $finalizationFailure }
            if ($null -ne $primaryFailure) {
                $primaryFailure.Exception.Data['gate_group_cleanup_error'] = $cleanupFailure.Exception.Message
                Write-Warning "Gate cleanup failed; original group/finalization failure is retained: $cleanupFailure" -WarningAction Continue
            } else {
                $groupSucceeded = $false
            }
        }
        # Child outcomes were already published before cleanup. Its resulting
        # retention flags describe one boundary and become visible atomically.
        if ($null -ne $Summary -and $records.Count -gt 0) {
            try {
                foreach ($stage in $Summary.Document.stages) {
                    if ($records.ContainsKey($stage.name)) {
                        try { $stage.log_retained = Test-Path -LiteralPath $records[$stage.name].LogPath }
                        catch {
                            if ($groupSucceeded) { throw }
                            Write-Warning "Gate log retention could not be inspected for $($stage.name): $_" -WarningAction Continue
                        }
                    }
                }
                Write-GateRunSummary -Summary $Summary
            } catch {
                if (-not $groupSucceeded) {
                    Write-Warning "Gate log retention could not be recorded; original group failure is retained: $_" -WarningAction Continue
                } else { throw }
            }
        }
        if ($null -ne $finalizationFailure) { throw $finalizationFailure }
        if ($null -eq $groupFailure -and $null -ne $cleanupFailure) { throw $cleanupFailure }
    }
}
