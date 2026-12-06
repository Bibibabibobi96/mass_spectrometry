Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot '..\..\..\execution\resources\resource_process_support.ps1')
. (Join-Path $PSScriptRoot '..\..\..\execution\resources\simion_dispatch_support.ps1')

function Get-RfSimionStoppedWriterCompletion {
    param($HostLease,[Parameter(Mandatory)][AllowEmptyCollection()]$NativeOperations,[Parameter(Mandatory)][hashtable]$State)
    if($State.released){return $State.completion}
    $releases=@()
    if($null-ne$HostLease){
        $token=[string]$HostLease.token
        try{
            if($HostLease.inherited){
                $result=Invoke-HostResourceTransaction -StatePath $HostLease.state_path -Request @{operation='inherit';token=$token}
                if($result.status-cne'acquired'-or$result.token-cne$token){throw 'Inherited RF host grant is unconfirmed.'}
                $result=Exit-HostResourceStage -Lease $HostLease -PassThru
            }else{
                $result=Exit-HostResourceStage -Lease $HostLease -PassThru
                if($result.status-cne'released'-or$result.token-cne$token){throw 'RF host release is unconfirmed.'}
            }
        }catch{$_.Exception.Data['rf_host_release_unconfirmed']=$true;throw}
        if($NativeOperations.Count){$releases+=@{release_id='simion';completion_receipt=@{host_release=@{
            inherited=[bool]$HostLease.inherited;token=$token;result=$(if($HostLease.inherited){$result}else{@{status=[string]$result.status;token=$token}});error=$null}}}}
    }elseif($NativeOperations.Count){throw 'RF native operations lack their host owner.'}
    $State.completion=@{operations=@($NativeOperations|ForEach-Object{$_});resource_releases=@($releases)}
    $State.released=$true
    return $State.completion
}

function Set-RfSimionExecutionPhase {
    param([Parameter(Mandatory)]$Context,[AllowEmptyString()][string]$Name='')
    $now=$Context.clock.Elapsed.TotalSeconds
    if($Context.phase){
        if(-not$Context.phase_seconds.Contains($Context.phase)){$Context.phase_seconds[$Context.phase]=0.0}
        $Context.phase_seconds[$Context.phase]+=$now-$Context.phase_started
    }
    $Context.phase=$Name;$Context.phase_started=$now;$Context.elapsed_seconds=$now
}

function Protect-RfSimionContinuationEvidence {
    param([Parameter(Mandatory)][string[]]$Chain,
          [Parameter(Mandatory)][AllowEmptyCollection()][Collections.IList]$Guards)
    foreach($ancestor in $Chain){
        [void]$Guards.Add((Enter-RunTerminalConsumptionGuard -RunDirectory $ancestor))
        $manifestPath=Join-Path $ancestor 'run_manifest.json'
        $manifestSha=(Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash
        $manifest=Get-Content -LiteralPath $manifestPath -Raw -Encoding UTF8|ConvertFrom-Json
        $records=@($manifest.outputs)+@($manifest.inputs.PSObject.Properties|ForEach-Object{$_.Value})+@($manifest.run_config)
        $paths=[Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
        [void]$paths.Add([IO.Path]::GetFullPath($manifestPath))
        $prefix=[IO.Path]::GetFullPath($ancestor).TrimEnd([IO.Path]::DirectorySeparatorChar)+[IO.Path]::DirectorySeparatorChar
        foreach($record in $records){
            if($null-eq$record-or-not$record.path){continue}
            $path=if([IO.Path]::IsPathRooted([string]$record.path)){[string]$record.path}else{Join-Path $ancestor ([string]$record.path)}
            $path=[IO.Path]::GetFullPath($path)
            if($path.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase)-and(Test-Path -LiteralPath $path -PathType Leaf)){[void]$paths.Add($path)}
        }
        foreach($path in $paths){[void]$Guards.Add([IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read))}
        if((Get-FileHash -LiteralPath $manifestPath -Algorithm SHA256).Hash-ne$manifestSha){throw 'RF continuation manifest changed while acquiring guards.'}
    }
}

function Resolve-RfSimionPreparedFieldBinding {
    param([Parameter(Mandatory)]$BindingRecord,[Parameter(Mandatory)]$RunConfig,
          [Parameter(Mandatory)][string]$IobPath)
    $bindingPath=[IO.Path]::GetFullPath([string]$BindingRecord.path)
    $declared=$RunConfig['inputs']['simion_fly_pa_binding']
    if(-not$declared-or[IO.Path]::GetFullPath([string]$declared)-ine$bindingPath){
        throw 'RF Fly field binding is not declared by this wave owner.'
    }
    # The application holds the checkpoint, PA, IOB and binding guards for the
    # actual writer lifetime. Verify their small launch identities once here.
    $bindingBytes=Get-Content -LiteralPath $bindingPath -AsByteStream -Raw
    $bindingSha=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($bindingBytes))
    if([long]$BindingRecord.bytes-ne$bindingBytes.Length-or$bindingSha-cne[string]$BindingRecord.sha256){
        throw 'RF Fly field binding differs from the frozen owner record.'
    }
    $binding=[Text.Encoding]::UTF8.GetString($bindingBytes).TrimStart([char]0xFEFF)|ConvertFrom-Json
    if(($binding.schema_version-isnot[int]-and$binding.schema_version-isnot[long])-or
        $binding.schema_version-ne1-or$binding.role-cne'rf_prepared_fly_pa_binding'-or
        [string]$binding.run_id-cne[string]$RunConfig.run_id-or$null-eq$binding.layout_iob){
        throw 'RF Fly field binding owner or schema differs.'
    }
    $selected=[IO.Path]::GetFullPath($IobPath)
    foreach($part in @(@{record=$binding.layout_iob;path=$selected},
        @{record=$binding.layout_con;path=[IO.Path]::ChangeExtension($selected,'.con')})){
        if($null-eq$part.record-or[IO.Path]::GetFullPath([string]$part.record.path)-ine$part.path-or
          [long]$part.record.bytes-ne(Get-Item -LiteralPath $part.path).Length-or
          [string]$part.record.sha256-cne(Get-RunFileSha256 -Path $part.path)){
            throw 'RF Fly IOB or CON differs from its guarded layout binding.'
        }
    }
    return [pscustomobject]@{iob_path=$selected;binding_sha256=$bindingSha}
}

