[CmdletBinding()]
param(
  [Parameter(Mandatory)][string]$PackagePath
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$projectId = 'multi_reflection_tof'
$package = Get-Content -LiteralPath $PackagePath -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
$studyArguments = $package['arguments']
$workspaceRoot = $package['workspace_root']
$repoRoot = $workspaceRoot
$artifactRoot = $package['artifact_root']
$python = $package['python_exe']
$RunId = $package['run_id']
$ContractPath = [string]$studyArguments['ContractPath']
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) { throw "Python 3.11 environment is missing: $python" }
$packageRootText = & $python -I -B -c 'from pathlib import Path;import msplatform;print(Path(msplatform.__file__).resolve().parent)'
if ($LASTEXITCODE -ne 0) { throw 'Installed msplatform package is unavailable.' }
$packageRoot = (Resolve-Path -LiteralPath $packageRootText).Path
$contractInput = if ($ContractPath) {
  (Resolve-Path -LiteralPath $ContractPath).Path
} else {
  Join-Path $packageRoot 'components\multi_reflection_tof\simion_candidate_two_zone.json'
}

. (Join-Path $packageRoot 'execution/resources/run_artifact_support.ps1')
$inputDir = $package['input_dir']
$resultDir = $package['result_dir']
$logDir = $package['log_dir']
$runConfig = $package['run_config']
$summary = $package['summary']
$failureStage = 'preflight'

function Invoke-MirrorPython {
  param(
    [Parameter(Mandatory)][string]$Stage,
    [Parameter(Mandatory)][string[]]$Arguments
  )
  Push-Location -LiteralPath $workspaceRoot
  try {
      & $python -I -B @Arguments 2>&1 | Tee-Object -FilePath (Join-Path $logDir "$Stage.log")
      if ($LASTEXITCODE -ne 0) { throw "MR-TOF analytic stage failed: $Stage" }
  } finally {
    Pop-Location
  }
}

function Assert-FrozenSourcesUnchanged {
  param([Parameter(Mandatory)][object[]]$Records)
  foreach ($record in $Records) {
    if (-not (Test-RunFilesIdentical -Left ([string]$record.source) -Right ([string]$record.frozen))) {
      throw "Analytic source changed after it was frozen: $($record.source)"
    }
  }
}

