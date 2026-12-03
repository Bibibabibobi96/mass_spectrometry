param(
    [Parameter(Mandatory = $true)][string]$ComsolRunId,
    [Parameter(Mandatory = $true)][string]$SimionRunId,
    [Parameter(Mandatory = $true)][string]$L1RunId,
    [Parameter(Mandatory = $true)][string]$WorkspaceRoot,
    [Parameter(Mandatory = $true)][string]$ArtifactRootPath,
    [string]$RunId = '',
    [string]$PythonExe = '',
    [string]$ComsolManifestPath = '',
    [string]$SimionManifestPath = '',
    [string]$L1ManifestPath = '',
    [Parameter(Mandatory=$true)][string]$StoreWorkerRequest
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
$workspaceRoot = (Resolve-Path -LiteralPath $WorkspaceRoot).Path
$artifactRootPath = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ArtifactRootPath)
$python = if ($PythonExe) {
    [IO.Path]::GetFullPath($PythonExe)
} elseif ($env:SIMULATION_PYTHON_EXE) {
    [IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE)
} else {
    throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required'
}
$packageRootText = & $python -I -B -c 'from importlib.resources import files;print(files("msplatform"))'
if ($LASTEXITCODE -ne 0) { throw 'Installed msplatform package is unavailable.' }
$packageRoot = (Resolve-Path -LiteralPath $packageRootText).Path
$repoRoot=Split-Path -Parent $packageRoot
$artifactRoot = [IO.Path]::GetFullPath($ArtifactRootPath)
$sourceRoot = $repoRoot
$projectRoot = Join-Path $packageRoot 'components/rf_multipole'
. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')
. (Join-Path $packageRoot 'execution/resources/analysis_run_lifecycle.ps1')
. (Join-Path $packageRoot 'execution/resources/frozen_python_package.ps1')
. (Join-Path $packageRoot 'workflows/resources/rf_publication.ps1')
. (Join-Path $packageRoot 'workflows/resources/rf_store_worker.ps1')
$storeRequest=Read-RfStoreWorkerRequest -Path $StoreWorkerRequest
$package=New-RfStoreWorkerPackage -Request $storeRequest
$artifactRoot=[IO.Path]::GetFullPath($ArtifactRootPath)
$ResultPath=[string]$storeRequest.result_path

if ([string]::IsNullOrWhiteSpace($RunId)) {
    $RunId = (Get-Date -Format 'yyyyMMdd_HHmmss') +
        '__analysis__python__rf-mass-filter-response-comparison'
}
$software = @('Python 3.11')
$inputDir = $package.input_dir
$resultDir = $package.result_dir
$runConfigPath = $package.run_config
$summaryPath = $package.summary
$sourceGuards=[Collections.Generic.List[IDisposable]]::new()

