Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Read-RfStoreWorkerRequest {
    param([Parameter(Mandatory)][string]$Path)
    $request = Get-Content -LiteralPath $Path -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
    $required = @('schema_version','role','run_id','project','mode','result_path','package')
    if (@($request.Keys | Where-Object { $_ -notin $required }).Count -or
        @($required | Where-Object { -not $request.ContainsKey($_) }).Count -or
        $request.schema_version -ne 1 -or $request.role -cne 'rf_store_worker_request') {
        throw 'RF Store worker request differs.'
    }
    foreach ($name in @('artifact_run_dir','run_dir','run_directory','input_dir','result_dir','log_dir','run_config','summary','result_path','request_path','execution_request','path_context')) {
        if (-not $request.package.ContainsKey($name)) { throw "RF Store worker package lacks $name." }
    }
    return $request
}

function New-RfStoreWorkerPackage {
    param([Parameter(Mandatory)][Collections.IDictionary]$Request)
    $package = $Request.package
    foreach ($name in @('input_dir','result_dir','log_dir')) {
        New-Item -ItemType Directory -Force -Path ([string]$package[$name]) | Out-Null
    }
    return $package
}

function Convert-RfStoreWorkerPath {
    param([Parameter(Mandatory)][Collections.IDictionary]$Package,[Parameter(Mandatory)][string]$Path)
    $full = [IO.Path]::GetFullPath($Path)
    $execution = [IO.Path]::GetFullPath([string]$Package.run_dir).TrimEnd('\') + '\'
    $canonical = [IO.Path]::GetFullPath([string]$Package.artifact_run_dir).TrimEnd('\') + '\'
    if ($full.StartsWith($execution,[StringComparison]::OrdinalIgnoreCase)) {
        return $canonical + $full.Substring($execution.Length)
    }
    return $full
}

function New-RfStoreFileRecord {
    param([Parameter(Mandatory)][string]$Path)
    $item = Get-Item -LiteralPath $Path
    return @{path=$item.FullName;exists=$true;bytes=[long]$item.Length;
        sha256=(Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash}
}

function Test-RfStorePathWithin {
    param([Parameter(Mandatory)][string]$Path,[Parameter(Mandatory)][string]$Root)
    $prefix=[IO.Path]::GetFullPath($Root).TrimEnd('\')+'\'
    return [IO.Path]::GetFullPath($Path).StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase)
}

function Assert-RfStoreFileRecord {
    param([Parameter(Mandatory)]$Record)
    $actual = New-RfStoreFileRecord -Path ([string]$Record.path)
    foreach ($name in @('bytes','sha256')) {
        if ($actual[$name] -cne $Record[$name]) { throw "RF Store input identity differs: $($Record.path)" }
    }
}

function Copy-RfFrozenFileRecord {
    param([Parameter(Mandatory)]$Expected,[Parameter(Mandatory)][string]$Destination)
    if (Test-Path -LiteralPath $Destination) { throw "Frozen RF input already exists: $Destination" }
    $identity = $null
    $copy = Copy-VerifiedRunInput -Source ([string]$Expected.path) -Destination $Destination -VerifiedIdentity ([ref]$identity)
    if ([long]$identity.bytes -ne [long]$Expected.bytes -or [string]$identity.sha256 -ine [string]$Expected.sha256) {
        throw "Frozen RF input differs from its declared identity: $Destination"
    }
    return $copy
}

function Copy-RfMatchedSourceInputs {
    param([Parameter(Mandatory)]$Binding,[Parameter(Mandatory)][string]$InputDirectory)
    $names = [ordered]@{
        source='particle_source.csv'
        proof='particle_source_phase_proof.json'
        baseline_source='particle_source_authority.csv'
    }
    if ($Binding.PSObject.Properties.Name -contains 'n1000_reference') {
        $names.n1000_reference = 'particle_source_n1000_reference.csv'
    }
    $frozen = @{}
    foreach ($role in $names.Keys) {
        $frozen[$role] = Copy-RfFrozenFileRecord -Expected $Binding.$role -Destination (Join-Path $InputDirectory $names[$role])
    }
    $arguments = @('--phase-proof', $frozen.proof, '--phase-baseline', $frozen.baseline_source)
    if ($frozen.ContainsKey('n1000_reference')) {
        $arguments += @('--phase-reference', $frozen.n1000_reference)
    }
    if ($Binding.PSObject.Properties.Name -contains 'reference_relationship') {
        $arguments += @('--phase-reference-relationship', [string]$Binding.reference_relationship)
    }
    $frozen.preflight_arguments = $arguments
    return $frozen
}

function Add-RfStoreResourceRelease {
    param([Parameter(Mandatory)][AllowEmptyCollection()][Collections.Generic.List[object]]$ResourceReleases,
          [Parameter(Mandatory)][string]$ReleaseId,[Parameter(Mandatory)]$Receipt)
    foreach ($existing in $ResourceReleases) {
        if ($existing.release_id -ceq $ReleaseId) {
            if (($existing.completion_receipt | ConvertTo-Json -Depth 64 -Compress) -cne
                ($Receipt | ConvertTo-Json -Depth 64 -Compress)) {
                throw "RF Store resource release conflicts: $ReleaseId"
            }
            return
        }
    }
    $ResourceReleases.Add(@{release_id=$ReleaseId;completion_receipt=$Receipt})
}

function Write-RfStoreWorkerCompletion {
    param(
        [Parameter(Mandatory)][Collections.IDictionary]$Request,
        [Parameter(Mandatory)][ValidateSet('success','failed','interrupted')][string]$Status,
        [Parameter(Mandatory)][Collections.IDictionary]$Summary,
        [string[]]$OutputPaths = @(),[string[]]$RequiredOutputPaths = @(),
        [Parameter(Mandatory)][Collections.IDictionary]$WriterCompletion,
        [Parameter(Mandatory)][bool]$WritersStopped,$OriginalFailure = $null
    )
    $outputs = @($OutputPaths | ForEach-Object {
        Convert-RfStoreWorkerPath -Package $Request.package -Path ([string]$_)
    } | Select-Object -Unique)
    $required = @($RequiredOutputPaths | ForEach-Object {
        Convert-RfStoreWorkerPath -Package $Request.package -Path ([string]$_)
    } | Select-Object -Unique)
    $exception = if ($null -eq $OriginalFailure) { $null } else {
        @{type=$OriginalFailure.Exception.GetType().FullName;message=$OriginalFailure.Exception.Message}
    }
    $receipt = [ordered]@{
        schema_version=1;role='rf_store_worker_completion';run_id=[string]$Request.run_id
        status=$Status;summary=$Summary;output_paths=$outputs;required_output_paths=$required
        writer_completion=$WriterCompletion;writers_stopped=$WritersStopped;exception=$exception
    }
    Write-RunJson -Atomic -Path (Join-Path $Request.package.result_dir 'store_worker_completion.json') `
        -Value $receipt -Depth 100
    Write-Output "RF_STORE_WORKER_RESULT=$($Request.result_path) STATUS=$Status"
}

function Initialize-RfStoreSimionPreparedContinuation {
    param([Parameter(Mandatory)][string]$ManifestPath,[Parameter(Mandatory)][string]$RunDir,
          [Parameter(Mandatory)][string]$PythonExe,[Parameter(Mandatory)][string]$RepositoryRoot,
          [Parameter(Mandatory)]$RunConfig,[Parameter(Mandatory)][string]$RunConfigPath,
          [Parameter(Mandatory)][string]$CaseName,[Parameter(Mandatory)][string[]]$InputNames,
          [Parameter(Mandatory)][string]$BatchPlanPath,[Parameter(Mandatory)][string]$DispatchPlanPath)
    $manifest = (Resolve-Path -LiteralPath $ManifestPath).Path
    if ([IO.Path]::GetFileName($manifest) -cne 'run_manifest.json') {
        throw 'RF continuation requires an explicit run manifest.'
    }
    $parent = Split-Path -Parent $manifest
    if ($parent -ieq [IO.Path]::GetFullPath($RunDir)) {
        throw 'RF continuation requires a distinct run.'
    }
    $context = [pscustomobject]@{guards=[Collections.Generic.List[IDisposable]]::new();units=@{};
        all_reused=$false;chain=@();predecessor=$parent}
    Push-Location $RepositoryRoot
    try {
        $chain = & $PythonExe -m msplatform.applications.rf_continuation ancestry `
            --predecessor $parent --project $RunConfig.project --mode $RunConfig.mode
        if ($LASTEXITCODE -ne 0) { throw 'RF continuation ancestry is invalid.' }
        $context.chain = @(($chain -join "`n") | ConvertFrom-Json)
        Protect-RfSimionContinuationEvidence -Chain $context.chain -Guards $context.guards
        $arguments = @('-m','msplatform.applications.rf_continuation','prepare',
            '--predecessor',$parent,'--project',$RunConfig.project,'--mode',$RunConfig.mode,'--run-dir',$RunDir,
            '--case',$CaseName,'--retention','compact','--output-layout','prepared')
        foreach ($name in $InputNames) { $arguments += @('--input',$name) }
        $planned = & $PythonExe @arguments
        if ($LASTEXITCODE -ne 0) { throw 'RF prepared continuation identity is invalid.' }
        $plan = ($planned -join "`n") | ConvertFrom-Json
        Write-RunJson -Path $BatchPlanPath -Value $plan.batch_plan -Depth 20
        foreach ($unit in $plan.replay.units) {
            if ($unit.action -eq 'reuse') { $context.units[[string]$unit.key] = $unit }
        }
        $context.all_reused = [int]$plan.replay.replay_unit_count -eq 0
        if (-not $context.all_reused) {
            $fixed = @('-m','msplatform.execution.simion_dispatch','--prepare-fixed-recovery-plan',$DispatchPlanPath,
                '--fixed-batch-plan',$BatchPlanPath,'--profiles',[string]$RunConfig.inputs.simion_resource_profiles,
                '--output',$DispatchPlanPath)
            foreach ($unit in $plan.replay.units | Where-Object { $_.action -eq 'replay' }) {
                if ($unit.key -notmatch '\.batch_(\d+)$') { throw 'RF continuation batch key is invalid.' }
                $fixed += @('--replay-batch-index',[string][int]$Matches[1])
            }
            & $PythonExe @fixed | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'RF fixed continuation resource planning failed.' }
        }
        $RunConfig.inputs.continuation_predecessor_manifest = $manifest
        $RunConfig.inputs.continuation_plan = Join-Path $RunDir 'inputs/simion_whole_unit_replay_plan.json'
        $RunConfig.execution_batch_count = [int]$plan.batch_plan.batch_count
        Write-RunJson -Path $RunConfigPath -Value $RunConfig -Depth 20
        return $context
    } catch {
        foreach ($guard in $context.guards) { $guard.Dispose() }
        throw
    } finally {
        Pop-Location
    }
}

function Initialize-RfStoreSimionPreparedField {
    param([Parameter(Mandatory)]$Package,[Parameter(Mandatory)][string]$IdentityPath,
          [Parameter(Mandatory)][hashtable]$Preparation,[Parameter(Mandatory)]$HostLease,
          [Parameter(Mandatory)][string]$TemplateIobPath,[Parameter(Mandatory)][string]$TemplateConPath,
          [Parameter(Mandatory)][string]$PythonExe,[Parameter(Mandatory)][string]$RepositoryRoot,
          [Parameter(Mandatory)][AllowEmptyCollection()][Collections.Generic.List[object]]$NativeOperations,
          [string]$SourceRunPath = '',[string[]]$ExistingProtectedRuns = @(),[string]$TemplateSeedPaPath = '')
    $physicalIob = Join-Path $Package.artifact_run_dir (
        [IO.Path]::GetRelativePath($Package.run_dir,$Preparation.IobPath))
    $context = [pscustomobject]@{iob_path=$physicalIob;checkpoint_path=$null;producer_manifest=$null;
        guard=$null;output_paths=@();source_reused=$false}
    $layoutArguments = $Preparation.Clone()
    $layoutArguments.IobPath = $physicalIob
    $layoutArguments.NativeOperations = $NativeOperations
    if ($TemplateSeedPaPath) { $layoutArguments.TemplateSeedPaPath = $TemplateSeedPaPath }
    try {
        $needsLayout = $true
        if ($SourceRunPath) {
            $source = Read-RfSimionFieldCheckpoint -SourceRunPath $SourceRunPath -IdentityPath $IdentityPath `
                -ProgramSourcePath $Preparation.ProgramSourcePath -TemplateIobPath $TemplateIobPath `
                -TemplateConPath $TemplateConPath -Python $PythonExe -RepoRoot $RepositoryRoot
            $context.guard = Protect-RfSimionFieldCheckpoint -Checkpoint $source -ExistingProtectedRuns $ExistingProtectedRuns
            $context.checkpoint_path = $source.checkpoint_path
            $context.producer_manifest = $source.producer_manifest
            $context.source_reused = $true
            $layoutArguments.ControllerPath = [string]$source.controller_path
            $needsLayout = [bool]$source.requires_iob_rebind
            if (-not $needsLayout) { $context.iob_path = [string]$source.iob_path }
        } else {
            Initialize-RfSimionPaBasis -SimionExe $Preparation.SimionExe -RunDirectory $Preparation.RunDirectory `
                -HostLease $HostLease -NativeOperations $NativeOperations | Write-Host
            $checkpoint = Write-RfSimionFieldCheckpoint -RunDirectory $Package.artifact_run_dir -IdentityPath $IdentityPath `
                -IobPath $physicalIob -NativeOperations $NativeOperations -Python $PythonExe -RepoRoot $RepositoryRoot
            $context.checkpoint_path = $checkpoint.checkpoint_path
            $context.output_paths = @($checkpoint.output_paths)
            $layoutArguments.ControllerPath = [IO.Path]::ChangeExtension($physicalIob,'.pa0')
        }
        if ($needsLayout) {
            Copy-VerifiedRunInput -Source $TemplateIobPath -Destination $physicalIob | Out-Null
            Copy-VerifiedRunInput -Source $TemplateConPath -Destination ([IO.Path]::ChangeExtension($physicalIob,'.con')) | Out-Null
            Initialize-RfSimionPreparedBatch @layoutArguments | Write-Host
            if (-not $SourceRunPath) {
                $checkpoint = Write-RfSimionFieldCheckpoint -RunDirectory $Package.artifact_run_dir -IdentityPath $IdentityPath `
                    -IobPath $physicalIob -NativeOperations $NativeOperations -Python $PythonExe -RepoRoot $RepositoryRoot
                $context.output_paths = @($context.output_paths) + @($checkpoint.output_paths) | Select-Object -Unique
            }
        }
        return $context
    } catch {
        $_.Exception.Data['rf_field_context'] = $context
        throw
    }
}
