# SIMION-only command and process specification. Dot-source from the managed application stage.
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
function Get-IonProcessorPreparationCommands {
 param([string]$SolverDirectory,$RefineConvergence,[switch]$ReuseField)
 $commands=@(
  @{name='gem';stage='prepare';arguments=@('--nogui','--noprompt','gem2pa','processor.gem','processor.pa#')},
  @{name='refine';stage='pa_refine';arguments=@('--nogui','--noprompt','refine',"--convergence=$RefineConvergence",'processor.pa#')},
  @{name='workbench';stage='prepare';arguments=@('--nogui','--noprompt','lua',(Join-Path $SolverDirectory 'build_workbench.lua'))},
  @{name='potential_audit';stage='prepare';arguments=@('--nogui','--noprompt','lua',(Join-Path $SolverDirectory 'probe_native_field.lua'))}
 )
 if($ReuseField){$commands=@($commands|Where-Object{$_.name-notin@('gem','refine')})}
 return $commands
}

function New-SimionIonProcessorProcessSpecification {
 param($Batch,[string]$Run,$Package,[string]$SimionExe,$TrajectoryQuality,[int]$RetainBatchTrajectories)
 $folder=Join-Path $run ('simion_batch_{0:D4}'-f[int]$Batch.index)
 $paths=@($folder,(Join-Path $folder 'processor.iob'),(Join-Path $folder 'processor.lua'),(Join-Path $folder 'processor.fly2'))
 $batchExecution=Get-RunNativeExecutionContext -Package $package -Paths $paths
 return [pscustomobject]@{
  name=('ion_processor_batch_{0:D4}'-f[int]$Batch.index);scheduler_batch=$Batch
  file_path=$SimionExe;working_directory=$batchExecution.projected_paths[0];environment=$batchExecution.environment
  stdout=(Join-Path $package.log_dir ('flight_batch_{0:D4}.log'-f[int]$Batch.index))
  stderr=(Join-Path $package.log_dir ('flight_batch_{0:D4}.stderr.log'-f[int]$Batch.index))
  argument_list=[string[]]@('--nogui','--noprompt','fly','--trajectory-quality',"$TrajectoryQuality",'--particles','processor.fly2','--programs','1','--retain-trajectories',"$RetainBatchTrajectories",'processor.iob')
 }
}
