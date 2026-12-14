<#
.SYNOPSIS
Verify changed files, an owner, or the complete software repository.
.DESCRIPTION
Normal invocation plans and executes automatically. PlanOnly is optional.
-PlanOnly -PlanPath writes a same-checkout executable selection; -PlanPath
consumes it without catalog/module replanning (for CI dependency installation).
This plan records no PASS and confers no scientific or asset qualification.
#>
[CmdletBinding()]
param(
    [ValidateSet('Changed', 'Owner', 'Repository')][string]$Scope = 'Changed',
    [string[]]$Owner = @(),
    [string]$PythonExe = '',
    [string[]]$ChangedPath = @(),
    [string]$ComparisonBase = '',
    [switch]$FullScopeIfEmptyComparison,
    [switch]$FullScope,
    [switch]$PlanOnly,
    [string]$SummaryPath = '',
    [ValidateScript({ [string]$_ -eq 'auto' -or ([string]$_ -match '^\d+$' -and [int]$_ -le 32) })][string]$MaxConcurrency = '4',
    [ValidateRange(1,86400)][int]$ResourceWaitTimeoutSeconds = 1800,
    [string]$InternalStage = '',
    [Alias('PlanPath')][string]$InternalRequestPath = '',
    [string]$InternalLogPath = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$consumePlan = $InternalRequestPath -and -not $PlanOnly -and -not $InternalStage
if($consumePlan-and@(@('Scope','Owner','ChangedPath','ComparisonBase','FullScopeIfEmptyComparison','FullScope')|Where-Object{$PSBoundParameters.ContainsKey($_)}).Count){
    throw 'PlanPath execution cannot override the frozen selection.'
}
$MaxConcurrency=if($MaxConcurrency-eq'auto'){0}else{[int]$MaxConcurrency}
$repositoryScope = $Scope -eq 'Repository'
$ownerScope = $Scope -eq 'Owner'
if ($ownerScope -and -not $Owner.Count) { throw 'Owner scope requires at least one explicit Owner.' }
if (-not $ownerScope -and $Owner.Count) { throw 'Owner is only valid with Owner scope.' }
if ($repositoryScope -or $ownerScope) {
    if ($ChangedPath.Count -or $ComparisonBase -or $FullScope) { throw 'Owner/Repository scope cannot be combined with ChangedPath, ComparisonBase, or FullScope.' }
    # Repository chooses complete Static contracts below. Changed -FullScope
    # retains its existing Core/Static selection; these scopes are distinct.
    if ($repositoryScope) { $FullScope = $true }
}
if ($ComparisonBase -and ($ChangedPath.Count -or $FullScope)) { throw 'ComparisonBase cannot be combined with ChangedPath or FullScope.' }
if ($FullScopeIfEmptyComparison -and -not $ComparisonBase) { throw 'FullScopeIfEmptyComparison requires ComparisonBase.' }
. (Join-Path $PSScriptRoot '../../src/msplatform/execution/resources/require_powershell7.ps1')
. (Join-Path $PSScriptRoot 'parallel_gate_support.ps1')
. (Join-Path $PSScriptRoot 'gate_catalog_support.ps1')

$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$script:GateResourceWaitTimeoutSeconds=$ResourceWaitTimeoutSeconds
if ($InternalStage) {
    $passed = Invoke-ResolvedGateStage -RepoRoot $repoRoot -Stage $InternalStage `
        -RequestPath $InternalRequestPath -LogPath $InternalLogPath
    if ($passed) { exit 0 }
    exit 1
}

if($consumePlan){
    $resolvedPlan=Get-Content -LiteralPath $InternalRequestPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable -Depth 32
    Assert-GatePlanCheckoutState -Request $resolvedPlan -RepoRoot $repoRoot -IgnorePaths @($InternalRequestPath,$SummaryPath)
    if($PythonExe-and[IO.Path]::GetFullPath($PythonExe)-ine[IO.Path]::GetFullPath($resolvedPlan.python_exe)){
        throw 'PlanPath execution cannot change the selected Python runtime.'
    }
    $PythonExe=[string]$resolvedPlan.python_exe
    if($resolvedPlan.ContainsKey('resource_context')){
        $context=$resolvedPlan.resource_context
        foreach($entry in @(@('ResourceWaitTimeoutSeconds','wait_timeout_seconds'),@('MaxConcurrency','requested_workers'))){
            if($PSBoundParameters.ContainsKey($entry[0])-and[string](Get-Variable $entry[0] -ValueOnly)-cne[string]$context[$entry[1]]){
                throw "PlanPath execution cannot change resource context: $($entry[0])"
            }
            Set-Variable -Name $entry[0] -Value $context[$entry[1]]
        }
        $script:GateResourceWaitTimeoutSeconds=$ResourceWaitTimeoutSeconds
    }
}

if (-not $PythonExe) {
    $venvPython = Join-Path $repoRoot '.venv\Scripts\python.exe'
    if (Test-Path -LiteralPath $venvPython -PathType Leaf) { $PythonExe = $venvPython }
    else { $PythonExe = (Get-Command python -ErrorAction Stop).Source }
}
$PythonExe = [IO.Path]::GetFullPath($PythonExe)
if (-not (Test-Path -LiteralPath $PythonExe -PathType Leaf)) { throw "Python runtime missing: $PythonExe" }
$pythonVersion = (& $PythonExe -c "import sys; print(f'{sys.version_info.major}.{sys.version_info.minor}')").Trim()
if ($LASTEXITCODE -ne 0 -or $pythonVersion -ne '3.11') {
    throw "Changed-files gate requires Python 3.11, found $pythonVersion at $PythonExe"
}
$originalSimulationPython = [Environment]::GetEnvironmentVariable('SIMULATION_PYTHON_EXE', 'Process')
$gateSummary = $null
$gateFailure = $null
try {
$env:SIMULATION_PYTHON_EXE = $PythonExe
. (Join-Path $PSScriptRoot 'host_execution_lease.ps1')
$concurrencyMode = if ($MaxConcurrency -eq 0) { 'auto' } else { 'explicit' }
$requestedConcurrency=$MaxConcurrency
$MaxConcurrency = Resolve-GateConcurrency -Requested $MaxConcurrency
$resourceContext=@{wait_timeout_seconds=$ResourceWaitTimeoutSeconds;requested_workers=[int]$requestedConcurrency;resolved_workers=[int]$MaxConcurrency;logical_processors=[Environment]::ProcessorCount;runner_environment=[string]$env:RUNNER_ENVIRONMENT}

function ConvertTo-RepositoryPath {
    param([Parameter(Mandatory)][string]$Path)
    $candidate = if ([IO.Path]::IsPathRooted($Path)) { [IO.Path]::GetFullPath($Path) } else { [IO.Path]::GetFullPath((Join-Path $repoRoot $Path)) }
    $rootPrefix = $repoRoot.TrimEnd([IO.Path]::DirectorySeparatorChar) + [IO.Path]::DirectorySeparatorChar
    if (-not $candidate.StartsWith($rootPrefix, [StringComparison]::OrdinalIgnoreCase)) {
        throw "ChangedPath must be inside repository: $Path"
    }
    return $candidate.Substring($rootPrefix.Length).Replace('\', '/')
}

function Get-ChangedRepositoryPaths {
    if ($ChangedPath.Count -gt 0) {
        $script:changedPathSource = 'EXPLICIT_CHANGED_PATH'
        return @($ChangedPath | ForEach-Object { ConvertTo-RepositoryPath $_ } | Sort-Object -Unique)
    }
    $head = (& git -C $repoRoot rev-parse --verify HEAD).Trim()
    if ($LASTEXITCODE -ne 0 -or -not $head) {
        throw 'Changed-files gate cannot determine Git HEAD; pass -ChangedPath explicitly.'
    }
    $revisions = @($head)
    $untracked = ''
    $script:changedPathSource = "GIT_DIFF_BASE=HEAD:$head;UNTRACKED=git_ls_files"
    if ($ComparisonBase) {
        if ($ComparisonBase -notmatch '^[0-9a-f]{40}$' -or $ComparisonBase -match '^0+$') {
            throw 'comparison_base must be a nonzero 40-hex commit.'
        }
        $kind = & git -C $repoRoot cat-file -t $ComparisonBase 2>$null
        if ($LASTEXITCODE -ne 0 -or $kind -cne 'commit') {
            throw 'comparison_base commit is unavailable; refusing a different scope.'
        }
        $script:comparisonHead = $head
        $revisions = @($ComparisonBase, $head)
        $script:changedPathSource = "GIT_DIFF_BASE=$ComparisonBase;HEAD=$head"
    }
    $encoding = [Console]::OutputEncoding
    try {
        [Console]::OutputEncoding = [Text.UTF8Encoding]::new($false)
        $changes = (& git -C $repoRoot diff --name-status --no-renames -z @revisions --) -join "`n"
        if ($LASTEXITCODE -ne 0) { throw 'git diff for changed-files gate failed.' }
        if (-not $ComparisonBase) {
            $untracked = (& git -C $repoRoot ls-files --others --exclude-standard -z) -join "`n"
            if ($LASTEXITCODE -ne 0) { throw 'git ls-files for changed-files gate failed.' }
        }
    } finally { [Console]::OutputEncoding = $encoding }
    $changes = $changes -split [char]0
    if (($changes.Count % 2) -ne 1 -or $changes[-1]) { throw 'Invalid Git change records.' }
    for ($i=0; $i -lt $changes.Count-1; $i+=2) {
        if ($changes[$i] -cnotin @('A','M','D','T') -or -not $changes[$i+1]) {
            throw 'Git change records include an unmerged or unsupported path.'
        }
        $script:changedStatus[$changes[$i+1]] = $changes[$i]
    }
    foreach ($path in ($untracked -split [char]0 | Where-Object { $_ })) {
        if (-not $script:changedStatus.ContainsKey($path)) { $script:changedStatus[$path] = 'A' }
    }
    return @($script:changedStatus.Keys | Sort-Object)
}

