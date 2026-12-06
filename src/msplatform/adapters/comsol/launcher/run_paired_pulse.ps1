function Invoke-PairedPulseComsol {
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$started=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks
& $Python -I -B -c 'import sys;from pathlib import Path;from msplatform.execution.paired_pulse_worker import authenticate_phase;s=authenticate_phase(Path(sys.argv[1]),int(sys.argv[2]),int(sys.argv[3]));assert s["phase"]==sys.argv[4] and not s["adopt"]' $PhaseSpec $PID $started 'comsol'
if($LASTEXITCODE-ne0){throw 'Native pulse leaf requires its exact active managed phase.'}
      $pulsePrivateWork=$env:MSPLATFORM_COMSOL_PULSE_NATIVE_WORK
      if(-not $pulsePrivateWork-or-not [IO.Path]::IsPathFullyQualified($pulsePrivateWork)-or-not(Test-Path -LiteralPath $pulsePrivateWork -PathType Container)){
        throw 'COMSOL pulse requires this managed native work directory.'
      }
      Set-PairedStage 'verify_native_model'
      $model=if($savedParticle){$completed.particle_model}else{$plan.model}
      $null=Invoke-PulsePython 'from msplatform.execution.retention import verify_record; verify_record("native pulse model",json.loads(sys.argv[1]));print("{}")' `
        @(($model|ConvertTo-Json -Depth 100 -Compress))
      Register-PulseInputs
      Close-PairedHostStage
      Set-PairedStage 'comsol_particles';$nativeExecuted=$true
      $comsolCompletion=Join-Path $package.artifact_run_dir 'logs/comsol_completion.json';$writersStopped=$false;$comsolFailure=$null
      try{
      . (Join-Path (Split-Path -Parent ((Join-Path $packageRoot 'adapters/comsol/launcher/run_comsol_r2025b.ps1'))) 'resolve_comsol_64.ps1')
      $comsolLauncherParameters=Get-ComsolLauncherParameters -HostContext $script:HostResourceExecutionContext -WorkingDirectory $script:HostResourceExecutionContext.workspace
      & (Join-Path $packageRoot 'adapters/comsol/launcher/run_comsol_r2025b.ps1') @comsolLauncherParameters -TaskScript $tasks.matlab `
        -ReportPath (Join-Path $package.artifact_run_dir 'logs/comsol_bootstrap.txt') -ResourceBudgets $budget.host_budgets.comsol -RunId $RunId `
        -Limits ([pscustomobject]$budget.limits) -RunDir $package.artifact_run_dir -UsagePath (Join-Path $package.artifact_run_dir 'logs/comsol.resource_usage.json') -CompletionPath $comsolCompletion
      }catch{$comsolFailure=$_}finally{
        try{
          if(-not(Test-Path -LiteralPath $comsolCompletion)){throw 'COMSOL completion receipt is missing.'}
          $observed=Get-Content -LiteralPath $comsolCompletion -Raw|ConvertFrom-Json -AsHashtable
          $releaseId=[string]$observed.host_release.token
          foreach($operation in $observed.operations){$operation.resource_release_id=$releaseId;$nativeOperations.Add($operation)}
          if($observed.operations.Count){Add-RunArtifactResourceRelease -ResourceReleases $resourceReleases -ReleaseId $releaseId -Receipt $observed}
          $writersStopped=(@($observed.operations|Where-Object{-not$_.observation.exit_confirmed}).Count-eq0)
          if($observed.host_release.error-or(-not$observed.host_release.inherited-and($null-eq$observed.host_release.result-or$observed.host_release.result.status-ne'released'-or$observed.host_release.result.token-ne$observed.host_release.token))){$writerUnknown=$true;$hostReleaseUnknown=$true}
        }catch{$writerUnknown=$true;if($comsolFailure){$comsolFailure.Exception.Data['completion_receipt_error']=$_}else{$comsolFailure=$_}}
      }
      $nativeExit=$LASTEXITCODE
      if(-not$writerUnknown-and$writersStopped){
        try{
          if(-not$comsolFailure-and$nativeExit-eq0){
            $null=Invoke-PulsePython 'from msplatform.adapters.comsol.paired_pulse import publish_comsol_observations;print(json.dumps(publish_comsol_observations(*map(Path,sys.argv[1:5]),sys.argv[5])))' @($planPath,$pulsePrivateWork,$tasks.output_dir,$comsolCompletion,$RunId)
          }
        }catch{if($comsolFailure){$comsolFailure.Exception.Data['comsol_closeout_error']=$_}else{$comsolFailure=$_}}
      }
      if($comsolFailure){throw $comsolFailure}
      if($nativeExit-ne0){throw 'COMSOL particle execution/export failed; raw saved particle model and native facts are retained.'}

}
