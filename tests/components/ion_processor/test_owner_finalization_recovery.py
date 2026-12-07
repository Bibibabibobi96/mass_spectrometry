"""Standalone IP Store recovery adapters; the public owner holds the full matrix."""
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
from msplatform.applications import ion_processor as ip_application
from msplatform.compute.api import calculate
from msplatform.compute.ion_processor import IonProcessorNativeRequest
from msplatform.execution.owner import recover_store_stage
from msplatform.io.ip_collision_observations import RNG_FORMAT, RNG_NAME, publish_rng_observations
from msplatform.io.ip_sample_table import FORMAT, NAME, VALUES, publish_samples
from msplatform.io.manifest_records import file_record
from msplatform.results.ip_continuation import IP_FLIGHT_COMPLETION

PWSH = shutil.which("pwsh")
RUN_ID = "20261128_120000__test__simion__ip-store-recovery"


def _interrupted_publishing_writer(root, ready, release, result) -> None:
    store = ArtifactStore(root)
    run, work = store.begin_run()
    with store.inplace_asset("native_stage", "ip-live-writer") as (asset, path, claim, seal):
        stage_run = path / "runs" / RUN_ID
        stage_run.mkdir(parents=True)
        (stage_run / "run_manifest.json").write_text(json.dumps({
            "role": "simulation_run_manifest", "project": "ion_processor",
            "mode": ip_application.MODE, "run_id": RUN_ID, "status": "success"}), encoding="utf-8")
        seal()
    with store._transaction() as database:
        database.execute("INSERT INTO native_bindings VALUES(?,?,?,?,?,?,?,?,?,?,?)",
            ("live-binding", run, "host-token", "host-state", "host-owner", "host-file",
             ip_application.OPERATION_ID, None, None, "complete", None))
        database.execute("INSERT INTO native_binding_controls VALUES(?,?,?)",
            ("live-binding", claim, "claim"))
    (work / "payload").write_bytes(b"published evidence")
    with store.run_writer(run):
        store.mark_running(run)
        def pause(_source, _destination):
            result.send(run)
            ready.set()
            release.wait(30)
            raise OSError("publication interrupted")
        with patch("msplatform.storage.store.os.replace", side_effect=pause):
            try:
                store.publish_run(work, required_assets=(asset,), run_id=run)
            except OSError as error:
                if str(error) != "publication interrupted":
                    raise


def _write_inert_aggregate(directory: Path) -> None:
    """Synthetic child payload using the current typed writers; no native flight or force audit."""
    directory.mkdir()
    samples, rng = directory / NAME, directory / RNG_NAME
    publish_samples(samples, [{"particle_id": 1, **dict.fromkeys(VALUES, 0.0)}])
    publish_rng_observations(rng, [{"particle_id": 1, "global_particle_id": 1, "seed": 7}])

    def record(path, kind):
        return dict(file_record(path, "required_evidence", recorded_path=Path("results") / path.name),
                    format=kind)

    (directory / "batch_merge_receipt.json").write_text(json.dumps({
        "schema_version": 2, "role": "ion_processor_batch_merge", "all_ids_closed": True,
        "sampled_trajectory": record(samples, FORMAT), "collision_rng": record(rng, RNG_FORMAT),
    }), encoding="utf-8")