function Assert-RfSimionPreparedFlySpecification {
    param([Parameter(Mandatory)]$Specification,[Parameter(Mandatory)]$FieldEvidence)
    $flyArgs=@($Specification.argument_list)
    if($flyArgs.Count-lt4-or$flyArgs[2]-cne'fly'-or
        -not$Specification.environment.RFQUAD_SIMION_REFERENCE_IOB-or
        [IO.Path]::GetFullPath([string]$flyArgs[-1])-ine$FieldEvidence.iob_path-or
        [IO.Path]::GetFullPath([string]$Specification.environment.RFQUAD_SIMION_REFERENCE_IOB)-ine$FieldEvidence.iob_path){
        throw 'RF Fly launched workbench differs from its guarded layout binding.'
    }
}

function Write-RfSimionPreparedBatchCompletion {
    param([Parameter(Mandatory)]$Record,[Parameter(Mandatory)]$BatchRun,
          [Parameter(Mandatory)][string]$CaseName,[Parameter(Mandatory)][string]$RunDir,
          [Parameter(Mandatory)][string]$PythonExe,[Parameter(Mandatory)][string]$RepositoryRoot,
          [Parameter(Mandatory)][AllowEmptyCollection()][Collections.Generic.List[string]]$Outputs,
          [string]$TrajectoryRetentionClass='compact',$PreparedFieldEvidence=$null)
    if($null-eq$Record.exit_code){throw 'RF batch writer exit is unconfirmed.'}
    if([int]$Record.exit_code-ne0){return}
    if($null-ne$PreparedFieldEvidence){
        Assert-RfSimionPreparedFlySpecification -Specification $Record.specification -FieldEvidence $PreparedFieldEvidence
        if([int]$Record.root_process_id-le0-or[long]$Record.root_process_started_at_utc_ticks-le0){
            throw 'RF Fly field-attested receipt requires a confirmed process identity.'
        }
    }
    $count=[int]$BatchRun.batch.particle_id_max-[int]$BatchRun.batch.particle_id_min+1
    Push-Location $RepositoryRoot
    try{
        $completion=@('-m','msplatform.adapters.simion.rf_batch_completion',
            '--stdout',$Record.specification.stdout,'--state',$BatchRun.state_wire,
            '--summary',$BatchRun.summary,'--particle-count',[string]$count)
        if($BatchRun.PSObject.Properties['mechanical']-and$BatchRun.mechanical){$completion+=@('--mechanical',$BatchRun.mechanical_wire)}
        & $PythonExe @completion | Out-Null
        if($LASTEXITCODE-ne0){throw 'RF prepared batch completion is invalid.'}
        $roles=@('state')
        if($TrajectoryRetentionClass-ne'compact'){$roles+='trajectory'}
        if($BatchRun.PSObject.Properties['mechanical']-and$BatchRun.mechanical){$roles+='mechanical'}
        foreach($role in $roles){
            $wire=$BatchRun.("${role}_wire")
            & $PythonExe -m msplatform.io.rf_simion_observations $role --wire $wire --output $BatchRun.$role | Out-Null
            if($LASTEXITCODE-ne0){throw "RF prepared typed $role publication failed."}
        }
    }finally{Pop-Location}
    $paths=@([string]$Record.specification.stdout,[string]$BatchRun.state,[string]$BatchRun.summary)
    foreach($role in ($roles|Where-Object{$_-ne'state'})){$paths+=[string]$BatchRun.$role}
    $relative=@($paths|ForEach-Object{
        $value=[IO.Path]::GetRelativePath($RunDir,$_).Replace('\','/')
        if($value-eq'..'-or$value.StartsWith('../')-or[IO.Path]::IsPathRooted($value)){throw 'RF completed output escapes its run.'}
        $value
    })
    $receipt=Join-Path $RunDir ('results/simion_batch_completion__{0}__batch_{1:D2}.json'-f$CaseName,[int]$BatchRun.batch.index)
    $document=@{schema_version=2;role='multipole_simion_completed_batch';case=$CaseName;state_format='rf_transport_parquet_v1';
        batch_index=[int]$BatchRun.batch.index;particle_id_min=[int]$BatchRun.batch.particle_id_min;
        particle_id_max=[int]$BatchRun.batch.particle_id_max;particle_count=$count;retention_class=$TrajectoryRetentionClass;outputs=$relative}
    if($null-ne$PreparedFieldEvidence){$document.field_binding_sha256=$PreparedFieldEvidence.binding_sha256}
    Write-RunJson -Atomic -Path $receipt -Value $document
    foreach($path in @($paths)+@($receipt)){if(-not$Outputs.Contains($path)){$Outputs.Add($path)}}
}

function Get-RfSimionPaBasisArguments {
    return @{gem2pa=@('--nogui','--noprompt','gem2pa','quad_monolithic.gem','quad_monolithic.pa#');
        refine=@('--nogui','--noprompt','refine','quad_monolithic.pa#')}
}

function New-RfSimionLayoutSeedCompanion {
    param([Parameter(Mandatory)][string]$IobPath,[Parameter(Mandatory)][string]$SeedPaPath)
    $path=[IO.Path]::ChangeExtension($IobPath,'.pa0')
    if(Test-Path -LiteralPath $path){return [pscustomobject]@{path=$path;created=$false}}
    Copy-VerifiedRunInput -Source $SeedPaPath -Destination $path|Out-Null
    return [pscustomobject]@{path=$path;created=$true}
}

function Remove-RfSimionLayoutSeedCompanion {
    param([Parameter(Mandatory)]$Companion,[Parameter(Mandatory)]$BuildObservation)
    if(-not$Companion.created){return}
    if($BuildObservation.exit_confirmed-ne$true-or$BuildObservation.returncode-ne0){
        throw 'Template companion requires confirmed successful builder exit before removal.'
    }
    # This is only the companion created by this call, never an original field.
    $item=Get-Item -LiteralPath $Companion.path
    if($item.IsReadOnly){$item.IsReadOnly=$false}
    [IO.File]::Delete($Companion.path)
}

function Invoke-RfSimionPreparationProcess {
    param([Parameter(Mandatory)][string]$Name,[Parameter(Mandatory)][string]$SimionExe,
          [Parameter(Mandatory)][string[]]$ArgumentList,[Parameter(Mandatory)][string]$RunDirectory,
          [Parameter(Mandatory)][string]$RunDir,[Parameter(Mandatory)][string]$Stdout,[Parameter(Mandatory)][string]$Stderr,
          [hashtable]$Environment=@{},[AllowEmptyCollection()][Collections.Generic.List[object]]$NativeOperations=$null,
          [switch]$AllowNonzeroExit)
    $operation=[ordered]@{operation_id=$Name;resource_release_id='simion';observation=@{exit_confirmed=$false;returncode=$null}}
    if($null-ne$NativeOperations){$NativeOperations.Add($operation)}
    New-Item -ItemType Directory -Force -Path (Split-Path -Parent $Stdout)|Out-Null
    Write-Host "RF_NATIVE_OPERATION=START NAME=$Name"
    try{
        $result=Invoke-ResourceBudgetedProcess -Limits $null -RunDir $RunDir -UsagePath (Join-Path $RunDir ('results/'+$Name+'_resource_usage.json')) `
            -FilePath $SimionExe -ArgumentList $ArgumentList -WorkingDirectory $RunDirectory `
            -RedirectStandardOutput $Stdout -RedirectStandardError $Stderr -Environment $Environment
    }catch{
        # A root handle alone cannot attest unknown descendants. The existing
        # process owner must return normally before this boundary can seal PA.
        $_.Exception.Data['simion_wave_writer_completion_confirmed']=$false
        throw
    }
    if($result.resource_budget_exceeded){
        try{throw "SIMION $Name stopped at the public physical-memory danger boundary."}
        catch{$_.Exception.Data['simion_wave_writer_completion_confirmed']=$false;throw}
    }
    $operation.observation=@{exit_confirmed=$true;returncode=[int]$result.exit_code;
        process_id=[int]$result.root_process_id;process_started_at_utc_ticks=[long]$result.root_process_started_at_utc_ticks}
    Write-Host "RF_NATIVE_OPERATION=COMPLETE NAME=$Name EXIT_CODE=$($result.exit_code)"
    if([int]$result.exit_code-ne0-and-not$AllowNonzeroExit){
        try{throw "SIMION $Name failed with exit code $($result.exit_code)."}
        catch{$_.Exception.Data['simion_wave_writer_completion_confirmed']=$true;throw}
    }
    return $result
}

function Initialize-RfSimionPaBasis {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$SimionExe,
        [Parameter(Mandatory = $true)][string]$RunDirectory,
        $HostLease = $null,
        [AllowEmptyCollection()][Collections.Generic.List[object]]$NativeOperations=$null
    )

    Push-Location $RunDirectory
    try {
        $arguments=Get-RfSimionPaBasisArguments
        $run=Split-Path -Parent $RunDirectory;$logs=Join-Path $run 'logs'
        $null=Invoke-RfSimionPreparationProcess -Name gem2pa -SimionExe $SimionExe -ArgumentList $arguments.gem2pa `
            -RunDirectory $RunDirectory -RunDir $run -Stdout (Join-Path $logs 'simion_gem2pa_stdout.txt') `
            -Stderr (Join-Path $logs 'simion_gem2pa_stderr.txt') -NativeOperations $NativeOperations
        if ($null -ne $HostLease) {
            $HostLease = Update-HostResourceStage -Lease $HostLease -Stage pa_refine `
              -Budget (Get-HostResourceBudget -Role SIMION -Stage pa_refine) -RetainedMemoryBytes 0
        } else { Assert-HostResourceHeavyStage }
        $null=Invoke-RfSimionPreparationProcess -Name refine -SimionExe $SimionExe -ArgumentList $arguments.refine `
            -RunDirectory $RunDirectory -RunDir $run -Stdout (Join-Path $logs 'simion_refine_stdout.txt') `
            -Stderr (Join-Path $logs 'simion_refine_stderr.txt') -NativeOperations $NativeOperations
        if ($null -ne $HostLease) {
            $HostLease = Update-HostResourceStage -Lease $HostLease -Stage prepare `
              -Budget (Get-HostResourceBudget -Role SIMION -Stage prepare) -RetainedMemoryBytes 0
        }
    } finally {
        Pop-Location
    }
}

