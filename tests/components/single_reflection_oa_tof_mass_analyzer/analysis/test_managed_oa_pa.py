"""Exercise the production native-operation adapter with Python-only writers."""
from __future__ import annotations

from msplatform.results.pa_producer_handoffs import plan_pa_producer_handoffs
from msplatform.execution.pa_producer_handoffs import freeze_pa_producer_handoffs
from functools import partial
from msplatform.applications.pa_family_store import select_store_pa_producer_transaction


import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

from msplatform.io.file_identity import file_sha256


REPO = Path(__file__).resolve().parents[4]
BUILDER = REPO / "src/msplatform/applications/resources/build_oatof_simion_runtime.ps1"


def write_prepared_source(contract, destination):
    from msplatform.particle_release.dotnet_gaussian_box_ion11 import write_particle_source
    from msplatform.components.single_reflection_oa_tof.particle_source import validate_particle_source
    source,target=contract['particle_source'],contract['validation_target']
    write_particle_source(source_path=destination,particle_count=100,mass_amu=target['mass_amu'],charge=1,
        energy_mean_ev=target['initial_energy_mean_ev'],energy_std_ev=target['initial_energy_sigma_ev'],
        half_width_xyz_mm=tuple(source['size_'+axis+'_mm']/2 for axis in 'xyz'),
        center_xyz_mm=tuple(source['center_'+axis+'_mm'] for axis in 'xyz'),seed=7,validator=validate_particle_source)


def invoke_store_driver(*, root, store, run_id, mode, driver, driver_arguments, environment):
    from types import SimpleNamespace
    from msplatform.execution import owner
    from msplatform.execution.context import ExecutionContext
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.execution.resources import resource_path
    from msplatform.execution.retention import classify_file
    from msplatform.io.manifest_records import file_record

    context = ExecutionContext(workspace=root, python_executable=Path(sys.executable),
        powershell_executable=Path(shutil.which('pwsh')), tools={'simion':Path(sys.executable)},
        host_state_path=root/'host.sqlite3', policy_path=resource_path('host_resource_policy.json'))
    observed = {}
    def action(session):
        package = session.input_dir/'driver_package.json'
        session.declare_file(package, 'required_evidence')
        write_json_atomic(package, dict(run_dir=str(session.run_dir),
            artifact_run_dir=str(session.artifact_run_dir), input_dir=str(session.input_dir),
            result_dir=str(session.result_dir), log_dir=str(session.log_dir),
            run_config=str(session.run_config), summary=str(session.artifact_run_dir/'summary.json'),
            capacity_session=session.capacity_session))
        try:
            process = subprocess.run([shutil.which('pwsh'), '-NoProfile', '-File', str(driver),
                *map(str, driver_arguments), '-PackagePath', str(package)], cwd=root,
                env={**environment, **session.environment}, capture_output=True, text=True, encoding='utf-8', errors='replace',
                timeout=300, check=False)
            observed.update(returncode=process.returncode, stdout=process.stdout, stderr=process.stderr)
            if process.returncode != 0:
                raise RuntimeError('Store driver fixture failed: '+process.stdout+process.stderr)
            return dict(status='success', summary={}, output_paths=[], required_output_paths=[],
                        retention_preserve_paths=[], manifest_extra_fields={})
        finally:
            for path in session.artifact_run_dir.rglob('*'):
                if (path.is_file() and path != session.artifact_run_dir/'run_manifest.json'
                        and str(path) not in session.file_roles):
                    session.declare_file(path, classify_file(path))
    result = owner.run_managed_stage(context, descriptor=dict(project='fixture', mode=mode,
        software=['Python 3.11 software fixture']), run_id=run_id, payload={'fixture':mode},
        committed_new_bytes=512*1024*1024, commitment_inputs=[file_record(driver, 'required_evidence')],
        retention=dict(policy_version=1, **{'class':'solver_review'}, reason='inert Store driver fixture'),
        expected_operation_ids=[], operation_dependencies={}, action=action,
        action_record=file_record(Path(__file__), 'required_evidence'), artifact_store=store,
        completion_api=lambda:SimpleNamespace(recoverable_batch_logs=lambda _root:set()),
        use_short_execution_path=True)
    return result, observed


