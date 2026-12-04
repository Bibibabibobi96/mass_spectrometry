Set-StrictMode -Version Latest
$ErrorActionPreference = 'Stop'

# Application-owned Store PA source broker. The caller closes each held source.
function Get-NativeFastAdjustRuntimeSource {
  [CmdletBinding(DefaultParameterSetName='Published')]
  param(
    [Parameter(Mandatory,ParameterSetName='Published')][string]$GenerationDirectory,
    [Parameter(Mandatory)][string]$StoreRoot,
    [Parameter(Mandatory)][string]$ExpectedCacheKey,
    [Parameter(Mandatory,ParameterSetName='Published')][string]$ExpectedGenerationSha256,
    [Parameter(Mandatory,ParameterSetName='Transaction')][string]$TransactionPath,
    [Parameter(Mandatory,ParameterSetName='Transaction')][string]$ExpectedInventorySha256,
    [Parameter(Mandatory,ParameterSetName='Transaction')][string]$ExpectedOwner,
    [Parameter(Mandatory,ParameterSetName='Transaction')][string]$ProducerRunConfig,
    [Parameter(Mandatory,ParameterSetName='Transaction')][string]$StoreCapacitySessionPath,
    [Parameter(ParameterSetName='Transaction')][string]$PrivateBuilderDescriptorPath,
    [Parameter(Mandatory)][string]$ReceiptName,
    [Parameter(Mandatory)][string]$RawName,
    [Parameter(Mandatory)][string]$FamilyPrefix,
    [Parameter(Mandatory)][int[]]$ExpectedResponseIds,
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$RepoRoot,
    [string]$SourceClosureRoot,
    [switch]$RetainSourceClaim
  )
  $transactionSource=$PSCmdlet.ParameterSetName-eq'Transaction'
  $sourcePath=if($transactionSource){(Resolve-Path -LiteralPath $TransactionPath).Path}else{(Resolve-Path -LiteralPath $GenerationDirectory).Path}
  if($ExpectedResponseIds.Count-lt1-or@(Compare-Object @($ExpectedResponseIds) @(1..$ExpectedResponseIds.Count)).Count-ne0){throw 'Expected response IDs must be the complete namespace 1..N.'}
  if([IO.Path]::GetFileName($RawName)-ne$RawName-or-not$RawName.EndsWith('.pa#')){throw 'Raw member name must be one direct .pa# filename.'}
  if([IO.Path]::GetFileName($ReceiptName)-ne$ReceiptName-or-not$ReceiptName.EndsWith('.json')){throw 'Response receipt name must be one direct JSON filename.'}
  if([IO.Path]::GetFileName($FamilyPrefix)-ne$FamilyPrefix-or[string]::IsNullOrWhiteSpace($FamilyPrefix)){throw 'Family prefix must be one direct filename prefix.'}
  $ids=$ExpectedResponseIds-join','
  $sourceKind=if($transactionSource){'Transaction'}else{'Published'}
  $expectedDigest=if($transactionSource){$ExpectedInventorySha256}else{$ExpectedGenerationSha256}
  # A frozen source root is an explicit choice, never inferred from cwd.
  if($PSBoundParameters.ContainsKey('SourceClosureRoot')){
    if([string]::IsNullOrWhiteSpace($SourceClosureRoot)){throw 'Explicit source closure root is empty.'}
    $codeRoot=(Resolve-Path -LiteralPath $SourceClosureRoot).Path
    $packageRoot=Join-Path $codeRoot 'src/msplatform'
    if(-not(Test-Path -LiteralPath (Join-Path $packageRoot '__init__.py') -PathType Leaf)){
      throw 'Explicit protected source closure lacks src/msplatform.'
    }
    $bootstrap=@'
import sys
from pathlib import Path
root=Path(sys.argv[1]).resolve(strict=True)
package=(root/'src'/'msplatform').resolve(strict=True)
if not package.is_relative_to(root) or not (package/'__init__.py').is_file():
    raise ValueError('explicit PA worker package root differs')
sys.path.insert(0,str(package.parent))
import msplatform
if Path(msplatform.__file__).resolve() != package/'__init__.py':
    raise ValueError('PA worker was loaded from another package')
from msplatform.applications.pa_family_worker import main
sys.argv=[sys.argv[0],*sys.argv[2:]]
raise SystemExit(main())
'@
    $arguments=@('-I','-B','-c',$bootstrap,$codeRoot)
  }else{
    $arguments=@('-I','-B','-m','msplatform.applications.pa_family_worker')
  }
  $arguments+=@('--action','runtime-source',
    '--store-root',$StoreRoot,'--runtime-source-arguments',$sourcePath,$ReceiptName,$RawName,$ids,$ExpectedCacheKey,$expectedDigest,
    $sourceKind,$ExpectedOwner,$ProducerRunConfig,$StoreCapacitySessionPath,$StoreRoot)
  if(-not$RetainSourceClaim){
    $text=@(&$Python @arguments 'once' $PrivateBuilderDescriptorPath)
    if($LASTEXITCODE-ne0){throw 'Standalone response owner metadata validation failed.'}
    return ($text-join"`n")|ConvertFrom-Json -Depth 40
  }
  $start=[Diagnostics.ProcessStartInfo]::new()
  $start.FileName=$Python;$start.WorkingDirectory=(Resolve-Path -LiteralPath $RepoRoot).Path
  $start.UseShellExecute=$false;$start.CreateNoWindow=$true
  $start.RedirectStandardInput=$true;$start.RedirectStandardOutput=$true;$start.RedirectStandardError=$true
  foreach($argument in $arguments){$start.ArgumentList.Add([string]$argument)}
  $start.ArgumentList.Add('hold')
  $start.ArgumentList.Add([string]$PrivateBuilderDescriptorPath)
  $process=[Diagnostics.Process]::Start($start)
  $stderr=$process.StandardError.ReadToEndAsync()
  try{
    $line=$process.StandardOutput.ReadLine()
    if([string]::IsNullOrWhiteSpace($line)-or$process.HasExited){
      $process.StandardInput.Close();$process.WaitForExit()
      throw ('Standalone response owner metadata validation failed. '+$stderr.GetAwaiter().GetResult())
    }
    $bank=$line|ConvertFrom-Json -Depth 40
    $bank|Add-Member -NotePropertyName source_claim_process -NotePropertyValue $process
    $bank|Add-Member -NotePropertyName source_claim_stderr -NotePropertyValue $stderr
    return $bank
  }catch{
    $process.StandardInput.Close();$process.WaitForExit();$process.Dispose()
    throw
  }
}

function Close-NativeFastAdjustRuntimeSource {
  param([Parameter(Mandatory)]$Source)
  if($Source.PSObject.Properties['source_claim_process']){
    $process=$Source.source_claim_process
    try{
      if(-not$process.HasExited){$process.StandardInput.WriteLine('release');$process.StandardInput.Close()}
      $process.WaitForExit()
      if($process.ExitCode-ne0){throw ('Store source claim holder failed: '+$Source.source_claim_stderr.GetAwaiter().GetResult())}
    }finally{$process.Dispose()}
  }

}