function Initialize-RfSimionPreparedBatch {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$SimionExe,
        [Parameter(Mandatory = $true)][string]$RunDirectory,
        [Parameter(Mandatory = $true)][string]$IobPath,
        [Parameter(Mandatory = $true)][string]$Fly2Path,
        [Parameter(Mandatory = $true)][string]$IobBuilderScript,
        [Parameter(Mandatory = $true)][string]$ProgramSourcePath,
        [Parameter(Mandatory = $true)][string]$RunConfigLua,
        [Parameter(Mandatory = $true)][string]$InspectScript,
        [Parameter(Mandatory = $true)][string]$IobReport,
        [Parameter(Mandatory = $true)][string]$LogDir,
        [Parameter(Mandatory = $true)][string]$RfDriveKernelPath,
        [string]$ControllerPath='',
        [string]$TemplateSeedPaPath='',
        [AllowEmptyCollection()][Collections.Generic.List[object]]$NativeOperations=$null
    )

    $iobStdoutPath = Join-Path $LogDir 'simion_iob_stdout.txt'
    $iobStderrPath = Join-Path $LogDir 'simion_iob_stderr.txt'
    $iobExitCodePath = Join-Path $LogDir 'simion_iob_exit_code.txt'
    $stdoutPath = Join-Path $LogDir 'simion_stdout.txt'
    $stderrPath = Join-Path $LogDir 'simion_stderr.txt'
    Push-Location $RunDirectory
    try {
        $companion=$null
        if($ControllerPath-and-not(Test-Path -LiteralPath ([IO.Path]::ChangeExtension($IobPath,'.pa0')))){
            if(-not$TemplateSeedPaPath){throw 'Rebinding a field requires the registered template PA companion.'}
            $companion=New-RfSimionLayoutSeedCompanion -IobPath $IobPath -SeedPaPath $TemplateSeedPaPath
        }
        $buildArguments=@('--nogui','--noprompt','lua',$IobBuilderScript,$IobPath,$ProgramSourcePath,$Fly2Path)
        if($ControllerPath){$buildArguments+=@($ControllerPath)}
        $environment=@{MULTIPOLE_SIMION_RUN_CONFIG_LUA=$RunConfigLua;MULTIPOLE_SIMION_RF_DRIVE_KERNEL_LUA=$RfDriveKernelPath;
            RFQUAD_SIMION_REFERENCE_REPORT=$IobReport;RFQUAD_SIMION_REFERENCE_IOB=$IobPath}
        $run=Split-Path -Parent $RunDirectory
        $built=Invoke-RfSimionPreparationProcess -Name build_runtime_iob -SimionExe $SimionExe -ArgumentList $buildArguments `
            -RunDirectory $RunDirectory -RunDir $run -Stdout (Join-Path $LogDir 'simion_iob_build_stdout.txt') `
            -Stderr (Join-Path $LogDir 'simion_iob_build_stderr.txt') -Environment $environment -NativeOperations $NativeOperations
        if($null-ne$companion){
            Remove-RfSimionLayoutSeedCompanion -Companion $companion -BuildObservation @{exit_confirmed=$true;returncode=$built.exit_code}
        }
        Start-Sleep -Milliseconds 500

        'NOT_STARTED' | Set-Content -LiteralPath $iobExitCodePath -Encoding ASCII
        $inspectArguments = @('--nogui','--noprompt','lua',$InspectScript)
        $inspectProcess=Invoke-RfSimionPreparationProcess -Name inspect_runtime_iob -SimionExe $SimionExe -ArgumentList $inspectArguments `
            -RunDirectory $RunDirectory -RunDir $run -Stdout $iobStdoutPath -Stderr $iobStderrPath `
            -Environment $environment -NativeOperations $NativeOperations -AllowNonzeroExit
        [string]$inspectProcess.exit_code |
            Set-Content -LiteralPath $iobExitCodePath -Encoding ASCII
        Get-Content -LiteralPath $iobStdoutPath -Encoding UTF8 | Write-Host
        if ((Get-Item -LiteralPath $iobStderrPath).Length -gt 0) {
            Get-Content -LiteralPath $iobStderrPath -Encoding UTF8 | Write-Host
        }
        if ($inspectProcess.exit_code -ne 0) {
            throw "SIMION IOB runtime contract failed with exit code $($inspectProcess.exit_code)."
        }
        Start-Sleep -Milliseconds 500

    } finally {
        Pop-Location
    }
}

