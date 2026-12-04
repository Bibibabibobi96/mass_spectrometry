Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
. (Join-Path $PSScriptRoot 'short_pa_path_support.ps1')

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
    [Parameter(Mandatory)][scriptblock]$ClaimSource,
    [Parameter(Mandatory)][scriptblock]$ReleaseSource,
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
  $bank=& $ClaimSource $sourceArguments
  try {
  if($null-eq$bank-or-not$bank.PSObject.Properties['source_claim_process']-or$bank.source_claim_process.HasExited){
    throw 'Fast Adjust assembly requires a live source claim holder.'
  }
  $destination=[IO.Path]::GetFullPath($DestinationDirectory)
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
  } finally { & $ReleaseSource $bank }
}
