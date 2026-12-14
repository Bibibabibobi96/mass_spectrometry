Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function New-ResolvedGateStageRequest {
    <# Same-invocation executable selection, not completed-test evidence. #>
    param([Parameter(Mandatory)][object[]]$Items, [Parameter(Mandatory)][string]$PythonExe,
        [Collections.IDictionary]$Selection=$null)
    $index=0
    $records=@($Items | ForEach-Object {
        $item=$_
        $record=@{name=$item.Name;reason=$item.Reason;command=$item.Command;order=$index;
            dependency_profile=$item.DependencyProfile;requires_stages=@($item.RequiresStages|Where-Object{$_});selected=[bool]$item.Run}
        $resource=Get-GateResourceDeclaration -Name $item.Name -Metadata $item
        $record.resource_role=$resource.role;$record.resource_stage=$resource.stage
        $index++
        $record
    })
    $request=@{python_exe=$PythonExe;stages=@($records|Where-Object{$_.selected-and$null-ne$_.command})}
    if($null-ne$Selection){
        $request.schema_version=1;$request.role='software_verification_plan';$request.selection=$Selection
        $request.skipped_stages=@($records|Where-Object{-not$_.selected})
    }
    return $request
}

function Get-GatePlanCheckoutState {
    <# Git owns clean source identity. Dirty/no-Git inputs use metadata only;
       ignored environments and solver payloads are never read or hashed. #>
    param([Parameter(Mandatory)][string]$RepoRoot,[string[]]$Paths=@(),[string[]]$IgnorePaths=@())
    $root=[IO.Path]::GetFullPath($RepoRoot)
    $head=$null;$dirty=@()
    if(Test-Path -LiteralPath (Join-Path $root '.git')){
        $head=(& git -C $root rev-parse --verify HEAD).Trim()
        if($LASTEXITCODE-ne0){throw 'Cannot resolve verification checkout HEAD.'}
        $encoding=[Console]::OutputEncoding
        try {
            [Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
            $changed=(& git -C $root diff --name-only --no-renames -z HEAD)-join "`n"
            if($LASTEXITCODE-ne0){throw 'Cannot read verification checkout changes.'}
            $listing=(& git -C $root ls-files -t -z --cached --others --exclude-standard)-join "`n"
            if($LASTEXITCODE-ne0){throw 'Cannot read verification checkout index and additions.'}
        } finally { [Console]::OutputEncoding=$encoding }
        $tracked=[Collections.Generic.HashSet[string]]::new([StringComparer]::InvariantCultureIgnoreCase)
        $dirty=@(
            $changed -split [char]0 | Where-Object { $_ }
            foreach ($entry in ($listing -split [char]0)) {
                if (-not $entry) { continue }
                if ($entry.StartsWith('? ')) { $entry.Substring(2) }
                else { [void]$tracked.Add($entry.Substring(2)) }
            }
        )
        $dirty=@($dirty | Sort-Object -Unique)
    }
    $ignored=@($IgnorePaths|Where-Object{$_}|ForEach-Object{[IO.Path]::GetFullPath($_)})
    $dirty=@($dirty|Where-Object{[IO.Path]::GetFullPath((Join-Path $root $_))-notin$ignored})
    $dirtySet=[Collections.Generic.HashSet[string]]::new([string[]]$dirty,[StringComparer]::InvariantCultureIgnoreCase)
    $files=[ordered]@{}
    $candidates=@($Paths+$dirty|Where-Object{$_}|Sort-Object -Unique)
    foreach($relative in $candidates){
        $path=if([IO.Path]::IsPathRooted($relative)){[IO.Path]::GetFullPath($relative)}else{[IO.Path]::GetFullPath((Join-Path $root $relative))}
        if($path-in$ignored-or-not$path.StartsWith($root.TrimEnd('\')+'\',[StringComparison]::OrdinalIgnoreCase)){continue}
        if ($null -ne $head) {
            $key=[IO.Path]::GetRelativePath($root,$path).Replace('\','/')
            # An unchanged tracked path was already proven by Git; avoid inspecting it again.
            if ($tracked.Contains($key) -and -not $dirtySet.Contains($key)) { continue }
        }
        if(Test-Path -LiteralPath $path -PathType Container){
            if($null-ne$head){continue}
            $members=@(Get-ChildItem -LiteralPath $path -Recurse -File|Where-Object{
                $_.Extension-in@('.py','.ps1','.m','.lua','.gem','.json','.yml')-and
                $_.FullName-notmatch '[\\/](?:\.venv|__pycache__|artifacts)[\\/]'
            }|ForEach-Object{$_.FullName})
        }else{$members=@($path)}
        foreach($member in $members|Sort-Object -Unique){
            if($member-in$ignored){continue}
            $key=[IO.Path]::GetRelativePath($root,$member).Replace('\','/')
            $info=Get-Item -LiteralPath $member -ErrorAction SilentlyContinue
            $files[$key]=if($null-ne$info){@{exists=$true;bytes=$info.Length;modified_utc_ticks=$info.LastWriteTimeUtc.Ticks}}else{@{exists=$false}}
        }
    }
    return @{repository=$root;head=$head;dirty_paths=$dirty;files=$files}
}

function Get-GatePlanSourcePaths {
    param([Parameter(Mandatory)][object[]]$Items,[string[]]$ChangedPaths=@())
    $paths=@(
        'tools/repository/verify.ps1','tools/repository/gate_catalog.json','tools/repository/gate_catalog_support.ps1','tools/repository/parallel_gate_support.ps1'
        $ChangedPaths
        foreach($item in $Items|Where-Object{$_.Run-and$null-ne$_.Command}){
            if($item.Command.runner-eq'powershell'){
                [string]$item.Command.script
                $parameters = ([pscustomobject]$item.Command).PSObject.Properties['parameters']
                $arguments = @(if ($null -ne $parameters) { ([pscustomobject]$parameters.Value).PSObject.Properties.Value })
            }else{$arguments=@($item.Command.arguments)}
            foreach($value in $arguments){
                if($value-isnot[string]-or$value.StartsWith('-')){continue}
                if($value.Contains('/')-or$value.EndsWith('.py')){$value}
                elseif($value-match '^msplatform\.[A-Za-z0-9_.]+$'){'src/'+$value.Replace('.','/')+'.py'}
                elseif($value-match '^(?:common|projects|integrations)\.[A-Za-z0-9_.]+$'){$value.Replace('.','/')+'.py'}
            }
        }
    )
    return @($paths|Sort-Object -Unique)
}

function Assert-GatePlanCheckoutState {
    param([Parameter(Mandatory)]$Request,[Parameter(Mandatory)][string]$RepoRoot,[string[]]$IgnorePaths=@())
    if($Request.schema_version-ne1-or$Request.role-cne'software_verification_plan') {throw 'Unsupported software verification plan.'}
    $saved=$Request.checkout
    if([IO.Path]::GetFullPath([string]$saved.repository)-ine[IO.Path]::GetFullPath($RepoRoot)){throw 'Verification plan belongs to another checkout.'}
    $current=Get-GatePlanCheckoutState -RepoRoot $RepoRoot -Paths @($Request.source_paths) -IgnorePaths $IgnorePaths
    if($saved.head-cne$current.head-or(@($saved.dirty_paths)-join"`n")-cne(@($current.dirty_paths)-join"`n")){
        throw 'Verification checkout changed; create a new plan.'
    }
    foreach($key in @($saved.files.Keys)+@($current.files.Keys)|Sort-Object -Unique){
        if(-not$saved.files.Contains($key)-or-not$current.files.Contains($key)){throw 'Verification selection inputs changed; create a new plan.'}
        foreach($field in @('exists','bytes','modified_utc_ticks')){
            if($saved.files[$key][$field]-ne$current.files[$key][$field]){throw "Verification input changed: $key; create a new plan."}
        }
    }
}

function Invoke-ResolvedGateStage {
    <# Children run one resolved stage; catalog, modules and prerequisites were
       planned once by their parent. This is not a stored PASS or reuse cache. #>
    param([Parameter(Mandatory)][string]$RepoRoot, [Parameter(Mandatory)][string]$Stage,
        [AllowEmptyString()][string]$RequestPath, [AllowEmptyString()][string]$LogPath)
    if (-not $RequestPath -or -not (Test-Path -LiteralPath $RequestPath -PathType Leaf)) {
        throw 'InternalRequestPath is required for an internal gate stage.'
    }
    $request = Get-Content -Raw -LiteralPath $RequestPath | ConvertFrom-Json -Depth 32
    $selected = @($request.stages | Where-Object { $_.name -ceq $Stage })
    if ($selected.Count -ne 1 -or -not $LogPath) {
        throw 'Internal request must contain exactly one matching planned stage and a log path.'
    }
    $planned = $selected[0]
    if($null-ne$planned.PSObject.Properties['selected']-and-not$planned.selected){throw 'Internal stage was not selected.'}
    $resource=Get-GateResourceDeclaration -Name $Stage -Metadata $planned
    $python = [string]$request.python_exe
    Test-GateCatalogCommand -Command $planned.command -Stage $Stage -RepoRoot $RepoRoot
    $priorRuntime = [Environment]::GetEnvironmentVariable('SIMULATION_PYTHON_EXE', 'Process')
    try {
        $env:SIMULATION_PYTHON_EXE = $python
        . (Join-Path $PSScriptRoot 'host_execution_lease.ps1')
        return Invoke-LoggedGateStage -Name $Stage -LogPath $LogPath -Action {
            Invoke-RecordedGateStage -Name $Stage -Reason $planned.reason -ResourceRole $resource.role -ResourceStage $resource.stage -Action {
                Invoke-GateCatalogCommand -Command $planned.command -RepoRoot $RepoRoot -PythonExe $python
            }
        }
    } finally {
        [Environment]::SetEnvironmentVariable('SIMULATION_PYTHON_EXE', $priorRuntime, 'Process')
    }
}

function Test-GateCatalogCommand {
    param(
        [Parameter(Mandatory)]$Command,
        [Parameter(Mandatory)][string]$Stage,
        [Parameter(Mandatory)][string]$RepoRoot
    )
    if ([string]$Command.runner -notin @('python', 'powershell')) {
        throw "Unsupported gate catalog runner: $Stage"
    }
    if ($Command.runner -eq 'python' -and @($Command.arguments).Count -ge 2 -and
        $Command.arguments[0] -eq '-m' -and $Command.arguments[1] -eq 'unittest') {
        throw "Gate tests must use tools.repository.gate_unittest: $Stage"
    }
    if ($Command.runner -eq 'powershell') {
        $scriptPath = [string]$Command.script
        if (-not $scriptPath) {
            throw "PowerShell gate catalog command is missing its script: $Stage"
        }
        if (-not (Test-Path -LiteralPath (Join-Path $RepoRoot $scriptPath) -PathType Leaf)) {
            throw "Gate catalog script missing: $scriptPath"
        }
    }
}

function Assert-GateOwnerAttribution {
    param([Parameter(Mandatory)][object[]]$Routes, [Parameter(Mandatory)][string]$RepoRoot)
    if (@($Routes | Where-Object { $null -ne $_.PSObject.Properties['project_id'] }).Count) {
        throw 'Gate catalog project_id is retired; use typed owner attribution.'
    }
    $typed = @($Routes | Where-Object {
        $null -ne $_.PSObject.Properties['owner_kind'] -or $null -ne $_.PSObject.Properties['owner_components']
    })
    if (-not $typed.Count) { return }
    $authorization = @($typed | Select-Object owner_kind, owner, owner_components)
    $python = $env:SIMULATION_PYTHON_EXE
    if (-not $python) { $python = (Get-Command python -ErrorAction Stop).Source }
    $validate = @'
import json
from pathlib import Path
import sys
sys.path.insert(0, str(Path(sys.argv[1]) / "src"))
from msplatform.assembly.identity import assembly_name
from msplatform.components.registry import component_descriptor
from msplatform.contracts.machine_contracts import ContractError

def is_component(value):
    if not isinstance(value, str):
        return False
    try:
        return component_descriptor(value).component_id == value
    except ContractError:
        return False

owners = set()
for route in json.load(sys.stdin):
    owner = route["owner"]
    kind = route["owner_kind"]
    members = route["owner_components"]
    valid = (kind == "component" and members is None and is_component(owner)
             or kind == "assembly" and isinstance(members, list) and len(members) >= 2
             and all(is_component(part) for part in members)
             and owner == assembly_name(members))
    if not valid or owner in owners:
        sys.exit(f"Gate catalog has invalid or duplicate typed owner attribution: {owner}")
    owners.add(owner)
'@
    ConvertTo-Json -InputObject $authorization -Depth 4 -Compress | & $python -I -S -c $validate $RepoRoot
    if ($LASTEXITCODE -ne 0) { throw 'Gate catalog typed owner attribution differs.' }
}

function Read-GateCatalog {
    param([Parameter(Mandatory)][string]$RepoRoot)
    if(-not(Get-Command Get-GateResourceDeclaration -ErrorAction SilentlyContinue)){. (Join-Path $PSScriptRoot 'parallel_gate_support.ps1')}
    $catalogPath = Join-Path $PSScriptRoot 'gate_catalog.json'
    if (-not (Test-Path -LiteralPath $catalogPath -PathType Leaf)) {
        throw "Repository gate catalog missing: $catalogPath"
    }
    $contract = Get-Content -Raw -LiteralPath $catalogPath |
        ConvertFrom-Json -Depth 32
    if ($contract.schema_version -ne 2 -or
        $contract.role -ne 'repository_gate_catalog') {
        throw 'Repository gate catalog has an unsupported identity.'
    }
    $routes = @($contract.routes)
    if ($routes.Count -eq 0) {
        throw 'Repository gate catalog must contain routes.'
    }
    $stageNames = @($routes | ForEach-Object { [string]$_.stage })
    if (@($stageNames | Where-Object { -not $_ }).Count -gt 0 -or
        @($stageNames | Sort-Object -Unique).Count -ne $stageNames.Count) {
        throw 'Repository gate catalog stage names must be present and unique.'
    }

    # Exact domain ownership stays in this catalog. Exclude those known
    # specialized contracts from the conservative directory fallback; unknown
    # contracts and shared lifecycle/validator semantics still expand normally.
    $ownedContracts = @($routes | ForEach-Object { @($_.matches) } | Where-Object {
        $_.reason -eq 'owned_domain_schema_changed'
    } | ForEach-Object { [string]$_.exact } | Sort-Object -Unique)
    # Existing owner-only resources need no unrelated backend fallback.
    # A missing leaf (including a deletion) retains the broad safety net.
    $ownedComsolResources = @($routes | ForEach-Object { @($_.matches) } | Where-Object {
        $_.reason -eq 'owned_comsol_resource_changed' -and
        $null -ne $_.PSObject.Properties['exact'] -and
        (Test-Path -LiteralPath (Join-Path $RepoRoot $_.exact) -PathType Leaf)
    } | ForEach-Object { [regex]::Escape([string]$_.exact) } | Sort-Object -Unique)
    foreach ($route in $routes) {
        foreach ($match in @($route.matches)) {
            if ($ownedComsolResources.Count -and $null -ne $match.PSObject.Properties['regex'] -and
                $match.reason -in @('comsol_backend_dependency_changed', 'comsol_backend_direct_dependency_changed')) {
                $match.regex = '^(?!(?:' + ($ownedComsolResources -join '|') + ')$)(?:' + $match.regex + ')'
            }
            if ($null -ne $match.PSObject.Properties['regex'] -and
                (([string]$match.regex).StartsWith('^tools/repository/contracts/') -or
                 ([string]$match.regex).StartsWith('^src/msplatform/contracts/')) -and $ownedContracts.Count) {
                $excluded = ($ownedContracts | ForEach-Object { [regex]::Escape($_) }) -join '|'
                $match.regex = '^(?!(?:' + $excluded + ')$)' + ([string]$match.regex).Substring(1)
            }
        }
        $stage = [string]$route.stage
        if ($null -ne $route.PSObject.Properties['owner_input_roots']) {
            if ($null -eq $route.PSObject.Properties['owner_kind'] -or $route.owner_kind -ne 'assembly' -or
                $route.owner_input_roots -isnot [array] -or -not @($route.owner_input_roots).Count) {
                throw "Gate catalog owner observation roots require a typed Assembly: $stage"
            }
            foreach ($path in $route.owner_input_roots) {
                if ($path -isnot [string] -or $path -notmatch '^[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_.-]+)*/$' -or
                    $path -match '(^|/)\.\.?(/|$)' -or
                    -not (Test-Path -LiteralPath (Join-Path $RepoRoot $path) -PathType Container)) {
                    throw "Gate catalog owner observation root is invalid: $stage -> $path"
                }
            }
        }
        $null=Get-GateResourceDeclaration -Name $stage -Metadata $route
        if ([string]$route.dependency_profile -notin @('stdlib', 'locked')) {
            throw "Gate catalog dependency profile is invalid: $stage"
        }
        if ($null -ne $route.PSObject.Properties['runtime_dependencies_path']) {
            $inventoryPath = Join-Path $RepoRoot ([string]$route.runtime_dependencies_path)
            if (-not (Test-Path -LiteralPath $inventoryPath -PathType Leaf)) {
                throw "Gate runtime dependency inventory missing: $inventoryPath"
            }
            $inventory = Get-Content -Raw -LiteralPath $inventoryPath |
                ConvertFrom-Json -Depth 32
            if ($inventory.schema_version -ne 4 -or
                $inventory.role -ne 'runtime_dependencies' -or
                @($inventory.providers).Count -eq 0) {
                throw "Unsupported gate runtime dependency inventory: $inventoryPath"
            }
            $dependencyPaths = [Collections.Generic.List[string]]::new()
            $dependencyPaths.Add([string]$route.runtime_dependencies_path)
            $packageMatches = [Collections.Generic.List[object]]::new()
            foreach ($provider in $inventory.providers) {
                if (-not (@($provider.files).Count + @($provider.python_packages).Count + @($provider.python_modules).Count)) {
                    throw "Gate runtime dependency provider has no declarations: $inventoryPath"
                }
                foreach ($file in @($provider.files) + @($provider.python_modules)) {
                    $sourcePath = [string]$file.source_repo_path
                    if (-not $sourcePath -or [IO.Path]::IsPathRooted($sourcePath) -or
                        $sourcePath -match '(^|/)\.\.?(/|$)' -or
                        -not (Test-Path -LiteralPath (Join-Path $RepoRoot $sourcePath) -PathType Leaf)) {
                        throw "Gate runtime dependency source missing or invalid: $sourcePath"
                    }
                    $dependencyPaths.Add($sourcePath)
                }
                foreach ($package in $provider.python_packages) {
                    $sourcePath = [string]$package.source_repo_path
                    if (-not $sourcePath -or [IO.Path]::IsPathRooted($sourcePath) -or
                        $sourcePath -match '(^|/)\.\.?(/|$)' -or
                        -not (Test-Path -LiteralPath (Join-Path $RepoRoot $sourcePath) -PathType Container)) {
                        throw "Gate runtime dependency package missing or invalid: $sourcePath"
                    }
                    # The distribution root describes delivery. Assembly consumers
                    # are selected by the catalog. Scoped packages still expand.
                    $suffixes = @('\.py')
                    if ($sourcePath.TrimEnd('/') -eq 'src/msplatform') { $suffixes = @('(?<=/)__init__\.py') }
                    if ($package.PSObject.Properties['resource_suffixes']) {
                        $suffixes += @(foreach ($suffix in $package.resource_suffixes) {
                            [regex]::Escape([string]$suffix)
                        })
                    }
                    $extensionPattern = '(?:' + ($suffixes -join '|') + ')$'
                    $packageMatches.Add([pscustomobject]@{
                        regex = '^' + [regex]::Escape($sourcePath.TrimEnd('/') + '/') +
                            '(?!(?:[^/]+/)*(?:tests|test_support|testing_support|history|generated|__pycache__|assets|artifacts|vendor|third_party|third-party|\.git|\.venv)/)' +
                            '(?!(?:[^/]+/)*test_[^/]*\.py$)(?!.*_test\.py$).*' + $extensionPattern
                        reason = 'declared_runtime_dependency_changed'
                    })
                }
                # Parent initializers affect package/namespace import semantics,
                # including when the changed initializer was added or deleted.
                foreach ($selection in @($provider.python_packages) + @($provider.python_modules)) {
                    $parent = [IO.Path]::GetDirectoryName([string]$selection.source_repo_path)
                    while ($parent) {
                        $dependencyPaths.Add(($parent.Replace('\','/') + '/__init__.py'))
                        $parent = [IO.Path]::GetDirectoryName($parent)
                    }
                }
            }
            # A delivery inventory and its declared test consumers are separate positive inputs.
            $consumerMatches = @(if ($route.PSObject.Properties['test_selection'] -and $route.test_selection.PSObject.Properties['dependencies']) {
                $route.test_selection.dependencies | ForEach-Object { $_.matches }
            })
            $route.matches = @($route.matches) + $consumerMatches + @($packageMatches.ToArray()) + @(
                foreach ($sourcePath in $dependencyPaths | Sort-Object -Unique) {
                    [pscustomobject]@{
                        exact = $sourcePath
                        reason = 'declared_runtime_dependency_changed'
                    }
                }
            )
        }
        if (@($route.matches).Count -eq 0) {
            throw "Gate catalog route has no path matches: $stage"
        }
        foreach ($match in @($route.matches)) {
            $matchKinds = @(
                @('exact', 'prefix', 'regex') | Where-Object {
                    $null -ne $match.PSObject.Properties[$_]
                }
            )
            if ($matchKinds.Count -ne 1 -or -not [string]$match.reason) {
                throw "Gate catalog match must define one matcher and a reason: $stage"
            }
        }
        Test-GateCatalogCommand -Command $route.command -Stage $stage `
            -RepoRoot $RepoRoot
        if ($null -ne $route.PSObject.Properties['test_selection']) {
            $selection = $route.test_selection
            if (@($selection.roots).Count -eq 0) {
                throw "Gate test owner requires discovery roots: $stage"
            }
            foreach ($root in @($selection.roots)) {
                if ([IO.Path]::IsPathRooted([string]$root) -or
                    [string]$root -match '(^|/)\.\.(/|$)' -or
                    -not ([string]$root).EndsWith('/') -or
                    -not (Test-Path -LiteralPath (Join-Path $RepoRoot $root) -PathType Container)) {
                    throw "Invalid gate test discovery root: $stage -> $root"
                }
            }
        }
        if($null-ne$route.PSObject.Properties['test_selection']-and$null-ne$route.test_selection.PSObject.Properties['exclude_modules']){
            foreach($excluded in @($route.test_selection.exclude_modules)){
                if([IO.Path]::IsPathRooted($excluded)-or$excluded-match'(^|/)\.\.(/|$)'-or$excluded-notmatch'/test_[^/]+\.py$'){
                    throw 'Gate excluded module must be an exact repository test path.'
                }
            }
        }
        if ($null -ne $route.PSObject.Properties['repository_gate_command']) {
            Test-GateCatalogCommand `
                -Command $route.repository_gate_command `
                -Stage $stage -RepoRoot $RepoRoot
        }
        if ($null -ne $route.PSObject.Properties['repository_gate_partition']) {
            $partition = $route.repository_gate_partition
            $completeCommand = if ($null -ne $route.PSObject.Properties['repository_gate_command']) {
                $route.repository_gate_command
            } else { $route.command }
            $validRunner = if ($completeCommand.runner -eq 'powershell') {
                $null -ne $route.PSObject.Properties['repository_gate_command'] -and
                $null -ne $partition.PSObject.Properties['parameter'] -and
                [string]$partition.parameter -match '^[A-Za-z][A-Za-z0-9]*$'
            } else {
                $arguments = @($completeCommand.arguments)
                $null -ne $route.PSObject.Properties['test_selection'] -and
                $null -ne $route.test_selection.PSObject.Properties['scope'] -and
                $arguments.Count -eq 7 -and $arguments[0] -eq '-m' -and
                $arguments[1] -ceq 'tools.repository.gate_unittest' -and $arguments[2] -eq 'discover' -and
                $arguments[3] -eq '-s' -and ([string]$arguments[4]).TrimEnd('/') -ceq ([string]$route.test_selection.scope).TrimEnd('/') -and
                $arguments[5] -eq '-p' -and $arguments[6] -eq 'test_*.py' -and
                $null -ne $route.PSObject.Properties['partition_preflight'] -and -not [bool]$route.partition_preflight
            }
            if (-not $validRunner -or
                $null -eq $route.PSObject.Properties['test_selection'] -or
                $null -eq $route.test_selection.PSObject.Properties['scope'] -or
                [int]$partition.count -lt 2 -or [int]$partition.count -gt 8 -or
                ([double]$partition.default_seconds -le 0 -or -not [double]::IsFinite([double]$partition.default_seconds))) {
                throw "Invalid repository gate test partition: $stage"
            }
            $scope = [string]$route.test_selection.scope
            if ([IO.Path]::IsPathRooted($scope) -or $scope -match '(^|/)\.\.(/|$)' -or
                -not $scope.EndsWith('/') -or -not (Test-Path -LiteralPath (Join-Path $RepoRoot $scope) -PathType Container)) {
                throw "Invalid repository gate partition scope: $stage -> $scope"
            }
        }
        $requiredStages = if (
            $null -ne $route.PSObject.Properties['requires_stages']
        ) {
            @($route.requires_stages)
        } else {
            @()
        }
        foreach ($requiredStage in $requiredStages) {
            if ([string]$requiredStage -notin $stageNames -or
                [array]::IndexOf($stageNames, [string]$requiredStage) -ge
                [array]::IndexOf($stageNames, $stage)) {
                throw "Gate catalog prerequisite must name an earlier stage: $stage"
            }
        }

    }

    Assert-GateOwnerAttribution -Routes $routes -RepoRoot $RepoRoot

    $integrationGate = Join-Path $RepoRoot 'tools/repository/verify_integration.ps1'
    $discoveredIntegrationGates = @(
        if (Test-Path -LiteralPath $integrationGate -PathType Leaf) {
            'tools/repository/verify_integration.ps1'
        }
    )
    $routedIntegrationGates = @(
        $routes | Where-Object {
            $scriptPath = if (
                $null -ne $_.command.PSObject.Properties['script']
            ) {
                [string]$_.command.script
            } else {
                ''
            }
            $scriptPath.Replace('\', '/') -ceq 'tools/repository/verify_integration.ps1'
        } | ForEach-Object {
            ([string]$_.command.script).Replace('\', '/')
        } | Sort-Object
    )
    if (($discoveredIntegrationGates -join "`n") -cne
        ($routedIntegrationGates -join "`n")) {
        throw 'Gate catalog integration routes do not match discovered integration gates.'
    }
    return $routes
}

function Get-GateChangedTests {
    param(
        [Parameter(Mandatory)]$Route,
        [Parameter(Mandatory)][AllowEmptyCollection()][string[]]$ChangedPaths,
        [Parameter(Mandatory)][AllowEmptyCollection()][string[]]$KnownTestRoots,
        [Parameter(Mandatory)][string]$RepoRoot,
        [string]$PythonExe,
        [object[]]$ConsumerRoutes = @(),
        [Collections.IDictionary]$ChangedStatus = @{},
        [switch]$FullScope
    )
    if ($null -eq $Route.PSObject.Properties['test_selection']) { return $null }
    $selection = $Route.test_selection
    $roots = @($selection.roots)
    $mappedPaths = @()
    $mappedModules = @()
    $mappedProfiles = @()
    if (-not $FullScope -and $null -ne $selection.PSObject.Properties['dependencies']) {
        # Deleted authorities need the full-owner fallback, not stale mappings.
        $existing = @($ChangedPaths | Where-Object {
            Test-Path -LiteralPath (Join-Path $RepoRoot $_) -PathType Leaf
        })
        foreach ($dependency in $selection.dependencies) {
            $matched = (Get-ChangedRouteReason -Route $dependency -Paths $existing -CollectPaths).Paths
            if (-not $matched.Count) { continue }
            # Supplemental checks do not establish complete consumer coverage.
            if ($null -eq $dependency.PSObject.Properties['additive'] -or
                -not [bool]$dependency.additive) { $mappedPaths += $matched }
            $mappedModules += @($dependency.modules)
            $mappedProfiles += [string]$dependency.dependency_profile
        }
    }
    if (-not $FullScope -and $PythonExe -and $Route.stage -ceq 'machine_contracts') {
        $sources = @($ChangedPaths | Where-Object {
            $_ -cmatch '^src/msplatform/.+\.py$' -and
            (Test-Path -LiteralPath (Join-Path $RepoRoot $_) -PathType Leaf)
        })
        if ($sources.Count) {
            Push-Location -LiteralPath $RepoRoot
            try {
                $consumers = @{sources=$sources; roots=$roots} | ConvertTo-Json -Compress |
                    & $PythonExe -B -X utf8 -m tools.repository.build_architecture_inventory --direct-test-consumers
                if ($LASTEXITCODE -ne 0) { throw 'Cannot resolve direct Python test consumers.' }
            } finally { Pop-Location }
            $consumers = $consumers | ConvertFrom-Json -AsHashtable
            $mappedPaths += @($consumers.Keys)
            $mappedModules += @($consumers.Values | ForEach-Object { $_ })
            if ($consumers.Count) { $mappedProfiles += 'locked' }
        }
        # A concrete dependency in another selected owner is not an unknown
        # machine input. Foundation tests supplement that owner's consumers.
        $unowned = @($ChangedPaths | Where-Object {
            $_ -notin $mappedPaths -and $_ -clike 'src/msplatform/*' -and
            (Test-Path -LiteralPath (Join-Path $RepoRoot $_) -PathType Leaf)
        })
        foreach ($ownerRoute in $ConsumerRoutes) {
            if (-not $unowned.Count) { break }
            if ($ownerRoute.stage -ceq $Route.stage) { continue }
            $ownedCandidates = (Get-ChangedRouteReason -Route $ownerRoute -Paths $unowned -CollectPaths).Paths
            if (-not $ownedCandidates.Count) { continue }
            if ($null -ne $ownerRoute.PSObject.Properties['test_selection'] -and
                $null -ne $ownerRoute.test_selection.PSObject.Properties['dependencies']) {
                foreach ($dependency in $ownerRoute.test_selection.dependencies) {
                    if ($null -ne $dependency.PSObject.Properties['additive'] -and $dependency.additive) { continue }
                    $mappedPaths += (Get-ChangedRouteReason -Route $dependency -Paths $ownedCandidates -CollectPaths).Paths
                }
            } elseif ($ownerRoute.command.runner -ceq 'python') {
                $operands = @($ownerRoute.command.arguments)
                if ($operands.Count -gt 2 -and $operands[0] -ceq '-m' -and
                    $operands[1] -ceq 'tools.repository.gate_unittest' -and
                    -not @($operands[2..($operands.Count-1)] | Where-Object { $_ -notmatch '^tests[./]' }).Count) {
                    $exact = @($ownerRoute.matches | Where-Object { $null -ne $_.PSObject.Properties['exact'] } |
                        ForEach-Object { [string]$_.exact })
                    $mappedPaths += @($ownedCandidates | Where-Object { $_ -in $exact })
                }
            }
            $unowned = @($unowned | Where-Object { $_ -notin $mappedPaths })
        }
    }
    $related = @($ChangedPaths | Where-Object {
        $path = $_
        if ($path -in $mappedPaths) { return $false }
        @($roots | Where-Object { $path.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0 -or
        ($null -ne $selection.PSObject.Properties['support_paths'] -and @(
            $selection.support_paths | Where-Object {
                $supportPath = [string]$_
                if ($supportPath.EndsWith('/')) {
                    $path.StartsWith($supportPath, [StringComparison]::OrdinalIgnoreCase)
                } else {
                    $path.Equals($supportPath, [StringComparison]::OrdinalIgnoreCase)
                }
            }
        ).Count -gt 0) -or
        ($null -ne $selection.PSObject.Properties['scope'] -and
            $path.StartsWith([string]$selection.scope, [StringComparison]::OrdinalIgnoreCase) -and
            @($KnownTestRoots | Where-Object {
                $path.StartsWith($_, [StringComparison]::OrdinalIgnoreCase)
            }).Count -eq 0)
    })
    $unmappedProduction = @($ChangedPaths | Where-Object {
        $_ -notin $mappedPaths -and $_ -notin $related -and -not (Test-DocumentationPath $_)
    })
    # An augmentation is added to the original owner command. Unknown source
    # must not discard its explicit changed tests, or turn it into a subset.
    $augmentsOwner = $null -ne $selection.PSObject.Properties['module_parameter'] -and
        [string]$selection.module_parameter -ceq 'ChangedTestModules'
    if ($augmentsOwner -and $null -ne $Route.PSObject.Properties['repository_gate_partition']) {
        $partition = $Route.repository_gate_partition
        $augmentsOwner = [string]$selection.module_parameter -cne [string]$partition.parameter
    }
    # A complete partitioned owner must replace Core for changed source identity.
    # An existing explicit path without a Git status does not establish an addition.
    $ownerFallback = -not $FullScope -and $augmentsOwner -and $Route.command.runner -ceq 'powershell' -and
        $null -ne $Route.PSObject.Properties['repository_gate_partition'] -and
        $null -ne $Route.PSObject.Properties['repository_gate_command'] -and
        $Route.repository_gate_command.parameters.PSObject.Properties.Match('PreflightOnly').Value -eq $true -and
        @($ChangedPaths | Where-Object {
            $_ -notin $related -and -not (Test-DocumentationPath $_) -and (
                $ChangedStatus[$_] -in @('D','T') -or ($_ -in $unmappedProduction -and (
                    $ChangedStatus[$_] -eq 'A' -or
                    -not (Test-Path -LiteralPath (Join-Path $RepoRoot $_) -PathType Leaf))))
        }).Count -gt 0
    $FullScope = $FullScope -or $ownerFallback
    $excluded = @(if ($null -ne $selection.PSObject.Properties['exclude_modules']) { $selection.exclude_modules })
    $explicitFallback = $false
    if (-not $FullScope -and $unmappedProduction.Count -gt 0 -and -not $augmentsOwner) {
        # A plain discovery fallback cannot see explicitly mapped consumers
        # outside its roots. Include them even when another input is unknown.
        $explicitFallback = ($excluded.Count -gt 0 -or $mappedModules.Count -gt 0) -and
            [string]$Route.command.runner -eq 'python'
        if (-not $explicitFallback) { return $null }
    }
    if ($FullScope) { $related = @($roots | ForEach-Object { $_ + '__init__.py' }) }
    if (-not $explicitFallback -and $related.Count -eq 0 -and $mappedModules.Count -eq 0) { return $null }
    $modules = @(foreach ($candidate in $related) {
        if ($candidate -match '/test_[^/]+\.py$' -and
            @($roots | Where-Object { $candidate.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0 -and
            (Test-Path -LiteralPath (Join-Path $RepoRoot $candidate) -PathType Leaf)) {
            $candidate
        }
    })
    $expanded = $explicitFallback -or $FullScope -or $modules.Count -ne $related.Count
    # A complete explicit Python roster is not an instruction to discover the root.
    if ($expanded -and $null -ne $Route.PSObject.Properties['command'] -and
        $Route.command.runner -ceq 'python' -and -not ($mappedModules.Count -or $excluded.Count)) {
        $arguments = @($Route.command.arguments)
        if ($arguments.Count -gt 2 -and ($arguments[0..1] -join '|') -cin @('-m|unittest','-m|tools.repository.gate_unittest') -and
            -not @($arguments[2..($arguments.Count-1)] | Where-Object {
                $_ -cnotmatch '^tests(?:[./][A-Za-z_][A-Za-z0-9_]*)*[./]test_[A-Za-z0-9_]+(?:\.py)?$'
            }).Count) { return $null }
    }
    if ($expanded) {
        $discoveryRoots = @($roots)
        if (-not $explicitFallback -and $null -ne $selection.PSObject.Properties['scope'] -and ($FullScope -or @($related | Where-Object {
            $path = $_
            @($KnownTestRoots | Where-Object {
                $path.StartsWith($_, [StringComparison]::OrdinalIgnoreCase)
            }).Count -eq 0
        }).Count -gt 0)) {
            if ($roots.Count -eq 1) { $discoveryRoots += [string]$selection.scope }
            else { $discoveryRoots += @($selection.roots) }
        }
        $modules = @(
            foreach ($root in ($discoveryRoots | Sort-Object -Unique)) {
                $rootPath = Join-Path $RepoRoot $root
                if (-not (Test-Path -LiteralPath $rootPath -PathType Container)) { continue }
                Get-ChildItem -LiteralPath $rootPath -Filter 'test_*.py' -File -Recurse |
                    ForEach-Object { $_.FullName.Substring($RepoRoot.Length + 1).Replace('\', '/') } |
                    Where-Object {
                        $path = $_
                        # Shared fixtures expand each registered owner once;
                        # the scope fallback additionally owns only new roots.
                        @($roots | Where-Object { $path.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count -gt 0 -or
                        @($KnownTestRoots | Where-Object { $path.StartsWith($_, [StringComparison]::OrdinalIgnoreCase) }).Count -eq 0
                    }
            }
        )
    }
    $supplement = @()
    if ($ownerFallback) {
        # The complete owner's roster excludes registered consumers in other roots.
        # A removed authority can still have surviving, explicit consumers.
        $missing = @($unmappedProduction | Where-Object {
            -not (Test-Path -LiteralPath (Join-Path $RepoRoot $_) -PathType Leaf)
        })
        if ($missing.Count -and $null -ne $selection.PSObject.Properties['dependencies']) {
            foreach ($dependency in $selection.dependencies) {
                if (Get-ChangedRouteReason -Route $dependency -Paths $missing) { $mappedModules += @($dependency.modules) }
            }
        }
        $supplement = @($mappedModules | Where-Object { $_ -notin $modules -and $_ -notin $excluded } | Sort-Object -Unique)
        $mappedModules = @()
    }
    return [pscustomobject]@{
        Modules = @($modules + $mappedModules | Where-Object {$_-notin$excluded} | Sort-Object -Unique)
        AugmentsOwner = $augmentsOwner
        SupplementalModules = $supplement
        OwnerFallback = $ownerFallback
        Expanded = -not $explicitFallback -and ($expanded -or $mappedModules.Count -gt 0)
        # Expanded can cover only a project's selected roots. Equality with
        # the sole declared scope proves that every scope member was included.
        CompleteOwner = $ownerFallback -or (-not $explicitFallback -and $expanded -and $roots.Count -eq 1 -and
            $null -ne $selection.PSObject.Properties['scope'] -and
            ([string]$roots[0]).TrimEnd('/') -ceq ([string]$selection.scope).TrimEnd('/'))
        OnlyTestModules = $explicitFallback -or (-not $expanded -and $related.Count -eq $ChangedPaths.Count)
        DependencyProfile = if (-not $explicitFallback -and $related.Count -eq 0 -and $mappedProfiles.Count -gt 0 -and
            'locked' -notin $mappedProfiles) { 'stdlib' } else { [string]$Route.dependency_profile }
        Reason = if ($ownerFallback) { 'complete_owner_for_changed_source_identity' }
            elseif ($FullScope) { 'full_scope_test_owner_discovery' }
            elseif ($explicitFallback -and $excluded.Count) { 'explicit_discovery_preserves_native_exclusions' }
            elseif ($explicitFallback) { 'explicit_discovery_with_mapped_consumers' }
            elseif ($unmappedProduction.Count -gt 0) { 'changed_tests_augment_original_owner_for_unmapped_source' }
            elseif ($mappedModules.Count -gt 0 -and $related.Count -eq 0) { 'declared_owner_module_dependencies' }
            elseif ($expanded) { 'test_owner_discovery_for_deleted_support_or_unknown_path' }
            else { 'changed_test_modules' }
    }
}

function Test-AssemblyContractsCoveredByIntegration {
    param($Items, $Routes, $PartitionParents, [string]$RepoRoot)
    $assembly = $Items['assembly_contracts']
    if ($null -eq $assembly -or -not $assembly.Run -or $assembly.Command.runner -cne 'python' -or
        ($assembly.Command.arguments -join '|') -cne '-m|tools.repository.gate_unittest|discover|-s|tests/assembly|-p|test_*.py' -or
        @($Routes | Where-Object {
            $null -ne $_.PSObject.Properties['requires_stages'] -and 'assembly_contracts' -in $_.requires_stages
        }).Count) { return $false }

    $root = Join-Path $RepoRoot 'tests/assembly'
    # Package loaders can collect tests not named by file discovery. Retain the
    # original discover command if a package is more than an empty/docstring marker.
    if (-not (Test-Path -LiteralPath $root -PathType Container) -or
        @(Get-ChildItem -LiteralPath $root -Filter '__init__.py' -File -Recurse | Where-Object {
            [string](Get-Content -LiteralPath $_.FullName -Raw) -cnotmatch '(?s)\A\s*(?:"""[^"]*"""\s*)?\z'
        }).Count) { return $false }
    $discovery = [pscustomobject]@{dependency_profile=$assembly.DependencyProfile;
        test_selection=[pscustomobject]@{roots=@('tests/assembly/')}}
    $full = (Get-GateChangedTests -Route $discovery -ChangedPaths @() -KnownTestRoots @() -RepoRoot $RepoRoot -FullScope).Modules
    $required = @($full |
        ForEach-Object { $_.Substring(0, $_.Length - 3).Replace('/', '.') })
    if (-not $required.Count) { return $false }

    $covered = [Collections.Generic.HashSet[string]]::new([StringComparer]::Ordinal)
    foreach ($item in $Items.Values) {
        if (-not $item.Run -or $item.DependencyProfile -cne $assembly.DependencyProfile -or
            ($item.Name -cne 'instrument_assembly' -and $PartitionParents[$item.Name] -cne 'instrument_assembly') -or
            $item.Command.runner -cne 'powershell' -or $item.Command.script -cne 'tools/repository/verify_integration.ps1') { continue }
        $parameters = $item.Command.parameters
        if ($null -ne $parameters.PSObject.Properties['PreflightOnly'] -and $parameters.PreflightOnly) { continue }
        # The owning script discovers both ordinary roots unless the
        # replacement SelectedTestModules parameter is populated.
        if ($null -eq $parameters.PSObject.Properties['SelectedTestModules'] -or -not @($parameters.SelectedTestModules).Count) { return $true }
        foreach ($name in $parameters.SelectedTestModules) { [void]$covered.Add([string]$name) }
    }
    return $covered.IsSupersetOf([string[]]$required)
}

function Get-GateRepositoryTestPartitions {
    <# Enumerate the owner's complete test scope once; weights affect order only. #>
    param([Parameter(Mandatory)]$Route, [Parameter(Mandatory)][string]$RepoRoot,
        [AllowEmptyCollection()][string[]]$Modules, [double]$MinimumSeconds = 0)
    $config = $Route.repository_gate_partition
    $discoveryRoots = if ($null -ne $Route.test_selection.PSObject.Properties['roots']) {
        @($Route.test_selection.roots)
    } else { @([string]$Route.test_selection.scope) }
    $weights = @{}
    foreach ($property in $config.measured_seconds.PSObject.Properties) {
        $seconds = [double]$property.Value
        if ($seconds -le 0 -or -not [double]::IsFinite($seconds)) { throw "Invalid measured test duration: $($property.Name)" }
        $weights[$property.Name] = $seconds
    }
    $selected = if ($PSBoundParameters.ContainsKey('Modules')) { @($Modules) } else {
        @(foreach ($root in $discoveryRoots) {
            Get-ChildItem -LiteralPath (Join-Path $RepoRoot $root) -Filter 'test_*.py' -File -Recurse | ForEach-Object {
                $_.FullName.Substring($RepoRoot.Length + 1).Replace('\', '/')
            }
        })
    }
    $weightedModules = @($selected | Sort-Object -Unique | ForEach-Object {
        $name = ([string]$_).Replace('\','/').Replace('/','.') -replace '\.py$',''
        $baseName = ($name -split '\.')[-1]
        [pscustomobject]@{
            name = $name
            seconds = if ($weights.ContainsKey($baseName)) { $weights[$baseName] } else { [double]$config.default_seconds }
        }
    })
    if (-not $weightedModules.Count) { throw "Repository gate test partition is empty: $($Route.stage)" }
    if ($MinimumSeconds -and ($weightedModules | Measure-Object seconds -Sum).Sum -lt $MinimumSeconds) { return @() }
    $groups = @(@(for ($i = 0; $i -lt [int]$config.count; $i++) {
        [pscustomobject]@{ index = $i; seconds = [double]0; modules = [Collections.Generic.List[string]]::new() }
    }))
    foreach ($module in ($weightedModules | Sort-Object -Property @{Expression='seconds';Descending=$true}, 'name')) {
        $group = $groups | Sort-Object -Property seconds, index | Select-Object -First 1
        $group.modules.Add($module.name)
        $group.seconds += $module.seconds
    }
    return @($groups | Where-Object { $_.modules.Count -gt 0 })
}

function Invoke-GateCatalogCommand {
    param(
        [Parameter(Mandatory)]$Command,
        [Parameter(Mandatory)][string]$RepoRoot,
        [Parameter(Mandatory)][string]$PythonExe
    )
    $Command = [pscustomobject]$Command
    $global:LASTEXITCODE = 0
    $originalPythonPath = [Environment]::GetEnvironmentVariable('PYTHONPATH', 'Process')
    Push-Location $RepoRoot
    try {
        # Source gates must prefer this checkout, then declared discovery roots and the caller's path.
        $pythonSearchPath = @([IO.Path]::GetFullPath((Join-Path $RepoRoot 'src')))
        if ($Command.runner -eq 'python' -and $null -ne $Command.PSObject.Properties['python_path_roots']) {
            $pythonSearchPath += @($Command.python_path_roots | ForEach-Object {
                [IO.Path]::GetFullPath((Join-Path $RepoRoot ([string]$_)))
            })
        }
        if ($null -ne $originalPythonPath) { $pythonSearchPath += $originalPythonPath }
        [Environment]::SetEnvironmentVariable(
            'PYTHONPATH', ($pythonSearchPath -join [IO.Path]::PathSeparator), 'Process'
        )
        if ($Command.runner -eq 'python') {
            $arguments = [string[]]@($Command.arguments)
            $argumentFile = $null
            try {
                if ($arguments.Count -gt 3 -and ($arguments[0..2] -join '|') -eq '-m|ruff|check') {
                    # Ruff's official argfile protects the resolved child
                    # command from CreateProcessW's command-line limit too.
                    $argumentFile = [IO.Path]::GetTempFileName()
                    [IO.File]::WriteAllLines($argumentFile, [string[]]@($arguments | Select-Object -Skip 3),
                        [Text.UTF8Encoding]::new($false))
                    $arguments = @('-m', 'ruff', 'check', '--', ('@' + $argumentFile))
                } elseif ($arguments.Count -gt 1 -and
                    $arguments[0] -in @('tools/repository/verify_development_standards.py',
                        'tools/repository/verify_repository_text_bytes.py') -and $arguments[1] -eq '--path') {
                    $paths = @(for ($index = 1; $index -lt $arguments.Count; $index += 2) {
                        if ($arguments[$index] -ne '--path' -or $index + 1 -ge $arguments.Count) {
                            throw 'Changed-path projection is malformed.'
                        }
                        $arguments[$index + 1]
                    })
                    $argumentFile = [IO.Path]::GetTempFileName()
                    [IO.File]::WriteAllText($argumentFile, (ConvertTo-Json -InputObject $paths -Compress),
                        [Text.UTF8Encoding]::new($false))
                    $arguments = @($arguments[0], '--changed-paths-file', $argumentFile)
                }
                & $PythonExe @arguments
            } finally {
                if ($argumentFile) { Remove-Item -LiteralPath $argumentFile }
            }
        } else {
            $scriptPath = Join-Path $RepoRoot ([string]$Command.script)
            $parameters = @{}
            if ($null -ne $Command.PSObject.Properties['parameters']) {
                foreach ($property in ([pscustomobject]$Command.parameters).PSObject.Properties) {
                    $parameters[$property.Name] = $property.Value
                }
            }
            & $scriptPath @parameters
        }
        if ($LASTEXITCODE -ne 0) {
            throw "Gate catalog command failed with exit code $LASTEXITCODE."
        }
    } finally {
        try {
            [Environment]::SetEnvironmentVariable('PYTHONPATH', ($originalPythonPath ?? [NullString]::Value), 'Process')
        } finally { Pop-Location }
    }
}

function Get-ChangedRouteReason {
    param([Parameter(Mandatory)]$Route, [string[]]$Paths = @(), [switch]$CollectPaths)
    if ($null -eq $Paths) { $Paths = @() }
    if ($CollectPaths -or $null -ne $Route.PSObject.Properties['test_selection']) {
        $Paths = @($Paths | Where-Object { -not (Test-DocumentationPath $_) })
    }
    $reason = $null
    if ($CollectPaths) {
        # The catalog's rule order sets both the route's reason and the
        # first match for each changed path. Preserve input order for selection.
        $pathReasons = [string[]]::new($Paths.Count)
    }
    foreach ($match in @($Route.matches)) {
        $exact = $match.PSObject.Properties['exact']
        $prefix = $match.PSObject.Properties['prefix']
        $regex = $match.PSObject.Properties['regex']
        for ($i = 0; $i -lt $Paths.Count; $i++) {
            if ($CollectPaths -and $null -ne $pathReasons[$i]) { continue }
            $path = $Paths[$i]
            if (($null -ne $exact -and $path.Equals([string]$exact.Value, [StringComparison]::OrdinalIgnoreCase)) -or
                ($null -ne $prefix -and $path.StartsWith([string]$prefix.Value, [StringComparison]::OrdinalIgnoreCase)) -or
                ($null -ne $regex -and
                    [regex]::IsMatch($path, [string]$regex.Value, [Text.RegularExpressions.RegexOptions]::IgnoreCase))) {
                if (-not $CollectPaths) { return [string]$match.reason }
                $pathReasons[$i] = [string]$match.reason
                if ($null -eq $reason) { $reason = $pathReasons[$i] }
            }
        }
    }
    if ($CollectPaths) {
        return [pscustomobject]@{
            Reason = [string]$reason
            Paths = @(for ($i = 0; $i -lt $Paths.Count; $i++) { if ($pathReasons[$i]) { $Paths[$i] } })
        }
    }
    return ''
}

function Test-DocumentationPath {
    param([Parameter(Mandatory)][string]$Path)
    return [IO.Path]::GetExtension($Path).Equals('.md', [StringComparison]::OrdinalIgnoreCase) -or
        $Path -match '^(?:(?:projects|integrations)/[^/]+/)?docs/history/[^/]+/[^/]+\.txt$'
}
