Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'
. (Join-Path $PSScriptRoot 'require_powershell7.ps1')
$availableHostContext=if(Get-Variable -Name HostResourceExecutionContext -Scope Script -ErrorAction SilentlyContinue){$script:HostResourceExecutionContext}elseif($env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON){$env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON|ConvertFrom-Json -AsHashtable}else{$null}
if($null-ne$availableHostContext){
  $script:HostResourceExecutionContext=$availableHostContext
  if(-not(Get-Command Invoke-HostResourceTransaction -ErrorAction SilentlyContinue)){
    . (Join-Path $PSScriptRoot 'host_execution_lease.ps1') -HostContext $availableHostContext
  }
}
. (Join-Path $PSScriptRoot 'run_paths.ps1')
. (Join-Path $PSScriptRoot 'workspace_paths.ps1')

if(-not('RunTerminalSharedReadGuard'-as[type])){
  Add-Type -TypeDefinition @'
using System;
using System.IO;
using System.ComponentModel;
using System.Runtime.InteropServices;
using Microsoft.Win32.SafeHandles;
public sealed class RunTerminalSharedReadGuard : IDisposable {
  [StructLayout(LayoutKind.Sequential)]
  private struct Overlapped {
    public UIntPtr Internal, InternalHigh;
    public uint Offset, OffsetHigh;
    public IntPtr Event;
  }
  [DllImport("kernel32.dll", SetLastError=true)]
  private static extern bool LockFileEx(SafeFileHandle file, uint flags, uint reserved,
    uint low, uint high, ref Overlapped overlapped);
  [DllImport("kernel32.dll", SetLastError=true)]
  private static extern bool UnlockFileEx(SafeFileHandle file, uint reserved,
    uint low, uint high, ref Overlapped overlapped);
  private FileStream stream;
  private RunTerminalSharedReadGuard(FileStream file) { stream=file; }
  public static RunTerminalSharedReadGuard TryAcquire(FileStream file) {
    var overlapped=new Overlapped();
    // FAIL_IMMEDIATELY without EXCLUSIVE_LOCK requests a shared read lock.
    if(LockFileEx(file.SafeFileHandle,1,0,1,0,ref overlapped))
      return new RunTerminalSharedReadGuard(file);
    int error=Marshal.GetLastWin32Error();
    if(error==33) return null; // ERROR_LOCK_VIOLATION: an active publisher.
    throw new Win32Exception(error);
  }
  public void Dispose() {
    if(stream==null) return;
    var file=stream; stream=null;
    var overlapped=new Overlapped();
    try {
      if(!UnlockFileEx(file.SafeFileHandle,0,1,0,ref overlapped))
        throw new Win32Exception(Marshal.GetLastWin32Error());
    } finally { file.Dispose(); }
  }
}
'@
}

