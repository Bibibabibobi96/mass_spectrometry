param(
  [Parameter(Mandatory=$true)][string]$RunId,
  [Parameter(Mandatory=$true)][string]$SourceIonPath,
  [Parameter(Mandatory=$true)][string]$SolverNumericsContractPath,
  [Parameter(Mandatory=$true)][string]$SolverNumericsProfileId,
  [string]$ArtifactRootPath='',
  [Parameter(Mandatory=$true)][string]$PythonExe,
  [Parameter(Mandatory=$true)][string]$StoreWorkerRequest
)

Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$python=[IO.Path]::GetFullPath($PythonExe)
$packageRootText=& $python -I -B -c 'from importlib.resources import files;print(files("msplatform"))'
if($LASTEXITCODE-ne0){throw 'Installed msplatform package is unavailable.'}
$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$repoRoot=Split-Path -Parent $packageRoot
$projectRoot=Join-Path $packageRoot 'components/rf_multipole'
. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')
. (Join-Path $packageRoot 'execution/resources/frozen_python_package.ps1')
. (Join-Path $packageRoot 'applications/resources/rf_design_publication.ps1')
. (Join-Path $packageRoot 'applications/resources/rf_comsol_numerics.ps1')
. (Join-Path $packageRoot 'execution/resources/rf_store_worker.ps1')
$storeRequest=Read-RfStoreWorkerRequest -Path $StoreWorkerRequest
$package=New-RfStoreWorkerPackage -Request $storeRequest
$artifactRoot=[string]$package.path_context.artifact_root
$ResultPath=[string]$storeRequest.result_path
$software=@('COMSOL 6.4','MATLAB R2025b','Python 3.11')
$nativeScratch=[string]$package.native_work
if(-not$nativeScratch-or-not(Test-Path -LiteralPath $nativeScratch -PathType Container)){
  throw 'COMSOL mass-filter requires managed private native work.'
}
$runDir=$package.run_dir;$inputDir=$package.input_dir;$resultDir=$package.result_dir;$logDir=$package.log_dir
New-Item -ItemType Directory -Force -Path (Join-Path $runDir 'comsol'),(Join-Path $runDir 'runtime')|Out-Null
$report=Join-Path $logDir 'comsol_mass_filter_scan.txt'
$scanConfig=Join-Path $inputDir 'comsol_mass_scan_cases.json'
$massScanTask=Join-Path $packageRoot 'adapters/comsol/matlab/mass_filter_reference/run_scan.m'
$nativeAttempted=$false
$cases=@()
$launcherCompletion=Join-Path $logDir 'comsol_launcher_completion.json'
$pathContext=$package.path_context
$script:HostResourceExecutionContext=@{workspace=[string]$pathContext.workspace;python_executable=$python;
  host_state_path=[string]$pathContext.host_resource_state_path;policy_path=(Join-Path $packageRoot 'execution/resources/host_resource_policy.json')}

