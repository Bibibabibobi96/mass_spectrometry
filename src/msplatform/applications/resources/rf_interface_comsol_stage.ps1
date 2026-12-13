[CmdletBinding(DefaultParameterSetName="Run")]
param(
    [Parameter(Mandatory = $true)][string]$WorkspaceRoot,
    [Parameter(Mandatory = $true)][string]$ArtifactRootPath,
    [Parameter(Mandatory = $true,ParameterSetName="Run")][string]$ScientificModePath,
    [Parameter(Mandatory = $true,ParameterSetName="Run")][string]$InterfaceContractPath,
    [Parameter(Mandatory = $true,ParameterSetName="Run")][string]$OfficialSolverNumericsContractPath,
    [Parameter(Mandatory=$true)][string]$RunId,
    [Parameter(Mandatory = $true,ParameterSetName="Run")][string]$ParticleTablePath,
    [Parameter(Mandatory = $true,ParameterSetName="Run")][string]$ParticleBundleMetadataPath,
    [Parameter(Mandatory = $true,ParameterSetName="Run")][string]$SourceFamilyPath,
    [Parameter(Mandatory = $true,ParameterSetName="Run")][string]$ParticleDistributionPath,
    [Parameter(Mandatory = $true,ParameterSetName="Run")][string]$SolverNumericsContractPath,
    [Parameter(Mandatory = $true,ParameterSetName="Run")][string]$SolverNumericsProfileId,
    [string]$NumericalExperimentId = '',
    [Parameter(Mandatory = $true,ParameterSetName="Run")][string]$OperatingPoint,
    [Parameter(Mandatory=$true)][string]$PythonExe,
    [switch]$ReleaseConstructionGate,
    [Parameter(Mandatory,ParameterSetName='Run')][Parameter(Mandatory,ParameterSetName='Analyze')][string]$LimitsPath,
    [Parameter(Mandatory,ParameterSetName='Analyze')][switch]$AnalyzeOnly,
    [Parameter(Mandatory,ParameterSetName='Analyze')][string]$ParentManifestPath,
    [Parameter(ParameterSetName='Analyze')][string]$StoppedReceiptPath='',
    [ValidateRange(1,3)][int]$StartupAttempts=1,
    [string]$ResultPath='',
    [Parameter(Mandatory=$true)][string]$StoreWorkerRequest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$workspaceRoot = (Resolve-Path -LiteralPath $WorkspaceRoot).Path
$artifactRootPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ArtifactRootPath)
$python = [IO.Path]::GetFullPath($PythonExe)
$packageRootText = & $python -I -B -c 'from importlib.resources import files;print(files("msplatform"))'
if ($LASTEXITCODE -ne 0) { throw 'Installed msplatform package is unavailable.' }
$packageRoot = (Resolve-Path -LiteralPath $packageRootText).Path
$repoRoot=Split-Path -Parent $packageRoot
$projectRoot = Join-Path $packageRoot 'components/rf_multipole'
. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')
. (Join-Path $packageRoot 'execution/resources/rf_store_worker.ps1')
$storeRequest=Read-RfStoreWorkerRequest -Path $StoreWorkerRequest
$package=New-RfStoreWorkerPackage -Request $storeRequest
$nativeScratch=[string]$package.native_work
$configDraft=[string]$package.configuration_contribution
if (-not $nativeScratch -or -not (Test-Path -LiteralPath $nativeScratch -PathType Container) -or
    $configDraft -cne (Join-Path $nativeScratch 'rf_run_configuration.json')) {
    throw 'COMSOL interface requires its Store-owned private configuration.'
}
function Read-InterfaceExecutionLimits {
    param([string]$Path)
    if(-not(Test-Path -LiteralPath $Path -PathType Leaf)){throw 'Interface execution LimitsPath is missing.'}
    $value=Get-Content -LiteralPath $Path -Raw -Encoding UTF8|ConvertFrom-Json
    foreach($name in @('wall_clock_seconds','transient_run_directory_bytes','process_tree_working_set_bytes','minimum_system_available_memory_bytes')){
        $member=$value.PSObject.Properties[$name]
        if($null-eq$member-or$member.Value-is[bool]-or$member.Value-isnot[ValueType]-or[double]$member.Value-le0-or[double]$member.Value-ne[math]::Truncate([double]$member.Value)){throw "Explicit Limits $name must be a positive integer."}
    }
    return $value
}
. (Join-Path $packageRoot 'execution/resources/workspace_paths.ps1')
$pathContext=$storeRequest.package.path_context
$artifactRoot=[string]$pathContext.artifact_root
$Limits=Read-InterfaceExecutionLimits -Path $LimitsPath
$CommittedNewBytes=[long]$Limits.transient_run_directory_bytes
$executionResources = Join-Path $packageRoot 'execution/resources'
. (Join-Path $executionResources 'resource_process_support.ps1')
$hostContext = @{workspace=$workspaceRoot;python_executable=$python;host_state_path=[string]$pathContext.host_resource_state_path;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
$ResourceBudgets=@{}
foreach($stage in @('prepare','solver','postprocess')){$ResourceBudgets[$stage]=(Get-HostResourceBudget -Role COMSOL -Stage $stage).Clone()}
$ResourceBudgets.solver.memory_bytes=[long]$Limits.process_tree_working_set_bytes
. (Join-Path $packageRoot 'applications/resources/rf_comsol_numerics.ps1')
. (Join-Path $executionResources 'frozen_python_package.ps1')
. (Join-Path $packageRoot 'applications/resources/rf_design_publication.ps1')
$frozenPythonRelativePaths = Get-FrozenPythonPackageRelativePaths -SourceRoot $repoRoot -Python $python `
    -PythonPackages @(
        'src/msplatform/analysis',
        'src/msplatform/components/rf_multipole'
    ) `
    -PythonModules @(
        'src/msplatform/applications/rf_paired_source.py',
        'src/msplatform/io/release_state_table.py',
        'src/msplatform/io/rf_transport_observations.py',
        'src/msplatform/io/comsol_prepared_trajectory.py',
        'src/msplatform/io/comsol_deterministic_release_mapping.py',
        'src/msplatform/applications/rf_event_validation.py',
        'src/msplatform/results/rf_event_validation.py',
        'src/msplatform/adapters/simion/rf_ion11_source.py'
    ) `
    -RelativePaths @(
        'src/msplatform/applications/resources/rf_comsol_numerics.ps1',
        'src\msplatform\contracts\particle_count_policy.json'
    )
$executionCapacityPaths = @('inputs/frozen_python_package.ps1') +
    (Get-FrozenPythonPackageExecutionPaths -RelativePaths $frozenPythonRelativePaths)


. (Join-Path $packageRoot 'adapters/comsol/launcher/rf_interface_task.ps1')

function Read-InterfaceGuiParityReport {
    param([long[]]$ExpectedParticleIds,[Parameter(Mandatory)][string]$ObservationRoot,
      [int]$ExpectedHits=-1,[bool]$RequireAcceptance=$true)
    $jsonPath=Join-Path $ObservationRoot 'gui_verification.json'
    if(-not(Test-Path -LiteralPath $jsonPath -PathType Leaf)){
        if((Test-Path -LiteralPath (Join-Path $ObservationRoot 'gui_observations_saved.mat') -PathType Leaf)-and
           (Test-Path -LiteralPath (Join-Path $ObservationRoot 'gui_observations_computed.mat') -PathType Leaf)){
            throw 'GUI diagnostic JSON is missing; retained MAT observations can be loaded and compared by compare_rf_gui_observations without COMSOL. Repair analysis in a new owner; do not repeat Compute.'
        }
        throw 'GUI post-Compute observations are missing; inspect its native completion and declared artifacts. A saved pre-GUI model cannot recreate the missing recomputed states; obtain them only through an explicitly requested new GUI action.'
    }
    $value=Get-Content -LiteralPath $jsonPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable -Depth 64
    if($value.role-cne'rf_interface_gui_parity'-or$value.status-notin@('PASS','FAIL')-or
       $value.source_binding_verified-isnot[bool]-or-not$value.source_binding_verified-or
       $value.gui_operation_completed-isnot[bool]-or-not$value.gui_operation_completed-or
       $value.original_acceptance_verified-isnot[bool]-or
       $value.observed_state_parity_verified-isnot[bool]-or$value.observed_state_parity_verified-or
       $value.numerical_equivalence_status-cne'NOT_EVALUATED'-or
       $value.native_birth_echo_unavailable_saved_observation-isnot[bool]-or$value.scientific_result-cne'NOT_EVALUATED'){
        throw 'GUI operation/source binding, echo availability or numerical qualification scope is unconfirmed.'
    }
    $ids=@($value.particle_ids)
    if($ids.Count-ne$ExpectedParticleIds.Count-or$value.particles-ne$ids.Count-or
       @($ids|Select-Object -Unique).Count-ne$ids.Count-or
       (($ids|Sort-Object)-join',')-cne(($ExpectedParticleIds|Sort-Object)-join',')-or
       @($value.terminal_outcomes).Count-ne$ids.Count){throw 'GUI report does not cover the complete original mother population.'}
    $acceptance=$value.original_acceptance
    if($acceptance.particles-ne$ids.Count-or$acceptance.expected_particles-ne$ids.Count-or
       $acceptance.hits-isnot[ValueType]-or$acceptance.expected_hits-isnot[ValueType]-or
       $acceptance.hits-lt0-or$acceptance.hits-gt$ids.Count-or$acceptance.hits-ne[math]::Truncate($acceptance.hits)-or
       $acceptance.expected_hits-lt0-or$acceptance.expected_hits-gt$ids.Count-or$acceptance.expected_hits-ne[math]::Truncate($acceptance.expected_hits)-or
       ($ExpectedHits-ge0-and$acceptance.expected_hits-ne$ExpectedHits)-or
       $value.original_acceptance_verified-ne($acceptance.hits-eq$acceptance.expected_hits)-or
       ($value.status-eq'PASS')-ne$value.original_acceptance_verified){throw 'GUI original count/hit acceptance is contradictory.'}
    foreach($name in @('common_stored_time_count','compared_finite_state_count','active_mask_difference_count','terminal_observation_difference_count','project_outcome_difference_count')){
        if($value[$name]-isnot[ValueType]-or$value[$name]-is[bool]-or$value[$name]-lt0-or
           [double]::IsNaN([double]$value[$name])-or[double]::IsInfinity([double]$value[$name])-or
           $value[$name]-ne[math]::Truncate($value[$name])){throw 'GUI diagnostic count is invalid.'}
    }
    foreach($name in @('maximum_position_error_mm','maximum_velocity_error_m_s','rms_position_component_error_mm','rms_velocity_component_error_m_s')){
        $errorValue=$value[$name]
        if($value.compared_finite_state_count-eq0-and($null-eq$errorValue-or($errorValue-is[Array]-and$errorValue.Count-eq0))){continue}
        if($errorValue-isnot[ValueType]-or$errorValue-is[bool]-or[double]::IsNaN([double]$errorValue)-or
           [double]::IsInfinity([double]$errorValue)-or$errorValue-lt0){throw 'GUI observed-state diagnostic is invalid.'}
    }
    if((@($value.snapshot_files)-join',')-cne'gui_observations_saved.mat,gui_observations_computed.mat'){throw 'GUI snapshot roles differ.'}
    foreach($name in $value.snapshot_files){
        $file=Join-Path $ObservationRoot $name
        if(-not(Test-Path -LiteralPath $file -PathType Leaf)-or(Get-Item $file).Length-le0){throw 'GUI original observations are missing; no zero-Compute analysis is possible.'}
    }
    if($RequireAcceptance-and-not$value.original_acceptance_verified){throw 'GUI original count/hit acceptance failed; preserve FAIL and observations, do not rerun Compute for analysis.'}
    return $value
}
function Get-InterfaceGuiSummary {
    param([Parameter(Mandatory)]$GuiParity,[string]$Report)
    $compact=[ordered]@{
        role=$guiParity.role;status=$guiParity.status;scientific_result=$guiParity.scientific_result
        source_binding_verified=$guiParity.source_binding_verified
        gui_operation_completed=$guiParity.gui_operation_completed
        original_acceptance_verified=$guiParity.original_acceptance_verified
        observed_state_parity_verified=$guiParity.observed_state_parity_verified
        numerical_equivalence_status=$guiParity.numerical_equivalence_status
        native_birth_echo_unavailable_saved_observation=$guiParity.native_birth_echo_unavailable_saved_observation
        particles=$guiParity.particles
        common_stored_time_count=$guiParity.common_stored_time_count
        compared_finite_state_count=$guiParity.compared_finite_state_count
        active_mask_difference_count=$guiParity.active_mask_difference_count
        terminal_observation_difference_count=$guiParity.terminal_observation_difference_count
        project_outcome_difference_count=$guiParity.project_outcome_difference_count
        maximum_position_error_mm=$(if($guiParity.compared_finite_state_count){$guiParity.maximum_position_error_mm})
        maximum_velocity_error_m_s=$(if($guiParity.compared_finite_state_count){$guiParity.maximum_velocity_error_m_s})
        rms_position_component_error_mm=$(if($guiParity.compared_finite_state_count){$guiParity.rms_position_component_error_mm})
        rms_velocity_component_error_m_s=$(if($guiParity.compared_finite_state_count){$guiParity.rms_velocity_component_error_m_s})
        original_acceptance=[ordered]@{
            particles=$guiParity.original_acceptance.particles;expected_particles=$guiParity.original_acceptance.expected_particles
            hits=$guiParity.original_acceptance.hits;expected_hits=$guiParity.original_acceptance.expected_hits
        }
    }
    if($Report){$compact.report=$Report}
    return $compact
}
function Write-InterfaceCompletion {
    param([string]$Status,[Collections.IDictionary]$Summary,[string[]]$Outputs=@(),$Failure=$null)
    $operations=[Collections.Generic.List[object]]::new();$releases=[Collections.Generic.List[object]]::new()
    $usage=@();$confirmed=$false
    try{
        if($ownerState.writer_unknown){throw 'Analysis writer completion is unknown.'}
        foreach($call in $ownerState.calls){
            $receipt=Read-InterfaceStoppedNativeReceipt -Path $call.receipt -ExpectedRunId $RunId -AllowFailed:($Status-ne'success')
            $release=$receipt.host_release
            $id=if($release.inherited){[string]$release.token}else{'interface-'+$call.stage}
            # A common inherited grant is one release, not one launcher process.
            # Keep each complete launcher receipt on disk and attach its own operations below.
            $hostReceipt=@{host_release=[ordered]@{inherited=$release.inherited;token=$release.token;result=$release.result;error=$release.error}}
            Add-RfStoreResourceRelease -ResourceReleases $releases -ReleaseId $id -Receipt $hostReceipt
            foreach($operation in $receipt.operations){$operations.Add(@{operation_id=($call.stage+'-'+$operation.operation_id);observation=$operation.observation;resource_release_id=$id})}
            if(Test-Path -LiteralPath $call.usage -PathType Leaf){$usage+=@{case_name=$call.stage;path=$call.usage}}
        }
        if($ownerState.Contains('analysis_operations')-and$ownerState.analysis_operations.Count){
            # Invoke-ResourceBudgetedProcess supplied actual Python PID/start/exit.
            # Unknown completion never reaches this release boundary.
            $released=Exit-HostResourceStage -Lease $lease -PassThru
            $hostReceipt=@{host_release=[ordered]@{inherited=[bool]$lease.inherited;token=[string]$lease.token;result=$released;error=$null}}
            $id=if($lease.inherited){[string]$lease.token}else{'postprocess'}
            Add-RfStoreResourceRelease -ResourceReleases $releases -ReleaseId $id -Receipt $hostReceipt
            foreach($operation in $ownerState.analysis_operations){$operation.resource_release_id=$id;$operations.Add($operation)}
            $ownerState.analysis_release=$hostReceipt
            foreach($item in $ownerState.analysis_usage){if(Test-Path $item.path -PathType Leaf){$usage+=$item}}
        }
        $completion=@{operations=@($operations.ToArray());resource_releases=@($releases.ToArray())}
        $confirmed=$true
    }catch{
        $ownerState.writer_unknown=$true
        $Summary.secondary_errors=@($_.Exception.Message);$Summary.recovery_action='inspect_writer_completion'
        $Summary.execution_status='writer_completion_unknown'
        if($null-ne$Failure){$Failure.Exception.Data['writer_completion_error']=[string]$_}
    }
    if($confirmed-and(Test-Path -LiteralPath $configDraft -PathType Leaf)){
        # Only stopped-writer completion canonicalizes declared reusable bindings.
        # Keep actual execution observations unchanged as historical facts.
        $configPath=$configDraft
        $persistentConfig=Get-Content -LiteralPath $configPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
        foreach($name in @('particle_state_wire','trajectory_wire','release_mapping_wire')){if($persistentConfig.Contains($name)){$persistentConfig.Remove($name)}}
        foreach($name in @('run_dir','results_dir','comsol_dir','runtime_dir','logs_dir')){
            if($persistentConfig.Contains($name)){$persistentConfig[$name]=Convert-RfStoreWorkerPath $workerPackage ([string]$persistentConfig[$name])}
        }
        foreach($name in @($persistentConfig.inputs.Keys)){
            if($persistentConfig.inputs[$name]-is[string]-and[IO.Path]::IsPathFullyQualified($persistentConfig.inputs[$name])){
                $persistentConfig.inputs[$name]=Convert-RfStoreWorkerPath $workerPackage $persistentConfig.inputs[$name]
            }
        }
        if($persistentConfig.Contains('frozen_python')-and$persistentConfig.frozen_python.Contains('package')){
            $frozen=$persistentConfig.frozen_python.package
            $frozen.code_root=Convert-RfStoreWorkerPath $workerPackage ([string]$frozen.code_root)
            $frozen.package_roots=@($frozen.package_roots|ForEach-Object{Convert-RfStoreWorkerPath $workerPackage ([string]$_)})
            foreach($file in $frozen.files){$file.path=Convert-RfStoreWorkerPath $workerPackage ([string]$file.path)}
        }
        Write-RunJson -Atomic -Path $configPath -Value $persistentConfig -Depth 64
    }
    $Summary.native_wrapper_calls=@($ownerState.calls.ToArray())
    $Summary.completed_computations=@()
    foreach($call in $ownerState.calls){
        if($call.stage-eq'native'-and$call.wrapper_returned-and-not$call.Contains('wrapper_error')){
            $metadataPath=Join-Path $workerPackage.run_directory 'results/solver_raw_metadata.json'
            $savedModel=Join-Path $workerPackage.run_directory 'comsol/rf_multipole_ion_optics__model.mph'
            if((Test-Path $metadataPath -PathType Leaf)-and(Test-Path $savedModel -PathType Leaf)){
                $metadata=Get-Content $metadataPath -Raw -Encoding UTF8|ConvertFrom-Json
                if($metadata.raw_solution_persisted){$Summary.completed_computations+=@{stage='native_transport';model_path=$savedModel;raw_metadata_path=$metadataPath;gui_verified=(@($ownerState.calls|Where-Object{$_.stage-eq'gui'-and$_.wrapper_returned-and-not$_.Contains('wrapper_error')}).Count-gt0)}}
            }
        }
    }
    if($Summary.Contains('failure_stage')){$Summary.execution_failure_stage=$Summary.failure_stage}
    if($ownerState.calls.Count-eq0-and-not$ownerState.Contains('analysis_operations')){$ownerState.prepare_seconds=$ownerState.timer.Elapsed.TotalSeconds}
    $timings=@{prepare=$ownerState.prepare_seconds};[double]$nativeSeconds=0
    foreach($call in $ownerState.calls){$timings[$call.stage]=$call.elapsed_seconds;$nativeSeconds+=$call.elapsed_seconds}
    $timings.analysis_and_validation=[math]::Max(0,$ownerState.timer.Elapsed.TotalSeconds-$ownerState.prepare_seconds-$nativeSeconds)
    $Summary.phase_timings_seconds=$timings
    $Summary.total_elapsed_seconds=$ownerState.timer.Elapsed.TotalSeconds
    $ownerState.finalization_started=$true
    $actual=@($Outputs|Where-Object{Test-Path -LiteralPath $_ -PathType Leaf})
    $required=@($actual|Where-Object{$ownerState.Contains('release_mapping_target')-and
        $_-ceq$ownerState.release_mapping_target})
    # Native solutions follow the declared solver_review policy; SIMION trace
    # PreservePaths is not a native-model retention exception.
    if($confirmed){Write-RunJson -Atomic -Path (Join-Path $workerPackage.run_directory 'summary.json') -Value $Summary -Depth 64}
    if($confirmed){
      Write-RfStoreWorkerCompletion -Request $storeRequest -Status $Status -Summary $Summary `
        -OutputPaths $actual -RequiredOutputPaths $required -WriterCompletion $completion `
        -WritersStopped $true -OriginalFailure $Failure
    }
    Write-Output "INTERFACE_WORKFLOW_RESULT=$($workerPackage.result_path)"
}
function Read-InterfaceStoppedNativeReceipt {
    param([string]$Path,[string]$ExpectedRunId,[switch]$AllowFailed)
    $receipt=Get-Content -LiteralPath $Path -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    if($receipt.role-cne'comsol_launcher_completion'-or$receipt.run_id-cne$ExpectedRunId-or
       $null-ne$receipt.host_release.error-or-not@($receipt.operations).Count){
        throw 'COMSOL native interface writer has no stopped receipt.'
    }
    foreach($operation in $receipt.operations){
        $process=$operation.observation
        if($process.exit_confirmed-isnot[bool]-or-not$process.exit_confirmed-or$null-eq$process.returncode-or
           $process.process_id-le0-or$process.process_started_at_utc_ticks-le0){
            throw 'COMSOL native interface writer exit identity is unconfirmed.'
        }
    }
    $release=$receipt.host_release
    if($release.inherited-isnot[bool]-or-not$release.token-or
       ($release.inherited-and$null-ne$release.result)-or
       (-not$release.inherited-and($null-eq$release.result-or$release.result.status-cne'released'-or
        $release.result.token-cne$release.token))){throw 'COMSOL native interface host release is unconfirmed.'}
    if(-not$AllowFailed-and$receipt.operations[-1].observation.returncode-ne0){throw 'COMSOL native interface final operation failed.'}
    return $receipt
}

function Open-InterfaceRawSourceEvidence {
    param([string]$ArtifactRunDir,[int]$ExpectedParticles,[string]$MappingPath,[string]$GuiMapping)
    $path=Join-Path $ArtifactRunDir 'results/solver_raw_metadata.json'
    $hold=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    $mappingHold=$null;$guiHold=$null
    try {
        $raw=Get-Content -LiteralPath $path -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
        if($raw.role-cne'rf_quadrupole_comsol_raw_solver_metadata'-or
           $raw['release_mapping_format']-cne'comsol_deterministic_release_mapping_parquet_v1'-or$raw.Contains('source_ids')){
            throw 'RF interface raw source evidence is incomplete.'
        }
        $mappingHold=[IO.File]::Open($MappingPath,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
        $mapping=New-RfStoreFileRecord -Path $MappingPath
        Invoke-IsolatedFrozenPythonModule -Python $python -Package $frozenPythonPackage `
          -Module 'msplatform.io.comsol_deterministic_release_mapping' `
          -Arguments @('project','--mapping',$mapping.path,'--expected-sha256',$mapping.sha256,'--output',$GuiMapping) `
          -DistributionNames @('pyarrow') -RequiredModuleNames @('msplatform.io.comsol_deterministic_release_mapping') `
          -ForbiddenRoots @($repoRoot)|Out-Null
        $guiHold=[IO.File]::Open($GuiMapping,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
        $guiRecord=New-RfStoreFileRecord -Path $GuiMapping
        $ids=@((Get-Content -LiteralPath $GuiMapping -Raw -Encoding UTF8|ConvertFrom-Json).source_ids)
        if($ids.Count-ne$ExpectedParticles-or
           @($ids|Where-Object{($_-isnot[int]-and$_-isnot[long])-or$_-le0}).Count-or
           @($ids|Sort-Object -Unique).Count-ne$ids.Count){
            throw 'RF interface raw source IDs do not match the declared cohort.'
        }
        return @{record=(New-RfStoreFileRecord -Path $path);stream=$hold;mapping=$mapping;mapping_stream=$mappingHold;
            gui_mapping=$guiRecord;gui_stream=$guiHold;gui_writer_unknown=$false;source_ids=$ids}
    } catch {
        if($null-ne$guiHold){$guiHold.Dispose()}
        if($null-ne$mappingHold){$mappingHold.Dispose()}
        $hold.Dispose()
        throw
    }
}


function Confirm-InterfaceGuiProjectionStopped {
    param([Collections.IDictionary]$Evidence,[Collections.IDictionary]$State,[string]$Path,[string]$RunId)
    try{
        $null=Read-InterfaceStoppedNativeReceipt -Path $Path -ExpectedRunId $RunId -AllowFailed
    }catch{
        $Evidence.gui_writer_unknown=$true
        $State.writer_unknown=$true
        throw
    }
    Assert-RfStoreFileRecord $Evidence.gui_mapping
}

function Get-InterfaceBoundTypedState {
    param([string]$Manifest,[string]$Root,[Collections.IDictionary]$Parameters)
    if(-not$Parameters.Contains('transport_table_format')-or
       $Parameters.transport_table_format-cne'rf_transport_parquet_v1'){
        throw 'AnalyzeOnly requires the exact published typed COMSOL state.'
    }
    $expected=Join-Path $Root 'results/particle_state.parquet'
    $parent=Get-Content -LiteralPath $Manifest -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    $bound=@($parent.outputs|Where-Object{[IO.Path]::GetFileName([string]$_.path)-ceq'particle_state.parquet'})
    if($bound.Count-ne1-or$bound[0].path-cne$expected){throw 'Parent typed COMSOL state is not bound to its stopped manifest.'}
    Assert-RfStoreFileRecord $bound[0]
    return $bound[0]
}

function Invoke-InterfacePostprocessChild {
    # SourceReferences validates the stopped checkpoint and obtains the existing
    # shared source protection before any native-stage dependency is consumed.
    $parent=(Resolve-Path -LiteralPath $ParentManifestPath).Path
    $parentRoot=Split-Path -Parent $parent
    if((Split-Path -Leaf $parent)-cne'run_manifest.json'){throw 'ParentManifestPath must name the original manifest.'}
    $references=@(@{manifest_record=(New-RfStoreFileRecord $parent)})
    if($StoppedReceiptPath){$references[0].stopped_receipt_record=New-RfStoreFileRecord (Resolve-Path -LiteralPath $StoppedReceiptPath).Path}
    $package=New-RfStoreWorkerPackage -Request $storeRequest
    $workerPackage=$package
    $phase='source_admission';$lease=$null
    $ownerState=@{calls=[Collections.Generic.List[object]]::new();writer_unknown=$false;finalization_started=$false;prepare_seconds=0.;timer=[Diagnostics.Stopwatch]::StartNew();analysis_operations=@();analysis_release=$null;analysis_usage=@()}
    $names=@('SIMULATION_PYTHON_EXE','MASS_SPECTROMETRY_ARTIFACT_ROOT','MASS_SPECTROMETRY_EXECUTION_ROOT','MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH')
    $saved=Save-RunEnvironment -Names $names
    try{
        $env:SIMULATION_PYTHON_EXE=$python
        $env:MASS_SPECTROMETRY_ARTIFACT_ROOT=[string]$pathContext.artifact_root
        $env:MASS_SPECTROMETRY_EXECUTION_ROOT=[string]$pathContext.execution_root
        $env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=[string]$pathContext.host_resource_state_path
        $entry=Join-Path $package.input_dir 'rf_interface_comsol_stage.ps1';$null=Copy-VerifiedRunInput -Source $PSCommandPath -Destination $entry
        $limitsFrozen=Join-Path $package.input_dir 'postprocess_limits.json';$null=Copy-VerifiedRunInput -Source $LimitsPath -Destination $limitsFrozen
        $budget=$ResourceBudgets.postprocess.Clone();$budget.memory_bytes=[long]$Limits.process_tree_working_set_bytes
        $budgetPath=Join-Path $package.input_dir 'postprocess_host_budget.json';Write-RunJson -Path $budgetPath -Value $budget
        $phase='completed_native_stage_validation'
        $config=Get-Content (Join-Path $parentRoot 'run_config.json') -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
        if($config.project-cne'rf_multipole_ion_optics'-or$config.mode-cne'transport_interface_readiness'-or
          $config.parameters.execution_stage-cne'full_particle_transport'){throw 'Parent has no interface native transport stage.'}
        $nativeReceipt=Join-Path $parentRoot 'logs/native_completion.json'
        $receipt=Read-InterfaceStoppedNativeReceipt -Path $nativeReceipt -ExpectedRunId (Split-Path -Leaf $parentRoot)
        $releases=[Collections.Generic.List[object]]::new()
        $releaseId=if($receipt.host_release.inherited){$receipt.host_release.token}else{'parent-native'}
        Add-RfStoreResourceRelease -ResourceReleases $releases -ReleaseId $releaseId -Receipt $receipt
        $operations=@($receipt.operations|ForEach-Object{@{operation_id=$_.operation_id;observation=$_.observation;resource_release_id=$releaseId}})
        $metadata=Join-Path $parentRoot 'results/solver_raw_metadata.json'
        $stateRecord=Get-InterfaceBoundTypedState -Manifest $parent -Root $parentRoot -Parameters $config.parameters
        $state=[string]$stateRecord.path
        $stateFormat=$config.parameters.transport_table_format
        $mappingRecord=$null
        if($config.parameters.Contains('release_mapping_format')){
            if($config.parameters.release_mapping_format-cne'comsol_deterministic_release_mapping_parquet_v1'){
                throw 'Parent deterministic COMSOL release mapping format differs.'
            }
            $mapping=Join-Path $parentRoot 'results/release_source_mapping.parquet'
            $parentDocument=Get-Content -LiteralPath $parent -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
            $mappingRecords=@($parentDocument.outputs|Where-Object{[IO.Path]::GetFileName([string]$_.path)-ceq'release_source_mapping.parquet'})
            if($mappingRecords.Count-ne1-or$mappingRecords[0].path-cne$mapping){throw 'Parent release mapping is not bound to its stopped manifest.'}
            $mappingRecord=$mappingRecords[0]
            Assert-RfStoreFileRecord $mappingRecord
            $rawRecords=@($parentDocument.outputs|Where-Object{[IO.Path]::GetFileName([string]$_.path)-ceq'solver_raw_metadata.json'})
            if($rawRecords.Count-ne1-or$rawRecords[0].path-cne$metadata){throw 'Parent solver metadata is not bound to its stopped manifest.'}
            Assert-RfStoreFileRecord $rawRecords[0]
        }else{
            $mapping=Join-Path $parentRoot 'results/release_source_mapping.json'
        }
        $model=Join-Path $parentRoot 'comsol/rf_multipole_ion_optics__model.mph'
        $nativeReport=Join-Path $parentRoot 'logs/comsol_bootstrap_report.txt'
        foreach($file in @($metadata,$state,$mapping,$model,$nativeReport,$config.inputs.particle_table,$config.inputs.interface_contract,$config.inputs.resolved_design)){
            if(-not(Test-RfStorePathWithin $file $parentRoot)-or-not(Test-Path $file -PathType Leaf)){throw 'Frozen completed-stage dependency is missing or outside parent.'}
        }
        if(-not(Select-String -LiteralPath $nativeReport -Pattern '^STATUS=PASS\s*$' -Quiet)){throw 'Parent native task did not report PASS.'}
        $raw=Get-Content $metadata -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
        if($raw.role-cne'rf_quadrupole_comsol_raw_solver_metadata'-or$raw.raw_solution_persisted-isnot[bool]-or-not$raw.raw_solution_persisted){throw 'Parent has no persisted native solution fact.'}
        if($null-ne$mappingRecord){
            if($raw['release_mapping_format']-cne$config.parameters.release_mapping_format-or$raw.Contains('source_ids')){
                throw 'Parent raw metadata does not bind the canonical mapping.'
            }
        }else{
            if($raw.Contains('release_mapping_format')){throw 'Parent canonical mapping marker differs from its manifest.'}
            $nativeMap=Get-Content $mapping -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
            if($nativeMap.native_scope-cne'complete_cohort'){throw 'Parent mapping is not the complete original cohort.'}
            foreach($key in @('native_order','source_ids','source_birth_s','source_weights','source_initial_position_mm','source_initial_velocity_m_s')){
                if(-not$nativeMap.Contains($key)-or-not$raw.Contains($key)-or
                  (ConvertTo-Json -InputObject $nativeMap[$key] -Compress -Depth 8)-cne(ConvertTo-Json -InputObject $raw[$key] -Compress -Depth 8)){throw "Saved native/source mapping differs: $key"}
            }
        }
        $design=Get-Content $config.inputs.resolved_design -Raw -Encoding UTF8|ConvertFrom-Json
        $phase='freeze_analysis'
        $frozen=New-FrozenPythonPackage -Python $python -SourceRoot $repoRoot -CodeRoot (Join-Path $package.input_dir 'code') -RelativePaths $frozenPythonRelativePaths
        Assert-FrozenPythonPackage $frozen
        $childOwner=Get-Content $package.run_config -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
        $child=[ordered]@{
            schema_version=$childOwner.schema_version;role='rf_comsol_interface_postprocess_run_config'
            run_id=$childOwner.run_id;project=$childOwner.project;mode=$childOwner.mode
            artifact_retention=$childOwner.artifact_retention
            inputs=@{native_execution_limits=$limitsFrozen;native_host_budgets=$budgetPath};parameters=@{}
        }
        $child.provenance=@{source_references=$references;referenced_state=$stateRecord;parent_request_completed=$false;gui_requested=$false;new_solve_calls=0;
          completed_native_stage=@{receipt=(New-RfStoreFileRecord $nativeReceipt);metadata=(New-RfStoreFileRecord $metadata);source_mapping=(New-RfStoreFileRecord $mapping);native_report=(New-RfStoreFileRecord $nativeReport);model_path=$model}}
        $child.frozen_python=@{package=$frozen}
        Write-RunJson -Atomic -Path $configDraft -Value $child -Depth 64
        $phase='postprocess';$ownerState.prepare_seconds=$ownerState.timer.Elapsed.TotalSeconds
        $summary=Join-Path $package.result_dir 'solver_summary.json';$contract=Join-Path $package.result_dir 'particle_state_contract.json'
        $origin=Join-Path $package.result_dir 'analysis_module_origins.json'
        $usage=Join-Path $package.result_dir 'postprocess_resource_usage.json';$ownerState.analysis_usage=@(@{case_name='postprocess';path=$usage})
        $guiEvidence=Join-Path $parentRoot 'results/gui_verification.json'
        $guiIds=if(Test-Path -LiteralPath $guiEvidence -PathType Leaf){Join-Path $nativeScratch 'saved_gui_particle_ids.json'}else{''}
        $lease=Enter-HostResourceStage -StatePath $pathContext.host_resource_state_path -Role COMSOL -Stage postprocess -RunId $RunId -Budget $budget
        # One existing managed Python process runs the two real module CLIs from
        # the frozen closure. This is not a new process/registry implementation.
        $code=@'
import importlib,json,pathlib,runpy,sys,sysconfig
root=pathlib.Path(sys.argv[1]).resolve()
# On POSIX a venv launcher may be a symlink to the base Python. Look for
# pyvenv.cfg next to the invoked path, not next to that symlink's target.
executable=pathlib.Path(sys.executable).absolute()
# Python 3.11 -S omits venv site initialization; use its documented marker.
prefix=next((directory for directory in (executable.parent,executable.parent.parent)
             if (directory/'pyvenv.cfg').is_file()),pathlib.Path(sys.prefix))
import site
sys.path.append(sysconfig.get_paths(vars={'base':str(prefix),'platbase':str(prefix)})['purelib'])
for dependency_root in site.getsitepackages():
    if pathlib.Path(dependency_root).is_dir() and dependency_root not in sys.path:
        sys.path.append(dependency_root)
sys.path[:0]=[str(root/'src'),str(root)]
from msplatform.execution.inputs import python_import_roots
sys.path[:0]=python_import_roots(root)
metadata,state,summary,particles,contract,frequency,phase,report,origins,state_format,state_record,mapping_record,gui_ids=sys.argv[2:]
modules=['msplatform.analysis.analyze_comsol_particle_state_metrics','msplatform.applications.rf_event_validation','msplatform.results.rf_event_validation','msplatform.components.rf_multipole.event_table','msplatform.adapters.simion.rf_ion11_source','msplatform.contracts.particle_physics','msplatform.contracts.particle_events']
paths={name:str(pathlib.Path(importlib.import_module(name).__file__).resolve()) for name in modules}
if any(not pathlib.Path(path).is_relative_to(root) for path in paths.values()): raise RuntimeError('analysis escaped frozen source: '+','.join(name+'='+path for name,path in paths.items() if not pathlib.Path(path).is_relative_to(root)))
pathlib.Path(origins).write_text(json.dumps(paths,indent=2)+'\n',encoding='utf-8')
from msplatform.adapters.simion.rf_ion11_source import read_ion11_source_states
raw=json.loads(pathlib.Path(metadata).read_text(encoding='utf-8-sig'))
source_ids=sorted(read_ion11_source_states(pathlib.Path(particles),float(raw['source_axial_offset_mm'])))
mapping_record=json.loads(mapping_record) if mapping_record else None
recorded=mapping_record is None
from msplatform.io.manifest_records import guarded_input_records
records=[json.loads(state_record)] if recorded else [json.loads(state_record),mapping_record]
with guarded_input_records(records):
    if recorded:
        mapping=raw
    else:
        from msplatform.io.comsol_deterministic_release_mapping import read_mapping
        mapping=read_mapping(pathlib.Path(mapping_record['path']),expected_sha256=mapping_record['sha256'])
    if mapping['source_ids'] != source_ids or sorted(mapping['native_order']) != source_ids: raise ValueError('native mapping does not close frozen source cohort')
    if any(len(mapping[key]) != len(source_ids) for key in ('source_birth_s','source_weights','source_initial_position_mm','source_initial_velocity_m_s')): raise ValueError('native mapping field length differs from source cohort')
    from msplatform.analysis.analyze_comsol_particle_state_metrics import derive,_load_state
    summary_document=derive(raw,_load_state(pathlib.Path(state)),release_mapping=None if recorded else mapping)
    pathlib.Path(summary).write_text(json.dumps(summary_document,indent=2)+'\n',encoding='utf-8')

for name,module in tuple(sys.modules.items()):
    origin=getattr(module,'__file__',None)
    if name.startswith(('common.','projects.','msplatform')) and origin and not pathlib.Path(origin).resolve().is_relative_to(root):
        raise RuntimeError('analysis escaped frozen source: '+name)
if gui_ids:
    with pathlib.Path(gui_ids).open('x',encoding='utf-8') as stream:
        json.dump(source_ids,stream)
with guarded_input_records([json.loads(state_record)]):
    sys.argv=['state','--state',state,'--state-format',state_format,'--particles',particles,'--source-format','ion11','--contract',contract,'--axial-offset-mm',str(raw['source_axial_offset_mm']),'--frequency-hz',frequency,'--phase-rad',phase,'--solver','COMSOL','--output',report]
    runpy.run_module(modules[1],run_name='__main__')
'@
        $arguments=@('-I','-S','-B','-c',$code,$frozen.code_root,$metadata,$state,$summary,$config.inputs.particle_table,$config.inputs.interface_contract,[string]$design.drive.frequency_Hz,[string]$design.drive.phase_rad,$contract,$origin,$stateFormat,(ConvertTo-Json -InputObject $stateRecord -Compress -Depth 8),(ConvertTo-Json -InputObject $mappingRecord -Compress -Depth 8),$guiIds)
        $quoted=@($arguments|ForEach-Object{'"'+([string]$_).Replace('"','\"')+'"'})
        try{
            $observed=Invoke-ResourceBudgetedProcess -Limits $Limits -RunDir $package.artifact_run_dir -UsagePath $usage -FilePath $python `
              -ArgumentList $quoted -WorkingDirectory $frozen.code_root -Environment @{PYTHONPATH=(@(Get-RunPythonImportRoots -RepoRoot $frozen.code_root)-join[IO.Path]::PathSeparator);PYTHONNOUSERSITE='1';PYTHONDONTWRITEBYTECODE='1'} `
              -TrackedScratch $nativeScratch -RedirectStandardOutput (Join-Path $package.log_dir 'postprocess.stdout.log') -RedirectStandardError (Join-Path $package.log_dir 'postprocess.stderr.log')
            if($observed.root_process_id-le0-or$observed.root_process_started_at_utc_ticks-le0){$ownerState.writer_unknown=$true;throw 'Managed analysis process identity is unknown.'}
            $ownerState.analysis_operations=@(@{operation_id='interface-python-postprocess';resource_release_id='postprocess';observation=@{exit_confirmed=$true;returncode=[int]$observed.exit_code;process_id=[int]$observed.root_process_id;process_started_at_utc_ticks=[long]$observed.root_process_started_at_utc_ticks}})
        }catch{
            $data=$_.Exception.Data
            if($data.Contains('observed_process_exit_confirmed')-and[bool]$data['observed_process_exit_confirmed']-and$data.Contains('observed_process_id')-and$data.Contains('observed_process_started_at_utc_ticks')-and$data.Contains('observed_process_returncode')-and$null-ne$data['observed_process_returncode']-and[long]$data['observed_process_id']-gt0-and[long]$data['observed_process_started_at_utc_ticks']-gt0){
                $ownerState.analysis_operations=@(@{operation_id='interface-python-postprocess';resource_release_id='postprocess';observation=@{exit_confirmed=$true;returncode=[int]$data['observed_process_returncode'];process_id=[int]$data['observed_process_id'];process_started_at_utc_ticks=[long]$data['observed_process_started_at_utc_ticks']}})
            }else{$ownerState.writer_unknown=$true}
            throw
        }
        if($observed.exit_code-ne0-or$observed.resource_budget_exceeded){throw ('Frozen postprocess failed with exit '+$observed.exit_code+'; stderr='+ (Join-Path $package.log_dir 'postprocess.stderr.log')+'; usage='+$usage)}
        $result=@{role='rf_interface_postprocess_summary';execution_status='completed';data_validity='valid';scientific_result='NOT_EVALUATED';gui_verified=$false;parent_request_completed=$false;native_calls=0;new_solve_calls=0;recovery_action='GUI Compute remains a separate requested native solve; not performed by AnalyzeOnly.'}
        if($guiIds){
            $phase='saved_gui_report_analysis'
            $guiReceiptPath=Join-Path $parentRoot 'logs/gui_completion.json'
            $guiReceipt=Get-Content $guiReceiptPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
            if($guiReceipt.role-cne'comsol_launcher_completion'-or$guiReceipt.run_id-cne$config.run_id){throw 'Saved GUI native completion identity differs.'}
            $guiReleases=[Collections.Generic.List[object]]::new();$guiReleaseId=if($guiReceipt.host_release.inherited){[string]$guiReceipt.host_release.token}else{'saved-gui'}
            Add-RfStoreResourceRelease -ResourceReleases $guiReleases -ReleaseId $guiReleaseId -Receipt $guiReceipt
            $guiWriter=@{operations=@($guiReceipt.operations|ForEach-Object{@{operation_id=$_.operation_id;observation=$_.observation;resource_release_id=$guiReleaseId}});resource_releases=@($guiReleases.ToArray())}
            if($guiWriter.operations.Count-ne1){throw 'Saved GUI actual operation count is unconfirmed.'}
            $parentNativeSummary=Get-Content (Join-Path $parentRoot 'results/solver_summary.json') -Raw -Encoding UTF8|ConvertFrom-Json
            $sameStore=Test-RfStorePathWithin $parent (Join-Path $pathContext.artifact_root 'assets/native_stage')
            $reportRecord=$null
            $reportHold=$null
            $manifestHold=$null
            try {
                if($sameStore){
                    # The Python owner has already claimed this managed parent.
                    $manifestHold=[IO.File]::Open($parent,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
                    Assert-RfStoreFileRecord $references[0].manifest_record
                    $parentDocument=Get-Content -LiteralPath $parent -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
                    $reports=@($parentDocument.outputs|Where-Object{$_.path-ceq$guiEvidence})
                    if($reports.Count-ne1){throw 'Parent GUI report is not bound to its stopped manifest.'}
                    $reportRecord=$reports[0]
                    $reportHold=[IO.File]::Open($guiEvidence,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
                    Assert-RfStoreFileRecord $reportRecord
                }
                $savedGui=Read-InterfaceGuiParityReport -ExpectedParticleIds @((Get-Content -LiteralPath $guiIds -Raw -Encoding UTF8|ConvertFrom-Json)) -ObservationRoot (Join-Path $parentRoot 'results') -ExpectedHits ([int]$parentNativeSummary.hits) -RequireAcceptance $false
                if($reportRecord){
                    $result.gui_verification=Get-InterfaceGuiSummary $savedGui
                    $result.parent_gui_report=$reportRecord
                }else{
                    $result.gui_verification=$savedGui
                }
                $result.gui_verified=$savedGui.original_acceptance_verified
            }finally{
                if($null-ne$reportHold){$reportHold.Dispose()}
                if($null-ne$manifestHold){$manifestHold.Dispose()}
            }
            $result.parent_gui_launcher_returncode=[int]$guiWriter.operations[0].observation.returncode
            $result.recovery_action='Existing GUI Compute observations re-read; original count/hit PASS or FAIL preserved, numerical equivalence NOT_EVALUATED.'
        }
        Write-InterfaceCompletion -Status success -Summary $result -Outputs @($summary,$contract,$origin,$usage)
    }catch{
        $failure=$_
        if($phase-notin@('postprocess','saved_gui_report_analysis')){$ownerState.prepare_seconds=$ownerState.timer.Elapsed.TotalSeconds}
        if($workerPackage-and-not$ownerState.finalization_started){
            try{Write-InterfaceCompletion -Status failed -Summary @{role='rf_interface_postprocess_summary';execution_status='failed';data_validity='unknown';scientific_result='NOT_EVALUATED';gui_verified=$false;parent_request_completed=$false;native_calls=0;new_solve_calls=0;failure_stage=$phase;failure_reason=$failure.Exception.Message;recovery_action='repair_postprocess_and_create_new_analysis_child'} -Outputs @((Get-ChildItem -LiteralPath $package.result_dir,$package.log_dir -File|ForEach-Object FullName)) -Failure $failure}catch{$failure.Exception.Data['failure_closure_error']=[string]$_}
        }
        throw $failure
    }finally{Restore-RunEnvironment -Names $names -Snapshot $saved}
}

if($AnalyzeOnly){
    $allowed=@('AnalyzeOnly','ParentManifestPath','StoppedReceiptPath','LimitsPath','RunId','ResultPath','PythonExe','WorkspaceRoot','ArtifactRootPath','StoreWorkerRequest')
    $ignored=@($PSBoundParameters.Keys|Where-Object{$_-notin$allowed})
    if($ignored.Count){throw ('AnalyzeOnly consumes parent frozen scientific inputs; new options are not accepted: '+($ignored-join', '))}
    Invoke-InterfacePostprocessChild
    return
}
$workerPackage=$package
$ownerState=@{calls=[Collections.Generic.List[object]]::new();writer_unknown=$false;finalization_started=$false;prepare_seconds=0.;timer=[Diagnostics.Stopwatch]::StartNew()}

$modeId = 'transport_interface_readiness'
$software = @('COMSOL 6.4','MATLAB R2025b','Python 3.11')
$runDir,$inputDir,$resultDir,$logDir = $package.run_dir,$package.input_dir,
    $package.result_dir,$package.log_dir
$candidateDir,$runtimeDir = (Join-Path $runDir 'comsol'),(Join-Path $runDir 'runtime')
New-Item -ItemType Directory -Force -Path $candidateDir,$runtimeDir | Out-Null
$bootstrapReport = Join-Path $logDir 'comsol_bootstrap_report.txt'
$guiVerifyReport = Join-Path $logDir 'comsol_gui_compute_report.txt'
$stateContractReport = Join-Path $resultDir 'particle_state_contract.json'
$releaseGateBreadcrumbs = Join-Path $logDir 'release_construction_breadcrumbs.jsonl'
$releaseGateResult = Join-Path $resultDir 'release_construction_gate.json'
$releaseGateValidation = Join-Path $resultDir `
    'release_construction_gate_validation.json'
$releaseGateModel = Join-Path $candidateDir `
    'rf_multipole_ion_optics__release-construction-gate.mph'
$summaryRole = if ($ReleaseConstructionGate) {
    'rf_release_construction_gate_summary'
} else {
    'rf_quadrupole_transport_summary'
}
$environmentNames = @('SIMULATION_PYTHON_EXE','MASS_SPECTROMETRY_ARTIFACT_ROOT','MASS_SPECTROMETRY_EXECUTION_ROOT','MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH','MASS_SPECTROMETRY_RUN_DIRECTORY','MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY','RFQUAD_RUN_CONFIG','RFQUAD_COMSOL_MODEL_PATH','RFQUAD_SOLVER_RAW_METADATA_PATH','RFQUAD_GUI_RUN_ROOT','RFQUAD_GUI_OBSERVATION_ROOT',
    'RFQUAD_EXPECTED_PARTICLES','RFQUAD_EXPECTED_HITS',
    'RFQUAD_EXPECTED_RF_PEAK_V','RFQUAD_EXPECTED_FREQUENCY_HZ')
$environmentSnapshot = Save-RunEnvironment -Names $environmentNames
$rawSourceEvidence=$null
$failureStage = 'freeze_inputs'

try {
    $env:SIMULATION_PYTHON_EXE=$python
    $env:MASS_SPECTROMETRY_ARTIFACT_ROOT=[string]$package.path_context.artifact_root
    $env:MASS_SPECTROMETRY_EXECUTION_ROOT=[string]$package.path_context.execution_root
    $env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=[string]$package.path_context.host_resource_state_path
    $authority=Join-Path $inputDir 'native_execution_limits.json'
    $null=Copy-VerifiedRunInput -Source $LimitsPath -Destination $authority
    # Consume the verified frozen bytes, not an earlier mutable caller snapshot.
    $Limits=Read-InterfaceExecutionLimits -Path $authority
    $CommittedNewBytes=[long]$Limits.transient_run_directory_bytes
    $ResourceBudgets.solver.memory_bytes=[long]$Limits.process_tree_working_set_bytes
    $hostAuthority=Join-Path $inputDir 'native_host_budgets.json'
    Write-RunJson -Path $hostAuthority -Value $ResourceBudgets -Depth 32
    $entry=Join-Path $inputDir 'interface_owner.ps1'
    $null=Copy-VerifiedRunInput -Source $PSCommandPath -Destination $entry
    $packageOwnedConfig=Get-Content -LiteralPath $package.run_config -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    $officialNumerics = (Resolve-Path -LiteralPath $OfficialSolverNumericsContractPath).Path
    $liveParticleTable = [IO.Path]::GetFullPath($ParticleTablePath)
    $liveBundleMetadata = [IO.Path]::GetFullPath($ParticleBundleMetadataPath)
    $liveSourceFamily = [IO.Path]::GetFullPath($SourceFamilyPath)
    $liveDistribution = [IO.Path]::GetFullPath($ParticleDistributionPath)
    $liveNumerics = if ([IO.Path]::IsPathRooted($SolverNumericsContractPath)) {
        [IO.Path]::GetFullPath($SolverNumericsContractPath)
    } else {
        [IO.Path]::GetFullPath((Join-Path $repoRoot $SolverNumericsContractPath))
    }
    $frozenNumerics = Copy-VerifiedRunInput -Source $officialNumerics `
        -Destination (Join-Path $inputDir 'comsol_solver_numerics.json')
    $numericsCompilation = Compile-RfComsolSolverNumerics `
        -OfficialContractPath $frozenNumerics `
        -RequestedContractPath $liveNumerics `
        -ProfileId $SolverNumericsProfileId `
        -ExperimentAuthorizationId $NumericalExperimentId
    $compiledNumerics = $numericsCompilation.compiled
    foreach ($source in @($liveParticleTable,$liveBundleMetadata,
        $liveSourceFamily,$liveDistribution)) {
        if (-not (Test-Path -LiteralPath $source -PathType Leaf)) {
            throw "Required interface input is missing: $source"
        }
    }

    $frozenPythonSupport = Copy-VerifiedRunInput `
        -Source (Join-Path $executionResources 'frozen_python_package.ps1') `
        -Destination (Join-Path $inputDir 'frozen_python_package.ps1')
    . $frozenPythonSupport
    . (Join-Path $packageRoot 'applications/resources/rf_design_publication.ps1')
    $publishedDesignFreshness = New-RfPublishedDesignFreshnessPackage `
        -Python $python -SourceRoot $repoRoot `
        -SnapshotRoot (Join-Path $inputDir 'published_design_snapshot') -Profile interface
    $frozenResolved = $publishedDesignFreshness.resolved_path
    $publishedDesignFreshnessPath = Join-Path $inputDir 'published_design_freshness.json'
    Write-RunJson -Path $publishedDesignFreshnessPath -Value $publishedDesignFreshness -Depth 16
    $frozenScientificMode = Copy-VerifiedRunInput `
        -Source (Resolve-Path -LiteralPath $ScientificModePath).Path `
        -Destination (Join-Path $inputDir 'transport_interface_readiness.json')
    $frozenInterface = Copy-VerifiedRunInput `
        -Source (Resolve-Path -LiteralPath $InterfaceContractPath).Path `
        -Destination (Join-Path $inputDir 'interface_contract.json')
    $frozenSourceFamily = Copy-VerifiedRunInput -Source $liveSourceFamily `
        -Destination (Join-Path $inputDir 'particle_source_family.json')
    $frozenDistribution = Copy-VerifiedRunInput -Source $liveDistribution `
        -Destination (Join-Path $inputDir 'particle_source_distribution.json')
    $frozenMatlabRelativePaths=@(
        'src/msplatform/adapters/comsol/launcher/rf_interface_task.ps1',
        'src/msplatform/adapters/comsol/matlab/create_multipole_round_rods.m',
        'src/msplatform/adapters/comsol/matlab/configure_comsol_mesh.m',
        'src/msplatform/adapters/comsol/matlab/add_comsol_size_feature.m',
        'src/msplatform/adapters/comsol/matlab/read_comsol_mesh_size_controls.m',
        'src/msplatform/adapters/comsol/matlab/load_rf_quadrupole_contract.m',
        'src/msplatform/adapters/comsol/matlab/solve_deterministic_rf_quadrupole_particles.m',
        'src/msplatform/adapters/comsol/matlab/compare_rf_gui_observations.m',
        'src/msplatform/adapters/comsol/matlab/classify_finite_particle_terminal.m',
        'src/msplatform/adapters/comsol/matlab/visit_rf_particle_windows.m',
        'src/msplatform/adapters/comsol/matlab/extract_rf_particle_records.m',
        'src/msplatform/adapters/comsol/matlab/plan_rf_exact_birth_releases.m',
        'src/msplatform/adapters/comsol/matlab/prepare_interface_readiness_run.m',
        'src/msplatform/adapters/comsol/matlab/interface_readiness/run_collisionless_transport.m',
        'src/msplatform/adapters/comsol/matlab/interface_readiness/verify_nocollision_comsol.m',
        'src/msplatform/adapters/comsol/matlab/interface_readiness/run_release_construction_gate.m'
    )
    $frozenCodeRoot = Join-Path $inputDir 'code'
    $frozenPythonPackage = New-FrozenPythonPackage -Python $python `
        -SourceRoot $repoRoot -CodeRoot $frozenCodeRoot -RelativePaths @($frozenPythonRelativePaths+$frozenMatlabRelativePaths)
    $frozenParticlePolicy = Get-FrozenPythonPackageFile `
        -Package $frozenPythonPackage -RelativePath `
        'src/msplatform/components/rf_multipole/interface_particle_source.py'
    $frozenParticleGenerator = Get-FrozenPythonPackageFile `
        -Package $frozenPythonPackage -RelativePath `
        'src/msplatform/applications/rf_paired_source.py'
    $frozenBundleMechanism = Get-FrozenPythonPackageFile `
        -Package $frozenPythonPackage -RelativePath `
        'src/msplatform/components/rf_multipole/paired_particle_source_bundle.py'
    $frozenReleaseGateValidator = Get-FrozenPythonPackageFile `
        -Package $frozenPythonPackage -RelativePath `
        'src/msplatform/components/rf_multipole/validate_release_construction_gate.py'

    $liveBundleRoot = [IO.Path]::GetFullPath((Split-Path -Parent $liveBundleMetadata))
    $frozenBundleRoot = Join-Path $inputDir 'paired_bundle'
    New-Item -ItemType Directory -Path $frozenBundleRoot -Force | Out-Null
    $frozenBundleMetadata = Copy-VerifiedRunInput -Source $liveBundleMetadata `
        -Destination (Join-Path $frozenBundleRoot 'paired_particle_bundle.json')
    $bundleDocument = Get-Content -LiteralPath $frozenBundleMetadata -Raw -Encoding UTF8 |
        ConvertFrom-Json
    $bundleArtifacts = Get-RfComsolRequiredProperty -Object $bundleDocument `
        -Property 'artifacts' -Name 'paired particle bundle artifacts'
    if ($bundleArtifacts.Count -eq 0) {throw 'Paired particle bundle artifacts must not be empty.'}
    $bundleInputPaths = [ordered]@{}
    $bundleIndex = 0
    foreach ($entry in $bundleArtifacts) {
        $relativePath=[string](Get-RfComsolRequiredProperty -Object $entry `
            -Property 'relative_path' -Name 'paired particle artifact relative_path')
        $sourceArtifact = [IO.Path]::GetFullPath((Join-Path $liveBundleRoot $relativePath))
        if (-not $sourceArtifact.StartsWith($liveBundleRoot+
            [IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)) {
            throw "Paired particle artifact escapes its bundle root: $relativePath"
        }
        $frozenArtifact = Copy-VerifiedRunInput -Source $sourceArtifact `
            -Destination (Join-Path $frozenBundleRoot $relativePath)
        $bundleIndex += 1
        $bundleInputPaths[("bundle_artifact_{0:D3}" -f $bundleIndex)] = $frozenArtifact
    }
    Assert-FrozenPythonPackage -Package $frozenPythonPackage
$frozenCountPolicy = Get-FrozenPythonPackageFile -Package $frozenPythonPackage -RelativePath 'src/msplatform/contracts/particle_count_policy.json'
    . (Get-FrozenPythonPackageFile -Package $frozenPythonPackage -RelativePath 'src/msplatform/execution/resources/frozen_python_package.ps1')
    $ionEntry = @($bundleArtifacts | Where-Object {
        $_.operating_point_id -ceq $OperatingPoint -and
        $_.representation -ceq 'ion11' -and
        [string]::Equals([IO.Path]::GetFullPath((Join-Path $liveBundleRoot ([string]$_.relative_path))),
            $liveParticleTable,[StringComparison]::OrdinalIgnoreCase)
    })
    if ($ionEntry.Count-ne 1){throw 'Explicit particle table is not one unique ION11 bundle artifact.'}
    $declaredCount = $ionEntry[0].particle_count
    if (($declaredCount -isnot [int] -and $declaredCount -isnot [long]) -or
        $declaredCount -le 0 -or $declaredCount -gt [int]::MaxValue) {
        throw 'Paired particle bundle count must be a positive integer.'
    }
    $expectedParticles = [int]$declaredCount
    $canonicalEntry = @($bundleArtifacts | Where-Object {
        $_.operating_point_id -ceq $OperatingPoint -and
        $_.particle_count -eq $expectedParticles -and
        $_.representation -ceq 'canonical10'
    })
    if ($canonicalEntry.Count-ne 1){throw 'The paired canonical10 bundle artifact is not unique.'}
    $particleTable = Join-Path $frozenBundleRoot ([string]$ionEntry[0].relative_path)
    $frozenCanonicalPath = Join-Path $frozenBundleRoot `
        ([string]$canonicalEntry[0].relative_path)
    $actualParticleCount = @(
        Get-Content -LiteralPath $particleTable -Encoding UTF8 |
            Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    ).Count
    if ($actualParticleCount-ne$expectedParticles){throw 'Frozen ION11 row count differs from metadata.'}
    if($ReleaseConstructionGate -and $expectedParticles-ne 100){
        throw 'Release-construction gate requires exactly N=100.'}

    $mode = Get-Content -LiteralPath $frozenScientificMode -Raw -Encoding UTF8 |
        ConvertFrom-Json
    if(($mode.schema_version-isnot[int]-and$mode.schema_version-isnot[long])-or
       $mode.schema_version-ne2-or$mode.status-cne'cross_solver_qualification_pending'-or
       $mode.PSObject.Properties['candidate_acceptance_targets']){
        throw 'Current RF transport mode author schema2 required.'
    }
    if([string]$mode.mode-cne$modeId -or
       [string]$mode.physics.collision_model-cne'none' -or
       [bool]$mode.physics.mass_filter_dc -or [bool]$mode.physics.space_charge){
        throw 'Frozen interface scientific mode is not RF-only no-collision transport.'
    }
    if ($mode.numerics.PSObject.Properties['maximum_time_us'] -or
        $mode.numerics.PSObject.Properties['comsol_rf_steps_per_period'] -or
        $mode.numerics.PSObject.Properties['comsol_mesh_auto_level']) {
        throw 'Scientific mode must not contain COMSOL solver numerics.'
    }
    $minimumParticles = [int](Get-RfComsolRequiredFiniteNumber `
        -Object $mode.numerics -Property 'minimum_diagnostic_particles' `
        -Name 'interface minimum_diagnostic_particles' -Positive -Integer)
    $minimumTransmission = Get-RfComsolRequiredFiniteNumber `
        -Object $mode.interface_acceptance_targets -Property 'minimum_transmission' `
        -Name 'interface minimum_transmission'
    $maximumRadiusFraction = Get-RfComsolRequiredFiniteNumber `
        -Object $mode.interface_acceptance_targets `
        -Property 'maximum_allowed_radius_fraction_r0' `
        -Name 'interface maximum_allowed_radius_fraction_r0' -Positive
    if($minimumTransmission-lt 0 -or $minimumTransmission-gt 1){
        throw 'Interface minimum_transmission must be in [0, 1].'}
    $resolved = Get-Content -LiteralPath $frozenResolved -Raw -Encoding UTF8 |
        ConvertFrom-Json
    if ([double]$resolved.drive.dc_amplitude_V_per_group -ne 0 -or
        [double]$resolved.drive.common_mode_offset_V -ne 0 -or
        [double]$resolved.static_electrodes_V.entrance_aperture_plate_and_connector_V -ne 0 -or
        [double]$resolved.static_electrodes_V.exit_outer_enclosure_and_connector_V -ne 0 -or
        [double]$resolved.static_electrodes_V.physical_detector_V -ne 0) {
        throw 'Interface resolved design is not RF-only.'
    }

    $sourceBinding = Join-Path $inputDir 'particle_source_binding.json'
    $bindingArguments = @(
        '--particle-count-policy',$frozenCountPolicy,
        '--bundle-metadata',$frozenBundleMetadata,
        '--source-family',$frozenSourceFamily,
        '--distribution',$frozenDistribution,
        '--resolved-design',$frozenResolved,
        '--operating-point',$OperatingPoint,
        '--particle-count',$expectedParticles,
        '--consumed-representation','ion11',
        '--expected-consumed',$particleTable,
        '--output',$sourceBinding
    )
    Push-Location $repoRoot
    try {
        $frozenPythonExecution = Invoke-IsolatedFrozenPythonModule -Python $python -Package $frozenPythonPackage `
            -Module 'msplatform.components.rf_multipole.particle_source_binding' -Arguments $bindingArguments `
            -DistributionNames @('numpy','pyarrow') -RequiredModuleNames @(
                'msplatform.components.rf_multipole.particle_source_binding',
                'msplatform.components.rf_multipole.interface_particle_source',
                'msplatform.components.rf_multipole.paired_particle_source_bundle',
                'msplatform.components.rf_multipole.source_validation',
                'msplatform.io.release_state_table'
            ) -ForbiddenRoots @($repoRoot,$projectRoot)
    } catch {
        throw [InvalidOperationException]::new('Frozen paired particle source bundle binding failed.', $_.Exception)
    } finally {
        Pop-Location
    }
    $bindingDocument = Get-Content -LiteralPath $sourceBinding -Raw -Encoding UTF8 |
        ConvertFrom-Json
    if ($bindingDocument.schema_version -ne 2 -or
        $bindingDocument.canonical_table_format -cne 'release_state_parquet_v1' -or
        -not [string]::Equals([string]$bindingDocument.canonical10_path, $frozenCanonicalPath,
            [StringComparison]::OrdinalIgnoreCase)) {
        throw 'Frozen paired source receipt does not bind the selected typed canonical peer.'
    }
    $compiledScientificSpec = [ordered]@{
        role='rf_quadrupole_comsol_interface_scientific_spec'
        claim = 'RF-only no-collision interface transport and canonical state export'
        collision_model='none';mass_filter_dc=$false;space_charge=$false
        source_axial_offset_mm=0.0;minimum_transmission=[double]$minimumTransmission
        maximum_allowed_radius_fraction_r0=[double]$maximumRadiusFraction
        resolved_design_sha256=Get-RunFileSha256 -Path $frozenResolved
        interface_contract_sha256=Get-RunFileSha256 -Path $frozenInterface
        scientific_mode_sha256=Get-RunFileSha256 -Path $frozenScientificMode
    }
    $runConfig = [ordered]@{
        schema_version=$packageOwnedConfig.schema_version;role='rf_quadrupole_comsol_run_config';run_id=$RunId
        project='rf_multipole_ion_optics'
        mode=$modeId;project_root=$repoRoot;artifact_retention=$packageOwnedConfig.artifact_retention
        inputs = [ordered]@{
            published_design_freshness=$publishedDesignFreshnessPath;resolved_design=$frozenResolved;scientific_mode=$frozenScientificMode
            interface_contract=$frozenInterface;comsol_solver_numerics=$frozenNumerics
            particle_table=$particleTable
            consumed_particle_table=$particleTable
            source_ion11=$particleTable
            source_canonical10=$frozenCanonicalPath
            particle_bundle_metadata=$frozenBundleMetadata;particle_source_binding=$sourceBinding
            particle_source_family=$frozenSourceFamily
            particle_source_distribution=$frozenDistribution
            particle_source_policy=$frozenParticlePolicy
            particle_source_generator=$frozenParticleGenerator
            paired_particle_source_mechanism=$frozenBundleMechanism
            release_construction_gate_validator=$frozenReleaseGateValidator
            frozen_python_package_support=$frozenPythonSupport
        }
        frozen_python=[ordered]@{
            package=$frozenPythonPackage
            execution=$frozenPythonExecution
        }
        compiled_scientific_spec=$compiledScientificSpec
        compiled_solver_numerics=$compiledNumerics
        solver_numerics_contract_id=$compiledNumerics.authority.contract_id
        solver_numerics_contract_logical_sha256=$compiledNumerics.authority.logical_sha256
        solver_numerics_profile_id=$compiledNumerics.selection.profile_id
        numerical_experiment_id=$compiledNumerics.selection.numerical_experiment_id
        operating_point=$OperatingPoint;particles=$expectedParticles
        comsol_rf_steps_per_period=$compiledNumerics.trajectory.rf_steps_per_period
        comsol_mesh_auto_level=$compiledNumerics.mesh.global_auto_level
        maximum_time_us=$compiledNumerics.trajectory.maximum_time_us
        output_policy=[ordered]@{save_model=$true;write_detailed_outputs=$true}
        results_dir=$resultDir;comsol_dir=$candidateDir;logs_dir=$logDir
        runtime_dir=$runtimeDir;run_dir=$runDir
        parameters=[ordered]@{
            lifecycle_stage='inputs_frozen_and_validated'
            execution_stage=if($ReleaseConstructionGate){
                'release_construction_gate'
            }else{
                'full_particle_transport'
            }
        }
        provenance = [ordered]@{
            solver_numerics_sha256=Get-RunFileSha256 -Path $frozenNumerics
            source_sample_family_sha256=[string]$bindingDocument.source_sample_family_sha256
            source_family_sha256=[string]$bindingDocument.source_family_sha256
            distribution_sha256=[string]$bindingDocument.distribution_sha256
            latent_sha256=[string]$bindingDocument.latent_sha256
            coordinate_mapping_version=[string]$bindingDocument.coordinate_mapping_version
            representation_equivalence=[string]$bindingDocument.representation_equivalence
            operating_point_id=$OperatingPoint;particle_count=$expectedParticles
            representation='ion11';consumed_sha256=[string]$bindingDocument.consumed_sha256
            particle_source_sha256=[string]$bindingDocument.consumed_sha256
            ion11_sha256=[string]$bindingDocument.ion11_sha256
            canonical10_sha256=[string]$bindingDocument.canonical10_sha256
            canonical_table_format=[string]$bindingDocument.canonical_table_format
            canonical_states_sha256=[string]$bindingDocument.canonical_states_sha256
            ordered_particle_ids_sha256=[string]$bindingDocument.ordered_particle_ids_sha256
            n1000_parent=$bindingDocument.n1000_parent
            ion11_n1000_parent=$bindingDocument.ion11_n1000_parent
            canonical10_n1000_parent=$bindingDocument.canonical10_n1000_parent
        }
    }
    foreach ($key in $bundleInputPaths.Keys) {
        $runConfig.inputs[$key] = $bundleInputPaths[$key]
    }
    $frozenCodeIndex = 0
    foreach ($entry in $frozenPythonPackage.files) {
        $frozenCodeIndex += 1
        $runConfig.inputs[("frozen_python_code_{0:D3}" -f $frozenCodeIndex)] = `
            [string]$entry.path
    }
    if(-not$ReleaseConstructionGate){
        $runConfig.particle_state_wire=Join-Path $nativeScratch 'particle_state_wire.csv'
        $runConfig.trajectory_wire=Join-Path $nativeScratch 'trajectory_wire.csv'
        $runConfig.release_mapping_wire=Join-Path $nativeScratch 'release_mapping_wire.json'
        $ownerState.release_mapping_wire=$runConfig.release_mapping_wire
        $ownerState.release_mapping_target=Join-Path $resultDir 'release_source_mapping.parquet'
        $runConfig.parameters.release_mapping_format='comsol_deterministic_release_mapping_parquet_v1'
        $runConfig.parameters.transport_table_format='rf_transport_parquet_v1'
    }
    $runConfig.inputs.native_execution_limits=$authority
    $runConfig.inputs.native_host_budgets=$hostAuthority
    $runConfig.parameters.startup_attempts=$StartupAttempts
    Write-RunJson -Atomic -Value $runConfig -Path $configDraft -Depth 100
    Write-RunJson -Path $package.summary -Value ([ordered]@{
        schema_version=1;role=$summaryRole;status='interrupted'
        failure_stage='commercial_execution_not_started';threshold_result_eligible=$false
        reason='Frozen inputs and COMSOL numerics passed preflight.'
    })

    $failureStage = if($ReleaseConstructionGate){
        'comsol_release_construction_gate'
    }else{
        'comsol_model_build'
    }
    $taskScript = if($ReleaseConstructionGate){
        Join-Path $frozenCodeRoot `
            'src/msplatform/adapters/comsol/matlab/interface_readiness/run_release_construction_gate.m'
    }else{
        Join-Path $frozenCodeRoot 'src/msplatform/adapters/comsol/matlab/interface_readiness/run_collisionless_transport.m'
    }
    . (Get-FrozenPythonPackageFile -Package $frozenPythonPackage -RelativePath 'src/msplatform/adapters/comsol/launcher/rf_interface_task.ps1')
    Invoke-InterfaceComsolTask -Task $taskScript -Report $bootstrapReport -Stage native -State $ownerState -TrackedScratch $nativeScratch -RunConfigPath $configDraft
    [Environment]::SetEnvironmentVariable('RFQUAD_RUN_CONFIG',$null)

    if($ReleaseConstructionGate){
        $failureStage = 'release_construction_gate_contract'
        foreach($expected in @(
            $releaseGateBreadcrumbs,
            $releaseGateResult,
            $releaseGateModel,
            $bootstrapReport
        )){
            if(-not(Test-Path -LiteralPath $expected -PathType Leaf)){
                throw "Release-construction gate output is missing: $expected"}
        }
        $gateResult=Get-Content -LiteralPath $releaseGateResult -Raw -Encoding UTF8 |
            ConvertFrom-Json
        $breadcrumbLines=@(
            Get-Content -LiteralPath $releaseGateBreadcrumbs -Encoding UTF8 |
                Where-Object{-not[string]::IsNullOrWhiteSpace($_)}
        )
        $releaseFiles=@(
            Get-ChildItem -LiteralPath $runtimeDir -File -Filter 'particle_*.txt' |
                Sort-Object Name
        )
        $groupCount=[int]$gateResult.release_tag_count
        if($groupCount-lt 1 -or $groupCount-gt 100){throw 'Invalid grouped release count.'}
        $expectedReleaseNames=@(
            1..$groupCount|ForEach-Object{'particle_{0:D3}.txt'-f$_}
        )
        $releaseNameDifference=@(
            Compare-Object -ReferenceObject $expectedReleaseNames `
                -DifferenceObject ([string[]]$releaseFiles.Name) -CaseSensitive
        )
        if([int]$gateResult.schema_version-ne 2 -or [string]$gateResult.status-cne'success' -or
           [string]$gateResult.role-cne'rf_release_construction_gate_result' -or
           [int]$gateResult.particles-ne 100 -or
           [int]$gateResult.release_tag_count-ne $groupCount -or
           [int]$gateResult.release_file_count-ne $groupCount -or
           [int]$gateResult.birth_time_count-ne 100 -or
           [int]$gateResult.unique_birth_time_count-ne $groupCount -or
           [int]$gateResult.unique_release_time_expression_count-ne $groupCount -or
           [int]$gateResult.breadcrumb_count-ne ($groupCount*10) -or
           [string]$gateResult.first_release_tag-cne'rel001' -or
           [string]$gateResult.last_release_tag-cne('rel{0:D3}'-f$groupCount) -or
           -not [bool]$gateResult.stationary_study_present -or
           -not [bool]$gateResult.stationary_solver_present -or
           [bool]$gateResult.electric_force_present -or
           [bool]$gateResult.particle_study_present -or
           [bool]$gateResult.particle_solver_present){
            throw 'Release-construction gate result violates the fixed N=100 contract.'}
        if(-not [string]::Equals(
            [string]$gateResult.particle_table_sha256,
            [string]$runConfig.provenance.particle_source_sha256,
            [StringComparison]::OrdinalIgnoreCase)){
            throw 'Release-construction gate particle-table SHA-256 differs from the frozen binding.'}
        if($releaseFiles.Count-ne $groupCount -or $releaseNameDifference.Count-ne 0){
            throw 'Release-construction gate did not preserve particle_001..particle_100.'}
        if($breadcrumbLines.Count-ne ($groupCount*10)){
            throw 'Release-construction gate did not preserve all 1000 durable breadcrumbs.'}
        $gateValidationExecution=Invoke-IsolatedFrozenPythonModule `
            -Python $python -Package $frozenPythonPackage `
            -Module `
            'msplatform.components.rf_multipole.validate_release_construction_gate' `
            -Arguments @(
                '--run-config',$configDraft,
                '--particle-table',$particleTable,
                '--breadcrumbs',$releaseGateBreadcrumbs,
                '--result',$releaseGateResult,
                '--runtime-dir',$runtimeDir,
                '--output',$releaseGateValidation
            ) -DistributionNames @() -RequiredModuleNames @(
                'msplatform.components.rf_multipole.validate_release_construction_gate'
            ) -ForbiddenRoots @($repoRoot,$projectRoot)
        if(-not(Test-Path -LiteralPath $releaseGateValidation -PathType Leaf)){
            throw 'Frozen release-construction validator did not create its report.'}
        $gateValidation=Get-Content -LiteralPath $releaseGateValidation `
            -Raw -Encoding UTF8|ConvertFrom-Json
        if([string]$gateValidation.status-cne'success' -or
           [int]$gateValidation.particles-ne 100 -or
           [int]$gateValidation.release_files-ne $groupCount -or
           [int]$gateValidation.release_time_expressions-ne $groupCount -or
           [int]$gateValidation.breadcrumbs-ne ($groupCount*10)){
            throw 'Frozen release-construction validator did not close Gate A artifacts.'}
        Write-RunJson -Path $package.summary -Value ([ordered]@{
            schema_version=1;role=$summaryRole;status='success'
            mode=$modeId;execution_stage='release_construction_gate'
            particles=100;release_tags=$groupCount;release_files=$groupCount
            unique_birth_times=$gateResult.unique_birth_time_count;unique_release_time_expressions=$gateResult.unique_release_time_expression_count
            particle_study_present=$false;particle_solver_present=$false
            threshold_result_eligible=$false
            result='results/release_construction_gate.json'
        })
        $runConfig.parameters.lifecycle_stage='complete'
        $runConfig.frozen_python.release_construction_gate_validation=`
            $gateValidationExecution
        Write-RunJson -Atomic -Value $runConfig -Path $configDraft -Depth 100
        $outputs=@($releaseGateModel,$releaseGateResult,$releaseGateBreadcrumbs,
            $releaseGateValidation,$bootstrapReport,$package.summary)
        $outputs+=@($releaseFiles|Select-Object -ExpandProperty FullName)
        $publicSummary=Get-Content $package.summary -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
        $publicSummary.execution_status='completed';$publicSummary.data_validity='valid';$publicSummary.scientific_result='NOT_EVALUATED'
        Write-InterfaceCompletion -Status success -Summary $publicSummary -Outputs $outputs
        "STATUS=PASS RUN_ID=$RunId EXECUTION_STAGE=release_construction_gate RELEASE_TAGS=$groupCount"
        return
    }

    $modelPath=Join-Path $candidateDir 'rf_multipole_ion_optics__model.mph'
    $summaryPath=Join-Path $resultDir 'solver_summary.json'
    $rawMetadataPath=Join-Path $resultDir 'solver_raw_metadata.json'
    $trajectoryPath=Join-Path $resultDir 'rf_trajectory_samples.parquet'
    $particleStatePath=Join-Path $resultDir 'particle_state.parquet'
    $releaseMappingPath=Join-Path $resultDir 'release_source_mapping.parquet'
    $guiMappingPath=Join-Path $nativeScratch 'gui_release_mapping.json'
    foreach ($expected in @(
        $modelPath,
        $rawMetadataPath,
        $runConfig.trajectory_wire,
        $runConfig.particle_state_wire,
        $runConfig.release_mapping_wire,
        $bootstrapReport
    )) {
        if(-not(Test-Path -LiteralPath $expected -PathType Leaf)){
            throw "COMSOL interface output is missing: $expected"}
    }
    $failureStage='canonical_transport_publication'
    $null=Read-InterfaceStoppedNativeReceipt -Path (Join-Path $logDir 'native_completion.json') -ExpectedRunId $RunId
    $pendingTables=Join-Path $nativeScratch 'publish/tables'
    $null=New-Item -ItemType Directory -Path $pendingTables
    $pendingState=Join-Path $pendingTables 'particle_state.parquet'
    $pendingTrajectory=Join-Path $pendingTables 'rf_trajectory_samples.parquet'
    $pendingMapping=Join-Path $pendingTables 'release_source_mapping.parquet'
    Invoke-IsolatedFrozenPythonModule -Python $python -Package $frozenPythonPackage `
      -Module 'msplatform.io.comsol_deterministic_release_mapping' `
      -Arguments @('publish','--wire',$runConfig.release_mapping_wire,'--output',$pendingMapping) `
      -DistributionNames @('pyarrow') -RequiredModuleNames @('msplatform.io.comsol_deterministic_release_mapping') `
      -ForbiddenRoots @($repoRoot)|Out-Null
    foreach($table in @(
        @{module='msplatform.io.rf_transport_observations';arguments=@('state','--solver','COMSOL','--wire',$runConfig.particle_state_wire,'--output',$pendingState)},
        @{module='msplatform.io.comsol_prepared_trajectory';arguments=@('--wire',$runConfig.trajectory_wire,'--output',$pendingTrajectory)}
    )){
        Invoke-IsolatedFrozenPythonModule -Python $python -Package $frozenPythonPackage -Module $table.module `
          -Arguments (@($table.arguments)+@('--prepared-count',[string]$expectedParticles)) `
          -DistributionNames @('pyarrow') -RequiredModuleNames @($table.module) -ForbiddenRoots @($repoRoot)|Out-Null
    }

    [IO.File]::Move($pendingState,$particleStatePath)
    [IO.File]::Move($pendingTrajectory,$trajectoryPath)
    [IO.File]::Move($pendingMapping,$releaseMappingPath)

    $failureStage = 'python_particle_state_metrics'
    $rawSourceEvidence=Open-InterfaceRawSourceEvidence -ArtifactRunDir $package.artifact_run_dir -ExpectedParticles $expectedParticles -MappingPath $releaseMappingPath -GuiMapping $guiMappingPath
    $metricsExecution=Invoke-IsolatedFrozenPythonModule -Python $python -Package $frozenPythonPackage `
        -Module 'msplatform.analysis.analyze_comsol_particle_state_metrics' `
        -Arguments @('--raw-metadata',$rawSourceEvidence.record.path,'--particle-state',$particleStatePath,'--output',$summaryPath,
          '--release-mapping',$rawSourceEvidence.mapping.path,'--release-mapping-sha256',$rawSourceEvidence.mapping.sha256) `
        -DistributionNames @('pyarrow') -RequiredModuleNames @('msplatform.analysis.analyze_comsol_particle_state_metrics') -ForbiddenRoots @($repoRoot)
    $runConfig.frozen_python.metrics_analysis=$metricsExecution
    Write-RunJson -Atomic -Value $runConfig -Path $configDraft -Depth 100
    if(-not(Test-Path -LiteralPath $summaryPath -PathType Leaf)){
        throw 'Python COMSOL particle-state metrics did not create solver_summary.json.'}
    $solverSummary = Get-Content -LiteralPath $summaryPath -Raw -Encoding UTF8 |
        ConvertFrom-Json

    $failureStage = 'comsol_gui_compute_verification'
    $env:RFQUAD_GUI_RUN_ROOT = [string]$package.artifact_run_dir
    $env:RFQUAD_GUI_OBSERVATION_ROOT=Join-Path $package.artifact_run_dir 'results'
    $env:RFQUAD_COMSOL_MODEL_PATH = Join-Path $env:RFQUAD_GUI_RUN_ROOT 'comsol/rf_multipole_ion_optics__model.mph'
    $env:RFQUAD_SOLVER_RAW_METADATA_PATH = $rawSourceEvidence.gui_mapping.path
    $env:RFQUAD_EXPECTED_PARTICLES = [string]$expectedParticles
    $env:RFQUAD_EXPECTED_HITS = [string]$solverSummary.hits
    $env:RFQUAD_EXPECTED_RF_PEAK_V = [string]$resolved.drive.rf_amplitude_V_zero_to_peak_per_group
    $env:RFQUAD_EXPECTED_FREQUENCY_HZ = [string]$resolved.drive.frequency_Hz
    Assert-RfStoreFileRecord $rawSourceEvidence.gui_mapping
    $guiFailure=$null
    try{
        Invoke-InterfaceComsolTask -Task (Join-Path $frozenCodeRoot 'src/msplatform/adapters/comsol/matlab/interface_readiness/verify_nocollision_comsol.m') -Report $guiVerifyReport -Stage gui -State $ownerState -TrackedScratch $nativeScratch -RunConfigPath $configDraft
    }catch{$guiFailure=$_}
    try{
        Confirm-InterfaceGuiProjectionStopped -Evidence $rawSourceEvidence -State $ownerState -Path (Join-Path $logDir 'gui_completion.json') -RunId $RunId
    }catch{
        if($null-eq$guiFailure){throw}
        $guiFailure.Exception.Data['gui_projection_closeout_error']=[string]$_
    }
    if($null-ne$guiFailure){throw $guiFailure}
    $failureStage='comsol_gui_observed_parity_report'
    $guiParity=Read-InterfaceGuiParityReport -ExpectedParticleIds @($rawSourceEvidence.source_ids) -ObservationRoot (Join-Path $package.artifact_run_dir 'results') -ExpectedHits ([int]$solverSummary.hits)
    foreach ($name in $environmentNames | Where-Object {
        $_ -ne 'RFQUAD_RUN_CONFIG'
    }) {
        [Environment]::SetEnvironmentVariable($name,$null)
    }

    $failureStage = 'particle_state_contract'
    $stateContractExecution=Invoke-IsolatedFrozenPythonModule -Python $python -Package $frozenPythonPackage `
        -Module 'msplatform.applications.rf_event_validation' `
        -Arguments @('--state',$particleStatePath,'--state-format','rf_transport_parquet_v1','--particles',$particleTable,'--source-format','ion11',
            '--contract',$frozenInterface,'--axial-offset-mm','0','--frequency-hz',([string]$resolved.drive.frequency_Hz),
            '--phase-rad',([string]$resolved.drive.phase_rad),'--solver','COMSOL','--output',$stateContractReport) `
        -DistributionNames @('pyarrow') -RequiredModuleNames @('msplatform.applications.rf_event_validation','msplatform.results.rf_event_validation','msplatform.components.rf_multipole.event_table','msplatform.adapters.simion.rf_ion11_source','msplatform.contracts.particle_physics','msplatform.contracts.particle_events') -ForbiddenRoots @($repoRoot)
    $runConfig.frozen_python.particle_state_contract=$stateContractExecution
    Write-RunJson -Atomic -Value $runConfig -Path $configDraft -Depth 100

    $failureStage = 'success_manifest'
    Write-RunJson -Path $package.summary -Value ([ordered]@{
        schema_version=1;role='rf_quadrupole_transport_summary';status='success'
        mode=$modeId;particles=$expectedParticles;hits=$solverSummary.hits
        transmission=$solverSummary.transmission
        mean_output_energy_eV=$solverSummary.mean_output_energy_eV
        solver_summary='results/solver_summary.json'
    })
    $runConfig.parameters.lifecycle_stage = 'complete'
    Write-RunJson -Atomic -Value $runConfig -Path $configDraft -Depth 100
    $outputs = @((Join-Path $resultDir 'gui_verification.json'),(Join-Path $resultDir 'gui_source_binding.json'),(Join-Path $resultDir 'gui_observations_saved.mat'),(Join-Path $resultDir 'gui_observations_computed.mat'),$releaseMappingPath,$modelPath,$rawSourceEvidence.record.path,$summaryPath,$trajectoryPath,$particleStatePath,
        $bootstrapReport,$guiVerifyReport,$stateContractReport,
        $package.summary)
    $publicSummary=Get-Content $package.summary -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    $publicSummary.execution_status='completed';$publicSummary.data_validity='valid';$publicSummary.scientific_result='NOT_EVALUATED'
    $publicSummary.gui_verification=Get-InterfaceGuiSummary $guiParity -Report 'results/gui_verification.json'
    Write-InterfaceCompletion -Status success -Summary $publicSummary -Outputs $outputs
    "STATUS=PASS RUN_ID=$RunId HITS=$($solverSummary.hits) TRANSMISSION=$($solverSummary.transmission)"
} catch {
    $interfaceFailure = $_
    $failureReason = "$failureStage`: $($_.Exception.Message)"
    if(-not$ownerState.finalization_started){
        try{
            $failed=@{role=$summaryRole;execution_status='failed';data_validity='unknown';scientific_result='NOT_EVALUATED';failure_stage=$failureStage;failure_reason=$failureReason;recovery_action='inspect_failure'}
            if($ownerState.Contains('release_mapping_wire')-and
               (Test-Path -LiteralPath $ownerState.release_mapping_wire -PathType Leaf)-and
               -not(Test-Path -LiteralPath $ownerState.release_mapping_target)){
                try{
                    $null=Read-InterfaceStoppedNativeReceipt -Path (Join-Path $logDir 'native_completion.json') -ExpectedRunId $RunId -AllowFailed
                    if(Select-String -LiteralPath $bootstrapReport -Pattern '^TIMING_PERSIST_SECONDS=[0-9.eE+\-]+ RAW_SOLUTION_PERSISTED=1\s*$' -Quiet){
                        Invoke-IsolatedFrozenPythonModule -Python $python -Package $frozenPythonPackage `
                          -Module 'msplatform.io.comsol_deterministic_release_mapping' `
                          -Arguments @('publish','--wire',$ownerState.release_mapping_wire,'--output',$ownerState.release_mapping_target) `
                          -DistributionNames @('pyarrow') -RequiredModuleNames @('msplatform.io.comsol_deterministic_release_mapping') `
                          -ForbiddenRoots @($repoRoot)|Out-Null
                    }
                }catch{$interfaceFailure.Exception.Data['release_mapping_closeout_error']=[string]$_}
            }
            $failedOutputs=@(Get-ChildItem -LiteralPath $resultDir,$candidateDir,$logDir -File -ErrorAction SilentlyContinue|ForEach-Object FullName)
            Write-InterfaceCompletion -Status failed -Summary $failed -Outputs $failedOutputs -Failure $interfaceFailure
        }catch{$interfaceFailure.Exception.Data['failure_closure_error']=[string]$_;Write-Warning "Interface failure closure: $($_.Exception.Message)"}
    }
    throw $interfaceFailure
} finally {
    if($null-ne$rawSourceEvidence-and-not$rawSourceEvidence.gui_writer_unknown){
        $rawSourceEvidence.gui_stream.Dispose()
        $rawSourceEvidence.mapping_stream.Dispose()
        $rawSourceEvidence.stream.Dispose()
    }
    Restore-RunEnvironment -Names $environmentNames -Snapshot $environmentSnapshot
}
