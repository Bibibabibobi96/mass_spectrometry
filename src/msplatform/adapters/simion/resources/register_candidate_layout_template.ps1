<#!
.SYNOPSIS
Registers a user-created SIMION four-slot layout for oa-TOF Candidate runs.

.DESCRIPTION
This entrypoint never creates, copies, refines, or flies a SIMION binary.  It
records the explicitly supplied IOB+CON as immutable external inputs of a
template-build run, then uses the existing no-GUI IOB structure verifier to
prove the GUI-editable slot order.  Candidate preparation may consume only a
successful registration run and freezes its input bundle into the Candidate
run separately.
#>
param(
  [Parameter(Mandatory = $true)] [string]$SourceIobPath,
  [Parameter(Mandatory = $true)] [string]$SourceConPath,
  [Parameter(Mandatory = $true)] [string]$RunId,
  [Parameter(Mandatory = $true)] [string]$WorkspaceRoot,
  [string]$PythonExe = '',
  [string]$SimionExe = 'C:\Program Files\SIMION-2020\simion.exe',
  [string]$ArtifactProjectRoot = ''
)

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

$workspaceRoot = (Resolve-Path -LiteralPath $WorkspaceRoot).Path
$python = if ($PythonExe) {
  [IO.Path]::GetFullPath($PythonExe)
} elseif ($env:SIMULATION_PYTHON_EXE) {
  [IO.Path]::GetFullPath($env:SIMULATION_PYTHON_EXE)
} else {
  throw 'Explicit PythonExe or SIMULATION_PYTHON_EXE is required'
}
$packageRootText = & $python -I -B -c 'from importlib.resources import files;print(files("msplatform"))'
if ($LASTEXITCODE -ne 0) { throw 'Installed msplatform package is unavailable.' }
$packageRoot = (Resolve-Path -LiteralPath $packageRootText).Path
$projectRoot = Join-Path $packageRoot 'components/single_reflection_oa_tof'
. (Join-Path $packageRoot 'execution/resources/workspace_paths.ps1')
if ([string]::IsNullOrWhiteSpace($ArtifactProjectRoot)) {
  $ArtifactProjectRoot = Resolve-RunArtifactRoot -ArtifactRoot (Join-Path $workspaceRoot 'artifacts') -OwnerKind component -OwnerId single_reflection_oa_tof_mass_analyzer -Python $python
}
$artifactRoot = [IO.Path]::GetFullPath($ArtifactProjectRoot)
$runsRoot = Join-Path $artifactRoot 'runs'

function Test-ProhibitedTemplatePath([string]$Path) {
  $segments = ([IO.Path]::GetFullPath($Path).ToLowerInvariant() -split '[\\/]')
  return @('formal', 'archive', 'history') | Where-Object { $segments -contains $_ }
}

function Assert-UserCreatedSource([string]$Path, [string]$Label) {
  if (-not (Test-Path -LiteralPath $Path -PathType Leaf)) {
    throw "$Label is missing: $Path"
  }
  $resolved = (Resolve-Path -LiteralPath $Path).Path
  if (Test-ProhibitedTemplatePath $resolved) {
    throw "$Label must be a user-created layout, not a recorded release, archive, or history source: $resolved"
  }
  return $resolved
}

# Validate before creating the target run directory.
& $python -I -B -m msplatform.execution.artifact_naming run $RunId
if ($LASTEXITCODE -ne 0) { throw "Invalid template-build RunId: $RunId" }

$sourceIob = Assert-UserCreatedSource $SourceIobPath 'SourceIobPath'
$sourceCon = Assert-UserCreatedSource $SourceConPath 'SourceConPath'
if ([IO.Path]::GetExtension($sourceIob).ToLowerInvariant() -ne '.iob') { throw 'SourceIobPath must use the .iob extension.' }
if ([IO.Path]::GetExtension($sourceCon).ToLowerInvariant() -ne '.con') { throw 'SourceConPath must use the .con extension.' }
if ([IO.Path]::GetFileNameWithoutExtension($sourceIob) -cne [IO.Path]::GetFileNameWithoutExtension($sourceCon)) {
  throw 'SourceIobPath and SourceConPath must have the same basename.'
}

$runRoot = Join-Path $runsRoot $RunId
if (Test-Path -LiteralPath $runRoot) { throw "Template-build run already exists: $runRoot" }
foreach ($source in @($sourceIob, $sourceCon)) {
  if ($source.StartsWith(([IO.Path]::GetFullPath($runRoot)), [StringComparison]::OrdinalIgnoreCase)) {
    throw 'Template source must not be located in its target template-build run.'
  }
}

