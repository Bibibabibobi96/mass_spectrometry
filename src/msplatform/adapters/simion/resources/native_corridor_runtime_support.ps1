Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'short_pa_path_support.ps1')
. (Join-Path $PSScriptRoot 'native_fast_adjust_runtime_support.ps1')

function Get-MrtofContinuationProtectionProjection {
  param([string]$Parent,[string]$Python,[string]$RepoRoot)
  $code=@'
import importlib,importlib.machinery,importlib.util,json,sys
from pathlib import Path
root=Path(sys.argv[1]).resolve()
package_root=root/'src' if (root/'src').is_dir() else root
entry=package_root/'msplatform/results/mr_batch_continuation.py'
if not entry.is_file():
    raise FileNotFoundError('Selected continuation implementation is missing: '+str(entry))
sys.path=[str(package_root)]+[value for value in sys.path if value]
sys.meta_path=[finder for finder in sys.meta_path if finder in (importlib.machinery.BuiltinImporter,importlib.machinery.FrozenImporter,importlib.machinery.PathFinder)]
spec=importlib.util.find_spec('msplatform.results.mr_batch_continuation')
if spec is None or spec.origin is None or Path(spec.origin).resolve()!=entry:
    raise RuntimeError('Continuation implementation escaped its selected code source')
failure=None
try:
    module=importlib.import_module(spec.name)
    result=module.continuation_protection_projection(Path(sys.argv[2]).resolve())
    print(json.dumps(result))
except BaseException as error:
    failure=error
    raise
finally:
    for name,loaded in tuple(sys.modules.items()):
        if name.split('.')[0]=='msplatform' and getattr(loaded,'__file__',None):
            if not Path(loaded.__file__).resolve().is_relative_to(package_root):
                detail='Continuation imported code outside its selected source: '+name
                if failure is None:
                    raise RuntimeError(detail)
                failure.add_note(detail)
'@
  Push-Location -LiteralPath $Parent
  try {
    $PSNativeCommandUseErrorActionPreference=$false
    $output=& $Python -I -B -X utf8 -c $code $RepoRoot $Parent
    $exitCode=$LASTEXITCODE
    if($exitCode-ne0){throw "Continuation protection projection failed with exit code $exitCode."}
    return (($output -join "`n")|ConvertFrom-Json -AsHashtable -Depth 100)
  } finally {Pop-Location}
}