function Invoke-CompiledExecutionPlan {
  <# Execute only an existing owner's declared structured steps; owners retain native/resource lifecycle. #>
  [CmdletBinding()]
  param([Parameter(Mandatory)][string]$PlanPath,[Parameter(Mandatory)][string]$RepoRoot,[switch]$PrepareUnfrozenSources)
  $plan=Get-Content -LiteralPath $PlanPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable -Depth 100
  if($plan.schema_version-ne 2-or$plan.ContainsKey('requested_qualification')-or$plan.ContainsKey('legacy_requested_evidence_level')){
    throw 'Retired qualification grades cannot be used for new execution.'
  }
  if($plan.role-ne'execution_dry_run'-or(-not$plan.safe_to_execute-and
      -not($PrepareUnfrozenSources-and$plan.status-eq'NEEDS_SOURCE_FREEZE'-and$plan.can_prepare_sources))){throw 'Compiled execution plan is not ready or its source is not frozen.'}
  $repository=[IO.Path]::GetFullPath($RepoRoot)
  $packageRoot=Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
  $streams=[Collections.Generic.List[object]]::new()
  $directory=Join-Path ([IO.Path]::GetTempPath()) ('compiled_inputs_'+[guid]::NewGuid().ToString('N'))
  try{
    $contractPath=[IO.Path]::GetFullPath([string]$plan.execution_contract.path)
    if(-not$contractPath.StartsWith($repository+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)){throw 'Execution contract is outside the repository.'}
    if($plan.ContainsKey('owner_kind')-and$plan.owner_kind-eq'assembly'){
      if($contractPath-ne[IO.Path]::GetFullPath((Join-Path $repository 'src/msplatform/workflows/config/assembly_registry.json'))){throw 'Assembly execution must use the registered owner contract.'}
    }else{
      $registryPath=Join-Path $repository 'config/project_registry.json'
      $registryStream=[IO.File]::Open($registryPath,'Open','Read','Read');$streams.Add($registryStream)
      $registry=Get-Content -LiteralPath $registryPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable -Depth 100
      $owners=@($registry.projects|Where-Object{$_.project_id-eq$plan.project_id})
      if($owners.Count-ne1-or-not$owners[0].contracts.execution){throw 'Project execution owner is not registered.'}
      $registered=Join-Path (Join-Path $repository ('src/msplatform/components/'+$plan.project_id)) ([string]$owners[0].contracts.execution)
      if($contractPath-ne[IO.Path]::GetFullPath($registered)){throw 'Execution contract differs from the registered owner.'}
    }
    $contractStream=[IO.File]::Open($contractPath,'Open','Read','Read');$streams.Add($contractStream)
    $hasher=[Security.Cryptography.SHA256]::Create()
    try{$actual=[Convert]::ToHexString($hasher.ComputeHash($contractStream))}finally{$hasher.Dispose()}
    if($actual-ne$plan.execution_contract.sha256){throw 'Execution profile changed after compilation.'}
    $contract=Get-Content -LiteralPath $contractPath -Raw -Encoding UTF8|ConvertFrom-Json -AsHashtable -Depth 100
    $entryRoot=Split-Path -Parent (Split-Path -Parent $contractPath)
    if($plan.ContainsKey('owner_kind')-and$plan.owner_kind-eq'assembly'){
      $owners=@($contract.assemblies|Where-Object{$_.assembly_id-eq$plan.owner_id})
      if($owners.Count-ne1){throw 'Compiled Assembly owner is not registered.'}
      $workflows=@($owners[0].workflows|Where-Object{$_.workflow_id-eq$plan.profile_id})
      if($workflows.Count-ne1){throw 'Compiled Assembly workflow is not registered.'}
      $workflow=$workflows[0]
      $optional=@{}
      if($workflow.ContainsKey('optional_arguments')){$optional=$workflow.optional_arguments}
      $selected=@{}
      if($plan.ContainsKey('optional_bindings')){$selected=$plan.optional_bindings}
      if($selected-isnot[System.Collections.IDictionary]){throw 'Compiled optional bindings must be a mapping.'}
      foreach($key in $selected.Keys){
        if(-not$optional.ContainsKey($key)-or$workflow.required_bindings-contains$key-or-not$workflow.binding_types.ContainsKey($key)){
          throw "Compiled optional binding is not declared: $key"
        }
        if($selected[$key]-isnot[string]){throw "Compiled optional binding is not a string: $key"}
        if($workflow.binding_types[$key]-eq'file'){
          $location=[IO.Path]::GetFullPath([string]$selected[$key])
          if(-not(@($plan.binding_sources|Where-Object{[IO.Path]::GetFullPath([string]$_)-eq$location}).Count)){
            throw "Compiled optional file is not a bound source: $key"
          }
          if([IO.Path]::GetExtension($location)-ieq'.json'-and-not(@($plan.binding_authorities|Where-Object{$_.name-eq$key-and[IO.Path]::GetFullPath([string]$_.path)-eq$location}).Count)){
            throw "Compiled optional file authority differs: $key"
          }
        }
      }
      $templates=@($workflow.arguments)
      foreach($key in $optional.Keys){if($selected.ContainsKey($key)){$templates+=@($optional[$key])}}
      $profiles=@(@{profile_id=$plan.profile_id;steps=@(@{step_id=$plan.profile_id;shell='powershell';entrypoint=$workflow.entrypoint;arguments=$templates})})
      $entryRoot=$repository
    }else{$profiles=@($contract.profiles|Where-Object{$_.profile_id-eq$plan.profile_id})}
    if($profiles.Count-ne1){throw 'Compiled execution profile is not unique.'}
    if(@($plan.commands).Count-ne@($profiles[0].steps).Count){throw 'Compiled execution omits or adds owner steps.'}
    foreach($record in @($plan.planning_sources)+@($plan.binding_authorities)){
      $stream=[IO.File]::Open([string]$record.path,'Open','Read','Read');$streams.Add($stream)
      $hasher=[Security.Cryptography.SHA256]::Create()
      try{$actual=[Convert]::ToHexString($hasher.ComputeHash($stream))}finally{$hasher.Dispose()}
      if($stream.Length-ne[long]$record.bytes-or$actual-ne$record.sha256){throw "Compiled authority changed: $($record.path)"}
    }
    foreach($source in @($plan.binding_sources)){
      $streams.Add([IO.File]::Open([string]$source,'Open','Read','Read'))
    }
    New-Item -ItemType Directory -Path $directory|Out-Null
    foreach($record in @($plan.resolved_inputs)){
      if(-not$profiles[0].ContainsKey('fixed_inputs')-or
         $profiles[0].fixed_inputs[[string]$record.name]-ne$record.relative_path){throw 'Compiled fixed input is not declared by the profile.'}
      $stream=[IO.File]::Open([string]$record.path,'Open','Read','Read');$streams.Add($stream)
      $hasher=[Security.Cryptography.SHA256]::Create()
      try{$actual=[Convert]::ToHexString($hasher.ComputeHash($stream))}finally{$hasher.Dispose()}
      if($stream.Length-ne[long]$record.bytes-or$actual-ne$record.sha256){throw "Compiled input changed: $($record.path)"}
      $contentBytes=[Text.UTF8Encoding]::new($false).GetBytes([string]$record.content)
      $hasher=[Security.Cryptography.SHA256]::Create()
      try{$contentHash=[Convert]::ToHexString($hasher.ComputeHash($contentBytes))}finally{$hasher.Dispose()}
      if($contentBytes.Length-ne[long]$record.bytes-or$contentHash-ne$record.sha256){throw 'Compiled resolved definition differs from its frozen source.'}
      $destination=[IO.Path]::GetFullPath((Join-Path $directory ([string]$record.relative_path)))
      if(-not$destination.StartsWith($directory+[IO.Path]::DirectorySeparatorChar,[StringComparison]::OrdinalIgnoreCase)){throw 'Compiled input destination escapes its private directory.'}
      New-Item -ItemType Directory -Force -Path (Split-Path -Parent $destination)|Out-Null
      [IO.File]::WriteAllText($destination,[string]$record.content,[Text.UTF8Encoding]::new($false))
    }
    $bundle=Join-Path $directory 'resolved_inputs.json'
    Write-RunJson -Path $bundle -Depth 100 -Value @{schema_version=1;role='compiled_execution_inputs';project_id=$(if($plan.ContainsKey('project_id')){$plan.project_id}else{$null});root=$directory;files=@($plan.resolved_inputs)}
    $runtime=Join-Path $directory 'resolved_runtime.json'
    if($null-ne$plan.resolved_runtime){Write-RunJson -Path $runtime -Depth 100 -Value $plan.resolved_runtime}
    $stepIndex=0
    foreach($command in $plan.commands){
      $steps=@($profiles[0].steps|Where-Object{$_.step_id-eq$command.step_id})
      if($steps.Count-ne1){throw 'Compiled step is not declared by its owner.'}
      $step=$steps[0]
      if($profiles[0].steps[$stepIndex].step_id-ne$command.step_id){throw 'Compiled execution changed owner step order.'}
      $stepIndex++
      $entry=if(([string]$step.entrypoint).StartsWith('src/msplatform/',[StringComparison]::Ordinal)){
        [IO.Path]::GetFullPath((Join-Path $packageRoot ([string]$step.entrypoint).Substring(15)))
      }else{[IO.Path]::GetFullPath((Join-Path $entryRoot ([string]$step.entrypoint)))}
      if($entry-cne[IO.Path]::GetFullPath([string]$command.entrypoint)-or$step.shell-cne$command.shell){throw 'Compiled command differs from declared entrypoint.'}
      if(@($step.arguments).Count-ne@($command.arguments).Count){throw 'Compiled arguments differ from the declared owner inputs.'}
      if($plan.ContainsKey('owner_kind')-and$plan.owner_kind-eq'assembly'-and$optional.Count){
        $values=@{};foreach($key in $selected.Keys){$values[$key]=[string]$selected[$key]}
        for($i=0;$i-lt@($workflow.arguments).Count;$i++){
          if([string]$workflow.arguments[$i]-match'^\{([A-Za-z_]\w*)\}$'){$values[$Matches[1]]=[string]$command.arguments[$i]}
        }
        if($command.run_id){$values['run_id']=[string]$command.run_id}
        for($i=@($workflow.arguments).Count;$i-lt@($step.arguments).Count;$i++){
          $expected=[string]$step.arguments[$i]
          foreach($key in $values.Keys){$expected=$expected.Replace('{'+$key+'}',[string]$values[$key])}
          if($expected-match'\{[A-Za-z_]\w*\}'-or$expected-cne[string]$command.arguments[$i]){
            throw 'Compiled optional argument differs from its declared binding.'
          }
        }
      }
      for($argumentIndex=0;$argumentIndex-lt@($step.arguments).Count;$argumentIndex++){
        $template=[string]$step.arguments[$argumentIndex]
        if($template-notmatch'\{[A-Za-z_]\w*\}'-and$template-cne[string]$command.arguments[$argumentIndex]){throw 'Compiled arguments changed a fixed owner input.'}
      }
      $arguments=@($command.arguments|ForEach-Object{
        switch([string]$_){
          '__COMPILED_INPUTS__' {$bundle;break}
          '__COMPILED_CONFIGURATION__' {(Join-Path $directory 'config');break}
          '__COMPILED_RUNTIME__' {$runtime;break}
          default {[string]$_}
        }
      })
      Push-Location -LiteralPath $repository
      try{
        $global:LASTEXITCODE=0
        if($step.shell-eq'powershell'){
          if(-not$plan.ContainsKey('python_executable')-or$plan.python_executable-isnot[string]-or
             -not[IO.Path]::IsPathFullyQualified($plan.python_executable)-or
             -not(Test-Path -LiteralPath $plan.python_executable -PathType Leaf)){
            throw 'Compiled Python interpreter is missing or unavailable; recompile with the intended Python executable.'
          }
          $parameters=(Get-Command -Name $entry -ErrorAction Stop).Parameters
          $named=@{}
          for($index=0;$index-lt$arguments.Count;$index++){
            $name=[string]$arguments[$index]
            if(-not$name.StartsWith('-')-or-not$parameters.ContainsKey($name.Substring(1))){throw "Compiled PowerShell argument is not a declared parameter: $name"}
            $name=$name.Substring(1)
            if($named.ContainsKey($name)){throw "Repeated compiled parameter: $name"}
            if($parameters[$name].ParameterType-eq[Management.Automation.SwitchParameter]){$named[$name]=$true}
            else{
              $index++
              if($index-ge$arguments.Count){throw "Compiled parameter value is missing: $name"}
              $named[$name]=$arguments[$index]
            }
          }
          & $entry @named
        }
        elseif($step.shell-eq'python'){
          $relativeEntry=[IO.Path]::GetRelativePath($repository,$entry).Replace('\','/')
          $packageStep=([string]$step.entrypoint).StartsWith('src/msplatform/',[StringComparison]::Ordinal)
          if(-not$plan.ContainsKey('python_executable')-or$plan.python_executable-isnot[string]-or
             -not[IO.Path]::IsPathFullyQualified($plan.python_executable)-or
             -not(Test-Path -LiteralPath $plan.python_executable -PathType Leaf)){
            throw 'Compiled Python interpreter is missing or unavailable; recompile with the intended Python executable.'
          }
          $importRoot=if($packageStep){Split-Path -Parent $packageRoot}elseif($relativeEntry.StartsWith('src/',[StringComparison]::Ordinal)){Join-Path $repository 'src'}else{$repository}
          if($packageStep){
            $module=([string]$step.entrypoint).Substring(4).Replace('\','.').Replace('/','.')
            $module=$module.Substring(0,$module.Length-3)
            $bootstrap='import runpy,sys;root,module=sys.argv[1:3];sys.path.insert(0,root);sys.argv=[module,*sys.argv[3:]];runpy.run_module(module,run_name="__main__")'
            & $plan.python_executable -I -B -c $bootstrap $importRoot $module @arguments
          }else{
            $bootstrap='import runpy,sys;root,path=sys.argv[1:3];sys.path.insert(0,root);sys.argv=[path,*sys.argv[3:]];runpy.run_path(path,run_name="__main__")'
            & $plan.python_executable -I -B -c $bootstrap $importRoot $entry @arguments
          }
        }else{throw 'Unsupported declared execution shell.'}
        if(-not$?-or$LASTEXITCODE-ne0){throw "Compiled owner step failed: $($command.step_id) (exit $LASTEXITCODE)"}
      }finally{Pop-Location}
    }
    Write-Output 'COMPILED_EXECUTION=COMPLETED SCIENCE=not_evaluated__see_owner_results'
  }finally{
    foreach($stream in $streams){$stream.Dispose()}
    if(Test-Path -LiteralPath $directory){Remove-Item -LiteralPath $directory -Recurse -Force}
  }
}

function Enter-RunTerminalConsumptionGuard {
  <# Shared readers and the existing exclusive publisher use the same byte.
     Windows LockFileEx is required because FileStream.Lock is exclusive.
     See Microsoft fileapi/LockFileEx (checked 2026-10-30); no journal or PA
     protection changes are implied by admitting another read-only consumer. #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$RunDirectory,
    [ValidateRange(0,3600)][double]$TimeoutSeconds=30
  )
  if(-not$IsWindows){throw 'Terminal consumption guard requires Windows byte-range locking.'}
  $root=(Resolve-Path -LiteralPath $RunDirectory).Path
  $stream=[IO.File]::Open((Join-Path $root '.run_terminal_publication.lock'),
    [IO.FileMode]::OpenOrCreate,[IO.FileAccess]::ReadWrite,[IO.FileShare]::ReadWrite)
  $guard=$null
  try{
    # Windows permits locking beyond EOF; readers must not initialize a byte
    # while another shared consumer already owns its read lock.
    $deadline=[DateTime]::UtcNow.AddSeconds($TimeoutSeconds)
    while($null-eq$guard){
      $guard=[RunTerminalSharedReadGuard]::TryAcquire($stream)
      if($null-eq$guard){
        if([DateTime]::UtcNow-ge$deadline){throw "Terminal publication is busy: $root"}
        Start-Sleep -Milliseconds 50
      }
    }
    if(Test-Path -LiteralPath (Join-Path $root '.run_terminal_publication.json')){
      throw 'Run terminal publication is incomplete; replay its journal.'
    }
    return $guard
  }catch{if($null-ne$guard){$guard.Dispose()}else{$stream.Dispose()};throw}
}

function Get-RunPythonImportRoots {
  [CmdletBinding()]
  param([Parameter(Mandatory)][string]$RepoRoot)
  $root=(Resolve-Path -LiteralPath $RepoRoot).Path
  $src=Join-Path $root 'src'
  if(-not(Test-Path -LiteralPath $src)){return @($root)}
  if(-not(Test-Path -LiteralPath $src -PathType Container)){throw 'Python src import root must be a directory.'}
  $item=Get-Item -LiteralPath $src -Force
  $target=$item.ResolveLinkTarget($true)
  if($null-ne$target-and-not$target.FullName.StartsWith(
      $root.TrimEnd([IO.Path]::DirectorySeparatorChar)+[IO.Path]::DirectorySeparatorChar,
      [StringComparison]::OrdinalIgnoreCase)){
    throw 'Python src import root escapes its source tree.'
  }
  return @($src,$root)
}

function Get-RunPythonBootstrap {
  [CmdletBinding()]
  param([Parameter(Mandatory)][string]$RepoRoot,$FrozenPythonPackage=$null)
  if($null-eq$FrozenPythonPackage){return ''}
  . (Join-Path $PSScriptRoot 'frozen_python_package.ps1')
  Assert-FrozenPythonPackage -Package $FrozenPythonPackage
  $root=(Resolve-Path -LiteralPath $RepoRoot).Path
  $codeRoot=[IO.Path]::GetFullPath([string]$FrozenPythonPackage.code_root)
  if($codeRoot-ne$root){throw 'Frozen Python package code root differs from RepoRoot.'}
  $expected=@(Get-RunPythonImportRoots -RepoRoot $root)
  $actual=@($FrozenPythonPackage.package_roots|ForEach-Object{[IO.Path]::GetFullPath([string]$_)})
  if($actual.Count-ne$expected.Count){throw 'Frozen Python package roots differ from its code root.'}
  for($index=0;$index-lt$expected.Count;$index++){
    if($actual[$index]-ne$expected[$index]){throw 'Frozen Python package roots differ from its code root.'}
  }
  $roots=ConvertTo-Json -InputObject $actual -Compress
  return 'import sys;sys.path[:0]='+$roots+';'
}

function Invoke-RunToolRootContext {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$RepoRoot,
    [Parameter(Mandatory)][scriptblock]$Operation,
    [Collections.IDictionary]$Environment=@{}
  )
  $root=(Resolve-Path -LiteralPath $RepoRoot).Path
  $names=@(@('PYTHONPATH','PYTHONNOUSERSITE','PYTHONDONTWRITEBYTECODE')+@($Environment.Keys)|Sort-Object -Unique)
  $saved=Save-RunEnvironment -Names $names
  try{
    $env:PYTHONPATH=@(Get-RunPythonImportRoots -RepoRoot $root)-join[IO.Path]::PathSeparator
    $env:PYTHONNOUSERSITE='1'
    $env:PYTHONDONTWRITEBYTECODE='1'
    foreach($name in $Environment.Keys){
      if($null-eq$Environment[$name]){Remove-Item -LiteralPath ('Env:\'+$name) -ErrorAction SilentlyContinue}
      else{[Environment]::SetEnvironmentVariable([string]$name,[string]$Environment[$name],'Process')}
    }
    Push-Location -LiteralPath $root
    try{& $Operation}finally{Pop-Location}
  }finally{
    Restore-RunEnvironment -Names $names -Snapshot $saved
  }
}

function Get-VerifiedRunManifestInputRecord {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][System.Collections.IDictionary]$Records,
    [Parameter(Mandatory)][string]$Name,
    [Parameter(Mandatory)][string]$Label
  )
  if(-not$Records.Contains($Name)-or-not($Records[$Name]-is[System.Collections.IDictionary])){
    throw "Run manifest lacks the required $Label input record."
  }
  $record=$Records[$Name]
  if(-not$record.exists-or[string]::IsNullOrWhiteSpace([string]$record.path)-or
     [string]::IsNullOrWhiteSpace([string]$record.sha256)){
    throw "Run manifest has an incomplete $Label input record."
  }
  return $record
}