function Test-AnyPath {
    param([Parameter(Mandatory)][scriptblock]$Predicate)
    return @($script:changedPaths | Where-Object $Predicate).Count -gt 0
}


function Skip-ChangedGateStage {
    param([Parameter(Mandatory)][string]$Name, [Parameter(Mandatory)][string]$Reason)
    Write-Output "GATE_STAGE=SKIP NAME=$Name REASON=$Reason"
}

function Add-ChangedStageItem {
    param(
        [Parameter(Mandatory)][string]$Name,
        [Parameter(Mandatory)][bool]$Run,
        [Parameter(Mandatory)][string]$Reason,
        [Parameter(Mandatory)][ValidateSet('stdlib', 'locked')]
        [string]$DependencyProfile,
        [string]$ResourceRole='GATE', [string]$ResourceStage=''
    )
    $stageItems[$Name] = [pscustomobject]@{
        Name = $Name
        Run = $Run
        Reason = $Reason
        DependencyProfile = $DependencyProfile
        ResourceRole = $ResourceRole
        ResourceStage = $(if($ResourceStage){$ResourceStage}else{$Name})
        Action = $null
        Command = $null
        RequiresStages = @()
    }
}

function Invoke-ChangedStageGroup {
    param([Parameter(Mandatory)][string[]]$Names)
    $items = @($Names | Where-Object { $stageItems.Contains($_) } | ForEach-Object { $stageItems[$_] })
    $request = New-ResolvedGateStageRequest -Items $items -PythonExe $PythonExe
    Invoke-IndependentGateStageGroup -Items $items `
        -StopOnFailure:(-not $repositoryScope) `
        -Summary $gateSummary `
        -MaxConcurrency $MaxConcurrency -GateScriptPath $PSCommandPath `
        -PythonExe $PythonExe `
        -ChildBaseArguments @(
            '-MaxConcurrency', [string]$MaxConcurrency,
            '-ResourceWaitTimeoutSeconds', [string]$ResourceWaitTimeoutSeconds
        ) `
        -TempNamePrefix $(if ($repositoryScope) { 'repository_gate_gate_' } else { 'changed_gate_' }) `
        -FailureMessage 'Changed-files gate stages failed' `
        -RequestPayload $request `
        -InternalRequestParameter '-InternalRequestPath' `
        -InvokeInlineStage {
            param($item)
            Invoke-RecordedGateStage -Name $item.Name -Reason $item.Reason -Summary $gateSummary -Action $item.Action -ResourceRole $item.ResourceRole -ResourceStage $item.ResourceStage
        } `
        -InvokeSkipStage {
            param($item)
            Skip-ChangedGateStage $item.Name $item.Reason
        }
}

$stageItems=[ordered]@{}
if($consumePlan){
    $selection=$resolvedPlan.selection
    $Scope=[string]$selection.scope;$Owner=@($selection.owner)
    if($Scope-notin@('Changed','Owner','Repository')){throw 'Verification plan scope is invalid.'}
    $repositoryScope=$Scope-eq'Repository';$ownerScope=$Scope-eq'Owner'
    $FullScope=[bool]$selection.full_scope;$changedPaths=@($selection.changed_paths)
    $changedPathSource=[string]$selection.input_source;$isDocumentationOnly=[bool]$selection.documentation_only
    $executionOrder=@($selection.execution_order)
    foreach($record in @($resolvedPlan.stages)+@($resolvedPlan.skipped_stages)|Sort-Object order){
        if($stageItems.Contains([string]$record.name)){throw 'Duplicate stage in verification plan.'}
        if($record.dependency_profile-notin@('stdlib','locked')){throw 'Unknown planned dependency profile.'}
        if($record.selected){Test-GateCatalogCommand -Command ([pscustomobject]$record.command) -Stage $record.name -RepoRoot $repoRoot}
        Add-ChangedStageItem -Name $record.name -Run ([bool]$record.selected) -Reason $record.reason -DependencyProfile $record.dependency_profile
        $stageItems[$record.name].Command=$record.command
        $stageItems[$record.name].RequiresStages=@($record.requires_stages)
        $resource=Get-GateResourceDeclaration -Name $record.name -Metadata $record
        $stageItems[$record.name].ResourceRole=$resource.role;$stageItems[$record.name].ResourceStage=$resource.stage
    }
    foreach($item in $stageItems.Values|Where-Object Run){
        foreach($required in $item.RequiresStages){
            if(-not$stageItems.Contains($required)-or-not$stageItems[$required].Run){throw 'Planned prerequisite was not selected.'}
        }
    }
}else{
if ($FullScope -and $ChangedPath.Count -gt 0) {
    throw 'FullScope and ChangedPath are mutually exclusive.'
}
$changedPaths = @()
$changedStatus = [Collections.Generic.Dictionary[string,string]]::new([StringComparer]::Ordinal)
if (-not ($FullScope -or $ownerScope)) {
    $changedPaths = @(Get-ChangedRepositoryPaths)
    if ($ComparisonBase -and -not $changedPaths.Count) {
        if (-not $FullScopeIfEmptyComparison) { throw 'comparison_base diff is empty; refusing a different scope.' }
        Write-Warning 'Push diff is empty; using the full gate catalog.'
        $FullScope = $true
    }
}
$routes = @(Read-GateCatalog -RepoRoot $repoRoot)
if ($ownerScope) {
    $knownOwners = @($routes | ForEach-Object { if ($null -ne $_.PSObject.Properties['owner']) { [string]$_.owner }; [string]$_.stage })
    $unknownOwners = @($Owner | Where-Object { $_ -notin $knownOwners })
    if ($unknownOwners.Count) { throw "Unsupported verification owner: $($unknownOwners -join ',')." }
}
if ($FullScope) {
    $changedPathSource = 'FULL_SCOPE'
} elseif ($ownerScope) {
    $changedPathSource = 'EXPLICIT_OWNER'
    $ownerSources = foreach ($ownerName in $Owner) {
        $ownerRoutes = @($routes | Where-Object { [string]$_.stage -eq $ownerName -or
            ($null -ne $_.PSObject.Properties['owner'] -and [string]$_.owner -eq $ownerName) })
        $declaredOwners=@($ownerRoutes|ForEach-Object{if($null-ne$_.PSObject.Properties['owner']){[string]$_.owner}}|Sort-Object -Unique)
        $sourceOwner=if($declaredOwners.Count-eq1){$declaredOwners[0]}else{$ownerName}
        # Assembly observation roots use declared paths, independent of owner spelling.
        $assemblyScopes = @($ownerRoutes | Where-Object {
            $null -ne $_.PSObject.Properties['owner_kind'] -and $_.owner_kind -eq 'assembly' -and
            $null -ne $_.PSObject.Properties['test_selection']
        } | ForEach-Object {
            ([string]$_.test_selection.scope).TrimEnd('/')
            if ($null -ne $_.PSObject.Properties['owner_input_roots']) {
                $_.owner_input_roots | ForEach-Object { ([string]$_).TrimEnd('/') }
            }
        })
        $roots = (@($sourceOwner, ('src/msplatform/components/' + $sourceOwner),
            ('tests/components/' + $sourceOwner), ('tests/assembly/' + $sourceOwner), ('tests/' + $sourceOwner)) +
            $assemblyScopes) | Sort-Object -Unique | Where-Object {
                Test-Path -LiteralPath (Join-Path $repoRoot $_) -PathType Container
            }
        foreach ($root in ($roots | Sort-Object -Unique)) {
            Get-ChildItem -LiteralPath (Join-Path $repoRoot $root) -File -Recurse | Where-Object {
                $_.Extension -in @('.py','.ps1','.m','.lua','.gem') -and $_.FullName -notmatch '[\\/]docs[\\/]history[\\/]'
            } | ForEach-Object { ConvertTo-RepositoryPath $_.FullName }
        }
        foreach ($route in $ownerRoutes) {
            foreach ($match in $route.matches) {
                if ($null -ne $match.PSObject.Properties['exact'] -and
                    (Test-Path -LiteralPath (Join-Path $repoRoot $match.exact) -PathType Leaf)) {
                    [string]$match.exact
                }
            }
        }
        $hasSpecificMatches = @($ownerRoutes | ForEach-Object {
            @($_.matches | Where-Object {
                $null -ne $_.PSObject.Properties['exact'] -or $null -ne $_.PSObject.Properties['regex']
            })
        }).Count -gt 0
        if (-not $hasSpecificMatches) {
            foreach ($route in $ownerRoutes) {
                foreach ($match in $route.matches) {
                    if ($null -ne $match.PSObject.Properties['prefix'] -and
                        (Test-Path -LiteralPath (Join-Path $repoRoot $match.prefix) -PathType Container)) {
                        Get-ChildItem -LiteralPath (Join-Path $repoRoot $match.prefix) -File -Recurse | Where-Object {
                            $_.Extension -in @('.py','.ps1','.m','.lua','.gem') -and $_.FullName -notmatch '[\\/]docs[\\/]history[\\/]'
                        } | ForEach-Object { ConvertTo-RepositoryPath $_.FullName }
                    }
                }
            }
        }
    }
    $changedPaths = @($ownerSources | Sort-Object -Unique)
}
$fullDistributionReasons = @('distribution_definition_changed', 'distribution_acceptance_driver_changed')
$distribution = $routes | Where-Object stage -eq 'installed_distribution'
if ($distribution -and -not $FullScope -and -not $ownerScope -and
    (Get-ChangedRouteReason -Route $distribution -Paths $changedPaths) -notin $fullDistributionReasons) {
    $packagePaths = @($changedPaths | Where-Object { $_ -like 'src/msplatform/*' })
    $dataPaths = @($packagePaths | Where-Object { $_ -notlike '*.py' })
    $packaged = @()
    if ($dataPaths.Count) {
        $packaged = ConvertTo-Json -InputObject $dataPaths -Compress | & $PythonExe -IBS -X utf8 -c 'import json,sys; from pathlib import Path; root=Path(sys.argv[1]); sys.path.insert(0,str(root)); from tools.repository.build_architecture_inventory import package_memberships; print(json.dumps(sorted(package_memberships(root,json.load(sys.stdin)))))' $repoRoot
        if ($LASTEXITCODE) { throw 'Cannot determine packaged data members.' }
        $packaged = @($packaged | ConvertFrom-Json)
    }
    $distribution.matches += @(($packaged + @($packagePaths | Where-Object {
        $file = Join-Path $repoRoot $_
        $_ -notlike '*/docs/*' -and ($changedStatus[$_] -in @('D','T') -or -not (Test-Path -LiteralPath $file -PathType Leaf) -or ($_ -like '*.py' -and
            ($changedStatus[$_] -ne 'M' -or
                (Select-String -Quiet -LiteralPath $file -Pattern 'importlib|pkgutil|__import__|entry_points'))))
    })) | Sort-Object -Unique | ForEach-Object { [pscustomobject]@{exact=$_; reason='installed_member_changed'} })
}
$codeExtensions = @('.py', '.ps1', '.m', '.lua', '.gem')
$hasCodeChange = $FullScope -or (Test-AnyPath {
    $codeExtensions -contains [IO.Path]::GetExtension($_).ToLowerInvariant()
})
$changedPython = @($changedPaths | Where-Object { [IO.Path]::GetExtension($_).ToLowerInvariant() -eq '.py' })
$existingPythonFiles = @(
    $changedPython |
        ForEach-Object { Join-Path $repoRoot $_ } |
        Where-Object { Test-Path -LiteralPath $_ -PathType Leaf }
)
$hasDocumentationChange = $FullScope -or (Test-AnyPath {
    Test-DocumentationPath $_
})
$isDocumentationOnly = -not $ownerScope -and -not $FullScope -and $changedPaths.Count -gt 0 -and
    (-not $distribution -or -not (Get-ChangedRouteReason -Route $distribution -Paths $changedPaths)) -and -not (Test-AnyPath {
    # The standards' rule document is also a policy change, not the prose-only fast path.
    -not (Test-DocumentationPath $_) -or $_ -eq 'docs/DEVELOPMENT_STANDARDS.md'
})
$hasStandardsChange = $FullScope -or ($changedPaths.Count -gt 0 -and -not $isDocumentationOnly)
$knownTestRoots = @(
    $routes | Where-Object { $null -ne $_.PSObject.Properties['test_selection'] } |
        ForEach-Object { @($_.test_selection.roots) }
)

$stageItems = [ordered]@{}

Add-ChangedStageItem 'repository_hygiene' (-not $repositoryScope) 'changed_scope' 'stdlib'
$narrowTextBytes = $changedPathSource -like 'GIT_DIFF_BASE=*' -and -not (Test-AnyPath {
    $_ -match '(^|/)\.gitattributes$|^tools/repository/(?:verify_repository_text_bytes\.py|verify\.ps1|gate_catalog_support\.ps1)$'
})
Add-ChangedStageItem 'repository_text_bytes' (-not $narrowTextBytes -or $changedPaths.Count -gt 0) 'checkout_text_bytes' 'stdlib'
$documentationReason = if ($hasDocumentationChange) {
    'documentation_or_project_docs_changed'
} else {
    'no_documentation_path_changed'
}
Add-ChangedStageItem 'documentation' $hasDocumentationChange `
    $documentationReason 'stdlib'
$developmentReason = if ($hasCodeChange) {
    'source_code_changed'
} elseif ($hasStandardsChange) {
    'configuration_or_unknown_path_changed'
} else {
    'no_source_code_path_changed'
}
Add-ChangedStageItem 'development_standards' $hasStandardsChange `
    $developmentReason 'stdlib'
if ($FullScope) {
    Add-ChangedStageItem 'ruff_changed_python' $true 'full_scope' 'locked'
} elseif ($existingPythonFiles.Count -gt 0) {
    Add-ChangedStageItem 'ruff_changed_python' $true `
        'existing_python_source_changed' 'locked'
} elseif ($changedPython.Count -gt 0) {
    Add-ChangedStageItem 'ruff_changed_python' $false `
        'only_deleted_python_paths_changed' 'locked'
} else {
    Add-ChangedStageItem 'ruff_changed_python' $false `
        'no_python_path_changed' 'locked'
}