function Protect-MrtofContinuationEvidence {
  param([string]$Parent,$Session,[string]$Python,[string]$RepoRoot,$Guards,[hashtable]$ExpectedProjection=$null)
  $before=Get-MrtofContinuationProtectionProjection -Parent $Parent -Python $Python -RepoRoot $RepoRoot
  if($null-ne$ExpectedProjection-and
     (ConvertTo-Json -InputObject $before -Depth 100 -Compress)-cne(ConvertTo-Json -InputObject $ExpectedProjection -Depth 100 -Compress)){
    throw 'Continuation protection projection differs from initial admission.'
  }
  $authorities=@()
  foreach($manifestPath in @($before.manifests.Keys|Sort-Object)){
    $authority=Split-Path -Parent ([string]$manifestPath)
    if($authority-notin@($before.run_directories)){throw 'Continuation manifest has no explicit projected run authority.'}
    $authorities+=,$authority
  }
  foreach($path in @($before.run_directories)+@($before.files)){
    if(-not@($authorities|Where-Object{$root=[string]$_;$full=[IO.Path]::GetFullPath([string]$path);$prefix=[IO.Path]::GetFullPath($root).TrimEnd('\','/')+[IO.Path]::DirectorySeparatorChar;$full-eq[IO.Path]::GetFullPath($root)-or$full.StartsWith($prefix,[StringComparison]::OrdinalIgnoreCase)}).Count){throw 'Continuation evidence lacks an explicit manifest authority.'}
  }
  foreach($path in @($before.files|Select-Object -Unique)){
    $Guards.Add([IO.File]::Open([string]$path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read))
  }
  $after=Get-MrtofContinuationProtectionProjection -Parent $Parent -Python $Python -RepoRoot $RepoRoot
  if((ConvertTo-Json -InputObject $before -Depth 100 -Compress)-cne(ConvertTo-Json -InputObject $after -Depth 100 -Compress)){
    throw 'Continuation protection projection changed after source guarding.'
  }
  return $Session
}

# Build a current MR producer family from manifest-bound standalone copies.
# Store ownership and consumer lifetime are supplied by the calling application.
function New-NativeCorridorRuntimeFamily {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)][string]$BankGenerationDirectory,
    [Parameter(Mandatory)][string]$StoreRoot,
    [Parameter(Mandatory)][string]$CacheKey,
    [Parameter(Mandatory)][string]$GenerationSha256,
    [Parameter(Mandatory)][string]$DestinationDirectory,
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$RepoRoot,
    [Parameter(Mandatory)][string]$SimionExe,
    [Parameter(Mandatory)]$ResourceLease,
    [Parameter(Mandatory)][string]$RunId,
    [Parameter(Mandatory)][scriptblock]$ClaimSource,
    [Parameter(Mandatory)][scriptblock]$ReleaseSource,
    [Collections.Generic.List[object]]$NativeOperationObservations=$null,[scriptblock]$InvokeNativeOperation=$null
  )
  return New-NativeFastAdjustRuntimeFamily -GenerationDirectory $BankGenerationDirectory -StoreRoot $StoreRoot `
    -ExpectedCacheKey $CacheKey -ExpectedGenerationSha256 $GenerationSha256 `
    -ReceiptName 'mrtof_analyzer_corridor.standalone_responses.json' `
    -RawName 'mrtof_analyzer_corridor.pa#' -FamilyPrefix 'mrtof_analyzer_corridor' `
    -ExpectedResponseIds @(1..8) -DestinationDirectory $DestinationDirectory `
    -Python $Python -RepoRoot $RepoRoot -SimionExe $SimionExe -ResourceLease $ResourceLease `
    -ClaimSource $ClaimSource -ReleaseSource $ReleaseSource `
    -RunId $RunId -ReceiptRole 'mrtof_private_native_corridor_family' `
    -NativeOperationObservations $NativeOperationObservations -InvokeNativeOperation $InvokeNativeOperation
}

function Get-NativeAcceleratorRuntimeFamily {
  [CmdletBinding()]
  param(
    [Parameter(Mandatory)]$Session,
    [Parameter(Mandatory)][string]$ProviderReceiptPath,
    [string]$AdmissionPath,
    [string]$AdmissionSha256,
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$RepoRoot,
    [Parameter(Mandatory)][string]$SimionExe,
    [Parameter(Mandatory)]$ResourceLease,
    [Parameter(Mandatory)][string]$RunId
  )
  if(-not$AdmissionPath-or$AdmissionSha256-notmatch'^[0-9a-fA-F]{64}$'){
    throw 'OA native use requires an admitted Store checkpoint.'
  }
  $admissionBytes=[IO.File]::ReadAllBytes($AdmissionPath)
  $admissionHash=[Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($admissionBytes))
  if($admissionHash-ne$AdmissionSha256){throw 'OA accelerator admission record differs.'}
  $admission=[Text.Encoding]::UTF8.GetString($admissionBytes)|ConvertFrom-Json -AsHashtable -Depth 60
  if($admission.schema_version-ne1){throw 'OA accelerator admission version differs.'}
  if($admission.Contains('reason')){throw "OA native use has no admitted Store checkpoint: $($admission.reason)"}
  $receiptPath=(Resolve-Path -LiteralPath $ProviderReceiptPath).Path
  $receiptBytes=[IO.File]::ReadAllBytes($receiptPath)
  if([string]$admission.provider.path-ne$receiptPath-or
     [long]$admission.provider.bytes-ne$receiptBytes.LongLength-or
     [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($receiptBytes))-ne[string]$admission.provider.sha256){
    throw 'OA accelerator provider receipt differs from the original sealed producer.'
  }
  $provider=[Text.Encoding]::UTF8.GetString($receiptBytes)|ConvertFrom-Json -Depth 60
  if([string]$provider.role-ne'orthogonal_accelerator_mrtof_runtime_receipt'-or
     [string]$provider.status-ne'published_standalone_response_bank'-or
     $null-eq$provider.standalone_response_bank){throw 'Accelerator provider lacks its standalone response bank.'}
  $bank=$provider.standalone_response_bank
  $ids=@($bank.response_ids|ForEach-Object{[int]$_})
  if($ids.Count-lt1-or@(Compare-Object $ids @(1..$ids.Count)).Count-ne0){throw 'Accelerator response namespace is incomplete.'}
  $binding=$provider.private_runtime_checkpoint
  if($null-eq$binding-or$null-eq$binding.checkpoint){throw 'Accelerator provider lacks its private runtime checkpoint.'}
  $checkpoint=(Resolve-Path -LiteralPath ([string]$binding.checkpoint.path)).Path
  $checkpointBytes=[IO.File]::ReadAllBytes($checkpoint)
  if([string]$admission.checkpoint.path-ne$checkpoint-or
     [int64]$admission.checkpoint.bytes-ne[int64]$binding.checkpoint.bytes-or
     [string]$admission.checkpoint.sha256-ne[string]$binding.checkpoint.sha256-or
     $checkpointBytes.LongLength-ne[int64]$binding.checkpoint.bytes-or
     [Convert]::ToHexString([Security.Cryptography.SHA256]::HashData($checkpointBytes))-ne[string]$binding.checkpoint.sha256){
    throw 'Accelerator private runtime checkpoint record differs.'
  }
  $saved=[Text.Encoding]::UTF8.GetString($checkpointBytes)|ConvertFrom-Json -Depth 30
  $directory=(Resolve-Path -LiteralPath ([string]$saved.directory)).Path
  if($null-ne$Session.PSObject.Properties['accelerator_guards']){foreach($guard in $Session.accelerator_guards){$guard.Dispose()}}
  if($null-ne$Session.PSObject.Properties['accelerator_execution_alias']-and$Session.accelerator_execution_alias){Remove-RunExecutionAlias -ExecutionAlias $Session.accelerator_execution_alias -TargetDirectory ([string]$Session.accelerator_runtime_directory)}
  $expected=@(0..$ids.Count|ForEach-Object{'orthogonal_accelerator_focus.pa'+$_})
  if([string]$saved.role-ne'orthogonal_accelerator_shared_runtime_checkpoint'-or[string]$saved.status-ne'prepared'-or
     [string]$saved.generation_sha256-ne[string]$provider.pa_family.generation_sha256-or
     [string]$saved.cache_key-ne[string]$provider.pa_family.cache_key-or
     [IO.Path]::GetFullPath([string]$binding.directory)-ne$directory-or
     [IO.Path]::GetFullPath([string]$binding.controller_path)-ne[IO.Path]::GetFullPath((Join-Path $directory $expected[0]))-or
     @($saved.members).Count-ne$expected.Count-or@(Compare-Object @($saved.members.name) $expected).Count-ne0){throw 'Accelerator runtime checkpoint belongs to another field identity.'}
  if($saved.schema_version-ne2-or@($admission.members).Count-ne$expected.Count){
    throw 'Accelerator native use requires the admitted v2 member inventory.'
  }
  $directoryItem=Get-Item -LiteralPath $directory -Force
  $actual=@(Get-ChildItem -LiteralPath $directory -Force)
  if((-not$directoryItem.PSIsContainer)-or
     ($directoryItem.Attributes-band[IO.FileAttributes]::ReparsePoint)-or
     $actual.Count-ne$expected.Count-or
     @(Compare-Object @($actual.Name) $expected -CaseSensitive).Count-ne0-or
     @($actual|Where-Object{$_.PSIsContainer-or($_.Attributes-band[IO.FileAttributes]::ReparsePoint)}).Count-ne0){
    throw 'Accelerator runtime checkpoint directory inventory differs.'
  }
  $guards=[Collections.Generic.List[IO.FileStream]]::new()
  try {
    for($index=0;$index-lt$expected.Count;$index++){
      $record=$saved.members[$index]
      $authorized=$admission.members[$index]
      $path=Join-Path $directory $expected[$index]
      if($record.name-cne$expected[$index]-or[string]$authorized.path-ne$path-or
         [int64]$authorized.bytes-ne[int64]$record.bytes-or[string]$authorized.sha256-ne[string]$record.sha256){
        throw 'Accelerator member differs from the original sealed producer.'
      }
      $stream=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
      $guards.Add($stream)
      if($stream.Length-ne[int64]$authorized.bytes-or-not(Get-Item -LiteralPath $path).IsReadOnly-or
         (Get-FileHash -InputStream $stream -Algorithm SHA256).Hash-ne[string]$authorized.sha256){
        throw 'Accelerator runtime checkpoint member differs.'
      }
    }
    $alias=New-RunExecutionAlias -TargetDirectory $directory
  } catch {
    foreach($stream in $guards){$stream.Dispose()}
    throw
  }
  $Session|Add-Member -NotePropertyName accelerator_execution_alias -NotePropertyValue $alias.execution_alias -Force
  $Session|Add-Member -NotePropertyName accelerator_runtime_directory -NotePropertyValue $directory -Force
  $Session|Add-Member -NotePropertyName accelerator_guards -NotePropertyValue $guards -Force
  $Session|Add-Member -NotePropertyName accelerator_checkpoint_path -NotePropertyValue $checkpoint -Force
  return [pscustomobject]@{
    controller_path=(Join-Path ([string]$alias.execution_alias) 'orthogonal_accelerator_focus.pa0')
    persistent_controller_path=(Join-Path $directory 'orthogonal_accelerator_focus.pa0')
    resource_lease=$ResourceLease;checkpoint_path=$checkpoint;reused=$true
  }
}

function Assert-NativeCorridorRuntimeSessionDirectory {
  param([Parameter(Mandatory)]$Session)
  if($null-ne$Session.PSObject.Properties['owner_run_directory']){
    $owner=[IO.Path]::GetFullPath([string]$Session.owner_run_directory)
    if((Split-Path (Split-Path $owner -Parent) -Leaf)-ne'runs'-or
       -not(Test-Path -LiteralPath (Join-Path $owner 'run_config.json') -PathType Leaf)){
      throw 'Managed native family requires its owning run configuration.'
    }
    $expected=Join-Path $owner 'runtime/native_corridor_family'
    if([IO.Path]::GetFullPath([string]$Session.directory)-ne$expected){throw 'Managed native family escapes its owner run.'}
    foreach($path in @($owner,(Join-Path $owner 'runtime'),$expected)){
      if((Test-Path -LiteralPath $path)-and((Get-Item -LiteralPath $path -Force).Attributes-band[IO.FileAttributes]::ReparsePoint)){
        throw 'Managed native family refuses redirected owner paths.'
      }
    }
    if(Test-Path -LiteralPath $expected){
      if(@(Get-ChildItem -LiteralPath $expected -Force|Where-Object{($_.Attributes-band[IO.FileAttributes]::ReparsePoint)-or$_.PSIsContainer}).Count){
        throw 'Managed native family refuses indirect members.'
      }
    }
    return $expected
  }
  throw 'Native workflow shared family requires a managed owner run.'
}

function Suspend-NativeCorridorRuntimeSession {
  param([Parameter(Mandatory)]$Session)
  if($null-ne$Session.PSObject.Properties['guards']){
    foreach($guard in $Session.guards){$guard.Dispose()}
    $Session.guards=@()
  }
  if($null-ne$Session.PSObject.Properties['execution_alias']-and$Session.execution_alias){
    Remove-RunExecutionAlias -ExecutionAlias $Session.execution_alias -TargetDirectory $Session.directory
    $Session.execution_alias=$null
  }
  if($null-ne$Session.PSObject.Properties['accelerator_guards']){foreach($guard in $Session.accelerator_guards){$guard.Dispose()};$Session.accelerator_guards=@()}
  if($null-ne$Session.PSObject.Properties['accelerator_execution_alias']-and$Session.accelerator_execution_alias){
    Remove-RunExecutionAlias -ExecutionAlias $Session.accelerator_execution_alias -TargetDirectory ([string]$Session.accelerator_runtime_directory)
    $Session.accelerator_execution_alias=$null
  }
}

function Protect-ManagedNativeFamily {
  param([Parameter(Mandatory)]$Session,[switch]$FreshGeneration)
  $directory=Assert-NativeCorridorRuntimeSessionDirectory -Session $Session
  if(@(Get-ChildItem -LiteralPath $directory -Force).Count-ne9){throw 'Managed native family is incomplete; retain for owner recovery.'}
  $Session|Add-Member -NotePropertyName guards -NotePropertyValue @() -Force
  foreach($index in 0..8){
    $path=Join-Path $directory ('mrtof_analyzer_corridor.pa'+$index)
    if($FreshGeneration){
      $stream=[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::ReadWrite,[IO.FileShare]::Read)
      try{$stream.Flush($true)}finally{$stream.Dispose()}
      (Get-Item -LiteralPath $path).IsReadOnly=$true
    }elseif(-not(Get-Item -LiteralPath $path).IsReadOnly){throw 'Native checkpoint member is no longer read-only; payload retained.'}
    $Session.guards+=,[IO.File]::Open($path,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)
  }
}