function Assert-VerifiedRunRecordHash {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$Path,
    [Parameter(Mandatory)][System.Collections.IDictionary]$Record,
    [Parameter(Mandatory)][string]$Label
  )
  $actual=(Get-FileHash -LiteralPath $Path -Algorithm SHA256).Hash
  if($actual-ne([string]$Record.sha256).ToUpperInvariant()){
    throw "Frozen $Label differs from the verified parent run manifest."
  }
}

function Invoke-RunCapacityCommand {
  <# Preserve native capacity diagnostics without mixing them into JSON stdout. #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$Python,[Parameter(Mandatory)][string]$RepoRoot,
    [Parameter(Mandatory)][string[]]$Arguments,[Parameter(Mandatory)][string]$FailureLabel,
    [AllowEmptyString()][string]$StandardInputJson
  )
  $hasStandardInput=$PSBoundParameters.ContainsKey('StandardInputJson')
  Invoke-RunToolRootContext -RepoRoot $RepoRoot -Operation {
    $PSNativeCommandUseErrorActionPreference=$false
    if($hasStandardInput){
      $OutputEncoding=[Text.UTF8Encoding]::new($false)
      $captured=@($StandardInputJson | & $Python @Arguments 2>&1)
    }else{
      $captured=@(& $Python @Arguments 2>&1)
    }
    $exitCode=$LASTEXITCODE
    $stdout=@($captured|Where-Object{$_-isnot[Management.Automation.ErrorRecord]})
    $stderr=@($captured|Where-Object{$_-is[Management.Automation.ErrorRecord]})
    if($exitCode-ne0){
      $details=@{stdout=($stdout-join"`n");stderr=($stderr-join"`n")}
      foreach($stream in @('stdout','stderr')){
        if($details[$stream].Length-gt4096){$details[$stream]='[truncated tail] '+$details[$stream].Substring($details[$stream].Length-4096)}
      }
      $failure=[InvalidOperationException]::new("$FailureLabel; exit_code=$exitCode; stdout=$($details.stdout); stderr=$($details.stderr)")
      $failure.Data['native_exit_code']=$exitCode
      throw $failure
    }
    foreach($errorLine in $stderr){Write-Error -Message ([string]$errorLine) -ErrorAction Continue}
    $stdout
  }
}

