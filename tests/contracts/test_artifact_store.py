"""Small, real filesystem and process checks for dedicated store ownership."""
from __future__ import annotations

from multiprocessing import get_context
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import tempfile
import hashlib
import json
import os
import subprocess
from threading import Barrier
import unittest
from unittest.mock import patch

from msplatform.storage import ArtifactStore


def _claim_worker(root: str, identity: str, ready, release) -> None:
    store = ArtifactStore(root)
    with store.claim(identity):
        ready.set()
        if not release.wait(20):
            raise RuntimeError("parent failed to release claim")


def _crash_worker(root: str, identity: str, ready) -> None:
    store = ArtifactStore(root)
    with store.claim(identity), store.reserve(8):
        ready.set()
        os._exit(0)


def _running_worker(root: str, identity: str, ready, release, result) -> None:
    store = ArtifactStore(root)
    run, work = store.begin_run()
    (work / "resolved.json").write_text('{"input": 1}', encoding="utf-8")
    (work / "evidence.txt").write_text("partial", encoding="utf-8")
    with store.run_writer(run):
        store.mark_running(run)
        with store.claim(identity), store.reserve(8):
            result.send((run, str(work)))
            ready.set()
            release.wait(30)
            store.finish_run(run, "cancelled", reason="test complete")


def _inplace_writer(root: str, ready, result) -> None:
    store = ArtifactStore(root)
    with store.inplace_asset("native_stage", "interrupted-native") as (identity, path, _claim, _seal):
        (path / "partial").write_bytes(b"evidence")
        result.send((identity, str(path)))
        ready.set()
        get_context("spawn").Event().wait(30)


def _publishing_writer(root: str, ready, release, result) -> None:
    store = ArtifactStore(root)
    run, work = store.begin_run()
    (work / 'payload').write_bytes(b'published evidence')
    with store.run_writer(run):
        store.mark_running(run)
        def pause(_source, _destination):
            result.send(run)
            ready.set()
            release.wait(30)
            raise OSError('publication interrupted')
        with patch('msplatform.storage.store.os.replace', side_effect=pause):
            store.publish_run(work, run_id=run)


class ArtifactStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = ArtifactStore(Path(self.temp.name) / "store")

    def asset(self, key: str, content: bytes = b"abc") -> str:
        work = self.store.new_work()
        (work / "data").write_bytes(content)
        return self.store.put_asset("field", key, work)

    def test_named_directories_preserve_store_identity_after_reopen(self) -> None:
        store = self.store
        run_id, work = store.begin_run(scope="oa-srtof", operation="particle-tracing")
        self.assertRegex(work.name, r"^particle-tracing-[0-9]+$")
        (work / "terminal_states.parquet").write_bytes(b"test payload")
        with store.run_writer(run_id):
            store.mark_running(run_id)
            _, path = store.publish_run(work, run_id=run_id)
        self.assertEqual(path.relative_to(store.root).parts[:3], ("runs", "oa-srtof", "particle-tracing"))
        self.assertRegex(path.name, r"^run-[0-9]+$")
        reopened = ArtifactStore(store.root)
        self.assertEqual(reopened.resolve_run_id(path.name), run_id)
        self.assertEqual(reopened.inspect_run(run_id), path)
        self.assertEqual(reopened.list_runs(scope="oa-srtof", operation="particle-tracing")[0]["run_id"], run_id)
        self.assertEqual(reopened.list_runs(scope="mrtof"), [])
        for label in ("../outside", "con", "trailing."):
            with self.assertRaises(ValueError):
                reopened.begin_run(scope=label)

    def test_asset_directories_are_not_identity_and_are_not_reused(self) -> None:
        store = self.store
        with store.inplace_asset("field", "same physics", scope="oa-srtof") as (old_id, old, _, seal):
            (old / "field.h5").write_bytes(b"test payload")
            seal()
        self.assertRegex(old.name, r"^asset-[0-9]+$")
        self.assertNotEqual(old.name, old_id)
        self.assertEqual(store.asset_id_at_path(old.relative_to(store.root)), old_id)
        store.collect(target_bytes=0)
        with store.inplace_asset("field", "same physics", scope="oa-srtof") as (new_id, new, _, seal):
            (new / "field.h5").write_bytes(b"test payload")
            seal()
        self.assertGreater(int(new.name[6:]), int(old.name[6:]))
        self.assertEqual(ArtifactStore(store.root).asset_id_at_path(new.relative_to(store.root)), new_id)

    def test_publish_refuses_payload_changed_between_seal_and_registration(self) -> None:
        from msplatform.storage import store as store_module

        for case in ("overwrite", "replace", "add", "missing_manifest"):
            with self.subTest(case=case):
                run_id, work = self.store.begin_run()
                payload = work / "payload"
                payload.write_bytes(b"before")
                nested = work / "nested"
                nested.mkdir()
                (nested / "data").write_bytes(b"stable")
                original_records = store_module._records
                calls = []
                def inventory(root):
                    calls.append(root)
                    if len(calls) == 2:
                        if case == "overwrite":
                            stamp = payload.stat()
                            payload.write_bytes(b"rewrit")
                            os.utime(payload, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
                        elif case == "replace":
                            replacement = work / "replacement"
                            replacement.write_bytes(b"replac")
                            os.replace(replacement, payload)
                        elif case == "add":
                            (work / "late").write_bytes(b"extra")
                        else:
                            (work / "run_manifest.json").unlink()
                    return original_records(root)

                with self.store.run_writer(run_id):
                    self.store.mark_running(run_id)
                    with patch.object(store_module, "_records", side_effect=inventory):
                        with self.assertRaisesRegex(ValueError, "run payload changed while sealing publication"):
                            self.store.publish_run(work, run_id=run_id)
                    self.store.finish_run(run_id, "failed", reason="owner preserved seal failure")
                self.assertEqual(calls, [work, work])
                status = self.store.run_status(run_id)
                self.assertEqual(status["publication_status"], "unpublished")
                self.assertEqual(status["execution_status"], "failed")
                self.assertTrue(work.is_dir())
                self.assertFalse((self.store.root / status["run_path"]).exists())
                self.assertEqual((nested / "data").read_bytes(), b"stable")
                with self.assertRaises(KeyError):
                    self.store.recover_run_publication(run_id)
        self.assertEqual(self.store.recover_publications(), [])

    def test_publish_convenience_path_records_its_own_seal_failure(self) -> None:
        from msplatform.storage import store as store_module

        work = self.store.new_work()
        (work / "payload").write_bytes(b"before")
        original_records = store_module._records
        def inventory(root):
            if (root / "run_manifest.json").exists():
                (root / "payload").write_bytes(b"after")
            return original_records(root)

        with patch.object(store_module, "_records", side_effect=inventory):
            with self.assertRaisesRegex(ValueError, "run payload changed while sealing publication"):
                self.store.publish_run(work)
        manifest = json.loads((work / "run_manifest.json").read_text(encoding="utf-8"))
        status = self.store.run_status(manifest["run_id"])
        self.assertEqual(status["execution_status"], "failed")
        self.assertEqual(status["publication_status"], "unpublished")
        self.assertEqual(status["reason"], "run payload changed while sealing publication")
        self.assertEqual((work / "payload").read_bytes(), b"after")

    def test_one_run_publication_recovery_requires_dead_writer_and_is_idempotent(self) -> None:
        context = get_context('spawn')
        ready, release = context.Event(), context.Event()
        receive, send = context.Pipe(duplex=False)
        process = context.Process(target=_publishing_writer, args=(str(self.store.root), ready, release, send))
        process.start()
        try:
            self.assertTrue(ready.wait(20))
            run = receive.recv()
            with self.assertRaises(TimeoutError):
                self.store.recover_run_publication(run)
            process.terminate()
            process.join(20)
            self.assertFalse(process.is_alive())
            self.assertTrue(self.store.recover_run_publication(run))
            self.assertEqual(self.store.inspect_run(run).joinpath('payload').read_bytes(), b'published evidence')
            self.assertFalse(self.store.recover_run_publication(run))
        finally:
            if process.is_alive():
                process.terminate()
                process.join(20)

    def test_one_run_recovery_preserves_failure_and_rejects_active_or_missing_proof(self) -> None:
        run, work = self.store.begin_run()
        (work / 'payload').write_bytes(b'evidence')
        with self.store.run_writer(run):
            self.store.mark_running(run)
            with patch('msplatform.storage.store.os.replace', side_effect=OSError('interrupted')):
                with self.assertRaises(OSError):
                    self.store.publish_run(work, run_id=run)
            self.store.finish_run(run, 'failed', reason='original failure')
        with self.store._db() as db:
            token = db.execute('SELECT token FROM run_writers WHERE run_id=?', (run,)).fetchone()[0]
        with self.store._transaction() as db:
            db.execute('INSERT INTO native_bindings VALUES(?,?,?,?,?,?,?,?,?,?,NULL)',
                       ('active-fixture', run, 'host', 'host-path', '{}', '[]', 'worker', None, None, 'active'))
        with self.assertRaisesRegex(ValueError, 'active native binding'):
            self.store.recover_run_publication(run)
        with self.store._transaction() as db:
            db.execute('DELETE FROM native_bindings WHERE id=?', ('active-fixture',))
        self.assertTrue(self.store.recover_run_publication(run))
        self.assertEqual(self.store.run_status(run)['execution_status'], 'failed')
        self.assertEqual(self.store.run_status(run)['reason'], 'original failure')
        self.assertFalse(self.store.recover_run_publication(run))
        missing, work = self.store.begin_run()
        (work / 'payload').write_bytes(b'evidence')
        with self.store.run_writer(missing):
            self.store.mark_running(missing)
            with patch('msplatform.storage.store.os.replace', side_effect=OSError('interrupted')):
                with self.assertRaises(OSError):
                    self.store.publish_run(work, run_id=missing)
        with self.store._db() as db:
            missing_token = db.execute('SELECT token FROM run_writers WHERE run_id=?', (missing,)).fetchone()[0]
        self.assertNotEqual(token, missing_token)
        (self.store.root / 'control' / (missing_token + '.lock')).unlink()
        with self.assertRaisesRegex(ValueError, 'lock evidence'):
            self.store.recover_run_publication(missing)

    def test_one_run_recovery_rejects_modified_or_ambiguous_payload(self) -> None:
        for case in ('modified', 'ambiguous'):
            with self.subTest(case=case):
                run, work = self.store.begin_run()
                payload = work / 'payload'
                payload.write_bytes(b'original evidence')
                with self.store.run_writer(run):
                    self.store.mark_running(run)
                    with patch('msplatform.storage.store.os.replace', side_effect=OSError('interrupted')):
                        with self.assertRaises(OSError):
                            self.store.publish_run(work, run_id=run)
                    self.store.finish_run(run, 'failed', reason='original failure')
                if case == 'modified':
                    payload.write_bytes(b'tampered evidence')
                else:
                    destination = self.store.root / self.store.run_status(run)['run_path']
                    destination.mkdir()
                with self.assertRaisesRegex(ValueError, 'missing or modified|ambiguous'):
                    self.store.recover_run_publication(run)
                status = self.store.run_status(run)
                self.assertEqual(status['publication_status'], 'publishing')
                self.assertEqual(status['execution_status'], 'failed')
                self.assertEqual(status['reason'], 'original failure')

    def test_shared_required_reference_and_claim_survive_collection(self) -> None:
        identity = self.asset("same")
        for _ in range(2):
            work = self.store.new_work()
            (work / "result").write_text("ok", encoding="utf-8")
            run, _ = self.store.publish_run(work, required_assets=(identity,))
            self.assertTrue(self.store.inspect_run(run).exists())
        self.assertEqual(self.store.collect(100)["released_bytes"], 0)
        self.assertEqual(self.store.find_asset("same")[0], identity)

    def test_explicit_recovery_rejects_missing_or_blank_identity_before_store_access(self) -> None:
        from msplatform.execution.owner import recover_store_stage

        for selected in ({}, {"stage_asset_id": ""}, {"store_run_id": ""},
                         {"stage_asset_id": "", "store_run_id": "run"},
                         {"stage_asset_id": "stage", "store_run_id": ""}):
            with self.subTest(selected=selected), self.assertRaisesRegex(ValueError, "exact"):
                recover_store_stage(None, artifact_store=None, project="example", modes={"software"}, **selected)

    def test_explicit_recovery_validates_ready_stage_payload_without_republishing(self) -> None:
        from msplatform.execution.owner import recover_store_stage

        with self.store.inplace_asset("native_stage", "recovery-proof") as (stage, root, _, seal):
            run = root / "runs" / "terminal-stage"
            manifest = dict(role="simulation_run_manifest", project="example", mode="software",
                            run_id=run.name, status="success")
            request = dict(schema_version=1, role="run_artifact_workflow_request",
                package={"run_id": run.name}, prepared={}, paths={"artifact_root": str(self.store.root)},
                expected_operation_ids=[])
            completion = dict(schema_version=1, role="run_artifact_workflow_completion", run_id=run.name, status="success",
                              writer_completion={"operations": [], "resource_releases": []})
            for name, row in (("run_manifest.json", manifest), ("inputs/execution_request.json", request),
                              ("results/execution_completion.json", completion)):
                path = run / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(json.dumps(row), encoding="utf-8")
            output = run / "results/payload"
            output.write_bytes(b"sealed")
            seal()

        work = self.store.new_work()
        (work / "summary").write_bytes(b"published result")
        parent, _ = self.store.publish_run(work, required_assets=(stage,))
        for selected in ({"stage_asset_id": stage}, {"store_run_id": parent}):
            with self.subTest(selected=selected):
                output.write_bytes(b"sealed")
                options = dict(artifact_store=self.store, project="example", modes={"software"}, **selected)
                recovered = recover_store_stage(None, **options)
                self.assertFalse(recovered["stage_recovered"] or recovered["run_recovered"])
                output.write_bytes(b"forged")
                with self.assertRaisesRegex(ValueError, "incomplete or modified"):
                    recover_store_stage(None, **options)
                self.assertEqual(self.store.asset_status(stage)["state"], "ready")
                self.assertEqual(self.store.run_status(parent)["publication_status"], "ready")

    def test_recovery_distinguishes_produced_stages_from_borrowed_sources(self) -> None:
        from msplatform.execution.owner import recover_store_stage
        from msplatform.io.manifest_records import file_record

        def terminal(name, mode, version):
            with self.store.inplace_asset("native_stage", name, run_id=name) as (asset, root, _, seal):
                run = root / "runs" / name
                manifest = run / "run_manifest.json"
                wire = "managed_stage" if version == 2 else "run_artifact_workflow"
                request = dict(schema_version=version, role=wire + "_request",
                    paths={"artifact_root": str(self.store.root)}, expected_operation_ids=[])
                request.update({"stage": {"run_id": name}, "action": {}} if version == 2 else
                               {"package": {"run_id": name}, "prepared": {}})
                completion = dict(schema_version=version, role=wire + "_completion", run_id=name,
                    status="success", writer_completion={"operations": [], "resource_releases": []})
                if version == 2:
                    completion["runtime"] = {}
                for path, data in (
                    (manifest, dict(role="simulation_run_manifest", project="example", mode=mode,
                                    run_id=name, status="success")),
                    (run / "inputs/execution_request.json", request),
                    (run / "results/execution_completion.json", completion),
                ):
                    path.parent.mkdir(parents=True, exist_ok=True)
                    path.write_text(json.dumps(data), encoding="utf-8")
                seal()
            return asset, manifest, wire

        for version in (1, 2):
            with self.subTest(version=version):
                source, source_manifest, _ = terminal(f"source-{version}", "field", version)
                stage, stage_manifest, wire = terminal(f"stage-{version}", "flight", version)
                work = self.store.new_work()
                receipt = dict(schema_version=version, role=wire + "_result", stage="complete",
                    status="success", run_directory=str(stage_manifest.parent), manifest=file_record(stage_manifest))
                (work / f"native-result-stage-{version}.json").write_text(json.dumps(receipt), encoding="utf-8")
                parent, published = self.store.publish_run(work, required_assets=(source, stage))
                options = dict(artifact_store=self.store, store_run_id=parent, project="example", modes={"flight"})
                manifest_bytes = (published / "run_manifest.json").read_bytes()
                source_bytes = source_manifest.read_bytes()
                self.assertFalse(recover_store_stage(None, **options)["run_recovered"])
                with self.assertRaisesRegex(ValueError, "not bound to the requested parent run"):
                    recover_store_stage(None, **dict(options, modes={"field"}, stage_asset_id=source))
                try:
                    source_manifest.write_bytes(source_bytes + b" ")
                    with self.assertRaisesRegex(ValueError, "incomplete or modified"):
                        recover_store_stage(None, **options)
                finally:
                    source_manifest.write_bytes(source_bytes)
                self.assertFalse(recover_store_stage(None, **options)["run_recovered"])
                self.assertEqual(self.store.asset_status(source)["state"], "ready")
                self.assertEqual((published / "run_manifest.json").read_bytes(), manifest_bytes)
                if version == 2:
                    pending, pending_work = self.store.begin_run()
                    (pending_work / f"native-result-stage-{version}.json").write_text(json.dumps(receipt), encoding="utf-8")
                    destination = self.store.root / self.store.run_status(pending)["run_path"]
                    replace = os.replace

                    def interrupt_after_move(src, dst):
                        replace(src, dst)
                        if Path(src) == pending_work and Path(dst) == destination:
                            raise OSError("interrupted after the publication directory moved")

                    with self.store.run_writer(pending):
                        self.store.mark_running(pending)
                        with patch("msplatform.storage.store.os.replace", side_effect=interrupt_after_move):
                            with self.assertRaisesRegex(OSError, "interrupted after the publication directory moved"):
                                self.store.publish_run(pending_work, required_assets=(source, stage), run_id=pending)
                    self.assertTrue(recover_store_stage(None, **dict(options, store_run_id=pending))["run_recovered"])
                    self.assertFalse(recover_store_stage(None, **dict(options, store_run_id=pending))["run_recovered"])

    def test_process_claim_competes_with_gc_without_sleep(self) -> None:
        identity = self.asset("protected")
        context = get_context("spawn")
        ready, release = context.Event(), context.Event()
        process = context.Process(target=_claim_worker, args=(str(self.store.root), identity, ready, release))
        process.start()
        try:
            self.assertTrue(ready.wait(20))
            self.assertEqual(self.store.collect(100)["released_bytes"], 0)
        finally:
            release.set()
            process.join(20)
        self.assertEqual(process.exitcode, 0)
        self.assertEqual(self.store.collect(100)["released_bytes"], 3)
        self.assertIsNone(self.store.find_asset("protected"))

    def test_missing_member_is_miss_and_other_asset_remains(self) -> None:
        first = self.asset("first")
        second = self.asset("second", b"other")
        path = self.store.find_asset("first")[1]
        (path / "data").unlink()
        self.assertIsNone(self.store.find_asset("first"))
        self.assertEqual(self.store.find_asset("second")[0], second)
        self.assertNotEqual(first, second)

    def test_soft_pressure_and_physical_capacity(self) -> None:
        self.store.high, self.store.low = 0, 0
        self.asset("discard")
        with self.store.reserve(0):
            self.assertIsNone(self.store.find_asset("discard"))
        with patch("msplatform.storage.store.shutil.disk_usage") as disk:
            disk.return_value = type("Usage", (), {"free": 0})()
            with self.assertRaises(OSError):
                with self.store.reserve(1):
                    pass

    def test_resume_delete_pending_and_publish_after_interruption(self) -> None:
        identity = self.asset("pending")
        with self.store._transaction() as db:
            db.execute("UPDATE assets SET state='delete_pending' WHERE id=?", (identity,))
        with self.assertRaises(KeyError):
            with self.store.claim(identity):
                self.fail("a pending deletion must not gain a new claim")
        with self.assertRaises(KeyError):
            self.store.pin(identity)
        self.assertEqual(self.store.collect()["released_bytes"], 3)
        work = self.store.new_work()
        (work / "payload").write_bytes(b"x")
        from msplatform.storage.store import _records
        import json
        (work / "run_manifest.json").write_text(json.dumps({"schema_version": 1, "run_id": "interrupted", "files": _records(work)}), encoding="utf-8")
        records = json.dumps(_records(work), sort_keys=True)
        with self.store._transaction() as db:
            db.execute("INSERT INTO runs VALUES(?,?,?,?,?)", ("interrupted", "runs/2026/11/interrupted", "publishing", records, work.name))
        self.assertEqual(self.store.recover_publications(), ["interrupted"])
        self.assertTrue((self.store.inspect_run("interrupted") / "payload").exists())

    def test_failed_removal_is_not_credited_and_is_retried(self) -> None:
        self.asset("locked")
        with patch("msplatform.storage.store.shutil.rmtree", side_effect=PermissionError("locked")):
            report = self.store.collect(3)
        self.assertEqual(report["released_bytes"], 0)
        self.assertEqual(len(report["failures"]), 1)
        self.assertEqual(self.store.collect()["released_bytes"], 3)

    def test_reserve_continues_after_locked_cache_and_preserves_protected(self) -> None:
        locked = self.asset("locked", b"aaa")
        removable = self.asset("removable", b"123456")
        pinned = self.asset("pinned", b"p")
        claimed = self.asset("claimed", b"c")
        self.store.pin(pinned)
        locked_path = self.store.find_asset("locked")[1]
        removable_path = self.store.find_asset("removable")[1]
        from shutil import rmtree

        def remove(path):
            if path == locked_path:
                raise PermissionError("locked")
            rmtree(path)

        def disk_usage(_path):
            return type("Usage", (), {"free": 0 if removable_path.exists() else 6})()

        with self.store.claim(claimed), patch("msplatform.storage.store.shutil.rmtree", side_effect=remove), \
                patch("msplatform.storage.store.shutil.disk_usage", side_effect=disk_usage):
            with self.store.reserve(5):
                self.assertFalse(removable_path.exists())
                self.assertIsNotNone(self.store.find_asset("pinned"))
                self.assertIsNotNone(self.store.find_asset("claimed"))
        with self.store._db() as db:
            states = dict(db.execute("SELECT id,state FROM assets"))
            failure = db.execute("SELECT failure FROM assets WHERE id=?", (locked,)).fetchone()[0]
        self.assertEqual(states[locked], "delete_pending")
        self.assertEqual(states[removable], "deleted")
        self.assertEqual(states[pinned], "ready")
        self.assertEqual(states[claimed], "ready")
        self.assertIn("locked", failure)

    def test_capacity_refusal_reports_final_free_space_and_distinguishes_gc_outcomes(self) -> None:
        from types import SimpleNamespace
        from shutil import rmtree

        self.store.safety = 5
        blocked = self.asset("blocked", b"aaa")
        pinned = self.asset("pinned", b"p")
        claimed = self.asset("claimed", b"c")
        removable = self.asset("removable", b"123456")
        self.store.pin(pinned)
        blocked_path = self.store.asset_status(blocked)["path"]

        def remove(path):
            if path == blocked_path:
                raise PermissionError("locked")
            rmtree(path)

        with self.store.reserve(7), self.store.claim(claimed), \
                patch.object(self.store, "collect", wraps=self.store.collect) as collect, \
                patch("msplatform.storage.store.shutil.rmtree", side_effect=remove) as remove_tree, \
                patch("msplatform.storage.store.shutil.disk_usage",
                      side_effect=[SimpleNamespace(free=11), SimpleNamespace(free=12)]) as disk:
            with self.assertRaisesRegex(OSError, "^insufficient physical capacity after cache collection") as caught:
                with self.store.reserve(13):
                    self.fail("failed admission cannot own a reservation")
            self.assertEqual(str(caught.exception).split("; ", 1)[1],
                "free_bytes=12, safety_bytes=5, reserved_remaining_bytes=7, requested_peak_bytes=13, "
                "shortfall_bytes=13, gc_released_bytes=6, gc_protected_assets_skipped=2, gc_failed_assets=1")
            collect.assert_called_once_with(14)
            self.assertEqual((disk.call_count, remove_tree.call_count), (2, 2))
            with self.store._db() as db:
                self.assertEqual(db.execute("SELECT remaining FROM reservations").fetchall(), [(7,)])
            self.assertEqual(self.store.asset_status(blocked)["state"], "delete_pending")
            self.assertEqual(self.store.asset_status(removable)["state"], "deleted")
            self.assertTrue(all(self.store.asset_status(asset)["state"] == "ready" for asset in (pinned, claimed)))

    def test_gc_lock_capacity_refusal_distinguishes_lock_from_protected_asset(self) -> None:
        from types import SimpleNamespace

        self.store.safety = 5
        pinned = self.asset("pinned")
        self.store.pin(pinned)
        with self.store.reserve(7), self.store._gc_guard(), \
                patch.object(self.store, "collect", wraps=self.store.collect) as collect, \
                patch("msplatform.storage.store.shutil.disk_usage", return_value=SimpleNamespace(free=11)) as disk:
            with self.assertRaisesRegex(TimeoutError, "^process lock is held:") as caught:
                with self.store.reserve(13):
                    self.fail("a locked collection cannot own a reservation")
            self.assertEqual(str(caught.exception).split("; ", 1)[1],
                "physical_gc=lock_busy, free_bytes=11, safety_bytes=5, reserved_remaining_bytes=7, "
                "requested_peak_bytes=13, shortfall_bytes=14")
            collect.assert_called_once_with(14)
            disk.assert_called_once_with(self.store.root)
        self.assertEqual(self.store.asset_status(pinned)["state"], "ready")
        self.assertEqual(self.store.collect(13),
                         {"released_bytes": 0, "failures": [], "protected_assets_skipped": 1})
        self.assertEqual(self.store.collect(),
                         {"released_bytes": 0, "failures": [], "protected_assets_skipped": 0})

    def test_scoped_collection_preserves_other_caches_and_active_claims(self) -> None:
        unrelated = self.asset("unrelated")
        candidate = self.asset("candidate")
        with self.store.claim(candidate):
            self.assertEqual(self.store.collect(100, asset_ids=(candidate,)),
                             {"released_bytes": 0, "failures": [], "protected_assets_skipped": 1})
        self.assertEqual(self.store.collect(100, asset_ids=(candidate,))["released_bytes"], 3)
        self.assertEqual(self.store.asset_status(candidate)["state"], "deleted")
        self.assertEqual(self.store.asset_status(unrelated)["state"], "ready")

    def test_scoped_collection_does_not_remove_required_input(self) -> None:
        candidate = self.asset("required-pa")
        work = self.store.new_work()
        (work / "result").write_bytes(b"retained flight result")
        self.store.publish_run(work, required_assets=(candidate,))
        self.assertEqual(self.store.collect(100, asset_ids=(candidate,))["protected_assets_skipped"], 1)
        self.assertEqual(self.store.asset_status(candidate)["state"], "ready")

    def test_scoped_collection_does_not_retry_other_pending_deletes(self) -> None:
        unrelated = self.asset("unrelated")
        candidate = self.asset("candidate")
        with patch("msplatform.storage.store.shutil.rmtree", side_effect=PermissionError("locked")):
            self.store.collect(100, asset_ids=(unrelated,))
        self.assertEqual(self.store.collect(100, asset_ids=(candidate,))["released_bytes"], 3)
        self.assertEqual(self.store.asset_status(unrelated)["state"], "delete_pending")
        self.assertEqual(self.store.collect()["released_bytes"], 3)

    def test_failed_candidates_are_attempted_once_per_pass(self) -> None:
        first = self.asset("first")
        second = self.asset("second")
        with patch("msplatform.storage.store.shutil.rmtree", side_effect=PermissionError("locked")) as remove:
            result = self.store.collect(100)
            self.assertEqual(remove.call_count, 2)
            self.assertEqual(result["released_bytes"], 0)
            self.assertEqual({f["asset_id"] for f in result["failures"]}, {first, second})
            again = self.store.collect(100)
            self.assertEqual(remove.call_count, 4)
            self.assertEqual(again["released_bytes"], 0)
            self.assertEqual(len(again["failures"]), 2)

    def test_cache_claim_covers_validation_and_consumer_lifetime(self) -> None:
        work = self.store.new_work()
        (work / "data").write_bytes(b"abc")
        with self.store.put_asset_claimed("field", "held", work) as (identity, path):
            self.assertEqual((path / "data").read_bytes(), b"abc")
            self.assertEqual(self.store.collect(100)["released_bytes"], 0)
        with self.store.claim_key("held") as hit:
            self.assertEqual(hit[0], identity)
            self.assertEqual(self.store.collect(100)["released_bytes"], 0)
        self.assertEqual(self.store.collect(100)["released_bytes"], 3)
        with self.store.claim_key("held") as miss:
            self.assertIsNone(miss)

    def test_concurrent_same_key_publications_do_not_overwrite(self) -> None:
        barrier = Barrier(2)

        def publish(content: bytes):
            work = self.store.new_work()
            (work / "data").write_bytes(content)
            barrier.wait(10)
            with self.store.put_asset_claimed("field", "shared_key", work) as result:
                identity, path = result
                return identity, (path / "data").read_bytes(), path

        with ThreadPoolExecutor(max_workers=2) as pool:
            results = list(pool.map(publish, (b"first", b"second")))
        self.assertNotEqual(results[0][0], results[1][0])
        self.assertEqual({r[1] for r in results}, {b"first", b"second"})
        self.assertTrue(all(path.exists() for _, _, path in results))
        with self.assertRaisesRegex(ValueError, "Ambiguous READY"), self.store.claim_key("shared_key", strict=True):
            self.fail("strict field lookup selected a conflicting generation")

    def test_strict_field_generation_excludes_competitors_and_rejects_tamper(self):
        with self.store.production_lock("field"):
            with self.assertRaises(TimeoutError), self.store.production_lock("field"):
                self.fail("concurrent producer entered")
            work = self.store.new_work()
            (work / "data").write_bytes(b"abc")
            with self.store.put_asset_claimed("field", "field", work) as (_, path):
                pass
        with self.store.production_lock("field"), self.store.claim_key("field", strict=True) as hit:
            self.assertEqual(hit[1], path)
        (path / "data").write_bytes(b"xyz")
        with self.assertRaises(ValueError), self.store.claim_key("field", strict=True):
            self.fail("broken field was treated as a miss")

    def test_lookup_losing_to_collection_returns_miss(self) -> None:
        self.asset("race")
        claim = self.store.claim

        def collect_before_claim(identity):
            self.store.collect(100)
            return claim(identity)

        with patch.object(self.store, "claim", side_effect=collect_before_claim):
            with self.store.claim_key("race") as result:
                self.assertIsNone(result)

    def test_inplace_native_asset_stays_stable_and_claimed_until_scope_exit(self) -> None:
        with self.store.inplace_asset("native_stage", "native-key") as (asset, path, _claim, seal):
            payload = path / "solver-output.bin"
            payload.write_bytes(b"small native stand-in")
            self.assertIsNone(self.store.find_asset("native-key"))
            self.assertEqual(self.store.collect(100)["released_bytes"], 0)
            seal()
            self.assertEqual(self.store.find_asset("native-key"), (asset, path))
            self.assertEqual(payload.read_bytes(), b"small native stand-in")
            self.assertEqual(self.store.collect(100)["released_bytes"], 0)
        self.assertEqual(self.store.collect(100)["released_bytes"], len(b"small native stand-in"))
        self.assertIsNone(self.store.find_asset("native-key"))

    def test_adopt_inplace_asset_requires_released_exact_control(self) -> None:
        with self.store.inplace_asset('simion_pa_family', 'pa-key') as (identity, path, token, _seal):
            (path / 'partial').write_bytes(b'original')
            with self.assertRaises((TimeoutError, ValueError)):
                with self.store.adopt_inplace_asset(identity, expected_key='pa-key'):
                    pass
        with self.assertRaises(ValueError):
            with self.store.adopt_inplace_asset(identity, expected_key='wrong'):
                pass
        with self.store.adopt_inplace_asset(identity, expected_key='pa-key') as (claimed, selected, _seal):
            self.assertEqual((claimed, selected), (token, path))
            self.assertEqual((selected / 'partial').read_bytes(), b'original')
            with self.store._db() as db:
                self.assertEqual(db.execute('SELECT asset_id FROM claims WHERE id=?', (token,)).fetchone(),
                                 (identity,))
            self.assertEqual(self.store.collect(100)['released_bytes'], 0)
        with self.store._db() as db:
            self.assertIsNone(db.execute('SELECT 1 FROM claims WHERE id=?', (token,)).fetchone())
        self.assertEqual(self.store.asset_status(identity)['state'], 'publishing')

    def test_adopt_killed_inplace_writer_only_after_control_recovery(self) -> None:
        ctx = get_context('spawn')
        ready = ctx.Event()
        receive, send = ctx.Pipe(duplex=False)
        process = ctx.Process(target=_inplace_writer, args=(str(self.store.root), ready, send))
        process.start()
        try:
            self.assertTrue(ready.wait(20))
            identity, raw_path = receive.recv()
            with self.assertRaises(TimeoutError):
                with self.store.adopt_inplace_asset(identity, expected_key='interrupted-native'):
                    pass
            process.terminate()
            process.join(20)
            self.assertFalse(process.is_alive())
            with self.assertRaisesRegex(ValueError, 'unresolved native controls'):
                with self.store.adopt_inplace_asset(identity, expected_key='interrupted-native'):
                    pass
            self.store.recover_controls()
            with self.store.adopt_inplace_asset(identity, expected_key='interrupted-native') as (_, path, _seal):
                self.assertEqual(path, Path(raw_path))
                self.assertEqual((path / 'partial').read_bytes(), b'evidence')
        finally:
            if process.is_alive():
                process.terminate()
                process.join(20)

    def test_adopted_inplace_seals_without_releasing_its_claim(self) -> None:
        with self.store.inplace_asset('simion_pa_family', 'adopt-and-seal') as (identity, path, _, _):
            (path / 'generation').write_bytes(b'private generation')
        with self.store.adopt_inplace_asset(identity, expected_key='adopt-and-seal') as (_, selected, seal):
            seal()
            self.assertEqual(self.store.asset_status(identity)['state'], 'ready')
            self.assertEqual(self.store.collect(100)['released_bytes'], 0)
            self.assertEqual((selected / 'generation').read_bytes(), b'private generation')
        self.assertEqual(self.store.collect(100)['released_bytes'], len(b'private generation'))

    def test_inplace_native_failure_retains_evidence_without_cache_success(self) -> None:
        with self.store.inplace_asset("native_stage", "failed-native") as (identity, path, _claim, seal):
            (path / "failure.json").write_text('{"reason":"start failed"}', encoding="utf-8")
            seal(failure_reason="start failed")
        self.assertIsNone(self.store.find_asset("failed-native"))
        self.assertEqual(self.store.collect(100)["released_bytes"], 0)
        self.assertTrue((path / "failure.json").is_file())
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT state,failure FROM assets WHERE id=?", (identity,)).fetchone(),
                             ("failed", "start failed"))

    def test_killed_inplace_writer_requires_lock_before_failure_closure(self) -> None:
        from msplatform.execution.owner import recover_managed_native_store_stage
        ctx = get_context("spawn")
        ready = ctx.Event()
        receive, send = ctx.Pipe(duplex=False)
        process = ctx.Process(target=_inplace_writer, args=(str(self.store.root), ready, send))
        process.start()
        try:
            self.assertTrue(ready.wait(20))
            identity, raw_path = receive.recv()
            with self.assertRaises(TimeoutError):
                recover_managed_native_store_stage(self.store, identity, context=None)
            self.assertEqual(self.store.collect(100)["released_bytes"], 0)
            process.terminate()
            process.join(20)
            self.assertFalse(process.is_alive())
            with self.assertRaisesRegex(ValueError, "run identity is unavailable"):
                recover_managed_native_store_stage(self.store, identity, context=None)
            self.assertEqual((Path(raw_path) / "partial").read_bytes(), b"evidence")
            self.assertIsNone(self.store.find_asset("interrupted-native"))
        finally:
            if process.is_alive():
                process.terminate()
                process.join(20)

    def test_interrupted_inplace_native_asset_preserves_unsealed_evidence(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "worker interrupted"):
            with self.store.inplace_asset("native_stage", "incomplete") as (identity, path, _claim, _seal):
                (path / "partial").write_bytes(b"evidence")
                raise RuntimeError("worker interrupted")
        self.assertEqual(self.store.recover_publications(), [])
        self.assertEqual(self.store.recover_publications(), [])
        self.assertIsNone(self.store.find_asset("incomplete"))
        self.assertEqual(self.store.collect(100)["released_bytes"], 0)
        self.assertEqual((path / "partial").read_bytes(), b"evidence")
        with self.store._db() as db:
            self.assertEqual(db.execute("SELECT state FROM assets WHERE id=?", (identity,)).fetchone()[0], "publishing")

    def test_registered_path_survives_interrupted_publication_in_next_month(self) -> None:
        from datetime import datetime, timezone
        class January(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 1, 31, 23, 59, tzinfo=timezone.utc)
        class February(datetime):
            @classmethod
            def now(cls, tz=None):
                return datetime(2026, 2, 1, 0, 1, tzinfo=timezone.utc)
        with patch("msplatform.storage.store.datetime", January):
            run, work = self.store.begin_run()
        registered = self.store.run_status(run)["run_path"]
        self.assertRegex(registered, r"^runs/platform/calculation/run-[0-9]+$")
        (work / "payload").write_bytes(b"original")
        with self.store.run_writer(run):
            self.store.mark_running(run)
            with patch("msplatform.storage.store.datetime", February), patch(
                    "msplatform.storage.store.os.replace", side_effect=OSError("interrupted")):
                with self.assertRaisesRegex(OSError, "interrupted"):
                    self.store.publish_run(work, run_id=run)
        with patch("msplatform.storage.store.datetime", February):
            self.assertEqual(self.store.recover_publications(), [run])
            self.assertEqual(self.store.recover_publications(), [])
        self.assertEqual(self.store.inspect_run(run), self.store.root / registered)
        self.assertEqual(self.store.run_status(run)["run_path"], registered)

    def test_registered_legacy_paths_remain_readable_and_collectable(self) -> None:
        asset = self.asset("legacy-field")
        _, current_asset = self.store.find_asset("legacy-field")
        legacy_asset = self.store.root / "assets" / "field" / "legacy" / asset
        legacy_asset.parent.mkdir()
        current_asset.rename(legacy_asset)
        run_work = self.store.new_work()
        (run_work / "result").write_bytes(b"result")
        run, original = self.store.publish_run(run_work)
        legacy_run = self.store.root / "runs" / "legacy" / run
        legacy_run.parent.mkdir()
        original.rename(legacy_run)
        with self.store._transaction() as db:
            db.execute("UPDATE runs SET path=? WHERE id=?", (legacy_run.relative_to(self.store.root).as_posix(), run))
            db.execute("UPDATE assets SET path=? WHERE id=?", (legacy_asset.relative_to(self.store.root).as_posix(), asset))
        self.assertEqual(self.store.inspect_run(run), legacy_run)
        with self.store.claim_key("legacy-field") as found:
            self.assertEqual(found, (asset, legacy_asset))
            self.assertEqual(self.store.collect(100)["released_bytes"], 0)
        self.assertEqual(self.store.collect(100)["released_bytes"], 3)
        self.assertEqual(self.store.inspect_run(run), legacy_run)

    def test_new_asset_uses_kind_scope_and_an_independent_number(self) -> None:
        identity = self.asset("layout-key")
        _, path = self.store.find_asset("layout-key")
        relative = path.relative_to(self.store.root)
        self.assertRegex(relative.as_posix(), r"^assets/field/shared/asset-[0-9]+$")
        self.assertEqual(self.store.asset_id_at_path(relative), identity)

    def test_directory_numbers_survive_failed_run_and_collection_across_reopen(self) -> None:
        failed, scratch = self.store.begin_run()
        failed_path = self.store.run_status(failed)["run_path"]
        with self.store.run_writer(failed):
            self.store.mark_running(failed)
            self.store.finish_run(failed, "failed", reason="test failure")
        self.store.discard_work(scratch)
        self.asset("before-reopen")
        _, asset_path = self.store.find_asset("before-reopen")
        self.assertEqual(self.store.collect(100)["released_bytes"], 3)
        self.assertFalse(asset_path.exists())

        reopened = ArtifactStore(self.store.root)
        self.assertEqual(reopened.run_status(failed)["run_path"], failed_path)
        next_run, next_work = reopened.begin_run()
        try:
            next_path = reopened.run_status(next_run)["run_path"]
            numbers = [int(Path(path).name.rsplit("-", 1)[1])
                       for path in (failed_path, scratch, asset_path, next_path, next_work)]
            self.assertEqual(numbers, sorted(set(numbers)))
            self.assertIsNone(reopened.find_asset("before-reopen"))
        finally:
            reopened.discard_work(next_work)

    def test_manifest_and_private_work_disposal(self) -> None:
        import json
        work = self.store.new_work()
        (work / "payload").write_bytes(b"data")
        run, path = self.store.publish_run(work)
        manifest = json.loads((path / "run_manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["run_id"], run)
        self.assertEqual(manifest["files"]["payload"]["bytes"], 4)
        self.assertEqual(self.store.inspect_run(run), path)
        other = ArtifactStore(self.store.root)
        disposable = self.store.new_work()
        (disposable / "temporary").write_bytes(b"123")
        with self.assertRaises(ValueError):
            other.discard_work(disposable)
        self.assertEqual(self.store.discard_work(disposable), 3)
        self.assertFalse(disposable.exists())

    def test_execution_state_and_fixed_run_identity(self) -> None:
        run, work = self.store.begin_run()
        self.assertEqual(self.store.run_status(run)["execution_status"], "queued")
        self.store.set_queued_reason(run, "capacity")
        self.assertEqual(self.store.run_status(run)["reason"], "capacity")
        with self.store.run_writer(run):
            self.store.mark_running(run)
            self.assertEqual(self.store.run_status(run)["execution_status"], "running")
            (work / "result").write_bytes(b"result")
            published, _ = self.store.publish_run(work, run_id=run, execution_status="cancelled")
        self.assertEqual(published, run)
        self.assertEqual(self.store.run_status(run)["execution_status"], "cancelled")
        self.assertEqual(self.store.run_status(run)["publication_status"], "ready")

    def test_terminated_running_writer_recovers_once_without_touching_live_or_ready(self) -> None:
        identity = self.asset("running-control")
        published_work = self.store.new_work()
        (published_work / "result").write_bytes(b"complete")
        completed, completed_path = self.store.publish_run(published_work)
        context = get_context("spawn")
        workers = []
        for _ in range(2):
            ready, release = context.Event(), context.Event()
            receive, send = context.Pipe(duplex=False)
            process = context.Process(target=_running_worker, args=(str(self.store.root), identity, ready, release, send))
            process.start()
            workers.append((process, ready, release, receive))
        try:
            for process, ready, _, _ in workers:
                self.assertTrue(ready.wait(20), f"writer {process.pid} did not start")
            dead_run, work_name = workers[0][3].recv()
            live_run, _ = workers[1][3].recv()
            work = Path(work_name)
            before = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in work.iterdir()}
            self.assertEqual(self.store.recover_interrupted_runs(), [])
            workers[0][0].terminate()
            workers[0][0].join(20)
            self.assertFalse(workers[0][0].is_alive())
            self.assertEqual(self.store.recover_interrupted_runs(), [dead_run])
            self.assertEqual(self.store.recover_interrupted_runs(), [])
            status = self.store.run_status(dead_run)
            self.assertEqual(status["execution_status"], "failed")
            self.assertEqual(status["publication_status"], "unpublished")
            self.assertIn("interrupted", status["reason"])
            after = {path.name: hashlib.sha256(path.read_bytes()).hexdigest() for path in work.iterdir()}
            self.assertEqual(after, before)
            self.assertEqual((work / "resolved.json").read_text(encoding="utf-8"), '{"input": 1}')
            self.assertEqual((work / "evidence.txt").read_text(encoding="utf-8"), "partial")
            self.assertFalse((work / "terminal_states.parquet").exists())
            self.assertEqual(self.store.run_status(live_run)["execution_status"], "running")
            self.assertEqual(self.store.run_status(completed)["execution_status"], "succeeded")
            self.assertEqual(self.store.inspect_run(completed), completed_path)
            with self.store._db() as db:
                self.assertEqual(db.execute("SELECT COUNT(*) FROM claims").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM reservations").fetchone()[0], 1)
                self.assertEqual(db.execute("SELECT COUNT(*) FROM assets WHERE state='ready'").fetchone()[0], 1)
            with self.store.reserve(8):
                pass
        finally:
            for process, _, release, _ in workers:
                if process.is_alive():
                    release.set()
                    process.join(20)
                    if process.is_alive():
                        process.terminate()
                        process.join(20)

    def test_publication_interruption_recovers_after_failure_recorded(self) -> None:
        run, work = self.store.begin_run()
        (work / "result").write_bytes(b"complete")
        with self.store.run_writer(run):
            self.store.mark_running(run)
            with patch("msplatform.storage.store.os.replace", side_effect=OSError("publication interrupted")):
                with self.assertRaises(OSError):
                    self.store.publish_run(work, run_id=run)
        self.assertEqual(self.store.run_status(run)["publication_status"], "publishing")
        self.assertEqual(self.store.recover_interrupted_runs(), [])
        self.assertEqual(self.store.run_status(run)["execution_status"], "running")
        self.store.finish_run(run, "failed", reason="publication interrupted")
        self.assertEqual(self.store.recover_publications(), [run])
        self.assertEqual(self.store.run_status(run)["execution_status"], "failed")
        self.assertEqual(self.store.run_status(run)["reason"], "publication interrupted")
        self.assertEqual(self.store.inspect_run(run).joinpath("result").read_bytes(), b"complete")
        self.assertEqual(self.store.recover_publications(), [])

    def test_dead_controls_recover_while_live_claim_survives(self) -> None:
        identity = self.asset("controls")
        context = get_context("spawn")
        ready, release, crashed = context.Event(), context.Event(), context.Event()
        live = context.Process(target=_claim_worker, args=(str(self.store.root), identity, ready, release))
        dead = context.Process(target=_crash_worker, args=(str(self.store.root), identity, crashed))
        live.start()
        dead.start()
        try:
            self.assertTrue(ready.wait(20))
            self.assertTrue(crashed.wait(20))
            dead.join(20)
            self.assertEqual(dead.exitcode, 0)
            self.assertEqual(len(self.store.recover_controls()), 2)
            self.assertEqual(self.store.collect(100)["released_bytes"], 0)
        finally:
            release.set()
            live.join(20)
            dead.join(20)
        self.assertEqual(live.exitcode, 0)
        self.assertEqual(self.store.collect(100)["released_bytes"], 3)

    def test_run_usage_triggers_soft_gc_without_deleting_run(self) -> None:
        work = self.store.new_work()
        (work / "result").write_bytes(b"x" * 100)
        run, _ = self.store.publish_run(work)
        self.asset("cold")
        self.store.high, self.store.low = 50, 10
        with self.store.reserve(0):
            self.assertIsNone(self.store.find_asset("cold"))
        self.assertTrue(self.store.inspect_run(run).exists())

    def test_hard_link_rejected_without_changing_source(self) -> None:
        work = self.store.new_work()
        source = Path(self.temp.name) / "source"
        source.write_bytes(b"original")
        try:
            os.link(source, work / "link")
        except OSError as exc:
            self.skipTest(f"hard links unavailable: {exc}")
        with self.assertRaises(ValueError):
            self.store.put_asset("field", "hardlink", work)
        self.assertEqual(source.read_bytes(), b"original")

    @unittest.skipUnless(os.name == "nt", "Windows junction test")
    def test_junction_rejected_without_traversing_target(self) -> None:
        work = self.store.new_work()
        target = Path(self.temp.name) / "target"
        target.mkdir()
        (target / "evidence").write_bytes(b"keep")
        result = subprocess.run(["cmd", "/c", "mklink", "/J", str(work / "junction"), str(target)],
                                capture_output=True, cwd=self.temp.name, timeout=10)
        if result.returncode:
            self.skipTest("Windows junction creation unavailable")
        with self.assertRaises(ValueError):
            self.store.put_asset("field", "junction", work)
        with self.assertRaises(ValueError):
            self.store.discard_work(work)
        self.assertEqual((target / "evidence").read_bytes(), b"keep")
        os.rmdir(work / "junction")


if __name__ == "__main__":
    unittest.main()
