param(
    [Parameter(Mandatory = $true)]
    [ValidateSet('SIMION','COMSOL')]
    [string]$Solver,
    [Parameter(Mandatory = $true)][string]$BaselineRunId,
    [Parameter(Mandatory = $true)][string]$RefinedRunId,
    [string]$RunId = '',
    [string]$ArtifactRootPath = '',
    [string]$PythonExe = '',
    [string]$BaselineManifestPath = '',
    [string]$RefinedManifestPath = '',
    [Parameter(Mandatory=$true)][string]$StoreWorkerRequest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$python = if ($PythonExe) {
    [IO.Path]::GetFullPath($PythonExe)
} elseif ($env:SIMULATION_PYTHON_EXE) {
    [IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE)
} else {
    throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required'
}
$packageRootText=& $python -I -B -c 'from importlib.resources import files;print(files("msplatform"))'
if($LASTEXITCODE-ne0){throw 'Installed msplatform package is unavailable.'}
$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$repoRoot=Split-Path -Parent $packageRoot
$projectRoot=Join-Path $packageRoot 'components/rf_multipole'
. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')
. (Join-Path $PSScriptRoot 'analysis_run_lifecycle.ps1')
. (Join-Path $packageRoot 'execution/resources/frozen_python_package.ps1')
. (Join-Path $packageRoot 'workflows/resources/rf_publication.ps1')
. (Join-Path $PSScriptRoot 'rf_store_worker.ps1')
$storeRequest=Read-RfStoreWorkerRequest -Path $StoreWorkerRequest
$package=New-RfStoreWorkerPackage -Request $storeRequest
$artifactRoot=if($ArtifactRootPath){[IO.Path]::GetFullPath($ArtifactRootPath)}else{[string]$package.path_context.artifact_root}
$ResultPath=[string]$storeRequest.result_path

if ([string]::IsNullOrWhiteSpace($RunId)) {
    $RunId = (Get-Date -Format 'yyyyMMdd_HHmmss') +
        "__analysis__python__rf-$($Solver.ToLower())-time-convergence"
}
$software = @('Python 3.11')
$inputDir = $package.input_dir
$resultDir = $package.result_dir
$runConfigPath = $package.run_config
$summaryPath = $package.summary
$decisionStatus = 'NOT_EVALUATED'
$sourceGuards=[Collections.Generic.List[IDisposable]]::new()

try {
    $baselineManifest=if($BaselineManifestPath){[IO.Path]::GetFullPath($BaselineManifestPath)}else{Join-Path $artifactRoot "runs\$BaselineRunId\run_manifest.json"}
    $refinedManifest=if($RefinedManifestPath){[IO.Path]::GetFullPath($RefinedManifestPath)}else{Join-Path $artifactRoot "runs\$RefinedRunId\run_manifest.json"}
    foreach($manifest in @($baselineManifest,$refinedManifest)){
      $storeSourceRoot=[IO.Path]::GetFullPath((Join-Path $package.path_context.artifact_root 'assets\native_stage'))
      if(-not ([IO.Path]::GetFullPath($manifest).StartsWith($storeSourceRoot+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase))){
        $sourceGuards.Add((Enter-RunTerminalConsumptionGuard -RunDirectory (Split-Path -Parent $manifest)))
      }
    }

    $runtimeRoot = Join-Path $inputDir 'runtime'
    $runtimeFiles = Get-FrozenPythonPackageRelativePaths -SourceRoot $repoRoot -Python $python `
        -PythonPackages @(
            'src/msplatform/analysis',
            'src/msplatform/components/rf_multipole',
            'src/msplatform/workflows'
        ) `
        -PythonModules @('src/msplatform/adapters/simion/rf_ion11_source.py') `
    -RelativePaths @(
            'src\msplatform\contracts\particle_count_policy.json'
        )
    $frozenPythonSupport = Copy-VerifiedRunInput `
        -Source (Join-Path $packageRoot 'execution/resources/frozen_python_package.ps1') `
        -Destination (Join-Path $inputDir 'frozen_python_package.ps1')
    $frozenPythonPackage = New-FrozenPythonPackage -Python $python `
        -SourceRoot $repoRoot -CodeRoot $runtimeRoot `
        -RelativePaths $runtimeFiles
    $runtimeInputs = [ordered]@{}
    foreach ($entry in $frozenPythonPackage.files) {
        $name = 'runtime_' +
            ([string]$entry.relative_path -replace '[^A-Za-z0-9]+','_').Trim('_')
        $runtimeInputs[$name] = [string]$entry.path
    }
    $frozenContract = Join-Path $inputDir `
        'same_solver_numerical_convergence.json'
    $frozenSimionNumerics = Join-Path $inputDir `
        'simion_solver_numerics.json'
    $frozenComsolNumerics = Join-Path $inputDir `
        'comsol_solver_numerics.json'
    $frozenParticleCountPolicy = Join-Path $inputDir `
        'particle_count_policy.json'
    $frozenAnalysisSupport = Join-Path $inputDir `
        'analysis_run_lifecycle.ps1'
    foreach ($pair in @(
        @(
            (Join-Path $projectRoot `
                'variants\quadrupole\config\same_solver_numerical_convergence.json'),
            $frozenContract
        ),
        @(
            (Join-Path $projectRoot 'variants\quadrupole\config\simion_solver_numerics.json'),
            $frozenSimionNumerics
        ),
        @(
            (Join-Path $projectRoot 'variants\quadrupole\config\comsol_solver_numerics.json'),
            $frozenComsolNumerics
        ),
        @(
            (Join-Path $packageRoot 'contracts\particle_count_policy.json'),
            $frozenParticleCountPolicy
        ),
        @(
            (Join-Path $PSScriptRoot 'analysis_run_lifecycle.ps1'),
            $frozenAnalysisSupport
        )
    )) {
        Copy-VerifiedRunInput -Source $pair[0] -Destination $pair[1] |
            Out-Null
    }
    $requiredInputRoles = @(
        'particle_table',
        'consumed_particle_table',
        'source_ion11',
        'source_canonical10',
        'particle_bundle_metadata',
        'particle_source_family',
        'particle_source_distribution',
        'resolved_design',
        'interface_contract'
    )
    if ($Solver -eq 'SIMION') {
        $requiredInputRoles += @('mode','numerical_contract')
    } else {
        $requiredInputRoles += @(
            'scientific_mode',
            'comsol_solver_numerics'
        )
    }
    $baselineSourceManifest = Get-Content -LiteralPath $baselineManifest -Raw `
        -Encoding UTF8 | ConvertFrom-Json
    $refinedSourceManifest = Get-Content -LiteralPath $refinedManifest -Raw `
        -Encoding UTF8 | ConvertFrom-Json
    $baselineRuntimeRoles = @(
        $baselineSourceManifest.inputs.PSObject.Properties.Name |
            Where-Object {
                $_ -match '^frozen_python_code_[0-9]+$' -or
                $_ -eq 'frozen_python_package_support'
            } | Sort-Object
    )
    $refinedRuntimeRoles = @(
        $refinedSourceManifest.inputs.PSObject.Properties.Name |
            Where-Object {
                $_ -match '^frozen_python_code_[0-9]+$' -or
                $_ -eq 'frozen_python_package_support'
            } | Sort-Object
    )
    if (($baselineRuntimeRoles -join "`n") -cne
        ($refinedRuntimeRoles -join "`n")) {
        throw 'Source frozen-Python input role inventories differ.'
    }
    $requiredInputRoles += $baselineRuntimeRoles
    $requiredOutputRoles = [ordered]@{
        particle_state = 'particle_state.csv'
        solver_summary = 'solver_summary.json'
    }
    if ($Solver -eq 'SIMION') {
        $requiredOutputRoles.pa_core_inventory = 'SHA256SUMS.csv'
    }
    $baselineClosure = Copy-PortableRunManifestClosure `
        -SourceManifest $baselineManifest `
        -Destination (Join-Path $inputDir 'baseline_source') `
        -RequiredInputRoles $requiredInputRoles `
        -RequiredOutputRoles $requiredOutputRoles `
        -BundleMetadataInputRole 'particle_bundle_metadata'
    $refinedClosure = Copy-PortableRunManifestClosure `
        -SourceManifest $refinedManifest `
        -Destination (Join-Path $inputDir 'refined_source') `
        -RequiredInputRoles $requiredInputRoles `
        -RequiredOutputRoles $requiredOutputRoles `
        -BundleMetadataInputRole 'particle_bundle_metadata'
    $frozenBaselineManifest = $baselineClosure.manifest
    $frozenRefinedManifest = $refinedClosure.manifest
    foreach ($manifest in @(
        $frozenBaselineManifest,
        $frozenRefinedManifest
    )) {
        & $python -c 'from msplatform.execution.manifest_verification import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)' `
            $manifest --require-status success `
            --require-project rf_multipole_ion_optics
        if ($LASTEXITCODE -ne 0) {
            throw "Portable source closure verification failed: $manifest"
        }
    }
    $baselineConfig = Get-Content -LiteralPath $baselineClosure.config -Raw `
        -Encoding UTF8 | ConvertFrom-Json
    $refinedConfig = Get-Content -LiteralPath $refinedClosure.config -Raw `
        -Encoding UTF8 | ConvertFrom-Json
    $expectedRole = if ($Solver -eq 'SIMION') {
        'rf_quadrupole_simion_run_config'
    } else {
        'rf_quadrupole_comsol_run_config'
    }
    if ($baselineConfig.role -ne $expectedRole -or
        $refinedConfig.role -ne $expectedRole) {
        throw "Source run-config roles do not identify two $Solver runs."
    }
    $inputs = [ordered]@{
        convergence_contract=$frozenContract
        simion_solver_numerics_contract=$frozenSimionNumerics
        comsol_solver_numerics_contract=$frozenComsolNumerics
        particle_count_policy=$frozenParticleCountPolicy
        baseline_manifest=$frozenBaselineManifest
        refined_manifest=$frozenRefinedManifest
        analysis_run_support=$frozenAnalysisSupport
        frozen_python_package_support=$frozenPythonSupport
    }
    foreach ($entry in $runtimeInputs.GetEnumerator()) {
        $inputs[$entry.Key] = $entry.Value
    }
    Add-RunInputClosure -Inputs $inputs -Prefix 'baseline_source' `
        -Files $baselineClosure.files
    Add-RunInputClosure -Inputs $inputs -Prefix 'refined_source' `
        -Files $refinedClosure.files
    $comparison = Join-Path $resultDir `
        'same_solver_numerical_convergence.json'
    $census = Join-Path $resultDir 'particle_event_census.csv'
    Assert-FrozenPythonPackage -Package $frozenPythonPackage
    . (Get-FrozenPythonPackageFile -Package $frozenPythonPackage -RelativePath 'src/msplatform/execution/resources/frozen_python_package.ps1')
    $frozenPythonEnvironment = Invoke-IsolatedFrozenPythonModule `
        -Python $python -Package $frozenPythonPackage `
        -Module `
        'msplatform.workflows.rf_convergence_comparison' `
        -Arguments @('--help') -DistributionNames @('numpy') -RequiredModuleNames @(
            'msplatform.workflows.rf_convergence_comparison',
            'msplatform.analysis.particle_state_comparison',
            'msplatform.components.rf_multipole.particle_source_binding',
            'msplatform.components.rf_multipole.paired_particle_source_bundle',
            'msplatform.workflows.rf_event_table_validation',
            'msplatform.components.rf_multipole.event_table',
            'msplatform.adapters.simion.rf_ion11_source',
            'msplatform.contracts.particle_physics',
            'msplatform.contracts.particle_count_policy',
            'msplatform.components.rf_multipole',
            'msplatform.components.rf_multipole.source_validation'
        ) -ForbiddenRoots @($repoRoot,$projectRoot) -ProbeOnly
    $runConfiguration = [ordered]@{
        schema_version=2
        role='rf_quadrupole_same_solver_numerical_convergence_run_config'
        run_id=$RunId
        project='rf_multipole_ion_optics'
        mode='same_solver_numerical_convergence'
        project_root=$projectRoot
        inputs=$inputs
        frozen_python=[ordered]@{
            package=$frozenPythonPackage
            environment=$frozenPythonEnvironment
        }
        parameters=[ordered]@{
            solver=$Solver
            baseline_run_id=$BaselineRunId
            refined_run_id=$RefinedRunId
        }
    }
    Write-RunJson -Path $runConfigPath -Depth 12 -Value $runConfiguration

    Invoke-IsolatedFrozenPythonModule `
        -Python $python -Package $frozenPythonPackage `
        -Module `
        'msplatform.workflows.rf_convergence_comparison' `
        -Arguments @(
            '--baseline-manifest',$frozenBaselineManifest,
            '--refined-manifest',$frozenRefinedManifest,
            '--contract',$frozenContract,
            '--comsol-numerics',$frozenComsolNumerics,
            '--simion-numerics',$frozenSimionNumerics,
            '--particle-count-policy',$frozenParticleCountPolicy,
            '--output',$comparison,
            '--census-output',$census
        ) -DistributionNames @('numpy') -RequiredModuleNames @(
            'msplatform.workflows.rf_convergence_comparison',
            'msplatform.analysis.particle_state_comparison',
            'msplatform.components.rf_multipole.particle_source_binding',
            'msplatform.components.rf_multipole.paired_particle_source_bundle',
            'msplatform.workflows.rf_event_table_validation',
            'msplatform.components.rf_multipole.event_table',
            'msplatform.adapters.simion.rf_ion11_source',
            'msplatform.contracts.particle_physics',
            'msplatform.contracts.particle_count_policy',
            'msplatform.components.rf_multipole',
            'msplatform.components.rf_multipole.source_validation'
        ) -ForbiddenRoots @($repoRoot,$projectRoot) | Out-Null
    if (-not (Test-Path -LiteralPath $comparison -PathType Leaf) -or
        -not (Test-Path -LiteralPath $census -PathType Leaf)) {
        throw 'Same-solver comparison execution did not produce required outputs.'
    }
    $report = Get-Content -LiteralPath $comparison -Raw -Encoding UTF8 |
        ConvertFrom-Json
    if ($report.execution_status -ne 'success' -or
        $report.role -ne `
        'rf_quadrupole_same_solver_numerical_convergence_result' -or
        $report.status -notin @('PASS','FAIL','NOT_EVALUATED')) {
        throw 'Same-solver numerical comparison report identity or status is invalid.'
    }
    $decisionStatus = [string]$report.status
    $completionStatus = if ($decisionStatus -eq 'PASS') { 'success' } else { 'failed' }
    Write-RunJson -Path $summaryPath -Depth 12 -Value ([ordered]@{
        schema_version=2
        role='rf_quadrupole_same_solver_numerical_convergence_summary'
        status=$completionStatus
        execution_status='success'
        decision_status=$decisionStatus
        solver=$report.solver
        numerical_parameter=$report.numerical_parameter
        asset_identity=$report.asset_identity
        metrics=$report.metrics
        gates=$report.gates
        comparison='results/same_solver_numerical_convergence.json'
        census='results/particle_event_census.csv'
    })
    $summaryDocument=Get-Content -LiteralPath $summaryPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    Write-RfStoreWorkerCompletion -Request $storeRequest -Status $completionStatus -Summary $summaryDocument `
      -OutputPaths @($comparison,$census,$summaryPath) -RequiredOutputPaths @($comparison,$census,$summaryPath) `
      -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped $true
} catch {
    $failure=$_
    $failedSummary=@{schema_version=2;role='rf_quadrupole_same_solver_numerical_convergence_summary';
      status='failed';execution_status='failed';decision_status='NOT_EVALUATED';failure_reason=$failure.Exception.Message}
    Write-RfStoreWorkerCompletion -Request $storeRequest -Status failed -Summary $failedSummary `
      -OutputPaths @((Get-ChildItem -LiteralPath $resultDir -File -ErrorAction SilentlyContinue|ForEach-Object FullName)) `
      -RequiredOutputPaths @() -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped $true -OriginalFailure $failure
    throw
} finally {
    foreach($guard in $sourceGuards){$guard.Dispose()}
}
if ($decisionStatus -ne 'PASS') {
    throw "Same-solver numerical comparison completed with decision $decisionStatus."
}
"STATUS=PASS RUN_ID=$RunId SOLVER=$Solver"