try {
    $sourceManifests = [ordered]@{
        COMSOL = if($ComsolManifestPath){[IO.Path]::GetFullPath($ComsolManifestPath)}else{Join-Path $artifactRoot "runs\$ComsolRunId\run_manifest.json"}
        SIMION = if($SimionManifestPath){[IO.Path]::GetFullPath($SimionManifestPath)}else{Join-Path $artifactRoot "runs\$SimionRunId\run_manifest.json"}
        L1 = if($L1ManifestPath){[IO.Path]::GetFullPath($L1ManifestPath)}else{Join-Path $artifactRoot "runs\$L1RunId\run_manifest.json"}
    }
    foreach($manifest in $sourceManifests.Values){
      $storeSourceRoot=[IO.Path]::GetFullPath((Join-Path $package.path_context.artifact_root 'assets\native_stage'))
      if(-not ([IO.Path]::GetFullPath($manifest).StartsWith($storeSourceRoot+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase))){
        $sourceGuards.Add((Enter-RunTerminalConsumptionGuard -RunDirectory (Split-Path -Parent $manifest)))
      }
    }
    $comsolClosure = Copy-PortableRunManifestClosure `
        -SourceManifest $sourceManifests.COMSOL `
        -Destination (Join-Path $inputDir 'comsol_source') `
        -RequiredInputRoles @(
            'baseline',
            'mode',
            'resolved_design',
            'interface_contract',
            'comsol_solver_numerics',
            'source_ion11',
            'particle_cases',
            'scan_execution'
        ) `
        -RequiredOutputRoles ([ordered]@{
            response = 'mass-response__comsol.csv'
            metrics = 'mass-filter__comsol-functional-metrics.json'
            summary = 'summary.json'
        })
    $simionClosure = Copy-PortableRunManifestClosure `
        -SourceManifest $sourceManifests.SIMION `
        -Destination (Join-Path $inputDir 'simion_source') `
        -RequiredInputRoles @(
            'baseline',
            'resolved_design',
            'interface_contract',
            'mode',
            'numerical_contract',
            'source_ion11',
            'mass_scan_ion11',
            'mass_scan_metadata'
        ) `
        -RequiredOutputRoles ([ordered]@{
            response = 'mass-response__simion.csv'
            metrics = 'mass-filter__simion-functional-metrics.json'
            summary = 'summary.json'
        })
    $l1Closure = Copy-PortableRunManifestClosure `
        -SourceManifest $sourceManifests.L1 `
        -Destination (Join-Path $inputDir 'l1_source') `
        -RequiredInputRoles @(
            'baseline',
            'resolved_design',
            'mode',
            'source',
            'runner',
            'l0_reference'
        ) `
        -RequiredOutputRoles ([ordered]@{
            response = 'mass-response__finite-length.csv'
            metrics = 'mass-filter__functional-metrics.json'
            summary = 'summary.json'
        })
    $closures = [ordered]@{
        COMSOL = $comsolClosure
        SIMION = $simionClosure
        L1 = $l1Closure
    }
    foreach ($closure in $closures.Values) {
        & $python -I -B -c 'from msplatform.execution.manifest_verification import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)' `
            $closure.manifest --require-status success `
            --require-project rf_multipole_ion_optics
        if ($LASTEXITCODE -ne 0) {
            throw "Portable mass-response source closure failed: $($closure.manifest)"
        }
    }
    $sourceConfigs = [ordered]@{}
    foreach ($entry in $closures.GetEnumerator()) {
        $sourceConfigs[$entry.Key] = Get-Content `
            -LiteralPath $entry.Value.config -Raw -Encoding UTF8 |
            ConvertFrom-Json
    }
    if (
        $sourceConfigs.COMSOL.role -ne
        'rf_quadrupole_comsol_mass_filter_run_config' -or
        $sourceConfigs.SIMION.role -ne
        'rf_quadrupole_simion_mass_filter_run_config' -or
        $sourceConfigs.L1.role -ne
        'rf_quadrupole_mass_filter_l1_run_config' -or
        $sourceConfigs.COMSOL.mode -ne 'mass_filter_reference' -or
        $sourceConfigs.SIMION.mode -ne 'mass_filter_reference' -or
        $sourceConfigs.L1.mode -ne 'mass_filter_reference'
    ) {
        throw 'Mass-response source run identities differ.'
    }
    $l1Summary = Get-Content -LiteralPath `
        $l1Closure.output_roles.summary -Raw -Encoding UTF8 |
        ConvertFrom-Json
    if (
        $l1Summary.role -ne 'quadrupole_mass_filter_l1_run_summary' -or
        $l1Summary.status -ne 'success'
    ) {
        throw 'L1 source summary identity or status differs.'
    }
    foreach ($identity in @(
        [ordered]@{
            name = 'baseline'
            paths = @(
                $sourceConfigs.COMSOL.inputs.baseline,
                $sourceConfigs.SIMION.inputs.baseline,
                $sourceConfigs.L1.inputs.baseline
            )
        },
        [ordered]@{
            name = 'mode'
            paths = @(
                $sourceConfigs.COMSOL.inputs.mode,
                $sourceConfigs.SIMION.inputs.mode,
                $sourceConfigs.L1.inputs.mode
            )
        },
        [ordered]@{
            name = 'resolved design'
            paths = @(
                $sourceConfigs.COMSOL.inputs.resolved_design,
                $sourceConfigs.SIMION.inputs.resolved_design,
                $sourceConfigs.L1.inputs.resolved_design
            )
        },
        [ordered]@{
            name = 'solver source ION11'
            paths = @(
                $sourceConfigs.COMSOL.inputs.source_ion11,
                $sourceConfigs.SIMION.inputs.source_ion11
            )
        }
    )) {
        $hashes = @(
            $identity.paths |
                ForEach-Object { Get-RunFileSha256 -Path $_ } |
                Sort-Object -Unique
        )
        if ($hashes.Count -ne 1) {
            throw "Mass-response source $($identity.name) identities differ."
        }
    }
    $comsolSourceParticles = @(
        Get-Content -LiteralPath `
            $sourceConfigs.COMSOL.inputs.source_ion11 -Encoding UTF8 |
            Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    ).Count
    $simionSourceParticles = @(
        Get-Content -LiteralPath `
            $sourceConfigs.SIMION.inputs.source_ion11 -Encoding UTF8 |
            Where-Object { -not [string]::IsNullOrWhiteSpace($_) }
    ).Count
    if (
        $comsolSourceParticles -le 0 -or
        $simionSourceParticles -le 0 -or
        $comsolSourceParticles -ne $simionSourceParticles
    ) {
        throw 'COMSOL and SIMION portable source ION11 row counts differ.'
    }

    $frozenAnalysisSupport = Copy-VerifiedRunInput `
        -Source (Join-Path $packageRoot 'execution/resources/analysis_run_lifecycle.ps1') `
        -Destination (Join-Path $inputDir 'analysis_run_lifecycle.ps1')
    $frozenPythonSupport = Copy-VerifiedRunInput `
        -Source (Join-Path $packageRoot 'execution/resources/frozen_python_package.ps1') `
        -Destination (Join-Path $inputDir 'frozen_python_package.ps1')
    $runtimeRoot = Join-Path $inputDir 'runtime'
    $runtimeFiles = Get-FrozenPythonPackageRelativePaths -SourceRoot $sourceRoot -Python $python `
        -PythonModules @(
            'src/msplatform/workflows/rf_mass_filter/response_comparison.py'
        ) `
        -RelativePaths @(
            'src/msplatform/components/rf_multipole/family_contract.json'
        )
    $frozenPythonPackage = New-FrozenPythonPackage -Python $python `
        -SourceRoot $sourceRoot -CodeRoot $runtimeRoot `
        -RelativePaths $runtimeFiles
    $inputs = [ordered]@{
        analysis_run_support = $frozenAnalysisSupport
        frozen_python_package_support = $frozenPythonSupport
        comsol_manifest = $comsolClosure.manifest
        simion_manifest = $simionClosure.manifest
        l1_manifest = $l1Closure.manifest
    }
    foreach ($entry in $frozenPythonPackage.files) {
        $name = 'runtime_' +
            ([string]$entry.relative_path -replace '[^A-Za-z0-9]+','_').Trim('_')
        $inputs[$name] = [string]$entry.path
    }
    foreach ($entry in $closures.GetEnumerator()) {
        Add-RunInputClosure -Inputs $inputs `
            -Prefix "$($entry.Key.ToLower())_source" `
            -Files $entry.Value.files
    }
    $module = 'msplatform.workflows.rf_mass_filter.response_comparison'
    $requiredModules = @(
        $module,
        'msplatform.workflows.rf_mass_filter.reference',
        'msplatform.components.rf_multipole.family_contract',
        'msplatform.analysis.mass_response',
        'msplatform.particle_release.paired_mass_scan',
        'msplatform.io.file_identity',
        'msplatform.analysis.peak_metrics'
    )
    $distributions = @('matplotlib','numpy','scipy')
    Assert-FrozenPythonPackage -Package $frozenPythonPackage
    . (Get-FrozenPythonPackageFile -Package $frozenPythonPackage -RelativePath 'src/msplatform/execution/resources/frozen_python_package.ps1')
    $frozenPythonEnvironment = Invoke-IsolatedFrozenPythonModule `
        -Python $python -Package $frozenPythonPackage -Module $module `
        -Arguments @('--help') -DistributionNames $distributions `
        -RequiredModuleNames $requiredModules `
        -ForbiddenRoots @($repoRoot,$projectRoot) -ProbeOnly
    $runConfiguration = [ordered]@{
        schema_version = 2
        role = 'rf_quadrupole_mass_filter_response_comparison_run_config'
        run_id = $RunId
        project = 'rf_multipole_ion_optics'
        mode = 'mass_filter_reference'
        project_root = $projectRoot
        inputs = $inputs
        frozen_python = [ordered]@{
            package = $frozenPythonPackage
            environment = $frozenPythonEnvironment
        }
        parameters = [ordered]@{
            comsol_run_id = $ComsolRunId
            simion_run_id = $SimionRunId
            l1_run_id = $L1RunId
            comsol_source_particles = $comsolSourceParticles
            simion_source_particles = $simionSourceParticles
        }
    }
    Write-RunJson -Path $runConfigPath -Depth 12 -Value $runConfiguration

    $comparison = Join-Path $resultDir `
        'mass-response__l0-l1-simion-comsol.csv'
    $metrics = Join-Path $resultDir `
        'mass-response__comparison-metrics.json'
    $figure = Join-Path $resultDir `
        'mass-response__l0-l1-simion-comsol.png'
    Invoke-IsolatedFrozenPythonModule `
        -Python $python -Package $frozenPythonPackage -Module $module `
        -Arguments @(
            '--comsol-response',$comsolClosure.output_roles.response,
            '--simion-response',$simionClosure.output_roles.response,
            '--l1-response',$l1Closure.output_roles.response,
            '--comsol-metrics',$comsolClosure.output_roles.metrics,
            '--simion-metrics',$simionClosure.output_roles.metrics,
            '--l1-metrics',$l1Closure.output_roles.metrics,
            '--comsol-source-particles',$comsolSourceParticles,
            '--simion-source-particles',$simionSourceParticles,
            '--baseline',$sourceConfigs.COMSOL.inputs.baseline,
            '--mode',$sourceConfigs.COMSOL.inputs.mode,
            '--output',$comparison,
            '--metrics',$metrics,
            '--figure',$figure
        ) -DistributionNames $distributions `
        -RequiredModuleNames $requiredModules `
        -ForbiddenRoots @($repoRoot,$projectRoot) | Out-Null
    foreach ($path in @($comparison,$metrics,$figure)) {
        if (-not (Test-Path -LiteralPath $path -PathType Leaf)) {
            throw "Mass-response comparison output is missing: $path"
        }
    }
    $report = Get-Content -LiteralPath $metrics -Raw -Encoding UTF8 |
        ConvertFrom-Json
    if (
        $report.role -ne
        'rf_quadrupole_mass_filter_response_comparison' -or
        $report.status -ne 'success' -or
        $report.decision_status -notin @('PASS','FAIL','NOT_EVALUATED')
    ) {
        throw 'Mass-response comparison report identity or status differs.'
    }
    Write-RunJson -Path $summaryPath -Depth 8 -Value ([ordered]@{
        schema_version = 1
        role = 'rf_quadrupole_mass_filter_response_comparison_summary'
        status = 'success'
        decision_status = [string]$report.decision_status
        mode = 'mass_filter_reference'
        comparison = 'results/mass-response__l0-l1-simion-comsol.csv'
        metrics = 'results/mass-response__comparison-metrics.json'
        figure = 'results/mass-response__l0-l1-simion-comsol.png'
        claim_limit = [string]$report.claim_limit
    })
    $summaryDocument=Get-Content -LiteralPath $summaryPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
    Write-RfStoreWorkerCompletion -Request $storeRequest -Status success -Summary $summaryDocument `
      -OutputPaths @($comparison,$metrics,$figure,$summaryPath) -RequiredOutputPaths @($comparison,$metrics,$figure,$summaryPath) `
      -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped $true
    "STATUS=PASS RUN_ID=$RunId DECISION=$($report.decision_status)"
} catch {
    $failure=$_
    $failedSummary=@{schema_version=1;role='rf_quadrupole_mass_filter_response_comparison_summary';
      status='failed';decision_status='NOT_EVALUATED';failure_reason=$failure.Exception.Message}
    Write-RfStoreWorkerCompletion -Request $storeRequest -Status failed -Summary $failedSummary `
      -OutputPaths @((Get-ChildItem -LiteralPath $resultDir -File -ErrorAction SilentlyContinue|ForEach-Object FullName)) `
      -RequiredOutputPaths @() -WriterCompletion @{operations=@();resource_releases=@()} -WritersStopped $true -OriginalFailure $failure
    throw
} finally {
    foreach($guard in $sourceGuards){$guard.Dispose()}
}
