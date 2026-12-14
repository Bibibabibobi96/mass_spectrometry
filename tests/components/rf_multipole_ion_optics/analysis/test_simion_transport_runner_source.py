from __future__ import annotations

import csv
import hashlib
import json
import math
import os
import shutil
import subprocess
import sys
import sysconfig
import tempfile
import unittest
from tests.components.rf_multipole_ion_optics.test_support.capacity_fixture import capacity_fixture_source
from tests.components.rf_multipole_ion_optics.analysis.test_comsol_analysis_recovery import private_host_environment
from pathlib import Path
from msplatform.contracts.particle_count_policy import POLICY_PATH

from msplatform.execution.capacity_ledger import initialize_capacity_ledger
from msplatform.contracts.particle_physics import AMU_KG, ELEMENTARY_CHARGE_C
from msplatform.components.rf_multipole.source_validation import COLUMNS
from msplatform.components.rf_multipole.design_validation import verify as verify_resolved_design
from msplatform.applications.rf_paired_source import (
    generate_interface_bundle as generate_bundle,
)
from msplatform.components.rf_multipole.particle_source_binding import (
    resolve_binding,
)


PROJECT_ROOT = Path(__file__).resolve().parents[4] / "src" / "msplatform" / "components" / "rf_multipole"
REPO_ROOT = PROJECT_ROOT.parents[3]
RUNNER = REPO_ROOT / "src/msplatform/applications/resources/rf_interface_simion_stage.ps1"
MASS_RUNNER = (
    REPO_ROOT / "src/msplatform/applications/resources/rf_mass_filter_simion_stage.ps1"
)
RUN_CONFIG_CONTRACT = REPO_ROOT / "src/msplatform/applications/resources/rf_simion_run_inputs.ps1"
SHARED_LUA = REPO_ROOT / "src/msplatform/adapters/simion/resources/simion_transport.lua"
EXECUTION_PROFILES = PROJECT_ROOT / "config" / "execution_profiles.json"
RESOLVED = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "resolved_design_official.json"
SOURCE_FAMILY = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "interface_readiness_particle_source.json"
INTERFACE_CONTRACT = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "interface_contract.json"
SOLVER_NUMERICS = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "simion_solver_numerics.json"


def write_canonical_source(path: Path) -> None:
    resolved = json.loads(RESOLVED.read_text(encoding="utf-8"))
    speed = math.sqrt(2.0 * 2.0 * ELEMENTARY_CHARGE_C / (100.0 * AMU_KG))
    vx, vy = 100.0, -50.0
    vz = math.sqrt(speed * speed - vx * vx - vy * vy)
    with path.open("w", encoding="utf-8", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=COLUMNS, lineterminator="\n")
        writer.writeheader()
        for particle_id in range(1, 101):
            writer.writerow(
                {
                    "particle_id": particle_id,
                    "birth_time_s": 0,
                    "x_mm": 0.1,
                    "y_mm": -0.2,
                    "z_mm": resolved["interfaces_mm"]["entrance"][
                        "release_plane_z_mm"
                    ],
                    "vx_m_s": format(vx, ".17g"),
                    "vy_m_s": format(vy, ".17g"),
                    "vz_m_s": format(vz, ".17g"),
                    "mass_amu": 100,
                    "charge_state": 1,
                }
            )


class SimionTransportRunnerSourceTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which('pwsh'), 'PowerShell 7 required')
    def test_finite_recovery_uses_actual_missing_unit_profiles_and_rechecks_each_case(self):
        from msplatform.execution.simion_dispatch import plan_simion_dispatch
        from tests.simion.test_resource_scheduler import ResourceSchedulerTests, GIB

        counts = [500, 715, 715, 714, 714, 714, 714, 214]
        batches = []
        first = 1
        for index, count in enumerate(counts, 1):
            batches.append(dict(index=index, count=count, particle_id_min=first,
                particle_id_max=first+count-1, simion_particle_id_offset=first-1))
            first += count
        fixed = dict(role='simion_single_wave_particle_batch_plan', coverage='complete_population',
                     particle_count=5000, batches=batches)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root/'batches.json').write_text(json.dumps(fixed), encoding='utf-8')
            for mode, profiles in (
                ('covering', [ResourceSchedulerTests.profile(peak=GIB, cpu=80, observed_batch_work_units=715)]),
                ('small_profile', [ResourceSchedulerTests.profile(peak=GIB, cpu=8, observed_batch_work_units=500)]),
                ('case_increase', []),
            ):
                initial = plan_simion_dispatch(ResourceSchedulerTests.request(), profiles,
                    available_memory_bytes=10*GIB, total_physical_memory_bytes=20*GIB, logical_processors=16)
                self.assertEqual(initial['estimation']['kind'],
                    'exact_resource_profile' if mode == 'small_profile' else 'initial_observation')
                (root/f'{mode}.json').write_text(json.dumps(initial), encoding='utf-8')
                (root/f'{mode}.profiles.json').write_text(json.dumps(profiles), encoding='utf-8')
            script = root/'finite_fixed.ps1'
            script.write_text(r'''param($Repo,$Root,$Python)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$errors=$null;$entry=Join-Path $Repo 'src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1'
$ast=[Management.Automation.Language.Parser]::ParseFile($entry,[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$pending=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$pendingRuns'},$true)
$fixed=$ast.Find({param($n)$n-is[Management.Automation.Language.IfStatementAst]-and$n.Clauses[0].Item1.Extent.Text-eq'$continuationPredecessor-and$pendingRuns.Count-gt0'},$true)
$observation=$ast.Find({param($n)$n-is[Management.Automation.Language.IfStatementAst]-and$n.Clauses[0].Item1.Extent.Text-eq'$script:resourceCalibrationRequired-and$pendingRuns.Count-gt0'},$true)
$python=$Python;$codeRoot=$Repo;$continuationPredecessor='verified-parent';$simion='must-not-launch'
$solverDir=$Root;$logDir=$Root;$rfDriveKernelLua='frozen-kernel';$dispatchRequest='unused'
$flyArguments=@('--nogui','--noprompt','fly','--trajectory-quality','8','--programs','1','frozen.iob')
$batchPlan=Join-Path $Root 'batches.json';$originalPartition=Get-Content $batchPlan -Raw
function Set-SimionBatchesFromPlan {throw 'fixed recovery repartitioned the mother population'}
$batchRuns=@((Get-Content $batchPlan -Raw|ConvertFrom-Json).batches|ForEach-Object{
 [pscustomobject]@{batch=$_;fly2='frozen.fly2';lua_config='frozen.lua'}
})
foreach($mode in @('covering','small_profile','case_increase')){
 $dispatchPlan=Join-Path $Root 'dispatch.json';Copy-Item (Join-Path $Root "$mode.json") $dispatchPlan -Force
 $resourceProfiles=Join-Path $Root "$mode.profiles.json"
 $sequence=if($mode-eq'case_increase'){@(8,2)}else{@(2)}
 foreach($missingIndex in $sequence){
  $name=if($missingIndex-eq8){'primary'}else{'control'}
  $continuationUnits=@{}
  foreach($run in $batchRuns){if($run.batch.index-ne$missingIndex){$continuationUnits[("{0}.batch_{1:D2}"-f$name,[int]$run.batch.index)]=@{action='reuse'}}}
  $firstSpecification=$null;$replanAction=$null
  Invoke-Expression $pending.Extent.Text
  Invoke-Expression $fixed.Extent.Text
  Invoke-Expression $observation.Extent.Text
  if($mode-eq'covering'){
   if($null-ne$firstSpecification-or$script:resourceCalibrationRequired){throw '715 profile was rejected because normal planner temporarily wanted 5000'}
  }else{
   if($null-eq$firstSpecification-or$firstSpecification.scheduler_batch.index-ne$missingIndex){throw 'finite recovery bypassed required largest missing-unit observation'}
   $expected=if($missingIndex-eq8){214}else{715}
   if($firstSpecification.scheduler_batch.count-ne$expected){throw 'finite observation changed the original complete unit'}
   $observed=[pscustomobject]@{completed_naturally=$false;observed_peak_process_tree_working_set_bytes=[long]1GB;
    observed_process_cpu_percent=8;observed_background_cpu_percent=0;available_memory_bytes=[long]10GB;
    total_physical_memory_bytes=[long]20GB;process_record=[pscustomobject]@{specification=@{scheduler_batch=@{}}}}
   & $replanAction $observed
   $updated=Get-Content $dispatchPlan -Raw|ConvertFrom-Json
   if($updated.estimation.observed_missing_batch_index-ne$missingIndex-or$updated.limits.maximum_concurrency-le1){throw 'finite replan did not retain resource-bounded parallel fixed units'}
  }
  $actual=Get-Content $dispatchPlan -Raw|ConvertFrom-Json
  if(($actual.waves[0].batches|ForEach-Object{$_.count})-join','-ne'500,715,715,714,714,714,714,214'){throw 'finite dispatch partition changed'}
  if((Get-Content $batchPlan -Raw)-cne$originalPartition){throw 'finite original source partition was rewritten'}
 }
}
exit 0
''', encoding='utf-8')
            completed = subprocess.run(['pwsh', '-NoProfile', '-File', str(script), str(REPO_ROOT), directory, sys.executable],
                cwd=REPO_ROOT, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(completed.returncode, 0, completed.stdout+completed.stderr)


    def test_preparation_completion_never_turns_unknown_descendants_into_stopped(self) -> None:
        script = r"""
$ErrorActionPreference='Stop'
. (Join-Path $PWD 'src/msplatform/adapters/simion/resources/simion_execution.ps1')
function Invoke-ResourceBudgetedProcess {
 param($Limits)
 if($null-ne$Limits){throw 'Invented project limits'}
 if($scenario-eq'observation_failure'){$error=[Exception]::new('observation-failed');$error.Data['observed_process_exit_confirmed']=$true;throw $error}
 [pscustomobject]@{exit_code=$(if($scenario-eq'nonzero'){7}else{0});resource_budget_exceeded=($scenario-eq'danger');root_process_id=44;root_process_started_at_utc_ticks=123}
}
foreach($scenario in @('success','nonzero','observation_failure','danger')){
 $operations=[Collections.Generic.List[object]]::new();$caught=$null
 try{$null=Invoke-RfSimionPreparationProcess -Name refine -SimionExe fixture -ArgumentList @('refine') -RunDirectory $env:RF_TEST_TEMP `
  -RunDir $env:RF_TEST_TEMP -Stdout (Join-Path $env:RF_TEST_TEMP 'stdout.txt') -Stderr (Join-Path $env:RF_TEST_TEMP 'stderr.txt') -NativeOperations $operations}
 catch{$caught=$_}
 if($scenario-eq'success'){if($caught-or-not$operations[0].observation.exit_confirmed-or$operations[0].observation.returncode-ne0){throw 'Natural completion lost'};continue}
 if($null-eq$caught){throw 'Failure was hidden'}
 if($scenario-eq'nonzero'){if(-not$caught.Exception.Data['simion_wave_writer_completion_confirmed']-or$operations[0].observation.returncode-ne7){throw 'Known failure facts lost'}}
 else{if($caught.Exception.Data['simion_wave_writer_completion_confirmed']-ne$false-or$operations[0].observation.exit_confirmed){throw 'Unknown writer was sealed'}}
 if($scenario-eq'observation_failure'-and$caught.Exception.Message-cne'observation-failed'){throw 'Original observation exception was replaced'}
}
'PREPARATION_OWNER=PASS'
"""
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
                env={**os.environ, "RF_TEST_TEMP": directory}, capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=25)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PREPARATION_OWNER=PASS", result.stdout)

    def test_prepared_identity_and_mass_analysis_consume_resolved_radian_phase(self) -> None:
        from msplatform.components.rf_multipole.design_request_files import resolved_design_sha256
        from msplatform.io.rf_transport_observations import STATE_SCHEMA, publish_rows
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            resolved = json.loads((REPO_ROOT / "src/msplatform/components/rf_multipole/variants/quadrupole/config/resolved_design_mass_filter.json").read_text(encoding="utf-8"))
            resolved["drive"]["phase_rad"] = 0.37
            resolved["resolved_sha256"] = resolved_design_sha256(resolved)
            (root / "resolved.json").write_text(json.dumps(resolved), encoding="utf-8")
            row = {field.name: 0. for field in STATE_SCHEMA}
            row.update(particle_id=1, event="terminal", status="lost", terminal_reason="unknown",
                       acceptance_status=None, acceptance_reason=None)
            publish_rows(root / "state.parquet", STATE_SCHEMA, [row])
            script = r"""
$ErrorActionPreference='Stop'
. (Join-Path $PWD 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $PWD 'src/msplatform/applications/resources/rf_simion_run_inputs.ps1')
. (Join-Path $PWD 'src/msplatform/adapters/simion/resources/simion_execution.ps1')
$r=Get-Content (Join-Path $env:RF_TEST_TEMP 'resolved.json') -Raw|ConvertFrom-Json
$i=Get-Content 'src/msplatform/components/rf_multipole/variants/quadrupole/config/interface_contract.json' -Raw|ConvertFrom-Json
$n=Get-Content 'src/msplatform/components/rf_multipole/variants/quadrupole/config/simion_solver_numerics.json' -Raw|ConvertFrom-Json
$coreConfig=New-RfSimionCoreRunConfig -ResolvedDesign $r -InterfaceContract $i -SolverNumerics $n `
 -RfStepsPerPeriod $n.baseline_rf_steps_per_period -TrajectoryQuality $n.trajectory_quality -ModeName mass_filter_reference `
 -OperatingPoint mass_filter_reference -IobPath 'C:\fixture\a.iob' -Fly2Path 'C:\fixture\a.fly2' `
 -SourceStatesLua 'C:\fixture\source.lua' -ParticleStateCsv 'C:\fixture\state.csv' -TrajectoryCsv 'C:\fixture\trajectory.csv' -SummaryJson 'C:\fixture\summary.json'
if($coreConfig.phase_rad-ne0.37-or$coreConfig.Contains('phase_deg')){throw 'Core radian authority differs'}
$program='src/msplatform/adapters/simion/resources/simion_transport.lua'
$source=@{files=@(@{relative_path='fixture.py';sha256=('A'*64)})}
$one=Join-Path $env:RF_TEST_TEMP 'one.json';$two=Join-Path $env:RF_TEST_TEMP 'two.json';$three=Join-Path $env:RF_TEST_TEMP 'three.json'
Write-RfSimionPreparedFlyIdentity -CoreConfig $coreConfig -Path $one -CaseName fixture -SourcePackage $source -SourceRelativePaths fixture.py -ProgramSourcePath $program -NativeFlyArguments @(Get-RfSimionFlyArgumentIdentity -CoreConfig $coreConfig)
$coreConfig.iob='C:\other\a.iob';$coreConfig.particle_state_csv='C:\other\state.csv'
Write-RfSimionPreparedFlyIdentity -CoreConfig $coreConfig -Path $two -CaseName fixture -SourcePackage $source -SourceRelativePaths fixture.py -ProgramSourcePath $program -NativeFlyArguments @(Get-RfSimionFlyArgumentIdentity -CoreConfig $coreConfig)
if((Get-Content $one -Raw)-cne(Get-Content $two -Raw)){throw 'Owner output location invalidated Fly'}
$lua=ConvertTo-RfSimionLuaConfig -CoreConfig $coreConfig -SharedProgramPath $program
if(-not$lua.Contains('phase_rad=0.37,')){throw 'Lua converted radians a second time'}
function Invoke-TestParticleState {
 $index=[array]::IndexOf($args,'--phase-rad')
 if($index-lt0-or[double]$args[$index+1]-ne0.37){throw 'Analysis did not receive the same radian phase'}
 foreach($pair in @(@('--state',$particleStateTable),@('--state-format','rf_transport_parquet_v1'),
                     @('--particles',$particlePath),@('--source-format','ion11'),@('--output',$stateContractReport))){
  $index=[array]::IndexOf($args,$pair[0])
  if($index-lt0-or$args[$index+1]-cne$pair[1]){throw "Analysis received the wrong $($pair[0])"}
 }
 if([Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes($particleStateTable),0,4)-cne'PAR1'){
  throw 'Analysis did not receive a real Parquet input'
 }
 $global:LASTEXITCODE=0
}
$python='Invoke-TestParticleState';$particleStateTable=Join-Path $env:RF_TEST_TEMP 'state.parquet'
$particlePath=Join-Path $env:RF_TEST_TEMP 'particles.ion'
$stateContractReport=Join-Path $env:RF_TEST_TEMP 'report.json';$frozenInterface='interface'
$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $PWD 'src/msplatform/applications/resources/rf_mass_filter_simion_stage.ps1'),[ref]$null,[ref]$null)
$command=@($ast.FindAll({param($node)$node-is[Management.Automation.Language.CommandAst]-and$node.Extent.Text.Contains('-m msplatform.applications.rf_event_validation')},$true))
if($command.Count-ne1){throw 'Missing mass-analysis boundary'}
. ([scriptblock]::Create($command[0].Extent.Text))
$coreConfig.phase_rad=0.38
Write-RfSimionPreparedFlyIdentity -CoreConfig $coreConfig -Path $three -CaseName fixture -SourcePackage $source -SourceRelativePaths fixture.py -ProgramSourcePath $program -NativeFlyArguments @(Get-RfSimionFlyArgumentIdentity -CoreConfig $coreConfig)
if((Get-Content $two -Raw)-ceq(Get-Content $three -Raw)){throw 'Physical phase change was ignored'}
'RADIAN_AUTHORITY=PASS'
"""
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
                env={**os.environ, "RF_TEST_TEMP": directory}, capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("RADIAN_AUTHORITY=PASS", result.stdout)

    def test_both_prepared_clis_bind_explicit_predecessor_to_shared_recovery(self) -> None:
        script = r"""
$ErrorActionPreference='Stop'
$script:calls=0
function Initialize-RfStoreSimionPreparedContinuation {
 param($ManifestPath,$RunDir,$CaseName,$InputNames,$BatchPlanPath,$DispatchPlanPath,
       $PythonExe,$RepositoryRoot,$RunConfig,$RunConfigPath,$TrajectoryRetentionClass,[switch]$PrivateWorkerConfiguration)
 if($TrajectoryRetentionClass-cne$trajectoryRetention){throw 'Continuation did not use the already selected retention class'}
 if(-not$PrivateWorkerConfiguration-or$RunConfigPath-cne$privateDraft){throw 'Continuation did not consume the private configuration'}
 if($ManifestPath-cne'parent/run_manifest.json'-or$RunDir-cne$env:RF_TEST_TEMP){throw 'Wrong predecessor or physical owner'}
 foreach($name in @('resolved_design','particle_table','simion_program_source','simion_rf_drive_kernel','simion_iob_builder','simion_gem','simion_fly2','source_states')){
  if($name-cnotin$InputNames){throw "Missing physical identity: $name"}
 }
 if(@($InputNames|Where-Object{$_-in@('mode','interface_contract','numerical_contract')}).Count){throw 'Whole analysis contracts invalidate effective Fly projection'}
 if($CaseName-cnotin@('interface_readiness','mass_filter_reference')){throw 'Wrong case'}
 $script:calls++
 @{batch_count=2}|ConvertTo-Json|Set-Content $BatchPlanPath
 @{estimation=@{kind='exact_resource_profile'}}|ConvertTo-Json -Depth 5|Set-Content $DispatchPlanPath
 [pscustomobject]@{all_reused=$true;units=@{}}
}
$ContinuationPredecessorManifestPath='parent/run_manifest.json';$package=@{artifact_run_dir=$env:RF_TEST_TEMP}
$artifactRoot=Join-Path $env:RF_TEST_TEMP 'artifacts/components/rf_multipole_ion_optics'
$privateDraft=Join-Path $env:RF_TEST_TEMP 'rf_run_configuration.json'
$python='unused';$repoRoot=$PWD;$runConfig=@{artifact_retention=@{class='solver_review'}};$runDir='alias'
$package.configuration_contribution=$privateDraft
$batchPlan=Join-Path $env:RF_TEST_TEMP 'batches.json';$dispatchPlan=Join-Path $env:RF_TEST_TEMP 'dispatch.json'
foreach($runner in @('src/msplatform/applications/resources/rf_interface_simion_stage.ps1','src/msplatform/applications/resources/rf_mass_filter_simion_stage.ps1')){
 $path=Join-Path $PWD $runner
 $command=Get-Command $path
 if($null-eq$command.Parameters['ContinuationPredecessorManifestPath']){throw 'Missing public CLI predecessor'}
 $ast=[Management.Automation.Language.Parser]::ParseFile($path,[ref]$null,[ref]$null)
 $config=@($ast.FindAll({
  param($node)
  $node-is[Management.Automation.Language.AssignmentStatementAst]-and$node.Left.Extent.Text-ceq'$runConfigPath'
 },$true))
 if($config.Count-ne1){throw 'Configuration has no unique path assignment'}
 . ([scriptblock]::Create($config[0].Extent.Text))
 if($runConfigPath-cne$privateDraft){throw 'Runner targets the owner configuration'}
 $bindings=@($ast.FindAll({param($n) $n-is[Management.Automation.Language.IfStatementAst]-and
  $n.Extent.Text.StartsWith('if($ContinuationPredecessorManifestPath)')},$true))
 if($bindings.Count-ne1){throw 'Recovery has no unique normal-entry binding'}
 $retention=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-ceq'$trajectoryRetention'},$true)
 . ([scriptblock]::Create($retention.Extent.Text))
 . ([scriptblock]::Create($bindings[0].Extent.Text))
 $waveRetention=@(foreach($table in $ast.FindAll({param($n)$n-is[Management.Automation.Language.HashtableAst]},$true)){
  foreach($pair in $table.KeyValuePairs){if($pair.Item1.Extent.Text-ceq'TrajectoryRetentionClass'){& ([scriptblock]::Create($pair.Item2.Extent.Text))}}
 })
 if($waveRetention.Count-ne1-or$waveRetention[0]-cne$trajectoryRetention){throw 'Continuation and wave retention differ'}
 if(-not$continuation.all_reused-or$batchPlanDocument.batch_count-ne2){throw 'CLI did not use recovered partition'}
}
if($script:calls-ne2){throw 'Shared recovery not called'}
'CLI_RECOVERY=PASS'
"""
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
                env={**os.environ, "RF_TEST_TEMP": directory}, capture_output=True,
                text=True, encoding="utf-8", errors="replace", timeout=25)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("CLI_RECOVERY=PASS", result.stdout)

    def test_prepared_wave_full_and_partial_reuse_preserve_native_units(self) -> None:
        script = r"""
$ErrorActionPreference='Stop'
. (Join-Path $PWD 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $PWD 'src/msplatform/adapters/simion/resources/simion_execution.ps1')
function Initialize-RfSimionPaBasis {if($script:fieldReady){throw 'Completed field was refined again'};$script:pa++}
function Initialize-RfSimionPreparedBatch {if($script:fieldReady){throw 'Prepared IOB was rebuilt'};$script:iob++}
function Update-HostResourceStage {param($Lease) $Lease}
function Get-HostResourceBudget {@{}}
function Invoke-ResourceBudgetedProcesses {
 param($ProcessSpecifications,$OnProcessCompleted)
 $records=@()
 foreach($spec in $ProcessSpecifications){
  $script:launched.Add($spec.name)
  $record=[pscustomobject]@{name=$spec.name;specification=$spec;exit_code=$(if($script:failNative){7}else{0})}
  & $OnProcessCompleted $record
  $records+=$record
 }
 [pscustomobject]@{resource_budget_exceeded=$false;processes=$records}
}
foreach($scenario in @('one','fresh','full','partial','prepared_partial','failed')){
 $single=$scenario-eq'one';$fresh=$scenario-in@('one','fresh');$full=$scenario-eq'full';$script:failNative=$scenario-eq'failed'
 $script:fieldReady=$scenario-eq'prepared_partial'
 $root=Join-Path $env:RF_TEST_TEMP $scenario
 $current=Join-Path $root 'child';$parent=Join-Path $root 'parent'
 $private=Join-Path $root 'private';New-Item -ItemType Directory -Force -Path $private|Out-Null
 New-Item -ItemType Directory -Force -Path (Join-Path $current 'results'),(Join-Path $current 'logs'),(Join-Path $parent 'results')|Out-Null
 $batches=@();$units=@{};$script:pa=0;$script:iob=0;$script:launched=[Collections.Generic.List[string]]::new()
 $indices=if($single){@(1)}else{@(1,2)}
 foreach($index in $indices){
  $stem=if($single){'particle_state'}else{'particle_state__batch_{0:D2}'-f$index}
  $state=Join-Path $current "results/$stem.parquet"
  $wire=Join-Path $private "$stem.csv"
  $summary=Join-Path $current ('results/solver_summary__batch_{0:D2}.json'-f$index)
  $log=Join-Path $current ('logs/batch_{0:D2}'-f$index);New-Item -ItemType Directory -Force -Path $log|Out-Null
  $header='particle_id,event,status,terminal_reason,time_us,elapsed_time_us,rf_phase_rad,axial_z_mm,transverse_x_mm,transverse_y_mm,velocity_axial_m_s,velocity_x_m_s,velocity_y_m_s,kinetic_energy_eV,radial_position_mm,divergence_angle_deg,max_rod_radius_mm'
  @($header,'1,source,alive,none,0,0,0,0,0,0,0,0,0,0,0,0,0','1,terminal,lost,none,0,0,0,0,0,0,0,0,0,0,0,0,0')|Set-Content $wire
  @{solver='SIMION';particles=1;census_plane_crossings=1;hits=1;mode='fixture';operating_point='fixture';parent_resolved_design_sha256='same'}|ConvertTo-Json|Set-Content $summary
  'status,Fly completed. 1 splats, 0.1 seconds'|Set-Content (Join-Path $log 'simion_stdout.txt')
  $batch=[pscustomobject]@{index=$index;particle_id_min=$index;particle_id_max=$index;simion_particle_id_offset=$index-1;count=1}
  $batches += [pscustomobject]@{name="batch_$index";batch=$batch;config=@{iob='unused';fly2='unused';trajectory_quality=1;rf_steps_per_period=1};
   state=$state;state_wire=$wire;summary=$summary;trajectory='unused';lua='unused';log_dir=$log;
   merged_state=(Join-Path $current 'results/particle_state.parquet');merged_trajectory='unused';merged_summary=(Join-Path $current 'results/solver_summary.json')}
  if(-not$fresh-and($full-or$index-eq1)){
   $oldState=Join-Path $parent ('results/particle_state__batch_{0:D2}.parquet'-f$index)
   $oldSummary=Join-Path $parent ('results/solver_summary__batch_{0:D2}.json'-f$index)
   & $env:RF_TEST_PYTHON -m msplatform.io.rf_simion_observations state --wire $wire --output $oldState|Out-Null
   if($LASTEXITCODE-ne0){throw 'Could not produce typed predecessor fixture'}
   Copy-Item $summary $oldSummary
   $units[('fixture.batch_{0:D2}'-f$index)]=@{terminal_outputs=@(@{path=$oldState},@{path=$oldSummary})}
  }
 }
 $plan=Join-Path $current 'plan.json'
 @{dispatch='single_wave_parallel';particle_count=$batches.Count;batch_count=$batches.Count;batches=@($batches|ForEach-Object{$_.batch})}|ConvertTo-Json -Depth 8|Set-Content $plan
 $completed=[Collections.Generic.List[string]]::new()
 $caught=$false
 try{$result=Invoke-RfSimionParticleBatchWave -HostLease @{} -SimionExe 'never-launch' -RunDirectory $current `
  -IobPath unused -RootFly2Path unused -IobBuilderScript unused -ProgramSourcePath unused -RootRunConfigLua unused `
  -InspectScript unused -IobReport unused -LogDir (Join-Path $current 'logs') -TrajectoryQuality 1 -RfStepsPerPeriod 1 `
  -BatchRuns $batches -BatchPlanPath $plan -DispatchPlanPath 'unused' -RunDir $current -UsagePath unused `
  -PhysicalRunDir $current -TrackedScratch $private `
  -PythonExe $env:RF_TEST_PYTHON -RepositoryRoot $PWD -CaseName fixture -ContinuationUnits $units -CompletionOutputs $completed -RfDriveKernelPath unused -Prepared:$script:fieldReady
 }catch{if(-not$script:failNative-or-not$_.Exception.Message.Contains('batch wave failed')){throw};$caught=$true}
 if($script:failNative){if(-not$caught-or$completed.Count){throw 'Failed native unit was accepted'};continue}
 if($full){if($script:pa-or$script:iob-or$script:launched.Count-or$completed.Count){throw 'Full reuse performed native work'}}
 else{
  $expectedBuilds=if($script:fieldReady){0}else{1}
  $expected=if($single){'batch_1'}elseif($fresh){'batch_1,batch_2'}else{'batch_2'}
  if($script:pa-ne$expectedBuilds-or$script:iob-ne$expectedBuilds-or($script:launched-join',')-cne$expected){throw 'Wrong native dispatch or field preparation'}
  $recordIndex=if($single){1}else{2}
  $receipt=Get-Content -Raw (Join-Path $current ('results/simion_batch_completion__fixture__batch_{0:D2}.json'-f$recordIndex))|ConvertFrom-Json
  if($receipt.schema_version-ne2-or$receipt.state_format-ne'rf_transport_parquet_v1'-or@($receipt.outputs|Where-Object{$_-match'\.csv$'})){throw 'Invalid public checkpoint'}
 }
 $merged=Join-Path $current 'results/particle_state.parquet'
 $states=& $env:RF_TEST_PYTHON -c 'from pathlib import Path; import sys; from msplatform.io.rf_transport_observations import read_states; print(",".join(str(r["particle_id"]) for r in read_states(Path(sys.argv[1])) if r["event"] == "terminal" and r["status"] == "lost" and r["time_us"] == 0))' $merged
 if($LASTEXITCODE-ne0-or$states-cne($indices-join',')){throw 'Original mother IDs or terminal states lost'}
 if(@(Get-ChildItem (Join-Path $current 'results') -Filter '*.csv').Count){throw 'Private wire leaked into results'}
}
'PREPARED_REUSE=PASS'
"""
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(["pwsh", "-NoProfile", "-Command", script], cwd=REPO_ROOT,
                env={**os.environ, "RF_TEST_TEMP": directory, "RF_TEST_PYTHON": sys.executable},
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=45)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PREPARED_REUSE=PASS", result.stdout)

    def test_particle_wave_dispatches_through_shared_batch_phase(self) -> None:
        support = PROJECT_ROOT.parents[3] / "src/msplatform/adapters/simion/resources/simion_execution.ps1"
        script = r"""
$ErrorActionPreference='Stop'
. $env:RF_EXECUTION_SUPPORT
function New-RfSimionFlyProcessSpecification {param($Name) [pscustomobject]@{name=$Name}}
function Invoke-FixturePython {$global:LASTEXITCODE=0}
function Invoke-SimionBatchPhase {
 param($PrepareRemaining,$FirstSpecification,$Replan)
 $observed=if($FirstSpecification){[pscustomobject]@{process_record=@{name='first';specification=@{name='first'}}}}else{$null}
 $prepared=& $PrepareRemaining $observed
 $expected=if($observed){1}else{2}
 if(@($prepared.pending).Count-ne$expected){throw 'wrong pending specification count'}
 if($observed-and$prepared.pending[0].name-ne'second'){throw 'initial observation worker was dispatched twice'}
 return [pscustomobject]@{prepared=$prepared;resource_budget_exceeded=$false;processes=@()}
}
function New-Batch($name,$offset) {
 [pscustomobject]@{name=$name;config=@{iob='iob';fly2='fly';trajectory_quality=1;rf_steps_per_period=1};
  lua='lua';log_dir='log';merged_state='merged-state';merged_trajectory='merged-trajectory';merged_summary='merged-summary';
  state='state';trajectory='trajectory';summary='summary';batch=@{simion_particle_id_offset=$offset;particle_id_min=$offset+1;particle_id_max=$offset+1}}
}
$batches=@((New-Batch 'first' 0),(New-Batch 'second' 1))
$arguments=@{HostLease=@{};SimionExe='simion';RunDirectory=$PWD;IobPath='iob';RootFly2Path='fly';
 IobBuilderScript='builder';ProgramSourcePath='program';RootRunConfigLua='config';InspectScript='inspect';
 IobReport='report';LogDir='log';TrajectoryQuality=1;RfStepsPerPeriod=1;BatchRuns=$batches;
 BatchPlanPath='plan';DispatchPlanPath='dispatch';RunDir=$PWD;UsagePath='usage';
 PythonExe='Invoke-FixturePython';RepositoryRoot=$PWD;Prepared=$true}
$null=Invoke-RfSimionParticleBatchWave @arguments
$arguments.FirstSpecification=@{name='first'};$arguments.Replan={};$arguments.PrepareAfterObservation={param($observed) $batches}
$null=Invoke-RfSimionParticleBatchWave @arguments
"""
        result = subprocess.run(
            ["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
            cwd=REPO_ROOT, env={**os.environ, "RF_EXECUTION_SUPPORT": str(support)},
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=20,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_prepared_adaptive_fly_attests_only_its_stopped_bound_layout(self) -> None:
        """Exercise actual typed completion with an inert scheduler boundary."""
        support = REPO_ROOT / "src/msplatform/adapters/simion/resources/simion_execution.ps1"
        script = r"""
$ErrorActionPreference='Stop'
. $env:RF_EXECUTION_SUPPORT
. (Join-Path $PWD 'src/msplatform/execution/resources/run_artifact_support.ps1')
function Get-HostResourceBudget {return @{}}
function Update-HostResourceStage {return @{token='test'}}
function Complete-ResourceUsage {}
function Invoke-SimionBatchPhase {
 param($DispatchPlanPath,$RunDir,$UsagePath,$PrepareRemaining,$TrackedScratch,$FirstSpecification,$Replan,$OnProcessCompleted)
 $script:launches++
 if($null-eq$FirstSpecification){throw 'Expected initial adaptive observation'}
 $prepared=& $PrepareRemaining $null
 if($case-eq'wrong-completed'){$FirstSpecification.argument_list[-1]=$unbound}
 $code=if($case-eq'unknown'){$null}elseif($case-eq'failed'){1}else{0}
 $observed=[pscustomobject]@{name=$FirstSpecification.name;specification=$FirstSpecification;exit_code=$code;
     root_process_id=[int]($case-ne'unknown-identity')*101;root_process_started_at_utc_ticks=10001}
 & $OnProcessCompleted $observed
 [pscustomobject]@{resource_budget_exceeded=$false;processes=@($observed);prepared=$prepared}
}
foreach($case in @('valid','omitted','wrong-batch','wrong-completed','tampered','wrong-con','unknown','unknown-identity','failed')){
 $root=Join-Path $env:RF_TEST_TEMP $case
 $results=Join-Path $root 'results';$inputs=Join-Path $root 'inputs';$log=Join-Path $root 'log'
 $private=Join-Path $root 'private';New-Item -ItemType Directory -Force $results,$inputs,$log,$private|Out-Null
 $layout=Join-Path $root 'bound.iob';$unbound=Join-Path $root 'unbound.iob'
 $con=[IO.Path]::ChangeExtension($layout,'.con')
 'laid out'|Set-Content $layout;'different'|Set-Content $unbound;'layout CON'|Set-Content $con
 $binding=Join-Path $inputs 'simion_fly_pa_binding.json'
 @{schema_version=1;role='rf_prepared_fly_pa_binding';run_id=$case;
   layout_iob=@{path=$layout;bytes=(Get-Item $layout).Length;sha256=(Get-RunFileSha256 $layout)};
   layout_con=@{path=$con;bytes=(Get-Item $con).Length;sha256=(Get-RunFileSha256 $con)}}|
    ConvertTo-Json -Depth 8|Set-Content $binding
 $ownerRecord=@{path=$binding;bytes=(Get-Item $binding).Length;sha256=(Get-RunFileSha256 $binding)}
 if($case-eq'tampered'){Add-Content -LiteralPath $binding ' '}
 if($case-eq'wrong-con'){Add-Content -LiteralPath $con ' '}
 $summary=Join-Path $results 'solver_summary.json'
 @{solver='SIMION';particles=1}|ConvertTo-Json|Set-Content $summary
 $wire=Join-Path $private 'particle_state.csv'
 $header='particle_id,event,status,terminal_reason,time_us,elapsed_time_us,rf_phase_rad,axial_z_mm,transverse_x_mm,transverse_y_mm,velocity_axial_m_s,velocity_x_m_s,velocity_y_m_s,kinetic_energy_eV,radial_position_mm,divergence_angle_deg,max_rod_radius_mm'
 @($header,'1,terminal,lost,none,0,0,0,0,0,0,0,0,0,0,0,0,0')|Set-Content $wire
 'status,Fly completed. 1 splats, 0.1 seconds'|Set-Content (Join-Path $log 'simion_stdout.txt')
 $state=Join-Path $results 'particle_state.parquet'
 $selected=if($case-eq'wrong-batch'){$unbound}else{$layout}
 $batches=@([pscustomobject]@{name='batch_1';config=@{iob=$selected;fly2='unused';trajectory_quality=1;rf_steps_per_period=1};
   state=$state;state_wire=$wire;summary=$summary;lua='unused';log_dir=$log;merged_state=$state;merged_summary=$summary;
   batch=[pscustomobject]@{index=1;particle_id_min=1;particle_id_max=1;simion_particle_id_offset=0;count=1}})
 $outputs=[Collections.Generic.List[string]]::new()
 $wave=@{Prepared=$true;PreparedFieldBinding=$ownerRecord;ContinuationRequested=$true;CaseName='fixture';CompletionOutputs=$outputs;
   SimionExe='never-launch';RunDirectory=$root;RunDir=$root;PhysicalRunDir=$root;TrackedScratch=$private;HostLease=@{};RfDriveKernelPath='unused';
   IobPath=$layout;RootFly2Path='unused';IobBuilderScript='unused';ProgramSourcePath='unused';RootRunConfigLua='unused';
   InspectScript='unused';IobReport='unused';LogDir=$log;TrajectoryQuality=1;RfStepsPerPeriod=1;BatchRuns=$batches;
   BatchPlanPath='unused';DispatchPlanPath='unused';UsagePath=(Join-Path $root 'usage.json');PythonExe=$env:RF_TEST_PYTHON;RepositoryRoot=$PWD}
 if($case-eq'omitted'){$wave.Remove('PreparedFieldBinding')}
 $script:launches=0;$failure=$null
 $locks=@(@($layout,$con,$binding)|ForEach-Object{[IO.File]::Open($_,[IO.FileMode]::Open,[IO.FileAccess]::Read,[IO.FileShare]::Read)})
 try{
   $null=Invoke-RfSimionAdaptiveBatchWave -WaveArguments $wave -BatchRuns ([ref]$batches) -RunId $case -DeclaredFieldBindingPath $binding -DispatchPlan @{estimation=@{kind='initial_observation'}} -DispatchRequestPath 'unused' -ResourceProfilesPath 'unused' -PrepareReplannedBatches {throw 'inert fixture must not replan'}
 }catch{$failure=$_.Exception.Message}finally{foreach($lock in $locks){$lock.Dispose()}}
 $receipt=Join-Path $results 'simion_batch_completion__fixture__batch_01.json'
 if($case-eq'valid'){
   if($failure){throw $failure}
   $document=Get-Content -Raw -LiteralPath $receipt|ConvertFrom-Json
   if($launches-ne1-or$document.schema_version-ne2-or$document.field_binding_sha256-cne$ownerRecord.sha256-or
     $document.state_format-ne'rf_transport_parquet_v1'-or-not(Test-Path -LiteralPath $state)-or$document.outputs -match '\.csv$'){
     throw 'Bound confirmed writer did not publish the exact typed receipt.'
   }
 }else{
   $expected=switch($case){
     'omitted'{'did not pass it to the wave'}
     'wrong-batch'{'differs from its guarded layout binding'}
     'wrong-completed'{'differs from its guarded layout binding'}
     'tampered'{'differs from the frozen owner record'}
     'wrong-con'{'CON differs from its guarded layout binding'}
     'unknown'{'writer exit is unconfirmed'}
     'unknown-identity'{'requires a confirmed process identity'}
     'failed'{'batch wave failed'}
   }
   $expectedLaunches=[int]($case-in@('wrong-completed','unknown','unknown-identity','failed'))
   if(-not$failure-or$failure-notlike"*$expected*"-or$launches-ne$expectedLaunches-or$outputs.Count-or
     (Test-Path -LiteralPath $receipt)-or(Test-Path -LiteralPath $state)){
     throw "Invalid prepared writer case $case : $failure launches=$launches"
   }
 }
}
'PREPARED_FLY_FIELD_RECEIPT=PASS'
"""
        with tempfile.TemporaryDirectory() as temporary:
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-Command", script], cwd=REPO_ROOT,
                env={**os.environ, "RF_EXECUTION_SUPPORT": str(support),
                     "RF_TEST_TEMP": temporary, "RF_TEST_PYTHON": sys.executable},
                capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=60,
            )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("PREPARED_FLY_FIELD_RECEIPT=PASS", result.stdout)

    def test_adaptive_wave_retains_first_batch_and_failure_inventory(self) -> None:
        """Execute the shared lifecycle with native work replaced at its boundary."""
        support = PROJECT_ROOT.parents[3] / "src/msplatform/adapters/simion/resources/simion_execution.ps1"
        script = r"""
$ErrorActionPreference='Stop'
. $env:RF_EXECUTION_SUPPORT
. (Join-Path $PWD 'src/msplatform/execution/resources/resource_process_support.ps1')
$physicalRun=Join-Path $env:RF_TEST_TEMP 'published-run'
$privateScratch=Join-Path $env:RF_TEST_TEMP 'native-work'
$solverRun=Join-Path $env:RF_TEST_TEMP 'solver-work'
foreach($directory in @($physicalRun,$privateScratch,$solverRun)){
 $null=New-Item -ItemType Directory -Path $directory
}
[IO.File]::WriteAllBytes((Join-Path $physicalRun 'receipt.json'),[byte[]]@(1,2))
[IO.File]::WriteAllBytes((Join-Path $privateScratch 'native-state.csv'),[byte[]]@(3,4,5))
[IO.File]::WriteAllBytes((Join-Path $solverRun 'not-chargeable.bin'),[byte[]]@(6,7,8,9,10))
function Assert-FixtureScratchMeter($Meter){
 if($Meter.run_dir-cne$physicalRun-or$Meter.scratch_dir-cne$privateScratch){throw 'Meter lost physical or scratch path'}
 if((Measure-RepositoryScratchMeter -Meter $Meter -Now ([DateTimeOffset]::UtcNow) -Force)-ne5-or
    $Meter.peak_bytes-ne5){throw 'Meter did not observe exactly 2 published and 3 private bytes'}
}
function Initialize-RfSimionPaBasis { if($prebuilt){throw 'Prepared PA rebuilt'}; "PA build diagnostics" }
function Initialize-RfSimionPreparedBatch { if($prebuilt){throw 'Prepared IOB rebuilt'}; "IOB build diagnostics" }
function New-RfSimionFlyProcessSpecification { return @{name='first'} }
function Start-InitialObservationProcess {
 param($ScratchMeter)
 Assert-FixtureScratchMeter $ScratchMeter
 $script:events+='observe'; return @{process_record=[pscustomobject]@{name='first';completed=$false};resource_budget_exceeded=$false;
  available_memory_bytes=1024;total_physical_memory_bytes=2048;observed_peak_process_tree_working_set_bytes=8;
  observed_process_cpu_percent=1;observed_background_cpu_percent=2;completed_naturally=$false}
}
function Invoke-ObservedPreparationFailureDrain {param($Failure) $script:events+='drain'; throw $Failure}
function Update-RfSimionDispatchAfterInitialObservation {
 $script:events+='replan'
 if($fail-eq'replan'){throw 'replan-failed'}
 return @{batches=@{batch_count=2}}
}
function Invoke-RfSimionParticleBatchWave {
 param($BatchRuns,$FirstSpecification,$Replan,$PrepareAfterObservation,[switch]$Prepared,$DispatchPlanPath,$RunDir,$UsagePath,$PhysicalRunDir,$TrackedScratch)
 if($observes-and(-not$Prepared-or$null-eq$FirstSpecification)){throw 'first batch lost'}
 if(-not$observes-and($null-ne$FirstSpecification-or([bool]$Prepared-ne[bool]$prebuilt))){throw 'unexpected observed batch'}
 $expectedPending=if($mode-eq'fresh'){2}else{1}
 $prepare={param($observed) if($observed-and@(& $PrepareAfterObservation $observed).Count-ne$expectedPending){throw 'replanned batch inventory lost'};[pscustomobject]@{pending=@('pending')}}
 $null=Invoke-SimionBatchPhase -DispatchPlanPath $DispatchPlanPath -RunDir $PhysicalRunDir -TrackedScratch $TrackedScratch -UsagePath $UsagePath `
  -PrepareRemaining $prepare -FirstSpecification $FirstSpecification -Replan $Replan
 return @{ok=$true}
}
function Invoke-ResourceBudgetedProcesses {
 param($ExistingProcessRecords=@(),$ScratchMeter)
 Assert-FixtureScratchMeter $ScratchMeter
 $script:events+='wave'
 if($observes-and($ExistingProcessRecords.Count-ne1-or$ExistingProcessRecords[0].name-ne'first')){throw 'first batch lost'}
 if($fail-eq'wave'){throw 'wave-failed'}
 return @{resource_budget_exceeded=$false;processes=@()}
}
function Update-HostResourceStage { param($Stage) $script:events+=$Stage; return @{token='same'} }
function Get-HostResourceBudget { return @{} }
function Complete-ResourceUsage {
 param($RunDir)
 if($RunDir-cne$physicalRun){throw 'Final meter used nonphysical directory'}
 $script:events+='usage'
}
function Invoke-FixturePython {
 $script:events+=if($args-contains'--recovered-missing-plan'){'calibrate'}else{'publish'}
 $global:LASTEXITCODE=0
 'fixture Python diagnostics'
}
function New-FixtureReplannedBatches($PlanDocument,$ReuseFirst){
 if($PlanDocument.batch_count-ne2-or-not$ReuseFirst){throw 'wrong plan'}
 if($fail-eq'prepare'){throw 'prepare-failed'}
 return @('first','second')
}
function New-InterfaceBatchRuns($PlanDocument,$ReuseFirst){New-FixtureReplannedBatches $PlanDocument $ReuseFirst}
function New-MassFilterBatchRuns($PlanDocument,$ReuseFirst){New-FixtureReplannedBatches $PlanDocument $ReuseFirst}
foreach($caller in @('rf_interface_simion_stage','rf_mass_filter_simion_stage')){
 $file=Join-Path $PWD "src/msplatform/applications/resources/$caller.ps1"
 $errors=$null
 $ast=[Management.Automation.Language.Parser]::ParseFile($file,[ref]$null,[ref]$errors)
 if($errors.Count){throw "Invalid caller: $file"}
 $call=@($ast.FindAll({param($node) $node-is[Management.Automation.Language.CommandAst]-and
    $node.GetCommandName()-eq'Invoke-RfSimionAdaptiveBatchWave'},$true))
 if($call.Count-ne1){throw "Expected actual replan caller once: $file"}
 $callback=@($call[0].CommandElements|Where-Object {$_-is[Management.Automation.Language.ScriptBlockExpressionAst]})
 if($callback.Count-ne1){throw "Expected actual replan callback once: $file"}
 $prepare=$callback[0].ScriptBlock.GetScriptBlock()
foreach($prebuilt in @($false,$true)){
foreach($unknown in @($false,$true)){
foreach($mode in @('fresh','resume','reuse')){
 foreach($fail in @('none','wave','replan','prepare','write')){
  $script:events=@();$batches=@(@{name='first';config=@{iob='iob';fly2='fly';trajectory_quality=1;rf_steps_per_period=1};lua='lua';log_dir='log';batch=@{index=1;particle_id_min=1;particle_id_max=1}});$caught=$null
  $observes=$unknown-and$mode-ne'reuse'
  $kind=if($unknown){'initial_observation'}else{'exact_resource_profile'}
  $runConfig=@{run_id='fixture';execution_batch_count=1;sentinel='original'}
  $runConfigPath=Join-Path $env:RF_TEST_TEMP 'run_config.json'
  $runConfig|ConvertTo-Json|Set-Content -LiteralPath $runConfigPath -Encoding UTF8
  if($fail-eq'write'){$runConfigPath=Join-Path $env:RF_TEST_TEMP 'absent/run_config.json'}
  $wave=@{BatchRuns=$batches;PythonExe='Invoke-FixturePython';RepositoryRoot=$PWD;
   UsagePath=(Join-Path $env:RF_TEST_TEMP 'usage.json');RunDir=$solverRun;
   PhysicalRunDir=$physicalRun;TrackedScratch=$privateScratch;
   DispatchPlanPath='dispatch';BatchPlanPath='batches';HostLease=@{token='same'};
   SimionExe='fixture';RunDirectory=$PWD;IobPath='iob';RootFly2Path='fly';IobBuilderScript='builder';
   ProgramSourcePath='program';RootRunConfigLua='lua';InspectScript='inspect';IobReport='report';LogDir='log';RfDriveKernelPath='kernel'}
  if($prebuilt){$wave.Prepared=$true}
  $wave.CaseName='fixture'
  if($mode-ne'fresh'){$wave.ContinuationRequested=$true;$wave.ContinuationUnits=@{}}
  if($mode-eq'reuse'){$wave.ContinuationUnits['fixture.batch_01']=@{stopped=$true}}
  try {
   $result=Invoke-RfSimionAdaptiveBatchWave -WaveArguments $wave -BatchRuns ([ref]$batches) `
    -DispatchPlan @{estimation=@{kind=$kind}} -DispatchRequestPath request -ResourceProfilesPath profiles `
    -RunId $runConfig.run_id -PrepareReplannedBatches $prepare
  } catch { $caught=$_.Exception.Message }
  $preparationFailed=$observes-and$mode-eq'fresh'-and$fail-in@('replan','prepare','write')
  $expected=if($fail-eq'wave'){'wave-failed'}elseif($preparationFailed){
   if($fail-eq'write'){'absent'}else{"$fail-failed"}
  }else{$null}
  if(($expected-and$([string]$caught)-notmatch$expected)-or(-not$expected-and$caught)){throw "Unexpected error: $caught expected $expected"}
  $materialized=$observes-and$mode-eq'fresh'-and$fail-notin@('replan','prepare')
  $expectedCount=if($materialized){2}else{1}
  if($batches.Count-ne$expectedCount-or$runConfig.execution_batch_count-ne$expectedCount){throw 'wrong retained batch inventory'}
  $draft=Get-Content -Raw -LiteralPath (Join-Path $env:RF_TEST_TEMP 'run_config.json')|ConvertFrom-Json
  $writtenCount=if($fail-eq'write'){1}else{$expectedCount}
  if($draft.execution_batch_count-ne$writtenCount-or$draft.sentinel-cne'original'){throw 'owner draft changed at wrong time'}
  $events=@();if($observes-or($prebuilt-and$mode-ne'reuse')){$events+='flight'}
  if($observes){$events+='observe';$events+=if($mode-eq'fresh'){'replan'}else{'calibrate'}}
  if($preparationFailed){$events+='drain'}else{$events+='wave'}
  if(-not$expected){
   if(@($result).Count-ne1-or-not$result.receipt.ok){throw 'diagnostics polluted return value'}
   $events+='postprocess';if($mode-ne'reuse'){$events+='usage'};if($observes-and$mode-eq'fresh'){$events+='publish'}
  }
  if(($script:events-join ',')-ne($events-join ',')){throw "Wrong lifecycle: $script:events"}
 }
}
}
}
}
"""
        with tempfile.TemporaryDirectory() as directory:
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                cwd=REPO_ROOT, env={**os.environ, "RF_EXECUTION_SUPPORT": str(support),
                                   "RF_TEST_TEMP": directory},
                capture_output=True, text=True, encoding="utf-8", timeout=20,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_runner_host_permission_lifecycle_without_solver(self) -> None:
        # Execute the production acquisition/finally AST with an isolated ledger.
        # Only the scientific body and host pressure are fixtures.
        script = r"""
$ErrorActionPreference='Stop'
. (Join-Path $PWD 'src/msplatform/execution/resources/host_execution_lease.ps1') -HostContext @{workspace=$PWD.Path;python_executable=$env:SIMULATION_PYTHON_EXE;host_state_path=$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH;policy_path=(Join-Path $PWD 'src/msplatform/execution/resources/host_resource_policy.json')}
$script:HostResourceStatePath=$env:MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH
function Get-HostResourceSnapshot {
    return @{complete=$true;unknown_process_ids=@();logical_processors=8;
        cpu_percent=0;total_memory_bytes=64GB;available_memory_bytes=32GB;io_pressure=$false;
        processes=@(@{pid=$PID;parent_pid=0;started='fixture-owner';memory_bytes=1MB})}
}
function Remove-RunPackageExecutionAlias { param($Package) }
function Invoke-RunToolRootContext {param($Operation)}
$artifactRoot=$PWD;$repoRoot=$PWD
$tokens=$null;$parseErrors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($env:RF_TEST_RUNNER,[ref]$tokens,[ref]$parseErrors)
if ($parseErrors.Count) { throw 'Runner parse failed' }
$outer=@($ast.EndBlock.Statements | Where-Object { $_ -is [Management.Automation.Language.TryStatementAst] })
if ($outer.Count -ne 1) { throw 'Expected one protected runner body' }
$acquire=@($outer[0].Body.Statements | Where-Object { $_.Extent.Text -match '^if\(\$null-eq\$continuation-or-not\$continuation.all_reused\)' -and $_.Extent.Text.Contains('Enter-HostExecutionLease') })
if ($acquire.Count -ne 1) { throw 'Host acquisition must be inside the protected body' }
$calls=@($outer[0].Body.FindAll({param($n) $n -is [Management.Automation.Language.CommandAst] -and
    $n.GetCommandName() -in @('Invoke-RfSimionAdaptiveBatchWave')},$true))
if ($calls.Count -ne 1 -or @($calls | Where-Object { $_.Extent.StartOffset -lt $acquire[0].Extent.StartOffset }).Count) {
    throw 'Every solver branch must follow host acquisition'
}
$package=@{artifact_run_dir=$PWD};$RunId='rf-lease-fixture'
foreach ($nested in @($false,$true)) {
    foreach ($fail in @($false,$true)) {
        $parent=$null
        if ($nested) { $parent=Enter-HostExecutionLease -Role SIMION -Stage flight -RunId parent }
        $hostExecutionLease=$null;$hostExecutionOutcome='failed';$caught=$false
        $writerCompletionUnknown=$false;$interfaceFailure=$null;$massFilterFailure=$null;$continuation=$null;$fieldContext=$null
        $hostReleaseState=@{released=$false;completion=$null};$nativePreparation=[Collections.Generic.List[object]]::new()
        $ownerCapacity=$null;$deferFinalization=$false;$ResultPath='fixture-result.json'
        $execution=@{clock=[Diagnostics.Stopwatch]::StartNew();phase='prepare';phase_started=0.0;phase_seconds=[ordered]@{};elapsed_seconds=0.0}
        $executionStatus='failed';$dataValidity='unavailable';$scienceStatus='not_evaluated';$failureStage=$null
        $body=$acquire[0].Extent.Text + @'

# Exercise production PA stage transitions around a native-command fixture.
. (Join-Path $PWD 'src/msplatform/adapters/simion/resources/simion_execution.ps1')
function Invoke-TestSimion {
    if ('gem2pa' -in $args) {
        $current=@((Get-HostResourceStatus).records)[0]
        if (-not $nested -and $current.stage -ne 'prepare') { throw 'GEM preparation held heavy stage' }
    } elseif ('refine' -in $args) { Assert-HostResourceHeavyStage }
    else { throw 'Unexpected native operation' }
    $global:LASTEXITCODE=0
}
function Invoke-RfSimionPreparationProcess {
 param($Name,$SimionExe,$ArgumentList,$RunDirectory,$RunDir,$Stdout,$Stderr,$Environment,$NativeOperations,[switch]$AllowNonzeroExit)
 & Invoke-TestSimion @ArgumentList
 [pscustomobject]@{exit_code=0}
}
Initialize-RfSimionPaBasis -SimionExe Invoke-TestSimion -RunDirectory $PWD -HostLease $hostExecutionLease
$current=@((Get-HostResourceStatus).records)[0]
if (-not $nested -and $current.stage -ne 'prepare') { throw 'Refine did not return to preparation' }
$hostExecutionLease=Update-HostResourceStage -Lease $hostExecutionLease -Stage flight `
    -Budget (Get-HostResourceBudget -Role SIMION -Stage flight) -RetainedMemoryBytes 0
Assert-HostResourceHeavyStage
if ($hostExecutionLease.inherited -ne $nested) { throw 'Wrong inheritance' }
if (@((Get-HostResourceStatus).records).Count -ne 1) { throw 'Duplicate host reservation' }
if ($fail) { throw 'injected-scientific-failure' }
$hostExecutionOutcome='success'
'@
        try {
            . ([scriptblock]::Create('try {'+$body+'} finally '+$outer[0].Finally.Extent.Text))
        } catch {
            if ($_.Exception.Message -ne 'injected-scientific-failure') { throw }
            $caught=$true
        }
        if ($caught -ne $fail) { throw 'Failure did not propagate' }
        $expected=if($nested){1}else{0}
        if (@((Get-HostResourceStatus).records).Count -ne $expected) { throw 'Incorrect terminal release' }
        if ($nested) { Assert-HostResourceHeavyStage -Lease $parent; Exit-HostExecutionLease -Lease $parent }
    }
}
'HOST_LIFECYCLE=PASS'
"""
        with tempfile.TemporaryDirectory() as directory:
            for index, runner in enumerate((RUNNER, MASS_RUNNER)):
                with self.subTest(runner=runner.name, workflow=runner.parent.name):
                    environment = os.environ.copy()
                    for key in tuple(environment):
                        if key.startswith("MASS_SPECTROMETRY_HOST_"):
                            environment.pop(key)
                    environment.update({
                        "RF_TEST_RUNNER": str(runner),
                        "SIMULATION_PYTHON_EXE": sys.executable,
                        "SIMULATION_COMPLETION_SOUND": "off",
                        "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH": str(
                            Path(directory) / f"state-{index}.sqlite3"
                        ),
                    })
                    result = subprocess.run(
                        ["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                        cwd=REPO_ROOT, env=environment, capture_output=True,
                        encoding="utf-8", errors="replace", timeout=180,
                    )
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("HOST_LIFECYCLE=PASS", result.stdout)

    def test_unknown_writer_preserves_dedicated_runner_ownership(self) -> None:
        script = r"""
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($env:RF_TEST_RUNNER,[ref]$tokens,[ref]$errors)
$owner=@($ast.EndBlock.Statements|Where-Object{$_ -is [Management.Automation.Language.TryStatementAst] -and $_.CatchClauses.Count -and $_.CatchClauses[0].Extent.Text.Contains('writerCompletionUnknown')})[-1]
if ($null -eq $owner) { throw 'missing owner failure guard' }
$tail=$owner.CatchClauses[0].Extent.Text+'finally'+$owner.Finally.Extent.Text
$script:events=[Collections.Generic.List[string]]::new()
function Write-RunJson {param($Path,$Value) if($Value.status -ne 'writer_completion_unknown'){throw 'bad result'};$script:events.Add('result')}
function Complete-FailedRun {throw 'published terminal'}
function Remove-RunPackageExecutionAlias {$script:events.Add('alias')}
function Exit-HostExecutionLease {$script:events.Add('host')}
function Close-RfSimionFieldCheckpointGuard {throw 'unknown writer source guard released'}
function Exit-ArtifactWorkflowCapacitySession {throw 'unknown writer capacity released'}
function Set-RfSimionExecutionPhase {}
$execution=@{phase='flight';phase_seconds=@{};elapsed_seconds=0.0};$dataValidity='unavailable';$scienceStatus='not_evaluated'
$runSummary='inert';$hostExecutionLease=@{};$package=@{artifact_run_dir=$PWD};$hostExecutionOutcome='failed';$RunId='fixture';$continuation=$null;$fieldContext=[pscustomobject]@{guard=@{};owns_capacity=$true;capacity=@{}}
foreach($data in @("`$e.Data['simion_first_batch_writer_unknown']=`$true", "`$e.Data['simion_first_batch_drain_error']='drain'", "`$e.Data['simion_wave_writer_completion_confirmed']=`$false", "`$e.Data['simion_wave_drain_error']='drain'")) {
 $script:events.Clear();$writerCompletionUnknown=$false
 try {. ([scriptblock]::Create("try{`$e=[Exception]::new('primary');$data;throw `$e}"+$tail))} catch {if($_.Exception.Message -ne 'primary'){throw}}
 if(($script:events -join ',') -ne 'result'){throw 'unknown writer protection released'}
}
exit 0
"""
        for runner in (RUNNER, MASS_RUNNER):
            with self.subTest(workflow=runner.parent.name):
                result = subprocess.run(
                    ["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                    cwd=REPO_ROOT, env={**os.environ, "RF_TEST_RUNNER": str(runner)},
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30,
                )
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_dedicated_runners_accept_an_optional_simion_executable(self) -> None:
        for runner in (RUNNER, MASS_RUNNER):
            script = (
                f"$command = Get-Command -Name '{runner}'; "
                "$parameter = $command.Parameters['SimionExe']; "
                "if ($null -eq $parameter) { throw 'SimionExe is missing' }; "
                "$mandatory = @($parameter.Attributes | Where-Object { "
                "$_ -is [System.Management.Automation.ParameterAttribute] -and $_.Mandatory "
                "}).Count -gt 0; "
                "if ($mandatory) { throw 'SimionExe must remain optional' }; "
                "'SIMION_EXE_PARAMETER=PASS'"
            )
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                cwd=REPO_ROOT,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("SIMION_EXE_PARAMETER=PASS", result.stdout)

    def test_dedicated_runners_expose_unqualified_exploration_mode(self) -> None:
        for runner in (RUNNER, MASS_RUNNER):
            script = (
                f"$command = Get-Command -Name '{runner}'; "
                "if ($null -eq $command.Parameters['Exploration']) { "
                "throw 'Exploration is missing' }; "
                "'EXPLORATION_PARAMETER=PASS'"
            )
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-NonInteractive", "-Command", script],
                cwd=REPO_ROOT,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn("EXPLORATION_PARAMETER=PASS", result.stdout)
            source = runner.read_text(encoding="utf-8")
            self.assertIn("Get-RfSimionNumericsQualification", source)

    def test_pwsh_invalid_utf8_error_output_remains_assertable(self) -> None:
        result = subprocess.run(
            [
                "pwsh",
                "-NoProfile",
                "-NonInteractive",
                "-Command",
                "[Console]::OpenStandardError().WriteByte(0xA1); exit 1",
            ],
            cwd=REPO_ROOT,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            timeout=30,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIsInstance(result.stderr, str)
        self.assertIn("\ufffd", result.stderr)

    def test_resolved_design_logical_hash_is_recomputed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "resolved.json"
            document = json.loads(RESOLVED.read_text(encoding="utf-8"))
            path.write_text(json.dumps(document), encoding="utf-8")
            self.assertEqual(verify_resolved_design(path), document["resolved_sha256"])
            document["drive"]["phase_rad"] = 0.25
            path.write_text(json.dumps(document), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "recomputed logical design hash"):
                verify_resolved_design(path)

    def test_current_resolved_design_cli_requires_schema_after_digest(self) -> None:
        from contextlib import redirect_stdout
        from io import StringIO
        from unittest.mock import patch

        from msplatform.components.rf_multipole.design_validation import main as validate_current
        from msplatform.components.rf_multipole.compile_design_request import (
            compile_design_request, resolved_design_sha256,
        )
        from tests.components.rf_multipole_ion_optics.domain.test_capacity_contract_versions import request

        octupole = PROJECT_ROOT / 'variants/octupole/config/resolved_design_no_acceleration_full_length.json'
        author_v4 = request(count=2)
        valid = [json.loads(source.read_text(encoding='utf-8')) for source in (RESOLVED, octupole)]
        valid.append(compile_design_request(author_v4, expected_identity=author_v4['identity']))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'resolved.json'
            for document in valid:
                digest = document['resolved_sha256']
                with self.subTest(version=document['schema_version'], digest=digest), patch.object(
                    sys, 'argv', ['design_validation', str(path)]
                ):
                    path.write_text(json.dumps(document), encoding='utf-8')
                    with redirect_stdout(StringIO()) as output:
                        validate_current()
                    self.assertIn(f'RESOLVED_DESIGN_IDENTITY=PASS SHA256={digest}', output.getvalue())
                    for key, value, message in (
                        ('role', 'not_a_resolved_rf_design', 'role:'),
                        ('schema_version', 99, 'unsupported multipole contract schema_version'),
                    ):
                        invalid = {**document, key: value}
                        path.write_text(json.dumps(invalid), encoding='utf-8')
                        with self.assertRaisesRegex(ValueError, 'recomputed logical design hash'):
                            validate_current()
                        invalid['resolved_sha256'] = resolved_design_sha256(invalid)
                        path.write_text(json.dumps(invalid), encoding='utf-8')
                        self.assertEqual(verify_resolved_design(path), invalid['resolved_sha256'])
                        with redirect_stdout(StringIO()) as rejected, self.assertRaisesRegex(ValueError, message):
                            validate_current()
                        self.assertEqual(rejected.getvalue(), '')

    def test_dedicated_runners_cover_shared_lua_required_config_fields(self) -> None:
        # Keep the stage-specific provenance forwarding check. Ownership and the
        # complete Lua field contract are checked by WorkflowArchitectureContractTests.
        for runner_path in (RUNNER, MASS_RUNNER):
            runner = runner_path.read_text(encoding="utf-8")
            for key in ("parent_resolved_design_sha256", "waveform"):
                self.assertIn(f"{key} = $coreConfig.{key}", runner)

    def test_waveform_contract_accepts_only_exact_governed_enum(self) -> None:
        command = (
            ". $env:RF_SIMION_CONFIG_CONTRACT; "
            "$resolved=Get-Content -LiteralPath $env:RF_RESOLVED_JSON "
            "-Raw -Encoding UTF8|ConvertFrom-Json; "
            "Get-VerifiedRfSimionWaveform -ResolvedDesign $resolved"
        )
        cases = (
            ({"drive": {"waveform": "sine"}}, True, "sine"),
            ({"drive": {"waveform": "cosine"}}, True, "cosine"),
            ({"drive": {}}, False, "drive.waveform is missing"),
            ({"drive": {"waveform": "sinusoidal"}}, False, "exactly sine or cosine"),
            ({"drive": {"waveform": "SINE"}}, False, "exactly sine or cosine"),
        )
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for index, (payload, accepted, message) in enumerate(cases):
                resolved_path = root / f"resolved_{index}.json"
                resolved_path.write_text(json.dumps(payload), encoding="utf-8")
                environment = os.environ.copy()
                environment.update(
                    {
                        "RF_SIMION_CONFIG_CONTRACT": str(RUN_CONFIG_CONTRACT),
                        "RF_RESOLVED_JSON": str(resolved_path),
                    }
                )
                result = subprocess.run(
                    ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
                    cwd=REPO_ROOT,
                    capture_output=True,
                    encoding="utf-8",
                    errors="replace",
                    env=environment,
                    timeout=30,
                )
                self.assertEqual(result.returncode == 0, accepted, result.stderr)
                output = result.stdout if accepted else result.stderr
                self.assertIn(message, output)

    def test_core_compiler_fails_closed_on_hash_numeric_and_mapping_drift(self) -> None:
        prefix = (
            ". $env:RF_SIMION_CONFIG_CONTRACT; "
            "$r=Get-Content $env:RF_RESOLVED_JSON -Raw|ConvertFrom-Json; "
            "$i=Get-Content $env:RF_INTERFACE_JSON -Raw|ConvertFrom-Json; "
            "$n=Get-Content $env:RF_NUMERICS_JSON -Raw|ConvertFrom-Json; "
            "$steps=40; "
            "$quality=10; "
            "$mechanical=@{}; $omit=''; "
        )
        suffix = (
            "$core=New-RfSimionCoreRunConfig -ResolvedDesign $r "
            "-InterfaceContract $i -SolverNumerics $n "
            "-RfStepsPerPeriod $steps "
            "-TrajectoryQuality $quality -ModeName transport_interface_readiness "
            "-OperatingPoint official_100amu_2eV -IobPath C:\\tmp\\a.iob "
            "-Fly2Path C:\\tmp\\a.fly2 -SourceStatesLua C:\\tmp\\s.lua "
            "-ParticleStateCsv C:\\tmp\\p.csv -TrajectoryCsv C:\\tmp\\t.csv "
            "-SummaryJson C:\\tmp\\q.json; "
            "if($core.rod_electrodes.Count-ne2-or$core.static_electrodes.Count-ne3){throw 'Reference electrode table sizes changed'}; "
            "if($core.rod_electrodes[0].common_mode_v-ne$r.drive.common_mode_offset_V-or$core.rod_electrodes[1].common_mode_v-ne$r.drive.common_mode_offset_V){throw 'Reference rod common-mode voltage changed'}; "
            "if($core.static_electrodes[0].potential_v-ne$r.static_electrodes_V.entrance_aperture_plate_and_connector_V-or$core.static_electrodes[1].potential_v-ne$r.static_electrodes_V.exit_outer_enclosure_and_connector_V-or$core.static_electrodes[2].potential_v-ne$r.static_electrodes_V.physical_detector_V){throw 'Reference static voltages changed'}; "
            "foreach($key in $mechanical.Keys){$core[$key]=$mechanical[$key]}; "
            "if($omit){$core.Remove($omit)}; "
            "$lua=ConvertTo-RfSimionLuaConfig -CoreConfig $core -SharedProgramPath $env:RF_SHARED_LUA; "
            "if(-not $lua.Contains(('parent_resolved_design_sha256=[[{0}]],'-f $r.resolved_sha256))"
            "-or-not $lua.Contains(('waveform=[[{0}]],'-f $r.drive.waveform))){throw 'Lua wire lost RF design identity or waveform'}; "
            "Write-Output \"$($core.rf_steps_per_period)|$($core.trajectory_quality)\""
        )
        cases = (
            ("", True, ""),
            *[(f"$omit='{field}'; ", False, field)
              for field in ("parent_resolved_design_sha256", "waveform")],
            (
                "$mechanical=@{mechanical_exit_csv='C:\\tmp\\exit.csv'; "
                "mechanical_exit_plane_mm=82.1; mechanical_exit_aperture_radius_mm=3.6; "
                "mechanical_exit_guard_mm=82.4}; ",
                True,
                "",
            ),
            *(
                (
                    "$mechanical=@{mechanical_exit_csv='C:\\tmp\\exit.csv'; "
                    "mechanical_exit_plane_mm=82.1; mechanical_exit_aperture_radius_mm=3.6; "
                    "mechanical_exit_guard_mm=82.4}; "
                    f"$mechanical.Remove('{field}'); ",
                    False,
                    field,
                )
                for field in (
                    "mechanical_exit_csv",
                    "mechanical_exit_plane_mm",
                    "mechanical_exit_aperture_radius_mm",
                    "mechanical_exit_guard_mm",
                )
            ),
            (
                "$r.PSObject.Properties.Remove('resolved_sha256'); ",
                False,
                "resolved_sha256 is missing",
            ),
            ("$r.resolved_sha256='xyz'; ", False, "64 hexadecimal"),
            (
                "$r.drive.PSObject.Properties.Remove('frequency_Hz'); ",
                False,
                "RF frequency is missing",
            ),
            ("$r.drive.frequency_Hz=$null; ", False, "RF frequency is missing"),
            ("$r.drive.frequency_Hz=0; ", False, "RF frequency must be positive"),
            ("$r.drive.frequency_Hz='NaN'; ", False, "RF frequency must be finite"),
            (
                "$r.drive.frequency_Hz=[double]::PositiveInfinity; ",
                False,
                "RF frequency must be finite",
            ),
            ("$n.schema_version=1; ", False, "schema_version must be 2"),
            ("$n.schema_version=[double]2; ", False, "schema_version must be 2"),
            ("$n.status='current_candidate_solver_numerics'; ", False, "status is not current_solver_numerics"),
            ("$n.simion_cell_mm=0; ", False, "simion_cell_mm must be positive"),
            ("$i.planes.handoff.z_mm=90.3; ", False, "handoff plane mapping differs"),
            ("$steps=0; ", False, "rf_steps_per_period must be positive"),
            ("$steps=99; ", True, "99|10"),
            (
                "$quality=11; ",
                True,
                "40|11",
            ),
        )
        environment = os.environ.copy()
        environment.update(
            {
                "RF_SIMION_CONFIG_CONTRACT": str(RUN_CONFIG_CONTRACT),
                "RF_RESOLVED_JSON": str(RESOLVED),
                "RF_INTERFACE_JSON": str(INTERFACE_CONTRACT),
                "RF_NUMERICS_JSON": str(SOLVER_NUMERICS),
                "RF_SHARED_LUA": str(SHARED_LUA),
            }
        )
        for mutation, accepted, message in cases:
            result = subprocess.run(
                [
                    "pwsh",
                    "-NoProfile",
                    "-NonInteractive",
                    "-Command",
                    prefix + mutation + suffix,
                ],
                cwd=REPO_ROOT,
                capture_output=True,
                encoding="utf-8",
                errors="replace",
                env=environment,
                timeout=30,
            )
            self.assertEqual(result.returncode == 0, accepted, result.stderr)
            if not accepted:
                self.assertIn(message, result.stderr)
            elif message:
                self.assertIn(message, result.stdout)

    def test_nonbaseline_numerics_are_explicitly_unqualified(self) -> None:
        command = (
            ". $env:RF_SIMION_CONFIG_CONTRACT; "
            "$n=Get-Content $env:RF_NUMERICS_JSON -Raw|ConvertFrom-Json; "
            "$values=@("
            "Get-RfSimionNumericsQualification -SolverNumerics $n -RfStepsPerPeriod 40 -TrajectoryQuality 10; "
            "Get-RfSimionNumericsQualification -SolverNumerics $n -RfStepsPerPeriod 99 -TrajectoryQuality 10; "
            "Get-RfSimionNumericsQualification -SolverNumerics $n -RfStepsPerPeriod 40 -TrajectoryQuality 11; "
            "Get-RfSimionNumericsQualification -SolverNumerics $n -RfStepsPerPeriod 40 -TrajectoryQuality 10 -Exploration $true); "
            "Write-Output ($values -join ',')"
        )
        environment = os.environ.copy()
        environment.update({
            "RF_SIMION_CONFIG_CONTRACT": str(RUN_CONFIG_CONTRACT),
            "RF_NUMERICS_JSON": str(SOLVER_NUMERICS),
        })
        result = subprocess.run(
            ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
            cwd=REPO_ROOT,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            timeout=30,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn(
            "registered,exploration_unqualified,exploration_unqualified,exploration_unqualified",
            result.stdout,
        )

    def test_full_lua_contract_reports_late_terminate_field_before_launch(self) -> None:
        environment = os.environ.copy()
        environment.update(
            {
                "RF_SIMION_CONFIG_CONTRACT": str(RUN_CONFIG_CONTRACT),
                "RF_SHARED_LUA": str(SHARED_LUA),
            }
        )
        command = (
            ". $env:RF_SIMION_CONFIG_CONTRACT; "
            "Assert-RfSimionLuaConfigContract "
            "-LuaConfig 'return { waveform=[[sine]], }' "
            "-SharedProgramPath $env:RF_SHARED_LUA"
        )
        result = subprocess.run(
            ["pwsh", "-NoProfile", "-NonInteractive", "-Command", command],
            cwd=REPO_ROOT,
            capture_output=True,
            encoding="utf-8",
            errors="replace",
            env=environment,
            timeout=30,
        )
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("parent_resolved_design_sha256", result.stderr)

    def test_active_profiles_use_single_purpose_project_runners(self) -> None:
        profiles = {item["profile_id"]: item for item in json.loads(
            EXECUTION_PROFILES.read_text(encoding="utf-8"))["profiles"]}
        for profile_id, step_id, command, binding in (
            ("quadrupole_transport_interface_readiness", "simion_run", "rf-interface-transport", "simion_interface_request_path"),
            ("quadrupole_mass_filter_simion_functional_reference", "simion_mass_response", "rf-mass-filter", "mass_filter_request_path"),
        ):
            with self.subTest(profile=profile_id):
                profile = profiles[profile_id]
                self.assertIn(binding, profile["required_bindings"])
                step = next(item for item in profile["steps"] if item["step_id"] == step_id)
                self.assertEqual(step["entrypoint"], "src/msplatform/cli.py")
                self.assertEqual(step["arguments"][:3], [command, "--request", "{"+binding+"}"])
                self.assertNotIn("-SolverNumericsContractPath", step["arguments"])
                self.assertNotIn("workflows/no_collision_transport/run_simion.ps1", json.dumps(profile))

    def test_runner_uses_current_canonical_source_cli_as_an_argument_array(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        parameter_block = source[: source.index("Set-StrictMode")]
        for forbidden in (
            "$Mode",
            "$SourceAxialOffsetMm",
            "mass_filter_reference",
        ):
            self.assertNotIn(forbidden, source)
        for required in (
            "[Parameter(Mandatory=$true,ParameterSetName='Execute')][string]$ParticleTablePath",
            "[Parameter(Mandatory=$true,ParameterSetName='Execute')][string]$ParticleBundleMetadataPath",
            "[Parameter(Mandatory=$true,ParameterSetName='Execute')][string]$SourceFamilyPath",
            "[Parameter(Mandatory=$true,ParameterSetName='Execute')][string]$ParticleDistributionPath",
        ):
            self.assertIn(required, parameter_block)
        self.assertIn("$mode = 'transport_interface_readiness'", source)
        invocation = source[source.index("$sourceProjectionArguments = @(") :]
        for token in (
            "-Module 'msplatform.applications.rf_simion_source'",
            "'--particles',$particlePath",
            "'--resolved-design',$frozenResolved",
            "'--source-family',$frozenSourceFamily",
            "'--operating-point',$OperatingPoint",
            "'--expected-source-family-sha256',$sourceFamilySha",
            "'--fly2',$flyPath",
            "'--source-states-lua',$sourceStatesLua",
            "-Arguments $sourceProjectionArguments",
            ") + $pairedSourceAuthorityArguments",
        ):
            self.assertIn(token, invocation)
        self.assertNotIn(
            "msplatform.applications.rf_simion_source --ion-table", source
        )
        self.assertIn("particle_source_metadata.json", source)
        self.assertIn("'--source',$particlePath", source)
        self.assertIn("particle_source_sha256", source)
        self.assertNotIn("Import-Csv", source)
        self.assertEqual(source.count("-Module 'msplatform.components.rf_multipole.particle_source_binding'"), 1)
        self.assertNotIn("'--validate-bundle'", source)
        selected = source[source.index("$canonicalEntry = @(") : source.index("$bindingArguments = @(")]
        self.assertIn("GetFullPath((Join-Path $liveBundleRoot", selected)
        self.assertIn("-eq $sourceParticlePath", selected)
        self.assertIn("$canonicalEntry.Count -ne 1", selected)
        self.assertIn("$requestedParticles = [int]$canonicalEntry[0].particle_count", selected)
        start = source.index("$bindingArguments = @(")
        frozen_binding = source[start : source.index("$bindingDocument =", start)]
        self.assertIn("'--bundle-metadata',$frozenBundleMetadata", frozen_binding)
        self.assertIn("'--expected-consumed',$particlePath", frozen_binding)
        self.assertNotIn("$bundleMetadataInput", frozen_binding)
        self.assertIn("-DistributionNames @('numpy','pyarrow')", frozen_binding)
        self.assertIn("'msplatform.io.release_state_table'", frozen_binding)
        self.assertIn("'--canonical-table-format',([string]$bindingDocument.canonical_table_format)", source)
        self.assertIn("'--expected-paired-table-sha256',([string]$bindingDocument.canonical10_sha256)", source)
        self.assertIn("$batchArguments = @($sourceProjectionArguments) + @(", source)
        self.assertIn("-Arguments $batchArguments", source)
        for field in (
            "source_ion11",
            "source_canonical10",
            "consumed_particle_table",
            "particle_bundle_metadata",
            "source_sample_family_sha256",
            "latent_sha256",
            "coordinate_mapping_version",
            "ion11_sha256",
            "canonical10_sha256",
            "canonical_table_format",
            "canonical_states_sha256",
            "ordered_particle_ids_sha256",
            "n1000_parent",
        ):
            self.assertIn(field, source)

    def test_bundle_binding_recomputes_both_representations(self) -> None:
        distribution = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "official_particle_source.json"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            metadata = generate_bundle(
                SOURCE_FAMILY, distribution, RESOLVED, root
            , policy_path=POLICY_PATH)
            canonical = root / "official_100amu_2eV_n100_canonical.parquet"
            result = resolve_binding(
                root / "paired_particle_bundle.json",
                SOURCE_FAMILY,
                distribution,
                RESOLVED,
                "official_100amu_2eV",
                100,
                "canonical10",
                canonical,
             policy_path=POLICY_PATH)
            entries = {
                entry["representation"]: entry
                for entry in metadata["artifacts"]
                if entry["operating_point_id"] == "official_100amu_2eV"
                and entry["particle_count"] == 100
            }
            self.assertEqual(result["representation"], "canonical10")
            self.assertEqual(result["consumed_sha256"], entries["canonical10"]["sha256"])
            self.assertEqual(result["ion11_sha256"], entries["ion11"]["sha256"])
            self.assertEqual(result["canonical_table_format"], "release_state_parquet_v1")
            for name in ("canonical_states_sha256", "ordered_particle_ids_sha256"):
                self.assertEqual(result[name], entries["canonical10"][name])
            self.assertEqual(
                result["source_sample_family_sha256"],
                metadata["sample_family_sha256"],
            )
            self.assertEqual(result["representation_equivalence"], "PASS")
            self.assertEqual(result["n1000_parent"], entries["canonical10"]["n1000_parent"])
            n1000 = resolve_binding(
                root / "paired_particle_bundle.json",
                SOURCE_FAMILY,
                distribution,
                RESOLVED,
                "official_100amu_2eV",
                1000,
                "canonical10",
                root / "official_100amu_2eV_n1000_canonical.parquet",
             policy_path=POLICY_PATH)
            self.assertEqual(n1000["particle_count"], 1000)
            self.assertIsNone(n1000["n1000_parent"])
            with self.assertRaisesRegex(ValueError, "differs from its bundle artifact"):
                resolve_binding(
                    root / "paired_particle_bundle.json",
                    SOURCE_FAMILY,
                    distribution,
                    RESOLVED,
                    "official_100amu_2eV",
                    100,
                    "canonical10",
                    root / "official_100amu_2eV_n100.ion",
                 policy_path=POLICY_PATH)

    def test_exploration_bundle_allows_an_explicit_nonstandard_particle_count(self) -> None:
        distribution = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "official_particle_source.json"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            metadata = generate_bundle(
                SOURCE_FAMILY, distribution, RESOLVED, root, particle_counts=[3]
            , policy_path=POLICY_PATH)
            self.assertEqual(metadata["particle_counts"], [3])
            result = resolve_binding(
                root / "paired_particle_bundle.json", SOURCE_FAMILY, distribution,
                RESOLVED, "official_100amu_2eV", 3, "canonical10",
                root / "official_100amu_2eV_n3_canonical.parquet",
             policy_path=POLICY_PATH)
            self.assertEqual(result["particle_count"], 3)
            self.assertIsNone(result["n1000_parent"])
        source = RUNNER.read_text(encoding="utf-8")
        self.assertIn(
            "if (-not $Exploration -and $expectedParticles -lt $minimumParticles)",
            source,
        )

    def test_live_and_frozen_bundle_bindings_reject_cross_root_mixing(self) -> None:
        distribution = PROJECT_ROOT / "variants" / "quadrupole" / "config" / "official_particle_source.json"
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            live = root / "live"
            frozen = root / "frozen"
            generate_bundle(SOURCE_FAMILY, distribution, RESOLVED, live, policy_path=POLICY_PATH)
            live_metadata = live / "paired_particle_bundle.json"
            live_canonical = live / "official_100amu_2eV_n100_canonical.parquet"
            live_result = resolve_binding(
                live_metadata,
                SOURCE_FAMILY,
                distribution,
                RESOLVED,
                "official_100amu_2eV",
                100,
                "canonical10",
                live_canonical,
             policy_path=POLICY_PATH)
            shutil.copytree(live, frozen)
            frozen_metadata = frozen / "paired_particle_bundle.json"
            frozen_canonical = (
                frozen / "official_100amu_2eV_n100_canonical.parquet"
            )
            frozen_result = resolve_binding(
                frozen_metadata,
                SOURCE_FAMILY,
                distribution,
                RESOLVED,
                "official_100amu_2eV",
                100,
                "canonical10",
                frozen_canonical,
             policy_path=POLICY_PATH)
            self.assertEqual(
                live_result["consumed_sha256"],
                frozen_result["consumed_sha256"],
            )
            with self.assertRaisesRegex(
                ValueError, "differs from its bundle artifact"
            ):
                resolve_binding(
                    frozen_metadata,
                    SOURCE_FAMILY,
                    distribution,
                    RESOLVED,
                    "official_100amu_2eV",
                    100,
                    "canonical10",
                    live_canonical,
                 policy_path=POLICY_PATH)

    def test_real_python_cli_preserves_canonical_coordinate_mapping(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "inputs with spaces [poison]"
            root.mkdir()
            particles = root / "particles.csv"
            fly2 = root / "particles.fly2"
            states = root / "source states.lua"
            write_canonical_source(particles)
            subprocess.run(
                [
                    sys.executable,
                    "-m",
                    "msplatform.applications.rf_simion_source",
                    "--particles",
                    str(particles),
                    "--resolved-design",
                    str(RESOLVED),
                    "--source-family",
                    str(SOURCE_FAMILY),
                    "--operating-point",
                    "official_100amu_2eV",
                    "--expected-source-family-sha256",
                    hashlib.sha256(SOURCE_FAMILY.read_bytes()).hexdigest(),
                    "--fly2",
                    str(fly2),
                    "--source-states-lua",
                    str(states),
                ],
                cwd=REPO_ROOT,
                check=True,
                capture_output=True,
                text=True,
                timeout=30,
            )
            fly_text = fly2.read_text(encoding="ascii")
            state_text = states.read_text(encoding="ascii")
            self.assertEqual(fly_text.count("standard_beam {"), 100)
            self.assertIn("position=vector(-2.22044604925e-16,0.2,0.1)", fly_text)
            self.assertIn("[1]={t=0,x=-2.22044604925e-16,y=0.2,z=0.1", state_text)
            self.assertIn("vy=0.05,vz=0.1,ke=2", state_text)

    def test_pre_solver_failure_finishes_failed_run_without_simion(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            particles = root / "empty canonical.csv"
            particles.write_text(",".join(COLUMNS) + "\n", encoding="utf-8")
            fixture_source = capacity_fixture_source(REPO_ROOT, root/"fixture_source")
            shutil.copytree(REPO_ROOT / "src/msplatform/adapters/simion/resources",
                            fixture_source / "src/msplatform/adapters/simion/resources", dirs_exist_ok=True)
            environment = private_host_environment()
            # Exercise the governed project layout in an isolated artifact tree.
            artifact_workspace = root / "artifacts"
            artifact_root = artifact_workspace / "components" / "rf_multipole_ion_optics"
            artifact_root.mkdir(parents=True)
            initialize_capacity_ledger(artifact_workspace, objects=[])
            run_id = "20260725_120000__test__simion__source-preflight"
            venv = root / "venv"
            # Reuse the gate's installed dependencies; the package under test
            # is the private capacity fixture, not a separately built wheel.
            subprocess.run(
                [sys.executable, "-m", "venv", "--system-site-packages", "--without-pip", str(venv)],
                check=True, capture_output=True, text=True, cwd=root, timeout=60,
            )
            selected_python = venv / "Scripts/python.exe"
            private_site = venv / "Lib/site-packages"
            dependency_sites = dict.fromkeys(
                str(Path(sysconfig.get_path(name)).resolve()) for name in ("purelib", "platlib")
            )
            (private_site / "gate_dependencies.pth").write_text(
                "\n".join(dependency_sites) + "\n", encoding="utf-8"
            )
            shutil.copytree(
                fixture_source / "src/msplatform",
                private_site / "msplatform", dirs_exist_ok=True,
            )
            origin = subprocess.run(
                [str(selected_python), "-I", "-B", "-c",
                 "import json,msplatform,pyarrow; print(json.dumps({"
                 "'msplatform':msplatform.__file__,'pyarrow':pyarrow.__file__}))"],
                check=True, capture_output=True, text=True, cwd=root, timeout=30,
            )
            import pyarrow
            origins = json.loads(origin.stdout)
            self.assertEqual(Path(origins["msplatform"]).resolve(),
                (private_site / "msplatform/__init__.py").resolve())
            self.assertEqual(Path(origins["pyarrow"]).resolve(), Path(pyarrow.__file__).resolve())
            store_root = root / "store"
            from tests.contracts.test_simion_layout_registration import registered_layout_fixture
            from msplatform.storage import ArtifactStore
            layout_reference = registered_layout_fixture(root/'layout-registration',ArtifactStore(store_root))
            host_state = root / "host_resources.sqlite3"
            limits = dict(wall_clock_seconds=120, transient_run_directory_bytes=268435456,
                process_tree_working_set_bytes=2147483648, minimum_system_available_memory_bytes=1048576,
                compact_final_retained_bytes=67108864, automatic_retry_count=0)
            stages = root / "stages.json"
            stages.write_text(json.dumps(dict(schema_version=1, role="execution_stage_policy", stages={
                "rf_interface_simion": dict(limits=limits, artifact_retention=dict(policy_version=1,
                    **{"class": "solver_review"}, reason="inert missing-source fixture"))})), encoding="utf-8")
            deployment = root / "environment.json"
            deployment.write_text(json.dumps(dict(schema_version=1, role="execution_environment",
                tools=dict(python=str(selected_python), powershell=shutil.which("pwsh")),
                policy=dict(host_state_path=str(host_state)),
                profiles=dict(test=dict(stage_policy_path=str(stages))))), encoding="utf-8")
            request = root/"missing-source-request.json"
            request.write_text(json.dumps(dict(solver="simion",
                scientific_mode=str(PROJECT_ROOT/"config/modes/quadrupole_transport_interface_readiness.json"),
                interface_contract=str(INTERFACE_CONTRACT), layout_template_reference=str(layout_reference),
                particle_table=str(particles), particle_bundle_metadata=str(root/"missing bundle.json"),
                source_family=str(SOURCE_FAMILY),
                particle_distribution=str(PROJECT_ROOT/"variants/quadrupole/config/official_particle_source.json"),
                solver_numerics_contract=str(PROJECT_ROOT/"variants/quadrupole/config/simion_solver_numerics.json"),
                operating_point="official_100amu_2eV")))
            result = subprocess.run(
                [str(selected_python), "-I", "-m", "msplatform.cli", "rf-interface-transport",
                 "--request", str(request), "--run-id", run_id,
                 "--workspace", str(root/"workspace"), "--execution-environment", str(deployment),
                 "--environment-profile", "test", "--artifact-root", str(store_root)],
                cwd=REPO_ROOT,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                env=environment,
                timeout=60,
            )
            process_diagnostics = (
                f"returncode={result.returncode}\n"
                f"stdout:\n{result.stdout}\n"
                f"stderr:\n{result.stderr}"
            )
            self.assertNotEqual(result.returncode, 0, process_diagnostics)
            self.assertNotIn("STATUS=PASS", result.stdout)
            from msplatform.storage import ArtifactStore
            store = ArtifactStore(store_root)
            native = store.native_run_status(run_id)
            self.assertIsNotNone(native, process_diagnostics)
            run = store.asset_status(native["asset_id"])["path"] / "runs" / run_id
            for filename in ("run_config.json", "summary.json", "run_manifest.json"):
                self.assertTrue(
                    (run / filename).is_file(),
                    f"missing failed-run {filename}\n{process_diagnostics}",
                )
            summary = json.loads((run / "summary.json").read_text(encoding="utf-8"))
            manifest = json.loads(
                (run / "run_manifest.json").read_text(encoding="utf-8")
            )
            self.assertEqual(summary["status"], "failed")
            self.assertIn("bundle metadata is missing", summary["failure_reason"].lower())
            self.assertEqual(manifest["status"], "failed")
            self.assertFalse(any((run / "simion").glob("*.pa0")))
            self.assertFalse((run/"inputs/simion_layout_template").exists())
            verification = subprocess.run(
                [sys.executable, "-c", "from msplatform.execution.manifest_verification import main; from msplatform.adapters.simion.native_completion import retention_api; main(retention_api=retention_api)", str(run/"run_manifest.json"),
                 "--require-status", "failed", "--require-local-run-config"],
                cwd=fixture_source, env=environment, capture_output=True, text=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(verification.returncode, 0, verification.stdout+verification.stderr+"\n"+
                (run/"run_manifest.json").read_text(encoding="utf-8-sig"))

    def test_execution_failure_and_physical_decision_are_separate(self) -> None:
        source = RUNNER.read_text(encoding="utf-8")
        self.assertIn("SIMION transport execution integrity failed", source)
        self.assertIn("$physicalDecision = if", source)
        self.assertIn("physical_decision=$physicalDecision", source)
        self.assertIn("EXECUTION=PASS DECISION=$physicalDecision", source)
        self.assertIn("Write-RfStoreWorkerCompletion", source)
        self.assertNotIn("Complete-RunArtifactPowerShellOwner", source)
        integrity = source[
            source.index("if ($summary.particles -ne $expectedParticles")
            : source.index("$physicalDecision = if")
        ]
        self.assertNotIn("summary.transmission", integrity)
        self.assertNotIn("-ge 0.8", source)
        self.assertIn(
            "$summary.transmission -ge $minimumTransmission",
            source,
        )
        self.assertIn("$ScientificModePath", source)
        self.assertNotIn("config/modes/quadrupole_transport_interface_readiness.json", source)
        self.assertIn(
            "-LiteralPath $frozenMode -Raw -Encoding UTF8 | ConvertFrom-Json",
            source,
        )
        self.assertIn("minimum_transmission = $minimumTransmission", source)
        self.assertNotIn("Complete-FailedRun", source)
        self.assertLess(source.index("try {"), source.index("$sourceParticlePath"))


if __name__ == "__main__":
    unittest.main()
