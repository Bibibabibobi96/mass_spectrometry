param(
    [Parameter(Mandatory)][ValidateSet('transport_no_collision','transport_interface_readiness')][string]$Mode,
    [Parameter(Mandatory)][string]$ComsolRunId,
    [Parameter(Mandatory)][string]$SimionRunId,
    [Parameter(Mandatory)][string]$WorkspaceRoot,
    [Parameter(Mandatory)][string]$ArtifactRootPath,
    [string]$RunId='',[string]$PythonExe='',[string]$ParticleTablePath='',
    [double]$FrequencyHz=[double]::NaN,[double]$PhaseRad=0.0,
    [Parameter(Mandatory=$true)][string]$StoreWorkerRequest,
    [string]$ComsolManifestPath='',[string]$SimionManifestPath=''
)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$workspaceRoot=(Resolve-Path -LiteralPath $WorkspaceRoot).Path
$artifactRootPath=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ArtifactRootPath)
$python=if($PythonExe){[IO.Path]::GetFullPath($PythonExe)}elseif($env:SIMULATION_PYTHON_EXE){[IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE)}else{throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required'}
$packageRootText=& $python -I -B -c 'from importlib.resources import files;print(files("msplatform"))'
if($LASTEXITCODE-ne0){throw 'Installed msplatform package is unavailable.'}
$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$repoRoot=Split-Path -Parent $packageRoot
. (Join-Path $packageRoot 'execution/resources/workspace_paths.ps1')
$artifactRoot=Resolve-RunArtifactRoot -ArtifactRoot $artifactRootPath -OwnerKind component -OwnerId rf_multipole_ion_optics -Python $python
$sourceRoot=Split-Path -Parent $packageRoot
$projectRoot=Join-Path $packageRoot 'components/rf_multipole'
. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')
. (Join-Path $packageRoot 'workflows/resources/rf_store_worker.ps1')
$storeRequest=Read-RfStoreWorkerRequest -Path $StoreWorkerRequest
$package=New-RfStoreWorkerPackage -Request $storeRequest
$artifactRoot=[string]$storeRequest.package.path_context.artifact_root
. (Join-Path $packageRoot 'workflows/resources/cross_solver_analysis_lifecycle.ps1')
. (Join-Path $packageRoot 'execution/resources/frozen_python_package.ps1')
. (Join-Path $packageRoot 'workflows/resources/rf_publication.ps1')
. (Join-Path $packageRoot 'workflows/resources/particle_table_identity.ps1')
function Resolve-Input([object]$Config,[string]$Name){$m=$Config.inputs.PSObject.Properties[$Name];if($null-eq$m){throw "Source run config lacks input $Name."};$v=[string]$m.Value;if([IO.Path]::IsPathRooted($v)){return [IO.Path]::GetFullPath($v)};[IO.Path]::GetFullPath((Join-Path ([string]$Config.project_root) $v))}
function Copy-ModeInput([object[]]$Pairs){Copy-CrossSolverAnalysisInputs -Pairs $Pairs}
$short=if($Mode -eq 'transport_no_collision'){'no-collision'}else{'interface-readiness'}
if([string]::IsNullOrWhiteSpace($RunId)){$RunId=(Get-Date -Format 'yyyyMMdd_HHmmss')+"__analysis__cross__rf-transport__$short"}
$software=@('COMSOL 6.4','SIMION 2020','Python 3.11')
$inputDir,$resultDir=$package.input_dir,$package.result_dir;$runConfigPath,$summaryPath=$package.run_config,$package.summary;$decisionStatus='NOT_EVALUATED';$role=if($Mode -eq 'transport_no_collision'){'rf_quadrupole_no_collision_cross_solver'}else{'rf_quadrupole_interface_readiness_cross_solver'}
$source=$null
try{
  $source=Get-CrossSolverSourcePair -Python $python -RepoRoot $repoRoot -ArtifactRoot $artifactRoot -ComsolRunId $ComsolRunId -SimionRunId $SimionRunId -ComsolManifestPath $ComsolManifestPath -SimionManifestPath $SimionManifestPath
  $cc,$sc=$source.comsol.config,$source.simion.config;$cp,$sp=$source.comsol.config_path,$source.simion.config_path;$cr,$sr=$source.comsol.run,$source.simion.run
  $modeFile=Join-Path $projectRoot "config\modes\quadrupole_${Mode}.json"
  $frozen=New-CrossSolverFrozenPathSet -InputDir $inputDir -AnalyzerRelativePath 'src\msplatform\workflows\rf_transport_comparison.py' -ModeFilename 'mode_contract.json'
  $frozenPackage=New-FrozenPythonPackage -SourceRoot $sourceRoot -CodeRoot $frozen.module_root -Python $python `
    -PythonModules @('src/msplatform/workflows/rf_transport_comparison.py') `
    -RelativePaths @('src/msplatform/contracts/particle_count_policy.json')
  . (Get-FrozenPythonPackageFile -Package $frozenPackage -RelativePath 'src/msplatform/execution/resources/frozen_python_package.ps1')
  $selectedCountPolicy=Get-FrozenPythonPackageFile -Package $frozenPackage -RelativePath 'src/msplatform/contracts/particle_count_policy.json'
  $base=@(@($modeFile,$frozen.mode),@($source.comsol.manifest,$frozen.comsol_manifest),@($source.simion.manifest,$frozen.simion_manifest),@($cp,$frozen.comsol_config),@($sp,$frozen.simion_config),@((Join-Path $cr 'results\particle_state.csv'),$frozen.comsol_state),@((Join-Path $sr 'results\particle_state.csv'),$frozen.simion_state),@((Join-Path $PSScriptRoot 'cross_solver_analysis_lifecycle.ps1'),$frozen.support))
  $arguments=@('--comsol',$frozen.comsol_state,'--simion',$frozen.simion_state,'--mode-contract',$frozen.mode)
  $inputs=[ordered]@{analyzer=$frozen.analyzer;comparison_core=$frozen.core;mode_contract=$frozen.mode;comsol_manifest=$frozen.comsol_manifest;simion_manifest=$frozen.simion_manifest;comsol_run_config=$frozen.comsol_config;simion_run_config=$frozen.simion_config;comsol_particle_state=$frozen.comsol_state;simion_particle_state=$frozen.simion_state;analysis_lifecycle_support=$frozen.support};foreach($entry in $frozenPackage.files){$inputs['runtime_'+([string]$entry.relative_path-replace'[^A-Za-z0-9]+','_')]=[string]$entry.path}
  if($Mode -eq 'transport_no_collision'){
    if($cc.role-ne'multipole_resolved_comsol_run_config'-or $sc.role-ne'multipole_resolved_simion_run_config'-or $cc.mode-ne'resolved_design_transport'-or $sc.mode-ne'resolved_design_transport'){throw 'No-collision comparison accepts only resolved multipole transport runs.'}
    foreach($config in @($cc,$sc)){if($config.parameters.design_profile_id-ne'official_transport'){throw 'No-collision source run design profile is not official_transport.'}}
    foreach($field in @('parent_resolved_design_sha256','particle_source_sha256','source_family_sha256','operating_point_id')){if([string]$cc.provenance.$field-ne[string]$sc.provenance.$field){throw "No-collision source provenance differs at $field."}}
    $resolved=Resolve-Input $cc 'multipole_resolved_design';$particles=Resolve-Input $cc 'particle_source';$sresolved=Resolve-Input $sc 'multipole_resolved_design';$sparticles=Resolve-Input $sc 'particle_source'
    if((Get-RunFileSha256 $resolved)-ne(Get-RunFileSha256 $sresolved)){throw 'No-collision source resolved designs differ.'};if((Get-RunFileSha256 $particles)-ne(Get-RunFileSha256 $sparticles)){throw 'No-collision source particle files differ.'}
    $metadata=Resolve-Input $cc 'particle_source_metadata';$count=[int]((Get-Content $metadata -Raw -Encoding UTF8|ConvertFrom-Json).particle_count);if($count-le0){throw 'No-collision particle source count is missing or empty.'}
    $fres=Join-Path $inputDir 'resolved_design.json';$fpart=Join-Path $inputDir 'particles.dat';$fmeta=Join-Path $inputDir 'particle_source_metadata.json';$fpolicy=Join-Path $inputDir 'particle_count_policy.json'
    $base+=@(@($resolved,$fres),@($particles,$fpart),@($metadata,$fmeta),@((Join-Path $packageRoot 'contracts\particle_count_policy.json'),$fpolicy));$arguments+=@('--resolved',$fres,'--particle-count-policy',$fpolicy,'--particles',$fpart,'--particle-count',[string]$count);$inputs.resolved_design=$fres;$inputs.particle_table=$fpart;$inputs.particle_source_metadata=$fmeta;$inputs.particle_count_policy=$fpolicy;$role='rf_quadrupole_no_collision_cross_solver';$resultName='no_collision_cross_solver.json';$censusName='no_collision_particle_event_census.csv'
  }else{
    if($cc.role-ne'rf_quadrupole_comsol_run_config'-or $sc.role-ne'rf_quadrupole_simion_run_config'-or $cc.mode-ne$Mode-or $sc.mode-ne$Mode){throw 'Interface comparison accepts only interface transport run configs.'};if($cc.operating_point-ne$sc.operating_point){throw 'COMSOL and SIMION operating points differ.'}
    $cb=Join-Path $inputDir 'comsol_particle_source_binding.json';$sb=Join-Path $inputDir 'simion_particle_source_binding.json';$identity=Assert-RfTransportParticleTableIdentity -Python $python -RepoRoot $repoRoot -Package $frozenPackage -ParticleCountPolicyPath $selectedCountPolicy -ComsolRunConfig $cc -SimionRunConfig $sc -ComsolBindingOutput $cb -SimionBindingOutput $sb -ExplicitIon11Path $ParticleTablePath
    $cres=Resolve-Input $cc 'resolved_design';$sres=Resolve-Input $sc 'resolved_design';$fcr=Join-Path $inputDir 'comsol_resolved_design.json';$fsr=Join-Path $inputDir 'simion_resolved_design.json';$fion=Join-Path $inputDir 'particles.ion';$fcan=Join-Path $inputDir 'particles.csv';$base+=@(@($cres,$fcr),@($sres,$fsr),@($identity.ion11_path,$fion),@($identity.canonical10_path,$fcan));$drive=Get-CrossSolverResolvedDrive -ComsolResolvedDesign $cres -SimionResolvedDesign $sres;if([double]::IsNaN($FrequencyHz)){$FrequencyHz=[double]$drive.frequency_hz}elseif($FrequencyHz-ne[double]$drive.frequency_hz){throw 'Explicit frequency differs from the frozen resolved design.'}
    foreach($entry in @([pscustomobject]@{Solver='COMSOL';State=(Join-Path $cr 'results\particle_state.csv');Particles=$identity.ion11_path;Format='ion11'},[pscustomobject]@{Solver='SIMION';State=(Join-Path $sr 'results\particle_state.csv');Particles=$identity.canonical10_path;Format='canonical'})){
      $contractArgs=@('--state',$entry.State,'--particles',$entry.Particles,'--source-format',$entry.Format,'--contract',(Join-Path $projectRoot 'variants\quadrupole\config\interface_contract.json'),'--frequency-hz',[string]$FrequencyHz,'--phase-rad',[string]$PhaseRad,'--solver',$entry.Solver)
      try{$contractExecution=Invoke-IsolatedFrozenPythonModule -Python $python -Package $frozenPackage -Module 'msplatform.applications.rf_event_validation' -Arguments $contractArgs -RequiredModuleNames @('msplatform.applications.rf_event_validation','msplatform.results.rf_event_validation','msplatform.components.rf_multipole.event_table','msplatform.adapters.simion.rf_ion11_source') -ForbiddenRoots @($repoRoot)}catch{throw [InvalidOperationException]::new("$($entry.Solver) particle-state contract failed.",$_.Exception)}
      if($contractExecution.module_stdout){Write-Host $contractExecution.module_stdout}
    }
    $base+=@(@((Join-Path $projectRoot 'variants\quadrupole\config\interface_contract.json'),(Join-Path $inputDir 'interface_contract.json')));$arguments+=@('--particles',$fion,'--particle-count',[string]$identity.particle_count);$inputs.interface_contract=Join-Path $inputDir 'interface_contract.json';$inputs.particle_table_ion11=$fion;$inputs.particle_table_canonical10=$fcan;$inputs.comsol_resolved_design=$fcr;$inputs.simion_resolved_design=$fsr;$inputs.comsol_particle_source_binding=$cb;$inputs.simion_particle_source_binding=$sb;$count=$identity.particle_count;$role='rf_quadrupole_interface_readiness_cross_solver';$resultName='interface_readiness_cross_solver.json';$censusName='interface_particle_event_census.csv'
  }
  Copy-ModeInput $base;$comparison=Join-Path $resultDir $resultName;$census=Join-Path $resultDir $censusName;Write-RunJson -Path $runConfigPath -Depth 10 -Value ([ordered]@{schema_version=2;role="${role}_run_config";run_id=$RunId;project='rf_multipole_ion_optics';mode="${Mode}_cross_solver_comparison";project_root=$projectRoot;inputs=$inputs;parameters=[ordered]@{comsol_source_run_id=$ComsolRunId;simion_source_run_id=$SimionRunId;particle_count=$count}})
  Assert-FrozenPythonPackage -Package $frozenPackage
  . (Get-FrozenPythonPackageFile -Package $frozenPackage -RelativePath 'src/msplatform/execution/resources/frozen_python_package.ps1')
  $stdout=Join-Path $package.log_dir 'analysis_stdout.txt';$stderr=Join-Path $package.log_dir 'analysis_stderr.txt';$arguments+=@('--output',$comparison,'--census-output',$census);Invoke-CrossSolverAnalyzer -Python $python -AnalyzerModule 'msplatform.workflows.rf_transport_comparison' -Package $frozenPackage -ForbiddenRoots @($repoRoot) -Arguments $arguments -Stdout $stdout -Stderr $stderr -RequiredOutputs @($comparison,$census)
  $report=Get-Content $comparison -Raw -Encoding UTF8|ConvertFrom-Json;if($report.execution_status-ne'success'-or $report.status-notin@('PASS','FAIL','NOT_EVALUATED')){throw 'Cross-solver comparison result identity or status is invalid.'};$decisionStatus=[string]$report.status;$completionStatus=if($decisionStatus-eq'PASS'){'success'}else{'failed'};$summary=[ordered]@{schema_version=2;role="${role}_summary";status=$completionStatus;execution_status='success';decision_status=$decisionStatus;comparison="results/$resultName";census="results/$censusName"};Write-RfStoreWorkerCompletion -Request $storeRequest -Status $completionStatus -Summary $summary -OutputPaths @($comparison,$census,$stdout,$stderr) -RequiredOutputPaths @($comparison,$census) -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped $true
}catch{$failure=$_;$failed=@{schema_version=2;role="${role}_summary";status='failed';failure_reason=$failure.Exception.Message};Write-RfStoreWorkerCompletion -Request $storeRequest -Status failed -Summary $failed -OutputPaths @() -RequiredOutputPaths @() -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped $true -OriginalFailure $failure;throw}
finally{if($null-ne$source){foreach($entry in @($source.comsol,$source.simion)){if($null-ne$entry.reader){$entry.reader.Dispose()}}}}
if($decisionStatus-ne'PASS'){throw "Cross-solver comparison completed with decision $decisionStatus."};"STATUS=PASS RUN_ID=$RunId"
