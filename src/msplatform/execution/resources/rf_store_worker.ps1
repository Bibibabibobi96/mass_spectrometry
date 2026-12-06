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
    # Only an owner that explicitly requests a private contribution uses this receipt field.
    if ($Request.package.ContainsKey('configuration_contribution')) {
        $path = [string]$Request.package.configuration_contribution
        if (Test-Path -LiteralPath $path -PathType Leaf) {
            $receipt.configuration_contribution = New-RfStoreFileRecord -Path $path
        } elseif ($Status -eq 'success') {
            throw 'RF Store worker configuration contribution is missing.'
        }
    }
    Write-RunJson -Atomic -Path (Join-Path $Request.package.result_dir 'store_worker_completion.json') `
        -Value $receipt -Depth 100
    Write-Output "RF_STORE_WORKER_RESULT=$($Request.result_path) STATUS=$Status"
}

function Initialize-RfStoreSimionPreparedField {
    param([Parameter(Mandatory)]$Package,[Parameter(Mandatory)][string]$IdentityPath,
          [Parameter(Mandatory)][hashtable]$Preparation,[Parameter(Mandatory)]$HostLease,
          [Parameter(Mandatory)][string]$TemplateIobPath,[Parameter(Mandatory)][string]$TemplateConPath,
          [Parameter(Mandatory)][string]$PythonExe,[Parameter(Mandatory)][string]$RepositoryRoot,
          [Parameter(Mandatory)][AllowEmptyCollection()][Collections.Generic.List[object]]$NativeOperations,
          [string]$SourceRunPath = '',[string[]]$ExistingProtectedRuns = @(),[string]$TemplateSeedPaPath = '',
          $ExpectedReusedPaInventory = $null)
    $physicalIob = Join-Path $Package.artifact_run_dir (
        [IO.Path]::GetRelativePath($Package.run_dir,$Preparation.IobPath))
    $context = [pscustomobject]@{iob_path=$physicalIob;checkpoint_path=$null;producer_manifest=$null;
        guard=$null;output_paths=@();source_reused=$false;pa_core_inventory=$null}
    $layoutArguments = $Preparation.Clone()
    $layoutArguments.IobPath = $physicalIob
    $layoutArguments.NativeOperations = $NativeOperations
    if ($TemplateSeedPaPath) { $layoutArguments.TemplateSeedPaPath = $TemplateSeedPaPath }
    try {
        if ($null -ne $ExpectedReusedPaInventory -and -not $SourceRunPath) {
            throw 'RF reused terminal batches require an explicitly selected original PA field.'
        }
        $needsLayout = $true
        if ($SourceRunPath) {
            $source = Read-RfSimionFieldCheckpoint -SourceRunPath $SourceRunPath -IdentityPath $IdentityPath `
                -ProgramSourcePath $Preparation.ProgramSourcePath -TemplateIobPath $TemplateIobPath `
                -TemplateConPath $TemplateConPath -Python $PythonExe -RepoRoot $RepositoryRoot
            $context.guard = Protect-RfSimionFieldCheckpoint -Checkpoint $source -ExistingProtectedRuns $ExistingProtectedRuns
            $context.checkpoint_path = $source.checkpoint_path
            $context.producer_manifest = $source.producer_manifest
            $context.source_reused = $true
            $context.pa_core_inventory = $source.pa_core_inventory
            if ($null -ne $ExpectedReusedPaInventory) {
                Assert-RfPreparedPaInventoryMatches -Expected $ExpectedReusedPaInventory -Actual $context.pa_core_inventory
            }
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
                # Only the already-admitted native field members, never unrelated
                # files in the working directory or the layout payloads.
                $context.guard = [pscustomobject]@{
                    streams=[Collections.Generic.List[IDisposable]]::new()
                    pa_records=[Collections.Generic.List[object]]::new()
                }
                $context.pa_core_inventory = [ordered]@{}
                foreach ($path in $checkpoint.output_paths) {
                    $name = [IO.Path]::GetFileName($path)
                    if ($name -cmatch '^quad_monolithic\.pa(?:#|0|[1-9][0-9]*|-surf)$') {
                        # Hash through the actual read-only handle retained for Fly;
                        # do not hash a closed path and then reopen without protection.
                        $member = Protect-ImmutablePaSource -Source $path
                        $context.guard.pa_records.Add([pscustomobject]@{
                            path=$member.path;owns_guard=(-not $member.already_protected)
                        })
                        $context.pa_core_inventory.Add($name, @{bytes=$member.bytes;sha256=$member.sha256})
                    }
                }
            }
        }
        return $context
    } catch {
        $_.Exception.Data['rf_field_context'] = $context
        throw
    }
}

function Assert-RfPreparedPaInventoryMatches {
    param([Parameter(Mandatory)]$Expected,[Parameter(Mandatory)]$Actual)
    $keys=@($Expected.Keys)
    if(-not$keys.Count-or$keys.Count-ne@($Actual.Keys).Count){
        throw 'RF pending Fly PA field differs from inherited terminal batches.'
    }
    foreach($name in $keys){
        if($name -cnotin @($Actual.Keys)-or
            [long]$Actual[$name].bytes-ne[long]$Expected[$name].bytes-or
            [string]$Actual[$name].sha256-cne[string]$Expected[$name].sha256){
            throw 'RF pending Fly PA field differs from inherited terminal batches.'
        }
    }
}

function New-RfPreparedFlyFieldBinding {
    param([Parameter(Mandatory)]$FieldContext,[Parameter(Mandatory)][string]$RunId,
          [Parameter(Mandatory)][string]$BindingPath)
    if($null-eq$FieldContext.guard -or -not $FieldContext.pa_core_inventory.Count){
        throw 'Prepared RF Fly requires the protected PA family before launch.'
    }
    function Add-RfPreparedFlySmallRecord {
        param([string]$Path)
        $full=(Resolve-Path -LiteralPath $Path).Path
        $hold=[IO.File]::Open($full,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
        $FieldContext.guard.streams.Add($hold)
        $hash=[Security.Cryptography.SHA256]::Create()
        try {
            return @{path=$full;bytes=$hold.Length;sha256=[Convert]::ToHexString($hash.ComputeHash($hold))}
        } finally { $hash.Dispose() }
    }
    $checkpoint=Add-RfPreparedFlySmallRecord -Path $FieldContext.checkpoint_path
    $iob=Add-RfPreparedFlySmallRecord -Path $FieldContext.iob_path
    $con=Add-RfPreparedFlySmallRecord -Path ([IO.Path]::ChangeExtension($FieldContext.iob_path,'.con'))
    $producer=if($FieldContext.source_reused){
        Add-RfPreparedFlySmallRecord -Path $FieldContext.producer_manifest
    }else{$null}
    if(Test-Path -LiteralPath $BindingPath){throw 'RF Fly field binding path already exists.'}
    Write-RunJson -Atomic -Path $BindingPath -Depth 20 -Value ([ordered]@{
        schema_version=1;role='rf_prepared_fly_pa_binding';run_id=$RunId;
        layout_iob=$iob;layout_con=$con;checkpoint=$checkpoint;source_manifest=$producer;
        inventory=$FieldContext.pa_core_inventory
    })
    return Add-RfPreparedFlySmallRecord -Path $BindingPath
}
