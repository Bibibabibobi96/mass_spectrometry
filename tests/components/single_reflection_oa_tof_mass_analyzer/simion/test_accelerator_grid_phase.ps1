param(
  [string]$SimionExe = 'C:\Program Files\SIMION-2020\simion.exe',
  [string]$PythonExe = (Get-Command python -ErrorAction Stop).Path,
  [string]$ArtifactRoot = '',
  [Parameter(Mandatory = $true)][string]$AnalysisStoreRoot,
  [Parameter(Mandatory = $true)][long]$ReserveBytes,
  [string]$RunId = '',
  [switch]$ReuseExisting,
  [switch]$ForceFlights
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Get-GridPhaseFileRecord([string]$Path) {
  $item = Get-Item -LiteralPath $Path -ErrorAction Stop
  if ($item.PSIsContainer) { throw "Expected file: $Path" }
  return [ordered]@{path=$item.FullName; exists=$true; bytes=[long]$item.Length; sha256=(Get-FileHash -LiteralPath $item.FullName -Algorithm SHA256).Hash; retention_role='required_evidence'}
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..\..\..')).Path
$projectRoot = Join-Path $repoRoot 'src\msplatform\components\single_reflection_oa_tof'
$simionRoot = Join-Path $repoRoot 'src\msplatform\adapters\simion\resources'
if (-not $ArtifactRoot) { $ArtifactRoot = $env:MASS_SPECTROMETRY_ARTIFACT_ROOT }
if (-not $ArtifactRoot) { throw 'Explicit ArtifactRoot or MASS_SPECTROMETRY_ARTIFACT_ROOT is required.' }
$ArtifactRoot = [IO.Path]::GetFullPath($ArtifactRoot)
$formalDir = Join-Path $artifactRoot 'formal\simion'
if (-not $RunId) { $RunId = (Get-Date -Format 'yyyyMMdd_HHmmss') + '__test__simion__accelerator-grid-phase' }
& $pythonExe -m msplatform.contracts.artifact_naming run $RunId
if ($LASTEXITCODE -ne 0) { throw "Invalid run_id: $RunId" }
$runDir = Join-Path $artifactRoot "runs\$RunId"
$modelScratch = Join-Path $runDir 'runtime'
$resultDir = Join-Path $runDir 'results'
$workbenchDir = Join-Path $modelScratch 'workbench'
$builder = Join-Path $simionRoot 'build_two_zone_pa.lua'
$gem = Join-Path $simionRoot 'two_zone_accelerator.gem'
$program = Join-Path $simionRoot 'oatof_ideal_grounded.lua'
$fieldExporter = Join-Path $PSScriptRoot 'test_support\export_accelerator_grid_phase_field.lua'
$pythonAnalyzer = Join-Path $repoRoot 'src\msplatform\applications\oa_accelerator_field.py'
$fixedN100 = Join-Path $formalDir 'oatof_comsol_524amu_gaussian_N100.ion'
$contract = Get-Content -LiteralPath (Join-Path $projectRoot 'config\resolved_geometry.json') -Raw -Encoding UTF8 | ConvertFrom-Json
$geometry = $contract.geometry_mm
$accelerator = $contract.geometry_derivation.accelerator
$build = $contract.simion_geometry_build.accelerator

foreach ($path in @($SimionExe,$builder,$gem,$program,$fieldExporter,$pythonAnalyzer,$pythonExe,$fixedN100)) {
  if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Required file is missing: $path" }
}
New-Item -ItemType Directory -Force -Path $modelScratch,$runDir,$resultDir,$workbenchDir | Out-Null
foreach ($extension in @('iob','con','fly2')) {
  Copy-Item -LiteralPath (Join-Path $formalDir ("oatof_ideal_grounded.{0}" -f $extension)) -Destination $workbenchDir -Force
}
$runtimeProgram = Join-Path $workbenchDir 'oatof_ideal_grounded.lua'
Copy-Item -LiteralPath $program -Destination $runtimeProgram -Force
# The copied IOB uses package-relative PA names.  Copy only the arrays needed
# for initial loading and the non-accelerator Fast Adjust operations; the tested
# accelerator is loaded from its case directory through the explicit override.
Copy-Item -LiteralPath (Join-Path $formalDir 'accelerator.pa0') -Destination $workbenchDir -Force
foreach ($pattern in @('reflectron.pa*','flight_tube_ground.pa*','detector_ground.pa*')) {
  Copy-Item -Path (Join-Path $formalDir $pattern) -Destination $workbenchDir -Force
}
$candidateIob = Join-Path $workbenchDir 'oatof_ideal_grounded.iob'
$fieldIob = Join-Path $workbenchDir 'oatof_ideal_grounded.iob'
$singleIon = Join-Path $modelScratch 'fixed_single_particle.ion'
Get-Content -LiteralPath $fixedN100 -TotalCount 1 | Set-Content -LiteralPath $singleIon -Encoding ascii

$cases = @(
  [pscustomobject]@{ Name='formal_crop_p0000'; Phase=0.0;    Back=0.0; Front=0.0; Build=$false; Pa=(Join-Path $formalDir 'accelerator.pa0') },
  [pscustomobject]@{ Name='expanded_p0000';    Phase=0.0;    Back=0.2; Front=0.2; Build=$true;  Pa='' },
  [pscustomobject]@{ Name='expanded_p0125';    Phase=0.0125; Back=0.2; Front=0.2; Build=$true;  Pa='' },
  [pscustomobject]@{ Name='expanded_p0250';    Phase=0.025;  Back=0.2; Front=0.2; Build=$true;  Pa='' },
  [pscustomobject]@{ Name='expanded_p0375';    Phase=0.0375; Back=0.2; Front=0.2; Build=$true;  Pa='' }
)

function Invoke-SimionProcess([string[]]$Arguments,[string]$WorkingDirectory,[string]$Stdout,[string]$Stderr) {
  $process = Start-Process -FilePath $SimionExe -ArgumentList $Arguments -WorkingDirectory $WorkingDirectory `
    -WindowStyle Hidden -Wait -PassThru -RedirectStandardOutput $Stdout -RedirectStandardError $Stderr
  if ($process.ExitCode -ne 0) { throw "SIMION failed with exit code $($process.ExitCode); see $Stderr" }
}

$manifestCases = [Collections.Generic.List[object]]::new()
foreach ($case in $cases) {
  $caseModelDir = Join-Path $modelScratch $case.Name
  $caseRunDir = Join-Path $resultDir (Join-Path 'cases' $case.Name)
  New-Item -ItemType Directory -Force -Path $caseModelDir,$caseRunDir | Out-Null
  if ($case.Build) {
    $paSharp = Join-Path $caseModelDir 'accelerator.pa#'
    $case.Pa = Join-Path $caseModelDir 'accelerator.pa0'
    if ($ReuseExisting -and -not (Test-Path -LiteralPath $case.Pa -PathType Leaf)) { throw 'Recorded PA is missing; reuse refused. Use a new run identity.' }
    if (-not $ReuseExisting) {
      if (Test-Path -LiteralPath $case.Pa) { throw 'Existing PA cannot be overwritten; use a new run identity.' }
      Write-Host ("Building {0}: phase={1} mm, margins=({2},{3}) mm" -f $case.Name,$case.Phase,$case.Back,$case.Front)
      Invoke-SimionProcess @('--nogui','lua',$builder,$gem,$paSharp,
        ([string]$build.cell_xy_mm),([string]$build.cell_z_mm),
        ([string]$geometry.accelerator_bore_half),([string]$geometry.accelerator_ring_width),
        ([string]$geometry.accelerator_insulation_gap),([string]$geometry.accelerator_rear_clearance),
        ([string]$geometry.accelerator_shield_wall),([string]$build.vacuum_margin_mm),([string]$build.max_gib),
        ([string]$case.Back),([string]$case.Front),([string]$case.Phase),
        ([string]$accelerator.d1_mm),([string]$accelerator.d2_mm),([string]$contract.rings.accelerator_count),
        ([string]$geometry.accelerator_repeller_thickness),([string]$geometry.accelerator_ring_thickness),
        ([string]$geometry.accelerator_front_vacuum_margin),([string]$contract.electrodes_V.repeller),
        ([string]$contract.electrodes_V.grid1),'0','0','0','0') $caseModelDir `
        (Join-Path $caseRunDir 'build.log') (Join-Path $caseRunDir 'build.stderr.log')
    }
  }
  if (-not (Test-Path -LiteralPath $case.Pa -PathType Leaf)) { throw "Candidate PA is missing: $($case.Pa)" }

  $oldOverride = $env:OATOF_ACCELERATOR_PA_OVERRIDE
  $oldBack = $env:OATOF_ACCELERATOR_PA_BACK_MARGIN_MM
  $oldPhase = $env:OATOF_ACCELERATOR_PA_GRID_PHASE_Z_MM
  $oldAxisX = $env:OATOF_ACCELERATOR_AXIS_X_MM
  $oldAxisY = $env:OATOF_ACCELERATOR_AXIS_Y_MM
  $oldInstanceZ = $env:OATOF_ACCELERATOR_INSTANCE_Z_MM
  $oldSampleStart = $env:OATOF_ACCELERATOR_SAMPLE_Z_START_MM
  $oldSampleEnd = $env:OATOF_ACCELERATOR_SAMPLE_Z_END_MM
  try {
    $env:OATOF_ACCELERATOR_PA_OVERRIDE = $case.Pa
    $env:OATOF_ACCELERATOR_PA_BACK_MARGIN_MM = [string]$case.Back
    $env:OATOF_ACCELERATOR_PA_GRID_PHASE_Z_MM = [string]$case.Phase
    $env:OATOF_ACCELERATOR_AXIS_X_MM = [string]$contract.coordinate_convention.accelerator_axis_x
    $env:OATOF_ACCELERATOR_AXIS_Y_MM = '0'
    $env:OATOF_ACCELERATOR_INSTANCE_Z_MM = [string]($geometry.accelerator_repeller_z-
      $geometry.accelerator_repeller_thickness-$geometry.accelerator_rear_clearance-$geometry.accelerator_shield_wall)
    $env:OATOF_ACCELERATOR_SAMPLE_Z_START_MM = [string]($geometry.accelerator_repeller_z+0.2)
    $env:OATOF_ACCELERATOR_SAMPLE_Z_END_MM = [string]($geometry.accelerator_grid2_z-0.2)
    $fieldCsv = Join-Path $caseRunDir 'axis_field.csv'
    $env:OATOF_FORMAL_IOB_PATH = $fieldIob
    $env:OATOF_SIMION_FIELD_CSV = $fieldCsv
    $fieldReceipt = Join-Path $caseRunDir 'field_source.json'
    $fieldIdentity = [ordered]@{pa=(Get-GridPhaseFileRecord $case.Pa); iob=(Get-GridPhaseFileRecord $fieldIob); exporter=(Get-GridPhaseFileRecord $fieldExporter); simion=(Get-GridPhaseFileRecord $SimionExe); name=$case.Name; phase=[double]$case.Phase; back=[double]$case.Back; front=[double]$case.Front}
    if ($ReuseExisting) {
      if (-not (Test-Path -LiteralPath $fieldReceipt -PathType Leaf) -or -not (Test-Path -LiteralPath $fieldCsv -PathType Leaf)) { throw 'Recorded field identity or sample is missing; reuse refused.' }
      $recorded = Get-Content -LiteralPath $fieldReceipt -Raw -Encoding UTF8 | ConvertFrom-Json
      $actualField = Get-GridPhaseFileRecord $fieldCsv
      if (($recorded.identity | ConvertTo-Json -Depth 8 -Compress) -ne ($fieldIdentity | ConvertTo-Json -Depth 8 -Compress) -or $recorded.field.sha256 -ne $actualField.sha256 -or [long]$recorded.field.bytes -ne $actualField.bytes) { throw 'Recorded field identity differs; reuse refused.' }
    } else {
      if ((Test-Path -LiteralPath $fieldCsv) -or (Test-Path -LiteralPath $fieldReceipt)) { throw 'Existing field evidence cannot be overwritten; use a new run identity.' }
      Invoke-SimionProcess @('--nogui','lua',$fieldExporter) $workbenchDir `
        (Join-Path $caseRunDir 'field.log') (Join-Path $caseRunDir 'field.stderr.log')
      [ordered]@{schema_version=1; identity=$fieldIdentity; field=(Get-GridPhaseFileRecord $fieldCsv)} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $fieldReceipt -Encoding UTF8
    }

    foreach ($run in @(
      [pscustomobject]@{ Name='single'; N=1; Ion=$singleIon },
      [pscustomobject]@{ Name='fixedN100'; N=100; Ion=$fixedN100 }
    )) {
      $stdout = Join-Path $caseRunDir ($run.Name + '.log')
      $stderr = Join-Path $caseRunDir ($run.Name + '.stderr.log')
      $receiptPath = Join-Path $caseRunDir ($run.Name + '_census_source.json')
      $arrayIdentities = @(Get-ChildItem -LiteralPath $workbenchDir -File | Where-Object { $_.Name -match '\.pa[0-9]*$' } | Sort-Object Name | ForEach-Object { Get-GridPhaseFileRecord $_.FullName })
      $identity = [ordered]@{ion=(Get-GridPhaseFileRecord $run.Ion); iob=(Get-GridPhaseFileRecord $candidateIob); fly2=(Get-GridPhaseFileRecord (Join-Path $workbenchDir 'oatof_ideal_grounded.fly2')); arrays=$arrayIdentities; pa=(Get-GridPhaseFileRecord $case.Pa); program=(Get-GridPhaseFileRecord $runtimeProgram); simion=(Get-GridPhaseFileRecord $SimionExe); name=$case.Name; phase=[double]$case.Phase; back=[double]$case.Back; front=[double]$case.Front; count=[int]$run.N; trajectory_quality=8}
      if ($ReuseExisting -and -not $ForceFlights) {
        if (-not (Test-Path -LiteralPath $receiptPath -PathType Leaf)) { throw 'Recorded flight identity is missing; reuse refused.' }
        $receipt = Get-Content -LiteralPath $receiptPath -Raw -Encoding UTF8 | ConvertFrom-Json
        if (($receipt.identity | ConvertTo-Json -Depth 8 -Compress) -ne ($identity | ConvertTo-Json -Depth 8 -Compress) -or
            ($receipt.log.sha256 -ne (Get-GridPhaseFileRecord $stdout).sha256) -or
            ([long]$receipt.log.bytes -ne (Get-GridPhaseFileRecord $stdout).bytes)) { throw 'Recorded grid-phase flight identity differs; reuse refused.' }
        & $pythonExe -I -B -m msplatform.cli oa-simion-census `
          --log $stdout --ion-file $run.Ion --mode $case.Name --distribution $run.Name | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Grid-phase log analysis failed.' }
      } else {
        if ((Test-Path -LiteralPath $stdout) -or (Test-Path -LiteralPath $stderr) -or (Test-Path -LiteralPath $receiptPath)) { throw 'Existing grid-phase flight evidence cannot be overwritten; use a new run identity.' }
        Write-Host ("Flying {0} / {1}" -f $case.Name,$run.Name)
        $args = @('--nogui','fly','--trajectory-quality','8','--retain-trajectories','0','--particles',$run.Ion,
          '--adjustable','trajectory_quality=8','--adjustable','trajectory_log_enable=1',
          '--adjustable','accelerator_fast_adjust_enable=0',
          '--adjustable',("accelerator_pa_back_margin_mm={0}" -f $case.Back),
          '--adjustable',("accelerator_pa_grid_phase_z_mm={0}" -f $case.Phase),$candidateIob)
        if ($run.N -gt 1) {
          $args = @('--default-num-particles',[string]$run.N) + $args
        }
        Invoke-SimionProcess $args $workbenchDir $stdout $stderr
        & $pythonExe -I -B -m msplatform.cli oa-simion-census `
          --log $stdout --ion-file $run.Ion --mode $case.Name --distribution $run.Name | Out-Null
        if ($LASTEXITCODE -ne 0) { throw 'Grid-phase log analysis failed.' }
        [ordered]@{schema_version=1; identity=$identity; log=(Get-GridPhaseFileRecord $stdout)} | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $receiptPath -Encoding UTF8
      }
    }
  } finally {
    $env:OATOF_ACCELERATOR_PA_OVERRIDE = $oldOverride
    $env:OATOF_ACCELERATOR_PA_BACK_MARGIN_MM = $oldBack
    $env:OATOF_ACCELERATOR_PA_GRID_PHASE_Z_MM = $oldPhase
    $env:OATOF_ACCELERATOR_AXIS_X_MM = $oldAxisX
    $env:OATOF_ACCELERATOR_AXIS_Y_MM = $oldAxisY
    $env:OATOF_ACCELERATOR_INSTANCE_Z_MM = $oldInstanceZ
    $env:OATOF_ACCELERATOR_SAMPLE_Z_START_MM = $oldSampleStart
    $env:OATOF_ACCELERATOR_SAMPLE_Z_END_MM = $oldSampleEnd
  }
  $manifestCases.Add([pscustomobject]@{
    name=$case.Name; phase_mm=$case.Phase; back_margin_mm=$case.Back; front_margin_mm=$case.Front
    pa_path=$case.Pa
    log=(Get-GridPhaseFileRecord (Join-Path $caseRunDir 'fixedN100.log'))
    ion=(Get-GridPhaseFileRecord $fixedN100)
    field=(Get-GridPhaseFileRecord (Join-Path $caseRunDir 'axis_field.csv'))
  })
}

$manifest = [pscustomobject]@{
  schema_version=2
  detector_radius_mm=[double]$contract.simion_detector_marker.active_radius_mm
  ideal_grid_model='simion_one_row_zero_width_native_transmission'
  cases=$manifestCases
}
$manifestPath = Join-Path $runDir 'grid_phase_manifest.json'
$manifest | ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $manifestPath -Encoding utf8
if ($ReserveBytes -le 0) { throw 'ReserveBytes must be positive.' }
$analysisJson = & $pythonExe -m msplatform.cli oa-grid-phase --manifest $manifestPath --artifact-root $AnalysisStoreRoot --reserve-bytes $ReserveBytes
if ($LASTEXITCODE -ne 0) { throw "Grid-phase Python analysis failed with exit code $LASTEXITCODE" }
$analysis = ($analysisJson -join "`n") | ConvertFrom-Json
if ($analysis.status -ne 'PASS' -or -not $analysis.store_run_id -or -not $analysis.report.path) { throw 'Grid-phase Store result is incomplete.' }
$runConfig = Join-Path $runDir 'run_config.json'
[ordered]@{schema_version=1;run_id=$RunId;project='single_reflection_oa_tof_mass_analyzer';mode='accelerator_grid_phase';project_root=$projectRoot;inputs=[ordered]@{formal_iob=(Join-Path $formalDir 'oatof_ideal_grounded.iob');resolved_geometry='config/resolved_geometry.json'};ideal_grid_model='simion_one_row_zero_width_native_transmission'} |
  ConvertTo-Json -Depth 5 | Set-Content -LiteralPath $runConfig -Encoding UTF8
$summaryPath = Join-Path $runDir 'summary.json'
[ordered]@{schema_version=1;role='oa_tof_accelerator_grid_phase_summary';status='success';case_count=$manifestCases.Count;results='results';analysis_store_run_id=$analysis.store_run_id;analysis_report=$analysis.report} |
  ConvertTo-Json -Depth 4 | Set-Content -LiteralPath $summaryPath -Encoding UTF8
$manifestArgs=@('-c','from msplatform.execution.manifest_publication import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)','--run-config',$runConfig,'--status','success','--software','SIMION 2020','--output',$summaryPath,'--output',$manifestPath)
foreach($file in Get-ChildItem -LiteralPath $resultDir -Recurse -File){$manifestArgs+=@('--output',$file.FullName)}
foreach($file in Get-ChildItem -LiteralPath $modelScratch -Recurse -File){$manifestArgs+=@('--output',$file.FullName)}
& $pythonExe @manifestArgs
if($LASTEXITCODE -ne 0){throw 'Grid-phase manifest failed.'}
Write-Host "GRID_PHASE_DIAGNOSTIC_STATUS=PASS"
Write-Host "Manifest: $manifestPath"
Write-Host "Native records: $resultDir"
Write-Host "Analysis Store result: $($analysis.store_run_path)"