@unittest.skipUnless(os.name == "nt" and PWSH, "Windows PowerShell 7 required")
class OwnerFinalizationRecoveryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory(prefix="ip-store-recovery-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.store = ArtifactStore(self.root / "store")
        simion = self.root / "simion.exe"
        simion.write_bytes(b"inert executable identity; never launched")
        self.context = ExecutionContext(workspace=self.root / "workspace",
            python_executable=Path(sys.executable), powershell_executable=Path(PWSH),
            tools={"simion": simion}, host_state_path=self.root / "private-host.sqlite3",
            policy_path=resource_path("host_resource_policy.json"),
            execution_root=self.root / "aliases")
        _write_inert_aggregate(self.root / "aggregate")
        self.script = self.root / "inert_native_stage.ps1"
        self.script.write_text(r"""param($RunId,$PythonExe,$ResourceProfileStoreRoot,$SimionExe,$SourceProfile,$ConfigurationDirectory,$NativeFieldRun,$WholeUnitReplayManifest,$NativeWorkDirectory,[switch]$Failure)
$ErrorActionPreference='Stop'
$run=$env:MASS_SPECTROMETRY_RUN_DIRECTORY
$result=Join-Path $run 'results/science.json'
$completed=-not [bool]$Failure
$flight=@{schema_version=1;role='ion_processor_flight_completion';native_completed=$completed;writers_stopped=$true}
[IO.File]::WriteAllText((Join-Path $run 'results/native_flight_completion.json'),($flight|ConvertTo-Json -Compress))
if($completed){
  foreach($asset in (Get-ChildItem -LiteralPath (Join-Path $PSScriptRoot 'aggregate') -File)){
    [IO.File]::Copy($asset.FullName,(Join-Path (Join-Path $run 'results') $asset.Name))
  }
  [IO.File]::WriteAllText((Join-Path $run 'inputs/resolved_model.json'),'{}')
}
[IO.File]::WriteAllText($result,'{"role":"inert_science","run_id":"'+$RunId+'"}')
$role=if($Failure){'ion_processor_failed_run'}else{'ion_processor_functional_summary'}
$summary=@{schema_version=1;role=$role;status=$(if($Failure){'failed'}else{'success'});execution_status=$(if($Failure){'failed'}else{'completed'});science_status=$(if($Failure){'unknown'}else{'passed'});native_completed=$completed}
[IO.File]::WriteAllText((Join-Path $run 'summary.json'),($summary|ConvertTo-Json -Compress))
if($Failure){exit 7}
""", encoding="utf-8")
        self.profile_path = self.root / "runtime_profiles.json"
        from importlib.resources import files
        project = Path(str(files("msplatform.components.ion_processor")))
        _, original = ip_application._runtime_profile(project)
        profile = dict(original, committed_new_bytes=32 * 1024**2,
            limits=dict(original["limits"], transient_run_directory_bytes=32 * 1024**2))
        self.profile_path.write_text(json.dumps(dict(schema_version=1,
            role="ion_processor_runtime_profiles", project_id="ion_processor",
            profiles=[profile])), encoding="utf-8")
        self.profile = profile
        self.calls = 0

    def invoke(self, *, failure=False, interrupt_publication=False):
        real_run = RunSession.run_process
        def inert_process(session, operation_id, **kwargs):
            self.calls += 1
            self.assertEqual((kwargs["role"], kwargs["stage"]), ("SIMION", "evaluate_ion_processor"))
            arguments = list(kwargs["arguments"])
            arguments[arguments.index("-File") + 1] = str(self.script)
            if failure:
                arguments.append("-Failure")
            return real_run(session, operation_id, **dict(kwargs, arguments=arguments))
        patches = [patch.object(ip_application, "_runtime_profile",
                                return_value=(self.profile_path, self.profile)),
                   patch.object(RunSession, "run_process", new=inert_process)]
        if interrupt_publication:
            real_replace = os.replace
            def interrupted(source, destination):
                if (Path(source).is_relative_to(self.store.root / "work")
                        and Path(destination).is_relative_to(self.store.root / "runs")):
                    raise OSError("IP_PUBLICATION_SENTINEL")
                return real_replace(source, destination)
            patches.append(patch("msplatform.storage.store.os.replace", side_effect=interrupted))
        started = []
        try:
            for apply in patches:
                apply.start()
                started.append(apply)
            # This deliberately independent fixture owns its temporary host state.
            # Do not lend it the gate's token from a different host database.
            with patch.dict(os.environ):
                os.environ.pop("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN", None)
                os.environ.pop("MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH", None)
                return calculate(IonProcessorNativeRequest(), context=self.context,
                    artifact_store=self.store, run_id=RUN_ID)
        finally:
            for apply in reversed(started):
                apply.stop()

    def stage_asset(self):
        with self.store._db() as database:
            return database.execute("SELECT asset_id FROM native_run_ids WHERE run_id=?",(RUN_ID,)).fetchone()[0]

    def test_real_store_success_and_recovery_are_idempotent_without_native_rerun(self) -> None:
        result = self.invoke()
        self.assertEqual(result["status"], "success")
        self.assertEqual(self.calls, 1)
        self.assertTrue(self.store.inspect_run(result["store_run_id"]).is_dir())
        self.assertTrue(self.stage_asset())
        manifest = json.loads(Path(result["manifest"]["path"]).read_text(encoding="utf-8-sig"))
        self.assertTrue({Path(IP_FLIGHT_COMPLETION).name, NAME, RNG_NAME, "batch_merge_receipt.json"}
                        <= {Path(record["path"]).name for record in manifest["outputs"]})
        self.assertFalse(recover_store_stage(None, artifact_store=self.store, store_run_id=result["store_run_id"], project="ion_processor", modes={ip_application.MODE})["run_recovered"])
        self.assertFalse(recover_store_stage(self.context, artifact_store=self.store, stage_asset_id=self.stage_asset(), project="ion_processor", modes={ip_application.MODE})["stage_recovered"])
        self.assertEqual(self.calls, 1)

    def test_interrupted_publication_rejects_tamper_then_replays_exact_run_once(self) -> None:
        with self.assertRaisesRegex(OSError, "IP_PUBLICATION_SENTINEL") as caught:
            self.invoke(interrupt_publication=True)
        notes = caught.exception.__notes__
        store_id = next(note.rsplit(": ", 1)[1] for note in notes
                        if note.startswith("Store run_id: "))
        status = self.store.run_status(store_id)
        self.assertEqual(status["publication_status"], "publishing")
        work = self.store.root / Path(status["work_path"])
        manifest = work / "run_manifest.json"
        original = manifest.read_bytes()
        try:
            manifest.write_bytes(original + b" ")
            with self.assertRaisesRegex(ValueError, "missing or modified"):
                recover_store_stage(None, artifact_store=self.store, store_run_id=store_id, project="ion_processor", modes={ip_application.MODE})
        finally:
            manifest.write_bytes(original)
        self.assertTrue(recover_store_stage(None, artifact_store=self.store, store_run_id=store_id, project="ion_processor", modes={ip_application.MODE})["run_recovered"])
        self.assertFalse(recover_store_stage(None, artifact_store=self.store, store_run_id=store_id, project="ion_processor", modes={ip_application.MODE})["run_recovered"])
        self.assertEqual(self.calls, 1)

    def test_failed_native_stage_preserves_ids_and_never_becomes_success(self) -> None:
        with self.assertRaisesRegex(Exception, "Observed process failed|native workflow failed") as caught:
            self.invoke(failure=True)
        notes = caught.exception.__notes__
        store_id = next(note.rsplit(": ", 1)[1] for note in notes
                        if note.startswith("Store run_id: "))
        asset_id = self.stage_asset()
        self.assertEqual(self.store.run_status(store_id)["execution_status"], "failed")
        with self.store._db() as database:
            state, reason = database.execute("SELECT state,failure FROM assets WHERE id=?",
                (asset_id,)).fetchone()
        self.assertEqual(state, "failed")
        self.assertTrue("native workflow failed" in reason or "Observed process failed" in reason)
        self.assertFalse(recover_store_stage(self.context, artifact_store=self.store, stage_asset_id=asset_id, project="ion_processor", modes={ip_application.MODE})["stage_recovered"])
        self.assertEqual(self.calls, 1)

    def test_live_writer_blocks_real_publication_recovery_before_idempotent_replay(self) -> None:
        from multiprocessing import get_context
        context = get_context("spawn")
        ready = context.Event()
        release = context.Event()
        receive, send = context.Pipe(duplex=False)
        process = context.Process(target=_interrupted_publishing_writer,
            args=(str(self.store.root), ready, release, send))
        process.start()
        try:
            self.assertTrue(ready.wait(30))
            run_id = receive.recv()
            with self.assertRaises(TimeoutError):
                recover_store_stage(None, artifact_store=self.store, store_run_id=run_id, project="ion_processor", modes={ip_application.MODE})
            self.assertEqual(self.store.run_status(run_id)["publication_status"], "publishing")
            release.set()
            process.join(30)
            self.assertFalse(process.is_alive())
            self.assertEqual(process.exitcode, 0)
            self.assertTrue(recover_store_stage(None, artifact_store=self.store, store_run_id=run_id, project="ion_processor", modes={ip_application.MODE})["run_recovered"])
            self.assertFalse(recover_store_stage(None, artifact_store=self.store, store_run_id=run_id, project="ion_processor", modes={ip_application.MODE})["run_recovered"])
        finally:
            release.set()
            if process.is_alive():
                process.terminate()
                process.join(30)

    def test_shared_recovery_requires_exact_identity_without_scientific_dispatch(self):
        for options in (dict(store_run_id=""),dict(stage_asset_id="")):
            with self.assertRaises(ValueError):
                recover_store_stage(self.context,artifact_store=self.store,project="ion_processor",
                                    modes={ip_application.MODE},**options)



if __name__ == "__main__":
    unittest.main()
