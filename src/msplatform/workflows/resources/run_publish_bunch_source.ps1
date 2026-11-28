[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$SourceDefinitionPath,
  [Parameter(Mandatory)][string]$GeometryContractPath,
  [Parameter(Mandatory)][string]$AcceleratorProviderReceiptPath,
  [string]$RunId='',
  [Parameter(Mandatory)][string]$WorkspaceRoot,
  [Parameter(Mandatory)][string]$ArtifactRoot,
  [Parameter(Mandatory)][string]$PythonExe,
  [Parameter(Mandatory)][string]$PackagePath
)

Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$projectId='multi_reflection_tof'
$workspaceRoot=(Resolve-Path -LiteralPath $WorkspaceRoot).Path
$repoRoot=$workspaceRoot
$artifactRoot=$ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($ArtifactRoot)
$python=[IO.Path]::GetFullPath($PythonExe)
if(-not(Test-Path -LiteralPath $python -PathType Leaf)){throw "Python 3.11 environment is missing: $python"}
$packageRootText=& $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if($LASTEXITCODE-ne0){throw 'Installed msplatform package is unavailable.'}
$packageRoot=(Resolve-Path -LiteralPath $packageRootText).Path
$sourceDefinition=(Resolve-Path -LiteralPath $SourceDefinitionPath).Path
$geometryContract=(Resolve-Path -LiteralPath $GeometryContractPath).Path
$acceleratorProviderReceipt=(Resolve-Path -LiteralPath $AcceleratorProviderReceiptPath).Path
if([string]::IsNullOrWhiteSpace($RunId)){
  $RunId=(Get-Date -Format 'yyyyMMdd_HHmmss')+'__analysis__python__mrtof-bunch-source-n100'
}

. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')
$package=Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8|ConvertFrom-Json
$runConfig=$package.run_config
$summary=$package.summary
$resultDir=$package.result_dir
$logDir=$package.log_dir
$terminalized=$false
$failureStage='preflight'
try{
  $failureStage='freeze_inputs'
  $frozenDefinition=Copy-VerifiedRunInput -Source $sourceDefinition `
    -Destination (Join-Path $package.input_dir 'bunch_source_definition.json')
  $frozenGeometry=Copy-VerifiedRunInput -Source $geometryContract `
    -Destination (Join-Path $package.input_dir 'geometry_contract.json')
  $frozenAcceleratorProviderReceipt=Copy-VerifiedRunInput -Source $acceleratorProviderReceipt `
    -Destination (Join-Path $package.input_dir 'accelerator_provider_receipt.json')
  $configuration=Get-Content -LiteralPath $runConfig -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  $configuration.inputs=[ordered]@{
    bunch_source_definition=$frozenDefinition
    geometry_contract=$frozenGeometry
    accelerator_provider_receipt=$frozenAcceleratorProviderReceipt
  }
  $configuration.parameters=[ordered]@{
    lifecycle_stage='candidate_functional_source_materialization'
    solver_execution='none'
    source_authority='complete_frozen_definition_checked_against_resolved_accelerator_release'
  }
  Write-RunJson -Path $runConfig -Value $configuration

  $failureStage='materialize_source'
  $stateTable=Join-Path $resultDir 'bunch_source_states.csv'
  $fly2=Join-Path $resultDir 'bunch_source.fly2'
  $receipt=Join-Path $resultDir 'bunch_source_receipt.json'
  $log=Join-Path $logDir 'publish_bunch_source.log'
  Push-Location -LiteralPath $workspaceRoot
  try{
    & $python -I -B -m msplatform.backends.simion.mr_bunch_source `
      materialize-source --definition $frozenDefinition --geometry-contract $frozenGeometry `
      --accelerator-provider-receipt $frozenAcceleratorProviderReceipt `
      --state-table $stateTable --fly2 $fly2 --receipt $receipt 2>&1|Tee-Object -FilePath $log
    if($LASTEXITCODE-ne 0){throw 'Bunch source materialization failed.'}
  }finally{
    Pop-Location
  }
  $receiptData=Get-Content -LiteralPath $receipt -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable
  Write-RunJson -Path $summary -Depth 14 -Value ([ordered]@{
    schema_version=1
    role='mrtof_deterministic_bunch_source_run_summary'
    status='success'
    qualification='candidate_functional_source_only__no_simion_flight'
    source_receipt=$receiptData
  })

  $terminalized=$true
  Write-Host "MRTOF_BUNCH_SOURCE_RUN=PASS RUN_ID=$RunId N=$($receiptData.particle_count)"
}catch{
  if(-not$terminalized){
    Write-RunJson -Path $summary -Depth 20 -Value ([ordered]@{schema_version=1
      role='mrtof_deterministic_bunch_source_run_summary';status='failed';failure_stage=$failureStage;reason=$_.Exception.Message})
    $terminalized=$true
  }
  throw
}finally{
  if(-not$terminalized-and(Test-Path -LiteralPath $runConfig)){
    Write-RunJson -Path $summary -Depth 20 -Value ([ordered]@{schema_version=1
      role='mrtof_deterministic_bunch_source_run_summary';status='interrupted';failure_stage=$failureStage
      reason='Bunch source publication stopped before terminal publication.'})
  }
}
