"""Real paired-pulse Store failure and zero-native publication recovery tests."""
from pathlib import Path
import json
import os
import shutil
import sys
import tempfile
import unittest
from unittest.mock import patch

from msplatform.execution.context import ExecutionContext
from msplatform.execution.resources import resource_path
from msplatform.execution.run_session import RunSession
from msplatform.storage import ArtifactStore
from msplatform.applications import paired_accelerator_pulse as store_workflow
from msplatform.compute.paired_accelerator_pulse import PairedAcceleratorPulseRequest, calculate_paired_accelerator_pulse
from msplatform.execution.owner import recover_store_stage
from msplatform.io.manifest_records import file_record

PWSH = shutil.which("pwsh")
RUN_ID = "20261128_120000__test__simion__paired-pulse-store"


@unittest.skipUnless(os.name == "nt" and PWSH, "Windows PowerShell 7 required")
class PairedOwnerRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="paired-pulse-store-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = ArtifactStore(self.root / "store")
        simion = self.root / "simion.exe"
        simion.write_bytes(b"inert executable identity; never launched")
        self.context = ExecutionContext(workspace=self.root / "workspace",
            python_executable=Path(sys.executable), powershell_executable=Path(PWSH),
            tools={"simion": simion}, host_state_path=self.root / "private-host.sqlite3",
            policy_path=resource_path("host_resource_policy.json"), execution_root=self.root / "aliases")
        self.script = self.root / "paired_pulse_phase.ps1"
        self.script.write_text(r'''param($PhaseSpec,$Python)
$ErrorActionPreference='Stop'
. '__PROCESS_SUPPORT__'
$started=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks
Assert-RepositoryStoreWorkerAcknowledged -Started $started
$spec=Get-Content $PhaseSpec -Raw|ConvertFrom-Json -AsHashtable
$run=$env:MASS_SPECTROMETRY_RUN_DIRECTORY
if((Split-Path -Leaf $run)-cne$spec.run_id){throw 'run identity differs'}
if(-not$env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN){throw 'inherited host lease missing'}
if($spec.phase-eq'prepare'){
 $request=Join-Path $run 'inputs/request.json'
 Copy-Item -LiteralPath (Join-Path $run 'inputs/store_request.json') -Destination $request
 $started=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks
 & $Python -B -c 'import sys,json;from pathlib import Path;from msplatform.applications.paired_accelerator_pulse import prepare_managed_pulse_phase;prepare_managed_pulse_phase(Path(sys.argv[1]),int(sys.argv[2]),int(sys.argv[3]),Path(sys.argv[4]));Path(sys.argv[5]).write_text(json.dumps({"execution_root":sys.argv[6]}))' $PhaseSpec $PID $started $request (Join-Path $run 'inputs/pulse_frozen_context.json') '__REPO__'
 if($LASTEXITCODE-ne0){throw 'inert fixture pure preparation failed'}
}
if($spec.phase-eq'comsol'){
 $started=(Get-Process -Id $PID).StartTime.ToUniversalTime().Ticks
 & $Python -B -c 'import sys;from pathlib import Path;from msplatform.execution.paired_pulse_worker import authenticate_phase;s=authenticate_phase(Path(sys.argv[1]),int(sys.argv[2]),int(sys.argv[3]));assert s["phase"]=="comsol" and not s["adopt"]' $PhaseSpec $PID $started
 if($LASTEXITCODE-ne0){throw 'inert COMSOL phase could not authenticate'}
 # Exercise a real harmless child and observe its birth and exit; no solver is launched.
 $child=Start-Process -FilePath (Join-Path $PSHOME 'pwsh.exe') -ArgumentList '-NoProfile -NonInteractive -Command "Start-Sleep -Milliseconds 250; exit 0"' -WindowStyle Hidden -PassThru
 $childBirth=$child.StartTime.ToUniversalTime().Ticks
 if(-not$child.WaitForExit(30000)-or-not$child.HasExited-or$child.ExitCode-ne0){throw 'inert COMSOL child did not exit successfully'}
 if(-not$env:INERT_OMIT_COMSOL_COMPLETION){
  $completion=@{schema_version=1;role='comsol_launcher_completion';run_id=$spec.run_id;
   operations=@(@{operation_id='launcher-attempt-1';observation=@{exit_confirmed=$child.HasExited;returncode=$child.ExitCode;process_id=$child.Id;process_started_at_utc_ticks=$childBirth}});
   host_release=@{inherited=$true;token=$env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN;result=$null;error=$null}}
  [IO.File]::WriteAllText((Join-Path $run 'logs/comsol_completion.json'),($completion|ConvertTo-Json -Depth 20 -Compress))
 }
}
$failure=if($env:INERT_FAILURE){'INERT_SCIENTIFIC_FAILURE'}else{$null}
$receipt=@{operations=@();resource_releases=@();writer_completion_unknown=$false;host_release_unknown=$false;failure_reason=$failure;elapsed_seconds=0.;native_path_preparation=@{calls=0;elapsed_seconds=0.;transport_bytes=0}}
[IO.File]::WriteAllText((Join-Path $run ('results/paired_pulse_'+$spec.phase+'_native_completion.json')),($receipt|ConvertTo-Json -Depth 20 -Compress))
[IO.File]::WriteAllText((Join-Path $run 'results/inert.rows.csv'),"particle_id,state`n41,terminal`n")
if($env:INERT_FAILURE){exit 7}
'''.replace('__REPO__', str(Path(__file__).resolve().parents[3])).replace(
            '__PROCESS_SUPPORT__', str(resource_path('resource_process_support.ps1'))),encoding='utf-8')
        from tests.assembly.paired_accelerator.test_paired_pulse_current_static_source import PairedPulseCurrentStaticTests
        witness = PairedPulseCurrentStaticTests()
        self.addCleanup(witness.doCleanups)
        fixture_root = self.root / 'source_fixture'
        fixture_root.mkdir()
        self.request_path, *_ = witness.fixture(fixture_root, artifact_store=self.store)
        self.calls = 0
        self.arguments = None

    def invoke(self, *, failure=False, interrupt_publication=False, tamper_request=False, native=False,
               run_id=RUN_ID, predecessor=None, omit_comsol_completion=False):
        real_run = RunSession.run_process
        def inert_process(session, operation_id, **kwargs):
            self.calls += 1
            self.arguments = list(kwargs["arguments"])
            self.assertIn(operation_id, store_workflow.PHASE_IDS)
            if tamper_request:
                self.request_path.write_text('{"schema_version": 2}', encoding="utf-8")
            environment = dict(kwargs.get("environment", {}))
            if failure:
                environment["INERT_FAILURE"] = "1"
            if omit_comsol_completion:
                environment["INERT_OMIT_COMSOL_COMPLETION"] = "1"
            return real_run(session, operation_id, **dict(kwargs, environment=environment))
        clear_inherited_host = {name: "" for name in (
            "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN",
            "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID",
            "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE")}
        patches = [patch.dict(os.environ, clear_inherited_host),
                   patch.object(store_workflow, "_resource_records", return_value=[file_record(self.script)]),
                   patch.object(store_workflow, "load_completed_pulse_stages", return_value={key:None for key in ("particle_model","particle_exports","simion_baseline","simion_replay")}),
                   patch.object(RunSession, "run_process", new=inert_process)]
        if interrupt_publication:
            real_replace = os.replace
            def interrupted(source, destination):
                if (Path(source).is_relative_to(self.store.root / "work")
                        and Path(destination).is_relative_to(self.store.root / "runs")):
                    raise OSError("PAIRED_PULSE_PUBLICATION_SENTINEL")
                return real_replace(source, destination)
            patches.append(patch("msplatform.storage.store.os.replace", side_effect=interrupted))
        budget = None
        if native:
            budget = self.root / "budget.json"
            budget.write_text(json.dumps(dict(committed_new_bytes=32 * 1024**2,
                limits={name: 32 * 1024**2 for name in (
                    "wall_clock_seconds", "transient_run_directory_bytes", "process_tree_working_set_bytes",
                    "minimum_system_available_memory_bytes", "compact_final_retained_bytes")},
                host_budgets={"simion_flight": {}, "comsol": {}})), encoding="utf-8")
        try:
            for apply in patches:
                apply.start()
            return calculate_paired_accelerator_pulse(PairedAcceleratorPulseRequest(file_record(self.request_path),
                'execute' if native else 'prepare',file_record(predecessor) if predecessor else None),
                context=self.context,artifact_store=self.store,run_id=run_id,committed_new_bytes=32*1024**2,
                solver_authorized=native,execution_budget_path=budget)
        finally:
            for apply in reversed(patches):
                apply.stop()

    def test_real_store_success_and_repeat_recovery_without_native_rerun(self) -> None:
        result = self.invoke()
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["run_id"], RUN_ID)
        self.assertEqual(self.calls, 1)
        published = self.store.inspect_run(result["store_run_id"])
        self.assertTrue(published.is_dir())
        self.assertEqual(len(result["native_stage_asset_ids"]), 1)
        self.assertFalse(recover_store_stage(None, project="instrument_assembly", modes={store_workflow.MODE},
            artifact_store=self.store, store_run_id=result["store_run_id"])["run_recovered"])
        publication = json.loads((published / "run_manifest.json").read_bytes())
        borrowed = set(publication["required_assets"]) - set(result["native_stage_asset_ids"])
        self.assertTrue(borrowed)
        for asset_id in borrowed:
            asset = Path(self.store.asset_status(asset_id)["path"])
            manifests = list(asset.glob("runs/*/run_manifest.json"))
            if not manifests:
                continue
            manifest_path, = manifests
            original = manifest_path.read_bytes()
            dependency = json.loads(original)
            with self.assertRaisesRegex(ValueError, "not bound to the requested parent run"):
                recover_store_stage(None, artifact_store=self.store, stage_asset_id=asset_id,
                    store_run_id=result["store_run_id"], project=dependency["project"], modes={dependency["mode"]})
            try:
                manifest_path.write_bytes(original + b" ")
                with self.assertRaisesRegex(ValueError, "incomplete or modified"):
                    recover_store_stage(None, artifact_store=self.store, store_run_id=result["store_run_id"],
                        project="instrument_assembly", modes={store_workflow.MODE})
            finally:
                manifest_path.write_bytes(original)
            self.assertEqual(self.store.asset_status(asset_id)["state"], "ready")
        self.assertFalse(recover_store_stage(project="instrument_assembly", modes={store_workflow.MODE}, artifact_store=self.store,
            stage_asset_id=result["native_stage_asset_ids"][0], context=self.context)["stage_recovered"])
        self.assertEqual(self.calls, 1)
        with self.assertRaises(Exception):
            self.invoke()
        self.assertEqual(self.calls, 1)

    def test_interrupted_publication_rejects_tamper_then_replays_exact_run_once(self) -> None:
        from msplatform.execution.owner import recover_store_stage

        with self.assertRaisesRegex(OSError, "PAIRED_PULSE_PUBLICATION_SENTINEL") as caught:
            self.invoke(interrupt_publication=True)
        notes = caught.exception.__notes__
        store_id = next(note.rsplit(": ", 1)[1] for note in notes
                        if note.startswith("Paired pulse Store run_id: "))
        status = self.store.run_status(store_id)
        self.assertEqual(status["publication_status"], "publishing")
        work = self.store.root / Path(status["work_path"])
        manifest = work / "run_manifest.json"
        original = manifest.read_bytes()
        with self.store._db() as database:
            asset_id = database.execute(
                "SELECT asset_id FROM native_run_ids WHERE run_id=?", (RUN_ID,)).fetchone()[0]
            writer_token = database.execute(
                "SELECT token FROM run_writers WHERE run_id=?", (store_id,)).fetchone()[0]
        with self.store._control_lock(writer_token):
            with self.assertRaises(TimeoutError):
                recover_store_stage(None, project="instrument_assembly", modes={store_workflow.MODE},
                    artifact_store=self.store, store_run_id=store_id)
        self.assertEqual(self.store.run_status(store_id), status)
        self.assertEqual(self.store.asset_status(asset_id)["state"], "ready")
        self.assertEqual(manifest.read_bytes(), original)
        try:
            manifest.write_bytes(original + b" ")
            with self.assertRaisesRegex(ValueError, "missing or modified"):
                recover_store_stage(None, project="instrument_assembly", modes={store_workflow.MODE}, artifact_store=self.store, store_run_id=store_id)
        finally:
            manifest.write_bytes(original)
        recovered = recover_store_stage(self.context, artifact_store=self.store,
            stage_asset_id=asset_id, store_run_id=store_id,
            project="instrument_assembly", modes={store_workflow.MODE})
        self.assertFalse(recovered["stage_recovered"])
        self.assertTrue(recovered["run_recovered"])
        repeated = recover_store_stage(self.context, artifact_store=self.store,
            stage_asset_id=asset_id, store_run_id=store_id,
            project="instrument_assembly", modes={store_workflow.MODE})
        self.assertFalse(repeated["stage_recovered"])
        self.assertFalse(repeated["run_recovered"])
        published_manifest = self.store.inspect_run(store_id) / "run_manifest.json"
        self.assertEqual(published_manifest.read_bytes(), original)
        self.assertEqual(self.calls, 1)

    def test_recovery_rejects_cross_workflow_and_mismatched_parent_without_writes(self) -> None:
        from msplatform.execution.owner import recover_store_stage

        first = self.invoke()
        second_run_id = "20261128_120001__test__simion__paired-pulse-store"
        # Run identity belongs to the explicit runtime request, not the closed scientific author file.
        second = self.invoke(run_id=second_run_id)
        self.assertEqual(self.calls, 2)
        first_asset = first["native_stage_asset_ids"][0]
        first_manifest = Path(first["store_run_path"]) / "run_manifest.json"
        second_manifest = Path(second["store_run_path"]) / "run_manifest.json"
        before = (self.store.asset_status(first_asset), self.store.run_status(first["store_run_id"]),
                  self.store.run_status(second["store_run_id"]),
                  first_manifest.read_bytes(), second_manifest.read_bytes())
        cases = (
            dict(stage_asset_id=first_asset, store_run_id=first["store_run_id"],
                 project="ion_processor", modes={"native_gui_replay"}),
            dict(store_run_id=first["store_run_id"],
                 project="ion_processor", modes={"native_gui_replay"}),
            dict(stage_asset_id=first_asset, store_run_id=second["store_run_id"],
                 project="instrument_assembly", modes={store_workflow.MODE}),
        )
        for arguments in cases:
            with self.subTest(arguments=arguments), self.assertRaises(ValueError):
                recover_store_stage(self.context, artifact_store=self.store, **arguments)
            after = (self.store.asset_status(first_asset), self.store.run_status(first["store_run_id"]),
                     self.store.run_status(second["store_run_id"]),
                     first_manifest.read_bytes(), second_manifest.read_bytes())
            self.assertEqual(after, before)
        self.assertEqual(self.calls, 2)

    def test_failed_stage_preserves_scientific_failure_and_never_becomes_success(self) -> None:
        with self.assertRaisesRegex(Exception, "Observed process failed|INERT_SCIENTIFIC_FAILURE") as caught:
            self.invoke(failure=True)
        notes = caught.exception.__notes__
        store_id = next(note.rsplit(": ", 1)[1] for note in notes
                        if note.startswith("Paired pulse Store run_id: "))
        asset_id = next(note.rsplit(": ", 1)[1] for note in notes
                        if note.startswith("Paired pulse native stage asset_id: "))
        self.assertIn("Paired pulse scientific failure: INERT_SCIENTIFIC_FAILURE", notes)
        self.assertEqual(self.store.run_status(store_id)["execution_status"], "failed")
        with self.store._db() as database:
            state, reason = database.execute("SELECT state,failure FROM assets WHERE id=?", (asset_id,)).fetchone()
        self.assertEqual(state, "failed")
        self.assertIn("Observed process failed", reason)
        self.assertFalse(recover_store_stage(project="instrument_assembly", modes={store_workflow.MODE}, artifact_store=self.store,
            stage_asset_id=asset_id, context=self.context)["stage_recovered"])
        self.assertEqual(self.calls, 1)

    def test_predecessor_and_budget_are_explicit_immutable_inputs(self) -> None:
        prior_id = '20261128_110000__test__simion__paired-pulse-store'
        prior = self.invoke(run_id=prior_id)
        asset = Path(self.store.asset_status(prior['native_stage_asset_ids'][0])['path'])
        predecessor = asset / 'runs' / prior_id / 'run_manifest.json'
        original = predecessor.read_bytes()
        self.calls = 0
        result = self.invoke(native=True, predecessor=predecessor)
        self.assertEqual(predecessor.read_bytes(), original)
        self.assertEqual(result["status"], "success")
        self.assertEqual(self.calls,5)
        spec_path=Path(self.arguments[self.arguments.index('-PhaseSpec')+1])
        # The private phase spec is retained at the published stage after relocation.
        stage=Path(self.store.asset_status(result['native_stage_asset_ids'][0])['path'])/'runs'/RUN_ID
        spec=json.loads((stage/'inputs'/spec_path.name).read_text())
        self.assertEqual(spec['predecessor_manifest'],str(predecessor))
        self.assertEqual(spec['execution_budget'],str(self.root/'budget.json'))
        self.assertEqual(spec['mode'],'execute')

    def test_missing_comsol_child_receipt_rejects_publication_without_mutating_predecessor(self) -> None:
        from msplatform.io.strict_json import StrictJsonError

        prior_id = '20261128_110000__test__simion__paired-pulse-store'
        prior = self.invoke(run_id=prior_id)
        asset = Path(self.store.asset_status(prior['native_stage_asset_ids'][0])['path'])
        predecessor = asset / 'runs' / prior_id / 'run_manifest.json'
        original = predecessor.read_bytes()
        self.calls = 0
        with self.assertRaisesRegex(StrictJsonError, r'cannot read .*comsol_completion\.json') as caught:
            self.invoke(native=True, predecessor=predecessor, omit_comsol_completion=True)
        self.assertIsInstance(caught.exception.__cause__, FileNotFoundError)
        self.assertEqual(predecessor.read_bytes(), original)
        self.assertEqual(self.calls, 4)  # Comparison must not start without observed child stop.
        store_id = next(note.rsplit(': ', 1)[1] for note in caught.exception.__notes__
                        if note.startswith('Paired pulse Store run_id: '))
        self.assertNotEqual(self.store.run_status(store_id)['execution_status'], 'success')

    def test_request_tamper_after_admission_fails_closed(self) -> None:
        with self.assertRaises(PermissionError):
            self.invoke(tamper_request=True)
        self.assertEqual(self.calls, 1)


if __name__ == "__main__":
    unittest.main()