function Get-MassFilterComsolWriterCompletion {
  param([switch]$ForPublication,[switch]$AllowFailed)
  if(-not$nativeAttempted){
    if($ForPublication){throw 'COMSOL mass-filter native writer was never started.'}
    return @{operations=@();resource_releases=@()}
  }
  if(-not(Test-Path -LiteralPath $launcherCompletion -PathType Leaf)){throw 'COMSOL mass-filter launcher completion is unknown.'}
  $receipt=Get-Content -LiteralPath $launcherCompletion -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  if($receipt.role-cne'comsol_launcher_completion'-or$receipt.run_id-cne$RunId){throw 'COMSOL mass-filter launcher identity differs.'}
  if($null-ne$receipt.host_release.error){throw "COMSOL mass-filter host release failed: $($receipt.host_release.error)"}
  if($receipt.ContainsKey('job')-and$receipt.job.state-ceq'not_created'){
    if($ForPublication){throw 'COMSOL mass-filter native writer was never started.'}
    . (Join-Path $packageRoot 'execution/resources/windows_job_support.ps1')
    $native=$env:MASS_SPECTROMETRY_NATIVE_JOB_CONTROL|ConvertFrom-Json -AsHashtable
    $binding=Get-Content -LiteralPath $native.ack -Raw|ConvertFrom-Json -AsHashtable
    if(@($receipt.operations).Count-ne0-or
       -not(Test-RepositoryJobStopProof -Job $receipt.job -Native $native -Binding $binding)-or
       $receipt.host_release.inherited-or$receipt.host_release.result.status-cne'released'-or
       $receipt.host_release.result.token-cne$receipt.host_release.token){throw 'COMSOL mass-filter not-created proof differs.'}
    # No started operation exists. The exact Job/Host release remains in the
    # launcher and native Store receipts; do not invent an operation to use it.
    return @{operations=@();resource_releases=@()}
  }
  # Both normal publication and failed closeout require the same actual
  # stopped Job and released Host. Only the expected exit status differs.
  . (Join-Path $packageRoot 'execution/resources/windows_job_support.ps1')
  $native=$env:MASS_SPECTROMETRY_NATIVE_JOB_CONTROL|ConvertFrom-Json -AsHashtable
  $binding=Get-Content -LiteralPath $native.ack -Raw|ConvertFrom-Json -AsHashtable
  if(-not$receipt.ContainsKey('job')-or
     -not(Test-RepositoryJobStopProof -Job $receipt.job -Native $native -Binding $binding)-or
     $receipt.host_release.inherited-or$receipt.host_release.result.status-cne'released'-or
     $receipt.host_release.result.token-cne$receipt.host_release.token){
    throw 'COMSOL mass-filter native Job stop and Host release are unconfirmed.'
  }
  $operations=@($receipt.operations)
  if(-not$operations.Count-or(-not$AllowFailed-and$operations[-1].observation.returncode-ne0)){
    throw 'COMSOL mass-filter final native operation did not succeed.'
  }
  foreach($operation in $operations){
    $observation=$operation.observation
    if($observation.exit_confirmed-isnot[bool]-or-not$observation.exit_confirmed-or
       $null-eq$observation.returncode-or$observation.process_id-le0-or
       $observation.process_started_at_utc_ticks-le0){
      throw 'COMSOL mass-filter native writer exit is unconfirmed.'
    }
  }
  $releases=[Collections.Generic.List[object]]::new()
  Add-RfStoreResourceRelease -ResourceReleases $releases -ReleaseId 'comsol' -Receipt @{host_release=$receipt.host_release}
  $operations=@($receipt.operations|ForEach-Object{
    @{operation_id=('comsol-'+$_.operation_id);observation=$_.observation;resource_release_id='comsol'}
  })
  return @{operations=$operations;resource_releases=@($releases.ToArray())}
}

