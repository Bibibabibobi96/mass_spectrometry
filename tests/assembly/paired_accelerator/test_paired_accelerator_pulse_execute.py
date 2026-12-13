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

ROOT = Path(__file__).resolve().parents[3]
OWNER = ROOT / 'src/msplatform/applications/resources/paired_pulse_phase.ps1'
RETIRED_BASELINE = ROOT / 'src/msplatform/adapters/simion/resources/run_paired_pulse_baseline.ps1'
REPLAY = ROOT / 'src/msplatform/adapters/simion/resources/run_paired_pulse_replay.ps1'
IOB = ROOT / 'src/msplatform/adapters/simion/resources/paired_pulse_iob_verification.ps1'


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
    def test_public_cli_prepare_binds_current_store_without_vendor(self):
        from msplatform.applications.paired_static_preparation import prepare as prepare_static
        from msplatform.applications.paired_accelerator_pulse import _read_pulse_source
        from msplatform.execution.resources import resource_path
        from msplatform.storage import ArtifactStore
        from tests.assembly.paired_accelerator.test_paired_pulse_current_static_source import publish_current_static_fixture
        from tests.contracts.test_paired_current_prepared_model import current_prepared_fixture
        from tests.contracts.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / 'store')
            witness = CurrentPairedPulseObservationTests()
            self.addCleanup(witness.doCleanups)
            witness.setUp()
            trajectory = witness.publish_in_store(store)
            static = root / 'static'
            (static / 'comsol').mkdir(parents=True)
            (static / 'results').mkdir()
            reference = {'manifest': {'path': 'inert-test-manifest', 'bytes': 1, 'sha256': '0' * 64}, 'product_id': 'model'}
            static_author, model_path = current_prepared_fixture(root, reference)
            static_request = root / 'static.json'
            static_request.write_text(json.dumps(static_author), encoding='utf8')
            prepare_static(static_request, static / 'inputs/bvp', prepared_model_path=model_path, prepared_model_reference=reference)
            static_plan = static / 'inputs/bvp/paired_accelerator_static_field_plan.json'
            (static / 'run_config.json').write_text(json.dumps({'inputs': {'plan': str(static_plan)}}), encoding='utf8')
            (static / 'comsol/paired_accelerator_static.mph').write_bytes(b'inert model, never opened by a solver')
            _, static_manifest, _, _ = publish_current_static_fixture(root, static, artifact_store=store)
            request = root / 'pulse.json'
            off = witness.time + witness.model['drive']['pulse']['width_us']
            request.write_text(json.dumps(dict(schema_version=2, role='paired_accelerator_pulse_request',
                static_field_manifest=static_manifest, source=dict(trajectory=trajectory, instance_id=witness.oa,
                    frame_id=witness.frame, capture_time_us=witness.time), observation_times_us=[witness.time, off, off + 1],
                numerics=dict(maximum_step_us=.1, relative_tolerance=1e-5, absolute_tolerance=1e-6,
                              simion_trajectory_quality=10))), encoding='utf8')
            python = selected_python(root, ROOT / 'src/msplatform')
            simion = root / 'simion.exe'
            simion.write_bytes(b'inert executable identity; never launched')
            stage_policy = root / 'stage.json'
            stage_policy.write_text('{}', encoding='utf8')
            environment = root / 'environment.json'
            environment.write_text(json.dumps(dict(schema_version=1, role='execution_environment',
                tools=dict(python=str(python), powershell=shutil.which('pwsh'), simion=str(simion)),
                policy=dict(host_state_path=str(root / 'host.sqlite3'),
                    policy_path=str(resource_path('host_resource_policy.json')), execution_root=str(root / 'aliases')),
                profiles=dict(test=dict(stage_policy_path=str(stage_policy))))), encoding='utf8')
            store_root = store.root
            run_id = '20261026_060002__test__python__paired-pulse-cli'
            # This child owns the fixture state DB, not the surrounding gate lease.
            isolated_env = dict(os.environ)
            for variable in ('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN',
                             'MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH'):
                isolated_env.pop(variable, None)
            process = subprocess.run([str(python), '-I', '-B', '-m', 'msplatform', 'paired-accelerator-pulse',
                str(request), '--mode', 'prepare', '--execution-environment', str(environment), '--profile', 'test',
                '--workspace', str(ROOT), '--artifact-root', str(store_root), '--run-id', run_id,
                '--reserve-bytes', str(256 * 1024**2)], cwd=root, env=isolated_env, capture_output=True, text=True, timeout=180)
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            result = json.loads(process.stdout)
            self.assertEqual(result['status'], 'success')
            stage = ArtifactStore(store_root).asset_status(result['native_stage_asset_ids'][0])
            run = Path(stage['path']) / 'runs' / run_id
            manifest = json.loads((run / 'run_manifest.json').read_text(encoding='utf8'))
            summary = json.loads((run / 'summary.json').read_text(encoding='utf-8-sig'))
            plan = json.loads((run / 'inputs/pulse/paired_accelerator_pulse_plan.json').read_text())
            self.assertEqual(manifest['run_id'], run_id)
            self.assertEqual(manifest['status'], 'success')
            self.assertEqual(plan['selected_particle_ids'], [7, 99, 123])
            self.assertEqual(plan['input_records']['trajectory_manifest']['sha256'], trajectory['manifest']['sha256'])
            states, wire = _read_pulse_source(plan)
            self.assertEqual(list(wire), [7, 99, 123])
            self.assertEqual(states['original_birth_times_us'], {7: 5., 99: 5., 123: 5.})
            self.assertEqual(summary['scientific_result'], 'preparation_only')
            self.assertFalse(summary['native_executed'])
            self.assertFalse(any(run.rglob('*.mph')))
            self.assertFalse(any(run.rglob('*.pa')))
            frozen = run / 'inputs/runtime_snapshot'
            self.assertEqual((frozen / 'src/msplatform/adapters/simion/resources/paired_accelerator_pulse.lua').read_bytes(),
                (ROOT / 'src/msplatform/adapters/simion/resources/paired_accelerator_pulse.lua').read_bytes())
            helper = 'src/msplatform/execution/resources/native_run_path.lua'
            self.assertEqual((frozen / helper).read_bytes(), (ROOT / helper).read_bytes())
            self.assertEqual((frozen / 'src/msplatform/applications/resources/paired_pulse_phase.ps1').read_bytes(), OWNER.read_bytes())
            self.assertFalse((frozen / 'src/msplatform/workflows/resources/paired_accelerator_pulse.ps1').exists())
            self.assertFalse((frozen / RETIRED_BASELINE.relative_to(ROOT)).exists())
            self.assertFalse((frozen / 'projects/single_reflection_oa_tof_mass_analyzer/simion/paired_accelerator_pulse.lua').exists())

    def test_baseline_has_one_authenticated_application_owner(self):
        from msplatform.applications.paired_accelerator_pulse import _resource_records

        self.assertFalse(RETIRED_BASELINE.exists())
        source = OWNER.read_text(encoding="utf-8")
        self.assertEqual(source.count("function Invoke-PairedPulseBaseline {"), 1)
        self.assertIn(". Invoke-PairedPulseBaseline", source)
        body = source.split("function Invoke-PairedPulseBaseline {", 1)[1].split("function Register-PulseInputs {", 1)[0]
        self.assertNotIn("Assert-PairedPulseCapability", body)
        entry = source.split("function Assert-PairedPulseCapability", 1)[0]
        self.assertEqual(entry.count("authenticate_phase("), 1)
        self.assertIn("$spec=$authenticatedSpec|ConvertFrom-Json", entry)
        self.assertIn("Invoke-PairedPulseFlightPhase", body)
        paths = {Path(row["path"]).resolve() for row in _resource_records()}
        self.assertIn(OWNER, paths)
        self.assertNotIn(RETIRED_BASELINE, paths)
        self.assertTrue({REPLAY, IOB} <= paths)

    def test_comsol_dispatch_uses_only_guarded_frozen_scripts(self):
        script=r'''param($Owner,$Root)
$ErrorActionPreference='Stop'
$packageRoot=Split-Path -Parent (Split-Path -Parent (Split-Path -Parent $Owner))
. (Join-Path $packageRoot 'execution/resources/payload_file_support.ps1')
$contract=Get-Content (Join-Path $packageRoot 'execution/resources/runtime_dependencies.json') -Raw|ConvertFrom-Json
$branch=[regex]::Match((Get-Content -LiteralPath $Owner -Raw),'(?ms)^      \$comsolPackageRoot=.*?^      \. Invoke-PairedPulseComsol')
if(-not$branch.Success){throw 'COMSOL dispatch fragment missing'}
$frozen=@{execution_root=(Join-Path $Root 'runtime_snapshot');identities=@()}
$leaf='src/msplatform/adapters/comsol/launcher/run_paired_pulse.ps1'
foreach($role in @($contract.providers.files|Where-Object {'paired_accelerator_pulse' -cin $_.consumers -and $_.source_repo_path -cmatch '^src/msplatform/(adapters/comsol/(launcher/|matlab/comsolstartup\.m$)|execution/resources/(host_execution_lease|resource_process_support)\.ps1$)'})){
  $name=$role.source_repo_path;$target=Join-Path $frozen.execution_root $name
  $null=New-Item -ItemType Directory -Force -Path (Split-Path -Parent $target)
  Set-Content -LiteralPath $target -Value $(if($name-eq$leaf){'function Invoke-PairedPulseComsol {$script:launches+=1}'}else{'# inert'})
  $frozen.identities+=@{source_repo_path=$name;snapshot_path=$target;bytes=(Get-Item -LiteralPath $target).Length;sha256=(Get-FileHash -LiteralPath $target).Hash}
}
$packageRoot=Join-Path $Root 'live/src/msplatform'
$live=Join-Path (Join-Path $Root 'live') $leaf
$null=New-Item -ItemType Directory -Force -Path (Split-Path -Parent $live)
Set-Content -LiteralPath $live -Value "throw 'Live COMSOL phase ran'"
$dispatch=[scriptblock]::Create($branch.Value);$script:launches=0;$paGuards=@()
try{. $dispatch}finally{foreach($source in $paGuards){$null=Unprotect-ImmutablePaSource -Source $source};$paGuards=@()}
$delegate=Join-Path $frozen.execution_root 'src/msplatform/adapters/comsol/launcher/resolve_comsol_64.ps1'
$bytes=[IO.File]::ReadAllBytes($delegate);$bytes[0]=$bytes[0]-bxor 1;[IO.File]::WriteAllBytes($delegate,$bytes)
$rejected=$false
try{. $dispatch}catch{if($_.Exception.Message-notmatch'SHA256 differs'){throw};$rejected=$true}
finally{foreach($source in $paGuards){$null=Unprotect-ImmutablePaSource -Source $source}}
if($script:launches-ne1-or-not$rejected){throw 'COMSOL frozen-only dispatch or digest guard failed'}
'''
        with tempfile.TemporaryDirectory() as directory:
            wrapper=Path(directory)/'frozen_comsol.ps1';wrapper.write_text(script,encoding='utf-8')
            result=subprocess.run(['pwsh','-NoProfile','-File',str(wrapper),str(OWNER),directory],
                cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=30)
        self.assertEqual(result.returncode,0,result.stdout+result.stderr)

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
$branch=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Invoke-PairedPulseReplay'},$true)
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
$steps=@($branch.Body.EndBlock.Statements|Where-Object{$_.Extent.StartLineNumber-gt6})
. ([scriptblock]::Create(($steps.Extent.Text-join"`n")))
$expect=if($Scenario-eq'zero'){''}else{'b'}
if(($script:starts-join',')-ne$expect){throw 'incorrect replay launch set'}
if($workbench.batches[0].default_replay_stdout-ne'old-a.log'){throw 'lost reused output'}
exit 0
'''
        with tempfile.TemporaryDirectory() as directory:
            wrapper=Path(directory)/'replay.ps1';wrapper.write_text(script,encoding='utf-8')
            for scenario in ('partial','zero'):
                result=subprocess.run(['pwsh','-NoProfile','-File',str(wrapper),str(REPLAY),directory,scenario],
                    cwd=ROOT,capture_output=True,text=True,encoding='utf-8',timeout=30)
                self.assertEqual(result.returncode,0,result.stdout+result.stderr)


    def test_native_authorization_fails_before_run_or_vendor(self):
        from unittest.mock import patch
        from msplatform.storage import ArtifactStore
        from msplatform.applications import paired_accelerator_pulse as store_workflow
        from msplatform.compute.paired_accelerator_pulse import PairedAcceleratorPulseRequest, calculate_paired_accelerator_pulse
        from msplatform.io.manifest_records import file_record
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            request = root / 'request.json'
            request.write_text('{}')
            store = ArtifactStore(root / 'store')
            with patch.object(store_workflow, 'standalone_native_store') as native:
                with self.assertRaisesRegex(ValueError, 'requires SolverAuthorized'):
                    calculate_paired_accelerator_pulse(PairedAcceleratorPulseRequest(file_record(request),'execute'),context=None, artifact_store=store,
                        run_id='20261026_060000__test__python__paired-pulse-auth',
                        committed_new_bytes=1024)
            native.assert_not_called()


    def test_public_prepare_rejects_foreign_trajectory_before_vendor_or_store_run(self):
        from unittest.mock import patch
        from msplatform.applications import paired_accelerator_pulse as application
        from msplatform.storage import ArtifactStore
        from msplatform.compute.paired_accelerator_pulse import PairedAcceleratorPulseRequest, calculate_paired_accelerator_pulse
        from msplatform.io.manifest_records import file_record
        from tests.contracts.test_paired_current_pulse_observation import CurrentPairedPulseObservationTests
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            witness = CurrentPairedPulseObservationTests()
            self.addCleanup(witness.doCleanups)
            witness.setUp()
            trajectory = witness.publish_in_store(ArtifactStore(root / 'other'))
            request = root / 'pulse.json'
            request.write_text(json.dumps(dict(schema_version=2, role='paired_accelerator_pulse_request',
                source=dict(trajectory=trajectory, instance_id=witness.oa, frame_id=witness.frame,
                            capture_time_us=witness.time))), encoding='utf8')
            original = Path(trajectory['manifest']['path']).read_bytes()
            store = ArtifactStore(root / 'store')
            with patch.object(application, 'standalone_native_store') as native, self.assertRaisesRegex(ValueError, 'same Store'):
                calculate_paired_accelerator_pulse(PairedAcceleratorPulseRequest(file_record(request), 'prepare'),
                    context=None, artifact_store=store, run_id='20261026_060001__test__python__paired-pulse-foreign',
                    committed_new_bytes=1024)
            native.assert_not_called()
            self.assertEqual(Path(trajectory['manifest']['path']).read_bytes(), original)


    def invoke(self, arguments: list[str], *, timeout: int = 180):
        return subprocess.run(['pwsh', '-NoProfile', '-NonInteractive', *arguments], cwd=ROOT,
            capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout, check=False)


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
# Authentication is orthogonal here; every native process boundary below is an inert test function.
function Assert-PairedPulseCapability {param($ExpectedPhase);if($ExpectedPhase-ne'baseline'){throw 'wrong phase'}}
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
            result = self.invoke(['-File', str(wrapper), str(IOB), str(ROOT), sys.executable, str(root)])
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn('TEST_ONLY_IOB_CALLBACK=PASS', result.stdout)
