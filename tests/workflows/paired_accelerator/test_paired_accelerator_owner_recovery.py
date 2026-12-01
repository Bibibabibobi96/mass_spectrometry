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
from msplatform.workflows.paired_accelerator_pulse import store_workflow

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
        self.script = self.root / "inert_paired_pulse_controller.ps1"
        self.script.write_text(r"""param($Request,$RunId,$Python,$RepoRoot,[switch]$DryRun,[switch]$SolverAuthorized,$ExecutionBudgetPath,$PredecessorManifest,$SimionExe)
$ErrorActionPreference='Stop'
$run=$env:MASS_SPECTROMETRY_RUN_DIRECTORY
if((Split-Path -Leaf $run)-cne$RunId){throw 'run identity differs'}
if(-not$env:MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN){throw 'inherited host lease missing'}
if(-not$env:MASS_SPECTROMETRY_HOST_CONTEXT_JSON){throw 'host context missing'}
$failed=[bool]$env:INERT_FAILURE
$summary=@{schema_version=1;role='paired_accelerator_pulse_summary';execution_status=$(if($failed){'failed'}else{'completed'});
 data_validity=$(if($failed){'incomplete'}else{'valid'});scientific_result=$(if($failed){'NOT_EVALUATED'}elseif($DryRun){'preparation_only'}else{'diagnostic_only'});
 qualification='no_numerical_equivalence_GUI_or_Formal_qualification';dry_run=[bool]$DryRun;particle_count=2;native_executed=$false;
 failure_stage=$(if($failed){'inert_science'}else{$null});failure_reason=$(if($failed){'INERT_SCIENTIFIC_FAILURE'}else{$null});recovery_action='none'}
[IO.File]::WriteAllText((Join-Path $run 'results/paired_pulse_summary.json'),($summary|ConvertTo-Json -Depth 20 -Compress))
[IO.File]::WriteAllText((Join-Path $run 'results/paired_pulse_native_completion.json'),'{"operations":[],"resource_releases":[]}')
[IO.File]::WriteAllText((Join-Path $run 'results/inert.rows.csv'),"particle_id,state`n41,terminal`n")
if($env:INERT_FAILURE){exit 7}
""", encoding="utf-8")
        self.request_path = self.root / "request.json"
        self.request_path.write_text('{"schema_version": 1}', encoding="utf-8")
        self.calls = 0
        self.arguments = None

    def invoke(self, *, failure=False, interrupt_publication=False, tamper_request=False, native=False,
               run_id=RUN_ID):
        real_run = RunSession.run_process
        def inert_process(session, operation_id, **kwargs):
            self.calls += 1
            self.arguments = list(kwargs["arguments"])
            self.assertEqual(operation_id, store_workflow.OPERATION_ID)
            if tamper_request:
                self.request_path.write_text('{"schema_version": 2}', encoding="utf-8")
            environment = dict(kwargs.get("environment", {}))
            if failure:
                environment["INERT_FAILURE"] = "1"
            return real_run(session, operation_id, **dict(kwargs, environment=environment))
        clear_inherited_host = {name: "" for name in (
            "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN",
            "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID",
            "MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE")}
        patches = [patch.dict(os.environ, clear_inherited_host),
                   patch.object(store_workflow, "_controller_path", return_value=self.script),
                   patch.object(RunSession, "run_process", new=inert_process)]
        if interrupt_publication:
            real_replace = os.replace
            def interrupted(source, destination):
                if (Path(source).is_relative_to(self.store.root / "work")
                        and Path(destination).is_relative_to(self.store.root / "runs")):
                    raise OSError("PAIRED_PULSE_PUBLICATION_SENTINEL")
                return real_replace(source, destination)
            patches.append(patch("msplatform.storage.store.os.replace", side_effect=interrupted))
        budget = predecessor = None
        if native:
            budget = self.root / "budget.json"
            budget.write_text(json.dumps(dict(committed_new_bytes=32 * 1024**2,
                limits={name: 32 * 1024**2 for name in (
                    "wall_clock_seconds", "transient_run_directory_bytes", "process_tree_working_set_bytes",
                    "minimum_system_available_memory_bytes", "compact_final_retained_bytes")},
                host_budgets={"simion_flight": {}, "comsol": {}})), encoding="utf-8")
            predecessor = self.root / "predecessor.json"
            predecessor.write_text('{"terminal": true}', encoding="utf-8")
        try:
            for apply in patches:
                apply.start()
            return store_workflow.run_paired_pulse_comparison(self.context, artifact_store=self.store,
                request_path=self.request_path, run_id=run_id, committed_new_bytes=32 * 1024**2,
                dry_run=not native, solver_authorized=native, execution_budget_path=budget,
                predecessor_manifest=predecessor)
        finally:
            for apply in reversed(patches):
                apply.stop()

    def test_real_store_success_and_repeat_recovery_without_native_rerun(self) -> None:
        result = self.invoke()
        self.assertEqual(result["status"], "success")
        self.assertEqual(result["run_id"], RUN_ID)
        self.assertEqual(self.calls, 1)
        self.assertTrue(self.store.inspect_run(result["store_run_id"]).is_dir())
        self.assertEqual(len(result["native_stage_asset_ids"]), 1)
        self.assertFalse(store_workflow.recover_paired_pulse_publication(
            artifact_store=self.store, store_run_id=result["store_run_id"])["recovered"])
        self.assertFalse(store_workflow.recover_paired_pulse_stage(artifact_store=self.store,
            native_stage_asset_id=result["native_stage_asset_ids"][0], context=self.context)["recovered"])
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
                store_workflow.recover_paired_pulse_publication(
                    artifact_store=self.store, store_run_id=store_id)
        self.assertEqual(self.store.run_status(store_id), status)
        self.assertEqual(self.store.asset_status(asset_id)["state"], "ready")
        self.assertEqual(manifest.read_bytes(), original)
        try:
            manifest.write_bytes(original + b" ")
            with self.assertRaisesRegex(ValueError, "missing or modified"):
                store_workflow.recover_paired_pulse_publication(artifact_store=self.store, store_run_id=store_id)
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
        request = json.loads(self.request_path.read_text(encoding="utf-8"))
        request["run_id"] = second_run_id
        self.request_path.write_text(json.dumps(request), encoding="utf-8")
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
        self.assertFalse(store_workflow.recover_paired_pulse_stage(artifact_store=self.store,
            native_stage_asset_id=asset_id, context=self.context)["recovered"])
        self.assertEqual(self.calls, 1)

    def test_predecessor_and_budget_are_explicit_immutable_inputs(self) -> None:
        result = self.invoke(native=True)
        self.assertEqual(result["status"], "success")
        self.assertIn(str(self.root / "predecessor.json"), self.arguments)
        self.assertIn(str(self.root / "budget.json"), self.arguments)
        self.assertIn("-SolverAuthorized", self.arguments)
        self.assertNotIn("-DryRun", self.arguments)

    def test_request_tamper_after_admission_fails_closed(self) -> None:
        with self.assertRaises(PermissionError):
            self.invoke(tamper_request=True)
        self.assertEqual(self.calls, 1)


if __name__ == "__main__":
    unittest.main()
