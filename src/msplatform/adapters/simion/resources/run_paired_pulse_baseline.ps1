function Invoke-PairedPulseBaseline {
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$started=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks
& $Python -I -B -c 'import sys;from pathlib import Path;from msplatform.execution.paired_pulse_worker import authenticate_phase;s=authenticate_phase(Path(sys.argv[1]),int(sys.argv[2]),int(sys.argv[3]));assert s["phase"]==sys.argv[4] and not s["adopt"]' $PhaseSpec $PID $started 'baseline'
if($LASTEXITCODE-ne0){throw 'Native pulse leaf requires its exact active managed phase.'}
        $seed=Join-Path $frozen.execution_root 'src/msplatform/adapters/simion/resources/1_instance_seed.iob'
        $runtimeInputs=@('--plan',$planPath,'--code-root',$frozen.execution_root,'--field-pa',$fieldPa,'--seed-iob',$seed)
        $continuationArguments=@{}
        if($PredecessorManifest){
          Set-PairedStage 'simion_unit_continuation'
          $continuation=Invoke-PulsePython 'print(json.dumps(materialize_simion_continuation(Path(sys.argv[1]),Path(sys.argv[2]),json.loads(Path(sys.argv[3]).read_text(encoding="utf-8-sig")),code_root=Path(sys.argv[4]),field_pa=Path(sys.argv[5]),seed_iob=Path(sys.argv[6]))))' `
            @($planPath,$package.artifact_run_dir,$stagesPath,$frozen.execution_root,$fieldPa,$seed)
          if($null-ne$continuation){
            $null=Copy-VerifiedRunInput -Source $continuation.fixed_dispatch_plan_path -Destination $dispatchPath
            $continuationArguments=@{FixedDispatchPlanPath=$dispatchPath;ContinuationPlanPath=$continuation.continuation_plan_path;ContinuationWorkbench=$continuation.workbench}
            $config=Get-Content -LiteralPath $package.run_config -Raw|ConvertFrom-Json -AsHashtable -Depth 100
            $config.inputs.simion_whole_unit_continuation=$continuation.continuation_record.path
            $reuseIndex=0
            foreach($unit in $continuation.workbench.batches){
              # Bind the actual reused ancestor outputs through this direct parent.
              if(($unit-is[Collections.IDictionary]-and$unit.Contains('continuation_source'))-or
                 $unit.PSObject.Properties.Name-contains'continuation_source'){
                foreach($record in $unit.continuation_source.terminal_outputs){$config.inputs["reused_baseline_$reuseIndex"]=$record.path;$reuseIndex++}
              }
            }
            Write-RunJson -Path $package.run_config -Value $config -Depth 100
            if($continuation.field.path-ne$fieldPa){
              $oldField=$continuation.field
              $oldGuard=Protect-ImmutablePaSource -Source $oldField.path -ExpectedBytes $oldField.bytes -ExpectedSha256 $oldField.sha256
              $paGuards+=@([string]$oldGuard.path)
            }
          }
        }
        Set-PairedStage 'simion_flight'
        $workbench=Invoke-FrontendFlightPhase -Package $package -RunDirectory $package.artifact_run_dir -ProjectRunsRoot (Split-Path -Parent $package.artifact_run_dir) `
          -RepoRoot $frozen.execution_root -Python $Python -RuntimeModule msplatform.applications.paired_accelerator_pulse `
          -SimionExe $SimionExe -Limits ([pscustomobject]$budget.limits) -Phase pulse -RuntimeInputArguments $runtimeInputs -WorkbenchReceiptPath $workbenchPath `
          -IobVerification ${function:Confirm-PulseIobVerification} -NativeOperations $nativeOperations -NativeResourceReleaseId ([string]$lease.token) `
          -OnProcessCompleted {param($record) Write-FrontendBatchCheckpoint -Record $record -Phase 'pulse' -RunDirectory $package.artifact_run_dir `
            -RunConfig $package.run_config -WorkbenchReceiptPath $workbenchPath -DispatchPlanPath $dispatchPath -Python $Python -RepoRoot $RepoRoot} @continuationArguments
        if(@($workbench.native_process_records).Count){$nativeExecuted=$true}
        Write-RunJson -Path $workbenchPath -Depth 100 -Value $workbench
        $lease=Update-HostResourceStage -Lease $lease -Stage postprocess -Budget (Get-HostResourceBudget -Role SIMION -Stage postprocess) -RetainedMemoryBytes 0
        Set-PairedStage 'collect_baseline'
        $null=Invoke-PulsePython 'print(json.dumps(collect_simion_batches(Path(sys.argv[1]),Path(sys.argv[2]),Path(sys.argv[3]),phase="baseline")))' `
          @($planPath,$workbenchPath,$package.artifact_run_dir)

}