function Invoke-ArtifactCapacityGate {
  <# Invoke the repository-owned artifact reconciler and require an applied
     receipt.  This is deliberately a lifecycle adapter: projects supply their
     own protected paths and cache identities; global watermarks come only
     from artifact_capacity_policy.json. #>
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$RepoRoot,
    [Parameter(Mandatory)][string]$ArtifactRoot,
    [string[]]$ProtectedPaths=@(),
    [string[]]$ProtectedCacheKeys=@(),
    [string]$CapacityProtectionLeaseId='',
    [ValidateSet('startup','maintenance')][string]$ExecutionMode='startup',
    [Nullable[double]]$MaintenanceTargetGiB=$null
  )
  if($null-ne$MaintenanceTargetGiB-and$ExecutionMode-ne'maintenance'){
    throw 'MaintenanceTargetGiB requires maintenance execution mode.'
  }
  if($ExecutionMode-eq'startup'-and[string]::IsNullOrWhiteSpace($CapacityProtectionLeaseId)){
    throw 'Artifact capacity startup requires CapacityProtectionLeaseId.'
  }
  # Capacity work uses shared host admission and inherits the caller's permit.
  # Light admission is not a cache-consumption or deletion lock; the reconciler
  # must separately enforce artifact protection and retention rules.
  # This legacy adapter receives the actual explicit interpreter from its caller.
  # Keep the installed context explicit; do not infer a tool from later environment changes.
  $script:HostResourceExecutionContext.python_executable=$Python
  $capacityLease=Enter-HostExecutionLease -Role GATE
  $capacityFailure=$null
  try{
  $module=if($ExecutionMode-eq'maintenance'){'msplatform.backends.simion.capacity_maintenance'}else{'msplatform.execution.reconcile_artifact_capacity'}
  $arguments=@(
    '-m',$module,
    '--artifact-root',$ArtifactRoot,
    '--execution-mode',$ExecutionMode,
    '--capacity-ledger',(Join-Path $ArtifactRoot 'platform\capacity_ledger.json'),
    '--apply'
  )
  if($null-ne$MaintenanceTargetGiB){
    $arguments+=@('--maintenance-target-gib',([string]$MaintenanceTargetGiB))
  }
  foreach($path in @($ProtectedPaths|Where-Object{ -not [string]::IsNullOrWhiteSpace($_) }|Select-Object -Unique)){
    $arguments+=@('--protect-path',$path)
  }
  foreach($key in @($ProtectedCacheKeys|Select-Object -Unique)){
    if($key-notmatch '^[0-9a-fA-F]{64}$'){throw 'Protected cache key must be one SHA-256 key.'}
    $arguments+=@('--protect-cache-key',$key)
  }
  if(-not[string]::IsNullOrWhiteSpace($CapacityProtectionLeaseId)){
    $arguments+=@('--capacity-protection-lease-id',$CapacityProtectionLeaseId)
  }
  $output=@(Invoke-RunCapacityCommand -Python $Python -RepoRoot $RepoRoot -Arguments $arguments `
    -FailureLabel 'Artifact capacity gate failed')
  $receipt=((@($output)-join "`n")|ConvertFrom-Json)
  if($receipt.satisfied_after_apply -ne $true){
    if($ExecutionMode-eq'maintenance'){
      # The CLI's ordinary maintenance output is aggregate-only; exact disposal
      # records remain in their owner receipts, not on the launcher hot path.
      $message=("Artifact capacity gate blocked maintenance: CAPACITY_TARGET_NOT_MET; resident_bytes={0}; free_bytes={1}; capacity_gap_bytes={2}; target_bytes={3}; removed_bytes={4}" -f $receipt.resident_bytes,$receipt.free_bytes,$receipt.capacity_gap_bytes,$receipt.target_bytes,$receipt.removed.bytes)
    }else{
      $reason=[string]$receipt.blocking_reason
      if([string]::IsNullOrWhiteSpace($reason)){$reason='UNSPECIFIED'}
      $message=("Artifact capacity gate blocked startup: {0}; resident_bytes={1}; active_commitment_bytes={2}; projected_bytes={3}; target_bytes={4}" -f $reason,$receipt.resident_bytes,$receipt.total_active_lease_committed_new_bytes,$receipt.projected_bytes,$receipt.target_bytes)
    }
    $failure=[InvalidOperationException]::new($message)
    $failure.Data['capacity_receipt']=$receipt
    throw $failure
  }
  # The JSON root is one object; NoEnumerate wraps it and changes nested-array access.
  Write-Output $receipt
  }catch{
    $capacityFailure=$_
    throw
  }finally{
    try{Exit-HostExecutionLease -Lease $capacityLease}catch{
      if($null-eq$capacityFailure){throw}
      $capacityFailure.Exception.Data['host_execution_lease_cleanup']=@{status='failed';error=$_.Exception.Message}
      Write-Warning -WarningAction Continue "CAPACITY_HOST_LEASE_CLEANUP_FAILED error=$($_.Exception.Message)"
    }
  }
}

