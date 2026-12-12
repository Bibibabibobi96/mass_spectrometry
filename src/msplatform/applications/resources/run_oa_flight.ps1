param(
  [Parameter(Mandatory)][string]$ExecutionRequestPath,
  [Parameter(Mandatory)][string]$RuntimeReceiptPath,
  [Parameter(Mandatory)][string]$StoreCapacitySessionPath,
  [Parameter(Mandatory)][string]$PythonExe,
  [Parameter(Mandatory)][string]$RepositoryRoot
)
Set-StrictMode -Version Latest
$ErrorActionPreference='Stop'
$executionResources = Join-Path $RepositoryRoot 'src/msplatform/execution/resources'
. (Join-Path $executionResources 'workspace_paths.ps1')
if(-not$env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON){throw 'Managed flight requires its explicit host context.'}
$hostContext=$env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON|ConvertFrom-Json -AsHashtable -Depth 20
if(-not[IO.Path]::GetFullPath([string]$hostContext.python_executable).Equals([IO.Path]::GetFullPath($PythonExe),[StringComparison]::OrdinalIgnoreCase)){
  throw 'Flight Python differs from the managed host context.'
}
. (Join-Path $executionResources 'host_execution_lease.ps1') -HostContext $hostContext
. (Join-Path $executionResources 'run_artifact_support.ps1')
. (Join-Path $executionResources 'resource_process_support.ps1')
. (Join-Path $RepositoryRoot 'src/msplatform/adapters/simion/resources/short_pa_path_support.ps1')
$request=Get-Content -LiteralPath $ExecutionRequestPath -Raw|ConvertFrom-Json -Depth 50
$runtime=Get-Content -LiteralPath $RuntimeReceiptPath -Raw|ConvertFrom-Json -Depth 80
$recordedRuntime=$request.PSObject.Properties.Name-contains'source_runtime'
if($recordedRuntime){
  $sourceKeys=@($request.source_runtime.PSObject.Properties.Name|Sort-Object)
  if(($sourceKeys-join',')-ne'manifest,receipt'-or
     -not[IO.Path]::GetFullPath([string]$request.source_runtime.receipt.path).Equals(
       [IO.Path]::GetFullPath($RuntimeReceiptPath),[StringComparison]::OrdinalIgnoreCase)){
    throw 'Recorded flight requires its exact explicit source manifest and runtime receipt.'
  }
}
if($request.schema_version-ne2-or$request.role-ne'oatof_managed_flight_request'-or
  $runtime.schema_version-ne1-or$runtime.role-ne'oatof_simion_private_runtime'-or$runtime.status-ne'verified'-or
  (-not$recordedRuntime-and$request.run_id-ne$runtime.run_id)-or$request.context_sha256-ne$runtime.context_sha256-or
  -not$runtime.canonical_iob_verified-or-not$runtime.execution_alias_removed-or$runtime.published_native_members_opened){
  throw 'Flight request does not bind a verified private runtime.'
}
if(@($runtime.components|Where-Object{$_.source-eq'private_pending_standalone_responses'}).Count-gt0){
  throw 'Pending private PA generation must be published before flight.'
}
$runtimeDirectory=[IO.Path]::GetFullPath([string]$runtime.output_directory)
$runRoot=[IO.Path]::GetFullPath((Split-Path -Parent -Path $runtimeDirectory))
if(-not$env:MASS_SPECTROMETRY_RUN_DIRECTORY-or-not$env:MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY){
  throw 'Flight requires its declared canonical and execution run context.'
}
$canonicalRun=[IO.Path]::GetFullPath($env:MASS_SPECTROMETRY_RUN_DIRECTORY)
$executionRun=[IO.Path]::GetFullPath($env:MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY)
if($recordedRuntime){$runRoot=$canonicalRun}
if(-not$canonicalRun.Equals($runRoot,[StringComparison]::OrdinalIgnoreCase)){
  throw 'Flight run context differs from its private runtime owner.'
}
if(-not$executionRun.Equals($canonicalRun,[StringComparison]::OrdinalIgnoreCase)){
  $runAlias=Get-Item -LiteralPath $executionRun -Force
  if($runAlias.LinkType-ne'Junction'-or
     -not[IO.Path]::GetFullPath([string]@($runAlias.Target)[0]).Equals($canonicalRun,[StringComparison]::OrdinalIgnoreCase)){
    throw 'Flight execution alias differs from the declared canonical run.'
  }
}
$absoluteArguments=@($request.argv|Where-Object{[IO.Path]::IsPathFullyQualified([string]$_)})
$paths=@([string]$request.cwd,[string]$runtime.iob.path,[string]$request.stdout,
  [string]$request.stderr,[string]$request.result_receipt)+$absoluteArguments