try {
  $sourceRelativePaths = @(
    'src\msplatform\execution\resources\host_execution_lease.ps1',
    'src\msplatform\execution\host_resource_scheduler.py',
    'src\msplatform\execution\resources\host_resource_policy.json',
    'src\msplatform\io\file_identity.py',
    'src\msplatform\components\orthogonal_accelerator\accelerator_time_focus.py',
    'src\msplatform\components\orthogonal_accelerator\two_zone_geometry.py',
    'src\msplatform\components\orthogonal_accelerator\two_zone_theory.py',
    'src\msplatform\components\multi_reflection_tof\mirror_geometry_parameters.py',
    'src\msplatform\components\multi_reflection_tof\mirror_l0.py',
    'src\msplatform\workflows\mr_design\__init__.py',
    'src\msplatform\workflows\mr_design\mirror_l0_hardware_candidate.py',
    'src\msplatform\workflows\mr_design\mirror_l0_l1_hardware_candidate.py',
    'src\msplatform\workflows\mr_design\mirror_l0_l1_run_summary.py',
    'src\msplatform\components\multi_reflection_tof\mirror_l1.py',
    'src\msplatform\workflows\resources\mirror_l0_l1_candidate_action.ps1',
    'src\msplatform\components\multi_reflection_tof\candidate_contract.py'
  )
  $sourcePaths = @($sourceRelativePaths | ForEach-Object { Join-Path $packageRoot ($_ -replace '^src\\msplatform\\', '') })
  foreach ($sourcePath in $sourcePaths) {
    if (-not (Test-Path -LiteralPath $sourcePath -PathType Leaf)) { throw "Analytic source is missing: $sourcePath" }
  }

  $failureStage = 'freeze_inputs'
  $frozenContract = Copy-VerifiedRunInput -Source $contractInput `
    -Destination (Join-Path $inputDir 'simion_candidate_two_zone.json')
  $sourceRecords = @()
  for ($index = 0; $index -lt $sourcePaths.Count; $index++) {
    $destination = Join-Path $inputDir (Join-Path 'source' $sourceRelativePaths[$index])
    $frozen = Copy-VerifiedRunInput -Source $sourcePaths[$index] -Destination $destination
    $sourceRecords += [pscustomobject]@{
      relative_path = $sourceRelativePaths[$index]
      source = $sourcePaths[$index]
      frozen = $frozen
      sha256 = Get-RunFileSha256 -Path $frozen
    }
  }
  Assert-FrozenSourcesUnchanged -Records $sourceRecords
  $sourceIdentityPath = Join-Path $inputDir 'analytic_source_identity.json'
  Write-RunJson -Path $sourceIdentityPath -Depth 6 -Value ([ordered]@{
    schema_version = 1
    role = 'mrtof_mirror_l0_l1_analytic_source_identity'
    files = @($sourceRecords | ForEach-Object {
      [ordered]@{ relative_path = $_.relative_path; sha256 = $_.sha256 }
    })
  })
  $runConfigDocument = Get-Content -LiteralPath $runConfig -Raw -Encoding UTF8 | ConvertFrom-Json -AsHashtable
  $runConfigDocument.inputs = [ordered]@{
    candidate_contract = $frozenContract
    analytic_source_identity = $sourceIdentityPath
  }
  for ($index = 0; $index -lt $sourceRecords.Count; $index++) {
    $runConfigDocument.inputs[('analytic_source_{0:D2}' -f ($index + 1))] = $sourceRecords[$index].frozen
  }
  $runConfigDocument.parameters = [ordered]@{
    lifecycle_stage = 'frozen_inputs_ready'
    mirror_search = '36 deterministic full-envelope restarts followed by L1 family screening and gamma-target intersection'
    solver_execution = 'none'
  }
  Write-RunJson -Path $runConfig -Value $runConfigDocument

  $l0Receipt = Join-Path $resultDir 'mirror_l0_family_receipt.json'
  $l1Receipt = Join-Path $resultDir 'mirror_l0_l1_candidate_receipt.json'
  $failureStage = 'mirror_l0_family_search'
  Invoke-MirrorPython -Stage 'mirror_l0_family_search' -Arguments @(
    '-m', 'msplatform.workflows.mr_design.mirror_l0_hardware_candidate',
    '--contract', $frozenContract, '--output', $l0Receipt
  )
  Assert-FrozenSourcesUnchanged -Records $sourceRecords

  $failureStage = 'mirror_l1_family_selection'
  Invoke-MirrorPython -Stage 'mirror_l1_family_selection' -Arguments @(
    '-m', 'msplatform.workflows.mr_design.mirror_l0_l1_hardware_candidate',
    '--l0-receipt', $l0Receipt, '--contract', $frozenContract, '--output', $l1Receipt
  )
  Assert-FrozenSourcesUnchanged -Records $sourceRecords

  $failureStage = 'validate_receipt_chain'
  Invoke-MirrorPython -Stage 'validate_receipt_chain' -Arguments @(
    '-m', 'msplatform.workflows.mr_design.mirror_l0_l1_run_summary',
    '--contract', $frozenContract, '--l0-receipt', $l0Receipt, '--l1-receipt', $l1Receipt,
    '--output', $summary
  )
  Assert-FrozenSourcesUnchanged -Records $sourceRecords

  Write-Host "MRTOF_MIRROR_L0_L1_CANDIDATE=PASS RUN_ID=$RunId SUMMARY=$summary"
} catch {
  Write-RunJson -Path $summary -Depth 12 -Value ([ordered]@{
    schema_version = 1
    role = 'mrtof_mirror_l0_l1_candidate_summary'
    status = 'failed'
    failure_stage = $failureStage
    reason = $_.Exception.Message
  })
  throw
}
