param(
    [string]$RequestPath,
    [Parameter(Mandatory=$true)][string]$PackagePath,
    [Parameter(Mandatory=$true)][string]$WorkspaceRoot,
    [Parameter(Mandatory=$true)][string]$ArtifactRoot,
    [Parameter(Mandatory=$true)][string]$PythonExe,
    [Parameter(Mandatory=$true)][string]$PrivateScalarWork,
    [switch]$Approved,
    [switch]$ManagedPrepared,
    [switch]$Child
)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$package=Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8|ConvertFrom-Json
$RunDirectory=[string]$package.artifact_run_dir
$repo=(Resolve-Path -LiteralPath $WorkspaceRoot).Path
$artifactWorkspaceRoot=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ArtifactRoot)
$python=[IO.Path]::GetFullPath($PythonExe)
$packageRootText=& $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if($LASTEXITCODE-ne0-or[string]::IsNullOrWhiteSpace([string]$packageRootText)){throw 'Installed msplatform package is unavailable.'}
$packageRoot=(Resolve-Path -LiteralPath ([string]$packageRootText).Trim()).Path
$executionResources=Join-Path $packageRoot 'execution/resources'
. (Join-Path $executionResources 'require_powershell7.ps1')
. (Join-Path $executionResources 'run_artifact_support.ps1')
$pathContext=Resolve-WorkspacePaths -SourceRoot $repo -ArtifactRoot $artifactWorkspaceRoot -Python $python
$artifactWorkspaceRoot=[string]$pathContext.artifact_root
$hostContext=@{workspace=$repo;python_executable=$python;host_state_path=[string]$pathContext.host_resource_state_path;policy_path=(Join-Path $executionResources 'host_resource_policy.json')}
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
if($RequestPath){$RequestPath=(Resolve-Path -LiteralPath $RequestPath).Path}
$PrivateScalarWork=(Resolve-Path -LiteralPath $PrivateScalarWork).Path
if(-not(Test-Path -LiteralPath $PrivateScalarWork -PathType Container)){throw 'Missing private scalar work.'}
$preparedConfig=Join-Path $RunDirectory 'run_config.json'
if($Child){
    $plan=Get-Content (Join-Path $PSScriptRoot 'plan.json') -Raw | ConvertFrom-Json
    $env:MRTOF_COMSOL_PRIVATE_SCALAR_WIRE=$PrivateScalarWork
    $env:MRTOF_COMSOL_RESOURCE_DIRECTORY=[string]$plan.matlab_resource_directory
    if(-not(Test-Path -LiteralPath (Join-Path $env:MRTOF_COMSOL_RESOURCE_DIRECTORY 'update_corridor_workpoint_voltages.m'))){throw 'Installed COMSOL MATLAB resource closure is missing.'}
    . (Join-Path $executionResources 'resource_process_support.ps1')
    $budget=Get-HostResourceBudget -Role COMSOL -Stage solver
    $launcherOptions=@{}
    if($plan.PSObject.Properties.Name -contains 'comsol_allocator'){
        $launcherOptions.Allocator=[string]$plan.comsol_allocator
    }
    # Observation warnings do not override the repository solver admission budget.
    $comsolLauncher=Join-Path $packageRoot 'adapters/comsol/launcher/run_comsol_r2025b.ps1'
    . (Join-Path (Split-Path -Parent $comsolLauncher) 'resolve_comsol_64.ps1')
    $comsolLauncherParameters=Get-ComsolLauncherParameters -HostContext $script:HostResourceExecutionContext -WorkingDirectory $script:HostResourceExecutionContext.workspace
    & $comsolLauncher @comsolLauncherParameters `
        -TaskScript (Join-Path $PSScriptRoot 'solve_mr_corridor_field.m') `
        -ReportPath (Join-Path $PSScriptRoot 'bootstrap_report.txt') `
        -RunDir $PrivateScalarWork -CompletionPath (Join-Path $PSScriptRoot 'corridor.launcher.json') `
        -StartupAttempts 1 -StartupReportTimeoutAction warn `
        -ResourceBudgets @{solver=$budget} -RunId ([string]$plan.run_id) @launcherOptions
    return # Public PS entry returns on success and throws on failure, not LASTEXITCODE.
}
if($env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN){throw 'Field provider must run outside a held SIMION/host lease; release the caller stage first.'}
if($ManagedPrepared){
    if($RequestPath-or-not$Approved){throw 'Managed corridor requires its already admitted request and plan.'}
    $checkpoint=Get-Content -LiteralPath (Join-Path $RunDirectory 'run_manifest.json') -Raw | ConvertFrom-Json
    $owner=Get-Content -LiteralPath $preparedConfig -Raw | ConvertFrom-Json
    if($checkpoint.role-cne'simulation_run_manifest'-or$checkpoint.status-cne'checkpoint'-or
       $checkpoint.run_id-cne(Split-Path -Leaf $RunDirectory)-or$checkpoint.run_id-cne$owner.run_id-or
       $checkpoint.project-cne'multi_reflection_tof'-or$checkpoint.mode-cne'same_mesh_ps_field_provider'-or
       $owner.project-cne$checkpoint.project-or$owner.mode-cne$checkpoint.mode){
        throw 'Managed corridor checkpoint differs from the prepared owner.'
    }
}elseif(-not(Test-Path -LiteralPath $preparedConfig)){
    if(-not $RequestPath){throw 'New preparation requires RequestPath.'}
    & $python -I -B -m msplatform.applications.mr_corridor_field --request $RequestPath --run-directory $RunDirectory --repository-root $repo --runner-path (Join-Path $packageRoot 'applications/resources/run_corridor_field_provider.ps1')
    if($LASTEXITCODE -ne 0){throw 'Corridor field preparation failed.'}
}elseif($RequestPath){throw 'Prepared input is frozen; omit RequestPath when approving that run.'}
if(-not $Approved){return}
$inputs=Join-Path $RunDirectory 'inputs'
if(((-not$ManagedPrepared) -and (Test-Path (Join-Path $RunDirectory 'run_manifest.json'))) -or
   (Test-Path (Join-Path $inputs 'provider.stdout.log')) -or (Test-Path (Join-Path $inputs 'corridor.launcher.json'))){
    throw 'Existing attempt/terminal identity; no automatic retry.'
}
$plan=Get-Content -LiteralPath (Join-Path $inputs 'plan.json') -Raw | ConvertFrom-Json
if($plan.run_id-cne(Split-Path -Leaf $RunDirectory)-or$plan.run_directory-cne$RunDirectory){
    throw 'Corridor plan is not bound to the prepared run.'
}
$null=New-Item -ItemType Directory -Path (Join-Path $PrivateScalarWork 'parent')
for($i=1;$i -le @($plan.refinement_windows).Count;$i++){
    $null=New-Item -ItemType Directory -Path (Join-Path $PrivateScalarWork ('window-{0:D3}' -f $i))
}
. (Join-Path $executionResources 'resource_process_support.ps1')
$process=$null
$sourceGuard=$null
$outcome='failed'
$failure=$null
$watch=[Diagnostics.Stopwatch]::StartNew()
$peak=[int64]0
$tracked=@()
$ticks=@{}
$rootTicks=@{}
$warnings=@{wall=$false;memory=$false;artifact=$false}
try{
    $sourceGuard=[IO.File]::Open([string]$plan.source_mph,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
    $arguments='-NoProfile -File "'+(Join-Path $inputs 'run_corridor_field_provider.ps1')+'" -Child -PackagePath "'+$PackagePath+'" -WorkspaceRoot "'+$repo+'" -ArtifactRoot "'+$artifactWorkspaceRoot+'" -PythonExe "'+$python+'" -PrivateScalarWork "'+$PrivateScalarWork+'"'
    $process=Start-Process -FilePath (Get-Process -Id $PID).Path -ArgumentList $arguments `
        -WorkingDirectory $inputs -WindowStyle Hidden -PassThru `
        -RedirectStandardOutput (Join-Path $inputs 'provider.stdout.log') `
        -RedirectStandardError (Join-Path $inputs 'provider.stderr.log')
    $rootTicks[[string]$process.Id]=$process.StartTime.ToUniversalTime().Ticks
    while(-not $process.HasExited){
        $sample=Get-ManagedSolverProcessSample -RootProcessIds @($process.Id) -TrackedProcessIds $tracked `
            -RootProcessStartedAtUtcTicks $rootTicks -TrackedProcessStartedAtUtcTicks $ticks
        $tracked=$sample.tracked_process_ids
        $ticks=$sample.tracked_process_started_at_utc_ticks
        $peak=[Math]::Max($peak,[int64]$sample.managed_memory_bytes)
        $bytes=[int64](Get-ChildItem -LiteralPath @($RunDirectory,$PrivateScalarWork) -File -Recurse | Measure-Object Length -Sum).Sum
        $exceeded=@{wall=($watch.Elapsed.TotalSeconds -gt $plan.solve_seconds);memory=($peak -gt $plan.solve_memory_bytes);artifact=($bytes -gt $plan.artifact_budget_bytes)}
        foreach($name in $exceeded.Keys){
            if($exceeded[$name] -and -not $warnings[$name]){Write-Warning "Field provider $name threshold exceeded; same process continues.";$warnings[$name]=$true}
        }
        $null=$process.WaitForExit(500)
    }
    $process.WaitForExit()
    if($process.ExitCode -ne 0){throw "COMSOL corridor field provider exited $($process.ExitCode)"}
    $outcome='success'
}catch [Management.Automation.PipelineStoppedException]{
    $outcome='interrupted';$failure=$_.Exception.Message;throw
}catch{
    $failure=$_.Exception.Message;throw
}finally{
    if($process -and -not $process.HasExited){
        Write-Warning 'Field provider has not reported a native failure after parent exit; awaiting natural completion before finalization.'
        $process.WaitForExit()
    }
    $watch.Stop()
    @{outcome=$outcome;failure_message=$failure;wall_seconds=$watch.Elapsed.TotalSeconds;peak_managed_memory_bytes=$peak;resource_threshold_action='warn';resource_warnings=$warnings} |
        ConvertTo-Json | Set-Content -LiteralPath (Join-Path $inputs 'provider_usage.json') -Encoding utf8
    if($sourceGuard){$sourceGuard.Dispose();$sourceGuard=$null}
}