$persistent=Project-RunPath -Paths $paths -ArtifactRunDir $executionRun -RunDir $canonicalRun -Python $PythonExe
$expectedCwd=if($recordedRuntime){Join-Path $runRoot 'simion'}else{$runtimeDirectory}
if(-not(Test-Path -LiteralPath $expectedCwd -PathType Container)-or
  [IO.Path]::GetFullPath($persistent[0])-ne[IO.Path]::GetFullPath($expectedCwd)-or
  -not(@($request.argv)-contains'fly')-or
  @($persistent|Select-Object -Skip 5|Where-Object{[string]$_-eq[string]$persistent[1]}).Count-ne1){
  throw 'Flight command must consume its exact verified workbench in its own directory.'
}
$storeSession=Get-Content -LiteralPath $StoreCapacitySessionPath -Raw|ConvertFrom-Json -Depth 80
if($storeSession.role-ne'store_native_stage_capacity'-or$storeSession.status-ne'active'-or
  -not $runRoot.StartsWith(([IO.Path]::GetFullPath([string]$storeSession.artifact_root)+[IO.Path]::DirectorySeparatorChar),[StringComparison]::OrdinalIgnoreCase)){
  throw 'Flight requires the active Store stage protecting its exact run.'
}
$names=@('stdout','stderr','result_receipt')
for($index=0;$index-lt$names.Count;$index++){
  $path=[IO.Path]::GetFullPath($persistent[$index+2])
  if(-not$path.StartsWith(($runRoot+[IO.Path]::DirectorySeparatorChar),[StringComparison]::OrdinalIgnoreCase)-or
    (Test-Path -LiteralPath $path)){throw "Flight output is not a fresh run-owned path: $($names[$index])"}
}
if(-not[string]::Equals((Get-FileHash -LiteralPath ([string]$request.executable) -Algorithm SHA256).Hash,
  [string]$runtime.simion_executable_sha256,[StringComparison]::OrdinalIgnoreCase)){
  throw 'Flight executable differs from the frozen build identity.'
}
$lease=$null;$workerCompletion=$null;$hostRelease=$null;$failure=$null
$guards=[Collections.Generic.List[string]]::new()
$operationsStopped=$true
$result=[ordered]@{
  schema_version=2;role='oatof_managed_flight_process_result';run_id=$request.run_id;case_id=$request.case_id;
  mode=$request.mode;context_sha256=$request.context_sha256;native_returncode=$null;
  native_peak_working_set_bytes=$null;native_elapsed_seconds=$null;native_exit_confirmed=$false;
  managed_process_completion=$null;host_release=$null;exception=$null
}
try{
  $lease=Enter-HostExecutionLease -Role SIMION -Stage flight -RunId ([string]$request.run_id)
  $records=@($runtime.files)+@($runtime.iob)
  if($recordedRuntime){$records+=@($request.source_runtime.manifest,$request.source_runtime.receipt)}
  foreach($component in $runtime.components){
    if($component.source-ne'published_standalone_responses'){continue}
    $asset=$component.asset
    foreach($record in @($asset.source_raw)+@($asset.source_responses)){
      $records+=@{path=(Join-Path ([string]$asset.generation_directory) ([string]$record.name));bytes=$record.bytes;sha256=$record.sha256}
    }
  }
  $seen=[Collections.Generic.HashSet[string]]::new([StringComparer]::OrdinalIgnoreCase)
  foreach($record in $records){
    $path=[IO.Path]::GetFullPath([string]$record.path)
    if(-not$seen.Add($path)){throw 'Private runtime inventory contains a duplicate guarded path.'}
    $guard=Protect-ImmutablePaSource -Source $path -ExpectedBytes ([int64]$record.bytes) -ExpectedSha256 ([string]$record.sha256)
    if(-not$guard.already_protected){$guards.Add($path)}
  }
  # SIMION is launched directly. The inner observer waits that native process
  # and measures its root working set; the public outer wait owns the actual
  # Python worker and drains its logs. Neither receipt claims arbitrary forks.
  $code=@'
from msplatform.execution.host_resource_python import await_managed_process_start
await_managed_process_start()
import json,sys,time
from pathlib import Path
from contextlib import ExitStack,contextmanager
from msplatform.execution.process_observation import run_observed_process
from msplatform.execution.recorded_file_removal import write_json_atomic
request=json.loads(Path(sys.argv[1]).read_text(encoding='utf-8-sig'))
result=json.loads(sys.argv[2]);started=time.perf_counter();exit_code=1
@contextmanager
def held_recorded_runtime():
    if 'source_runtime' not in request:
        yield
        return
    from msplatform.storage.store import ArtifactStore
    from msplatform.execution.native_source_guard import guard_ready_store_evidence,guard_stopped_store_evidence
    from msplatform.io.manifest_records import record_path
    from msplatform.io.file_identity import guarded_file_identity
    source=request['source_runtime'];store=ArtifactStore(Path(sys.argv[3]))
    current=Path(sys.argv[4]).resolve(strict=True)
    with ExitStack() as held:
        manifest,hold=held.enter_context(guard_ready_store_evidence(store,source['manifest']))
        root=record_path(source['manifest']).resolve(strict=True).parent
        own=json.loads((current/'run_config.json').read_text(encoding='utf-8-sig'))
        if root==current or manifest.get('project')!=own.get('project') or manifest.get('mode')!=own.get('mode'):
            raise ValueError('Recorded runtime belongs to an unrelated Stage')
        if 'radial_native_source' in manifest:
            original=manifest['radial_native_source'];bound=manifest.get('inputs',{}).get('source_native_manifest')
            if not isinstance(bound,dict) or any(original.get(key)!=bound.get(key) for key in ('path','bytes','sha256')):
                raise ValueError('Recorded analysis does not bind its exact native origin')
            summaries=[row for row in manifest['outputs'] if record_path(row).resolve()==root/'results/radial_reused_result.json']
            if len(summaries)!=1:raise ValueError('Recorded analysis lacks its bound observation')
            hold(summaries);observation=json.loads(record_path(summaries[0]).read_text(encoding='utf-8-sig'))
            if observation.get('analysis_scope')!='recorded_whole_unit_reanalysis' or observation.get('native_fly_count')!=0 or observation.get('mode')!='actual':
                raise ValueError('Recorded analysis cannot claim a new native solve')
            original_path=record_path(original).resolve(strict=True)
            held.enter_context(guarded_file_identity(original_path,expected_bytes=original['bytes'],expected_sha256=original['sha256']))
            original_status=json.loads(original_path.read_text(encoding='utf-8-sig')).get('status')
            if original_status not in {'success','failed','interrupted'}:raise ValueError('Recorded native origin is not stopped')
            guard=guard_ready_store_evidence if original_status=='success' else guard_stopped_store_evidence
            manifest,hold=held.enter_context(guard(store,original));root=original_path.parent
            if ('radial_native_source' in manifest or manifest.get('project')!=own.get('project') or manifest.get('mode')!=own.get('mode')
                    or observation.get('source_execution_status')!=original_status):
                raise ValueError('Recorded native origin differs from its ready analysis')
        def member(path,expected=None):
            path=Path(path).resolve(strict=True)
            rows=[row for row in manifest['outputs'] if record_path(row).resolve()==path]
            if len(rows)!=1:raise ValueError('Recorded native member is not uniquely bound by its source Stage')
            hold(rows)
            if expected is not None and any(str(rows[0].get(key)).upper()!=str(expected.get(key)).upper() for key in ('bytes','sha256')):
                raise ValueError('Recorded native member byte identity differs')
        receipt=record_path(source['receipt']).resolve(strict=True)
        if receipt!=root/'results/simion_runtime_published_receipt.json' or receipt!=Path(sys.argv[5]).resolve():
            raise ValueError('Recorded runtime receipt path conflicts with its source')
        member(receipt,source['receipt'])
        runtime=json.loads(receipt.read_text(encoding='utf-8-sig'))
        if runtime.get('run_id')!=manifest.get('run_id') or Path(runtime['output_directory']).resolve()!=root/'simion':
            raise ValueError('Recorded runtime has a different native owner')
        source_request=json.loads(record_path(manifest['inputs']['execution_request']).read_text(encoding='utf-8-sig'))
        if source_request['payload']['case_id']!=request['case_id']:
            raise ValueError('Recorded runtime case differs')
        for flag,key in (('--default-num-particles','particle_count'),('--trajectory-quality','trajectory_quality')):
            if request['argv'].count(flag)!=1 or int(request['argv'][request['argv'].index(flag)+1])!=source_request['payload'][key]:
                raise ValueError('Recorded flight changes its original source or numerical profile')
        iob=Path(runtime['iob']['path']).resolve(strict=True)
        if Path(request['argv'][-1]).resolve()!=iob or Path(request['cwd']).resolve()!=current/'simion':
            raise ValueError('Recorded flight must read its original IOB from a current private cwd')
        member(iob,runtime['iob'])
        if request['argv'].count('--particles')!=1:raise ValueError('Recorded source particles are ambiguous')
        ion=Path(request['argv'][request['argv'].index('--particles')+1]).resolve(strict=True)
        expected_ion=root/'simion'/('oatof_comsol_524amu_gaussian_N'+str(source_request['payload']['particle_count'])+'.ion')
        if ion!=expected_ion:raise ValueError('Recorded flight changes its original particle release')
        member(ion)
        for name in ('oatof_ideal_grounded.lua','oatof_resolved.lua','oatof_ideal_grounded.fly2','oatof_ideal_grounded.con'):
            member(root/'simion'/name)
        for record in runtime['files']:member(record['path'],record)
        for component in runtime['components']:
            if component.get('source')!='published_standalone_responses':continue
            asset=component['asset'];generation=Path(asset['generation_directory']).resolve(strict=True)
            parts=generation.relative_to(store.root).parts
            if len(parts)!=5 or parts[:2]!=('assets','simion_pa_family') or parts[4]!='generation':
                raise ValueError('Recorded PA family has no exact Store owner')
            asset_id=store.asset_id_at_path(Path(*parts[:4]))
            if asset_id is None:raise ValueError('Recorded PA family has no exact Store owner')
            asset_root=held.enter_context(store.claim_verified(asset_id))
            if (asset_root/'generation').resolve()!=generation:raise ValueError('Recorded PA family claim differs')
            for record in [asset['source_raw'],*asset['source_responses']]:
                held.enter_context(guarded_file_identity(generation/record['name'],expected_bytes=record['bytes'],expected_sha256=record['sha256']))
        yield
try:
    with held_recorded_runtime():
        process,peak=run_observed_process([request['executable'],*request['argv']],cwd=Path(request['cwd']),
        stdout=Path(request['stdout']),stderr=Path(request['stderr']),warning_seconds=request['warning_seconds'])
        result.update(native_returncode=process.returncode,native_peak_working_set_bytes=peak,native_exit_confirmed=True)
        exit_code=0 if process.returncode==0 else 1
except BaseException as error:
    result.update(native_returncode=getattr(error,'observed_process_returncode',None),
        native_exit_confirmed=getattr(error,'observed_process_exit_confirmed',False),exception=f'{type(error).__name__}: {error}')
finally:
    result['native_elapsed_seconds']=time.perf_counter()-started
    write_json_atomic(Path(request['result_receipt']),result)
raise SystemExit(exit_code)
'@
  $operationsStopped=$false
  $workerCompletion=Invoke-RepositoryManagedPythonProcess -Python $PythonExe `
    -ArgumentList @('-B','-c',$code,$ExecutionRequestPath,($result|ConvertTo-Json -Depth 20 -Compress),([string]$storeSession.artifact_root),$canonicalRun,$RuntimeReceiptPath) `
    -WorkingDirectory $RepositoryRoot -StandardOutputPath ([string]$request.result_receipt+'.helper.stdout.log') `
    -StandardErrorPath ([string]$request.result_receipt+'.helper.stderr.log')
  $result=Get-Content -LiteralPath ([string]$request.result_receipt) -Raw|ConvertFrom-Json -AsHashtable -Depth 50
  $operationsStopped=$workerCompletion.ownership_confirmed-and$workerCompletion.worker_exit_confirmed-and
    $workerCompletion.launcher_exit_confirmed-and$workerCompletion.stdout_drained-and$workerCompletion.stderr_drained-and
    $result.native_exit_confirmed
  if(-not$operationsStopped){throw 'Flight helper and native completion are not confirmed.'}
  if($workerCompletion.exit_code-ne0-or$result.native_returncode-ne0){
    throw "Native flight failed: returncode=$($result.native_returncode) exception=$($result.exception)"
  }
}catch{
  $failure=$_
  if($_.Exception.Data.Contains('managed_python_completion')){
    $workerCompletion=$_.Exception.Data['managed_python_completion']
  }
  throw
}finally{
  # FileShare guards last only as long as this owner. Unknown native completion
  # remains a failed, unpublishable run; it is not a durable file-lock promise.
  if(Test-Path -LiteralPath ([string]$request.result_receipt)){
    try{$result=Get-Content -LiteralPath ([string]$request.result_receipt) -Raw|ConvertFrom-Json -AsHashtable -Depth 50}
    catch{if($null-eq$failure){$failure=$_}}
  }
  if($null-ne$workerCompletion){
    $operationsStopped=$workerCompletion.ownership_confirmed-and$workerCompletion.worker_exit_confirmed-and
      $workerCompletion.launcher_exit_confirmed-and$workerCompletion.stdout_drained-and$workerCompletion.stderr_drained-and
      $result.native_exit_confirmed
  }
  if($operationsStopped){
    foreach($path in $guards){
      try{$null=Unprotect-ImmutablePaSource -Source $path}
      catch{if($null-eq$failure){$failure=$_}else{Write-Warning "PA guard validation failed after original error: $_"}}
    }
  }
  if($null-ne$lease){
    $hostRelease=@{inherited=[bool]$lease.inherited;token=[string]$lease.token;result=$null;error=$null}
    try{$hostRelease.result=Exit-HostResourceStage -Lease $lease -PassThru}
    catch{$hostRelease.error=$_.Exception.Message;if($null-eq$failure){$failure=$_}else{Write-Warning "Flight resource release failed after original error: $_"}}
  }
  $result.managed_process_completion=$workerCompletion;$result.host_release=$hostRelease
  if($null-ne$failure){$result.exception=$failure.Exception.Message}
  try{
    Write-RunJson -Path ([string]$request.result_receipt) -Value $result -Depth 80 -Atomic
  }catch{if($null-eq$failure){$failure=$_}else{Write-Warning "Flight receipt publication failed after original error: $_"}}
  if($null-ne$failure){throw $failure}
}