$partitionParents = @{}
$partialPartitionParents = @{}
$selectedPowerShellSubsetParents = @{}
function Test-CompletePartitionOwnerCommand {
    param($Route, $Command, $TestSelection, [string]$RepoRoot)
    if ($null -eq $Route.PSObject.Properties['repository_gate_partition'] -or
        $Command.runner -notin @('powershell','python')) { return $false }
    $complete = if ($null -ne $Route.PSObject.Properties['repository_gate_command']) {
        $Route.repository_gate_command
    } else { $Route.command }
    if ($Command.runner -eq 'python') {
        if ($complete.runner -ne 'python') { return $false }
        if ($null -ne $TestSelection -and $TestSelection.CompleteOwner) { return $true }
        return (ConvertTo-Json -InputObject @($Command.arguments) -Compress) -ceq
            (ConvertTo-Json -InputObject @($complete.arguments) -Compress)
    }
    if ($Command.runner -ne $complete.runner -or $Command.script -ne $complete.script) { return $false }
    # ChangedTestModules augments the complete owner discovery. Other command
    # differences matter: Changed Core checks must not become Repository Static checks.
    $moduleParameter = if ($null -ne $Route.test_selection.PSObject.Properties['module_parameter']) {
        [string]$Route.test_selection.module_parameter
    } else { '' }
    if ($moduleParameter -and
        $moduleParameter -ceq [string]$Route.repository_gate_partition.parameter -and
        $null -ne $Command.parameters.PSObject.Properties[$moduleParameter]) {
        # The partition parameter executes a replacement module set. Compare
        # its actual union, not just the surrounding owner command shape.
        $selectedModules = @($Command.parameters.$moduleParameter | Sort-Object -Unique)
        $completeModules = @(Get-GateRepositoryTestPartitions -Route $Route -RepoRoot $RepoRoot |
            ForEach-Object { $_.modules } | Sort-Object -Unique)
        if (($selectedModules -join '|') -cne ($completeModules -join '|')) { return $false }
    }
    $actualNames = @($Command.parameters.PSObject.Properties.Name | Where-Object { $_ -ne $moduleParameter } | Sort-Object)
    $completeNames = @($complete.parameters.PSObject.Properties.Name | Where-Object { $_ -ne 'PreflightOnly' } | Sort-Object)
    if (($actualNames -join '|') -cne ($completeNames -join '|')) { return $false }
    foreach ($parameter in $completeNames) {
        if ((ConvertTo-Json -InputObject $Command.parameters.$parameter -Depth 8 -Compress) -cne
            (ConvertTo-Json -InputObject $complete.parameters.$parameter -Depth 8 -Compress)) { return $false }
    }
    return $true
}
function Test-SelectedPowerShellSubsetCommand {
    # Only the existing declared replacement parameter may bypass augmentation.
    param($Route, $Command, $TestSelection)
    if ($Command.runner -ne 'powershell' -or $null -eq $TestSelection -or $TestSelection.CompleteOwner -or
        $null -eq $Route.PSObject.Properties['repository_gate_partition'] -or
        $null -eq $Route.PSObject.Properties['partition_preflight'] -or [bool]$Route.partition_preflight) { return $false }
    $replacement = [string]$Route.repository_gate_partition.parameter
    if ([string]$Route.test_selection.module_parameter -cne $replacement -or
        $null -eq $Command.parameters.PSObject.Properties[$replacement]) { return $false }
    return -not ($null -ne $Command.parameters.PSObject.Properties['PreflightOnly'] -and $Command.parameters.PreflightOnly)
}
function Get-SelectedPartialTestPartitions {
    # Five minutes is the existing complex-software reference, not a timeout.
    # Selection and complete-owner coverage are unchanged by this cost heuristic.
    param($Route, $Command, $TestSelection, [string]$RepoRoot, [int]$Concurrency, [bool]$SharedPreflight = $false)
    if ($Concurrency -lt 2 -or $env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN -or
        $Command.runner -notin @('python','powershell') -or $null -eq $TestSelection -or $TestSelection.CompleteOwner -or
        $null -eq $Route.PSObject.Properties['repository_gate_partition']) { return @() }
    if ($Command.runner -eq 'python') {
        $arguments = @($Command.arguments)
        if ($arguments.Count -lt 3 -or $arguments[0] -cne '-m' -or
            $arguments[1] -notin @('unittest', 'tools.repository.gate_unittest')) { return @() }
        $actualModules = @($arguments | Select-Object -Skip 2)
    } else {
        if (-not $SharedPreflight -or -not (Test-SelectedPowerShellSubsetCommand $Route $Command $TestSelection)) { return @() }
        $replacement = [string]$Route.repository_gate_partition.parameter
        $actualModules = @($Command.parameters.$replacement)
    }
    $modules = @($TestSelection.Modules)
    $actual = @($actualModules | ForEach-Object { $_.Replace('/','.') -replace '\.py$','' })
    $expected = @($modules | ForEach-Object { $_.Replace('/','.') -replace '\.py$','' })
    if ($actual.Count -ne $expected.Count -or
        (($actual | Sort-Object -Unique) -join '|') -cne (($expected | Sort-Object -Unique) -join '|')) { return @() }
    if ($null -eq $Route.repository_gate_partition.PSObject.Properties['measured_seconds']) { return @() }
    $weights = $Route.repository_gate_partition.measured_seconds
    $serialSeconds = [double]0
    foreach ($module in $expected) {
        $name = ($module -split '\.')[-1]
        $property = $weights.PSObject.Properties[$name]
        # Unknown runtime is a scheduling estimate, not missing test coverage.
        # Use the same declared fallback as the existing repository partitioner.
        $seconds = if ($null -eq $property) {
            [double]$Route.repository_gate_partition.default_seconds
        } else { [double]$property.Value }
        if ($seconds -le 0 -or [double]::IsNaN($seconds) -or [double]::IsInfinity($seconds)) { return @() }
        $serialSeconds += $seconds
    }
    if ($serialSeconds -lt 300) { return @() }
    $parts = @(Get-GateRepositoryTestPartitions -Route $Route -RepoRoot $RepoRoot -Modules $modules)
    if ($parts.Count -lt 2) { return @() }
    $workers = @(@(for ($index = 0; $index -lt $Concurrency; $index++) {
        [pscustomobject]@{ index = $index; seconds = [double]0 }
    }))
    foreach ($part in $parts) {
        $worker = $workers | Sort-Object seconds, index | Select-Object -First 1
        $worker.seconds += $part.seconds
    }
    if (($workers | Measure-Object seconds -Maximum).Maximum -ge $serialSeconds) { return @() }
    return $parts
}
foreach ($route in $routes) {
    $name = [string]$route.stage
    $hasTestSelection = $null -ne $route.PSObject.Properties['test_selection']
    $ownerChangedPaths = @()
    $reason = if ($ownerScope) {
        if ([string]$route.stage -in $Owner -or
            ($null -ne $route.PSObject.Properties['owner'] -and [string]$route.owner -in $Owner)) { 'explicit_owner' } else { '' }
    } elseif ($FullScope) {
        'full_scope'
    } elseif ($hasTestSelection) {
        $routeMatch = Get-ChangedRouteReason -Route $route -Paths $changedPaths -CollectPaths
        $ownerChangedPaths = $routeMatch.Paths
        $routeMatch.Reason
    } else {
        Get-ChangedRouteReason -Route $route -Paths $changedPaths
    }
    if ($reason) {
        $command = if (($repositoryScope -or $ownerScope -or
            ($name -eq 'installed_distribution' -and ($FullScope -or $reason -in $fullDistributionReasons))) -and
            $null -ne $route.PSObject.Properties['repository_gate_command']) {
            $route.repository_gate_command
        } else { $route.command }
        # FullScope selects the complete owner contract. Its preflight is
        # separated below only when the existing catalog partitions apply.
        if (($FullScope -or $ownerScope) -and $command.runner -eq 'powershell' -and $null -ne $route.PSObject.Properties['repository_gate_partition']) {
            $command = $command | ConvertTo-Json -Depth 32 | ConvertFrom-Json -Depth 32
            $command.parameters.PSObject.Properties.Remove('PreflightOnly')
        }
        $testSelection = if ($hasTestSelection) {
            Get-GateChangedTests -Route $route -ChangedPaths $ownerChangedPaths `
                -KnownTestRoots $knownTestRoots -RepoRoot $repoRoot -PythonExe $PythonExe `
                -ConsumerRoutes $routes -FullScope:($FullScope -or $ownerScope)
        }
        $preserveCommand = $hasTestSelection -and
            $null -ne $route.test_selection.PSObject.Properties['preserve_command'] -and
            [bool]$route.test_selection.preserve_command
        if ($null -ne $testSelection -and
            ($preserveCommand -or -not $testSelection.OnlyTestModules) -and
            $null -ne $route.test_selection.PSObject.Properties['module_parameter']) {
            # The project gate merges this list with its own Core modules.  A
            # source change still executes the original project contract gate.
            $command = $command | ConvertTo-Json -Depth 32 | ConvertFrom-Json -Depth 32
            $moduleName = [string]$route.test_selection.module_parameter
            $testModules = @($testSelection.Modules | ForEach-Object {
                $_.Substring(0, $_.Length - 3).Replace('/', '.')
            })
            $command.parameters | Add-Member -NotePropertyName $moduleName -NotePropertyValue $testModules
            $reason = $testSelection.Reason
        }
        elseif ($null -ne $testSelection -and ($testSelection.OnlyTestModules -or
            ($testSelection.Expanded -and $command.runner -eq 'python'))) {
            $testModules = @($testSelection.Modules)
            $command = [pscustomobject]@{
                runner = 'python'; arguments = @('-m', 'unittest') + $testModules
                python_path_roots = @('.') + @($route.test_selection.roots)
            }
            $reason = $testSelection.Reason
        } elseif ($null -ne $testSelection -and $testSelection.Expanded) {
            $reason = $testSelection.Reason
        }
        if (-not $FullScope -and -not $ownerScope -and
            (Test-SelectedPowerShellSubsetCommand $route $command $testSelection)) {
            $selectedPowerShellSubsetParents[$name] = $true
        }
        $partitions = @()
        if (($null -eq $testSelection -or -not $testSelection.OnlyTestModules) -and
            (Test-CompletePartitionOwnerCommand -Route $route -Command $command -TestSelection $testSelection -RepoRoot $repoRoot)) {
            $partitionArguments = @{Route=$route;RepoRoot=$repoRoot}
            if ($null -ne $testSelection -and ($testSelection.CompleteOwner -or
                ($command.runner -eq 'powershell' -and ($FullScope -or $ownerScope)))) {
                $partitionArguments.Modules = @($testSelection.Modules)
            }
            $partitions = @(Get-GateRepositoryTestPartitions @partitionArguments)
            $command = $(if ($null -ne $route.PSObject.Properties['repository_gate_command']) {
                $route.repository_gate_command
            } else { $route.command }) | ConvertTo-Json -Depth 32 | ConvertFrom-Json -Depth 32
        }
        if (-not $partitions.Count -and -not $FullScope -and -not $ownerScope) {
            $partitions = @(Get-SelectedPartialTestPartitions -Route $route -Command $command `
                -TestSelection $testSelection -RepoRoot $repoRoot -Concurrency $MaxConcurrency `
                -SharedPreflight $stageItems['ruff_changed_python'].Run)
            if ($partitions.Count) { $partialPartitionParents[$name] = $true }
        }
        $partialPartitions = $partialPartitionParents.ContainsKey($name)
        $command = ConvertTo-GateExecutionCommand -Command $command
        Add-ChangedStageItem $name $true $reason `
            $(if ($null -ne $testSelection) { $testSelection.DependencyProfile } else { [string]$route.dependency_profile })
        $stageItems[$name].Command = $command
        $resource=Get-GateResourceDeclaration -Name $name -Metadata $route
        $stageItems[$name].ResourceRole=$resource.role;$stageItems[$name].ResourceStage=$resource.stage
        if ($partitions.Count -and (($partialPartitions -and $command.runner -eq 'python') -or
            ($null -ne $route.PSObject.Properties['partition_preflight'] -and -not [bool]$route.partition_preflight))) {
            # A partial Python parent is the selected tests, not the original
            # PowerShell preflight. Its children execute that set exactly once.
            # Other owners retire preflight only through their declared policy.
            $stageItems[$name].Run = $false
            $stageItems[$name].Reason = if ($partialPartitions) {
                if ($command.runner -eq 'python') {'selected_partial_python_tests_partitioned'} else {'selected_partial_powershell_tests_partitioned'}
            }
                elseif ($command.runner -eq 'python') {'owner_tests_partitioned_without_parent_process'} else {'tests_partitioned_without_duplicate_ruff_preflight'}
        }
        foreach ($partition in $partitions) {
            $partName = '{0}__tests_{1:D2}' -f $name, ([int]$partition.index + 1)
            if ($command.runner -eq 'python') {
                $partCommand = [pscustomobject]@{runner='python';
                    arguments=@('-m','unittest')+@($partition.modules);
                    python_path_roots=@($(if ($partialPartitions) {$command.python_path_roots} else {@('.') + @($route.test_selection.roots)}))}
            } else {
                $partCommand = $(if ($partialPartitions) {$command} else {$route.repository_gate_command}) |
                    ConvertTo-Json -Depth 32 | ConvertFrom-Json -Depth 32
                if (-not $partialPartitions) {
                    $partCommand.parameters.PSObject.Properties.Remove('PreflightOnly')
                    $partCommand.parameters | Add-Member -NotePropertyName 'PreflightValidated' -NotePropertyValue $true
                }
                $partCommand.parameters | Add-Member -NotePropertyName ([string]$route.repository_gate_partition.parameter) `
                    -NotePropertyValue @($partition.modules) -Force
            }
            $partCommand = ConvertTo-GateExecutionCommand -Command $partCommand
            $partReason = if ($partialPartitions) {
                if ($command.runner -eq 'python') {'selected_partial_python_test_partition'} else {'selected_partial_powershell_test_partition'}
            } else {'complete_owner_test_partition'}
            $partProfile = if ($partialPartitions) {$stageItems[$name].DependencyProfile} else {[string]$route.dependency_profile}
            Add-ChangedStageItem $partName $true $partReason $partProfile
            $stageItems[$partName].Command = $partCommand
            $partitionResource=Get-GateResourceDeclaration -Name $partName -Metadata $route
            $stageItems[$partName].ResourceRole=$partitionResource.role;$stageItems[$partName].ResourceStage=$partitionResource.stage
            $partitionParents[$partName] = $name
        }
    } else {
        Add-ChangedStageItem $name $false 'no_route_match' `
            ([string]$route.dependency_profile)
    }
}

$prerequisitesAdded = $true
while ($prerequisitesAdded) {
    $prerequisitesAdded = $false
    foreach ($route in $routes) {
        if ((-not $stageItems[[string]$route.stage].Run -and
            -not $partialPartitionParents.ContainsKey([string]$route.stage)) -or
            $null -eq $route.PSObject.Properties['requires_stages']) { continue }
        foreach ($requiredName in @($route.requires_stages)) {
            if ($stageItems[[string]$requiredName].Run) { continue }
            $required = $routes | Where-Object stage -eq $requiredName | Select-Object -First 1
            $command = if (($repositoryScope -or $ownerScope) -and
                $null -ne $required.PSObject.Properties['repository_gate_command']) {
                $required.repository_gate_command
            } else { $required.command }
            $command = ConvertTo-GateExecutionCommand -Command $command
            Add-ChangedStageItem ([string]$requiredName) $true ('required_by_' + $route.stage) `
                ([string]$required.dependency_profile)
            $stageItems[[string]$requiredName].Command = $command
            $prerequisitesAdded = $true
        }
    }
}

