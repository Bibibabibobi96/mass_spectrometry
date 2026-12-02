"""Managed pulse owner regression; vendor boundaries use explicit inert files."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from tests.workflows.paired_accelerator import test_paired_accelerator_pulse_preparation as preparation_tests

ROOT = Path(__file__).resolve().parents[3]
OWNER = ROOT / 'src/msplatform/workflows/resources/paired_accelerator_pulse_controller.ps1'


def selected_python(root, package_root):
    python_home=root/'python'
    subprocess.run([sys._base_executable,'-m','venv','--system-site-packages',str(python_home)],
                   check=True,capture_output=True,text=True,timeout=60,cwd=ROOT)
    executable=python_home/'Scripts/python.exe'
    parent_site_packages=next(Path(path) for path in sys.path if (Path(path)/'referencing').is_dir())
    (python_home/'Lib/site-packages/selected-msplatform.pth').write_text(
        str(package_root.parent)+'\n'+str(parent_site_packages)+'\n',encoding='utf-8')
    return executable


class PairedPulseOwnerTests(unittest.TestCase):
    def test_baseline_reuse_rebinds_ancestor_outputs_from_hashtable_cases(self):
        script=r'''param($Owner)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$ast=[Management.Automation.Language.Parser]::ParseFile($Owner,[ref]$null,[ref]$null)
$loop=$ast.Find({param($n)$n-is[Management.Automation.Language.ForEachStatementAst]-and$n.Extent.Text.StartsWith('foreach($unit in $continuation.workbench.batches)')},$true)
if($null-eq$loop){throw 'owner rebinding missing'}
$continuation=@{workbench=@{batches=@(@{continuation_source=@{terminal_outputs=@(@{path='ancestor.log'},@{path='ancestor.fact'})}},@{case_id='new'})}}
$config=@{inputs=@{}};$reuseIndex=0
. ([scriptblock]::Create($loop.Extent.Text))
if($config.inputs.reused_baseline_0-ne'ancestor.log'-or$config.inputs.reused_baseline_1-ne'ancestor.fact'){throw 'ancestor evidence not rebound'}
exit 0
'''
        with tempfile.TemporaryDirectory() as directory:
            wrapper=Path(directory)/'rebind.ps1';wrapper.write_text(script,encoding='utf-8')
            result=subprocess.run(['pwsh','-NoProfile','-File',str(wrapper),str(OWNER)],cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def test_public_replay_launches_only_missing_units(self):
        script=r'''param($Owner,$Root,$Scenario)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$ast=[Management.Automation.Language.Parser]::ParseFile($Owner,[ref]$null,[ref]$null)
$branch=$ast.Find({param($n)$n-is[Management.Automation.Language.IfStatementAst]-and$n.Clauses[0].Item1.Extent.Text-eq'-not$reusedReplay'-and$n.Extent.Text.Contains('plan_simion_replay_continuation')},$true)
if($null-eq$branch){throw 'public replay branch missing'}
$package=@{native_path_preparation=@{calls=0;elapsed_seconds=0.;transport_bytes=0};run_config=(Join-Path $Root 'run_config.json');artifact_run_dir=$Root;result_dir=$Root}
'{"inputs":{}}'|Set-Content $package.run_config
$workbench=[pscustomobject]@{batches=@([pscustomobject]@{case_id='a'},[pscustomobject]@{case_id='b'})}
$Python='unused';$RepoRoot='unused';$frozen=@{execution_root='unused'};$planPath='unused';$stagesPath='unused';$workbenchPath=Join-Path $Root 'workbench.json';$dispatchPath='unused'
$PredecessorManifest='parent';$reusedReplay=$false;$nativeExecuted=$false;$lease=@{};$budget=@{host_budgets=@{simion_flight=@{}}};$script:starts=@()
function Invoke-PulsePython {param($Code,$Arguments)
 if($Code.Contains('plan_simion_replay_continuation')){
  $second=if($Scenario-eq'zero'){'reuse'}else{'replay'}
  return @{plan_record=@{path='plan'};plan=@{units=@(@{key='a';action='reuse';terminal_outputs=@(@{path='old-a.log'})},@{key='b';action=$second;terminal_outputs=@(@{path='old-b.log'})})}}
 }
 return @{}
}
function Write-RunJson {param($Path,$Value,$Depth) $Value|ConvertTo-Json -Depth 30|Set-Content $Path}
function New-FrontendFlightSpecification {param($Package,$Case,$SimionExe) return @{name=$Case.case_id}}
function Set-PairedStage {param($Name);if($Name-notin@('default_replay','collect_replay')){throw 'Unexpected replay stage'}}
function Update-HostResourceStage {param($Lease,$Stage,$Budget,$RetainedMemoryBytes) return @{}}
function Get-HostResourceBudget {param($Role,$Stage) return @{}}
function Invoke-ResourceBudgetedProcesses {param($DispatchPlanPath,$RunDir,$UsagePath,$ProcessSpecifications,$OnProcessCompleted) $script:starts=@($ProcessSpecifications|ForEach-Object{$_.name});return @{resource_budget_exceeded=$false;processes=@(@{name='b';exit_code=0})}}
function Complete-ResourceUsage {param($RunDir,$UsagePath)}
$SimionExe='unused'
. ([scriptblock]::Create($branch.Extent.Text))
$expect=if($Scenario-eq'zero'){''}else{'b'}
if(($script:starts-join',')-ne$expect){throw 'incorrect replay launch set'}
if($workbench.batches[0].default_replay_stdout-ne'old-a.log'){throw 'lost reused output'}
exit 0
'''
        with tempfile.TemporaryDirectory() as directory:
            wrapper=Path(directory)/'replay.ps1';wrapper.write_text(script,encoding='utf-8')
            for scenario in ('partial','zero'):
                result=subprocess.run(['pwsh','-NoProfile','-File',str(wrapper),str(OWNER),directory,scenario],
                    cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=30)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)

    def invoke(self, arguments: list[str], *, timeout: int = 180):
        return subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', *arguments], cwd=ROOT,
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout, check=False)

    def test_native_authorization_fails_before_run_or_vendor(self):
        from unittest.mock import patch
        from msplatform.storage import ArtifactStore
        from msplatform.workflows.paired_accelerator_pulse import store_workflow
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request = root / 'request.json'
            request.write_text('{}')
            store = ArtifactStore(root / 'store')
            with patch.object(store_workflow, 'standalone_native_store') as native:
                with self.assertRaisesRegex(ValueError, 'requires SolverAuthorized'):
                    store_workflow.run_paired_pulse_comparison(None, artifact_store=store,
                        request_path=request, run_id='20261026_060000__test__python__paired-pulse-auth',
                        committed_new_bytes=1024)
            native.assert_not_called()

    def test_public_dry_run_freezes_selected_source_without_native_payloads(self):
        from msplatform.execution.context import ExecutionContext
        from msplatform.execution.resources import resource_path
        from msplatform.storage import ArtifactStore
        from msplatform.workflows.paired_accelerator_pulse.store_workflow import run_paired_pulse_comparison
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'fixture').mkdir()
            request, _, _, _ = preparation_tests.PairedPulsePreparationTests().fixture(root / 'fixture')
            python = selected_python(root, ROOT / 'src/msplatform')
            simion = root / 'simion.exe'
            simion.write_bytes(b'inert executable identity; never launched')
            context = ExecutionContext(workspace=root / 'workspace', python_executable=python,
                powershell_executable=Path(shutil.which('pwsh')), tools={'simion': simion},
                host_state_path=Path(os.environ['MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH']), policy_path=resource_path('host_resource_policy.json'),
                execution_root=root / 'aliases')
            store = ArtifactStore(root / 'store')
            run_id = '20261026_060001__test__python__paired-pulse-store'
            result = run_paired_pulse_comparison(context, artifact_store=store, request_path=request,
                run_id=run_id, committed_new_bytes=256 * 1024**2, dry_run=True, repository_root=ROOT)
            self.assertEqual(result['status'], 'success')
            stage = store.asset_status(result['native_stage_asset_ids'][0])
            run = Path(stage['path']) / 'runs' / run_id
            summary = json.loads((run / 'summary.json').read_text(encoding='utf-8-sig'))
            self.assertEqual(summary['particle_count'], 100)
            self.assertFalse(summary['native_executed'])
            self.assertEqual(summary['scientific_result'], 'preparation_only')
            self.assertEqual(json.loads((run / 'run_manifest.json').read_text())['status'], 'success')
            plan = json.loads((run / 'inputs/pulse/paired_accelerator_pulse_plan.json').read_text())
            self.assertEqual(plan['selected_particle_ids'], list(range(100, 0, -1)))
            self.assertTrue(Path(plan['source_csv']['path']).is_file())
            self.assertFalse(any(run.rglob('*.mph')))
            self.assertFalse(any(run.rglob('*.pa')))
            frozen = run / 'inputs/runtime_snapshot'
            installed_adapter = frozen / 'src/msplatform/adapters/simion/resources/paired_accelerator_pulse.lua'
            self.assertEqual(installed_adapter.read_bytes(), (ROOT / 'src/msplatform/adapters/simion/resources/paired_accelerator_pulse.lua').read_bytes())
            controller = frozen / 'src/msplatform/workflows/resources/paired_accelerator_pulse_controller.ps1'
            self.assertEqual(controller.read_bytes(), OWNER.read_bytes())
            self.assertFalse((frozen / 'src/msplatform/workflows/resources/paired_accelerator_pulse.ps1').exists())
            self.assertFalse((frozen / 'projects/single_reflection_oa_tof_mass_analyzer/simion/paired_accelerator_pulse.lua').exists())

    def test_predecessor_reuses_completed_stages_and_only_runs_missing_fly(self):
        script = r'''param($Owner,$PublicRepo,$Python,$Root,$Completed)
$ErrorActionPreference='Stop'
. (Join-Path $PublicRepo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Owner,[ref]$tokens,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$ownerBody=@($ast.FindAll({param($n)$n-is[Management.Automation.Language.TryStatementAst]-and$null-ne$n.Finally},$false))[0]
$native=@($ownerBody.Body.Statements|Where-Object{$_.Extent.Text.StartsWith('if(-not$DryRun){')-and$_.Extent.Text.Contains('Invoke-FrontendFlightPhase')})[0]
$execute=[scriptblock]::Create(($native.Clauses[0].Item2.Statements.Extent.Text-join"`n"))
$RepoRoot=Join-Path $Root repo
$packageRoot=Join-Path $RepoRoot 'src/msplatform'
$run=Join-Path $Root run
foreach($name in @('inputs','logs','results','comsol','simion')){$null=New-Item -ItemType Directory -Path (Join-Path $run $name) -Force}
$comsolStub=Join-Path $RepoRoot 'src/msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1'
$null=New-Item -ItemType Directory -Path (Split-Path -Parent $comsolStub) -Force
Copy-Item (Join-Path $PublicRepo 'src/msplatform/adapters/comsol/launcher/resolve_comsol_64.ps1') (Join-Path (Split-Path $comsolStub) 'resolve_comsol_64.ps1')
$env:COMSOL_64_ROOT=Join-Path $Root 'TEST_ONLY_COMSOL';$env:MATLAB_R2025B_ROOT=Join-Path $Root 'TEST_ONLY_MATLAB'
$null=New-Item -ItemType Directory -Path (Join-Path $env:COMSOL_64_ROOT 'bin/win64') -Force
[IO.File]::WriteAllText((Join-Path $env:COMSOL_64_ROOT 'bin/win64/comsolmphserver.exe'),'TEST_ONLY_NEVER_EXECUTED')
$script:HostResourceExecutionContext=@{workspace=$Root;python_executable=$Python;host_state_path=(Join-Path $Root host.sqlite3);policy_path=(Join-Path $PublicRepo 'src/msplatform/execution/resources/host_resource_policy.json')}
[IO.File]::WriteAllText($comsolStub,('param($TaskScript,$ReportPath,$ResourceBudgets,$RunId,$Limits,$RunDir,$UsagePath,$CompletionPath,$HostContextJson,$WorkingDirectory,$ComsolLauncherPath,$MatlabRootPath);[IO.File]::WriteAllText($CompletionPath,''{{"operations":[],"host_release":{{"inherited":false,"token":"TEST_ONLY_NO_NATIVE","result":{{"status":"released","token":"TEST_ONLY_NO_NATIVE"}},"error":null}}}}'');if($null-eq$Limits-or$UsagePath-ne(Join-Path $RunDir ''logs/comsol.resource_usage.json'')-or$ReportPath-ne(Join-Path $RunDir ''logs/comsol_bootstrap.txt'')){{throw ''Owner omitted canonical budget observation''}};[IO.File]::WriteAllText(''{0}'',''TEST_ONLY_NATIVE_MODEL_BOUNDARY'');$global:LASTEXITCODE=0' -f (Join-Path $Root 'native_model_called').Replace("'","''")))
$generation=Join-Path $Root 'generation';$null=New-Item -ItemType Directory $generation
$publication=Join-Path $run 'inputs/publication.json'
Write-RunJson -Path $publication -Value @{generation_directory=$generation;cache_key='TEST_ONLY_CACHE_IDENTITY'}
$null=New-Item -ItemType Directory -Path (Join-Path $Root 'original_producer')
$nativeModelPath=Join-Path $Root 'original_producer/saved-cpt.mph';[IO.File]::WriteAllText($nativeModelPath,'TEST_ONLY INERT MODEL; NEVER OPENED AS NATIVE')
$staticModelPath=Join-Path $Root 'static-field.mph';[IO.File]::WriteAllText($staticModelPath,'TEST_ONLY_STATIC_MODEL')
$priorResults=Join-Path $Root 'prior_simion.json';[IO.File]::WriteAllText($priorResults,'{"TEST_ONLY":true}')
$null=New-Item -ItemType Directory -Path (Join-Path $Root 'predecessor')
$PredecessorManifest=Join-Path $Root 'predecessor/run_manifest.json';[IO.File]::WriteAllText($PredecessorManifest,'{"TEST_ONLY":true}')
$configPath=Join-Path $run 'run_config.json';Write-RunJson -Path $configPath -Value @{inputs=@{}}
$package=@{python=$Python;execution_alias=$null;execution_path_capacity=$null;native_path_preparation=@{calls=0;elapsed_seconds=0.;transport_bytes=0};run_dir=$run;artifact_run_dir=$run;input_dir=(Join-Path $run inputs);result_dir=(Join-Path $run results);log_dir=(Join-Path $Root 'removed_execution_alias/logs');run_config=$configPath}
$plan=@{model=@{path=$staticModelPath;bytes=(Get-Item $staticModelPath).Length;sha256=(Get-FileHash $staticModelPath -Algorithm SHA256).Hash};input_records=@{simion_field_publication=@{path=$publication}}}
$planPath=Join-Path $run 'inputs/plan.json'
$frozen=@{execution_root=$PublicRepo};$capacity=@{lease_id='TEST_ONLY';owner='TEST_ONLY'};$lease=@{token='TEST_ONLY'}
$pathContext=@{host_resource_state_path=(Join-Path $Root 'host.json')}
$RunId='TEST_ONLY_OWNER_BRANCH';$SimionExe=Join-Path $Root 'never-executed.exe';[IO.File]::WriteAllText($SimionExe,'TEST_ONLY')
$ExecutionBudgetPath=Join-Path $Root 'budget.json';$budgetPath=$ExecutionBudgetPath
Write-RunJson -Path $ExecutionBudgetPath -Value @{committed_new_bytes=10000;limits=@{wall_clock_seconds=100;transient_run_directory_bytes=10000;process_tree_working_set_bytes=10000;minimum_system_available_memory_bytes=10000;compact_final_retained_bytes=10000};host_budgets=@{simion_flight=@{};comsol=@{}}}
$script:simionCalls=0;$script:replayCalls=0;$script:modelVerifications=0;$script:collected=0
. (Join-Path $PublicRepo 'src/msplatform/adapters/simion/resources/frontend_flight_support.ps1')
$oldIob=Join-Path $Root 'original.iob';[IO.File]::WriteAllText($oldIob,'TEST_ONLY_ORIGINAL_IOB_IDENTITY')
$sourceReceipt=Join-Path $Root 'original_case.json';[IO.File]::WriteAllText($sourceReceipt,'TEST_ONLY_READONLY_SOURCE_RECEIPT')
$case=[pscustomobject]@{index=1;case_id='borrowed';count=2;expected_particle_ids=@(100,99);source_row_range=@(1,2);simion_particle_id_offset=0;merge_offset=0;iob_path=$oldIob;working_directory=$Root;environment=@{};stdout='TEST_ONLY_original.stdout';stderr='TEST_ONLY_original.stderr';fly_arguments=@('--nogui','--noprompt','fly',$oldIob);receipt_path=$sourceReceipt;control_records=@(@{path=$oldIob});iob_reopen_record=@{path=$priorResults}}
$oldWorkbench=Join-Path $Root 'prior_workbench.json';Write-RunJson -Path $oldWorkbench -Value @{batches=@($case)} -Depth 100
$oldDispatch=Join-Path $Root 'prior_dispatch.json';Write-RunJson -Path $oldDispatch -Value @{TEST_ONLY=$true}
function Invoke-PulsePython {
 param($Code,$Arguments)
 if($Code.Contains('load_completed_pulse_stages')){
  $baseline=$null;$replay=$null;$particle=$null;$exports=$null
  if($Completed-ne'cpt_only'){$baseline=@{collection=@{path=$priorResults};samples=@{path=$priorResults};logs=@();workbench=@{path=$oldWorkbench};dispatch=@{path=$oldDispatch};field=@{path=(Join-Path $generation 'paired_static_on.pa');cache_key='TEST_ONLY_CACHE_IDENTITY';generation_directory=$generation}}}
  if($Completed-in@('simion_done','all_done','analysis_only')){$replay=@{comparison=@{path=$priorResults};samples=@{path=$priorResults};logs=@()}}
  if($Completed-in@('cpt_only','all_done','analysis_only')){$particle=@{path=$nativeModelPath;bytes=(Get-Item $nativeModelPath).Length;sha256=(Get-FileHash $nativeModelPath -Algorithm SHA256).Hash}}
  if($Completed-eq'analysis_only'){$exports=@{particles=@{path=$priorResults};initial=@{path=$priorResults};native_facts=@{path=$priorResults};plan=@{path=$configPath}}}
  return @{particle_model=$particle;particle_exports=$exports;simion_baseline=$baseline;simion_replay=$replay}
 }
 if($Code.Contains('materialize_simion_continuation')){return $null}
  if($Code.Contains('plan_simion_replay_continuation')){return $null}
 if($Code.Contains('compare_paired_accelerator_pulse')){return @{TEST_ONLY=$true}}
 if($Code.Contains('validate_pa_family_cache_generation')){return @{files=@(@{name='paired_static_on.pa';bytes=10;sha256='TEST_ONLY'})}}
 if($Code.Contains('collect_simion_batches')){$script:collected++;return @{TEST_ONLY=$true}}
 if($Code.Contains('materialize_comsol_task')){return @{matlab='TEST_ONLY_NOT_EXECUTED.m'}}
 if($Code.Contains('verify_record')){$script:modelVerifications++;if(($Arguments[0]|ConvertFrom-Json).path-ne$(if($Completed-in@('cpt_only','all_done')){$nativeModelPath}else{$staticModelPath})){throw 'Wrong actual model selected'};return @{}}
 throw "Unexpected owner scientific call: $Code"
}
function Update-ArtifactWorkflowCapacitySession {
 param($Python,$RepoRoot,$Session,$RemainingCommittedNewBytes,$ProtectedPaths,$ProtectedCacheKeys)
 if($reusedParticleSolution-and$ProtectedPaths-notcontains$nativeModelPath){throw 'Actual ancestor CPT model is not protected'}
 return @{session=$Session}
}
function Protect-ImmutablePaSource {param($Source,$ExpectedBytes,$ExpectedSha256)return @{path=$Source}}
function Enter-HostResourceStage {param($StatePath,$Role,$Stage,$Budget,$RunId);if($StatePath-ne$pathContext.host_resource_state_path){throw 'Frozen host identity omitted'};return @{token='TEST_ONLY'}}
function Update-HostResourceStage {param($Lease,$Stage,$Budget,$RetainedMemoryBytes)return $Lease}
function Exit-HostResourceStage {param($Lease)}
function Get-HostResourceBudget {param($Role,$Stage)return @{}}
function Register-PulseInputs {}
function Set-PairedStage {param($Name);$script:stage=$Name}
function Close-PairedHostStage {$script:lease=$null}
$writersStopped=$true;$writerUnknown=$false;$hostReleaseUnknown=$false
$nativeOperations=[Collections.Generic.List[object]]::new();$resourceReleases=[Collections.Generic.List[object]]::new()
function Invoke-FrontendFlightPhase {param($RunDirectory,$ProjectRunsRoot,$RepoRoot,$Python,$RuntimeModule,$SimionExe,$Limits,$Phase,$RuntimeInputArguments,$WorkbenchReceiptPath,$IobVerification,$OnProcessCompleted,$NativeOperations,$NativeResourceReleaseId)$script:simionCalls++;return @{batches=@($case);native_process_records=@(@{TEST_ONLY=$true})}}
function Invoke-ResourceBudgetedProcesses {
 param($DispatchPlanPath,$RunDir,$UsagePath,$ProcessSpecifications,$OnProcessCompleted)
 if($ProcessSpecifications.Count-ne1-or$ProcessSpecifications[0].argument_list[-1]-ne$oldIob){throw 'Replay did not use the original saved IOB defaults'}
 $expectedStdout=Join-Path $run 'logs/borrowed.replay.stdout.log'
 $expectedStderr=Join-Path $run 'logs/borrowed.replay.stderr.log'
 if($case.default_replay_stdout-ne$expectedStdout-or$case.default_replay_stderr-ne$expectedStderr){throw 'Replay records retained a temporary execution alias'}
 if($ProcessSpecifications[0].stdout-ne$expectedStdout-or$ProcessSpecifications[0].stderr-ne$expectedStderr){throw 'Replay execution logs differ from canonical records'}
 $script:replayCalls++;return @{resource_budget_exceeded=$false;processes=@()}
}
function Complete-ResourceUsage {param($RunDir,$UsagePath)}
function Confirm-PulseIobVerification {}
$reusedParticleSolution=$false;$reusedBaseline=$false;$reusedReplay=$false;$reusedParticleExports=$false;$nativeExecuted=$false;$paGuards=@();$guard=$null
. $execute
if($script:modelVerifications-ne$(if($Completed-eq'analysis_only'){0}else{1})-or$reusedParticleSolution-ne($Completed-in@('cpt_only','all_done','analysis_only'))){throw 'Wrong saved/new CPT model consumption'}
$expectedBaseline=if($Completed-eq'cpt_only'){1}else{0}
$expectedReplay=if($Completed-in@('simion_done','all_done','analysis_only')){0}else{1}
if($script:simionCalls-ne$expectedBaseline-or$script:replayCalls-ne$expectedReplay){throw 'A complete Fly was repeated or missing Fly skipped'}
if($script:collected-ne($expectedBaseline+$expectedReplay)){throw 'A completed native phase was collected again'}
if((Test-Path -LiteralPath (Join-Path $Root 'native_model_called'))-eq($Completed-eq'analysis_only')){throw 'Analysis-only entered native model loader, or missing CPT did not execute'}
if($Completed-eq'analysis_only'-and$nativeExecuted){throw 'Analysis-only falsely reported native execution'}
if([IO.File]::ReadAllText($sourceReceipt)-ne'TEST_ONLY_READONLY_SOURCE_RECEIPT'-or[IO.File]::ReadAllText($oldIob)-ne'TEST_ONLY_ORIGINAL_IOB_IDENTITY'){throw 'Read-only predecessor controls changed'}
'TEST_ONLY_RECOVERY_BRANCH=PASS'
'''
        for completed in ('baseline_only', 'simion_done', 'cpt_only', 'all_done', 'analysis_only'):
            with self.subTest(completed=completed), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                wrapper = root / 'source_branch.ps1'
                wrapper.write_text(script, encoding='utf-8', newline='\n')
                result = self.invoke(['-File', str(wrapper), str(OWNER), str(ROOT), sys.executable, str(root), completed])
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn('TEST_ONLY_RECOVERY_BRANCH=PASS', result.stdout)

    def test_iob_callback_reopens_before_fly_and_keeps_original_control_identities(self):
        script = r'''param($Owner,$RepoRoot,$Python,$Root)
$ErrorActionPreference='Stop'
. (Join-Path $RepoRoot 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $RepoRoot 'src/msplatform/adapters/simion/resources/frontend_flight_support.ps1')
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Owner,[ref]$tokens,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$callback=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Confirm-PulseIobVerification'},$true)
. ([scriptblock]::Create($callback.Extent.Text))
$null=New-Item -ItemType Directory -Path (Join-Path $Root logs)
$paths=@('paired_pulse.lua','paired_pulse.fly2','build_iob.lua','build_spec.lua','paired_pulse.iob')|ForEach-Object{
 $path=Join-Path $Root $_;[IO.File]::WriteAllText($path,'TEST_ONLY_INERT_CONTROL_IDENTITY');$path}
$raw=&$Python -B -c 'import json,sys;from pathlib import Path;from msplatform.execution.retention import file_record;print(json.dumps([file_record(Path(p)) for p in sys.argv[1:]]))' @($paths[0..3])
if($LASTEXITCODE-ne0){throw 'Test controls could not be recorded'}
$case=[pscustomobject]@{case_id='batch_0001';working_directory=$Root;reopen_arguments=@('TEST_ONLY_REOPEN');iob_path=$paths[4];receipt_path=(Join-Path $Root receipt.json);control_records=@($raw|ConvertFrom-Json)}
$buildLog=Join-Path $Root 'logs/pulse.batch_0001.assembly.stdout.log'
[IO.File]::WriteAllText($buildLog,'PAIRED_ACCELERATOR_PULSE_IOB_BUILD=PASS TEST_ONLY')
$script:reopenCalls=0
$package=@{python=$Python;execution_alias=$null;execution_path_capacity=$null;artifact_run_dir=$Root;run_dir=$Root;native_path_preparation=@{calls=0;elapsed_seconds=0.0;transport_bytes=0L}}
$nativeOperations=[Collections.Generic.List[object]]::new();$lease=@{token='TEST_ONLY_INERT_CALLBACK'};$writersStopped=$true;$writerUnknown=$false
function Add-FrontendNativeOperation {param($NativeOperations,$NativeResourceReleaseId,$OperationId,$ProcessRecord,$ExceptionData);if($PSBoundParameters.ContainsKey('ExceptionData')){return};if($NativeResourceReleaseId-ne$lease.token-or$ProcessRecord.exit_code-ne0){throw 'Reopen completion was not passed through'} }
function Invoke-ResourceBudgetedProcess {
 param($Limits,$RunDir,$FilePath,$ArgumentList,$WorkingDirectory,$Environment,$UsagePath,$RedirectStandardOutput,$RedirectStandardError)
 if($ArgumentList[0]-ne'TEST_ONLY_REOPEN'){throw 'Unexpected native boundary'}
 $script:reopenCalls++
 [IO.File]::WriteAllText($RedirectStandardOutput,'PAIRED_ACCELERATOR_PULSE_IOB_VERIFY=PASS TEST_ONLY')
 return @{resource_budget_exceeded=$false;exit_code=0}
}
$arguments=@{Case=$case;Phase='pulse';RunDirectory=$Root;SimionExe='TEST_ONLY_NEVER_EXECUTED';Limits=@{};Python=$Python;RepoRoot=$RepoRoot}
Confirm-PulseIobVerification @arguments -Operation after_build -BuildResult @{exit_code=0}
if($script:reopenCalls-ne1-or$case.control_records.Count-ne5){throw 'Independent reopen or original control closure missing'}
Confirm-PulseIobVerification @arguments -Operation after_first_fly -BuildResult $null
if($script:reopenCalls-ne1){throw 'After-fly controls unnecessarily launched a second native reopen'}
[IO.File]::AppendAllText($paths[0],'TEST_ONLY_TAMPER')
$rejected=$false
try{Confirm-PulseIobVerification @arguments -Operation after_first_fly -BuildResult $null}catch{$rejected=$true}
if(-not$rejected){throw 'Post-fly source mutation was silently rebound'}
'TEST_ONLY_IOB_CALLBACK=PASS'
'''
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            wrapper = root / 'iob_callback.ps1'
            wrapper.write_text(script, encoding='utf-8', newline='\n')
            result = self.invoke(['-File', str(wrapper), str(OWNER), str(ROOT), sys.executable, str(root)])
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('TEST_ONLY_IOB_CALLBACK=PASS', result.stdout)


    def test_particle_task_is_prepared_once_before_fly_and_consumed_without_regeneration(self):
        """Actual owner factory/argv, with file-inspecting inert vendor boundaries."""
        script = r'''param($Owner,$Public,$Python,$Root,$Plan)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $Public 'src/msplatform/execution/resources/run_artifact_support.ps1')
$ast=[Management.Automation.Language.Parser]::ParseFile($Owner,[ref]$null,[ref]$null)
$function=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Invoke-PulsePython'},$true)
Invoke-Expression $function.Extent.Text
$headerNode=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$header'},$true)
. ([scriptblock]::Create($headerNode.Extent.Text))
$actualPython=${function:Invoke-PulsePython}
function Invoke-PulsePython {param($Code,$Arguments)
 $value=&$actualPython -Code $Code -Arguments $Arguments
 if($value.matlab){$script:taskCalls++;$script:taskPath=[string]$value.matlab;$script:taskText=Get-Content $value.matlab -Raw}
 return $value
}
$task=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$tasks'-and$n.Right.Extent.Text.Contains('materialize_comsol_task')},$true)
$flight=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$workbench'-and$n.Right.Extent.Text.Contains('Invoke-FrontendFlightPhase')},$true)
$comsol=$ast.Find({param($n)$n-is[Management.Automation.Language.CommandAst]-and@($n.CommandElements|Where-Object{$_-is[Management.Automation.Language.CommandParameterAst]-and$_.ParameterName-eq'TaskScript'}).Count-eq1},$true)
if($null-eq$task-or$null-eq$flight-or$null-eq$comsol){throw 'Actual task/consumer boundaries missing'}
$allTasks=@($ast.FindAll({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Right.Extent.Text.StartsWith('Invoke-PulsePython')-and$n.Right.Extent.Text.Contains('materialize_comsol_task')},$true))
if($allTasks.Count-ne1){throw 'Particle task has more than one generation call'}
$resolver=$ast.Find({param($n)$n-is[Management.Automation.Language.CommandAst]-and$n.InvocationOperator-eq'Dot'-and$n.Extent.Text.Contains("'resolve_comsol_64.ps1'")},$true)
$parameters=$ast.Find({param($n)$n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Left.Extent.Text-eq'$comsolLauncherParameters'},$true)
if($null-eq$resolver-or$null-eq$parameters){throw 'Actual COMSOL deployment boundary missing'}
$steps=@($task,$flight,$resolver,$parameters,$comsol)
$RepoRoot=Join-Path $Root consumer
$packageRoot=Join-Path $RepoRoot 'src/msplatform'
$launcher=Join-Path $RepoRoot 'src/msplatform/adapters/comsol/launcher/run_comsol_r2025b.ps1'
New-Item -ItemType Directory (Split-Path $launcher) -Force|Out-Null
Copy-Item (Join-Path $Public 'src/msplatform/adapters/comsol/launcher/resolve_comsol_64.ps1') (Join-Path (Split-Path $launcher) 'resolve_comsol_64.ps1')
$env:COMSOL_64_ROOT=Join-Path $Root 'TEST_ONLY_COMSOL';$env:MATLAB_R2025B_ROOT=Join-Path $Root 'TEST_ONLY_MATLAB'
New-Item -ItemType Directory -Path (Join-Path $env:COMSOL_64_ROOT 'bin/win64') -Force|Out-Null
[IO.File]::WriteAllText((Join-Path $env:COMSOL_64_ROOT 'bin/win64/comsolmphserver.exe'),'TEST_ONLY_NEVER_EXECUTED')
$script:HostResourceExecutionContext=@{workspace=$Root;python_executable=$Python;host_state_path=(Join-Path $Root host.sqlite3);policy_path=(Join-Path $Public 'src/msplatform/execution/resources/host_resource_policy.json')}
@'
param($TaskScript,$ReportPath,$ResourceBudgets,$RunId,$CompletionPath,$Limits,$RunDir,$UsagePath,$HostContextJson,$WorkingDirectory,$ComsolLauncherPath,$MatlabRootPath)
$context=ConvertFrom-Json -InputObject $HostContextJson -AsHashtable
if($context.workspace-ne$WorkingDirectory-or$ComsolLauncherPath-ne(Join-Path $env:COMSOL_64_ROOT 'bin/win64/comsolmphserver.exe')-or$MatlabRootPath-ne$env:MATLAB_R2025B_ROOT){throw 'Actual COMSOL deployment argv was not transported'}
[IO.File]::WriteAllText((Join-Path $RunDir 'results/task_consumed.txt'),$TaskScript)
'@|Set-Content $launcher -Encoding utf8
$frozen=@{execution_root=$Public};$budget=@{host_budgets=@{comsol=@{}};limits=@{}};$RunId='TEST_ONLY_TASK_TRANSPORT'
$runtimeInputs=@();$continuationArguments=@{};$SimionExe='NOT_EXECUTED';$lease=@{token='TEST_ONLY_NO_GRANT'}
$nativeOperations=[Collections.Generic.List[object]]::new()
function Confirm-PulseIobVerification {}
function Invoke-FrontendFlightPhase {
 param($Package,$RunDirectory,$ProjectRunsRoot,$RepoRoot,$Python,$RuntimeModule,$SimionExe,$Limits,$Phase,$RuntimeInputArguments,$WorkbenchReceiptPath,$IobVerification,$NativeOperations,$NativeResourceReleaseId,$OnProcessCompleted)
 if(-not$script:taskPath-or-not(Test-Path $script:taskPath)){throw 'Fly entered before particle task preparation'}
 if((Get-Content $script:taskPath -Raw)-cne$script:taskText){throw 'Early task changed before Fly'}
 $script:flyCalls++;return @{native_process_records=@()}
}
$cases=@()
foreach($scenario in @('new','saved','missing_plan')){
 $directory=Join-Path $Root $scenario
 foreach($name in @('inputs','results','logs','comsol')){New-Item -ItemType Directory (Join-Path $directory $name) -Force|Out-Null}
 $planPath=Join-Path $directory 'inputs/plan.json'
 if($scenario-ne'missing_plan'){Copy-Item $Plan $planPath}
 $savedParticle=if($scenario-eq'saved'){Join-Path $directory 'original saved CPT.mph'}else{''}
 $package=@{artifact_run_dir=$directory;run_config=(Join-Path $directory 'run_config.json');log_dir=(Join-Path $directory logs)}
 $workbenchPath=Join-Path $directory 'results/workbench.json';$dispatchPath=Join-Path $directory 'results/dispatch.json'
 $comsolCompletion=Join-Path $directory 'completion.json';$stage='pure_task'
 $script:taskCalls=0;$script:flyCalls=0;$script:taskPath='';$script:taskText='';$failed=$false
 try{foreach($node in $steps|Sort-Object {$_.Extent.StartOffset}){. ([scriptblock]::Create($node.Extent.Text))}}
 catch{if($scenario-ne'missing_plan'-or$_.Exception.Message-notlike'*FileNotFoundError*'){throw};$failed=$true}
 if($scenario-eq'missing_plan'){
  if(-not$failed-or$script:flyCalls-ne0-or$script:taskCalls-ne0){throw 'Missing plan reached native work'}
 }else{
  if($script:taskCalls-ne1-or$script:flyCalls-ne1){throw 'Task preparation was skipped/repeated'}
  if((Get-Content (Join-Path $directory 'results/task_consumed.txt') -Raw)-cne$script:taskPath){throw 'COMSOL consumed a different task'}
  if((Get-Content $script:taskPath -Raw)-cne$script:taskText){throw 'Task was rewritten after Fly'}
  if($savedParticle-and-not$script:taskText.Contains($savedParticle.Replace('\','/'))){throw 'Saved CPT source was not transported'}
 }
 $cases+=@{scenario=$scenario;task_calls=$script:taskCalls;fly_calls=$script:flyCalls;rejected=$failed}
}
$cases|ConvertTo-Json -Compress
'''
        from tests.workflows.paired_accelerator import test_paired_accelerator_pulse_runtime as runtime_tests
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            plan, _, _ = runtime_tests.fixture(root)
            wrapper = root / 'early_particle_task.ps1'
            wrapper.write_text(script, encoding='utf-8')
            result = subprocess.run(['pwsh', '-NoProfile', '-File', str(wrapper), str(OWNER),
                str(ROOT), sys.executable, str(root), str(plan)], cwd=ROOT,
                capture_output=True, text=True, encoding='utf-8', timeout=60)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)


if __name__ == '__main__':
    unittest.main()
