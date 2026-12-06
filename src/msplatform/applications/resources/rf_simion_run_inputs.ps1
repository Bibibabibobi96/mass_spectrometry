Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

. (Join-Path $PSScriptRoot '../../adapters/simion/resources/rf_run_config.ps1')

function Copy-RegisteredMultipoleSimionLayout {
    <# Materialize only the explicitly selected current Store registration product. #>
    [CmdletBinding()]
    param(
        [Parameter(Mandatory)][string]$Python,
        [Parameter(Mandatory)][string]$ReferencePath,
        [Parameter(Mandatory)][string]$StoreRoot,
        [Parameter(Mandatory)][string]$TemplateDirectory
    )
    $templateDir = [IO.Path]::GetFullPath($TemplateDirectory)
    & $Python -I -B -m msplatform.applications.simion_layout_materialization `
        --reference ([IO.Path]::GetFullPath($ReferencePath)) `
        --store-root ([IO.Path]::GetFullPath($StoreRoot)) --destination $templateDir
    if ($LASTEXITCODE -ne 0) {
        throw 'Current registered SIMION layout materialization failed.'
    }
    $resolutionPath = Join-Path $templateDir 'resolution.json'
    $profile = Get-Content -LiteralPath $resolutionPath -Raw -Encoding UTF8 | ConvertFrom-Json
    return [ordered]@{
        resolution = $resolutionPath
        profile = $profile
        reference = Join-Path $templateDir 'layout_reference.json'
        registration_manifest = Join-Path $templateDir 'registration_run_manifest.json'
        iob = Join-Path $templateDir 'quad_monolithic.iob'
        con = Join-Path $templateDir 'quad_monolithic.con'
        placeholder_pa0 = Join-Path $templateDir 'quad_monolithic.pa0'
    }
}

function Get-VerifiedRfSimionWaveform {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]$ResolvedDesign
    )

    if ($null -eq $ResolvedDesign.drive) {
        throw 'Resolved design drive is missing.'
    }
    $waveformProperty = $ResolvedDesign.drive.PSObject.Properties['waveform']
    if ($null -eq $waveformProperty) {
        throw 'Resolved design drive.waveform is missing.'
    }
    $waveform = [string]$waveformProperty.Value
    if (@('sine','cosine') -cnotcontains $waveform) {
        throw "Resolved design drive.waveform must be exactly sine or cosine; received '$waveform'."
    }
    return $waveform
}

function Get-VerifiedRfSimionResolvedSha256 {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]$ResolvedDesign
    )

    $hashProperty = $ResolvedDesign.PSObject.Properties['resolved_sha256']
    if ($null -eq $hashProperty) {
        throw 'Resolved design resolved_sha256 is missing.'
    }
    $resolvedSha256 = [string]$hashProperty.Value
    if ($resolvedSha256 -cnotmatch '\A[0-9A-Fa-f]{64}\z') {
        throw 'Resolved design resolved_sha256 must contain exactly 64 hexadecimal characters.'
    }
    return $resolvedSha256
}

function Assert-RfSimionEqualLength {
    param(
        [Parameter(Mandatory = $true)][string]$Name,
        [Parameter(Mandatory = $true)][double]$Actual,
        [Parameter(Mandatory = $true)][double]$Expected
    )
    if ([Math]::Abs($Actual - $Expected) -gt 1e-9) {
        throw "$Name mapping differs: actual=$Actual expected=$Expected."
    }
}

function Get-RfSimionRequiredProperty {
    param(
        [Parameter(Mandatory = $true)]$Object,
        [Parameter(Mandatory = $true)][string]$Property,
        [Parameter(Mandatory = $true)][string]$Name
    )
    $member = $Object.PSObject.Properties[$Property]
    if ($null -eq $member -or $null -eq $member.Value) {
        throw "$Name is missing."
    }
    return $member.Value
}

function Get-RfSimionRequiredFiniteNumber {
    param(
        [Parameter(Mandatory = $true)]$Object,
        [Parameter(Mandatory = $true)][string]$Property,
        [Parameter(Mandatory = $true)][string]$Name,
        [switch]$Positive,
        [switch]$NonNegative
    )
    $raw = Get-RfSimionRequiredProperty -Object $Object -Property $Property -Name $Name
    try {
        $value = [double]$raw
    } catch {
        throw "$Name must be numeric."
    }
    if ([double]::IsNaN($value) -or [double]::IsInfinity($value)) {
        throw "$Name must be finite."
    }
    if ($Positive -and $value -le 0) {
        throw "$Name must be positive."
    }
    if ($NonNegative -and $value -lt 0) {
        throw "$Name must be non-negative."
    }
    return $value
}