$ownerContractConsumers = @($routes | Where-Object {
    $null -ne $_.PSObject.Properties['uses_owner_contracts'] -and $_.uses_owner_contracts -and
    $stageItems[[string]$_.stage].Run -and $stageItems[[string]$_.stage].Command.runner -eq 'powershell'
} | ForEach-Object { [string]$_.stage })
if ($ownerContractConsumers.Count) {
    $ownerContractRoute = $routes | Where-Object stage -eq 'owner_contracts' | Select-Object -First 1
    if (-not $stageItems['owner_contracts'].Run) {
        $command = ConvertTo-GateExecutionCommand -Command $ownerContractRoute.command
        Add-ChangedStageItem 'owner_contracts' $true 'selected_owner_contract_prerequisite' 'locked'
        $stageItems['owner_contracts'].Command = $command
    }
    foreach ($name in $ownerContractConsumers) {
        $stageItems[$name].Command.parameters | Add-Member -NotePropertyName OwnerContractsPrevalidated -NotePropertyValue $true -Force
    }
}

foreach ($route in $routes) {
    $item = $stageItems[[string]$route.stage]
    if (-not $item.Run -and -not $partialPartitionParents.ContainsKey([string]$route.stage)) { continue }
    $requiredStages = if (
        $null -ne $route.PSObject.Properties['requires_stages']
    ) {
        @($route.requires_stages)
    } else {
        @()
    }
    $item.RequiresStages = $requiredStages
    if ([string]$route.stage -in $ownerContractConsumers) {
        $item.RequiresStages = @($requiredStages + 'owner_contracts' | Sort-Object -Unique)
    }
    foreach ($requiredStage in $requiredStages) {
        if (-not $stageItems[[string]$requiredStage].Run) {
            throw "Selected gate stage is missing prerequisite: $($route.stage) -> $requiredStage"
        }
    }
}
foreach ($partName in $partitionParents.Keys) {
    $parent = $partitionParents[$partName]
    $stageItems[$partName].RequiresStages = $(if ($stageItems[$parent].Run) { @($parent) }
        elseif ($partialPartitionParents.ContainsKey($parent)) { @($stageItems[$parent].RequiresStages) }
        else { @() })
}