function New-RfSimionFlyProcessSpecification {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][string]$SimionExe,
        [Parameter(Mandatory = $true)][string]$RunDirectory,
        [Parameter(Mandatory = $true)][string]$IobPath,
        [Parameter(Mandatory = $true)][string]$Fly2Path,
        [Parameter(Mandatory = $true)][string]$RunConfigLua,
        [Parameter(Mandatory = $true)][string]$IobReport,
        [Parameter(Mandatory = $true)][string]$LogDir,
        [Parameter(Mandatory = $true)][int]$TrajectoryQuality,
        [Parameter(Mandatory = $true)][int]$RfStepsPerPeriod,
        [Parameter(Mandatory = $true)][string]$RfDriveKernelPath
    )

    if ($TrajectoryQuality -le 0 -or $RfStepsPerPeriod -le 0) {
        throw 'SIMION launch numerics must be positive.'
    }
    [pscustomobject]@{
        name = $Name
        file_path = $SimionExe
        working_directory = $RunDirectory
        argument_list = @(
            '--nogui','--noprompt','fly',
            '--trajectory-quality',[string]$TrajectoryQuality,
            '--particles',$Fly2Path,
            '--programs','1',
            '--retain-trajectories','0',
            '--adjustable',"transport_rf_steps_per_period=$RfStepsPerPeriod",
            $IobPath
        )
        stdout = Join-Path $LogDir 'simion_stdout.txt'
        stderr = Join-Path $LogDir 'simion_stderr.txt'
        environment = @{
            MULTIPOLE_SIMION_RUN_CONFIG_LUA = $RunConfigLua
            MULTIPOLE_SIMION_RF_DRIVE_KERNEL_LUA = $RfDriveKernelPath
            RFQUAD_SIMION_REFERENCE_REPORT = $IobReport
            RFQUAD_SIMION_REFERENCE_IOB = $IobPath
        }
    }
}

