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

function Get-ManifestOutputPath {
  param([Parameter(Mandatory)][string]$ManifestPath,[Parameter(Mandatory)][string]$FileName)
  $manifest = Get-Content -LiteralPath $ManifestPath -Raw | ConvertFrom-Json -Depth 50
  $matches = @($manifest.outputs | Where-Object { [IO.Path]::GetFileName([string]$_.path) -eq $FileName })
  if ($matches.Count -ne 1) { throw "Manifest must bind exactly one $FileName output: $ManifestPath" }
  $declared = [string]$matches[0].path
  $path = if ([IO.Path]::IsPathRooted($declared)) {
    [IO.Path]::GetFullPath($declared)
  } else {
    [IO.Path]::GetFullPath((Join-Path (Split-Path -Parent $ManifestPath) $declared))
  }
  if (-not (Test-Path -LiteralPath $path -PathType Leaf)) { throw "Manifest output is missing: $path" }
  $hash = (Get-FileHash -LiteralPath $path -Algorithm SHA256).Hash.ToLowerInvariant()
  if ($hash -ne ([string]$matches[0].sha256).ToLowerInvariant()) { throw "Manifest output hash differs: $path" }
  return $path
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
    $arguments=@('-I','-B','-c',($bootstrap+'from msplatform.execution.manifest_publication import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)'),'--run-config',$RunConfig,'--status',$Status)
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
      # Preserve native exit status and bounded stdout/stderr diagnostics.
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
    $FrozenPythonPackage=$null
  )
  if([string]::IsNullOrWhiteSpace($Manifest)){
    $Manifest=Join-Path (Split-Path -Parent $RunConfig) 'run_manifest.json'
  }
  try{
    Write-RunManifest -Python $Python -RepoRoot $RepoRoot -RunConfig $RunConfig `
      -Status $Status -Software $Software -Manifest $Manifest -Outputs $Outputs -PassThru `
      -FrozenPythonPackage $FrozenPythonPackage
  }catch{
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
    & $Python -c 'from msplatform.execution.artifact_retention import main; from msplatform.adapters.simion import native_completion; from msplatform.execution.retention import classify_file; main(classifier=classify_file, completion_api=lambda: native_completion)' @arguments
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

function Invoke-IsolatedSingleThreadPython {
  # The caller owns outer parallelism, leases, and run evidence.
  param([Parameter(Mandatory)][string]$PythonExe, [Parameter(Mandatory)][string]$WorkingDirectory,
        [Parameter(Mandatory)][string[]]$Arguments, [Parameter(Mandatory)][string]$LogPath,
        [Parameter(Mandatory)][string]$StageLabel)
  $names = @('OPENBLAS_NUM_THREADS', 'OMP_NUM_THREADS', 'MKL_NUM_THREADS', 'NUMEXPR_NUM_THREADS')
  $saved = Save-RunEnvironment -Names $names
  Push-Location -LiteralPath $WorkingDirectory
  try {
    foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, '1', 'Process') }
    & $PythonExe -I -B @Arguments 2>&1 | Tee-Object -FilePath $LogPath
    if ($LASTEXITCODE -ne 0) { throw "$StageLabel failed: $($Arguments -join ' ')" }
  } finally {
    Restore-RunEnvironment -Names $names -Snapshot $saved
    Pop-Location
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
