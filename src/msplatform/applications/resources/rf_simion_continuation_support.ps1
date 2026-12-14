Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Initialize-RfStoreSimionPreparedContinuation {
    param([Parameter(Mandatory)][string]$ManifestPath,[Parameter(Mandatory)][string]$RunDir,
          [Parameter(Mandatory)][string]$PythonExe,[Parameter(Mandatory)][string]$RepositoryRoot,
          [Parameter(Mandatory)]$RunConfig,[Parameter(Mandatory)][string]$RunConfigPath,
          [Parameter(Mandatory)][string]$CaseName,[Parameter(Mandatory)][string[]]$InputNames,
          [Parameter(Mandatory)][string]$BatchPlanPath,[Parameter(Mandatory)][string]$DispatchPlanPath,
          [Parameter(Mandatory)][string]$TrajectoryRetentionClass,[switch]$PrivateWorkerConfiguration)
    $manifest = (Resolve-Path -LiteralPath $ManifestPath).Path
    if ([IO.Path]::GetFileName($manifest) -cne 'run_manifest.json') {
        throw 'RF continuation requires an explicit run manifest.'
    }
    $parent = Split-Path -Parent $manifest
    if ($parent -ieq [IO.Path]::GetFullPath($RunDir)) {
        throw 'RF continuation requires a distinct run.'
    }
    $context = [pscustomobject]@{guards=[Collections.Generic.List[IDisposable]]::new();units=@{};
        all_reused=$false;chain=@();predecessor=$parent;reused_pa_inventory=$null}
    Push-Location $RepositoryRoot
    try {
        $chain = & $PythonExe -m msplatform.applications.rf_continuation ancestry `
            --predecessor $parent --project $RunConfig.project --mode $RunConfig.mode
        if ($LASTEXITCODE -ne 0) { throw 'RF continuation ancestry is invalid.' }
        $context.chain = @(($chain -join "`n") | ConvertFrom-Json)
        Protect-RfSimionContinuationEvidence -Chain $context.chain -Guards $context.guards
        $arguments = @('-m','msplatform.applications.rf_continuation','prepare',
            '--predecessor',$parent,'--project',$RunConfig.project,'--mode',$RunConfig.mode,'--run-dir',$RunDir,
            '--case',$CaseName,'--retention',$TrajectoryRetentionClass,'--output-layout','prepared')
        if ($PrivateWorkerConfiguration) { $arguments += '--private-worker-configuration' }
        foreach ($name in $InputNames) { $arguments += @('--input',$name) }
        $planned = & $PythonExe @arguments
        if ($LASTEXITCODE -ne 0) { throw 'RF prepared continuation identity is invalid.' }
        $plan = ($planned -join "`n") | ConvertFrom-Json -AsHashtable
        Write-RunJson -Path $BatchPlanPath -Value $plan.batch_plan -Depth 20
        foreach ($unit in $plan.replay.units) {
            if ($unit.action -eq 'reuse') { $context.units[[string]$unit.key] = $unit }
        }
        $context.all_reused = [int]$plan.replay.replay_unit_count -eq 0
        $context.reused_pa_inventory = $plan['prepared_reused_pa_inventory']
        if ($context.units.Count -and -not $context.reused_pa_inventory) {
            throw 'RF reused terminal batches lack an authenticated original PA field.'
        }
        if (-not $context.all_reused) {
            $fixed = @('-m','msplatform.execution.simion_dispatch','--prepare-fixed-recovery-plan',$DispatchPlanPath,
                '--fixed-batch-plan',$BatchPlanPath,'--profiles',[string]$RunConfig.inputs.simion_resource_profiles,
                '--output',$DispatchPlanPath)
            foreach ($unit in $plan.replay.units | Where-Object { $_.action -eq 'replay' }) {
                if ($unit.key -notmatch '\.batch_(\d+)$') { throw 'RF continuation batch key is invalid.' }
                $fixed += @('--replay-batch-index',[string][int]$Matches[1])
            }
            & $PythonExe @fixed | Out-Null
            if ($LASTEXITCODE -ne 0) { throw 'RF fixed continuation resource planning failed.' }
        }
        $RunConfig.inputs.continuation_predecessor_manifest = $manifest
        $RunConfig.inputs.continuation_plan = Join-Path $RunDir 'inputs/simion_whole_unit_replay_plan.json'
        $RunConfig.execution_batch_count = [int]$plan.batch_plan.batch_count
        Write-RunJson -Path $RunConfigPath -Value $RunConfig -Depth 20
        return $context
    } catch {
        foreach ($guard in $context.guards) { $guard.Dispose() }
        throw
    } finally {
        Pop-Location
    }
}