$runConfig = [ordered]@{
  schema_version = 1
  role = 'oa_tof_simion_candidate_layout_template_build'
  run_id = $RunId
  project = 'single_reflection_oa_tof_mass_analyzer'
  mode = 'candidate_layout_template_build'
  project_root = $projectRoot
  inputs = [ordered]@{ source_iob = $sourceIob; source_con = $sourceCon }
  input_sha256 = [ordered]@{
    source_iob = (Get-FileHash -LiteralPath $sourceIob -Algorithm SHA256).Hash
    source_con = (Get-FileHash -LiteralPath $sourceCon -Algorithm SHA256).Hash
  }
  template_role = 'oa_tof_candidate_simion_layout_template'
  source_is_user_created_layout = $true
}

New-Item -ItemType Directory -Path $runRoot -ErrorAction Stop | Out-Null
$runConfigPath = Join-Path $runRoot 'run_config.json'
$summaryPath = Join-Path $runRoot 'summary.json'
$runtimeReport = Join-Path $runRoot 'simion_layout_runtime_report.txt'
try {
  $runConfig | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $runConfigPath -Encoding UTF8
  $verifier = Join-Path $packageRoot 'adapters/simion/resources/verify_iob_runtime_contract.ps1'
  & $verifier -IobPath $sourceIob -ExpectedInstances 4 -TemplateStructureOnly -SimionExe $SimionExe |
    Set-Content -LiteralPath $runtimeReport -Encoding UTF8
  if ($LASTEXITCODE -ne 0) { throw "SIMION template structure verification failed with exit code $LASTEXITCODE" }
  if (-not (Select-String -LiteralPath $runtimeReport -Pattern '^STATUS=PASS$' -Quiet)) {
    throw 'SIMION template structure verification did not produce STATUS=PASS.'
  }
  if (-not (Select-String -LiteralPath $runtimeReport -Pattern '^INSTANCE_COUNT=4$' -Quiet)) {
    throw 'SIMION template structure verification did not prove four editable instances.'
  }
  if (-not (Select-String -LiteralPath $runtimeReport -Pattern '^TEMPLATE_STRUCTURE_ONLY=true$' -Quiet)) {
    throw 'SIMION template verification did not run in structure-only mode.'
  }
  [ordered]@{
    schema_version = 1
    role = 'oa_tof_simion_candidate_layout_template_build_summary'
    status = 'success'
    template_role = 'oa_tof_candidate_simion_layout_template'
    source_iob_sha256 = $runConfig.input_sha256.source_iob
    source_con_sha256 = $runConfig.input_sha256.source_con
    runtime_structure_verified = $true
    particle_fly_executed = $false
    recorded_release_modified = $false
  } | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $summaryPath -Encoding UTF8
  $manifestWriter = 'from msplatform.execution.manifest_publication import main; from msplatform.backends.simion.native_completion import retention_api; main(retention_api=retention_api)'
  $manifestVerifier = 'from msplatform.execution.manifest_verification import main; from msplatform.backends.simion.native_completion import retention_api; main(retention_api=retention_api)'
  & $python -I -B -c $manifestWriter --run-config $runConfigPath --manifest (Join-Path $runRoot 'run_manifest.json') --status success `
    --software 'SIMION 2020 no-GUI layout structure verifier' --output $summaryPath --output $runtimeReport
  if ($LASTEXITCODE -ne 0) { throw 'Template-build manifest generation failed.' }
  & $python -I -B -c $manifestVerifier (Join-Path $runRoot 'run_manifest.json') --require-status success --require-local-run-config `
    --require-run-id $RunId --require-project single_reflection_oa_tof_mass_analyzer --require-mode candidate_layout_template_build
  if ($LASTEXITCODE -ne 0) { throw 'Template-build manifest verification failed.' }
  "CANDIDATE_LAYOUT_TEMPLATE_REGISTER=PASS RUN_ROOT=$runRoot"
}
catch {
  $message = $_.Exception.Message
  if (-not (Test-Path -LiteralPath $runConfigPath -PathType Leaf)) {
    $runConfig | ConvertTo-Json -Depth 8 | Set-Content -LiteralPath $runConfigPath -Encoding UTF8
  }
  [ordered]@{
    schema_version = 1; role = 'oa_tof_simion_candidate_layout_template_build_summary'; status = 'failed'
    template_role = 'oa_tof_candidate_simion_layout_template'; failure_stage = 'layout_structure_verification'
    error = $message; particle_fly_executed = $false; recorded_release_modified = $false
  } | ConvertTo-Json -Depth 6 | Set-Content -LiteralPath $summaryPath -Encoding UTF8
  try {
    & $python -I -B -c 'from msplatform.execution.manifest_publication import main; from msplatform.backends.simion.native_completion import retention_api; main(retention_api=retention_api)' --run-config $runConfigPath `
      --manifest (Join-Path $runRoot 'run_manifest.json') --status failed --output $summaryPath
  } catch { }
  throw
}