if (Test-AssemblyContractsCoveredByIntegration -Items $stageItems -Routes $routes -PartitionParents $partitionParents -RepoRoot $repoRoot) {
    $stageItems['assembly_contracts'].Run = $false
    $stageItems['assembly_contracts'].Reason = 'executed_in_instrument_assembly'
}

# The vector comparison test needs only src/, not the OA wrapper's extra
# test roots. Share it only when the compiled OA source suite actually owns it.
$comparison = $stageItems['static_field_comparison_tests']
$oaOwner = 'orthogonal_accelerator__single_reflection_tof_static'
$vectorTest = 'tests.components.single_reflection_oa_tof_mass_analyzer.analysis.test_compare_vector_field_samples'
if ($null -ne $comparison -and $comparison.Run -and
    (Test-GateItemUnittestCommand $comparison) -and $vectorTest -cin $comparison.Command.arguments -and
    @($stageItems.Values | Where-Object {
        $item = $_
        if (-not $item.Run -or ($item.Name -cne $oaOwner -and $partitionParents[$item.Name] -cne $oaOwner) -or
            $item.DependencyProfile -cne $comparison.DependencyProfile -or $item.ResourceRole -cne $comparison.ResourceRole) { return $false }
        if (Test-GateItemUnittestCommand $item) {
            return $vectorTest -cin @($item.Command.arguments | Select-Object -Skip 2 | ForEach-Object {
                $_.Replace('/', '.') -creplace '\.py$', ''
            })
        }
        return $item.Command.runner -ceq 'powershell' -and $item.Command.script -ceq 'tools/repository/oatof_verify.ps1' -and
            $null -ne $item.Command.parameters.PSObject.Properties['SelectedTestModules'] -and
            $vectorTest -cin $item.Command.parameters.SelectedTestModules
    }).Count) {
    $comparison.Command.arguments = @($comparison.Command.arguments | Where-Object { $_ -cne $vectorTest })
}

