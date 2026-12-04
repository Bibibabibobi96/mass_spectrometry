function Invoke-PairedPulseReplay {
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$started=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks
& $Python -I -B -c 'import sys;from pathlib import Path;from msplatform.execution.paired_pulse_worker import authenticate_phase;s=authenticate_phase(Path(sys.argv[1]),int(sys.argv[2]),int(sys.argv[3]));assert s["phase"]==sys.argv[4] and not s["adopt"]' $PhaseSpec $PID $started 'replay'
if($LASTEXITCODE-ne0){throw 'Native pulse leaf requires its exact active managed phase.'}
        Set-PairedStage 'default_replay'
        $replayContinuation=$null;$replayUnits=@{}
        if($PredecessorManifest){
          $replayContinuation=Invoke-PulsePython 'print(json.dumps(plan_simion_replay_continuation(json.loads(Path(sys.argv[1]).read_text(encoding="utf-8-sig")),Path(sys.argv[2]))))' @($stagesPath,$package.artifact_run_dir)
          if($null-ne$replayContinuation){
            $config=Get-Content -LiteralPath $package.run_config -Raw|ConvertFrom-Json -AsHashtable -Depth 100
            $config.inputs.pulse_replay_continuation=$replayContinuation.plan_record.path
            $index=0
            foreach($unit in $replayContinuation.plan.units){
              $replayUnits[[string]$unit.key]=$unit
              if($unit.action-eq'reuse'){foreach($record in $unit.terminal_outputs){$config.inputs["reused_replay_$index"]=$record.path;$index++}}
            }
            Write-RunJson -Path $package.run_config -Value $config -Depth 100
          }
        }
        $specifications=@(foreach($case in $workbench.batches){
          $unit=$replayUnits[[string]$case.case_id]
          if($null-ne$unit-and$unit.action-eq'reuse'){
            $case|Add-Member -NotePropertyName default_replay_stdout -NotePropertyValue ([string]$unit.terminal_outputs[0].path) -Force
            $case|Add-Member -NotePropertyName replay_continuation_source -NotePropertyValue $unit -Force
            continue
          }
          $case|Add-Member -NotePropertyName default_replay_stdout -NotePropertyValue (Join-Path $package.artifact_run_dir ('logs/'+$case.case_id+'.replay.stdout.log')) -Force
          $case|Add-Member -NotePropertyName default_replay_stderr -NotePropertyValue (Join-Path $package.artifact_run_dir ('logs/'+$case.case_id+'.replay.stderr.log')) -Force
          $replayCase=$case|ConvertTo-Json -Depth 100|ConvertFrom-Json -AsHashtable -Depth 100
          $replayCase.stdout=$case.default_replay_stdout;$replayCase.stderr=$case.default_replay_stderr
          New-FrontendFlightSpecification -Package $package -Case ([pscustomobject]$replayCase) -SimionExe $SimionExe
        })
        Write-RunJson -Path $workbenchPath -Value $workbench -Depth 100
        if($specifications.Count){$lease=Update-HostResourceStage -Lease $lease -Stage flight -Budget $budget.host_budgets.simion_flight -RetainedMemoryBytes 0}
        $replay=if($specifications.Count){Invoke-ResourceBudgetedProcesses -DispatchPlanPath $dispatchPath `
          -RunDir $package.artifact_run_dir -UsagePath (Join-Path $package.result_dir 'pulse_replay.resource_usage.json') -ProcessSpecifications $specifications `
          -OnProcessCompleted {param($record) Add-FrontendNativeOperation -NativeOperations $nativeOperations -NativeResourceReleaseId ([string]$lease.token) -OperationId 'pulse.default_replay' -ProcessRecord $record;Write-FrontendBatchCheckpoint -Record $record -Phase 'pulse_replay' -RunDirectory $package.artifact_run_dir `
            -RunConfig $package.run_config -WorkbenchReceiptPath $workbenchPath -DispatchPlanPath $dispatchPath -Python $Python -RepoRoot $RepoRoot}}else{@{resource_budget_exceeded=$false;processes=@()}}
        if($replay.resource_budget_exceeded){
          try{throw 'Pulse saved-default replay exceeded the resource budget; writer completion is unconfirmed.'}catch{
            $_.Exception.Data['simion_wave_writer_completion_confirmed']=$false;throw
          }
        }
        if($replay.resource_budget_exceeded-or@($replay.processes|Where-Object exit_code -ne 0).Count){throw 'Pulse saved-default replay failed.'}
        if($specifications.Count){$nativeExecuted=$true}
        if($specifications.Count){Complete-ResourceUsage -RunDir $package.artifact_run_dir -UsagePath (Join-Path $package.result_dir 'pulse_replay.resource_usage.json')|Out-Null}
        if($specifications.Count){$lease=Update-HostResourceStage -Lease $lease -Stage postprocess -Budget (Get-HostResourceBudget -Role SIMION -Stage postprocess) -RetainedMemoryBytes 0}
        Set-PairedStage 'collect_replay'
        $null=Invoke-PulsePython 'print(json.dumps(collect_simion_batches(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]),phase="default_replay")))' `
          @($planPath,$workbenchPath,$package.artifact_run_dir)

}
