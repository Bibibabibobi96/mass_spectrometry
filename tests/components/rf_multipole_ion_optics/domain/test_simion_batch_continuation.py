"""Exercise RF predecessor identity and whole-batch replay without SIMION."""

from msplatform.adapters.simion.native_completion import apply_retention, retention_api as _manifest_retention_api

import json
import hashlib
import shutil
import tempfile
import unittest
import os
import subprocess
import sys
from pathlib import Path

from msplatform.contracts.machine_contracts import ContractError
from msplatform.execution.manifest_publication import build_run_manifest
from msplatform.execution.capacity_ledger import initialize_capacity_ledger, load_capacity_ledger
from tests.test_support.historical_capacity_witness import record_historical_object
from tests.test_support.historical_capacity_witness import register_writing
from msplatform.applications.rf_continuation import prepare_rf_continuation

from msplatform.io.rf_simion_observations import SCHEMA as TRAJECTORY_SCHEMA, read_trajectory
from msplatform.io.rf_transport_observations import TRANSPORT_TABLE_FORMAT, read_states
from msplatform.io.scientific_parquet import publish_rows
from tests.contracts.test_support.installed_rf_continuation_probe import (
    inert_prepared_field_binding as _prepared_field_binding, publish_inert_rf_state as _write_state,
)


def _write_trajectory(path):
    row = {field.name: 0.0 for field in TRAJECTORY_SCHEMA}
    row["particle_id"] = 1
    publish_rows(path, TRAJECTORY_SCHEMA, [row])


