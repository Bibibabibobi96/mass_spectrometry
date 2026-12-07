# Concrete RF interface COMSOL invocation; application owns source and result decisions.
Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Invoke-InterfaceComsolTask {
    param([string]$Task,[string]$Report,[string]$Stage,[Collections.IDictionary]$State,[string]$TrackedScratch='')
    $nativePaths=@($Task,$Report,$package.run_config)
    if($TrackedScratch-and$Stage-eq'native'){
        # Preserve physical private work all the way through path admission.
        $nativePaths+=@(Join-Path $TrackedScratch 'particle_state_wire.csv';Join-Path $TrackedScratch 'trajectory_wire.csv';Join-Path $TrackedScratch 'release_mapping_wire.json')
    }
    $guiEnvironment=@('RFQUAD_COMSOL_MODEL_PATH','RFQUAD_SOLVER_RAW_METADATA_PATH','RFQUAD_GUI_RUN_ROOT','RFQUAD_GUI_OBSERVATION_ROOT')
    if($Stage-eq'gui'){
        foreach($name in $guiEnvironment){
            $value=[Environment]::GetEnvironmentVariable($name,'Process')
            if([string]::IsNullOrWhiteSpace($value)){throw "GUI native path is missing: $name"}
            $nativePaths+=$value
        }
        $raw=Get-Content -LiteralPath $env:RFQUAD_SOLVER_RAW_METADATA_PATH -Raw -Encoding UTF8|ConvertFrom-Json
        foreach($entry in $raw.release_files){
            if([string]$entry.relative_path-notmatch'^runtime[/\\]particle_[0-9]+[.]txt$'){throw 'GUI release relative role path is invalid.'}
            $nativePaths+=Join-Path $env:RFQUAD_GUI_RUN_ROOT ([string]$entry.relative_path)
        }
    }
    $nativeContext=Get-RunNativeExecutionContext -Package $package -Paths $nativePaths -Tool COMSOL
    foreach($name in $nativeContext.environment.Keys){[Environment]::SetEnvironmentVariable($name,[string]$nativeContext.environment[$name],'Process')}
    $Task=$nativeContext.projected_paths[0];$Report=$nativeContext.projected_paths[1]
    $env:RFQUAD_RUN_CONFIG=$nativeContext.projected_paths[2]
    if($Stage-eq'gui'){
        for($index=0;$index-lt$guiEnvironment.Count;$index++){
            [Environment]::SetEnvironmentVariable($guiEnvironment[$index],[string]$nativeContext.projected_paths[3+$index],'Process')
        }
    }
    $receipt=Join-Path $logDir ($Stage+'_completion.json')
    $usage=Join-Path $logDir ($Stage+'_usage.json')
    $call=@{stage=$Stage;receipt=$receipt;usage=$usage;wrapper_returned=$false}
    if($State.calls.Count-eq0){$State.prepare_seconds=$State.timer.Elapsed.TotalSeconds}
    $State.calls.Add($call);$callTimer=[Diagnostics.Stopwatch]::StartNew()
    try{
        . (Join-Path $packageRoot 'adapters/comsol/launcher/resolve_comsol_64.ps1')
        $comsolLauncherParameters=Get-ComsolLauncherParameters -HostContext $script:HostResourceExecutionContext -WorkingDirectory $script:HostResourceExecutionContext.workspace
        & (Join-Path $packageRoot 'adapters/comsol/launcher/run_comsol_r2025b.ps1') @comsolLauncherParameters -TaskScript $Task -ReportPath $Report `
          -StartupAttempts $StartupAttempts -Limits $Limits -ResourceBudgets $ResourceBudgets `
          -RunId $RunId -RunDir $package.artifact_run_dir -UsagePath $usage -CompletionPath $receipt -TrackedScratch $TrackedScratch
        $call.wrapper_returned=$true
        if($LASTEXITCODE-ne0){throw "COMSOL $Stage launcher failed."}
    }catch{$call.wrapper_error=$_.Exception.Message;throw}
    finally{$call.elapsed_seconds=$callTimer.Elapsed.TotalSeconds}
}