function Get-RfSimionFlyArgumentIdentity {
    param([Parameter(Mandatory)]$CoreConfig)
    # Keep actual native switches while removing owner-specific locations.
    $native=New-RfSimionFlyProcessSpecification -Name '@case' -SimionExe '@simion' -RunDirectory '@directory' `
        -IobPath '@iob' -Fly2Path '@fly2' -RunConfigLua '@config' -IobReport '@report' -LogDir '.' `
        -TrajectoryQuality ([int]$CoreConfig.trajectory_quality) -RfStepsPerPeriod ([int]$CoreConfig.rf_steps_per_period) -RfDriveKernelPath '@kernel'
    return @($native.argument_list)
}

function Invoke-RfSimionParticleBatchWave {
    [CmdletBinding()]
    param(
        [AllowNull()]$HostLease,
        [Parameter(Mandatory = $true)][string]$SimionExe,
        [Parameter(Mandatory = $true)][string]$RunDirectory,
        [Parameter(Mandatory = $true)][string]$IobPath,
        [Parameter(Mandatory = $true)][string]$RootFly2Path,
        [Parameter(Mandatory = $true)][string]$IobBuilderScript,
        [Parameter(Mandatory = $true)][string]$ProgramSourcePath,
        [Parameter(Mandatory = $true)][string]$RootRunConfigLua,
        [Parameter(Mandatory = $true)][string]$InspectScript,
        [Parameter(Mandatory = $true)][string]$IobReport,
        [Parameter(Mandatory = $true)][string]$LogDir,
        [Parameter(Mandatory = $true)][int]$TrajectoryQuality,
        [Parameter(Mandatory = $true)][int]$RfStepsPerPeriod,
        [Parameter(Mandatory = $true)][object[]]$BatchRuns,
        [Parameter(Mandatory = $true)][string]$BatchPlanPath,
        [Parameter(Mandatory = $true)][string]$DispatchPlanPath,
        [Parameter(Mandatory = $true)][string]$RunDir,
        [Parameter(Mandatory = $true)][string]$UsagePath,
        [Parameter(Mandatory = $true)][string]$PythonExe,
        [Parameter(Mandatory = $true)][string]$RepositoryRoot,
        $FirstSpecification = $null,
        [scriptblock]$Replan = $null,
        [scriptblock]$PrepareAfterObservation = $null,
        [switch]$Prepared,
        [hashtable]$ContinuationUnits=@{},
        [string]$CaseName='',
        [Collections.Generic.List[string]]$CompletionOutputs=$null,
        [string]$TrajectoryRetentionClass='compact',
        [Collections.Generic.List[object]]$NativeOperations=$null,
        $PreparedFieldEvidence=$null,
        [string]$RfDriveKernelPath='',
        [string]$TrackedScratch='',
        [string]$PhysicalRunDir=''
    )

    if ($BatchRuns.Count -eq 0) { throw 'SIMION particle batch wave requires at least one batch.' }
    $pendingRuns=@($BatchRuns|Where-Object{$ContinuationUnits.Count-eq0-or-not$ContinuationUnits.ContainsKey(('{0}.batch_{1:D2}'-f$CaseName,[int]$_.batch.index))})
    if($null-ne$PreparedFieldEvidence){
        if(-not$Prepared-or-not$CaseName-or-not$pendingRuns.Count){
            throw 'RF Fly field attestation requires a prepared wave with live batches.'
        }
        if($null-ne$FirstSpecification){
            Assert-RfSimionPreparedFlySpecification -Specification $FirstSpecification -FieldEvidence $PreparedFieldEvidence
        }
    }
    foreach($batchRun in $(if($ContinuationUnits.Count){$BatchRuns}else{@()})){
        $key=('{0}.batch_{1:D2}'-f$CaseName,[int]$batchRun.batch.index)
        if(-not$ContinuationUnits.ContainsKey($key)){continue}
        $paths=@($ContinuationUnits[$key].terminal_outputs|ForEach-Object{[string]$_.path})
        $kinds=@('state','summary')
        if($TrajectoryRetentionClass-ne'compact'){$kinds+='trajectory'}
        if($batchRun.PSObject.Properties['mechanical']-and$batchRun.mechanical){$kinds+='mechanical'}
        foreach($kind in $kinds){
            $leaf=[IO.Path]::GetFileName([string]$batchRun.$kind)
            $matches=@($paths|Where-Object{[IO.Path]::GetFileName($_)-ceq$leaf})
            if($matches.Count-ne1){throw "RF reused $kind output is ambiguous."}
            $batchRun.$kind=$matches[0]
        }
    }
    if (-not $Prepared -and $pendingRuns.Count) {
        Initialize-RfSimionPaBasis -SimionExe $SimionExe -RunDirectory $RunDirectory -HostLease $HostLease | Write-Host
        Initialize-RfSimionPreparedBatch -SimionExe $SimionExe -RunDirectory $RunDirectory `
            -IobPath $IobPath -Fly2Path $RootFly2Path -IobBuilderScript $IobBuilderScript `
            -ProgramSourcePath $ProgramSourcePath -RunConfigLua $RootRunConfigLua `
            -InspectScript $InspectScript -IobReport $IobReport -LogDir $LogDir -RfDriveKernelPath $RfDriveKernelPath | Write-Host
    }
    if (-not $Prepared -and $pendingRuns.Count) {
        $HostLease = Update-HostResourceStage -Lease $HostLease -Stage flight `
          -Budget (Get-HostResourceBudget -Role SIMION -Stage flight) -RetainedMemoryBytes 0
    }
    $batchState=[pscustomobject]@{runs=@($BatchRuns)}
    $prepare = {
        param($observed)
        $preparedBatches = if ($null -ne $observed) { @(& $PrepareAfterObservation $observed) } else { @($BatchRuns) }
        if ($preparedBatches.Count -eq 0) { throw 'SIMION particle batch preparation returned no batches.' }
        $batchState.runs=@($preparedBatches)
        $specifications = @($preparedBatches | Where-Object{$ContinuationUnits.Count-eq0-or-not$ContinuationUnits.ContainsKey(('{0}.batch_{1:D2}'-f$CaseName,[int]$_.batch.index))} | ForEach-Object {
            $specification=New-RfSimionFlyProcessSpecification -Name ([string]$_.name) `
                -SimionExe $SimionExe -RunDirectory $RunDirectory -IobPath ([string]$_.config.iob) `
                -Fly2Path ([string]$_.config.fly2) -RunConfigLua ([string]$_.lua) -IobReport $IobReport `
                -LogDir ([string]$_.log_dir) -TrajectoryQuality ([int]$_.config.trajectory_quality) `
                -RfStepsPerPeriod ([int]$_.config.rf_steps_per_period) -RfDriveKernelPath $RfDriveKernelPath
            if($null-ne$PreparedFieldEvidence){
                Assert-RfSimionPreparedFlySpecification -Specification $specification -FieldEvidence $PreparedFieldEvidence
            }
            $specification|Add-Member -NotePropertyName scheduler_batch -NotePropertyValue $_.batch
            $specification
        })
        if ($null -ne $observed) { $specifications = @($specifications | Where-Object{$_.name-cne$observed.process_record.specification.name}) }
        return [pscustomobject]@{pending=$specifications;batch_runs=$preparedBatches}
    }
    $complete={
        param($record)
        if($null-ne$NativeOperations){
            if($null-eq$record.exit_code){throw 'RF Fly writer exit is unconfirmed.'}
            $NativeOperations.Add(@{operation_id=('fly:'+ [string]$record.specification.name);resource_release_id='simion';
                observation=@{exit_confirmed=$true;returncode=[int]$record.exit_code;
                    process_id=[int]$record.root_process_id;process_started_at_utc_ticks=[long]$record.root_process_started_at_utc_ticks}})
        }
        if(-not$CaseName){return}
        $matches=@($batchState.runs|Where-Object{$_.name-ceq$record.specification.name})
        if($matches.Count-ne1){throw 'RF completed worker is outside its frozen batch plan.'}
        Write-RfSimionPreparedBatchCompletion -Record $record -BatchRun $matches[0] -CaseName $CaseName `
            -RunDir $RunDir -PythonExe $PythonExe -RepositoryRoot $RepositoryRoot -Outputs $CompletionOutputs `
            -TrajectoryRetentionClass $TrajectoryRetentionClass -PreparedFieldEvidence $PreparedFieldEvidence
    }
    $meterRunDir=if($PhysicalRunDir){$PhysicalRunDir}else{$RunDir}
    $receipt = Invoke-SimionBatchPhase -DispatchPlanPath $DispatchPlanPath `
        -RunDir $meterRunDir -UsagePath $UsagePath -PrepareRemaining $prepare -TrackedScratch $TrackedScratch `
        -FirstSpecification $FirstSpecification -Replan $Replan -OnProcessCompleted $complete
    $BatchRuns = @($receipt.prepared.batch_runs)
    if ($receipt.resource_budget_exceeded) {
        throw 'SIMION particle batch wave reached sustained critical memory pressure.'
    }
    $failed = @($receipt.processes | Where-Object { $null -ne $_.exit_code -and [int]$_.exit_code -ne 0 })
    if ($failed.Count -gt 0) { throw "SIMION particle batch wave failed: $($failed.name -join ', ')" }
    Push-Location $RepositoryRoot
    try {
        $mergeRoles=@('state')
        if($TrajectoryRetentionClass-ne'compact'){$mergeRoles+='trajectory'}
        if($BatchRuns[0].PSObject.Properties['mechanical']-and$BatchRuns[0].mechanical){$mergeRoles+='mechanical'}
        foreach ($role in $mergeRoles) {
            $output=$BatchRuns[0].("merged_$role")
            if($BatchRuns.Count-eq1-and[IO.Path]::GetFullPath($BatchRuns[0].$role)-ieq[IO.Path]::GetFullPath($output)){continue}
            $arguments=@('-m','msplatform.io.rf_simion_observations',$role,'--output',$output)
            foreach ($batchRun in $BatchRuns) {
                $offset=[int]$batchRun.batch.simion_particle_id_offset
                $count=[int]$batchRun.batch.particle_id_max-[int]$batchRun.batch.particle_id_min+1
                $arguments+=@('--batch',[string]$batchRun.$role,[string]$offset,[string]$count)
            }
            & $PythonExe @arguments | Out-Null
            if ($LASTEXITCODE -ne 0) { throw "SIMION prepared typed $role merge failed." }
        }
        $summaryArguments = @('-m','msplatform.adapters.simion.particle_batch_io','--merge-summaries',
            '--batch-plan',$BatchPlanPath,'--output',$BatchRuns[0].merged_summary)
        foreach ($batchRun in $BatchRuns) { $summaryArguments += @('--batch-summary',$batchRun.summary) }
        if($BatchRuns.Count-ne1-or[IO.Path]::GetFullPath($BatchRuns[0].summary)-ine[IO.Path]::GetFullPath($BatchRuns[0].merged_summary)){
            & $PythonExe @summaryArguments | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'SIMION shared summary merge failed.' }
        }
    } finally {
        Pop-Location
    }
    return $receipt
}