function Invoke-RunCapacityLifecycleAdapter {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$RepoRoot,
    [Parameter(Mandatory)][ValidateSet('register-writing-range','register-writing','assert-retention','finalize-ready')][string]$Action,
    [Parameter(Mandatory)][string]$ArtifactRoot,
    [string]$RunConfig='',
    [string]$RunDirectory='',
    $FrozenPythonPackage=$null
  )
  if($Action-eq'register-writing-range'){
    if([string]::IsNullOrWhiteSpace($RunDirectory)-or-not[string]::IsNullOrWhiteSpace($RunConfig)){
      throw 'register-writing-range requires RunDirectory only.'
    }
    $runArgument=@('--run-directory',$RunDirectory)
  }else{
    if([string]::IsNullOrWhiteSpace($RunConfig)-or-not[string]::IsNullOrWhiteSpace($RunDirectory)){
      throw "$Action requires RunConfig only."
    }
    $runArgument=@('--run-config',$RunConfig)
  }
  $bootstrap=Get-RunPythonBootstrap -RepoRoot $RepoRoot -FrozenPythonPackage $FrozenPythonPackage
  $output=@(& $Python -I -B -c ($bootstrap+'from msplatform.execution.run_capacity_lifecycle import main;raise SystemExit(main())') `
    --action $Action --artifact-root $ArtifactRoot @runArgument)
  if($LASTEXITCODE-ne 0){throw "Run capacity lifecycle $Action failed: $($output -join [Environment]::NewLine)"}
  return ((@($output)-join "`n")|ConvertFrom-Json)
}

