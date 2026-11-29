[CmdletBinding()]
param([string]$PythonExe='')

Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

function Assert-Equal {
  param(
    [Parameter(Mandatory)][object]$Actual,
    [Parameter(Mandatory)][object]$Expected,
    [Parameter(Mandatory)][string]$Message
  )
  if ($Actual -ne $Expected) {
    throw "$Message Expected='$Expected' Actual='$Actual'"
  }
}

function Test-RunJsonAtomic {
  param([string]$Root)
  $directory=Join-Path $Root 'atomic-json'
  New-Item -ItemType Directory -Path $directory -Force|Out-Null
  $ordinary=Join-Path $directory 'ordinary.json'
  $atomic=Join-Path $directory 'atomic.json'
  foreach($value in @(@{value=@()},@{value=@('独立')},@{value=@{nested=@{leaf=@('one','two')}}})){
    Write-RunJson -Path $ordinary -Value $value -Depth 12
    Write-RunJson -Path $atomic -Value $value -Depth 12 -Atomic
    Assert-Equal ([Convert]::ToBase64String([IO.File]::ReadAllBytes($atomic))) `
      ([Convert]::ToBase64String([IO.File]::ReadAllBytes($ordinary))) 'Atomic JSON changed UTF8/depth/array serialization.'
  }
  foreach($value in @([object[]]@(),[object[]]@('one'))){
    Write-RunJson -Path $ordinary -Value $value -Depth 12
    Write-RunJson -Path $atomic -Value $value -Depth 12 -Atomic
    Assert-Equal ([IO.File]::ReadAllText($atomic)) ([IO.File]::ReadAllText($ordinary)) 'Atomic root array changed.'
  }
  $blocked=Join-Path $directory 'directory-target'
  New-Item -ItemType Directory -Path $blocked|Out-Null
  $failed=$false
  try{Write-RunJson -Path $blocked -Value @{value='cannot replace directory'} -Atomic}catch{$failed=$true}
  Assert-Equal $failed $true 'Atomic JSON must preserve replacement failure.'
  Assert-Equal (Test-Path -LiteralPath $blocked -PathType Container) $true 'Atomic failure changed the prior target.'
  Assert-Equal (@(Get-ChildItem -LiteralPath $directory -Filter '.run-json-*.tmp' -Force).Count) 0 'Atomic JSON leaked its temporary.'
}

$repoRoot = (Resolve-Path (Join-Path $PSScriptRoot '..\..')).Path
$python = if($PythonExe){$PythonExe}else{Join-Path $repoRoot '.venv\Scripts\python.exe'}
$projectRoot = Join-Path $repoRoot 'projects\single_reflection_oa_tof_mass_analyzer'
$testRoot = Join-Path ([IO.Path]::GetTempPath()) ("run_artifact_support_" + [guid]::NewGuid().ToString('N'))
$executionRoot = Join-Path $testRoot 'execution_aliases'
$originalPythonPath=[Environment]::GetEnvironmentVariable('PYTHONPATH')
$originalNoUserSite=[Environment]::GetEnvironmentVariable('PYTHONNOUSERSITE')

$hostEnvironment=@{}
foreach($name in @('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN','MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH','MASS_SPECTROMETRY_HOST_CONTEXT_JSON','SIMULATION_PYTHON_EXE')) {
  $hostEnvironment[$name]=[Environment]::GetEnvironmentVariable($name,'Process')
}
try {
  $env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN=''
  $env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=Join-Path $testRoot 'host.sqlite3'
  $env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON=(@{workspace=$repoRoot;python_executable=$python;
    host_state_path=$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH;
    policy_path=(Join-Path $repoRoot 'src/msplatform/execution/resources/host_resource_policy.json')}|ConvertTo-Json -Compress)
  $env:SIMULATION_PYTHON_EXE=$python
  . (Join-Path $PSScriptRoot '../../src/msplatform/execution/resources/run_artifact_support.ps1')
  Test-RunJsonAtomic -Root $testRoot
  & {
    $fixturePath=Join-Path $testRoot 'named_arguments/retention_actions.json'
    New-Item -ItemType Directory -Path (Split-Path -Parent $fixturePath) -Force|Out-Null
    function Write-FixtureRetention {
      Write-RunJson -Path $fixturePath -Value @{retained=$true}
      return $fixturePath
    }
    $written=Write-FixtureRetention
    Assert-Equal $written $fixturePath 'JSON helper must not capture a path as its value.'
    Assert-Equal (Get-Content -LiteralPath $written -Raw|ConvertFrom-Json).retained $true 'JSON helper must retain named value.'
  }
  & {
    # Exercise native Python streams/exit status without capacity mutation.
    function Invoke-RunToolRootContext { param($RepoRoot,$Operation) & $Operation }
    $leaseFixturePythonExe=$python
    function Invoke-LeaseFixturePython {
      [CmdletBinding(PositionalBinding=$false)]
      param([Parameter(ValueFromRemainingArguments)]$NativeArguments,
            [Parameter(ValueFromPipeline)][string]$InputObject)
      if('--output-list-json'-in$NativeArguments){
        $script:writerList=ConvertFrom-Json -InputObject $InputObject -NoEnumerate
      }
      & $leaseFixturePythonExe -c $script:leaseFixtureCode
      $global:LASTEXITCODE=$LASTEXITCODE
    }
    $script:leaseFixtureCode='print("RUN_MANIFEST=PASS PATH=fixture.json")'
    $writerResult=@(Write-RunManifest -Python Invoke-LeaseFixturePython -RepoRoot $repoRoot -RunConfig unused.json -Status checkpoint -PassThru)
    Assert-Equal $writerResult.Count 1 'Successful manifest writer stdout shape changed.'
    Assert-Equal $writerResult[0] 'RUN_MANIFEST=PASS PATH=fixture.json' 'Successful manifest writer protocol changed.'
    Assert-Equal $script:writerList.Count 0 'Empty outputs must be a JSON array.'
    $script:leaseFixtureCode='import sys;print("writer diagnostic stdout");print("specific writer stderr",file=sys.stderr);sys.exit(31)'
    try{Write-RunManifest -Python Invoke-LeaseFixturePython -RepoRoot $repoRoot -RunConfig unused.json -Status checkpoint|Out-Null}catch{$message=$_.Exception.Message}
    foreach($part in @('status checkpoint','exit_code=31','stdout=writer diagnostic stdout','stderr=specific writer stderr')){
      if(-not$message.Contains($part)){throw "Manifest failure lost its native diagnostic: $part; got=$message"}
    }
    $script:leaseFixtureCode='import sys;print("x"*10000);print("y"*10000,file=sys.stderr);sys.exit(32)'
    try{Write-RunManifest -Python Invoke-LeaseFixturePython -RepoRoot $repoRoot -RunConfig unused.json -Status checkpoint|Out-Null}catch{$message=$_.Exception.Message}
    if(-not$message.Contains('exit_code=32')-or-not$message.Contains('[truncated tail]')-or$message.Length-gt8400){
      throw 'Manifest writer failure must retain exit status and bounded native diagnostics.'
    }
  }
  & {
    # Exercise the real wrapper under StrictMode without any capacity mutation.
    function Enter-HostExecutionLease { return [pscustomobject]@{} }
    function Exit-HostExecutionLease { param($Lease) }
    $maintenanceSatisfied=$false
    function Invoke-RunToolRootContext {
      return (@{satisfied_after_apply=$maintenanceSatisfied;execution_mode='maintenance';
        resident_bytes=700;free_bytes=200;capacity_gap_bytes=100;target_bytes=600;
        removed=@{object_count=1;bytes=28}}|ConvertTo-Json)
    }
    $message=$null
    try {
      Invoke-ArtifactCapacityGate -Python $python -RepoRoot $repoRoot -ArtifactRoot $testRoot -ExecutionMode maintenance
    } catch { $message=$_.Exception.Message }
    Assert-Equal $message 'Artifact capacity gate blocked maintenance: CAPACITY_TARGET_NOT_MET; resident_bytes=700; free_bytes=200; capacity_gap_bytes=100; target_bytes=600; removed_bytes=28' `
      'Maintenance must consume its compact CLI receipt, not missing detailed/startup fields.'
    $maintenanceSatisfied=$true
    $maintenanceReceipt=Invoke-ArtifactCapacityGate -Python $python -RepoRoot $repoRoot `
      -ArtifactRoot $testRoot -ExecutionMode maintenance
    Assert-Equal $maintenanceReceipt.satisfied_after_apply $true 'Satisfied compact maintenance receipt must pass.'
    Assert-Equal $maintenanceReceipt.removed.bytes 28 'Maintenance must retain the aggregate removal count.'
  }
  $originalLocation=(Get-Location).Path
  [Environment]::SetEnvironmentVariable('PYTHONPATH','run-artifact-test-pythonpath')
  [Environment]::SetEnvironmentVariable('PYTHONNOUSERSITE','run-artifact-test-nousersite')
  $context=Invoke-RunToolRootContext -RepoRoot $repoRoot -Operation {
    [pscustomobject]@{
      location=(Get-Location).Path
      python_path=$env:PYTHONPATH
      no_user_site=$env:PYTHONNOUSERSITE
    }
  }
  Assert-Equal $context.location $repoRoot 'Tool context did not use RepoRoot.'
  Assert-Equal $context.python_path (@((Join-Path $repoRoot 'src'),$repoRoot)-join[IO.Path]::PathSeparator) 'Tool context did not bind PYTHONPATH.'
  Assert-Equal $context.no_user_site '1' 'Tool context did not disable user site.'
  Assert-Equal (Get-Location).Path $originalLocation 'Tool context did not restore location.'
  Assert-Equal ([Environment]::GetEnvironmentVariable('PYTHONPATH')) 'run-artifact-test-pythonpath' `
    'Tool context did not restore PYTHONPATH.'
  Assert-Equal ([Environment]::GetEnvironmentVariable('PYTHONNOUSERSITE')) 'run-artifact-test-nousersite' `
    'Tool context did not restore PYTHONNOUSERSITE.'

  & {
    $ordinaryRoot=Join-Path $testRoot 'ordinary_workspace'
    $poisonPaths=@('src/msplatform/execution/artifact_naming.py','src/msplatform/backends/comsol/static_field_binding.py')
    foreach($relative in $poisonPaths){
      $path=Join-Path $ordinaryRoot $relative
      New-Item -ItemType Directory -Path (Split-Path -Parent $path) -Force|Out-Null
      [IO.File]::WriteAllText($path,"raise RuntimeError('ordinary workspace source hijack: $relative')")
    }
    $ordinaryBootstrap=Get-RunPythonBootstrap -RepoRoot $ordinaryRoot
    Assert-Equal $ordinaryBootstrap '' 'Ordinary workspace must not inject source roots into isolated Python.'
    $origins=@(& $python -I -B -c ($ordinaryBootstrap+'from pathlib import Path;from msplatform.execution import artifact_naming;from msplatform.backends.comsol import static_field_binding;print(Path(artifact_naming.__file__).resolve());print(Path(static_field_binding.__file__).resolve())'))
    if($LASTEXITCODE-ne0){throw "Installed MR naming/binding probe failed: $($origins-join'`n')"}
    Assert-Equal $origins.Count 2 'MR naming/binding probe must import both real installed modules.'
    foreach($origin in $origins){
      if([IO.Path]::GetFullPath($origin).StartsWith($ordinaryRoot+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)){
        throw "Ordinary workspace supplied a same-name module: $origin"
      }
    }
    $frozenRoot=Join-Path $testRoot 'verified_frozen_code'
    $frozenFiles=@('src/msplatform/__init__.py','src/msplatform/execution/__init__.py','src/msplatform/execution/artifact_naming.py')
    foreach($relative in $frozenFiles){
      $path=Join-Path $frozenRoot $relative
      New-Item -ItemType Directory -Path (Split-Path -Parent $path) -Force|Out-Null
      $content=if($relative.EndsWith('artifact_naming.py')){"print('VERIFIED_FROZEN_BOOTSTRAP=PASS')"}else{''}
      [IO.File]::WriteAllText($path,$content)
    }
    $inventory=@($frozenFiles|ForEach-Object{
      $path=Join-Path $frozenRoot $_
      @{relative_path=$_;path=$path;sha256=(Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash}
    })
    $frozenEvidence=[pscustomobject]@{code_root=$frozenRoot;package_roots=@((Join-Path $frozenRoot 'src'),$frozenRoot);files=$inventory}
    $frozenBootstrap=Get-RunPythonBootstrap -RepoRoot $frozenRoot -FrozenPythonPackage $frozenEvidence
    $frozenOutput=@(& $python -I -B -c ($frozenBootstrap+'import runpy;runpy.run_module("msplatform.execution.artifact_naming",run_name="__main__")'))
    if($LASTEXITCODE-ne0-or$frozenOutput-notcontains'VERIFIED_FROZEN_BOOTSTRAP=PASS'){
      throw "Verified frozen package did not supply its explicit module: $($frozenOutput-join'`n')"
    }
    $frozenEvidence.files[0].sha256='0'*64
    $rejected=$false
    try{Get-RunPythonBootstrap -RepoRoot $frozenRoot -FrozenPythonPackage $frozenEvidence|Out-Null}catch{$rejected=$true}
    Assert-Equal $rejected $true 'Changed frozen Python evidence must fail closed.'
  }

  $capacityRoot=Join-Path $testRoot 'capacity_artifacts'
  New-Item -ItemType Directory -Path $capacityRoot -Force|Out-Null
  New-Item -ItemType Directory -Path (Join-Path $capacityRoot 'projects') -Force|Out-Null
  New-Item -ItemType Directory -Path (Join-Path $capacityRoot 'common') -Force|Out-Null
  Invoke-RunToolRootContext -RepoRoot $repoRoot -Operation {
    & $python -c "from pathlib import Path; from msplatform.execution import capacity_ledger; import sys; capacity_ledger.initialize_capacity_ledger(Path(sys.argv[1]), objects=[])" $capacityRoot
    if($LASTEXITCODE-ne0){throw 'Capacity ledger fixture initialization failed.'}
  } | Out-Null
  Invoke-RunToolRootContext -RepoRoot $repoRoot -Operation {
    & $python -m msplatform.execution.artifact_capacity_maintenance `
      --artifact-root $capacityRoot --create-protection-lease test-capacity `
      --lease-owner run-artifact-support --lease-ttl-seconds 3600 --protect-path projects
    if($LASTEXITCODE-ne 0){throw 'Capacity protection lease fixture creation failed.'}
  } | Out-Null
  # Read the actual CLI decision even when this host has less free space than
  # policy requires, then prove the production wrapper enforces that decision.
  $capacityTestLease=Enter-HostExecutionLease -Role GATE
  try{
    $capacityOutput=@(Invoke-RunToolRootContext -RepoRoot $repoRoot -Operation {
      & $python -m msplatform.execution.artifact_capacity_maintenance --artifact-root $capacityRoot `
        --execution-mode startup --capacity-protection-lease-id test-capacity --apply
      if($LASTEXITCODE-ne0){throw 'Capacity CLI fixture failed.'}
    })
  }finally{Exit-HostExecutionLease -Lease $capacityTestLease}
  $capacityReceipt=($capacityOutput-join"`n")|ConvertFrom-Json
  Assert-Equal $capacityReceipt.role 'artifact_capacity_gate' 'Capacity gate role changed.'
  # Temporary empty ledger does not imply the real volume has enough free space.
  $expectedSatisfied=($capacityReceipt.free_bytes_before-ge$capacityReceipt.required_free_bytes-and
    $capacityReceipt.projected_bytes-le$capacityReceipt.target_bytes)
  Assert-Equal $capacityReceipt.satisfied_after_apply $expectedSatisfied `
    'Capacity gate must report the actual volume decision, not assume fixture free space.'
  $policy=Get-Content -LiteralPath (Join-Path $repoRoot 'src/msplatform/execution/resources/artifact_capacity_policy.json') -Raw |
    ConvertFrom-Json
  Assert-Equal $capacityReceipt.target_bytes ([int64]$policy.target_gib * 1GB) `
    'Omitted target must use the shared capacity policy.'
  Assert-Equal $capacityReceipt.minimum_free_bytes ([int64]$policy.minimum_free_gib * 1GB) `
    'Minimum-free watermark must come from the shared capacity policy.'
  Assert-Equal $capacityReceipt.measurement_mode 'STARTUP_LEDGER' `
    'Capacity gate startup did not use the ledger path.'
  $capacityRejected=$false
  try{Invoke-ArtifactCapacityGate -Python $python -RepoRoot $repoRoot `
    -ArtifactRoot $capacityRoot -CapacityProtectionLeaseId test-capacity|Out-Null}catch{
    if($_.Exception.Message-notlike 'Artifact capacity gate blocked startup:*'){throw}
    $capacityRejected=$true
  }
  Assert-Equal $capacityRejected (-not$expectedSatisfied) 'Wrapper must block the real unsatisfied CLI capacity decision.'

  $successDir = Join-Path $testRoot '20260723_170002__test__cross__lifecycle-success__n100'
  New-Item -ItemType Directory -Path $successDir -Force | Out-Null
  $successConfig = Join-Path $successDir 'run_config.json'
  $successSummary = Join-Path $successDir 'summary.json'
  Write-RunJson -Path $successConfig -Value ([ordered]@{
    schema_version=1;run_id=(Split-Path -Leaf $successDir);project='single_reflection_oa_tof_mass_analyzer'
    mode='contract_test';project_root=$projectRoot;inputs=[ordered]@{}
  })
  Write-RunJson -Path $successSummary -Value ([ordered]@{
    schema_version=1;role='oa_tof_contract_test_summary';status='success'
  })
  Write-VerifiedRunManifest -Python $python -RepoRoot $repoRoot `
    -RunConfig $successConfig -Status success -Outputs @($successSummary)
  $successManifest = Get-Content -LiteralPath (Join-Path $successDir 'run_manifest.json') `
    -Raw -Encoding UTF8 | ConvertFrom-Json
  Assert-Equal $successManifest.status 'success' 'Success manifest status changed.'

  $directTarget=Join-Path $testRoot 'direct_execution_target'
  New-Item -ItemType Directory -Path $directTarget -Force|Out-Null
  $directAlias=New-RunExecutionAlias -TargetDirectory $directTarget `
    -ExecutionRoot $executionRoot -ExpectedExecutionRelativePaths @('simion\nested\result.json')
  if(-not(Test-Path -LiteralPath $directAlias.execution_alias -PathType Container)){
    throw 'Generic short execution alias was not created.'
  }
  Remove-RunExecutionAlias -ExecutionAlias $directAlias.execution_alias -TargetDirectory $directTarget
  if(Test-Path -LiteralPath $directAlias.execution_alias){
    throw 'Generic short execution alias remained after cleanup.'
  }
  if(-not(Test-Path -LiteralPath $directTarget -PathType Container)){
    throw 'Generic short execution alias cleanup removed its target.'
  }
  $writeError = ''
  try {
    Write-VerifiedRunManifest -Python (Join-Path $testRoot 'missing-python.exe') `
      -RepoRoot $repoRoot -RunConfig $successConfig -Status failed
  } catch {
    $writeError = $_.Exception.Message
  }
  if ($writeError -notlike 'Could not publish verified failed run manifest:*') {
    throw "Manifest write failure message changed. Actual='$writeError'"
  }

  $publishedManifest=Join-Path (Split-Path -Parent $successConfig) 'run_manifest.json'
  $publishedBefore=[IO.File]::ReadAllText($publishedManifest)
  $missingOutput=Join-Path (Split-Path -Parent $successConfig) 'missing-output.txt'
  $writeError=''
  try{
    Write-VerifiedRunManifest -Python $python -RepoRoot $repoRoot -RunConfig $successConfig `
      -Status success -Outputs @($missingOutput)
  }catch{$writeError=$_.Exception.Message}
  if($writeError-notlike '*already published terminal*'){throw "Published terminal was not protected: $writeError"}
  Assert-Equal ([IO.File]::ReadAllText($publishedManifest)) $publishedBefore `
    'Failed candidate publication replaced the previously published manifest.'

  $timeoutRejected = $false
  try {
    Write-RunManifest -Python $python -RepoRoot $repoRoot `
      -RunConfig $successConfig -Status timeout
  } catch {
    $timeoutRejected = $true
  }
  Assert-Equal $timeoutRejected $true `
    'PowerShell manifest support must not reinterpret candidate-workflow timeout.'

  Write-Output 'RUN_ARTIFACT_SUPPORT=PASS'
} finally {
  foreach($name in $hostEnvironment.Keys) {
    [Environment]::SetEnvironmentVariable($name,$hostEnvironment[$name],'Process')
  }
  [Environment]::SetEnvironmentVariable('PYTHONPATH',$originalPythonPath)
  [Environment]::SetEnvironmentVariable('PYTHONNOUSERSITE',$originalNoUserSite)
  if (Test-Path -LiteralPath $testRoot) {
    [IO.Directory]::Delete($testRoot, $true)
  }
  if (Test-Path -LiteralPath $executionRoot) {
    [IO.Directory]::Delete($executionRoot, $true)
  }
}
