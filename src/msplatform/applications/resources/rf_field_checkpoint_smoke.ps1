param([Parameter(Mandatory)][string]$RequestPath)
$ErrorActionPreference='Stop'
Set-StrictMode -Version Latest
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
$OutputEncoding=[Text.UTF8Encoding]::new($false)
$request=Get-Content -LiteralPath $RequestPath -Raw|ConvertFrom-Json -AsHashtable
$Repo=[string]$request.repository_root
$LayoutTemplateReference=[string]$request.layout_reference_path
$LayoutStoreRoot=[string]$request.artifact_store_root
if([string]::IsNullOrWhiteSpace($LayoutTemplateReference)-or[string]::IsNullOrWhiteSpace($LayoutStoreRoot)){throw 'Explicit current layout reference and Store root are required.'}
$Python=[string]$request.python
$SimionExe=[string]$request.simion_executable
$Evidence=[string]$request.evidence
. (Join-Path $request.resource_root 'simion_field_checkpoint_support.ps1')
. (Join-Path $PSScriptRoot 'rf_simion_run_inputs.ps1')
. (Join-Path $request.resource_root 'simion_execution.ps1')
$run=[string]$request.run_directory
$working=[string]$request.working_directory
$solver=Join-Path $run 'simion';$nativeSolver=Join-Path $working 'simion';$inputDir=Join-Path $run 'inputs'
$resultDir=Join-Path $run 'results';$logDir=Join-Path $run 'logs'
New-Item -ItemType Directory -Force -Path $solver,$inputDir,$resultDir,$logDir|Out-Null
$operations=[Collections.Generic.List[object]]::new()
$guard=$null;$sourceAlias=$null
function Invoke-FixtureNative([string]$Name,[string[]]$Arguments,[hashtable]$Environment=@{}){
 $null=Invoke-RfSimionPreparationProcess -Name $Name -SimionExe $SimionExe -ArgumentList $Arguments `
  -RunDirectory $nativeSolver -RunDir $run -Stdout (Join-Path $logDir ($Name+'.log')) `
  -Stderr (Join-Path $logDir ($Name+'.stderr.log')) -NativeOperations $operations -Environment $Environment
}
function Inspect-FixtureIob([string]$Iob){
 $expected=Join-Path $inputDir 'toy_iob_expected.lua'
 [IO.File]::WriteAllText($expected,'return {expected_pa_nx=9,expected_pa_ny=9,expected_pa_nz=9,expected_pa_cell_mm=1}',[Text.Encoding]::ASCII)
 $inspector=Join-Path $inputDir 'inspect_builtin_quad_reference.lua'
 Copy-VerifiedRunInput -Source (Join-Path $request.resource_root 'inspect_builtin_quad_reference.lua') -Destination $inspector|Out-Null
 $config=Get-Content (Join-Path $run 'run_config.json') -Raw|ConvertFrom-Json -AsHashtable
 $config.inputs.toy_iob_expected=$expected;$config.inputs.iob_inspector=$inspector
 Write-RunJson -Path (Join-Path $run 'run_config.json') -Value $config -Depth 20
 $environment=@{MULTIPOLE_SIMION_RUN_CONFIG_LUA=(Join-Path $working 'inputs/toy_iob_expected.lua');RFQUAD_SIMION_REFERENCE_IOB=$Iob;
  RFQUAD_SIMION_REFERENCE_REPORT=(Join-Path $working 'results/iob_readback.txt')}
 Invoke-FixtureNative inspect_runtime_iob @('--nogui','--noprompt','lua',(Join-Path $working 'inputs/inspect_builtin_quad_reference.lua')) $environment
}
function Save-FixtureFacts{
 Write-RunJson -Path (Join-Path $resultDir 'native_operations.json') -Value @($operations|ForEach-Object{$_}) -Depth 30
}
try{
 if($request.role-eq'producer'){
  $template=Copy-RegisteredMultipoleSimionLayout -Python $Python -ReferencePath $LayoutTemplateReference -StoreRoot $LayoutStoreRoot -TemplateDirectory (Join-Path $inputDir 'layout_template')
  $gem=Join-Path $solver 'quad_monolithic.gem'
  [IO.File]::WriteAllText($gem,@'
pa_define(9,9,9,planar,non-mirrored,electrostatic,1,surface=fractional)
e(1) { within { box3d(0,0,0,0.8,8,8) } }
e(2) { within { box3d(7.2,0,0,8,8,8) } }
'@,[Text.Encoding]::ASCII)
  $program=Join-Path $inputDir 'toy_program.lua'
  [IO.File]::WriteAllText($program,@'
simion.workbench_program()
function segment.initialize() print('CHECKPOINT_PARTICLE_STARTED id='..ion_number) end
function segment.tstep_adjust() ion_time_step=math.min(ion_time_step,0.01) end
function segment.other_actions() if ion_time_of_flight >= 0.1 then ion_splat=-1 end end
function segment.terminate() print('CHECKPOINT_PARTICLE_TERMINAL id='..ion_number..' tof_us='..ion_time_of_flight) end
'@,[Text.Encoding]::ASCII)
  $fly=Join-Path $inputDir 'toy_particles.fly2'
  Copy-VerifiedRunInput -Source (Join-Path $Evidence 'toy_particles.fly2') -Destination $fly|Out-Null
  $builder=Join-Path $inputDir 'build_simion_runtime_iob.lua'
  Copy-VerifiedRunInput -Source (Join-Path $request.resource_root 'build_simion_runtime_iob.lua') -Destination $builder|Out-Null
  Copy-VerifiedRunInput -Source $PSCommandPath -Destination (Join-Path $inputDir 'native_fixture.ps1')|Out-Null
  $identityPath=Join-Path $inputDir 'simion_field_identity.json'
  $argv=Get-RfSimionPaBasisArguments
  $identity=New-RfSimionFieldIdentity -GemPath $gem -SimionExe $SimionExe -Grid @(9,9,9) -CellMm @(1,1,1) -ResponseIds @(1,2) -Gem2PaArguments $argv.gem2pa -RefineArguments $argv.refine
  Write-RunJson -Path $identityPath -Value $identity -Depth 20
  $config=Get-Content (Join-Path $run 'run_config.json') -Raw|ConvertFrom-Json -AsHashtable
  $config.inputs.simion_field_identity=$identityPath;$config.inputs.simion_layout_template_iob=$template.iob;$config.inputs.simion_layout_template_con=$template.con
  $config.inputs.toy_program=$program;$config.inputs.toy_particles=$fly;$config.inputs.builder=$builder;$config.inputs.harness=(Join-Path $inputDir 'native_fixture.ps1')
  $config.parameters=@{particle_count=1;exploration=$true;qualification_passed=$false;native_grid=@(9,9,9);cell_mm=@(1,1,1);surface='fractional'}
  Write-RunJson -Path (Join-Path $run 'run_config.json') -Value $config -Depth 20
  Initialize-RfSimionPaBasis -SimionExe $SimionExe -RunDirectory $nativeSolver -NativeOperations $operations
  $iob=Join-Path $solver 'quad_monolithic.iob'
  $nativeIob=Join-Path $nativeSolver 'quad_monolithic.iob'
  Write-RfSimionFieldCheckpoint -RunDirectory $run -IdentityPath $identityPath -IobPath $iob -NativeOperations $operations -Python $Python -RepoRoot $Repo|Out-Null
  Copy-VerifiedRunInput -Source $template.iob -Destination $iob|Out-Null
  Copy-VerifiedRunInput -Source $template.con -Destination (Join-Path $solver 'quad_monolithic.con')|Out-Null
  Invoke-FixtureNative build_runtime_iob @('--nogui','--noprompt','lua',(Join-Path $working 'inputs/build_simion_runtime_iob.lua'),$nativeIob,(Join-Path $working 'inputs/toy_program.lua'),(Join-Path $working 'inputs/toy_particles.fly2'),(Join-Path $nativeSolver 'quad_monolithic.pa0'))
  Inspect-FixtureIob $nativeIob
  Write-RfSimionFieldCheckpoint -RunDirectory $run -IdentityPath $identityPath -IobPath $iob -NativeOperations $operations -Python $Python -RepoRoot $Repo|Out-Null
  if(@($operations|Where-Object operation_id -eq refine).Count-ne1){throw 'Producer did not perform exactly one Refine.'}
  $summary=@{schema_version=1;role='rf_native_field_checkpoint_smoke';status='success';stage='producer_complete';refine_count=1;particle_count=1;exploration=$true;scientific_qualification=$false;native_fly_executed=$false;native_evidence='actual_simion_processes'}
 }else{
  $parentManifest=[string]$request.producer_manifest
  $producer=Split-Path -Parent $parentManifest
  $parentBytes=[IO.File]::ReadAllBytes($parentManifest)
  $parentPublished=Get-Content -LiteralPath $parentManifest -Raw|ConvertFrom-Json
  $producerIdentity=[string]$parentPublished.inputs.simion_field_identity.path
  $producerProgram=[string]$parentPublished.inputs.toy_program.path
  $templateIob=[string]$parentPublished.inputs.simion_layout_template_iob.path
  $templateCon=[string]$parentPublished.inputs.simion_layout_template_con.path
  $plan=Read-RfSimionFieldCheckpoint -SourceRunPath $producer -IdentityPath $producerIdentity -ProgramSourcePath $producerProgram -TemplateIobPath $templateIob -TemplateConPath $templateCon -Python $Python -RepoRoot $Repo
  $guard=Protect-RfSimionFieldCheckpoint -Checkpoint $plan -ExistingProtectedRuns @($producer)
  if($guard.pa_records.Count-ne5){throw 'Original fractional family inventory differs.'}
  foreach($record in $guard.pa_records){
   $blocked=$false;try{$writer=[IO.File]::Open($record.path,'Open','Write','ReadWrite');$writer.Dispose()}catch{$blocked=$true}
   if(-not$blocked){throw 'Producer PA remained writable during consumption.'}
  }
  $config=Get-Content (Join-Path $run 'run_config.json') -Raw|ConvertFrom-Json -AsHashtable
  $checkpointInput=Join-Path $inputDir 'simion_field_checkpoint.json';$producerManifestInput=Join-Path $inputDir 'simion_field_producer_manifest.json';$identityInput=Join-Path $inputDir 'simion_field_identity.json'
  Copy-VerifiedRunInput -Source $plan.checkpoint_path -Destination $checkpointInput|Out-Null
  Copy-VerifiedRunInput -Source $plan.producer_manifest -Destination $producerManifestInput|Out-Null
  Copy-VerifiedRunInput -Source $producerIdentity -Destination $identityInput|Out-Null
  $config.inputs.simion_field_checkpoint=$checkpointInput;$config.inputs.simion_field_producer_manifest=$producerManifestInput;$config.inputs.simion_field_identity=$identityInput
  $config.parameters=@{particle_count=1;exploration=$true;qualification_passed=$false;source_run=$producer;refine_count=0}
  Write-RunJson -Path (Join-Path $run 'run_config.json') -Value $config -Depth 20
  $activeIob=Join-Path $solver 'quad_monolithic.iob'
  $nativeActiveIob=Join-Path $nativeSolver 'quad_monolithic.iob'
  $layout=Copy-RegisteredMultipoleSimionLayout -Python $Python -ReferencePath $LayoutTemplateReference -StoreRoot $LayoutStoreRoot -TemplateDirectory (Join-Path $inputDir 'layout_template')
  if((Get-FileHash -LiteralPath $layout.iob -Algorithm SHA256).Hash-ne$parentPublished.inputs.simion_layout_template_iob.sha256-or
     (Get-FileHash -LiteralPath $layout.con -Algorithm SHA256).Hash-ne$parentPublished.inputs.simion_layout_template_con.sha256){throw 'Native fixture template differs from its declared producer.'}
  Copy-VerifiedRunInput -Source $templateIob -Destination $activeIob|Out-Null
  Copy-VerifiedRunInput -Source $templateCon -Destination ([IO.Path]::ChangeExtension($activeIob,'.con'))|Out-Null
  $builder=Join-Path $inputDir 'build_simion_runtime_iob.lua'
  Copy-VerifiedRunInput -Source (Join-Path $request.resource_root 'build_simion_runtime_iob.lua') -Destination $builder|Out-Null
  $config.inputs.iob_builder=$builder;$config.inputs.template_seed_pa0=$layout.placeholder_pa0
  $config.inputs.template_seed_registration=$layout.registration_manifest
  $sourceFly=Join-Path $inputDir 'consumer_particles.fly2'
  Copy-VerifiedRunInput -Source (Join-Path $Evidence 'toy_particles.fly2') -Destination $sourceFly|Out-Null
  $config.inputs.consumer_particles=$sourceFly
  $buildProgram=Join-Path $inputDir 'producer_program.lua'
  Copy-VerifiedRunInput -Source $producerProgram -Destination $buildProgram|Out-Null
  $config.inputs.producer_program=$buildProgram
  Write-RunJson -Path (Join-Path $run 'run_config.json') -Value $config -Depth 20
  $seed=New-RfSimionLayoutSeedCompanion -IobPath $activeIob -SeedPaPath $layout.placeholder_pa0
  $sourceAlias=New-RunExecutionAlias -TargetDirectory $producer -ExecutionRoot (Join-Path $Evidence 'source_aliases')
  $nativeController=Join-Path $sourceAlias.execution_alias 'simion/quad_monolithic.pa0'
  Invoke-FixtureNative build_runtime_iob @('--nogui','--noprompt','lua',(Join-Path $working 'inputs/build_simion_runtime_iob.lua'),$nativeActiveIob,(Join-Path $working 'inputs/producer_program.lua'),(Join-Path $working 'inputs/consumer_particles.fly2'),$nativeController)
  $build=@($operations|Where-Object operation_id -eq build_runtime_iob)[-1]
  Remove-RfSimionLayoutSeedCompanion -Companion $seed -BuildObservation $build.observation
  Inspect-FixtureIob $nativeActiveIob
  $probe=Join-Path $inputDir 'probe_source.lua'
  [IO.File]::WriteAllText($probe,@'
simion.command('"'..assert(os.getenv('CHECKPOINT_IOB'))..'"')
local instance=assert(simion.wb.instances[1])
assert(not instance.pa:electrode(4,4,4),'toy source is in electrode')
local x,y,z=instance:pa_to_wb_coords(4,4,4)
local b=simion.wb.bounds
print(string.format('WB_BOUNDS=%.17g,%.17g,%.17g,%.17g,%.17g,%.17g',b.xl,b.yl,b.zl,b.xr,b.yr,b.zr))
assert(x>b.xl and x<b.xr and y>b.yl and y<b.yr and z>b.zl and z<b.zr,'source outside native WB bounds')
print(string.format('SOURCE_PA=4,4,4 SOURCE_WB=%.17g,%.17g,%.17g ORIGIN=%.17g,%.17g,%.17g',x,y,z,instance.ox,instance.oy,instance.oz))
local child=assert(os.getenv('CHECKPOINT_CHILD_IOB'))
assert(child==assert(os.getenv('CHECKPOINT_IOB')),'diagnostics require child IOB')
local program=assert(io.open(child:gsub('%.iob$','.lua'),'a'))
program:write('\n')
program:write([[
local prior_initialize=segment.initialize
function segment.initialize()
  prior_initialize()
  print('CHECKPOINT_NATIVE_STATE instance='..tostring(ion_instance)..' splat='..tostring(ion_splat)..' xyz='..ion_px_mm..','..ion_py_mm..','..ion_pz_mm)
end
function segment.tstep_adjust() ion_time_step=math.min(ion_time_step,0.01) end
]])
program:close()
'@,[Text.Encoding]::ASCII)
  $config.inputs.source_probe=$probe
  Write-RunJson -Path (Join-Path $run 'run_config.json') -Value $config -Depth 20
  Invoke-FixtureNative probe_source @('--nogui','--noprompt','lua',(Join-Path $working 'inputs/probe_source.lua')) @{CHECKPOINT_IOB=$nativeActiveIob;CHECKPOINT_CHILD_IOB=$nativeActiveIob}
  $sourceFly=Join-Path $inputDir 'native_position_particles.fly2'
  $projection=@'
import math
import re
import sys
from pathlib import Path
from msplatform.adapters.simion.particle_source_wire import render_standard_beams

number = r"[+-]?(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE][+-]?[0-9]+)?"
triple = ",".join([f"({number})"] * 3)
text = Path(sys.argv[1]).read_text(encoding="utf-8-sig")
records = [line for line in text.splitlines()
           if "SOURCE_WB=" in line or line.lstrip().startswith("SOURCE_PA=")]
match = re.fullmatch(rf"SOURCE_PA=4,4,4 SOURCE_WB={triple} ORIGIN={triple}", records[0]) if len(records) == 1 else None
if match is None:
    raise ValueError("Expected exactly one valid native SOURCE_WB record")
values = tuple(map(float, match.groups()))
if not all(map(math.isfinite, values)):
    raise ValueError("Native SOURCE_WB record contains non-finite coordinates")
x, y, z = values[:3]
Path(sys.argv[2]).write_text(render_standard_beams([
    dict(tob=0, mass=100, charge=1, x=x, y=y, z=z, direction=(1,0,0), ke=.1, cwf=1, color=1),
]), encoding="ascii")
'@
  & $Python -c $projection (Join-Path $logDir 'probe_source.log') $sourceFly
  if($LASTEXITCODE-ne0){throw 'Native source projection failed.'}
  $config.inputs.consumer_native_particles=$sourceFly
  Write-RunJson -Path (Join-Path $run 'run_config.json') -Value $config -Depth 20
  Invoke-FixtureNative fly @('--nogui','--noprompt','fly','--particles',(Join-Path $working 'inputs/native_position_particles.fly2'),'--programs','1','--retain-trajectories','0',$nativeActiveIob)
  $flyLog=Join-Path $logDir 'fly.log'
  & $Python -c 'import re,sys;from pathlib import Path;from msplatform.adapters.simion.native_completion import require_one_fly_completion;text=Path(sys.argv[1]).read_text(encoding="utf-8-sig");assert require_one_fly_completion(text.splitlines()).splats==1;hit=re.search(r"CHECKPOINT_PARTICLE_TERMINAL id=1 tof_us=([0-9.eE+-]+)",text);assert hit and float(hit.group(1))>0' $flyLog
  if($LASTEXITCODE-ne0-or(Get-Content $flyLog -Raw)-notmatch'CHECKPOINT_PARTICLE_STARTED id=1'){throw 'Native N1 Fly completion/Program evidence missing.'}
  $persistProgram=[IO.Path]::ChangeExtension($nativeActiveIob,'.lua');$persistFly=[IO.Path]::ChangeExtension($nativeActiveIob,'.fly2')
  $persistentController=[IO.Path]::GetRelativePath($solver,[string]$plan.controller_path)
  $persistentControllerAliasView=[IO.Path]::GetFullPath((Join-Path $nativeSolver $persistentController))
  Invoke-FixtureNative persist_runtime_iob @('--nogui','--noprompt','lua',(Join-Path $working 'inputs/build_simion_runtime_iob.lua'),$nativeActiveIob,$persistProgram,$persistFly,$persistentControllerAliasView,$nativeController)
  if(@($operations|Where-Object operation_id -eq refine).Count){throw 'Checkpoint reuse performed Refine.'}
  if([Convert]::ToBase64String($parentBytes)-cne[Convert]::ToBase64String([IO.File]::ReadAllBytes($parentManifest))){throw 'Consumption changed parent terminal manifest bytes.'}
  $summary=@{schema_version=1;role='rf_native_field_checkpoint_smoke';status='success';stage='consumer_complete';refine_count=0;producer_refine_count=1;source_run=$producer;particle_count=1;exploration=$true;scientific_qualification=$false;parent_manifest_bytes_unchanged=$true;original_iob_reused=$false;child_layout_reason='different native-position source, diagnostic Program and 0.01 us timestep cap';pa_write_blocked=$true;native_fly_executed=$true;native_evidence='actual_simion_processes'}
 }
 Save-FixtureFacts
 Write-RunJson -Path (Join-Path $run 'summary.json') -Value $summary -Depth 20
}catch{
 Save-FixtureFacts
 throw
}finally{
 if($null-ne$sourceAlias){Remove-RunExecutionAlias -ExecutionAlias $sourceAlias.execution_alias -TargetDirectory $producer;$sourceAlias=$null}
 if($null-ne$guard){Close-RfSimionFieldCheckpointGuard -Context $guard}
}
