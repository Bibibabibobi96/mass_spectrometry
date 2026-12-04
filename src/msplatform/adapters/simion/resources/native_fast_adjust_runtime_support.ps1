Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'short_pa_path_support.ps1')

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

function New-NativeFastAdjustRuntimeFamily {
  [CmdletBinding(DefaultParameterSetName='Published')]
  param(
    [Parameter(Mandatory,ParameterSetName='Published')][string]$GenerationDirectory,
    [Parameter(Mandatory)][string]$ExpectedCacheKey,
    [Parameter(Mandatory)][string]$StoreRoot,
    [Parameter(Mandatory,ParameterSetName='Published')][string]$ExpectedGenerationSha256,
    [Parameter(Mandatory,ParameterSetName='Transaction')][string]$TransactionPath,
    [Parameter(Mandatory,ParameterSetName='Transaction')][string]$ExpectedInventorySha256,
    [Parameter(Mandatory,ParameterSetName='Transaction')][string]$ExpectedOwner,
    [Parameter(Mandatory,ParameterSetName='Transaction')][string]$ProducerRunConfig,
    [Parameter(ParameterSetName='Transaction')][string]$StoreCapacitySessionPath,
    [Parameter(ParameterSetName='Transaction')][string]$PrivateBuilderDescriptorPath,
    [Parameter(Mandatory)][string]$ReceiptName,
    [Parameter(Mandatory)][string]$RawName,
    [Parameter(Mandatory)][string]$FamilyPrefix,
    [Parameter(Mandatory)][int[]]$ExpectedResponseIds,
    [Parameter(Mandatory)][string]$DestinationDirectory,
    [Parameter(Mandatory)][string]$Python,
    [Parameter(Mandatory)][string]$RepoRoot,
    [string]$SourceClosureRoot,
    [Parameter(Mandatory)][string]$SimionExe,
    [Parameter(Mandatory)]$ResourceLease,
    [Parameter(Mandatory)][string]$RunId,
    [switch]$RequireEmptyFamilyNamespace,
    [Collections.Generic.List[object]]$NativeOperationObservations=$null,
    [scriptblock]$InvokeNativeOperation=$null,
    [scriptblock]$GetResponseVerificationArguments=$null,
    [string]$ReceiptRole='private_native_fast_adjust_family'
  )
  $transactionSource=$PSCmdlet.ParameterSetName-eq'Transaction'
  $sourceArguments=@{}
  foreach($name in @('GenerationDirectory','StoreRoot','ExpectedCacheKey','ExpectedGenerationSha256',
      'TransactionPath','ExpectedInventorySha256','ExpectedOwner','ProducerRunConfig','StoreCapacitySessionPath','PrivateBuilderDescriptorPath',
      'ReceiptName','RawName','FamilyPrefix','ExpectedResponseIds','Python','RepoRoot','SourceClosureRoot')){
    if($PSBoundParameters.ContainsKey($name)){$sourceArguments[$name]=$PSBoundParameters[$name]}
  }
  $bank=Get-NativeFastAdjustRuntimeSource @sourceArguments -RetainSourceClaim
  $destination=[IO.Path]::GetFullPath($DestinationDirectory)
  try {
  $sourceDirectory=[string]$bank.source_directory
  New-Item -ItemType Directory -Path $destination -Force|Out-Null
  $existing=@(Get-ChildItem -LiteralPath $destination -Force)
  if($RequireEmptyFamilyNamespace){
    $collision=@($existing|Where-Object{
      $_.Name.StartsWith(($FamilyPrefix+'.'),[StringComparison]::OrdinalIgnoreCase)-or
      $_.Name.Equals(($FamilyPrefix+'_source_response.pa'),[StringComparison]::OrdinalIgnoreCase)
    })
    if($collision.Count-ne0){throw 'Native execution family namespace must be empty.'}
  }elseif($existing.Count-ne0){throw 'Native execution family directory must be empty.'}
  $privateRaw=$null;$privateResponse=$null;$nativeWritesStopped=$true
  $controller=Join-Path $destination ($FamilyPrefix+'.pa0')
  function Test-NativeRuntimeWriterCompletion {
    param($Completion,$Observation)
    if($null-eq$Completion-or$null-eq$Observation-or-not$Observation.exit_confirmed){return $false}
    # Direct PowerShell owners attest their actual root and drained pipes;
    # they do not have a Python launcher/worker to attest.
    $role=if($Completion-is[Collections.IDictionary]){$Completion['role']}
      elseif($Completion.PSObject.Properties['role']){$Completion.role}else{$null}
    if($role-eq'powershell_process_completion'){
      return $Completion.exit_confirmed-eq$true-and$Completion.stdout_drained-eq$true-and
        $Completion.stderr_drained-eq$true-and
        ($Completion.process_id-is[int]-or$Completion.process_id-is[long])-and$Completion.process_id-gt0-and
        ($Completion.process_started_at_utc_ticks-is[int]-or$Completion.process_started_at_utc_ticks-is[long])-and
        $Completion.process_started_at_utc_ticks-gt0-and
        $Completion.process_id-eq$Observation.process_id-and
        $Completion.process_started_at_utc_ticks-eq$Observation.process_started_at_utc_ticks-and
        ($Completion.returncode-is[int]-or$Completion.returncode-is[long])-and
        $Completion.returncode-eq$Observation.returncode
    }
    return $Completion.ownership_confirmed-and$Completion.worker_exit_confirmed-and
      $Completion.launcher_exit_confirmed-and$Completion.stdout_drained-and$Completion.stderr_drained
  }
  function Invoke-NativeRuntimeCommand {
    param([string[]]$Arguments,[string]$OperationId,[ref]$Stopped)
    if($bank.PSObject.Properties['source_claim_process']-and$bank.source_claim_process.HasExited){throw 'Store source claim holder exited before native use.'}
    $operation=@{operation_id=$OperationId;observation=@{exit_confirmed=$false;returncode=$null}}
    if($null-ne$NativeOperationObservations){$NativeOperationObservations.Add($operation)}
    $Stopped.Value=$false
    if($null-ne$InvokeNativeOperation){
      try{
        $observed=&$InvokeNativeOperation -ArgumentList $Arguments -OperationId $OperationId
        $operation.observation=$observed.observation
        $operation.managed_process_completion=$observed.managed_process_completion
        $completion=$observed.managed_process_completion
        $Stopped.Value=Test-NativeRuntimeWriterCompletion $completion $operation.observation
        if(-not$Stopped.Value){throw 'Native runtime operation has no confirmed owned writer completion.'}
      }catch{
        if($_.Exception.Data.Contains('native_operation_observation')){
          $observed=$_.Exception.Data['native_operation_observation']
          $operation.observation=$observed.observation
          $operation.managed_process_completion=$observed.managed_process_completion
          $completion=$observed.managed_process_completion
          $Stopped.Value=Test-NativeRuntimeWriterCompletion $completion $operation.observation
        }
        throw
      }
    }else{
      &$SimionExe @Arguments|Out-Host
      $operation.observation.exit_confirmed=$true;$operation.observation.returncode=[int]$LASTEXITCODE
      # The original direct-call API has only synchronous root evidence.
      # Managed consumers supply the strict owned-process callback above.
      $Stopped.Value=$true
    }
    if(-not$operation.observation.exit_confirmed-or$operation.observation.returncode-ne0){
      throw "Native runtime operation failed: $OperationId"
    }
  }
  try {
    if($bank.PSObject.Properties['source_claim_process']-and$bank.source_claim_process.HasExited){throw 'Store source claim holder exited before copy.'}
    $privateRaw=New-ShortPaCopy -Source (Join-Path $sourceDirectory ([string]$bank.raw.name)) `
      -Destination (Join-Path $destination ($FamilyPrefix+'.pa#')) `
      -ExpectedBytes ([int64]$bank.raw.bytes) -ExpectedSha256 ([string]$bank.raw.sha256)
    $ResourceLease=Update-HostResourceStage -Lease $ResourceLease -Stage pa_refine `
      -Budget (Get-HostResourceBudget -Role SIMION -Stage pa_refine) -RetainedMemoryBytes 0
    Invoke-NativeRuntimeCommand -Arguments @('--nogui','--noprompt','lua',(Join-Path $PSScriptRoot 'assemble_native_fast_adjust_family.lua'),
      '--controller',$privateRaw,$controller,[string]$ExpectedResponseIds.Count) -OperationId ($FamilyPrefix+'.controller') -Stopped ([ref]$nativeWritesStopped)
    $ResourceLease=Update-HostResourceStage -Lease $ResourceLease -Stage prepare `
      -Budget (Get-HostResourceBudget -Role SIMION -Stage prepare) -RetainedMemoryBytes 0
    Remove-ShortPaCopy -Path $privateRaw;$privateRaw=$null
    foreach($record in @($bank.responses)){
      if($bank.PSObject.Properties['source_claim_process']-and$bank.source_claim_process.HasExited){throw 'Store source claim holder exited before copy.'}
      $privateResponse=New-ShortPaCopy -Source (Join-Path $sourceDirectory ([string]$record.name)) `
        -Destination (Join-Path $destination ($FamilyPrefix+'_source_response.pa')) `
        -ExpectedBytes ([int64]$record.bytes) -ExpectedSha256 ([string]$record.sha256) -GuardDestinationReadOnly
      $native=Join-Path $destination ($FamilyPrefix+'.pa'+[int]$record.response_id)
      Invoke-NativeRuntimeCommand -Arguments @('--nogui','--noprompt','lua',(Join-Path $PSScriptRoot 'assemble_native_fast_adjust_family.lua'),
        '--append',$privateResponse,$native) -OperationId ($FamilyPrefix+'.response.'+$record.response_id) -Stopped ([ref]$nativeWritesStopped)
      if($null-ne$GetResponseVerificationArguments){
        $verificationArguments=@(&$GetResponseVerificationArguments -FamilyStem (Join-Path $destination $FamilyPrefix) `
          -StandalonePath $privateResponse -ResponseId ([int]$record.response_id))
        Invoke-NativeRuntimeCommand -Arguments $verificationArguments `
          -OperationId ($FamilyPrefix+'.verify.response.'+$record.response_id) -Stopped ([ref]$nativeWritesStopped)
      }
      Remove-ShortPaCopy -Path $privateResponse;$privateResponse=$null
    }
    return [pscustomobject]@{
      controller_path=$controller;resource_lease=$ResourceLease
      receipt=[ordered]@{schema_version=1;role=$ReceiptRole;status='prepared';run_id=$RunId;
        cache_key=[string]$bank.cache_key;generation_sha256=$bank.generation_sha256;
        generation_directory=$(if($transactionSource){$null}else{$sourceDirectory});
        source_transaction=$bank.source_transaction;
        verified_response_ids=@(if($null-ne$GetResponseVerificationArguments){$ExpectedResponseIds});
        response_ids=@($ExpectedResponseIds);source_responses=@($bank.responses);source_raw=$bank.raw;controller_path=$controller;
        response_refine_performed=$false;controller_refine='solutions={0}';published_native_members_opened=$false}
    }
  } finally {
    if($nativeWritesStopped){
      if($null-ne$privateResponse){Remove-ShortPaCopy -Path $privateResponse}
      if($null-ne$privateRaw){Remove-ShortPaCopy -Path $privateRaw}
    }
  }
  } finally { Close-NativeFastAdjustRuntimeSource -Source $bank }
}