function Write-RunJson {
  [CmdletBinding()]
  param([Parameter(Mandatory)][AllowEmptyCollection()][object]$Value,[Parameter(Mandatory)][string]$Path,[int]$Depth=8,
    [switch]$Atomic)
  if(-not$Atomic){
    ConvertTo-Json -InputObject $Value -Depth $Depth | Set-Content -LiteralPath $Path -Encoding UTF8
    return
  }
  $destination=[IO.Path]::GetFullPath($Path)
  $temporary=Join-Path ([IO.Path]::GetDirectoryName($destination)) ('.run-json-'+[guid]::NewGuid().ToString('N')+'.tmp')
  $failure=$null
  try{
    ConvertTo-Json -InputObject $Value -Depth $Depth | Set-Content -LiteralPath $temporary -Encoding UTF8
    $stream=[IO.File]::Open($temporary,[IO.FileMode]::Open,[IO.FileAccess]::ReadWrite,[IO.FileShare]::None)
    try{$stream.Flush($true)}finally{$stream.Dispose()}
    [IO.File]::Move($temporary,$destination,$true)
  }catch{$failure=$_;throw}
  finally{
    if([IO.File]::Exists($temporary)){
      try{[IO.File]::Delete($temporary)}catch{
        if($null-eq$failure){throw}
        $failure.Exception.Data['run_json_temporary_cleanup_error']=$_.Exception.Message
      }
    }
  }
}

function Write-RunManifest {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$RepoRoot,
    [Parameter(Mandatory)][string]$RunConfig,
    [Parameter(Mandatory)][ValidateSet('success','failed','interrupted','checkpoint','superseded')][string]$Status,
    [string[]]$Software=@(),
    [string]$Manifest='',
    [string[]]$Outputs=@(),
    [switch]$PassThru,
    $FrozenPythonPackage=$null
  )
  Invoke-RunToolRootContext -RepoRoot $RepoRoot -Operation {
    $bootstrap=Get-RunPythonBootstrap -RepoRoot $RepoRoot -FrozenPythonPackage $FrozenPythonPackage
    $arguments=@('-I','-B','-c',($bootstrap+'from msplatform.execution.manifest_publication import main; from msplatform.backends.simion.native_completion import retention_api; main(retention_api=retention_api)'),'--run-config',$RunConfig,'--status',$Status)
    if(-not[string]::IsNullOrWhiteSpace($Manifest)){$arguments+=@('--manifest',$Manifest)}
    foreach($item in $Software){$arguments+=@('--software',$item)}
    # CreateProcessW limits the command line to 32,767 UTF-16 characters.
    # https://learn.microsoft.com/windows/win32/api/processthreadsapi/nf-processthreadsapi-createprocessw
    # Stream UTF-8 directly; no output-list file needs publishing or cleanup.
    $OutputEncoding=[Text.UTF8Encoding]::new($false)
    $arguments+=@('--output-list-json','-')
    $PSNativeCommandUseErrorActionPreference=$false
    $captured=@((ConvertTo-Json -InputObject @($Outputs) -Compress) | & $Python @arguments 2>&1)
    $exitCode=$LASTEXITCODE
    $writerOutput=@($captured|Where-Object{$_-isnot[Management.Automation.ErrorRecord]})
    $stderr=@($captured|Where-Object{$_-is[Management.Automation.ErrorRecord]})
    if($exitCode-ne0){
      # Same bounded native-stream diagnostic contract as capacity admission.
      $details=@{stdout=($writerOutput-join"`n");stderr=($stderr-join"`n")}
      foreach($stream in @('stdout','stderr')){
        if($details[$stream].Length-gt4096){$details[$stream]='[truncated tail] '+$details[$stream].Substring($details[$stream].Length-4096)}
      }
      throw "Run manifest failed for status $Status; exit_code=$exitCode; stdout=$($details.stdout); stderr=$($details.stderr)"
    }
    foreach($errorLine in $stderr){Write-Error -Message ([string]$errorLine) -ErrorAction Continue}
    if($PassThru){$writerOutput}
  }
}