# Logical analysis routes remain independently selected. Execute their short
# unittest modules together, keeping stdlib-only work out of locked batches.
foreach ($profile in @('stdlib', 'locked')) {
    $members = @($routes | Where-Object {
        $null -ne $_.PSObject.Properties['execution_batch'] -and $_.execution_batch -eq 'analysis' -and
        $stageItems[[string]$_.stage].Run -and $stageItems[[string]$_.stage].DependencyProfile -eq $profile
    } | ForEach-Object { $stageItems[[string]$_.stage] })
    if ($members.Count -lt 2) { continue }
    $modules = @($members | ForEach-Object { @($_.Command.arguments | Select-Object -Skip 2) } | Sort-Object -Unique)
    $command = [pscustomobject]@{ runner='python'; arguments=@('-m', 'tools.repository.gate_unittest') + $modules }
    $name = 'analysis_' + $profile + '_tests'
    Add-ChangedStageItem $name $true ('analysis_routes:' + (($members | ForEach-Object Name) -join ',')) $profile
    $stageItems[$name].Command = $command
    $stageItems[$name].RequiresStages = @($members | ForEach-Object { @($_.RequiresStages) } | Sort-Object -Unique)
    foreach ($member in $members) { $member.Run = $false; $member.Reason = 'executed_in_' + $name }
}