function Get-RfSimionNumericalDefaults {
    param([Parameter(Mandatory = $true)]$SolverNumerics)

    $steps = $SolverNumerics.baseline_rf_steps_per_period
    $quality = $SolverNumerics.trajectory_quality
    if (($steps -isnot [int] -and $steps -isnot [long]) -or $steps -lt 4 -or $steps -gt [int]::MaxValue) {
        throw 'solver numerics baseline_rf_steps_per_period must be an integer of at least four and at most 2147483647.'
    }
    if (($quality -isnot [int] -and $quality -isnot [long]) -or $quality -lt 1 -or $quality -gt [int]::MaxValue) {
        throw 'solver numerics trajectory_quality must be a positive integer at most 2147483647.'
    }
    return @{rf_steps_per_period = [int]$steps; trajectory_quality = [int]$quality}
}

function Get-RfSimionNumericsQualification {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]$SolverNumerics,
        [Parameter(Mandatory = $true)][int]$RfStepsPerPeriod,
        [Parameter(Mandatory = $true)][int]$TrajectoryQuality,
        [bool]$Exploration = $false
    )

    $defaults = Get-RfSimionNumericalDefaults -SolverNumerics $SolverNumerics
    if ($Exploration -or
        $RfStepsPerPeriod -ne $defaults.rf_steps_per_period -or
        $TrajectoryQuality -ne $defaults.trajectory_quality) {
        return 'exploration_unqualified'
    }
    return 'registered'
}

