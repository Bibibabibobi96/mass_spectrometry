[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$PackagePath
)

Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$projectId='multi_reflection_tof'
$package=Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
$studyArguments=$package['arguments']
$RunManifestPaths=@($studyArguments['RunManifestPaths'])
$workspaceRoot=$package['workspace_root']
$repoRoot=$workspaceRoot
$artifactRoot=$package['artifact_root']
$python=$package['python_exe']
$RunId=$package['run_id']
if(-not(Test-Path -LiteralPath $python -PathType Leaf)){throw "Python 3.11 environment is missing: $python"}
$packageRootText=& $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if($LASTEXITCODE-ne0){throw 'Installed msplatform package is unavailable.'}
$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$manifests=@($RunManifestPaths|ForEach-Object{(Resolve-Path -LiteralPath $_).Path})
$sourceRuns=@($manifests|ForEach-Object{Split-Path -Parent $_})
if(($sourceRuns|Select-Object -Unique).Count-ne 3){throw 'Three distinct source runs are required.'}

. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')

$runConfig=$package['run_config'];$summary=$package['summary'];$resultDir=$package['result_dir'];$logDir=$package['log_dir']
$failureStage='preflight'
try{
  $failureStage='verify_sources'
  foreach($manifest in $manifests){
    & $python -I -B -c 'from msplatform.execution.manifest_verification import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)' $manifest `
      --require-status success --require-project $projectId --require-mode finite_3d_two_prism_voltage_trial
    if($LASTEXITCODE-ne 0){throw "Source flight manifest failed verification: $manifest"}
  }
  $failureStage='freeze_inputs'
  $frozen=@()
  for($index=0;$index-lt 3;$index++){
    $frozen+=Copy-VerifiedRunInput -Source $manifests[$index] `
      -Destination (Join-Path $package['input_dir'] ('source_run_manifest_{0}.json'-f($index+1)))
  }
  $configuration=Get-Content -LiteralPath $runConfig -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $configuration.inputs=[ordered]@{source_run_manifests=$frozen}
  $configuration.parameters=[ordered]@{
    lifecycle_stage='three_level_single_center_timestep_comparison'
    source_run_directories=$sourceRuns
    acceptance_threshold=$null
    solver_execution='none'
  }
  Write-RunJson -Path $runConfig -Depth 12 -Value $configuration

  $failureStage='analyze'
  $result=Join-Path $resultDir 'single_center_timestep_convergence.json'
  $log=Join-Path $logDir 'single_center_timestep_convergence.log'
  $arguments=@('-m','msplatform.workflows.mr_design.single_center_timestep_convergence')
  foreach($run in $sourceRuns){$arguments+=@('--run',$run)}
  $arguments+=@('--output',$result)
  Push-Location -LiteralPath $workspaceRoot
  try{
    & $python -I -B @arguments 2>&1|Tee-Object -FilePath $log
    if($LASTEXITCODE-ne 0){throw 'Single-centre time-step convergence analysis failed.'}
  }finally{Pop-Location}
  $data=Get-Content -LiteralPath $result -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  Write-RunJson -Path $summary -Depth 16 -Value ([ordered]@{
    schema_version=1
    role='mrtof_single_center_timestep_convergence_run_summary'
    status='success'
    qualification=[string]$data.qualification
    maximum_step_us=@($data.levels|ForEach-Object{[double]$_.maximum_step_us})
    detector_tof_us=@($data.levels|ForEach-Object{[double]$_.events.detector.t_us})
    adjacent_detector_absolute_differences=@($data.adjacent_differences|ForEach-Object{$_.events.detector.absolute_difference})
    acceptance_threshold=$null
  })
  Write-Host "MRTOF_SINGLE_CENTER_TIMESTEP_RUN=PASS RUN_ID=$RunId"
}catch{
  Write-RunJson -Path $summary -Depth 12 -Value ([ordered]@{
    schema_version=1
    role='mrtof_single_center_timestep_convergence_run_summary'
    status='failed'
    failure_stage=$failureStage
    reason=$_.Exception.Message
  })
  throw
}