class RfContinuationTests(unittest.TestCase):
    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_prepared_fixed_recovery_transports_existing_profiles_to_public_selector(self):
        from msplatform.execution.simion_dispatch import plan_simion_dispatch
        from tests.simion.test_resource_scheduler import ResourceSchedulerTests, GIB

        repo = Path(__file__).resolve().parents[4]
        request = ResourceSchedulerTests.request(particle_count=2)
        profile = ResourceSchedulerTests.profile(peak=GIB, cpu=80, observed_batch_work_units=1)
        initial = plan_simion_dispatch(request, [profile], available_memory_bytes=2*GIB,
            total_physical_memory_bytes=20*GIB, logical_processors=8)
        self.assertEqual(initial['estimation']['kind'], 'initial_observation')
        fixed = dict(role='simion_single_wave_particle_batch_plan', coverage='complete_population',
            particle_count=2, batches=[dict(index=i, count=1, particle_id_min=i,
                particle_id_max=i, simion_particle_id_offset=i-1) for i in (1, 2)])
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, value in (('dispatch', initial), ('fixed', fixed), ('profiles', [profile])):
                (root/f'{name}.json').write_text(json.dumps(value), encoding='utf-8')
            script = root/'fixed_profile.ps1'
            script.write_text(r'''param($Repo,$Root,$Python)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
$errors=$null;$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repo 'src/msplatform/applications/resources/rf_simion_continuation_support.ps1'),[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$helper=$ast.Find({param($n)$n-is[Management.Automation.Language.FunctionDefinitionAst]-and$n.Name-eq'Initialize-RfStoreSimionPreparedContinuation'},$true)
$branch=$helper.Find({param($n)$n-is[Management.Automation.Language.IfStatementAst]-and$n.Clauses[0].Item1.Extent.Text.Replace(' ','')-eq'-not$context.all_reused'},$true)
$context=@{all_reused=$false};$RunConfig=@{inputs=@{simion_resource_profiles=(Join-Path $Root 'profiles.json')}}
$DispatchPlanPath=Join-Path $Root 'dispatch.json';$BatchPlanPath=Join-Path $Root 'fixed.json';$PythonExe=$Python;$env:PYTHONPATH=Join-Path $Repo 'src'
$plan=@{replay=@{units=@(@{key='transport.batch_01';action='reuse'},@{key='transport.batch_02';action='replay'})}}
Invoke-Expression $branch.Extent.Text
$actual=Get-Content $DispatchPlanPath -Raw|ConvertFrom-Json
if($actual.estimation.kind-ne'exact_resource_profile'-or$actual.estimation.observed_batch_work_units-ne1-or$actual.limits.maximum_concurrency-ne1){throw 'RF did not pass its frozen profile to the fixed-unit selector'}
if($actual.particle_count-ne2-or$actual.waves[0].batches.Count-ne2){throw 'RF original partition changed'}
exit 0
''', encoding='utf-8')
            result = subprocess.run(['pwsh', '-NoProfile', '-File', str(script), str(repo), directory, sys.executable],
                cwd=repo, capture_output=True, text=True, encoding='utf-8', timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_finite_prelaunch_configuration_uses_only_the_private_worker_draft(self):
        repo = Path(__file__).resolve().parents[4]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            harness = root / "private_configuration.ps1"
            harness.write_text(r'''
param($Repo,$Root)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile(
    (Join-Path $Repo 'src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1'),[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
function Find-Assignment($name){
    $matches=@($ast.FindAll({param($n)
        $n-is[Management.Automation.Language.AssignmentStatementAst]-and$n.Operator-eq"Equals"-and$n.Left.Extent.Text-ceq$name
    },$true))
    if($matches.Count-ne 1){throw "Missing or ambiguous real assignment: $name"}
    $matches[0]
}
$binding=Find-Assignment '$runConfig'
$guard=@($ast.FindAll({param($n)
    $n-is[Management.Automation.Language.IfStatementAst]-and
    $n.Extent.Text.Contains('RF finite SIMION requires the private Store configuration contribution.')
},$true))
if($guard.Count-ne 1){throw 'Missing private configuration guard'}
$nativeWork=Join-Path $Root 'work';$physicalRunDir=Join-Path $Root 'run'
New-Item -ItemType Directory -Path $nativeWork,$physicalRunDir|Out-Null
$public=Join-Path $physicalRunDir 'run_config.json';$draft=Join-Path $nativeWork 'rf_run_configuration.json'
Set-Content -LiteralPath $public -Value '{"owner":"unaltered"}'
$original=Get-Content -LiteralPath $public -Raw
foreach($invalid in @($null,$public)){
    $package=@{run_config=$public;configuration_contribution=$invalid}
    Invoke-Expression $binding.Extent.Text
    $rejected=$false
    try{Invoke-Expression $guard[0].Extent.Text}
    catch{$rejected=$_.Exception.Message-ceq'RF finite SIMION requires the private Store configuration contribution.'}
    if(-not$rejected){throw 'Invalid private configuration was accepted'}
}
$package=@{run_config=$public;configuration_contribution=$draft}
Invoke-Expression $binding.Extent.Text
Invoke-Expression $guard[0].Extent.Text
$runDir='not-the-physical-run';$continuationPredecessor='admitted-parent'
$ProjectId='rf_multipole_ion_optics';$RetentionClass='solver_review'
Invoke-Expression (Find-Assignment '$planArguments').Extent.Text
$expected=@('-m','msplatform.applications.rf_continuation','prepare',
    '--predecessor',$continuationPredecessor,'--project',$ProjectId,'--mode','resolved_design_transport',
    '--run-dir',$physicalRunDir,'--retention',$RetentionClass,'--output-layout','finite','--private-worker-configuration')
if(($planArguments|ConvertTo-Json -Compress)-cne($expected|ConvertTo-Json -Compress)){
    throw 'Finite continuation no longer invokes its actual private-draft reader'
}
$scientificConfig=@{run_id='synthetic';inputs=@{};parameters=@{}}
$writes=@($ast.FindAll({param($n)
    $n-is[Management.Automation.Language.CommandAst]-and
    $n.GetCommandName()-ceq'Write-RunJson'-and$n.Extent.Text.Contains('-Path $runConfig')
},$true))
if($writes.Count-ne 4){throw 'Expected initial, continued, field and inherited-field snapshots'}
for($index=0;$index-lt$writes.Count;$index++){
    $scientificConfig.parameters.revision=$index
    Invoke-Expression $writes[$index].Extent.Text
    $saved=Get-Content -LiteralPath $draft -Raw|ConvertFrom-Json
    if($saved.parameters.revision-ne$index){throw 'Actual snapshot lost scientific authority'}
}
if((Get-Content -LiteralPath $public -Raw)-cne$original){throw 'Worker modified owner configuration'}
'FINITE_PRIVATE_DRAFT=PASS'
''', encoding="utf-8")
            result = subprocess.run(
                ["pwsh", "-NoProfile", "-File", str(harness), str(repo), directory],
                cwd=repo, capture_output=True, text=True, encoding="utf-8", timeout=30,
            )
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertIn("FINITE_PRIVATE_DRAFT=PASS", result.stdout)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_finite_recovery_rechecks_each_case_actual_missing_unit(self):
        from msplatform.execution.simion_dispatch import plan_simion_dispatch
        from tests.simion.test_resource_scheduler import ResourceSchedulerTests, GIB

        repo = Path(__file__).resolve().parents[4]
        initial = plan_simion_dispatch(ResourceSchedulerTests.request(), [],
            available_memory_bytes=10*GIB, total_physical_memory_bytes=20*GIB, logical_processors=8)
        counts = [500, 715, 715, 714, 714, 714, 714, 214]
        batches = []
        first = 1
        for index, count in enumerate(counts, 1):
            batches.append(dict(index=index, count=count, particle_id_min=first,
                particle_id_max=first+count-1, simion_particle_id_offset=first-1))
            first += count
        fixed = dict(role="simion_single_wave_particle_batch_plan", coverage="complete_population",
            particle_count=5000, batches=batches)
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            for name, document in (("dispatch", initial), ("fixed", fixed), ("profiles", [])):
                (root/f"{name}.json").write_text(json.dumps(document), encoding="utf-8")
            script = root/"finite_recovery.ps1"
            script.write_text(r'''param($Repo,$Root,$Python)
$ErrorActionPreference='Stop';Set-StrictMode -Version Latest
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
. (Join-Path $Repo 'src/msplatform/execution/resources/run_artifact_support.ps1')
$errors=$null;$ast=[Management.Automation.Language.Parser]::ParseFile((Join-Path $Repo 'src/msplatform/applications/resources/run_simion_finite_3d_transport.ps1'),[ref]$null,[ref]$errors)
if($errors.Count){throw ($errors|Out-String)}
$fixed=$ast.Find({param($n)$n-is[Management.Automation.Language.IfStatementAst]-and$n.Clauses[0].Item1.Extent.Text-eq'$continuationPredecessor-and$pendingRuns.Count-gt0'},$true)
$observe=$ast.Find({param($n)$n-is[Management.Automation.Language.IfStatementAst]-and$n.Clauses[0].Item1.Extent.Text-eq'$script:resourceCalibrationRequired-and$pendingRuns.Count-gt0'},$true)
if($null-eq$fixed-or$null-eq$observe){throw 'Missing real finite continuation boundary'}
$codeRoot=$Repo;$python=$Python;$continuationPredecessor='explicit-parent';$resourceProfiles=Join-Path $Root 'profiles.json'
$dispatchPlan=Join-Path $Root 'dispatch.json';$batchPlan=Join-Path $Root 'fixed.json'
$solverDir=$Root;$logDir=$Root;$simion='not-launched';$rfDriveKernelLua='frozen-kernel';$flyArguments=@('a','b','c','d','e','f','g')
$batchRuns=@((Get-Content $batchPlan -Raw|ConvertFrom-Json).batches|ForEach-Object{[pscustomobject]@{batch=$_;fly2='frozen';lua_config='frozen'}})
$original=Get-Content $batchPlan -Raw
foreach($index in @(8,2)){
 $name='case_'+$index;$pendingRuns=@($batchRuns|Where-Object{$_.batch.index-eq$index})
 $firstSpecification=$null;$replanAction=$null
 Invoke-Expression $fixed.Extent.Text
 $current=Get-Content $dispatchPlan -Raw|ConvertFrom-Json
 if($current.estimation.kind-ne'initial_observation'-or$current.estimation.observed_missing_batch_index-ne$index-or$current.limits.maximum_concurrency-ne1){throw 'Later larger missing unit inherited insufficient observation'}
 Invoke-Expression $observe.Extent.Text
 if($firstSpecification.scheduler_batch.index-ne$index-or$firstSpecification.scheduler_batch.count-ne$pendingRuns[0].batch.count){throw 'Original missing unit was repartitioned'}
 $observed=[pscustomobject]@{observed_peak_process_tree_working_set_bytes=[long]1GB;available_memory_bytes=[long]10GB;total_physical_memory_bytes=[long]20GB;observed_process_cpu_percent=20;observed_background_cpu_percent=0;completed_naturally=$true;process_record=[pscustomobject]@{specification=$firstSpecification}}
 & $replanAction $observed
 $actual=Get-Content $dispatchPlan -Raw|ConvertFrom-Json
 if($actual.estimation.kind-ne'observed_batch'-or$actual.estimation.observed_missing_batch_index-ne$index-or$actual.limits.maximum_concurrency-le1){throw 'Actual fixed-unit observation lost measured parallel capacity'}
 if(($actual.waves[0].batches|ConvertTo-Json -Compress)-cne($batchRuns.batch|ConvertTo-Json -Compress)-or(Get-Content $batchPlan -Raw)-cne$original){throw 'Frozen partition changed'}
 if($observed.process_record.specification.scheduler_batch.index-ne$index){throw 'Observed first worker replaced'}
}
# All-reuse skips both planning and observation. A real selector error propagates.
$pendingRuns=@();$before=Get-Content $dispatchPlan -Raw;Invoke-Expression $fixed.Extent.Text
if((Get-Content $dispatchPlan -Raw)-cne$before){throw 'All-reuse invoked resource planning'}
$pendingRuns=@($batchRuns[1]);Set-Content $resourceProfiles 'invalid-json';$caught=$false
try{Invoke-Expression $fixed.Extent.Text}catch{$caught=$_.Exception.Message-eq'SIMION fixed continuation resource planning failed.'}
if(-not$caught){throw 'Actual selector error was swallowed'}
'FINITE_FIXED_RECOVERY=PASS FIRST=214 SECOND=715 PARTITION=unchanged NATIVE=0'
''', encoding="utf-8")
            result = subprocess.run(["pwsh", "-NoProfile", "-File", str(script), str(repo), directory, sys.executable],
                cwd=repo, capture_output=True, text=True, encoding="utf-8", timeout=30)
            self.assertEqual(result.returncode, 0, result.stdout+result.stderr)
            self.assertIn("FINITE_FIXED_RECOVERY=PASS", result.stdout)

    @unittest.skipUnless(shutil.which("pwsh"), "PowerShell 7 required")
    def test_prepared_cli_analysis_failure_retains_complete_units_for_new_run(self):
        repo = Path(__file__).resolve().parents[4]
        for workflow, mode in (("interface_readiness", "transport_interface_readiness"),
                               ("mass_filter_reference", "mass_filter_reference")):
            with self.subTest(workflow=workflow), tempfile.TemporaryDirectory() as directory:
                artifact_root = Path(directory) / "artifacts"
                project_root = artifact_root / "components/rf_multipole_ion_optics"
                root = project_root / "runs"
                artifact_root.mkdir()
                initialize_capacity_ledger(artifact_root, objects=[])
                parent, child = (root / f"20261029_12000{i}__sim__simion__fixture" for i in (0, 1))
                names = ["resolved_design", "particle_table"]
                for run in (parent, child):
                    for name in ("inputs", "results", "logs", "simion"):
                        (run / name).mkdir(parents=True)
                    inputs = {}
                    for name in names:
                        path = run / "inputs" / f"{name}.json"
                        path.write_text(name, encoding="utf-8")
                        inputs[name] = str(path)
                    physics = run / "inputs/simion_fly_physics.json"
                    physics.write_text(json.dumps({"role": "multipole_simion_fly_physics", "cases": {workflow: {"rf": 7}}}), encoding="utf-8")
                    inputs["simion_fly_physics"] = str(physics)
                    partition = run / "inputs/simion_execution_batch_plan.json"
                    partition.write_text(json.dumps({"particle_count": 1, "batch_count": 1,
                        "batches": [{"index": 1, "particle_id_min": 1, "particle_id_max": 1, "simion_particle_id_offset": 0}]}), encoding="utf-8")
                    inputs["simion_execution_batch_plan"] = str(partition)
                    (run / "run_config.json").write_text(json.dumps({"schema_version": 2, "run_id": run.name,
                        "project": "rf_multipole_ion_optics", "mode": mode, "inputs": inputs,
                        "parameters": {"transport_table_format": TRANSPORT_TABLE_FORMAT},
                        "artifact_retention": {"policy_version": 1, "class": "solver_review", "reason": "fixture producer-owned field"},
                        "capacity_ledger_lifecycle": {"schema_version": 1, "enabled": True,
                            "artifact_root": str(artifact_root), "light_evidence_budget_bytes": 1048576}}), encoding="utf-8")
                register_writing(artifact_root, parent / "run_config.json")
                field = parent / "simion/quad_monolithic.pa0"
                field.write_bytes(b"fixture-native-field-payload")
                field_binding_sha256, _ = _prepared_field_binding(parent)
                outputs = [Path("results/particle_state.parquet"), Path("results/solver_summary.json"), Path("logs/simion_stdout.txt")]
                _write_state(parent / outputs[0])
                (parent / outputs[1]).write_text('{"solver":"SIMION","particles":1}', encoding="utf-8")
                (parent / outputs[2]).write_text("status,Fly completed. 1 splats, 0.1 seconds\n", encoding="utf-8")
                receipt = parent / f"results/simion_batch_completion__{workflow}__batch_01.json"
                receipt.write_text(json.dumps({"schema_version": 2, "state_format": TRANSPORT_TABLE_FORMAT,
                    "role": "multipole_simion_completed_batch", "case": workflow,
                    "batch_index": 1, "particle_id_min": 1, "particle_id_max": 1, "particle_count": 1,
                    "outputs": [path.as_posix() for path in outputs],
                    "field_binding_sha256": field_binding_sha256}), encoding="utf-8")
                (parent / "summary.json").write_text(json.dumps({"schema_version": 1,
                    "run_id": parent.name, "status": "checkpoint"}), encoding="utf-8")
                (parent / "run_manifest.json").write_text(json.dumps(build_run_manifest(
                    parent / "run_config.json", "checkpoint", retention_api=_manifest_retention_api)), encoding="utf-8")
                script = r"""
$ErrorActionPreference='Stop'
. (Join-Path $PWD 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $PWD 'src/msplatform/adapters/simion/resources/simion_execution.ps1')
. (Join-Path $PWD 'src/msplatform/execution/resources/rf_store_worker.ps1')
function Invoke-ArtifactCapacityGate {return @{satisfied=$true;fixture_admission=$true}}
function Invoke-ResourceBudgetedProcess {throw 'NATIVE_MUST_NOT_START'}
function Initialize-RfSimionPaBasis {throw 'REFINE_MUST_NOT_START'}
function Invoke-RfSimionAdaptiveBatchWave {throw 'FLY_MUST_NOT_START'}
$ast=[Management.Automation.Language.Parser]::ParseFile($env:RF_TEST_RUNNER,[ref]$null,[ref]$null)
$owner=@($ast.EndBlock.Statements|Where-Object{$_-is[Management.Automation.Language.TryStatementAst]-and$_.CatchClauses.Count})[-1]
$tail=$owner.CatchClauses[0].Extent.Text+'finally'+$owner.Finally.Extent.Text
$repoRoot=$PWD;$python=$env:RF_TEST_PYTHON;$runConfigPath=Join-Path $env:RF_TEST_PARENT 'run_config.json';$artifactRoot=$env:RF_TEST_PROJECT_ROOT
$runSummary=Join-Path $env:RF_TEST_PARENT 'summary.json';$RunId=Split-Path -Leaf $env:RF_TEST_PARENT
$package=@{artifact_run_dir=$env:RF_TEST_PARENT;run_dir=$env:RF_TEST_PARENT;run_config=$runConfigPath;
 native_path_preparation=@{calls=0;elapsed_seconds=0.0;transport_bytes=0L}}
$continuation=$null;$fieldContext=$null;$hostExecutionLease=$null;$hostExecutionOutcome='failed';$writerCompletionUnknown=$false
$hostReleaseState=@{released=$false;completion=$null};$nativePreparation=[Collections.Generic.List[object]]::new();$deferFinalization=$false
$resultDir=Join-Path $env:RF_TEST_PARENT 'results';$logDir=Join-Path $env:RF_TEST_PARENT 'logs';$RunDirectory=Join-Path $env:RF_TEST_PARENT 'simion'
$ResultPath=Join-Path $env:RF_TEST_PARENT 'results/native-result.json'
$package.result_dir=$resultDir
$storeRequest=@{run_id=$RunId;result_path=$ResultPath;package=$package}
$execution=@{clock=[Diagnostics.Stopwatch]::StartNew();phase='analysis';phase_started=0.0;phase_seconds=[ordered]@{};elapsed_seconds=0.0}
$executionStatus='failed';$dataValidity='valid_raw_outputs';$scienceStatus='not_evaluated'
try{. ([scriptblock]::Create("try{throw 'injected-analysis-failure'}"+$tail))}
catch{
 if($_.Exception.Message-cne'injected-analysis-failure'){throw}
 if($_.Exception.Data['failure_closure_error']){throw ("Public failure closure failed: "+$_.Exception.Data['failure_closure_error'])}
}
exit 0
"""
                runner = repo / "src/msplatform/applications/resources/rf_interface_simion_stage.ps1"
                result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script], cwd=repo,
                    env={**os.environ, "RF_TEST_RUNNER": str(runner), "RF_TEST_PARENT": str(parent), "RF_TEST_PYTHON": sys.executable,
                         "RF_TEST_PROJECT_ROOT": str(project_root)},
                    capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=35)
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                manifest_path = parent / "run_manifest.json"
                self.assertEqual(json.loads(manifest_path.read_text(encoding="utf-8-sig"))["status"], "checkpoint")
                receipt = json.loads((parent / "results/store_worker_completion.json").read_text(encoding="utf-8-sig"))
                self.assertEqual(receipt["status"], "failed")
                summary = receipt["summary"]
                self.assertEqual((summary["failure_stage"], summary["data_validity"], summary["scientific_result"]),
                                 ("analysis", "valid_raw_outputs", "not_evaluated"))
                self.assertIn("ContinuationPredecessorManifestPath", summary["recovery_action"])
                self.assertGreaterEqual(summary["elapsed_before_finalization_seconds"], 0)
                self.assertTrue((parent / "results/store_worker_completion.json").is_file())
                self.assertTrue(all((parent / path).is_file() for path in outputs))
                self.assertTrue(field.is_file(), "completed field was deleted by failure retention")
                apply_retention(parent / "run_config.json", failed_run=True)
                terminal_manifest = build_run_manifest(parent / "run_config.json", "failed",
                    retention_api=_manifest_retention_api,
                    output_paths=[path for path in parent.rglob("*") if path.is_file() and path != manifest_path])
                manifest_path.write_text(json.dumps(terminal_manifest), encoding="utf-8")
                current = next(row for row in load_capacity_ledger(artifact_root)["objects"]
                               if row["path"] == parent.relative_to(artifact_root).as_posix())
                record_historical_object(artifact_root, path=parent, object_class=current["class"],
                    bytes_count=sum(path.stat().st_size for path in parent.rglob("*") if path.is_file()),
                    status="ready", owner=current["owner"])
                entry = next(row for row in load_capacity_ledger(artifact_root)["objects"]
                             if row["path"] == parent.relative_to(artifact_root).as_posix())
                self.assertEqual((entry["class"], entry["status"]), ("rebuildable_payload", "ready"))
                original = manifest_path.read_bytes()
                replay = prepare_rf_continuation(child, parent, [workflow], "compact", False, names, "prepared")
                self.assertEqual(replay["replay"]["replay_unit_count"], 0)
                self.assertEqual(manifest_path.read_bytes(), original)

    def test_prepared_workflows_reuse_complete_units_and_ignore_analysis_changes(self):
        for mode, case in (("transport_interface_readiness", "interface_readiness"),
                           ("mass_filter_reference", "mass_filter_reference")):
            with self.subTest(mode=mode), tempfile.TemporaryDirectory() as directory:
                root = Path(directory)
                parent, child = (root / f"20261029_12000{i}__sim__simion__fixture" for i in (0, 1))
                names = ["resolved_design", "particle_table", "simion_program_source", "numerical_contract", "simion_layout_template_iob", "simion_layout_template_con"]
                for run in (parent, child):
                    (run / "inputs").mkdir(parents=True)
                    (run / "results").mkdir()
                    (run / "logs").mkdir()
                    inputs = {}
                    for name in names:
                        path = run / "inputs" / f"{name}.json"
                        path.write_text(name, encoding="utf-8")
                        inputs[name] = str(path)
                    physics = run / "inputs/simion_fly_physics.json"
                    physics.write_text(json.dumps({"role": "multipole_simion_fly_physics", "cases": {case: {"rf": 7}},
                                                   "source_modules": {"slicer.py": "unchanged"}}), encoding="utf-8")
                    inputs["simion_fly_physics"] = str(physics)
                    partition = run / "inputs/simion_execution_batch_plan.json"
                    partition.write_text(json.dumps({"particle_count": 2, "batch_count": 2,
                        "batches": [{"index": i, "particle_id_min": i, "particle_id_max": i,
                                     "simion_particle_id_offset": i - 1} for i in (1, 2)]}), encoding="utf-8")
                    inputs["simion_execution_batch_plan"] = str(partition)
                    analyzer = run / "inputs/analyzer.py"
                    analyzer.write_text(run.name, encoding="utf-8")
                    inputs["analyzer"] = str(analyzer)
                    (run / "run_config.json").write_text(json.dumps({"schema_version": 2, "run_id": run.name,
                        "project": "rf_multipole_ion_optics", "mode": mode, "inputs": inputs,
                        "parameters": {"transport_table_format": TRANSPORT_TABLE_FORMAT},
                        "artifact_retention": {"policy_version":1,"class":"solver_review","reason":"inert continuation fixture; no native execution"}}), encoding="utf-8")
                config_path = child / "run_config.json"
                public_owner = config_path.read_bytes()
                # Store-shaped owned request provides the private draft address; the public
                # owner has not received any scientific contribution at launch.
                work = root.resolve() / "work" / "1a2b3c"
                work.mkdir(parents=True)
                draft = work / "rf_run_configuration.json"
                science = json.loads(public_owner)
                science["role"] = ("rf_quadrupole_simion_mass_filter_run_config"
                                   if mode == "mass_filter_reference" else "rf_quadrupole_simion_run_config")
                draft.write_text(json.dumps(science), encoding="utf-8")
                request = child / "inputs/store_worker_request.json"
                identity = {key: science[key] for key in ("run_id", "project", "mode")}
                request.write_text(json.dumps(dict(schema_version=1, role="rf_store_worker_request", **identity,
                    package=dict(artifact_run_dir=str(child), run_config=str(config_path),
                        native_work=str(work), configuration_contribution=str(draft),
                        path_context=dict(artifact_root=str(root))))), encoding="utf-8")
                config_path.write_text(json.dumps(dict(**identity, schema_version=2,
                    artifact_retention=science["artifact_retention"],
                    inputs=dict(store_worker_request=str(request.resolve())), parameters={})), encoding="utf-8")
                public_owner = config_path.read_bytes()

                def prepare():
                    from contextlib import redirect_stdout
                    from io import StringIO
                    from msplatform.applications.rf_continuation import main
                    buffer = StringIO()
                    arguments = ["prepare", "--predecessor", str(parent), "--project", "rf_multipole_ion_optics",
                        "--mode", mode, "--run-dir", str(child), "--case", case, "--retention", science["artifact_retention"]["class"],
                        "--output-layout", "prepared", "--private-worker-configuration"]
                    for name in names:
                        arguments.extend(("--input", name))
                    with redirect_stdout(buffer):
                        self.assertEqual(main(arguments), 0)
                    self.assertEqual(config_path.read_bytes(), public_owner)
                    return json.loads(buffer.getvalue())

                field_binding_sha256, field_outputs = _prepared_field_binding(parent)
                outputs = list(field_outputs)
                def complete(index):
                    log = Path(f"logs/batch_{index:02d}/simion_stdout.txt")
                    state = Path(f"results/particle_state__batch_{index:02d}.parquet")
                    summary = Path(f"results/solver_summary__batch_{index:02d}.json")
                    for path in (log, summary):
                        (parent / path).parent.mkdir(parents=True, exist_ok=True)
                        (parent / path).write_text(path.name, encoding="utf-8")
                    _write_state(parent / state)
                    trajectory = Path(f"results/trajectory_samples__batch_{index:02d}.parquet")
                    _write_trajectory(parent / trajectory)
                    receipt = Path(f"results/simion_batch_completion__{case}__batch_{index:02d}.json")
                    (parent / receipt).write_text(json.dumps({"schema_version": 2, "state_format": TRANSPORT_TABLE_FORMAT,
                    "role": "multipole_simion_completed_batch", "case": case,
                        "batch_index": index, "particle_id_min": index, "particle_id_max": index, "particle_count": 1,
                        "outputs": [path.as_posix() for path in (log, state, summary, trajectory)],
                        "field_binding_sha256": field_binding_sha256}), encoding="utf-8")
                    outputs.extend(parent / path for path in (log, state, summary, trajectory, receipt))
                def publish():
                    value = build_run_manifest(parent / "run_config.json", "failed", output_paths=outputs, retention_api=_manifest_retention_api)
                    (parent / "run_manifest.json").write_text(json.dumps(value), encoding="utf-8")
                publish()
                self.assertEqual(prepare()["replay"]["reusable_unit_count"], 0)
                bound = request.read_bytes()
                foreign = json.loads(bound)
                foreign["package"]["configuration_contribution"] = str(config_path)
                request.write_text(json.dumps(foreign), encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "does not match the current managed worker request"):
                    prepare()
                request.write_bytes(bound)
                if mode == "transport_interface_readiness":
                    typed = draft.read_bytes()
                    foreign = json.loads(typed)
                    foreign["role"] = "rf_quadrupole_simion_mass_filter_run_config"
                    draft.write_text(json.dumps(foreign), encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, "changes managed identity"):
                        prepare()
                    draft.write_bytes(typed)
                (child / "inputs/simion_whole_unit_replay_plan.json").unlink()

                complete(2)
                receipt = parent / f"results/simion_batch_completion__{case}__batch_02.json"
                sealed = receipt.read_bytes()
                unbound = json.loads(sealed)
                del unbound["field_binding_sha256"]
                receipt.write_text(json.dumps(unbound), encoding="utf-8")
                publish()
                with self.assertRaisesRegex(ValueError, "did not name its actual field binding"):
                    prepare()
                self.assertFalse((child / "inputs/simion_whole_unit_replay_plan.json").exists())
                receipt.write_bytes(sealed)
                publish()
                partial = prepare()
                self.assertEqual([unit["action"] for unit in partial["replay"]["units"]], ["replay", "reuse"])
                complete(1)
                publish()
                original = (parent / "run_manifest.json").read_bytes()
                full = prepare()
                self.assertEqual(full["replay"]["replay_unit_count"], 0)
                (child / "inputs/analyzer.py").write_text("changed postprocessing", encoding="utf-8")
                self.assertEqual(prepare()["replay"]["reusable_unit_count"], 2)
                if os.name == "nt" and shutil.which("pwsh"):
                    repo = Path(__file__).resolve().parents[4]
                    script = r"""
$ErrorActionPreference='Stop'
. (Join-Path $PWD 'src/msplatform/execution/resources/run_artifact_support.ps1')
. (Join-Path $PWD 'src/msplatform/adapters/simion/resources/simion_execution.ps1')
. (Join-Path $PWD 'src/msplatform/applications/resources/rf_simion_continuation_support.ps1')
$child=$env:RF_TEST_CHILD;$parent=$env:RF_TEST_PARENT
$configPath=$env:RF_TEST_CONFIG
$config=Get-Content $configPath -Raw|ConvertFrom-Json -AsHashtable
$dispatch=Join-Path $child 'unexpected_dispatch.json'
$context=Initialize-RfStoreSimionPreparedContinuation -ManifestPath (Join-Path $parent 'run_manifest.json') `
 -RunDir $child -PythonExe $env:RF_TEST_PYTHON -RepositoryRoot $PWD `
 -RunConfig $config -RunConfigPath $configPath -CaseName $env:RF_TEST_CASE -PrivateWorkerConfiguration `
 -InputNames @('resolved_design','particle_table','simion_program_source','numerical_contract','simion_layout_template_iob','simion_layout_template_con') `
 -BatchPlanPath (Join-Path $child 'inputs/simion_execution_batch_plan.json') -DispatchPlanPath $dispatch -TrajectoryRetentionClass $config.artifact_retention.class
try{
 if(-not$context.all_reused-or$context.units.Count-ne2-or(Test-Path -LiteralPath $dispatch)){throw 'Real initialization lost completed units or started dispatch'}
 foreach($unit in $context.units.Values){
  if($unit.terminal_outputs.Count-ne5-or@($unit.terminal_outputs.path -match 'trajectory_samples__batch_.*\.parquet$').Count-ne1){throw 'Original receipt and its four outputs were not retained'}
 }
 $blocked=$false
 try{$handle=[IO.File]::Open((Join-Path $parent 'run_manifest.json'),[IO.FileMode]::Open,[IO.FileAccess]::ReadWrite,[IO.FileShare]::ReadWrite);$handle.Dispose()}
 catch{$blocked=$true}
 if(-not$blocked){throw 'Source manifest is not protected during consumption'}
}finally{foreach($guard in $context.guards){$guard.Dispose()}}
'INITIALIZATION=PASS'
"""
                    result = subprocess.run([shutil.which("pwsh"), "-NoProfile", "-Command", script], cwd=repo,
                        env={**os.environ, "RF_TEST_CHILD": str(child), "RF_TEST_PARENT": str(parent),
                             "RF_TEST_PYTHON": sys.executable, "RF_TEST_CASE": case, "RF_TEST_CONFIG": str(draft)},
                        capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=30)
                    self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                    self.assertIn("INITIALIZATION=PASS", result.stdout)
                trajectory = parent / "results/trajectory_samples__batch_02.parquet"
                self.assertEqual([row["particle_id"] for row in read_trajectory(trajectory)], [1])
                sealed_trajectory = trajectory.read_bytes()
                try:
                    trajectory.write_bytes(sealed_trajectory[:-1] + bytes([sealed_trajectory[-1] ^ 1]))
                    with self.assertRaisesRegex(ContractError, "hash differs"):
                        prepare()
                finally:
                    trajectory.write_bytes(sealed_trajectory)
                for changed in ("simion_layout_template_iob", "simion_layout_template_con"):
                    path = child / "inputs" / f"{changed}.json"
                    path.write_text("changed native layout", encoding="utf-8")
                    with self.assertRaisesRegex(ValueError, changed):
                        prepare()
                    path.write_text(changed, encoding="utf-8")
                (parent / ".run_terminal_publication.json").write_text("{}", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "publication"):
                    prepare()
                (parent / ".run_terminal_publication.json").unlink()
                (child / "inputs/particle_table.json").write_text("new source", encoding="utf-8")
                with self.assertRaisesRegex(ValueError, "particle_table"):
                    prepare()
                self.assertEqual((parent / "run_manifest.json").read_bytes(), original)

    def test_inherited_single_prepared_batch_keeps_noncompact_trajectory_without_relaunch(self):
        for layout in ("prepared", "finite"):
            with self.subTest(layout=layout):
                self._inherited_single_keeps_noncompact_trajectory(layout)

    def _inherited_single_keeps_noncompact_trajectory(self, layout):
        prepared = layout == "prepared"
        case = "interface_readiness" if prepared else "rf_on"
        mode = "transport_interface_readiness" if prepared else "resolved_design_transport"
        names = ["resolved_design", "particle_table"]
        state_name = "particle_state.parquet" if prepared else "particle_states__rf_on.parquet"
        trajectory_name = "trajectory_samples.parquet" if prepared else "trajectory_samples__rf_on.parquet"
        summary_name = "solver_summary.json" if prepared else "simion_summary__rf_on.json"
        log_name = "simion_stdout.txt" if prepared else "simion_stdout__fly__rf_on__batch_1.txt"
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);parent,child,grand=[root/f'20261203_12000{i}__test__python__rf-continuation' for i in range(3)]
            for run in (parent,child,grand):
                (run/'inputs').mkdir(parents=True);(run/'results').mkdir();(run/'logs').mkdir()
                inputs={}
                for name in names:
                    path=run/'inputs'/(name+'.json');path.write_text(name);inputs[name]=str(path)
                for name,value in [('simion_fly_physics',dict(role='multipole_simion_fly_physics',cases={case:{'rf':7}})),
                    ('simion_execution_batch_plan',dict(particle_count=1,batch_count=1,batches=[dict(index=1,particle_id_min=1,particle_id_max=1,simion_particle_id_offset=0)]))]:
                    path=run/'inputs'/(name+'.json');path.write_text(json.dumps(value));inputs[name]=str(path)
                config=dict(schema_version=2,run_id=run.name,project='rf_multipole_ion_optics',
                    mode=mode,inputs=inputs,
                    parameters=dict(transport_table_format=TRANSPORT_TABLE_FORMAT),
                    artifact_retention=dict(policy_version=1,**{'class':'solver_review'},reason='inert continuation fixture; no native execution'))
                (run/'run_config.json').write_text(json.dumps(config))
            outputs=[]
            for name in (f"logs/{log_name}", f"results/{state_name}", f"results/{summary_name}", f"results/{trajectory_name}"):
                path = parent / name
                if path.name == state_name:
                    _write_state(path)
                elif path.name == trajectory_name:
                    _write_trajectory(path)
                else:
                    path.write_text('INERT original '+name, encoding="utf-8")
                outputs.append(path)
            receipt=parent/f'results/simion_batch_completion__{case}__batch_01.json'
            binding_fields, field_outputs = {}, []
            if prepared:
                binding_digest, field_outputs = _prepared_field_binding(parent)
                binding_fields["field_binding_sha256"] = binding_digest
            receipt.write_text(json.dumps(dict(schema_version=2,state_format=TRANSPORT_TABLE_FORMAT,
                role='multipole_simion_completed_batch',case=case,batch_index=1,
                particle_id_min=1,particle_id_max=1,particle_count=1,
                outputs=[path.relative_to(parent).as_posix() for path in outputs], **binding_fields)))
            outputs.extend([receipt, *field_outputs])
            (parent/'run_manifest.json').write_text(json.dumps(build_run_manifest(parent/'run_config.json','failed',output_paths=outputs,retention_api=_manifest_retention_api)))
            original={path:path.read_bytes() for path in parent.rglob('*') if path.is_file()}
            if not prepared:
                canonical_log = parent / "logs" / log_name
                legacy_log = canonical_log.with_name("simion_stdout__fly__rf_on.txt")
                canonical_log.rename(legacy_log)
                wrong_receipt = json.loads(original[receipt])
                wrong_receipt["outputs"][0] = legacy_log.relative_to(parent).as_posix()
                receipt.write_text(json.dumps(wrong_receipt), encoding="utf-8")
                manifest = parent / "run_manifest.json"
                manifest.write_text(json.dumps(build_run_manifest(parent / "run_config.json", "failed",
                    output_paths=[legacy_log if path == canonical_log else path for path in outputs],
                    retention_api=_manifest_retention_api)), encoding="utf-8")
                negative = prepare_rf_continuation(child, parent, [case], "solver_review", False, names, layout)
                self.assertEqual([unit["action"] for unit in negative["replay"]["units"]], ["replay"])
                legacy_log.rename(canonical_log)
                receipt.write_bytes(original[receipt])
                manifest.write_bytes(original[manifest])
            first=prepare_rf_continuation(child,parent,[case],'solver_review',False,names,layout)
            self.assertEqual(first['replay']['replay_unit_count'],0)
            config_path=child/'run_config.json';config=json.loads(config_path.read_text())
            config['inputs'].update(continuation_plan=str(child/'inputs/simion_whole_unit_replay_plan.json'),
                continuation_predecessor_manifest=str(parent/'run_manifest.json'))
            config_path.write_text(json.dumps(config))
            (child/'run_manifest.json').write_text(json.dumps(build_run_manifest(config_path,'failed',output_paths=[],retention_api=_manifest_retention_api)))
            result=prepare_rf_continuation(grand,child,[case],'solver_review',False,names,layout)
            self.assertEqual(result['replay']['replay_unit_count'],0)
            self.assertEqual(result['replay']['reusable_unit_count'],1)
            self.assertEqual(result['replay']['units'][0]['terminal_outputs'],first['replay']['units'][0]['terminal_outputs'])
            retained = {Path(item["path"]).name: Path(item["path"])
                        for item in result["replay"]["units"][0]["terminal_outputs"]}
            self.assertEqual([row["particle_id"] for row in read_states(retained[state_name])], [1])
            self.assertEqual([row["particle_id"] for row in read_trajectory(retained[trajectory_name])], [1])
            self.assertEqual({path:path.read_bytes() for path in original},original)

    def test_archived_inventory_names_are_read_only_and_forbidden_in_current_scope(self):
        from msplatform.results.rf_continuation import rf_source_inventory_projection
        old_module = 'src/msplatform/backends/simion/rf_particle_source.py'
        for path in (old_module, 'projects/rf_multipole_ion_optics/runtime/simion_particle_source.py'):
            inventory = {'files': [{'path': path, 'sha256': 'old'}]}
            before = json.dumps(inventory, sort_keys=True)
            self.assertEqual(rf_source_inventory_projection(inventory, archived=True), {old_module: 'old'})
            self.assertEqual(json.dumps(inventory, sort_keys=True), before)
            with self.assertRaisesRegex(ValueError, 'archived source alias'):
                rf_source_inventory_projection(inventory, archived=False)

    def test_finite_checkpoint_preserves_the_real_mechanical_bracket_and_terminal(self):
        import csv
        from msplatform.adapters.simion.rf_batch_completion import validate_batch_completion
        from msplatform.applications.rf_observations import validate_exit_observations
        from msplatform.contracts.particle_events import PARTICLE_STATE_COLUMNS

        def row(pid, event, time, axial):
            values = dict.fromkeys(PARTICLE_STATE_COLUMNS, 0.)
            status = 'transmitted' if event == 'mechanical_exit' else 'lost' if event == 'terminal' else 'alive'
            values.update(particle_id=pid, event=event, status=status,
                          terminal_reason='unknown' if status == 'lost' else 'none',
                          time_us=time, elapsed_time_us=time-pid, axial_z_mm=axial, velocity_axial_m_s=1000.)
            return values

        bracket = [row(1, 'mechanical_exit_step_before', 4.5, 88.5),
                   row(1, 'mechanical_exit_step_after', 5.5, 89.5),
                   row(1, 'mechanical_exit', 5., 89.)]
        terminals = [row(1, 'terminal', 6., 89.3), row(2, 'terminal', 4., 20.)]
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            stdout, state, summary, mechanical, source = (root/name for name in (
                'stdout.txt', 'state.csv', 'summary.json', 'mechanical.csv', 'source.csv'))
            stdout.write_text('status,Fly completed. 2 splats, 1.25 seconds\n', encoding='utf-8')
            state.write_text('particle_id,event\n1,terminal\n2,terminal\n', encoding='utf-8')
            summary.write_text('{"solver":"SIMION","particles":2}', encoding='utf-8')
            source.write_text('particle_id,birth_time_s\n1,0.000001\n2,0.000002\n', encoding='utf-8')
            plan = dict(mechanical_exit_z_mm=89., aperture_radius_mm=1.)
            args = dict(stdout=stdout, state=state, summary=summary, particle_count=2)

            def write(rows):
                with mechanical.open('w', encoding='utf-8', newline='') as stream:
                    writer = csv.DictWriter(stream, fieldnames=PARTICLE_STATE_COLUMNS)
                    writer.writeheader()
                    writer.writerows(rows)

            validate_batch_completion(**args)
            for rows, exits in ((terminals, []), (bracket + terminals, [1])):
                write(rows)
                before = mechanical.read_bytes()
                census = validate_exit_observations(mechanical, source, plan)
                self.assertEqual(census['exit_particle_ids'], exits)
                self.assertEqual(census['mother_particle_ids'], [1, 2])
                validate_batch_completion(**args, mechanical=mechanical)
                self.assertEqual(mechanical.read_bytes(), before)

            for rows, reason in (
                (bracket + [terminals[0], dict(terminals[1], particle_id=3)], 'identities'),
                (bracket + terminals + [bracket[0]], 'repeats an event'),
                (bracket + terminals[:1], 'terminal rows'),
                (bracket[:1] + terminals, 'bracket must be complete'),
                (bracket[:2] + terminals, 'bracket must be complete'),
                (bracket[1:] + terminals, 'bracket must be complete'),
                (bracket + terminals + [dict(bracket[0], event='source')], 'event differ'),
            ):
                with self.subTest(reason=reason, events=[item['event'] for item in rows]):
                    write(rows)
                    with self.assertRaisesRegex(ValueError, reason):
                        validate_batch_completion(**args, mechanical=mechanical)

    def test_partial_and_full_reuse_require_bound_scientific_inputs(self):
        names = ("multipole_resolved_design", "particle_source", "solver_numerics", "simion_grid_audit",
                 "simion_fly_physics", "simion_gem", "simion_fly2", "simion_source_states", "simion_rf_drive_kernel",
                 "clock_authority", "instrument_epoch", "simion_layout_template_iob", "simion_layout_template_con")
        physical_keys = ("trajectory_quality", "rf_steps_per_period", "waveform", "rf_peak_v", "dc_amplitude_v",
            "frequency_hz", "phase_rad", "rod_lua", "static_lua", "maximum_time_us", "trajectory_plane_step_mm",
            "rod_z_min_mm", "rod_z_max_mm", "handoff_plane_mm", "census_plane_mm", "census_radius_mm",
            "radial_escape_radius_mm", "origin_x_mm", "origin_y_mm", "origin_z_mm", "backward_escape_plane_mm",
            "mechanical_exit_enabled", "mechanical_exit_plane_mm", "mechanical_exit_guard_mm",
            "mechanical_exit_aperture_radius_lua", "axial_axis", "gem2pa_args", "refine_args", "iob_args", "fly_args", "cases")
        physics_document = {"schema_version": 1, "role": "multipole_simion_fly_physics",
                            **{key: f"fixture-{key}" for key in physical_keys}}
        physics_document["cases"] = {"rf_on": {"rf": 1, "axial": 0}, "zero_rf_control": {"rf": 0, "axial": 0},
                                     "unused_case": {"rf": 1, "axial": 1}}
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            parent = root / "20261029_120000__sim__simion__parent"
            child = root / "20261029_120001__sim__simion__child"
            for run in (parent, child):
                (run / "inputs").mkdir(parents=True)
                inputs = {}
                for name in names:
                    path = run / "inputs" / (name + ".json")
                    path.write_text(json.dumps(physics_document) if name == "simion_fly_physics" else name, encoding="utf-8")
                    inputs[name] = str(path)
                inventory = run / "inputs/code_inventory.json"
                source_code = ["src/msplatform/applications/rf_simion_source.py",
                    "src/msplatform/adapters/simion/rf_source_projection.py",
                    "src/msplatform/adapters/simion/rf_ion11_source.py",
                    "src/msplatform/components/rf_multipole/source_validation.py",
                    "src/msplatform/components/rf_multipole/interface_geometry.py",
                    "src/msplatform/adapters/simion/particle_source_wire.py", "src/msplatform/contracts/particle_physics.py"]
                inventory.write_text(json.dumps({"files": [
                    {"path": "src/msplatform/adapters/simion/resources/simion_transport.lua", "sha256": "ABC"},
                    {"path": "src/msplatform/analysis/fixture.py", "sha256": run.name},
                ] + [{"path": name, "sha256": "same"} for name in source_code]}), encoding="utf-8")
                inputs["code_inventory"] = str(inventory)
                basis = run / "inputs/simion_pa_basis_identity.json"
                basis.write_text(json.dumps({"geometry": {"fixture": 1}, "builder_identity": {"runner_sha256": run.name}}), encoding="utf-8")
                inputs["simion_pa_basis_identity"] = str(basis)
                plan = run / "inputs/simion_execution_batch_plan.json"
                plan.write_text(json.dumps({"dispatch": "single_wave_parallel", "particle_count": 2, "batch_count": 2,
                    "batches": [{"index": i, "particle_id_min": i, "particle_id_max": i, "simion_particle_id_offset": i - 1} for i in (1, 2)]}), encoding="utf-8")
                inputs["simion_execution_batch_plan"] = str(plan)
                (run / "run_config.json").write_text(json.dumps({"schema_version": 2, "run_id": run.name,
                    "project": "rf_multipole_ion_optics", "mode": "resolved_design_transport", "inputs": inputs,
                    "parameters": {"case_set": "primary_only", "transport_table_format": TRANSPORT_TABLE_FORMAT},
                    "artifact_retention": {"policy_version":1,"class":"solver_review","reason":"inert continuation fixture; no native execution"}}), encoding="utf-8")
            (parent / "results").mkdir()
            (parent / "logs").mkdir()
            def complete(index: int, owner: Path = parent) -> list[Path]:
                state = Path(f"results/particle_states__rf_on__batch_{index:02d}.parquet")
                summary = Path(f"results/simion_summary__rf_on__batch_{index:02d}.json")
                log = Path(f"logs/simion_stdout__fly__rf_on__batch_{index}.txt")
                for path in (summary, log):
                    (owner / path).write_text(path.name, encoding="utf-8")
                _write_state(owner / state)
                receipt = Path(f"results/simion_batch_completion__rf_on__batch_{index:02d}.json")
                (owner / receipt).write_text(json.dumps({"schema_version": 2, "state_format": TRANSPORT_TABLE_FORMAT,
                    "role": "multipole_simion_completed_batch", "case": "rf_on",
                    "batch_index": index, "particle_id_min": index, "particle_id_max": index,
                    "particle_count": 1, "outputs": [str(log), str(state), str(summary)]}), encoding="utf-8")
                return [owner / path for path in (receipt, log, state, summary)]
            outputs = complete(1)
            def publish() -> None:
                manifest = build_run_manifest(parent / "run_config.json", "failed", output_paths=outputs, retention_api=_manifest_retention_api)
                (parent / "run_manifest.json").write_text(json.dumps(manifest), encoding="utf-8")
            publish()
            partial = prepare_rf_continuation(child, parent, ["rf_on"], "compact", False)
            self.assertEqual((partial["replay"]["reusable_unit_count"], partial["replay"]["replay_unit_count"]), (1, 1))
            two_cases = prepare_rf_continuation(child, parent, ["rf_on", "zero_rf_control"], "compact", False)
            self.assertEqual((two_cases["replay"]["reusable_unit_count"], two_cases["replay"]["replay_unit_count"]), (1, 3))
            partial = prepare_rf_continuation(child, parent, ["rf_on"], "compact", False)
            (child / "results").mkdir()
            (child / "logs").mkdir()
            child_config = json.loads((child / "run_config.json").read_text(encoding="utf-8"))
            child_config["inputs"]["continuation_plan"] = str(child / "inputs/simion_whole_unit_replay_plan.json")
            child_config["inputs"]["continuation_predecessor_manifest"] = str(parent / "run_manifest.json")
            (child / "run_config.json").write_text(json.dumps(child_config), encoding="utf-8")
            child_outputs = complete(2, child)
            child_manifest = build_run_manifest(child / "run_config.json", "failed", output_paths=child_outputs, retention_api=_manifest_retention_api)
            (child / "run_manifest.json").write_text(json.dumps(child_manifest), encoding="utf-8")
            grand = root / "20261029_120002__sim__simion__grand"
            shutil.copytree(child / "inputs", grand / "inputs")
            grand_config = json.loads(json.dumps(child_config).replace(str(child).replace("\\", "\\\\"), str(grand).replace("\\", "\\\\")))
            grand_config["run_id"] = grand.name
            (grand / "run_config.json").write_text(json.dumps(grand_config), encoding="utf-8")
            inherited = prepare_rf_continuation(grand, child, ["rf_on"], "compact", False)
            self.assertEqual((inherited["replay"]["reusable_unit_count"], inherited["replay"]["replay_unit_count"]), (2, 0))
            self.assertTrue(any(str(parent) in item["path"] for item in inherited["replay"]["units"][0]["terminal_outputs"]))
            outputs.extend(complete(2))
            publish()
            full = prepare_rf_continuation(child, parent, ["rf_on"], "compact", False)
            self.assertEqual((full["replay"]["reusable_unit_count"], full["replay"]["replay_unit_count"]), (2, 0))
            from contextlib import redirect_stdout
            import io
            from msplatform.applications.rf_continuation import main

            owner_path = child / "run_config.json"
            original = owner_path.read_bytes()
            worker = child / "inputs/store_worker_request.json"
            work = root / "work" / "finite-simion"
            work.mkdir(parents=True)
            draft = work / "rf_run_configuration.json"
            current = json.loads(original)
            identity = {key: current[key] for key in ("run_id", "project", "mode")}
            request = dict(schema_version=1, role="rf_store_worker_request", **identity,
                           package=dict(path_context=dict(artifact_root=str(root)), native_work=str(work),
                               artifact_run_dir=str(child), run_config=str(owner_path),
                               configuration_contribution=str(draft)))
            worker.write_text(json.dumps(request), encoding="utf-8")
            owner_path.write_text(json.dumps(dict(current, inputs=dict(store_worker_request=str(worker)),
                                               parameters={})), encoding="utf-8")
            owner_bytes = owner_path.read_bytes()
            draft_content = dict(current, role="multipole_resolved_simion_run_config")
            draft.write_text(json.dumps(draft_content), encoding="utf-8")
            command = ["prepare", "--predecessor", str(parent), "--project", current["project"],
                "--mode", current["mode"], "--run-dir", str(child), "--case", "rf_on", "--retention",
                "compact", "--output-layout", "finite", "--private-worker-configuration"]
            decoded = io.StringIO()
            with redirect_stdout(decoded):
                self.assertEqual(main(command), 0)
            self.assertEqual(json.loads(decoded.getvalue())["replay"], full["replay"])
            with self.assertRaisesRegex(ValueError, "current managed worker request"):
                main(["prepared" if token == "finite" else token for token in command])
            draft.write_text(json.dumps(dict(draft_content, role="multipole_resolved_comsol_run_config")),
                             encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "changes managed identity"):
                main(command)
            self.assertEqual(owner_path.read_bytes(), owner_bytes)
            owner_path.write_bytes(original)
            child_physics = child / "inputs/simion_fly_physics.json"
            unused_changed = json.loads(json.dumps(physics_document))
            unused_changed["cases"]["unused_case"]["rf"] = 3
            child_physics.write_text(json.dumps(unused_changed), encoding="utf-8")
            self.assertEqual(prepare_rf_continuation(child, parent, ["rf_on"], "compact", False)["replay"]["reusable_unit_count"], 2)
            child_physics.write_text(json.dumps(physics_document), encoding="utf-8")
            parent_manifest = parent / "run_manifest.json"
            parent_manifest_bytes = parent_manifest.read_bytes()
            parent_before = hashlib.sha256(parent_manifest_bytes).digest()
            state = parent / "results/particle_states__rf_on__batch_01.parquet"
            self.assertEqual([row["particle_id"] for row in read_states(state)], [1])
            parent_config_path = parent / "run_config.json"
            original_typed_config = parent_config_path.read_bytes()
            legacy_config = json.loads(original_typed_config)
            del legacy_config["parameters"]["transport_table_format"]
            parent_config_path.write_text(json.dumps(legacy_config), encoding="utf-8")
            publish()
            with self.assertRaisesRegex(ValueError, "transport table format"):
                prepare_rf_continuation(child, parent, ["rf_on"], "compact", False)
            parent_config_path.write_bytes(original_typed_config)
            parent_manifest.write_bytes(parent_manifest_bytes)
            original_state = state.read_bytes()
            state.write_bytes(b"corrupted")
            with self.assertRaisesRegex(ContractError, "hash differs"):
                prepare_rf_continuation(child, parent, ["rf_on"], "compact", False)
            state.write_bytes(original_state)
            physics = child / "inputs/simion_fly_physics.json"
            for key in physical_keys:
                physics.write_text(json.dumps({**physics_document, key: "changed"}), encoding="utf-8")
                with self.subTest(changed_physical_field=key), self.assertRaisesRegex(ValueError, "simion_fly_physics"):
                    prepare_rf_continuation(child, parent, ["rf_on"], "compact", False)
            physics.write_text(json.dumps(physics_document), encoding="utf-8")
            inventory = child / "inputs/code_inventory.json"
            original_inventory = json.loads(inventory.read_text(encoding="utf-8"))
            changed_inventory = json.loads(json.dumps(original_inventory))
            changed_inventory["files"][2]["sha256"] = "different-batch-slicing"
            inventory.write_text(json.dumps(changed_inventory), encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "batch source code differs"):
                prepare_rf_continuation(child, parent, ["rf_on"], "compact", False)
            inventory.write_text(json.dumps(original_inventory), encoding="utf-8")
            (child / "inputs/particle_source.json").write_text("different", encoding="utf-8")
            with self.assertRaisesRegex(ValueError, "particle_source"):
                prepare_rf_continuation(child, parent, ["rf_on"], "compact", False)
            (child / "inputs/particle_source.json").write_text("particle_source",encoding="utf-8")
            # New writes follow the real managed producer schema2.
            config_path=child/'run_config.json'
            original_config=config_path.read_bytes()
            last_plan=(child/'inputs/simion_whole_unit_replay_plan.json').read_bytes()
            for version in (1,True,3):
                document=json.loads(original_config);document['schema_version']=version
                config_path.write_text(json.dumps(document),encoding='utf-8')
                with self.subTest(current_schema=version),self.assertRaisesRegex(ValueError,'managed schema2'):
                    prepare_rf_continuation(child,parent,['rf_on'],'compact',False)
                self.assertEqual((child/'inputs/simion_whole_unit_replay_plan.json').read_bytes(),last_plan)
            config_path.write_bytes(original_config)
            inventory_document=json.loads(inventory.read_text())
            inventory_document['files'][2]['path']='projects/rf_multipole_ion_optics/runtime/simion_particle_source.py'
            inventory.write_text(json.dumps(inventory_document),encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'archived source alias'):
                prepare_rf_continuation(child,parent,['rf_on'],'compact',False)
            inventory.write_text(json.dumps(original_inventory),encoding='utf-8')
            self.assertEqual(hashlib.sha256(parent_manifest.read_bytes()).digest(), parent_before)
            parent_inventory = parent / 'inputs/code_inventory.json'
            historical_files = [row for row in original_inventory['files'] if row['path'] not in source_code[:3]]
            historical_files.append({'path': 'src/msplatform/backends/simion/rf_particle_source.py', 'sha256': 'same'})
            parent_inventory.write_text(json.dumps({'files': historical_files}), encoding='utf-8')
            publish()
            historical_before = {path: path.read_bytes() for path in (parent_inventory, parent_manifest)}
            with self.assertRaisesRegex(ValueError, 'batch source code differs: archived source alias'):
                prepare_rf_continuation(child, parent, ['rf_on'], 'compact', False)
            self.assertEqual({path: path.read_bytes() for path in historical_before}, historical_before)
            parent_config = parent / 'run_config.json'
            historical_config = json.loads(parent_config.read_text(encoding='utf-8'))
            historical_config['schema_version'] = 1
            parent_config.write_text(json.dumps(historical_config), encoding='utf-8')
            publish()
            from msplatform.results.rf_continuation import read_rf_predecessor_configuration
            self.assertEqual(read_rf_predecessor_configuration(parent_config), historical_config)
            with self.assertRaisesRegex(ValueError, 'historical configuration is read-only'):
                prepare_rf_continuation(child, parent, ['rf_on'], 'compact', False)
            self.assertEqual((child/'inputs/simion_whole_unit_replay_plan.json').read_bytes(), last_plan)


if __name__ == "__main__":
    unittest.main()