function New-RfSimionCoreRunConfig {
    [CmdletBinding()]
    param(
        [Parameter(Mandatory = $true)]$ResolvedDesign,
        [Parameter(Mandatory = $true)]$InterfaceContract,
        [Parameter(Mandatory = $true)]$SolverNumerics,
        [Parameter(Mandatory = $true)][int]$RfStepsPerPeriod,
        [Parameter(Mandatory = $true)][int]$TrajectoryQuality,
        [Parameter(Mandatory = $true)][string]$ModeName,
        [Parameter(Mandatory = $true)][string]$OperatingPoint,
        [Parameter(Mandatory = $true)][string]$IobPath,
        [Parameter(Mandatory = $true)][string]$Fly2Path,
        [Parameter(Mandatory = $true)][string]$SourceStatesLua,
        [Parameter(Mandatory = $true)][string]$ParticleStateCsv,
        [Parameter(Mandatory = $true)][string]$TrajectoryCsv,
        [Parameter(Mandatory = $true)][string]$SummaryJson
    )

    if ($RfStepsPerPeriod -le 0) {
        throw 'SIMION rf_steps_per_period must be positive.'
    }
    if ($TrajectoryQuality -le 0) {
        throw 'SIMION trajectory_quality must be positive.'
    }
    if (($SolverNumerics.schema_version -isnot [int] -and $SolverNumerics.schema_version -isnot [long]) -or $SolverNumerics.schema_version -ne 2) {
        throw 'SIMION solver-numerics schema_version must be 2.'
    }
    $numericsContractIdentity = Get-RfSimionRequiredProperty -Object $SolverNumerics `
        -Property 'role' -Name 'solver numerics role'
    if ($numericsContractIdentity -cne 'rf_quadrupole_simion_solver_numerics') {
        throw 'Solver numerics role must be rf_quadrupole_simion_solver_numerics.'
    }
    $numericsStatus = Get-RfSimionRequiredProperty -Object $SolverNumerics `
        -Property 'status' -Name 'solver numerics status'
    if ($numericsStatus -cne 'current_solver_numerics') {
        throw 'Solver numerics status is not current_solver_numerics.'
    }
    # The numerical contract supplies a documented default and qualification
    # baseline.  A run may deliberately choose other positive integration
    # settings; its frozen run-config records those actual settings rather
    # than misrepresenting it as the registered baseline.
    $maximumTimeUs = Get-RfSimionRequiredFiniteNumber -Object $SolverNumerics `
        -Property 'maximum_time_us' -Name 'solver numerics maximum_time_us' -Positive
    $waveform = Get-VerifiedRfSimionWaveform -ResolvedDesign $ResolvedDesign
    $parentResolvedDesignSha256 =
        Get-VerifiedRfSimionResolvedSha256 -ResolvedDesign $ResolvedDesign
    $simionCellMm = Get-RfSimionRequiredFiniteNumber -Object $SolverNumerics `
        -Property 'simion_cell_mm' -Name 'solver numerics simion_cell_mm' -Positive
    $geometry = Get-RfSimionRequiredProperty -Object $ResolvedDesign `
        -Property 'geometry_mm' -Name 'resolved design geometry_mm'
    $enclosure = Get-RfSimionRequiredProperty -Object $geometry `
        -Property 'enclosure' -Name 'resolved design geometry_mm.enclosure'
    $interfaces = Get-RfSimionRequiredProperty -Object $ResolvedDesign `
        -Property 'interfaces_mm' -Name 'resolved design interfaces_mm'
    $entranceInterface = Get-RfSimionRequiredProperty -Object $interfaces `
        -Property 'entrance' -Name 'resolved design interfaces_mm.entrance'
    $exitInterface = Get-RfSimionRequiredProperty -Object $interfaces `
        -Property 'exit' -Name 'resolved design interfaces_mm.exit'
    $planes = Get-RfSimionRequiredProperty -Object $InterfaceContract `
        -Property 'planes' -Name 'interface contract planes'
    $releasePlane = Get-RfSimionRequiredProperty -Object $planes `
        -Property 'release' -Name 'interface contract release plane'
    $rodExitPlane = Get-RfSimionRequiredProperty -Object $planes `
        -Property 'rod_exit' -Name 'interface contract rod-exit plane'
    $handoffPlane = Get-RfSimionRequiredProperty -Object $planes `
        -Property 'handoff' -Name 'interface contract handoff plane'
    $censusPlane = Get-RfSimionRequiredProperty -Object $planes `
        -Property 'census' -Name 'interface contract census plane'
    $releasePlaneMm = Get-RfSimionRequiredFiniteNumber -Object $releasePlane `
        -Property 'z_mm' -Name 'interface release plane z_mm'
    $rodExitPlaneMm = Get-RfSimionRequiredFiniteNumber -Object $rodExitPlane `
        -Property 'z_mm' -Name 'interface rod-exit plane z_mm' -Positive
    $handoffPlaneMm = Get-RfSimionRequiredFiniteNumber -Object $handoffPlane `
        -Property 'z_mm' -Name 'interface handoff plane z_mm' -Positive
    $censusPlaneMm = Get-RfSimionRequiredFiniteNumber -Object $censusPlane `
        -Property 'z_mm' -Name 'interface census plane z_mm' -Positive
    $resolvedReleasePlaneMm = Get-RfSimionRequiredFiniteNumber -Object $entranceInterface `
        -Property 'release_plane_z_mm' -Name 'resolved release plane'
    $resolvedCensusPlaneMm = Get-RfSimionRequiredFiniteNumber -Object $exitInterface `
        -Property 'census_plane_z_mm' -Name 'resolved census plane' -Positive
    $rodZMinMm = Get-RfSimionRequiredFiniteNumber -Object $geometry `
        -Property 'rod_z_min' -Name 'resolved rod_z_min' -NonNegative
    $rodZMaxMm = Get-RfSimionRequiredFiniteNumber -Object $geometry `
        -Property 'rod_z_max' -Name 'resolved rod_z_max' -Positive
    $handoffAuthorityMm = Get-RfSimionRequiredFiniteNumber -Object $enclosure `
        -Property 'exit_front_wall_end_z_mm' -Name 'resolved exit-front handoff plane' -Positive
    Assert-RfSimionEqualLength 'release plane' $releasePlaneMm $resolvedReleasePlaneMm
    Assert-RfSimionEqualLength 'rod-exit plane' $rodExitPlaneMm $rodZMaxMm
    Assert-RfSimionEqualLength 'handoff plane' $handoffPlaneMm $handoffAuthorityMm
    Assert-RfSimionEqualLength 'census plane' `
        $censusPlaneMm $resolvedCensusPlaneMm

    $drive = Get-RfSimionRequiredProperty -Object $ResolvedDesign `
        -Property 'drive' -Name 'resolved design drive'
    $staticElectrodes = Get-RfSimionRequiredProperty -Object $ResolvedDesign `
        -Property 'static_electrodes_V' -Name 'resolved design static_electrodes_V'
    $outerHalfWidthMm = Get-RfSimionRequiredFiniteNumber -Object $enclosure `
        -Property 'outer_half_width_mm' -Name 'resolved enclosure outer_half_width_mm' -Positive
    $vacuumZMinMm = Get-RfSimionRequiredFiniteNumber -Object $enclosure `
        -Property 'vacuum_z_min_mm' -Name 'resolved enclosure vacuum_z_min_mm' -NonNegative
    $vacuumZMaxMm = Get-RfSimionRequiredFiniteNumber -Object $enclosure `
        -Property 'vacuum_z_max_mm' -Name 'resolved enclosure vacuum_z_max_mm' -Positive
    if ($vacuumZMaxMm -le $vacuumZMinMm) {
        throw 'Resolved enclosure vacuum z span must be positive.'
    }
    $commonModeVoltage = Get-RfSimionRequiredFiniteNumber -Object $drive `
        -Property 'common_mode_offset_V' -Name 'resolved common-mode voltage'
    return [ordered]@{
        mode = $ModeName
        operating_point = $OperatingPoint
        iob = [IO.Path]::GetFullPath($IobPath)
        fly2 = [IO.Path]::GetFullPath($Fly2Path)
        source_states = [IO.Path]::GetFullPath($SourceStatesLua)
        particle_state_csv = [IO.Path]::GetFullPath($ParticleStateCsv)
        trajectory_csv = [IO.Path]::GetFullPath($TrajectoryCsv)
        summary_json = [IO.Path]::GetFullPath($SummaryJson)
        trajectory_quality = $TrajectoryQuality
        rf_steps_per_period = $RfStepsPerPeriod
        rf_peak_v = Get-RfSimionRequiredFiniteNumber -Object $drive `
            -Property 'rf_amplitude_V_zero_to_peak_per_group' -Name 'resolved RF amplitude' -Positive
        rf_scale = 1
        axial_scale = 0
        dc_amplitude_v = Get-RfSimionRequiredFiniteNumber -Object $drive `
            -Property 'dc_amplitude_V_per_group' -Name 'resolved DC amplitude' -NonNegative
        frequency_hz = Get-RfSimionRequiredFiniteNumber -Object $drive `
            -Property 'frequency_Hz' -Name 'resolved RF frequency' -Positive
        phase_rad = Get-RfSimionRequiredFiniteNumber -Object $drive `
            -Property 'phase_rad' -Name 'resolved RF phase'
        waveform = $waveform
        rod_electrodes = @(
            [ordered]@{electrode_id=1;electrode_group=1;common_mode_v=$commonModeVoltage}
            [ordered]@{electrode_id=2;electrode_group=2;common_mode_v=$commonModeVoltage}
        )
        static_electrodes = @(
            [ordered]@{electrode_id=3;potential_v=(Get-RfSimionRequiredFiniteNumber -Object $staticElectrodes -Property 'entrance_aperture_plate_and_connector_V' -Name 'resolved entrance voltage')}
            [ordered]@{electrode_id=4;potential_v=(Get-RfSimionRequiredFiniteNumber -Object $staticElectrodes -Property 'exit_outer_enclosure_and_connector_V' -Name 'resolved exit voltage')}
            [ordered]@{electrode_id=5;potential_v=(Get-RfSimionRequiredFiniteNumber -Object $staticElectrodes -Property 'physical_detector_V' -Name 'resolved physical detector voltage')}
        )
        maximum_time_us = $maximumTimeUs
        trajectory_plane_step_mm = $simionCellMm
        rod_z_min_mm = $rodZMinMm
        rod_z_max_mm = $rodZMaxMm
        rod_exit_plane_mm = $rodExitPlaneMm
        handoff_plane_mm = $handoffPlaneMm
        census_plane_mm = $censusPlaneMm
        census_radius_mm = Get-RfSimionRequiredFiniteNumber -Object $enclosure `
            -Property 'physical_detector_radius_mm' -Name 'resolved census radius' -Positive
        radial_escape_radius_mm = $outerHalfWidthMm
        expected_pa_nx = [int][Math]::Round($outerHalfWidthMm / $simionCellMm) + 1
        expected_pa_ny = [int][Math]::Round($outerHalfWidthMm / $simionCellMm) + 1
        expected_pa_nz = [int][Math]::Round(
            ($vacuumZMaxMm - $vacuumZMinMm) / $simionCellMm
        ) + 1
        expected_pa_cell_mm = $simionCellMm
        parent_resolved_design_sha256 = $parentResolvedDesignSha256
    }
}

function Write-RfSimionPreparedFlyIdentity {
    param([Parameter(Mandatory)]$CoreConfig,[Parameter(Mandatory)][string]$Path,
          [Parameter(Mandatory)][string]$CaseName,[Parameter(Mandatory)]$SourcePackage,
          [Parameter(Mandatory)][string[]]$SourceRelativePaths,[Parameter(Mandatory)][string]$ProgramSourcePath,
          [Parameter(Mandatory)][string[]]$NativeFlyArguments)
    # Exclude only transport/output locations. All physical and numerical values
    # are consumed from this same core config by the Lua and native arguments.
    $physical=[ordered]@{}
    foreach($key in $CoreConfig.Keys){
        if($key-notin@('iob','fly2','source_states','particle_state_csv','trajectory_csv','summary_json')){$physical[$key]=$CoreConfig[$key]}
    }
    $projection=[ordered]@{}
    foreach($key in $CoreConfig.Keys){$projection[$key]=if($physical.Contains($key)){$CoreConfig[$key]}else{'@'+$key}}
    $physical.lua_configuration=ConvertTo-RfSimionLuaConfig -CoreConfig $projection -SharedProgramPath $ProgramSourcePath
    $physical.native_fly_arguments=@($NativeFlyArguments)
    $source=[ordered]@{}
    foreach($name in $SourceRelativePaths){
        $canonical=$name.Replace('\','/')
        $matches=@($SourcePackage.files|Where-Object{$_.relative_path.Replace('\','/')-ceq$canonical})
        if($matches.Count-ne1){throw "RF frozen source dependency is missing: $canonical"}
        $source[$canonical]=[string]$matches[0].sha256
    }
    Write-RunJson -Path $Path -Value @{schema_version=1;role='multipole_simion_fly_physics';source_modules=$source;cases=@{$CaseName=$physical}} -Depth 20
}

function Write-RfSimionFieldCheckpoint {
    param([Parameter(Mandatory)][string]$RunDirectory,[Parameter(Mandatory)][string]$IdentityPath,
          [Parameter(Mandatory)][string]$IobPath,[Parameter(Mandatory)]$NativeOperations,
          [Parameter(Mandatory)][string]$Python,[Parameter(Mandatory)][string]$RepoRoot)
    $result=Invoke-RunToolRootContext -RepoRoot $RepoRoot -Operation {
        $OutputEncoding=[Text.UTF8Encoding]::new($false)
        $output=(ConvertTo-Json -InputObject @($NativeOperations|ForEach-Object{$_}) -Depth 30 -Compress)|& $Python -m msplatform.applications.rf_field_reuse write --run $RunDirectory --identity $IdentityPath --iob $IobPath
        if($LASTEXITCODE-ne0){throw 'RF field checkpoint native completion or inventory is invalid.'}
        ($output-join"`n")|ConvertFrom-Json -Depth 50
    }
    Seal-RfSimionCheckpointMembers -Checkpoint $result
    return $result
}

function Read-RfSimionFieldCheckpoint {
    param([Parameter(Mandatory)][string]$SourceRunPath,[Parameter(Mandatory)][string]$IdentityPath,
          [Parameter(Mandatory)][string]$ProgramSourcePath,[Parameter(Mandatory)][string]$Python,
          [Parameter(Mandatory)][string]$RepoRoot,[Parameter(Mandatory)][string]$TemplateIobPath,
          [Parameter(Mandatory)][string]$TemplateConPath)
    return Invoke-RunToolRootContext -RepoRoot $RepoRoot -Operation {
        $output=& $Python -m msplatform.applications.rf_field_reuse read --run $SourceRunPath --identity $IdentityPath --program $ProgramSourcePath --template-iob $TemplateIobPath --template-con $TemplateConPath
        if($LASTEXITCODE-ne0){throw 'RF field checkpoint source identity is invalid.'}
        ($output-join"`n")|ConvertFrom-Json -Depth 50
    }
}