function Write-VerifiedRunManifest {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$RepoRoot,
    [Parameter(Mandatory)][string]$RunConfig,
    [Parameter(Mandatory)][ValidateSet('success','failed','interrupted','checkpoint','superseded')][string]$Status,
    [string[]]$Software=@(),
    [string]$Manifest='',
    [string[]]$Outputs=@(),
    [switch]$DeferCapacityFinalization,
    $FrozenPythonPackage=$null
  )
  if([string]::IsNullOrWhiteSpace($Manifest)){
    $Manifest=Join-Path (Split-Path -Parent $RunConfig) 'run_manifest.json'
  }
  $capacityLifecycle=$null
  $terminalCapacityLifecycle=$Status-in@('success','failed','interrupted')
  if($terminalCapacityLifecycle){
    $runConfiguration=Get-Content -LiteralPath $RunConfig -Raw -Encoding UTF8|ConvertFrom-Json
    if($null-ne$runConfiguration.PSObject.Properties['capacity_ledger_lifecycle']-and
       [bool]$runConfiguration.capacity_ledger_lifecycle.enabled){
      $capacityLifecycle=$runConfiguration.capacity_ledger_lifecycle
      $null=Invoke-RunCapacityLifecycleAdapter -Python $Python -RepoRoot $RepoRoot `
        -Action assert-retention -ArtifactRoot ([string]$capacityLifecycle.artifact_root) `
        -RunConfig $RunConfig -FrozenPythonPackage $FrozenPythonPackage
    }
  }
  $manifestPublished=$false
  try{
    Write-RunManifest -Python $Python -RepoRoot $RepoRoot -RunConfig $RunConfig `
      -Status $Status -Software $Software -Manifest $Manifest -Outputs $Outputs -PassThru `
      -FrozenPythonPackage $FrozenPythonPackage
    $manifestPublished=$true
    if($null-ne$capacityLifecycle-and-not$DeferCapacityFinalization){
      $capacityFinal=Invoke-RunCapacityLifecycleAdapter -Python $Python -RepoRoot $RepoRoot `
        -Action finalize-ready -ArtifactRoot ([string]$capacityLifecycle.artifact_root) `
        -RunConfig $RunConfig -FrozenPythonPackage $FrozenPythonPackage
      if([bool]$capacityFinal.light_evidence_budget_exceeded){
        $largest=@($capacityFinal.largest_files|ForEach-Object{"$($_.path)=$($_.bytes)B"})-join', '
        Write-Warning ("RUN_LIGHT_EVIDENCE_BUDGET_EXCEEDED RUN={0} BYTES={1} BUDGET={2} LARGEST=[{3}]"-f `
          $capacityFinal.run_directory,$capacityFinal.bytes,$capacityFinal.light_evidence_budget_bytes,$largest) `
          -WarningAction Continue
      }
    }
  }catch{
    if($manifestPublished-and$null-ne$capacityLifecycle){
      throw "Verified $Status run manifest was published, but capacity ledger finalization failed; the run remains writing for recovery: $($_.Exception.Message)"
    }
    throw "Could not publish verified $Status run manifest: $($_.Exception.Message)"
  }
}

function Get-RunPackagePathCapacity {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$RunDirectory,
    [string[]]$AdditionalDirectories=@(),
    [string[]]$ExpectedExecutionRelativePaths=@()
  )
  return Get-ExecutionPathCapacity @PSBoundParameters
}

function Assert-RunPackagePathCapacity {
  [CmdletBinding()]
  param([Parameter(Mandatory)][pscustomobject]$Report)
  return Assert-ExecutionPathCapacity @PSBoundParameters
}

function New-RunExecutionAlias {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$TargetDirectory,
    [string[]]$AdditionalDirectories=@(),
    [string[]]$ExpectedExecutionRelativePaths=@(),
    [string]$ExecutionRoot='',
    [string]$AliasName=''
  )
  if([string]::IsNullOrWhiteSpace($ExecutionRoot)){
    $ExecutionRoot=if($env:MASS_SPECTROMETRY_EXECUTION_ROOT){
      $env:MASS_SPECTROMETRY_EXECUTION_ROOT
    }else{
      throw 'Native execution alias requires an explicit execution root.'
    }
  }
  $PSBoundParameters['ExecutionRoot']=$ExecutionRoot
  return New-ManagedExecutionAlias @PSBoundParameters
}

function Remove-RunExecutionAlias {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$ExecutionAlias,
    [Parameter(Mandatory)][string]$TargetDirectory
  )
  return Remove-ManagedExecutionAlias @PSBoundParameters
}

function Apply-RunArtifactRetention {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$RepoRoot,
    [Parameter(Mandatory)][string]$RunConfig,
    [string[]]$PreservePaths=@(),
    [string[]]$RemovePaths=@(),
    [switch]$FailedRun,
    [string[]]$RecoveryInputs=@(),
    [switch]$Resume,
    [Nullable[long]]$MaximumRunBytes=$null
  )
  $arguments=@('apply','--run-config',$RunConfig)
  foreach($path in $PreservePaths){
    if(-not[string]::IsNullOrWhiteSpace($path)){
      $arguments+=@('--preserve-path',$path)
    }
  }
  foreach($path in $RemovePaths){
    if(-not[string]::IsNullOrWhiteSpace($path)){
      $arguments+=@('--remove-path',$path)
    }
  }
  if($FailedRun){$arguments+='--failed-run'}
  foreach($path in $RecoveryInputs){$arguments+=@('--recovery-input',$path)}
  if($Resume){$arguments+='--resume'}
  if($null-ne$MaximumRunBytes){$arguments+=@('--maximum-run-bytes',[string]$MaximumRunBytes)}
  $output=Invoke-RunToolRootContext -RepoRoot $RepoRoot -Operation {
    & $Python -c 'from msplatform.execution.artifact_retention import main; from msplatform.backends.simion import native_completion; from msplatform.execution.retention import classify_file; main(classifier=classify_file, completion_api=lambda: native_completion)' @arguments
    if($LASTEXITCODE-ne 0){throw 'Run artifact retention failed.'}
  }
  Write-Verbose ($output -join [Environment]::NewLine)
  return Join-Path (Split-Path -Parent $RunConfig) 'retention_actions.json'
}