$stageItems['repository_hygiene'].Command = @{
    runner = 'powershell'; script = 'tools/repository/verify_repository_hygiene.ps1'
}
$stageItems['repository_text_bytes'].Command = @{
    runner = 'python'; arguments = @('tools/repository/verify_repository_text_bytes.py') + $(if ($narrowTextBytes) {
        @($changedPaths | ForEach-Object { '--path'; $_ })
    } else { @() })
}
$stageItems['documentation'].Command = @{
    runner = 'powershell'; script = 'tools/repository/verify_documentation.ps1'
    parameters = @{ StructureOnly = (-not $repositoryScope); PythonExe = $PythonExe }
}
if (-not $FullScope) { $stageItems['documentation'].Command.parameters['ChangedPath'] = @($changedPaths) }
$stageItems['development_standards'].Command = @{
    runner = 'python'; arguments = @('tools/repository/verify_development_standards.py') + $(if (-not $FullScope) {
        @($changedPaths | ForEach-Object { '--path'; $_ })
    } else { @() })
}
$ownerRuffPaths = @($routes | Where-Object {
    $null -ne $_.PSObject.Properties['parent_ruff_paths'] -and $stageItems[[string]$_.stage].Run -and
    $stageItems[[string]$_.stage].Command.runner -eq 'powershell'
} | ForEach-Object { @($_.parent_ruff_paths) })
if ($ownerRuffPaths.Count) {
    $stageItems['ruff_changed_python'].Run = $true
    $stageItems['ruff_changed_python'].Reason = 'selected_owner_lint_responsibilities'
}
# A selected PowerShell subset may share only a genuinely selected central Ruff.
# Without it, one replacement-wrapper batch retains its own existing preflight.
if ($stageItems['ruff_changed_python'].Run) {
    foreach ($item in $stageItems.Values | Where-Object { $_.Run -and $null -ne $_.Command }) {
        $parent = if ($partitionParents.ContainsKey($item.Name)) {$partitionParents[$item.Name]} else {$item.Name}
        if (-not $selectedPowerShellSubsetParents.ContainsKey($parent)) { continue }
        $item.Command.parameters | Add-Member -NotePropertyName PreflightValidated -NotePropertyValue $true -Force
        $item.RequiresStages = @(@($item.RequiresStages) + @('ruff_changed_python') | Sort-Object -Unique)
    }
}
if (-not $repositoryScope -and $stageItems.Contains('installed_distribution') -and $stageItems['installed_distribution'].Run) {
    $stageItems['installed_distribution'].RequiresStages = @(
        @('development_standards', 'ruff_changed_python') | Where-Object { $stageItems[$_].Run })
}
$stageItems['ruff_changed_python'].Command = @{
    runner = 'python'
    arguments = @('-m', 'ruff', 'check') + $(if ($FullScope) {
        @('src', 'tests', 'tools')
    } else { @($existingPythonFiles + $ownerRuffPaths | Sort-Object -Unique) })
}
foreach ($item in $stageItems.Values) {
    if ($null -eq $item.Command) { continue }
    if ($item.Command.runner -eq 'powershell' -and
        $null -ne $item.Command.PSObject.Properties['parameters']) {
        foreach ($property in $item.Command.parameters.PSObject.Properties) {
            if ($property.Value -is [string]) {
                $property.Value = $property.Value.Replace('{python}', $PythonExe)
            }
        }
    } elseif ($item.Command.runner -eq 'python') {
        $item.Command.arguments = @($item.Command.arguments | ForEach-Object {
            ([string]$_).Replace('{python}', $PythonExe)
        })
    }
}


$priorityStages = @(
    'development_standards',
    'ruff_changed_python',
    'owner_contracts',
    'rf_multipole_generated_publications'
)
$partitionPriority = @($routes | ForEach-Object {
    $parent = [string]$_.stage
    $children = @($partitionParents.Keys | Where-Object { $partitionParents[$_] -eq $parent } | Sort-Object)
    if ($children.Count) { $parent; $children }
})
$priorityStages += $partitionPriority
$remainingStages = @(
    $stageItems.Keys |
        Where-Object {
            $_ -notin $priorityStages -and $_ -notin @('repository_hygiene', 'repository_text_bytes', 'documentation')
        }
)
# Short checks are offered first; catalog prerequisites govern readiness.
$executionOrder=@($priorityStages+$remainingStages|Where-Object{$stageItems.Contains($_)})
}
# Both normal and consumed plans execute exactly their compiled command data.
$catalogCommandInvoker=(Get-Command Invoke-GateCatalogCommand -CommandType Function).ScriptBlock
foreach($item in $stageItems.Values){
    if($null-eq$item.Command){continue}
    $plannedCommand=$item.Command|ConvertTo-Json -Depth 32|ConvertFrom-Json -Depth 32
    $item.Command=$plannedCommand
    $item.Action={& $catalogCommandInvoker -Command $plannedCommand -RepoRoot $repoRoot -PythonExe $PythonExe}.GetNewClosure()
}