try {
  $execution=Get-Content -LiteralPath $package.request_path -Raw -Encoding UTF8|ConvertFrom-Json
  if($execution.role-cne'managed_stage_request'-or$execution.stage.run_id-cne$RunId-or
     $execution.payload.capability-cne'mass_filter_reference'-or$execution.payload.solver-cne'comsol'){
    throw 'COMSOL mass-filter execution limits are not bound to this run.'
  }
  $nativeLimits=$execution.payload.native_execution_limits
  if($nativeLimits.transient_run_directory_bytes-le0-or
     $nativeLimits.transient_run_directory_bytes-ne$execution.capacity.committed_new_bytes){
    throw 'COMSOL mass-filter native storage limit differs from the managed commitment.'
  }
  $officialNumerics=Join-Path $projectRoot 'variants\quadrupole\config\comsol_solver_numerics.json'
  $requestedNumerics=if([IO.Path]::IsPathRooted($SolverNumericsContractPath)){
    [IO.Path]::GetFullPath($SolverNumericsContractPath)
  }else{
    [IO.Path]::GetFullPath((Join-Path $repoRoot $SolverNumericsContractPath))
  }
  $requestedSource=if([IO.Path]::IsPathRooted($SourceIonPath)){
    [IO.Path]::GetFullPath($SourceIonPath)
  }else{
    [IO.Path]::GetFullPath((Join-Path $repoRoot $SourceIonPath))
  }
  if(-not(Test-Path -LiteralPath $requestedSource -PathType Leaf)){
    throw "Mass-filter source ION11 table is missing: $requestedSource"
  }
  $sources=@{
    baseline=Join-Path $projectRoot 'variants\quadrupole\config\baseline.json'
    mode=Join-Path $projectRoot 'config\modes\quadrupole_mass_filter_reference.json'
    resolved_design=Join-Path $projectRoot 'variants\quadrupole\config\resolved_design_mass_filter.json'
    interface_contract=Join-Path $projectRoot 'variants\quadrupole\config\interface_contract.json'
    comsol_solver_numerics=$officialNumerics
    particles=$requestedSource
  }
  foreach($key in @($sources.Keys)){
    $destination=Join-Path $inputDir (Split-Path -Leaf $sources[$key])
    Copy-Item -LiteralPath $sources[$key] -Destination $destination
    $sources[$key]=$destination
  }
  $numericsCompilation=Compile-RfComsolSolverNumerics `
    -OfficialContractPath $sources.comsol_solver_numerics `
    -RequestedContractPath $requestedNumerics `
    -ProfileId $SolverNumericsProfileId
  $compiledNumerics=$numericsCompilation.compiled
  $frozenPythonSupport = Copy-VerifiedRunInput `
      -Source (Join-Path $packageRoot 'execution/resources/frozen_python_package.ps1') `
      -Destination (Join-Path $inputDir 'frozen_python_package.ps1')
  . $frozenPythonSupport
    . (Join-Path $packageRoot 'applications/resources/rf_design_publication.ps1')
  $analysisModule = 'msplatform.applications._rf_mass_filter_evaluation_worker'
  $analysisFiles = Get-FrozenPythonPackageRelativePaths -SourceRoot $repoRoot -Python $python `
      -PythonPackages @(
          'src/msplatform/analysis',
          'src/msplatform/components/rf_multipole'
      ) `
      -PythonModules @('src/msplatform/io/comsol_deterministic_release_mapping.py') `
      -RelativePaths @('src/msplatform/applications/resources/rf_comsol_numerics.ps1')
  $frozenMatlabRelativePaths=@(
      'src/msplatform/adapters/comsol/launcher/rf_mass_filter_scan.ps1',
      'src/msplatform/adapters/comsol/matlab/create_multipole_round_rods.m',
      'src/msplatform/adapters/comsol/matlab/configure_comsol_mesh.m',
      'src/msplatform/adapters/comsol/matlab/add_comsol_size_feature.m',
      'src/msplatform/adapters/comsol/matlab/read_comsol_mesh_size_controls.m',
      'src/msplatform/adapters/comsol/matlab/load_rf_quadrupole_contract.m',
      'src/msplatform/adapters/comsol/matlab/solve_deterministic_rf_quadrupole_particles.m',
      'src/msplatform/adapters/comsol/matlab/classify_finite_particle_terminal.m',
      'src/msplatform/adapters/comsol/matlab/visit_rf_particle_windows.m',
      'src/msplatform/adapters/comsol/matlab/extract_rf_particle_records.m',
        'src/msplatform/adapters/comsol/matlab/plan_rf_exact_birth_releases.m',
      'src/msplatform/adapters/comsol/matlab/mass_filter_reference/run_scan.m'
  )
  $frozenAnalysisPackage = New-FrozenPythonPackage -Python $python `
      -SourceRoot $repoRoot -CodeRoot (Join-Path $inputDir 'analysis_runtime') `
      -RelativePaths @($analysisFiles+$frozenMatlabRelativePaths)
  $analysisRequiredModules = @($analysisModule,
      'msplatform.applications.rf_mass_filter_evaluation',
      'msplatform.components.rf_multipole.mass_filter_functional',
      'msplatform.results.rf_mass_filter_scan',
      'msplatform.results.rf_mass_filter_response',
      'msplatform.analysis.mass_response',
      'msplatform.particle_release.paired_mass_scan',
      'msplatform.io.file_identity','msplatform.io.rf_transport_observations','msplatform.analysis.peak_metrics',
      'msplatform.io.comsol_deterministic_release_mapping')
  $analysisDistributions = @('matplotlib','numpy','scipy','pyarrow')
  Assert-FrozenPythonPackage -Package $frozenAnalysisPackage
  . (Get-FrozenPythonPackageFile -Package $frozenAnalysisPackage -RelativePath 'src/msplatform/execution/resources/frozen_python_package.ps1')
  $frozenAnalysisEnvironment = Invoke-IsolatedFrozenPythonModule `
      -Python $python -Package $frozenAnalysisPackage -Module $analysisModule `
      -Arguments @('--help') -DistributionNames $analysisDistributions `
      -RequiredModuleNames $analysisRequiredModules `
      -ForbiddenRoots @($repoRoot,$projectRoot) -ProbeOnly
  $codeInputs=[ordered]@{}
  $codeSources=[ordered]@{
    runner=$PSCommandPath
    matlab_task=$massScanTask
    comsol_builder=(Join-Path $packageRoot 'adapters/comsol/matlab/solve_deterministic_rf_quadrupole_particles.m')
    contract_loader=(Join-Path $packageRoot 'adapters/comsol/matlab/load_rf_quadrupole_contract.m')
    case_preparer=(Join-Path $packageRoot 'applications/_rf_mass_scan_source_worker.py')
    paired_mass_library=(Join-Path $packageRoot 'particle_release/paired_mass_scan.py')
  }
  foreach($key in $codeSources.Keys){
    $extension=[IO.Path]::GetExtension($codeSources[$key]);$destination=Join-Path $inputDir "$key$extension.txt"
    Copy-Item -LiteralPath $codeSources[$key] -Destination $destination;$codeInputs[$key]=$destination
  }
  $codeInputs.result_analyzer = Get-FrozenPythonPackageFile `
    -Package $frozenAnalysisPackage `
    -RelativePath 'src/msplatform/applications/_rf_mass_filter_evaluation_worker.py'
  $codeInputs.state_metrics_analyzer = Get-FrozenPythonPackageFile `
    -Package $frozenAnalysisPackage `
    -RelativePath 'src/msplatform/analysis/analyze_comsol_particle_state_metrics.py'
  $codeInputs.frozen_python_package_support = $frozenPythonSupport
  foreach ($entry in $frozenAnalysisPackage.files) {
    $name = 'analysis_runtime_' +
      ([string]$entry.relative_path -replace '[^A-Za-z0-9]+','_').Trim('_')
    $codeInputs[$name] = [string]$entry.path
  }
  $caseTableDir=Join-Path $inputDir 'particle_cases'
  $caseMetadata=Join-Path $inputDir 'particle_cases.json'
  & $python -m `
    msplatform.applications._rf_mass_scan_source_worker comsol `
    --source $sources.particles --mode $sources.mode --output-dir $caseTableDir --metadata $caseMetadata
  if($LASTEXITCODE-ne 0){throw 'COMSOL mass-case preparation failed.'}
  $prepared=Get-Content -LiteralPath $caseMetadata -Raw -Encoding UTF8|ConvertFrom-Json
  $massCount=@($prepared.cases).Count
  $particlesPerMass=[int]$prepared.cases[0].particles
  $totalParticles=[int](($prepared.cases|Measure-Object -Property particles -Sum).Sum)
  $centerMass=[double]$prepared.cases[[math]::Floor($massCount/2)].mass_Th
  $cases=@()
  foreach($case in $prepared.cases){
    $mass=[double]$case.mass_Th;$token=('{0:g}' -f $mass).Replace('.','p')
    $caseResultDir=Join-Path $resultDir "mass_$token`_Th"
    $caseComsolDir=Join-Path $runDir "comsol\mass_$token`_Th"
    $caseRuntimeDir=Join-Path $runDir "runtime\mass_$token`_Th"
    New-Item -ItemType Directory -Force -Path $caseResultDir,$caseComsolDir,$caseRuntimeDir|Out-Null
    $caseConfigPath=Join-Path $inputDir "case_mass_$token`_Th.json"
    $caseConfig=[ordered]@{
      schema_version=1;role='rf_quadrupole_comsol_mass_filter_case';run_id="${RunId}--mass-${token}-Th"
      project='rf_multipole_ion_optics';mode='mass_filter_reference'
      workflow_id='mass_filter_reference';operating_point="mass_$token`_Th"
      inputs=[ordered]@{
        resolved_design=$sources.resolved_design
        scientific_mode=$sources.mode
        interface_contract=$sources.interface_contract
        comsol_solver_numerics=$sources.comsol_solver_numerics
        particle_table=[string]$case.particle_table
      }
      compiled_scientific_spec=[ordered]@{
        role='rf_quadrupole_comsol_mass_filter_scientific_spec'
        workflow_id='mass_filter_reference'
        source_axial_offset_mm=0.0
      }
      compiled_solver_numerics=$compiledNumerics
      solver_numerics_contract_id=$compiledNumerics.authority.contract_id
      solver_numerics_contract_logical_sha256=$compiledNumerics.authority.logical_sha256
      solver_numerics_profile_id=$compiledNumerics.selection.profile_id
      numerical_experiment_id=$compiledNumerics.selection.numerical_experiment_id
      particles=[int]$case.particles
      results_dir=$caseResultDir;comsol_dir=$caseComsolDir;runtime_dir=$caseRuntimeDir
      comsol_rf_steps_per_period=$compiledNumerics.trajectory.rf_steps_per_period
      comsol_mesh_auto_level=$compiledNumerics.mesh.global_auto_level
      maximum_time_us=$compiledNumerics.trajectory.maximum_time_us
      output_policy=[ordered]@{
        save_model=($mass-eq $centerMass)
        write_detailed_outputs=$false
      }
    }
    Write-RunJson -Value $caseConfig -Path $caseConfigPath
    $cases+=,[ordered]@{mass_Th=$mass;run_config=$caseConfigPath;solver_summary=(Join-Path $caseResultDir 'solver_summary.json');raw_metadata=(Join-Path $caseResultDir 'solver_raw_metadata.json');particle_state=(Join-Path $caseResultDir 'particle_state.parquet');release_source_mapping=(Join-Path $caseResultDir 'release_source_mapping.parquet')}
  }
  Write-RunJson -Value ([ordered]@{schema_version=1;role='rf_quadrupole_comsol_mass_filter_scan_execution';cases=$cases}) -Path $scanConfig
  $runConfiguration=[ordered]@{
    role='rf_quadrupole_comsol_mass_filter_run_config';run_id=$RunId
    inputs=[ordered]@{
      baseline=$sources.baseline
      mode=$sources.mode
      resolved_design=$sources.resolved_design
      interface_contract=$sources.interface_contract
      comsol_solver_numerics=$sources.comsol_solver_numerics
      source_ion11=$sources.particles
      particle_cases=$caseMetadata
      scan_execution=$scanConfig
      code=$codeInputs
    }
    frozen_python=[ordered]@{package=$frozenAnalysisPackage;environment=$frozenAnalysisEnvironment}
    compiled_solver_numerics=$compiledNumerics
    solver_numerics_contract_id=$compiledNumerics.authority.contract_id
    solver_numerics_contract_logical_sha256=$compiledNumerics.authority.logical_sha256
    solver_numerics_profile_id=$compiledNumerics.selection.profile_id
    numerical_experiment_id=$compiledNumerics.selection.numerical_experiment_id
    parameters=[ordered]@{particles_per_mass=$particlesPerMass;masses=$massCount;transport_table_format='rf_transport_parquet_v1';release_mapping_format='comsol_deterministic_release_mapping_parquet_v1';total_particles=$totalParticles;rf_steps_per_period=$compiledNumerics.trajectory.rf_steps_per_period;mesh_auto_level=$compiledNumerics.mesh.global_auto_level;compact_outputs=$true;saved_model_mass_Th=$centerMass;lifecycle_stage='inputs_frozen'}
  }
  Write-RunJson -Atomic -Value $runConfiguration -Path $package.configuration_contribution -Depth 100

  $massScanTask=Join-Path $frozenAnalysisPackage.code_root 'src/msplatform/adapters/comsol/matlab/mass_filter_reference/run_scan.m'
  . (Get-FrozenPythonPackageFile -Package $frozenAnalysisPackage -RelativePath 'src/msplatform/adapters/comsol/launcher/rf_mass_filter_scan.ps1')
  Invoke-RfMassFilterComsolScan -PackageRoot $packageRoot -HostContext $script:HostResourceExecutionContext `
    -ScanConfig $scanConfig -TaskScript $massScanTask -ReportPath $report -RunId $RunId -RunDir $runDir -MeterRunDir $package.artifact_run_dir `
    -CompletionPath $launcherCompletion -NativeAttempted ([ref]$nativeAttempted) -TrackedScratch $nativeScratch `
    -Limits $nativeLimits -UsagePath (Join-Path $logDir 'comsol_mass_scan_resource_usage.json')

  $writerCompletion=Get-MassFilterComsolWriterCompletion -ForPublication
  $pendingRoot=Join-Path $nativeScratch 'publish'
  $null=New-Item -ItemType Directory -Path $pendingRoot
  for($index=0;$index-lt$cases.Count;$index++){
    $case=$cases[$index]
    $wire=Join-Path $nativeScratch ('particle_state_wire_{0:D4}.csv' -f ($index+1))
    $mappingWire=Join-Path $nativeScratch ('release_mapping_wire_{0:D4}.json' -f ($index+1))
    foreach($path in @($case.raw_metadata,$wire,$mappingWire)){
      if(-not(Test-Path -LiteralPath $path -PathType Leaf)){throw "Mass-case output is missing: $path"}
    }
    $pendingState=Join-Path $pendingRoot ('particle_state_{0:D4}.parquet' -f ($index+1))
    Invoke-IsolatedFrozenPythonModule -Python $python -Package $frozenAnalysisPackage `
      -Module 'msplatform.io.rf_transport_observations' `
      -Arguments @('state','--solver','COMSOL','--wire',$wire,'--output',$pendingState,
        '--prepared-count',[string]$prepared.cases[$index].particles) -DistributionNames @('pyarrow') `
      -RequiredModuleNames @('msplatform.io.rf_transport_observations') -ForbiddenRoots @($repoRoot,$projectRoot) | Out-Null
    $pendingMapping=Join-Path $pendingRoot ('release_source_mapping_{0:D4}.parquet' -f ($index+1))
    Invoke-IsolatedFrozenPythonModule -Python $python -Package $frozenAnalysisPackage `
      -Module 'msplatform.io.comsol_deterministic_release_mapping' `
      -Arguments @('publish','--wire',$mappingWire,'--output',$pendingMapping) -DistributionNames @('pyarrow') `
      -RequiredModuleNames @('msplatform.io.comsol_deterministic_release_mapping') -ForbiddenRoots @($repoRoot,$projectRoot) | Out-Null
    [IO.File]::Move($pendingMapping,$case.release_source_mapping)
    [IO.File]::Move($pendingState,$case.particle_state)
  }
  foreach($case in $cases){
    $mapping=New-RfStoreFileRecord -Path $case.release_source_mapping
    Invoke-IsolatedFrozenPythonModule `
      -Python $python -Package $frozenAnalysisPackage `
      -Module 'msplatform.analysis.analyze_comsol_particle_state_metrics' `
      -Arguments @('--raw-metadata',$case.raw_metadata,'--particle-state',$case.particle_state,
        '--output',$case.solver_summary,'--release-mapping',$mapping.path,'--release-mapping-sha256',$mapping.sha256) -DistributionNames $analysisDistributions `
      -RequiredModuleNames $analysisRequiredModules `
      -ForbiddenRoots @($repoRoot,$projectRoot) | Out-Null
    if(-not(Test-Path -LiteralPath $case.solver_summary -PathType Leaf)){
      throw "Python COMSOL particle-state metrics did not create summary: $($case.mass_Th) Th"}
  }
  $response=Join-Path $resultDir 'mass-response__comsol.parquet'
  $metrics=Join-Path $resultDir 'mass-filter__comsol-functional-metrics.json'
  Invoke-IsolatedFrozenPythonModule `
    -Python $python -Package $frozenAnalysisPackage -Module $analysisModule `
    -Arguments @(
      '--scan-config',$scanConfig,'--mode',$sources.mode,
      '--response',$response,'--metrics',$metrics
    ) -DistributionNames $analysisDistributions `
    -RequiredModuleNames $analysisRequiredModules `
    -ForbiddenRoots @($repoRoot,$projectRoot) | Out-Null
  $metricDocument=Get-Content -LiteralPath $metrics -Raw -Encoding UTF8|ConvertFrom-Json
  Write-RunJson -Path $package.summary -Value ([ordered]@{
    schema_version=1;role='rf_quadrupole_comsol_mass_filter_summary';status='success';mode='mass_filter_reference'
    particles=$totalParticles;masses=$massCount;functional_gate=$metricDocument.status;response='results/mass-response__comsol.parquet'
    metrics='results/mass-filter__comsol-functional-metrics.json'
    claim_limit=$metricDocument.claim_limit
  })
  $outputs=@($report,$response,$metrics,$package.summary)
  foreach($case in $cases){$outputs+=@($case.raw_metadata,$case.solver_summary,$case.particle_state,$case.release_source_mapping)}
  $centerToken=('{0:g}' -f $centerMass).Replace('.','p')
  $centerModel=Join-Path $runDir "comsol\mass_$centerToken`_Th\rf_multipole_ion_optics__model.mph"
  if(Test-Path -LiteralPath $centerModel -PathType Leaf){$outputs+=$centerModel}
  $summaryDocument=Get-Content -LiteralPath $package.summary -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  Write-RfStoreWorkerCompletion -Request $storeRequest -Status success -Summary $summaryDocument `
    -OutputPaths $outputs -RequiredOutputPaths (@($response,$metrics,$package.summary)+@($cases.release_source_mapping)) `
    -WriterCompletion $writerCompletion -WritersStopped $true
  "STATUS=PASS RUN_ID=$RunId FUNCTIONAL_GATE=$($metricDocument.status)"
} catch {
  $failure=$_
  $failedSummary=@{schema_version=1;role='rf_quadrupole_comsol_mass_filter_summary';status='failed';
    execution_status='failed';failure_reason=$failure.Exception.Message}
  try{$writerCompletion=Get-MassFilterComsolWriterCompletion -AllowFailed}catch{
    $failure.Exception.Data['writer_completion_error']=$_.Exception.Message
    throw $failure
  }
  if($writerCompletion.operations.Count-and$cases.Count){
    for($index=0;$index-lt$cases.Count;$index++){
      $case=$cases[$index]
      $mappingWire=Join-Path $nativeScratch ('release_mapping_wire_{0:D4}.json' -f ($index+1))
      if(-not(Test-Path -LiteralPath $mappingWire -PathType Leaf)-or(Test-Path -LiteralPath $case.release_source_mapping)){continue}
      try{
        Invoke-IsolatedFrozenPythonModule -Python $python -Package $frozenAnalysisPackage `
          -Module 'msplatform.io.comsol_deterministic_release_mapping' `
          -Arguments @('publish','--wire',$mappingWire,'--output',$case.release_source_mapping) `
          -DistributionNames @('pyarrow') -RequiredModuleNames @('msplatform.io.comsol_deterministic_release_mapping') `
          -ForbiddenRoots @($repoRoot,$projectRoot) | Out-Null
      }catch{$failure.Exception.Data['release_mapping_closeout_'+($index+1)]=[string]$_}
    }
  }
  $failureOutputs=@((Get-ChildItem -LiteralPath $resultDir,$logDir -Recurse -File -ErrorAction SilentlyContinue|ForEach-Object FullName))
  $closedMappingPaths=@($cases|ForEach-Object {$_.release_source_mapping}|Where-Object{$_-in$failureOutputs})
  Write-RfStoreWorkerCompletion -Request $storeRequest -Status failed -Summary $failedSummary `
    -OutputPaths $failureOutputs -RequiredOutputPaths $closedMappingPaths -WriterCompletion $writerCompletion `
    -WritersStopped $true -OriginalFailure $failure
  throw $failure
}