function Save-RunEnvironment {
  [CmdletBinding()]
  param([Parameter(Mandatory)][string[]]$Names)
  $snapshot=@{};foreach($name in $Names){$snapshot[$name]=[Environment]::GetEnvironmentVariable($name)};return $snapshot
}

function Restore-RunEnvironment {
  [CmdletBinding()]
  param([Parameter(Mandatory)][string[]]$Names,[Parameter(Mandatory)][hashtable]$Snapshot)
  foreach($name in $Names){
    if($null-eq$Snapshot[$name]){Remove-Item -LiteralPath ('Env:\'+$name) -ErrorAction SilentlyContinue}
    else{[Environment]::SetEnvironmentVariable($name,$Snapshot[$name])}
  }
}

function Copy-VerifiedRunInput {
  # Consumers that publish a receipt can reuse this verified copy's identity.
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$Source,
    [Parameter(Mandatory)][string]$Destination,
    [ValidateRange(1,5)][int]$VerificationAttempts=1,
    [ref]$VerifiedIdentity
  )
  $sourcePath=[IO.Path]::GetFullPath($Source);$destinationPath=[IO.Path]::GetFullPath($Destination)
  if(-not[IO.File]::Exists($sourcePath)){throw "Run input is missing: $sourcePath"}
  $parent=Split-Path -Parent $destinationPath
  if(-not[IO.Directory]::Exists($parent)){New-Item -ItemType Directory -Path $parent -Force|Out-Null}
  foreach($attempt in 1..$VerificationAttempts){
    $sourceHashBefore=(Get-FileHash -LiteralPath $sourcePath -Algorithm SHA256).Hash
    if([IO.File]::Exists($destinationPath)){(Get-Item -LiteralPath $destinationPath).IsReadOnly=$false}
    if($attempt-eq1){
      Copy-Item -LiteralPath $sourcePath -Destination $destinationPath -Force
    }else{
      $readStream=$null;$writeStream=$null
      try{
        $readStream=[IO.File]::Open($sourcePath,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
        $writeStream=[IO.FileStream]::new($destinationPath,[IO.FileMode]::Create,[IO.FileAccess]::Write,[IO.FileShare]::None,8MB,[IO.FileOptions]::WriteThrough)
        $readStream.CopyTo($writeStream,8MB)
        $writeStream.Flush($true)
      }finally{
        if($null-ne$writeStream){$writeStream.Dispose()}
        if($null-ne$readStream){$readStream.Dispose()}
      }
      [IO.File]::SetLastWriteTimeUtc($destinationPath,[IO.File]::GetLastWriteTimeUtc($sourcePath))
    }
    $sourceHashAfter=(Get-FileHash -LiteralPath $sourcePath -Algorithm SHA256).Hash
    $destinationHash=(Get-FileHash -LiteralPath $destinationPath -Algorithm SHA256).Hash
    if($sourceHashBefore-ceq$sourceHashAfter -and $sourceHashAfter-ceq$destinationHash){
      if($null-ne$VerifiedIdentity){
        $VerifiedIdentity.Value=[pscustomobject]@{path=$destinationPath;bytes=(Get-Item -LiteralPath $destinationPath).Length;sha256=$destinationHash}
      }
      return $destinationPath
    }
  }
  $failure=[InvalidOperationException]::new("Run input changed or copied inconsistently while frozen after $VerificationAttempts attempt(s): $sourcePath")
  $failure.Data['source_path']=$sourcePath
  $failure.Data['destination_path']=$destinationPath
  $failure.Data['source_sha256']=$sourceHashAfter
  $failure.Data['frozen_sha256']=$destinationHash
  throw $failure
}

function Write-RunDirectoryChecksumInventory {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$Directory,
    [Parameter(Mandatory)][string]$OutputPath,
    [string[]]$ExcludedPatterns=@()
  )
  $outputName=[IO.Path]::GetFileName($OutputPath)
  $records=Get-ChildItem -LiteralPath $Directory -File|Where-Object{
    $name=$_.Name
    if($name-eq$outputName){return $false}
    foreach($pattern in $ExcludedPatterns){if($name-like$pattern){return $false}}
    return $true
  }|Sort-Object Name|ForEach-Object{
    [pscustomobject]@{file=$_.Name;bytes=$_.Length;sha256=(Get-FileHash -LiteralPath $_.FullName -Algorithm SHA256).Hash}
  }
  $records|Export-Csv -LiteralPath $OutputPath -NoTypeInformation -Encoding UTF8
}

function Get-RunFileSha256 {
  [CmdletBinding()]
  param([Parameter(Mandatory)][string]$Path)
  $fullPath=[IO.Path]::GetFullPath($Path)
  if(-not(Test-Path -LiteralPath $fullPath -PathType Leaf)){throw "Run file is missing: $fullPath"}
  return (Get-FileHash -LiteralPath $fullPath -Algorithm SHA256).Hash
}

function Test-RunFilesIdentical {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$Left,
    [Parameter(Mandatory)][string]$Right
  )
  $leftPath=[IO.Path]::GetFullPath($Left);$rightPath=[IO.Path]::GetFullPath($Right)
  if(-not(Test-Path -LiteralPath $leftPath -PathType Leaf) -or
     -not(Test-Path -LiteralPath $rightPath -PathType Leaf)){return $false}
  return (Get-Item -LiteralPath $leftPath).Length -eq (Get-Item -LiteralPath $rightPath).Length -and
    (Get-RunFileSha256 -Path $leftPath) -ceq (Get-RunFileSha256 -Path $rightPath)
}