if ($ComparisonBase) {
    $comparisonCheckout = Get-GatePlanCheckoutState -RepoRoot $repoRoot `
        -Paths @(Get-GatePlanSourcePaths -Items @($stageItems.Values) -ChangedPaths $changedPaths) `
        -IgnorePaths @($InternalRequestPath,$SummaryPath)
    if ($comparisonCheckout.head -cne $comparisonHead -or $comparisonCheckout.dirty_paths.Count) {
        throw 'ComparisonBase requires an unchanged, clean Git checkout.'
    }
}
Write-Output "CHANGED_GATE_INPUT_SOURCE=$changedPathSource"
Write-Output "SOFTWARE_GATE_SCOPE=$Scope FULL_CHANGED_SCOPE=$([bool]($FullScope -and -not $repositoryScope))"
Write-Output "CHANGED_GATE_INPUTS=COUNT=$($changedPaths.Count) PATHS=$($changedPaths -join ',')"
Write-Output (
    "GATE_CONCURRENCY=$MaxConcurrency MODE=$concurrencyMode RESOURCE_WAIT_TIMEOUT_SECONDS=$ResourceWaitTimeoutSeconds " +
    "LOGICAL_PROCESSORS=$([Environment]::ProcessorCount)"
)

if ($PlanOnly) {
    $selectedStages = @(
        $stageItems.Values | Where-Object { $_.Run } |
            ForEach-Object { $_.Name }
    )
    $effectiveStageNames = if ($isDocumentationOnly) {
        @('repository_hygiene', 'repository_text_bytes', 'documentation')
    } else { $selectedStages }
    $dependencyProfile = if (@(
            $effectiveStageNames | ForEach-Object { $stageItems[$_] } | Where-Object {
                $_.DependencyProfile -eq 'locked'
            }
        ).Count -gt 0) {
        'locked'
    } else {
        'stdlib'
    }
    if ($InternalRequestPath) {
        $selection=@{scope=$Scope;owner=@($Owner);full_scope=[bool]$FullScope;changed_paths=@($changedPaths);
            input_source=$changedPathSource;changed_status=$changedStatus;documentation_only=[bool]$isDocumentationOnly;execution_order=@($executionOrder);dependency_profile=$dependencyProfile}
        $request=New-ResolvedGateStageRequest -Items @($stageItems.Values) -PythonExe $PythonExe -Selection $selection
        $request.resource_context=$resourceContext
        $request.source_paths=@(Get-GatePlanSourcePaths -Items @($stageItems.Values) -ChangedPaths $changedPaths)
        $request.checkout=if ($ComparisonBase) { $comparisonCheckout } else {
            Get-GatePlanCheckoutState -RepoRoot $repoRoot -Paths $request.source_paths -IgnorePaths @($InternalRequestPath,$SummaryPath)
        }
        $planPath=[IO.Path]::GetFullPath($InternalRequestPath)
        [IO.Directory]::CreateDirectory((Split-Path -Parent $planPath))|Out-Null
        Write-GateRunSummary -Summary @{Path=$planPath;Document=$request}
    }
    $executionMode = if ($repositoryScope) { 'REPOSITORY' } elseif ($ownerScope) { 'OWNER' } elseif ($isDocumentationOnly) {
        'DOCUMENTATION_ONLY'
    } else {
        'FULL_CHANGED_SCOPE'
    }
    $effectiveStages = $effectiveStageNames -join ','
    Write-Output (
        "CHANGED_GATE_PLAN=PASS DEPENDENCY_PROFILE=$dependencyProfile " +
        "EXECUTION_MODE=$executionMode " +
        "EFFECTIVE_STAGES=$effectiveStages " +
        "SELECTED_STAGES=$($selectedStages -join ',')"
    )
    return
}

$env:PYTHONDONTWRITEBYTECODE = '1'
$env:RUFF_NO_CACHE = 'true'
$summaryItems = if ($isDocumentationOnly) {
    @('repository_hygiene', 'repository_text_bytes', 'documentation') |
        ForEach-Object { $stageItems[$_] }
} else { @($stageItems.Values) }
$gateSummary = New-GateRunSummary -Items @($summaryItems) -GateName 'software_verification' `
    -PythonExe $PythonExe -RepoRoot $repoRoot -SummaryPath $SummaryPath
$gateSummary.Document.resource_context=$resourceContext
$gateSummary.Document.scope=$Scope;$gateSummary.Document.owner=@($Owner)
$gateSummary.Document.full_changed_scope=[bool]($FullScope-and-not$repositoryScope)
$gateSummary.Document.planned_request=$(if($consumePlan){[IO.Path]::GetFullPath($InternalRequestPath)}else{$null})
$gateSummary.Document.checkout = if ($consumePlan) { $resolvedPlan.checkout } elseif ($ComparisonBase) { $comparisonCheckout } else {
    Get-GatePlanCheckoutState -RepoRoot $repoRoot `
        -Paths @(Get-GatePlanSourcePaths -Items @($stageItems.Values) -ChangedPaths $changedPaths) `
        -IgnorePaths @($SummaryPath)
}
Write-GateRunSummary -Summary $gateSummary
# Documentation enumerates the repository before test stages can create scratch fixtures.
foreach ($name in @('repository_hygiene', 'repository_text_bytes', 'documentation')) {
    $item = $stageItems[$name]
    if (-not $item.Run) {
        if ($name -eq 'documentation') { Skip-ChangedGateStage $name $item.Reason }
        continue
    }
    try { Invoke-RecordedGateStage -Name $name -Reason $item.Reason -Summary $gateSummary -Action $item.Action }
    catch {
        if (-not $repositoryScope -or $_.Exception -is [Management.Automation.PipelineStoppedException]) { throw }
        if ($null -eq $gateFailure) { $gateFailure = $_ }
    }
}

if ($isDocumentationOnly) {
    Write-Output 'CHANGED_GATE_FAST_PATH=DOCUMENTATION_ONLY'
    Write-Output "SOFTWARE_VERIFICATION=PASS SCOPE=$Scope PYTHON=$pythonVersion CHANGED_PATHS=$($changedPaths.Count)"
    return
}

Invoke-ChangedStageGroup $executionOrder
if ($null -ne $gateFailure) { throw $gateFailure }

Write-Output "SOFTWARE_VERIFICATION=PASS SCOPE=$Scope OWNERS=$($Owner -join ',') PYTHON=$pythonVersion FULL_CHANGED_SCOPE=$([bool]($FullScope-and-not$repositoryScope))"
} catch {
    $gateFailure = $_
    throw
} finally {
    try {
        Complete-GateRunSummary -Summary $gateSummary -Failure $gateFailure
    } finally {
        [Environment]::SetEnvironmentVariable('SIMULATION_PYTHON_EXE', $originalSimulationPython, 'Process')
    }
}