function Update-RfSimionDispatchAfterInitialObservation {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)][string]$PythonExe,
        [Parameter(Mandatory = $true)][string]$RepositoryRoot,
        [Parameter(Mandatory = $true)][string]$DispatchRequestPath,
        [Parameter(Mandatory = $true)][string]$ResourceProfilesPath,
        [Parameter(Mandatory = $true)][string]$DispatchPlanPath,
        [Parameter(Mandatory = $true)][string]$BatchPlanPath,
        [Parameter(Mandatory = $true)]$Observation
    )
    if ([int64]$Observation.observed_peak_process_tree_working_set_bytes -lt 1) {
        throw 'The initial SIMION observation batch did not produce a usable resource observation.'
    }
    $arguments = @(
        '-m','msplatform.execution.simion_dispatch','--request',$DispatchRequestPath,
        '--profiles',$ResourceProfilesPath,'--output',$DispatchPlanPath,
        '--available-memory-bytes',([string]$Observation.available_memory_bytes),
        '--total-physical-memory-bytes',([string]$Observation.total_physical_memory_bytes),
        '--observed-initial-peak-bytes',([string]$Observation.observed_peak_process_tree_working_set_bytes),
        '--observed-initial-cpu-percent',([string]$Observation.observed_process_cpu_percent),
        '--observed-background-cpu-percent',([string]$Observation.observed_background_cpu_percent)
    )
    if ($Observation.completed_naturally) { $arguments += '--first-batch-completed' }
    Push-Location $RepositoryRoot
    try {
        & $PythonExe @arguments | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'SIMION initial-observation dispatch replanning failed.' }
        & $PythonExe -m msplatform.execution.partitioning --from-dispatch-plan $DispatchPlanPath `
            --output $BatchPlanPath | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'SIMION initial-observation particle batch planning failed.' }
    } finally {
        Pop-Location
    }
    return [pscustomobject]@{
        dispatch = Get-Content -LiteralPath $DispatchPlanPath -Raw -Encoding UTF8 | ConvertFrom-Json
        batches = Get-Content -LiteralPath $BatchPlanPath -Raw -Encoding UTF8 | ConvertFrom-Json
    }
}

function Invoke-RfSimionAdaptiveBatchWave {
    <# Preserve the initial observation batch across replanning; workflows own batch inputs. #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][hashtable]$WaveArguments,
        [Parameter(Mandatory)][ref]$BatchRuns,
        [Parameter(Mandatory)]$DispatchPlan,
        [Parameter(Mandatory)][string]$DispatchRequestPath,
        [Parameter(Mandatory)][string]$ResourceProfilesPath,
        [Parameter(Mandatory)][scriptblock]$PrepareReplannedBatches,
        [Parameter(Mandatory)]$RunConfig,
        [Parameter(Mandatory)][string]$RunConfigPath
    )
    $arguments = $WaveArguments.Clone()
    $continuing=$arguments.ContainsKey('ContinuationRequested')-and[bool]$arguments.ContinuationRequested
    $arguments.Remove('ContinuationRequested')
    $declaredBinding=$RunConfig['inputs'] -and $RunConfig['inputs']['simion_fly_pa_binding']
    if($arguments.ContainsKey('PreparedFieldBinding')){
        if(-not$arguments.ContainsKey('Prepared')-or-not[bool]$arguments.Prepared){
            throw 'RF Fly field authority must already be prepared before the wave.'
        }
        $bindingArguments=@{BindingRecord=$arguments.PreparedFieldBinding;RunConfig=$RunConfig;IobPath=$arguments.IobPath}
        $arguments.PreparedFieldEvidence=Resolve-RfSimionPreparedFieldBinding @bindingArguments
        [void]$arguments.Remove('PreparedFieldBinding')
    }elseif($declaredBinding){
        throw 'RF Fly owner declared a field binding but did not pass it to the wave.'
    }
    $batchRunsRef = $BatchRuns
    $missing=@($arguments.BatchRuns|Where-Object{-not$arguments.ContainsKey('ContinuationUnits')-or
        -not$arguments.ContinuationUnits.ContainsKey(('{0}.batch_{1:D2}'-f$arguments.CaseName,[int]$_.batch.index))})
    $observed = $missing.Count-gt0-and[string]$DispatchPlan.estimation.kind -eq 'initial_observation'
    if ($observed) {
        if(-not$arguments.ContainsKey('Prepared')-or-not[bool]$arguments.Prepared){
        Initialize-RfSimionPaBasis -SimionExe $arguments.SimionExe -RunDirectory $arguments.RunDirectory -HostLease $arguments.HostLease | Write-Host
        Initialize-RfSimionPreparedBatch -SimionExe $arguments.SimionExe -RunDirectory $arguments.RunDirectory `
            -IobPath $arguments.IobPath -Fly2Path $arguments.RootFly2Path -IobBuilderScript $arguments.IobBuilderScript `
            -ProgramSourcePath $arguments.ProgramSourcePath -RunConfigLua $arguments.RootRunConfigLua `
            -InspectScript $arguments.InspectScript -IobReport $arguments.IobReport -LogDir $arguments.LogDir -RfDriveKernelPath $arguments.RfDriveKernelPath | Write-Host
        }
        $arguments.HostLease = Update-HostResourceStage -Lease $arguments.HostLease -Stage flight `
            -Budget (Get-HostResourceBudget -Role SIMION -Stage flight) -RetainedMemoryBytes 0
        $first = if($continuing){@($missing|Sort-Object -Descending -Property @{Expression={[int]$_.batch.particle_id_max-[int]$_.batch.particle_id_min+1}})[0]}else{$arguments.BatchRuns[0]}
        $spec = New-RfSimionFlyProcessSpecification -Name $first.name `
            -SimionExe $arguments.SimionExe -RunDirectory $arguments.RunDirectory -IobPath $first.config.iob `
            -Fly2Path $first.config.fly2 -RunConfigLua $first.lua -IobReport $arguments.IobReport -LogDir $first.log_dir `
            -TrajectoryQuality $first.config.trajectory_quality -RfStepsPerPeriod $first.config.rf_steps_per_period -RfDriveKernelPath $arguments.RfDriveKernelPath
        if($arguments.ContainsKey('PreparedFieldEvidence')){
            Assert-RfSimionPreparedFlySpecification -Specification $spec -FieldEvidence $arguments.PreparedFieldEvidence
        }
        if($first.PSObject.Properties.Name-contains'batch'-or($first-is[Collections.IDictionary]-and$first.Contains('batch'))){
            $spec|Add-Member -NotePropertyName scheduler_batch -NotePropertyValue $first.batch
        }
        $replanState = [pscustomobject]@{batches = @()}
        $replan = {
        param($observation)
        if($continuing){
            $calibrate=@('-m','msplatform.execution.simion_dispatch','--recovered-missing-plan',$arguments.DispatchPlanPath,
                '--output',$arguments.DispatchPlanPath,'--available-memory-bytes',[string]$observation.available_memory_bytes,
                '--total-physical-memory-bytes',[string]$observation.total_physical_memory_bytes,
                '--observed-initial-peak-bytes',[string]$observation.observed_peak_process_tree_working_set_bytes,
                '--observed-initial-cpu-percent',[string]$observation.observed_process_cpu_percent,
                '--observed-background-cpu-percent',[string]$observation.observed_background_cpu_percent)
            if($observation.completed_naturally){$calibrate+='--first-batch-completed'}
            Push-Location $arguments.RepositoryRoot
            try{& $arguments.PythonExe @calibrate|Out-Null;if($LASTEXITCODE-ne0){throw 'RF missing-batch observation failed.'}}finally{Pop-Location}
            $replanState.batches=@($arguments.BatchRuns)
            return
        }
        $replanned = Update-RfSimionDispatchAfterInitialObservation `
            -PythonExe $arguments.PythonExe -RepositoryRoot $arguments.RepositoryRoot `
            -DispatchRequestPath $DispatchRequestPath -ResourceProfilesPath $ResourceProfilesPath `
            -DispatchPlanPath $arguments.DispatchPlanPath -BatchPlanPath $arguments.BatchPlanPath `
            -Observation $observation
        $replanState.batches = @(& $PrepareReplannedBatches $replanned.batches)
        $batchRunsRef.Value = $replanState.batches
        $RunConfig.execution_batch_count = [int]$replanned.batches.batch_count
        $RunConfig | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $RunConfigPath -Encoding UTF8
        }
        $arguments.FirstSpecification = $spec
        $arguments.Replan = $replan
        $arguments.PrepareAfterObservation = { param($observed) return @($replanState.batches) }
        $arguments.Prepared = $true
    }
    elseif($missing.Count-gt0-and$arguments.ContainsKey('Prepared')-and[bool]$arguments.Prepared){
        $arguments.HostLease=Update-HostResourceStage -Lease $arguments.HostLease -Stage flight `
            -Budget (Get-HostResourceBudget -Role SIMION -Stage flight) -RetainedMemoryBytes 0
    }
    $receipt = Invoke-RfSimionParticleBatchWave @arguments
    $lease=$arguments.HostLease
    if($null-ne$lease){
        $role=if($missing.Count){'SIMION'}else{'GATE'}
        $lease = Update-HostResourceStage -Lease $lease -Stage postprocess `
            -Budget (Get-HostResourceBudget -Role $role -Stage postprocess) -RetainedMemoryBytes 0
        if($missing.Count){
            $meterRunDir=if($arguments.PhysicalRunDir){$arguments.PhysicalRunDir}else{$arguments.RunDir}
            Complete-ResourceUsage -RunDir $meterRunDir -UsagePath $arguments.UsagePath | Out-Null
        }
    }
    $profile = $null
    if ($observed -and -not$continuing) {
        $profile = Join-Path (Split-Path -Parent $arguments.UsagePath) 'simion_resource_profile.json'
        Push-Location $arguments.RepositoryRoot
        try {
            & $arguments.PythonExe -m msplatform.execution.resource_profile publish --run-id $RunConfig.run_id `
                --resource-usage $arguments.UsagePath --dispatch-plan $arguments.DispatchPlanPath --output $profile | Write-Host
            if ($LASTEXITCODE -ne 0) { throw 'SIMION resource profile publication failed.' }
        } finally { Pop-Location }
    }
    return [pscustomobject]@{
        receipt = $receipt; lease = $lease; batches = $BatchRuns.Value; resource_profile = $profile
    }
}