class ManagedOaPaTests(unittest.TestCase):
    def _stopped_current_builder(self):
        """Use the real private-owner child failure; payloads are explicitly inert."""
        from dataclasses import replace
        from tests.contracts.test_execution_runtime import NormalOwnerTests
        from tests.execution.test_pa_private_owner import _action
        from msplatform.execution.completion import no_particle_batch_completion_api
        from msplatform.execution.owner import run_managed_stage
        from msplatform.io.manifest_records import file_record

        temporary = tempfile.TemporaryDirectory(prefix='oa-stopped-current-')
        self.addCleanup(temporary.cleanup)
        root = Path(temporary.name)
        helper = NormalOwnerTests()
        policy = root / 'capacity.json'
        policy.write_text(json.dumps(helper._policy()), encoding='utf-8')
        context = replace(helper._context(root), capacity_policy_path=policy)
        if ledger := os.environ.get('MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH'):
            context = replace(context, host_state_path=Path(ledger))
        context.workspace.mkdir(parents=True)
        args = helper._arguments(root, partial(_action, fail=True))
        args.update(run_id='20261129_000001__test__python__oa-pa-stopped',
            expected_operation_ids=('simion_build',), operation_dependencies={},
            action_record=file_record(Path(sys.modules[_action.__module__].__file__), 'required_evidence'),
            completion_api=no_particle_batch_completion_api)
        with self.assertRaises(Exception) as caught:
            run_managed_stage(context, **args)
        self.assertTrue(list(args['artifact_store'].root.glob('assets/native_stage/*/*/runs/*/run_manifest.json')), str(caught.exception))
        store = args['artifact_store']
        manifest_path = next(store.root.glob('assets/native_stage/*/*/runs/*/run_manifest.json'))
        manifest = json.loads(manifest_path.read_text(encoding='utf-8'))
        self.assertEqual(manifest['status'], 'failed')
        child = json.loads((manifest_path.parent/'logs/child_completion.json').read_text(encoding='utf-8'))
        self.assertEqual(child['exit_code'], 7)
        self.assertTrue(child['worker_exit_confirmed'])
        transaction = next(store.root.glob('assets/simion_pa_family/*/*/transaction.json'))
        key, document = select_store_pa_producer_transaction(store, transaction)
        self.assertEqual(document['status'], 'building')
        self.assertFalse(document['files'])
        owner_result = next(store.root.glob('work/*/native-result-*.json'))
        return root, context, args, transaction, key, owner_result, manifest_path

    @staticmethod
    def _stopped_plan(store, transaction, key, result):
        from msplatform.execution.pa_producer_handoffs import plan_stopped_pa_producer_handoffs
        return plan_stopped_pa_producer_handoffs(store, [(transaction, result)], expected_cache_keys={key},
            select_transaction=partial(select_store_pa_producer_transaction, store))

    def test_stopped_current_handoff_recovers_after_repeated_worker_failure(self):
        # Completed/prepared v1 detached proofs are deliberately not accepted as
        # current builders. This tests current unsealed failure/recovery only.
        from tests.execution.test_pa_private_owner import _action
        from msplatform.execution.owner import run_managed_stage
        root, context, args, transaction, key, result, manifest = self._stopped_current_builder()
        store = args['artifact_store']
        original_manifest = manifest.read_bytes()
        plan = self._stopped_plan(store, transaction, key, result)
        failed = dict(args, action=partial(_action, fail=True, handoff=plan),
            run_id='20261129_000002__test__python__oa-pa-stopped-again')
        with self.assertRaises(Exception):
            run_managed_stage(context, **failed)
        second_result = next(store.root.glob('work/*/native-result-'+failed['run_id']+'.json'))
        second = json.loads(second_result.read_text(encoding='utf-8'))
        self.assertEqual(second['status'], 'failed')
        self.assertTrue(second['writers_confirmed'])
        plan = self._stopped_plan(store, transaction, key, second_result)
        recovered = run_managed_stage(context, **dict(args, action=partial(_action, handoff=plan),
            run_id='20261129_000003__test__python__oa-pa-recovered'))
        self.assertEqual(recovered['status'], 'success')
        asset_id = store.asset_id_at_path(transaction.parent.relative_to(store.root))
        self.assertIsNotNone(asset_id)
        self.assertEqual(store.asset_status(asset_id)['state'], 'ready')
        self.assertEqual(manifest.read_bytes(), original_manifest)

    def test_stopped_current_handoff_freezes_exact_owner_and_rejects_tamper(self):
        from msplatform.contracts.artifact_naming import validate_run_id
        from msplatform.execution.retention import verify_record
        from msplatform.results.pa_producer_handoffs import load_pa_producer_handoffs
        root, _, args, transaction, key, result, _ = self._stopped_current_builder()
        store = args['artifact_store']
        plan = self._stopped_plan(store, transaction, key, result)
        successor = store.root/'work/frozen-successor'
        (successor/'inputs').mkdir(parents=True)
        capacity = dict(role='store_native_stage_capacity', status='active', artifact_root=str(store.root))
        raw = result.read_bytes()
        bound = freeze_pa_producer_handoffs(successor, plan, expected_cache_keys={key}, store_capacity=capacity,
            select_transaction=partial(select_store_pa_producer_transaction, store))
        index = Path(bound['path'])
        mapping = json.loads(index.read_text(encoding='utf-8'))
        entry = mapping['entries'][key]
        self.assertEqual(Path(entry['result']['path']).read_bytes(), raw)
        selected = load_pa_producer_handoffs(index, successor, expected_cache_keys={key}, store_capacity=capacity,
            record_validator=verify_record, run_id_validator=validate_run_id)
        self.assertFalse(selected[key]['response_build_complete'])
        self.assertFalse(selected[key]['has_sealed_inventory'])
        Path(entry['snapshot']['path']).write_bytes(b'{}')
        with self.assertRaises(AssertionError):
            load_pa_producer_handoffs(index, successor, expected_cache_keys={key}, store_capacity=capacity,
                record_validator=verify_record, run_id_validator=validate_run_id)
        self.assertEqual(result.read_bytes(), raw)

    def test_stopped_handoff_freeze_rejects_source_change_between_precheck_and_copy(self):
        from unittest.mock import patch
        from msplatform.io.manifest_records import freeze_file
        root, _, args, transaction, key, result, _ = self._stopped_current_builder()
        store = args['artifact_store']
        plan = self._stopped_plan(store, transaction, key, result)
        successor = store.root/'work/frozen-successor'
        (successor/'inputs').mkdir(parents=True)
        capacity = dict(role='store_native_stage_capacity', status='active', artifact_root=str(store.root))
        original = result.read_bytes()
        def changed_copy(source, destination, **kwargs):
            if Path(source) == result:
                result.write_bytes(original + b'\n')
            return freeze_file(source, destination, **kwargs)
        with patch('msplatform.io.manifest_records.freeze_file', side_effect=changed_copy):
            with self.assertRaisesRegex(ValueError, 'changed after planning'):
                freeze_pa_producer_handoffs(successor, plan, expected_cache_keys={key}, store_capacity=capacity,
                    select_transaction=partial(select_store_pa_producer_transaction, store))
        self.assertFalse((successor/'inputs/pa_producer_handoffs/handoffs.json').exists())

    def test_external_predecessor_cannot_be_promoted_to_current_store_handoff(self):
        root, _, args, transaction, key, result, manifest = self._stopped_current_builder()
        store = args['artifact_store']
        external = root/'external-predecessor'
        external.mkdir()
        (external/'run_manifest.json').write_bytes(manifest.read_bytes())
        legacy = root/'external-owner-result.json'
        legacy.write_text(json.dumps(dict(schema_version=1, role='run_artifact_workflow_result', stage='complete',
            run_directory=str(external), terminal_published=True, capacity_finalized=True, lease_released=True,
            stopped_payload_receipt={})), encoding='utf-8')
        before = transaction.read_bytes()
        with self.assertRaisesRegex(ValueError, 'PA predecessor must belong to this Store'):
            plan_pa_producer_handoffs([(transaction, legacy)], expected_cache_keys={key}, artifact_root=store.root,
                select_transaction=partial(select_store_pa_producer_transaction, store))
        self.assertEqual(transaction.read_bytes(), before)
        with self.assertRaisesRegex(ValueError, 'absent or repeated'):
            self._stopped_plan(store, transaction, 'B'*64, result)

    def test_detached_builder_reaches_first_native_with_store_stage_and_cache(self):
        # Keep the frozen producer byte-identical. Only host admission is an
        # explicit software adapter; the outer test keeps its real GATE grant.
        # Python deliberately rejects SIMION's first argument, before any PA.
        from msplatform.execution.capacity_ledger import initialize_capacity_ledger
        from msplatform.execution.capacity_protection import load_capacity_protection_leases
        from msplatform.execution.oa_source_closure import (
            freeze_oa_source_closure, frozen_source_path, verify_oa_source_closure,
        )
        from msplatform.adapters.simion.oa_component_pa import compile_component_pa_plan
        from msplatform.adapters.simion.oatof_inputs import render_fly2, render_resolved_lua
        from msplatform.applications.oa_geometry_publication import render_program

        with tempfile.TemporaryDirectory(prefix="formal-oa-build-") as directory:
            root = Path(directory)
            project = REPO / "src/msplatform/components/single_reflection_oa_tof"
            artifacts = root / "artifacts"
            artifact_project = artifacts / "components" / "single_reflection_oa_tof_mass_analyzer"
            artifact_project.mkdir(parents=True)
            initialize_capacity_ledger(artifacts, objects=[])
            from msplatform.storage import ArtifactStore
            store = ArtifactStore(root/'artifact_store/oa_pa')
            closure = freeze_oa_source_closure(root / "code", artifact_project, science_root=REPO)
            frozen_builder = frozen_source_path(closure, BUILDER.relative_to(REPO).as_posix())
            inputs = root / "science"
            inputs.mkdir()
            contract = json.loads((project / "config/resolved_geometry.json").read_text(encoding="utf-8"))
            (inputs / "resolved.json").write_text(json.dumps(contract), encoding="utf-8")
            write_prepared_source(contract, inputs/"source_N100.ion")
            shutil.copyfile(project / "config/baseline.json", inputs / "baseline.json")
            for name, payload in {
                "oatof_resolved.lua": render_resolved_lua(contract),
                "oatof_ideal_grounded.lua": render_program(contract),
                "oatof_ideal_grounded.fly2": render_fly2(contract, particle_source_seed=7),
            }.items():
                (inputs / name).write_text(payload, encoding="utf-8")
            historical = root / "historical" / "formal" / "simion"
            historical.mkdir(parents=True)
            for stem in (inputs / "oa_layout", historical / "oa_layout", historical / "oatof_ideal_grounded"):
                for suffix in (".iob", ".con"):
                    stem.with_suffix(suffix).write_text("inert template; not opened before first native", encoding="utf-8")
            plan = compile_component_pa_plan(contract, repository_root=REPO, simion_exe=Path(sys.executable))
            (inputs / "plan.json").write_text(json.dumps(plan), encoding="utf-8")
            driver = root / "driver.ps1"
            driver.write_text(r'''
param($LiveRepo,$FrozenRepo,$Python,$ArtifactProject,$Inputs,$Historical,$Builder,$Report,$PackagePath)
$ErrorActionPreference='Stop';$PSNativeCommandUseErrorActionPreference=$false
. (Join-Path $LiveRepo 'src/msplatform/execution/resources/run_artifact_support.ps1')
# The test-owned Store stage authorizes this exact run. Native execution is an
# explicit software adapter, independent of any legacy capacity ledger.
$runId='20261029_010000__test__simion__detached-builder-boundary'
$artifactRoot=Split-Path (Split-Path $ArtifactProject -Parent) -Parent
$package=Get-Content -LiteralPath $PackagePath -Raw|ConvertFrom-Json -Depth 30
$run=[string]$package.artifact_run_dir
$builderArtifactRoot=Split-Path -Parent (Split-Path -Parent $run)
try{
 $sessionPath=Join-Path $package.log_dir 'capacity_session.json'
 Write-RunJson -Path $sessionPath -Value $package.capacity_session -Depth 32
 # Aliases are scoped to this fixture process and survive the producer's
 # normal dot-sourcing without editing any frozen source file.
 function Enter-FixtureHost {param($Role,$Stage,$RunId)
  if($Role-ne'SIMION'-or$Stage-ne'prepare'){throw 'Unexpected builder admission'}
  return [pscustomobject]@{inherited=$true;token='explicit-software-admission';role=$Role;stage=$Stage}
 }
 function Update-FixtureHost {param($Lease,$Stage,$Budget,$RetainedMemoryBytes);return $Lease}
 function Exit-FixtureHost {param($Lease,[switch]$PassThru);return $null}
 Set-Alias Enter-HostExecutionLease Enter-FixtureHost
 Set-Alias Update-HostResourceStage Update-FixtureHost
 Set-Alias Exit-HostResourceStage Exit-FixtureHost
 $ownedSource=Join-Path $run 'inputs/source_N100.ion'
 Copy-VerifiedRunInput -Source (Join-Path $Inputs 'source_N100.ion') -Destination $ownedSource|Out-Null
 $completion=Join-Path $run 'builder_completion.json'
 $env:PYTHONPATH=(Join-Path $FrozenRepo 'src');$env:PYTHONDONTWRITEBYTECODE='1'
 $build=@{SimionExe=$Python;OutputDir=(Join-Path $run 'simion');ArtifactProjectRoot=$builderArtifactRoot;
   RunId=$runId;ContractPath=(Join-Path $Inputs 'resolved.json');BaselinePath=(Join-Path $Inputs 'baseline.json');
   GeneratedTextDir=$Inputs;ParticleSeed=7;ParticleCount=100;SourceIonPath=$ownedSource;
   StoreCapacitySessionPath=$sessionPath;ComponentPlanPath=(Join-Path $Inputs 'plan.json');
   ContextSha256=('a'*64);DeferRunFinalization=$true}
 function Invoke-FixtureBuilder($Template,$Receipt) {
   try{& $Builder @build -TemplateIob $Template -CompletionPath $Receipt | Out-Host}
   catch{return $_.Exception.Message}
 }
 $templateDir=Join-Path $run 'inputs/template'
 $aliasIob=Join-Path $package.run_dir 'inputs/template/oa_layout.iob'
 $releaseReceipt=Join-Path $run 'historical_completion.json'
 $linkReceipt=Join-Path $run 'linked_completion.json'
 $external=Invoke-FixtureBuilder (Join-Path $Historical 'oatof_ideal_grounded.iob') $releaseReceipt
 New-Item -ItemType Junction -Path $templateDir -Target $Historical|Out-Null
 try{$linked=Invoke-FixtureBuilder $aliasIob $linkReceipt}
 finally{[IO.Directory]::Delete($templateDir)}
 foreach($name in @('oa_layout.iob','oa_layout.con')){
   Copy-VerifiedRunInput -Source (Join-Path $Inputs $name) -Destination (Join-Path $templateDir $name)|Out-Null
 }
 $failure=Invoke-FixtureBuilder $aliasIob $completion
 @{failure=$failure;completion=$completion;run=$run;short_template_path=($package.run_dir-ne$run);
   external=$external;release_receipt=$releaseReceipt;linked=$linked;link_receipt=$linkReceipt}|
   ConvertTo-Json|Set-Content -LiteralPath $Report -Encoding utf8
}finally{
 Remove-Item Alias:Enter-HostExecutionLease,Alias:Update-HostResourceStage,Alias:Exit-HostResourceStage -ErrorAction SilentlyContinue
}
''', encoding="utf-8")
            report = root / "report.json"
            _store_result, process = invoke_store_driver(root=root, store=store,
                run_id='20261029_010000__test__simion__detached-builder-boundary',
                mode='detached_builder_fixture', driver=driver,
                driver_arguments=[REPO, closure['code_root'], sys.executable, artifact_project,
                    inputs, historical, frozen_builder, report],
                environment={**os.environ, 'PYTHONDONTWRITEBYTECODE':'1',
                    'SIMULATION_PYTHON_EXE':sys.executable})
            self.assertEqual(process['returncode'], 0, process['stdout']+process['stderr'])
            result = json.loads(report.read_text(encoding="utf-8-sig"))
            self.assertTrue(result["short_template_path"], result)
            self.assertEqual(result["external"], "Runtime TemplateIob must be a frozen input of this managed run.")
            self.assertEqual(result["linked"], "Frozen OA template or component PA plan validation failed.")
            self.assertIn("managed OA layout iob is linked", process["stdout"] + process["stderr"])
            for name in ("release_receipt", "link_receipt"):
                rejected = json.loads(Path(result[name]).read_text(encoding="utf-8-sig"))
                self.assertEqual(rejected["operations"], [])
                self.assertIsNone(rejected["host_release"])
            self.assertIn("worker=1, native=2", result["failure"], result)
            completion = json.loads(Path(result["completion"]).read_text(encoding="utf-8-sig"))
            native = [item for item in completion["operations"] if item.get("operation_kind") != "python_metadata"]
            self.assertEqual(len(native), 1, completion)
            self.assertTrue(native[0]["observation"]["exit_confirmed"])
            self.assertEqual(native[0]["observation"]["returncode"], 2)
            self.assertTrue(native[0]["managed_process_completion"]["worker_exit_confirmed"])
            self.assertTrue(any(item["operation_id"] == "cache_accelerator_begin" for item in completion["operations"]))
            self.assertFalse(list(artifacts.rglob("current_generation.json")))
            self.assertFalse(list(artifacts.rglob("*.pa#")))
            self.assertFalse(load_capacity_protection_leases(artifacts)["protected_paths"])
            verify_oa_source_closure(closure)

    def test_cache_metadata_dispatch_waits_for_actual_writer_and_records_failures(self):
        from msplatform.applications.pa_family_worker import main
        from msplatform.storage import ArtifactStore
        from tests.simion.test_pa_family_cache import identity

        with tempfile.TemporaryDirectory(prefix="oa-cache-worker-") as directory:
            root = Path(directory)
            identity_path = root / "identity.json"
            identity_path.write_text(json.dumps(identity()), encoding="utf-8")
            typo_root = root / "typo-store"
            with self.assertRaisesRegex(ValueError, "artifact root requires an existing ArtifactStore"):
                main(["--action", "store-probe", "--store-root", str(typo_root),
                      "--identity", str(identity_path), "--filenames", "field.pa#,field.pa0,field.pa1"])
            self.assertFalse(typo_root.exists())
            ArtifactStore(root / "store")
            driver = root / "driver.ps1"
            driver.write_text(r'''
param($Repo,$Python,$Root,$Builder)
$ErrorActionPreference='Stop'
. (Join-Path $Repo 'tools/repository/resource_budget_support.ps1')
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Builder,[ref]$tokens,[ref]$errors)
$node=@($ast.FindAll({param($node) $node-is[Management.Automation.Language.FunctionDefinitionAst]-and
 $node.Name-eq'Invoke-ComponentCache'},$true))
if($node.Count-ne1){throw 'Expected the unique production cache dispatch.'}
. ([scriptblock]::Create($node[0].Extent.Text))
$script:cacheFactIndex=0
$actualManaged=(Get-Item Function:Invoke-RepositoryManagedPythonProcess).ScriptBlock
function Invoke-RepositoryManagedPythonProcess {
 param($Python,$ArgumentList,$WorkingDirectory,$StandardOutputPath,$StandardErrorPath)
 $ArgumentList=@($ArgumentList)
 $fact=Join-Path $Root ('worker-'+$script:cacheFactIndex+'.json');$script:cacheFactIndex++
 $ArgumentList[2]=$ArgumentList[2].Replace('from msplatform.applications.pa_family_worker import main;',
  'import os,json,sys; from pathlib import Path; Path(os.environ["CACHE_WORKER_FACT"]).write_text(json.dumps({"pid":os.getpid(),"python":sys.executable}),encoding="utf-8"); from msplatform.applications.pa_family_worker import main;')
 & $actualManaged -Python $Python -ArgumentList $ArgumentList -WorkingDirectory $WorkingDirectory `
  -StandardOutputPath $StandardOutputPath -StandardErrorPath $StandardErrorPath `
  -Environment @{CACHE_WORKER_FACT=$fact}
}
$repoRoot=$Repo;$python=$Python;$buildLogs=Join-Path $Root 'logs';New-Item -ItemType Directory $buildLogs|Out-Null
$nativeOperations=[Collections.Generic.List[object]]::new()
$probeArguments=@('--store-root',(Join-Path $Root 'store'),'--identity',(Join-Path $Root 'identity.json'),
 '--filenames','field.pa#,field.pa0,field.pa1')
$probe=Invoke-ComponentCache ($probeArguments+@('--action','store-probe')) 'probe'
$storeArguments=@('--store-root',(Join-Path $Root 'fresh-store'),'--identity',(Join-Path $Root 'identity.json'),
 '--filenames','field.pa#,field.pa0,field.pa1')
$transaction=Invoke-ComponentCache ($storeArguments+@('--action','store-advance')) 'begin'
$failure=$null
try{$null=Invoke-ComponentCache ($storeArguments+@('--action','not-an-action')) 'bad-action'}catch{$failure=$_.Exception.Message}
@{probe=$probe;transaction=$transaction;operations=$nativeOperations.ToArray();error=$failure;stopped=$script:allOperationsStopped}|
 ConvertTo-Json -Depth 64|Set-Content -LiteralPath (Join-Path $Root 'report.json') -Encoding utf8
''', encoding="utf-8")
            process = subprocess.run(["pwsh", "-NoProfile", "-File", str(driver), str(REPO), sys.executable,
                str(root), str(BUILDER)], cwd=REPO, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90)
            self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
            result = json.loads((root / "report.json").read_text(encoding="utf-8-sig"))
            self.assertEqual(result["probe"]["disposition"], "miss")
            self.assertTrue((root / "fresh-store" / ".msplatform-store").is_file())
            self.assertEqual(result["transaction"]["action_required"], "build")
            self.assertTrue(Path(result["transaction"]["transaction_directory"]).is_dir())
            self.assertTrue(result["stopped"])
            self.assertIn("Component cache operation failed", result["error"])
            self.assertEqual(len(result["operations"]), 3)
            for index, operation in enumerate(result["operations"]):
                self.assertEqual(operation["operation_kind"], "python_metadata")
                self.assertTrue(operation["observation"]["exit_confirmed"])
                self.assertEqual(operation["observation"]["returncode"] == 0, index < 2)
                self.assertTrue(operation["managed_process_completion"]["ownership_confirmed"])
                receipt = operation["managed_process_completion"]
                actual = json.loads((root / f"worker-{index}.json").read_text(encoding="utf-8"))
                self.assertEqual(receipt["worker_process_id"], actual["pid"])
                self.assertEqual(Path(actual["python"]).resolve(), Path(sys.executable).resolve())
                self.assertGreater(receipt["worker_started_at_utc_ticks"], 0)
                self.assertGreater(receipt["launcher_process_id"], 0)
                self.assertTrue(receipt["ack_attempted"] and receipt["worker_exit_confirmed"]
                                and receipt["launcher_exit_confirmed"]
                                and receipt["stdout_drained"] and receipt["stderr_drained"])
                print("CACHE_ACTUAL_WORKER=" + json.dumps({"actual": actual, "completion": receipt}))

    def test_guarded_flight_real_entry_keeps_guards_until_native_and_worker_completion(self):
        # Admission alone is a software fixture adapter. The production entry,
        # file guards, actual-worker handshake and native observer are real;
        # the explicitly synthetic native writer is Python, never SIMION.
        for case in ("pass", "nonzero", "changed_source", "unknown"):
            with self.subTest(case=case), tempfile.TemporaryDirectory(prefix="oa-flight-") as directory:
                root = Path(directory)
                repo = root / "repo"
                relatives = (
                    "src/msplatform/execution/resources/host_execution_lease.ps1", "src/msplatform/execution/host_resource_python.py",
                    "src/msplatform/execution/resources/run_artifact_support.ps1", "src/msplatform/execution/resources/require_powershell7.ps1",
                    "src/msplatform/execution/resources/resource_process_support.ps1", "src/msplatform/adapters/simion/resources/short_pa_path_support.ps1",
                    "src/msplatform/execution/process_observation.py",
                    "src/msplatform/applications/resources/run_oa_flight.ps1",
                )
                for relative in relatives:
                    target = repo / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    shutil.copyfile(REPO / relative, target)
                from tests.contracts.test_support.source_copy import copy_scientific_core
                from msplatform.execution.inputs import python_import_roots
                copy_scientific_core(REPO, repo)
                host = repo / "src/msplatform/execution/resources/host_execution_lease.ps1"
                host.write_text(host.read_text(encoding="utf-8") + r'''
function Enter-HostExecutionLease {
 param($Role,$Stage,$RunId)
 if($Role-ne'SIMION'-or$Stage-ne'flight'){throw 'wrong fixture stage request'}
 return [pscustomobject]@{inherited=$true;token='explicit-software-fixture'}
}
function Exit-HostResourceStage {param($Lease,[switch]$PassThru); return $null}
''', encoding="utf-8")
                artifact_support = repo / "src/msplatform/execution/resources/run_artifact_support.ps1"
                artifact_support.write_text(artifact_support.read_text(encoding="utf-8") + r'''
function Update-ArtifactWorkflowCapacitySession {
 param($Python,$RepoRoot,$Session)
 if($Session.status-ne'active'){throw 'fixture session is inactive'}
 return @{session=$Session}
}
function Invoke-RunToolRootContext {param($RepoRoot,$Operation);Push-Location $RepoRoot;try{&$Operation}finally{Pop-Location}}
''', encoding="utf-8")
                if case == "unknown":
                    resources = repo / "src/msplatform/execution/resources/resource_process_support.ps1"
                    resources.write_text(resources.read_text(encoding="utf-8") +
                        "\nfunction Get-ManagedSolverProcessSample {throw 'deliberate initial identity observation failure'}\n", encoding="utf-8")
                run = root / "artifacts/components/fixture/runs/fixture-run"
                runtime = run / "simion"
                runtime.mkdir(parents=True)
                logs = run / "logs"
                logs.mkdir()
                pa, iob = runtime / "fixture.pa0", runtime / "fixture.iob"
                pa.write_bytes(b"explicit software PA fixture")
                iob.write_bytes(b"explicit software IOB fixture")

                def record(path):
                    return {"path": str(path), "bytes": path.stat().st_size, "sha256": file_sha256(path)}

                receipt = {"schema_version": 1, "role": "oatof_simion_private_runtime", "status": "verified",
                    "run_id": run.name, "context_sha256": "a" * 64, "canonical_iob_verified": True,
                    "execution_alias_removed": True, "published_native_members_opened": False,
                    "output_directory": str(runtime), "simion_executable_sha256": file_sha256(Path(sys.executable)),
                    "files": [record(pa)], "iob": record(iob), "components": []}
                if case == "changed_source":
                    receipt["files"][0]["sha256"] = "0" * 64
                runtime_receipt = run / "runtime.json"
                runtime_receipt.write_text(json.dumps(receipt), encoding="utf-8")
                session = run / "session.json"
                session.write_text(json.dumps({"role": "store_native_stage_capacity", "status": "active",
                    "artifact_root": str(run.parents[1])}), encoding="utf-8")
                marker = run / "native_started.txt"
                code = ("from pathlib import Path\n" + f"Path({str(marker)!r}).write_text('started')\n"
                    + f"p=Path({str(pa)!r})\ntry:\n p.write_bytes(b'forbidden write')\n"
                    + "except PermissionError:\n print('software guard blocked write')\n"
                    + "else:\n raise RuntimeError('private PA guard was absent')\n"
                    + f"raise SystemExit({7 if case == 'nonzero' else 0})\n")
                result_path = logs / "result.json"
                request = {"schema_version": 2, "role": "oatof_managed_flight_request", "run_id": run.name,
                    "context_sha256": "a" * 64, "case_id": "fixture", "mode": "native",
                    "executable": sys.executable, "argv": ["-c", code, "fly", str(iob)], "cwd": str(runtime),
                    "stdout": str(logs / "native.stdout.log"), "stderr": str(logs / "native.stderr.log"),
                    "result_receipt": str(result_path), "warning_seconds": 30}
                request_path = run / "request.json"
                request_path.write_text(json.dumps(request), encoding="utf-8")
                driver = root / "driver.ps1"
                driver.write_text(r'''
param($Repo,$Python,$Request,$Runtime,$Session,$Report)
$ErrorActionPreference='Stop';$failure=$null
try{& (Join-Path $Repo 'src/msplatform/applications/resources/run_oa_flight.ps1') `
 -ExecutionRequestPath $Request -RuntimeReceiptPath $Runtime -StoreCapacitySessionPath $Session -PythonExe $Python -RepositoryRoot $Repo}
catch{$failure=$_.Exception.Message}
@{error=$failure;guard_count=$global:MassSpectrometryImmutablePaSourceGuards.Count}|
 ConvertTo-Json|Set-Content -LiteralPath $Report -Encoding utf8
# Every process in this fixture is now naturally exited; retained guards in
# the deliberately unknown arm are inspected before this test-owned cleanup.
. (Join-Path $Repo 'src/msplatform/adapters/simion/resources/short_pa_path_support.ps1')
foreach($path in @($global:MassSpectrometryImmutablePaSourceGuards.Keys)){Unprotect-ImmutablePaSource -Source $path|Out-Null}
''', encoding="utf-8")
                report = root / "report.json"
                process = subprocess.run(["pwsh", "-NoProfile", "-File", str(driver), str(repo), sys.executable,
                    str(request_path), str(runtime_receipt), str(session), str(report)], cwd=repo,
                    env={**os.environ, "PYTHONPATH": os.pathsep.join(python_import_roots(repo)),
                         "MASS_SPECTROMETRY_RUN_DIRECTORY":str(run),"MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY":str(run),
                         "MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH":str(root/'host.sqlite3'),
                         "MASS_SPECTROMETRY_HOST_CONTEXT_JSON":json.dumps(dict(workspace=str(root),python_executable=sys.executable,
                             host_state_path=str(root/'host.sqlite3'),policy_path=str(repo/'src/msplatform/execution/resources/host_resource_policy.json')))},
                    capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=90)
                self.assertEqual(process.returncode, 0, process.stdout + process.stderr)
                outcome = json.loads(report.read_text(encoding="utf-8-sig"))
                native = json.loads(result_path.read_text(encoding="utf-8-sig"))
                self.assertEqual(pa.read_bytes(), b"explicit software PA fixture")
                if case in {"pass", "nonzero"}:
                    self.assertTrue(marker.is_file())
                    self.assertTrue(native["native_exit_confirmed"])
                    self.assertEqual(native["native_returncode"], 7 if case == "nonzero" else 0)
                    self.assertTrue(native["managed_process_completion"]["ownership_confirmed"])
                    self.assertEqual(outcome["guard_count"], 0)
                    self.assertEqual(outcome["error"] is None, case == "pass")
                else:
                    self.assertFalse(marker.exists())
                    self.assertFalse(native["native_exit_confirmed"])
                    self.assertIsNotNone(outcome["error"])
                    self.assertEqual(outcome["guard_count"], 2 if case == "unknown" else 0)
                self.assertEqual(native["host_release"], {"inherited": True, "token": "explicit-software-fixture", "result": None, "error": None})

    def test_builder_actual_worker_handshake_preserves_native_failure_and_unknown(self):
        with tempfile.TemporaryDirectory(prefix="oa-pa-worker-") as directory:
            root = Path(directory)
            fixture_repo = root / "observer_failure_repo"
            for relative in ("src/msplatform/execution/host_resource_python.py", "src/msplatform/execution/process_observation.py",
                             "src/msplatform/__init__.py", "src/msplatform/io/__init__.py",
                             "src/msplatform/io/file_identity.py"):
                target = fixture_repo / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                shutil.copyfile(REPO / relative, target)
            from tests.contracts.test_support.source_copy import copy_scientific_core
            copy_scientific_core(REPO, fixture_repo)
            observer = fixture_repo / "src/msplatform/execution/process_observation.py"
            loaded = root / "observer_failure_loaded.txt"
            # Preserve the real package boundary even when the public gate adds
            # its repository to PYTHONPATH; prove the injected module executed.
            observer.write_text(observer.read_text(encoding="utf-8") +
                "\ndef process_working_set_bytes(process_id):\n" +
                f"    Path({str(loaded)!r}).write_text(str(Path(__file__).resolve()), encoding='utf-8')\n" +
                "    raise RuntimeError('deliberate native metric failure')\n",
                encoding="utf-8")
            driver = root / "driver.ps1"
            driver.write_text(r'''
param($Repo,$Python,$Root,$Builder,$ObserverFailureRepo)
$ErrorActionPreference='Stop'
. (Join-Path $Repo 'tools/repository/resource_budget_support.ps1')
$tokens=$null;$errors=$null
$ast=[Management.Automation.Language.Parser]::ParseFile($Builder,[ref]$tokens,[ref]$errors)
if($errors){throw $errors[0]}
$node=@($ast.FindAll({param($node) $node-is[Management.Automation.Language.FunctionDefinitionAst]-and
 $node.Name-eq'Invoke-OwnedSimionArguments'},$true))
if($node.Count-ne1){throw 'Expected the unique production native adapter.'}
. ([scriptblock]::Create($node[0].Extent.Text))
$repoRoot=$Repo;$python=$Python;$SimionExe=$Python;$outputFull=$Root
$buildLogs=Join-Path $Root 'logs';New-Item -ItemType Directory $buildLogs|Out-Null
$script:allOperationsStopped=$true
$report=[Collections.Generic.List[object]]::new()
foreach($code in @(0,7)){
 $label='native'+$code
 try{
  $result=Invoke-OwnedSimionArguments -ArgumentList @('-c',("print('real fixture native');raise SystemExit("+$code+")")) -OperationId $label
  $report.Add(@{label=$label;returned=$true;facts=$result;stopped=$script:allOperationsStopped})
 }catch{
  $report.Add(@{label=$label;returned=$false;facts=$_.Exception.Data['native_operation_observation'];
    stopped=$script:allOperationsStopped;error=$_.Exception.Message})
 }
}
$repoRoot=$ObserverFailureRepo
$env:PYTHONPATH=(Join-Path $ObserverFailureRepo 'src')+[IO.Path]::PathSeparator+$ObserverFailureRepo+[IO.Path]::PathSeparator+$env:PYTHONPATH
try{
 $result=Invoke-OwnedSimionArguments -ArgumentList @('-c',"import time;time.sleep(0.3)") -OperationId 'observer_failure'
 $report.Add(@{label='observer_failure';returned=$true;facts=$result;stopped=$script:allOperationsStopped})
}catch{
 $report.Add(@{label='observer_failure';returned=$false;facts=$_.Exception.Data['native_operation_observation'];
   stopped=$script:allOperationsStopped;error=$_.Exception.Message})
}
$repoRoot=$Repo
$env:PYTHONPATH=(Join-Path $Repo 'src')+[IO.Path]::PathSeparator+$Repo
function Get-ManagedSolverProcessSample {throw 'deliberate initial observation failure'}
$marker=Join-Path $Root 'must_not_start.txt'
try{
 $null=Invoke-OwnedSimionArguments -ArgumentList @('-c',"from pathlib import Path;Path(r'$marker').write_text('unexpected')") -OperationId 'unknown'
 throw 'Unknown initial observation unexpectedly passed.'
}catch{
 $report.Add(@{label='unknown';facts=$_.Exception.Data['native_operation_observation'];
   stopped=$script:allOperationsStopped;error=$_.Exception.Message;native_started=(Test-Path -LiteralPath $marker)})
}
$report.ToArray()|ConvertTo-Json -Depth 32|Set-Content -LiteralPath (Join-Path $Root 'report.json') -Encoding utf8
''', encoding="utf-8")
            result = subprocess.run(["pwsh", "-NoProfile", "-File", str(driver), str(REPO), sys.executable,
                str(root), str(BUILDER), str(fixture_repo)], cwd=REPO,
                env=dict(os.environ, PYTHONPATH=os.pathsep.join((str(REPO / "src"), str(REPO)))),
                capture_output=True, text=True, encoding="utf-8", errors="replace", check=False, timeout=90)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            rows = {row["label"]: row for row in json.loads((root / "report.json").read_text(encoding="utf-8-sig"))}
            for code in (0, 7):
                row = rows[f"native{code}"]
                self.assertEqual(row["returned"], code == 0, row)
                self.assertTrue(row["stopped"], row)
                facts = row["facts"]
                self.assertTrue(facts["observation"]["exit_confirmed"])
                self.assertEqual(facts["observation"]["returncode"], code)
                completion = facts["managed_process_completion"]
                self.assertEqual(completion["role"], "repository_managed_python_completion")
                for key in ("ownership_confirmed", "worker_exit_confirmed", "launcher_exit_confirmed", "stdout_drained", "stderr_drained"):
                    self.assertTrue(completion[key], completion)
            failure = rows["observer_failure"]
            self.assertTrue(loaded.is_file(), f"The fault observer was bypassed by another package import: {failure}")
            self.assertEqual(Path(loaded.read_text(encoding="utf-8")), observer.resolve())
            self.assertFalse(failure["returned"], failure)
            self.assertTrue(failure["stopped"], failure)
            self.assertEqual(failure["facts"]["observation"]["returncode"], 0)
            self.assertEqual(failure["facts"]["managed_process_completion"]["exit_code"], 1)
            self.assertIn("deliberate native metric failure", failure["error"])
            unknown = rows["unknown"]
            self.assertFalse(unknown["stopped"] or unknown["native_started"], unknown)
            self.assertFalse(unknown["facts"]["observation"]["exit_confirmed"])
            self.assertIn("deliberate initial observation failure", unknown["error"])


if __name__ == "__main__":
    unittest.main()
