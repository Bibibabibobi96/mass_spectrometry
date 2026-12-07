"""Atomic persistent run identities on the existing Store catalog."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing, contextmanager
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Barrier, Event, current_thread
import unittest
from unittest.mock import patch

from msplatform.storage.store import ArtifactStore


class StoreCatalogOpeningTests(unittest.TestCase):
    def test_exact_ready_identity_survives_reopen_and_missing_catalog_is_not_recreated(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "store"
            store = ArtifactStore(root)
            catalog = root / "catalog.sqlite"
            run_id = "20261207_030000__test__python__original"
            with store.inplace_asset("native_stage", "original", run_id=run_id) as (_, payload, _, seal):
                evidence = payload / "evidence"
                evidence.write_bytes(b"the original payload")
                seal()
            reopened = ArtifactStore(root)
            self.assertEqual(reopened.native_run_status(run_id)["state"], "ready")
            with self.assertRaises(FileExistsError):
                with reopened.inplace_asset("native_stage", "different", run_id=run_id):
                    self.fail("the existing run ID was admitted")
            catalog.unlink()
            with self.assertRaisesRegex(ValueError, "catalog is missing"):
                ArtifactStore(root)
            with self.assertRaisesRegex(ValueError, "catalog is missing"):
                store.native_run_status(run_id)
            self.assertFalse(catalog.exists())
            self.assertEqual(evidence.read_bytes(), b"the original payload")

    def test_empty_incomplete_and_corrupt_catalog_remain_unchanged(self):
        for damage in ("empty", "wrong-column", "missing-table", "not-sqlite", "truncated"):
            with self.subTest(damage=damage), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / "store"
                ArtifactStore(root)
                catalog = root / "catalog.sqlite"
                if damage == "empty":
                    catalog.write_bytes(b"")
                elif damage in ("wrong-column", "missing-table"):
                    with closing(sqlite3.connect(catalog)) as db:
                        db.execute("DROP TABLE runs")
                        if damage == "wrong-column":
                            db.execute("CREATE TABLE runs(id TEXT PRIMARY KEY)")
                elif damage == "not-sqlite":
                    catalog.write_bytes(b"not a database")
                else:
                    catalog.write_bytes(catalog.read_bytes()[:4096])
                evidence = catalog.read_bytes()
                with self.assertRaisesRegex(ValueError, "owned artifact Store catalog"):
                    ArtifactStore(root)
                self.assertEqual(catalog.read_bytes(), evidence)

    def test_valid_but_empty_catalog_cannot_orphan_an_existing_payload(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            store = ArtifactStore(root / "store")
            empty = ArtifactStore(root / "empty")
            self.assertEqual(ArtifactStore(empty.root).root, empty.root)
            with store.inplace_asset("native_stage", "original", run_id="synthetic") as (_, payload, _, seal):
                evidence = payload / "evidence"
                evidence.write_bytes(b"immutable evidence")
                seal()
            blank_index = (empty.root / "catalog.sqlite").read_bytes()
            index = store.root / "catalog.sqlite"
            index.write_bytes(blank_index)
            with self.assertRaisesRegex(ValueError, "no entries for existing payloads"):
                ArtifactStore(store.root)
            self.assertEqual(index.read_bytes(), blank_index)
            self.assertEqual(evidence.read_bytes(), b"immutable evidence")

    def test_partial_native_run_identity_upgrade_is_not_recreated(self):
        for missing in ("table", "trigger"):
            with self.subTest(missing=missing), tempfile.TemporaryDirectory() as directory:
                root = Path(directory) / "store"
                store = ArtifactStore(root)
                with store.inplace_asset("native_stage", "original", run_id="synthetic") as (_, payload, _, seal):
                    (payload / "evidence").write_bytes(b"immutable evidence")
                    seal()
                catalog = root / "catalog.sqlite"
                statement = ("DROP TABLE native_run_ids" if missing == "table"
                             else "DROP TRIGGER native_run_id_required")
                with closing(sqlite3.connect(catalog)) as db:
                    db.execute(statement)
                evidence = catalog.read_bytes()
                with self.assertRaisesRegex(ValueError, "native run identity schema is incomplete"):
                    ArtifactStore(root)
                self.assertEqual(catalog.read_bytes(), evidence)

    def test_interrupted_schema_transaction_is_not_completed_by_reopen(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "store"
            def interrupted(db):
                db.executescript("BEGIN IMMEDIATE;CREATE TABLE interrupted(id TEXT);")
                raise RuntimeError("interrupted creation")
            with patch.object(ArtifactStore, "_create_schema", staticmethod(interrupted)):
                with self.assertRaisesRegex(RuntimeError, "interrupted creation"):
                    ArtifactStore(root)
            catalog = root / "catalog.sqlite"
            evidence = catalog.read_bytes()
            with self.assertRaisesRegex(ValueError, "owned artifact Store catalog"):
                ArtifactStore(root)
            self.assertEqual(catalog.read_bytes(), evidence)

    def test_one_concurrent_creator_and_no_second_initialization(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory) / "store"
            entered, release = Event(), Event()
            real = ArtifactStore._create_schema
            creator_count = []
            def paused(db):
                if not entered.is_set():
                    creator_count.append(1)
                    entered.set()
                    if not release.wait(5):
                        raise RuntimeError("fixture did not release creator")
                return real(db)
            with patch.object(ArtifactStore, "_create_schema", staticmethod(paused)):
                with ThreadPoolExecutor(max_workers=1) as pool:
                    initial = pool.submit(ArtifactStore, root)
                    try:
                        self.assertTrue(entered.wait(5))
                        with self.assertRaisesRegex(ValueError, "owned artifact Store catalog"):
                            ArtifactStore(root)
                    finally:
                        release.set()
                    self.assertEqual(initial.result(timeout=5).root, root)
            self.assertEqual(ArtifactStore(root).root, root)
            self.assertEqual(creator_count, [1])


class StoreRunIdentityTests(unittest.TestCase):
    def test_explicit_ordinary_run_has_one_writer_and_no_orphaned_workspace(self):
        with tempfile.TemporaryDirectory(prefix="ordinary-run-id-") as directory:
            store = ArtifactStore(Path(directory) / "store")
            run_id = "1234567890abcdef1234567890abcdef"
            barrier = Barrier(2)

            def register():
                candidate = ArtifactStore(store.root)
                barrier.wait(timeout=5)
                try:
                    return candidate, candidate.begin_run(run_id=run_id)
                except FileExistsError:
                    return None

            with ThreadPoolExecutor(max_workers=2) as pool:
                winners = [result for result in pool.map(lambda _: register(), range(2)) if result is not None]
            self.assertEqual(len(winners), 1)
            winner, (identity, work) = winners[0]
            self.assertEqual(identity, run_id)
            self.assertEqual(list((store.root / "work").iterdir()), [work])
            with winner.run_writer(run_id):
                winner.mark_running(run_id)
                (work / "evidence").write_bytes(b"first and only execution")
                winner.publish_run(work, run_id=run_id)
            with self.assertRaises(FileExistsError):
                store.begin_run(run_id=run_id)
            with self.assertRaisesRegex(ValueError, "hexadecimal"):
                store.begin_run(run_id="invalid")
            self.assertEqual(list((store.root / "work").iterdir()), [])
            self.assertEqual((store.inspect_run(run_id) / "evidence").read_bytes(), b"first and only execution")

    def test_upgrade_waits_for_gc_before_opening_write_transaction(self):
        from msplatform.storage import store as store_module
        with tempfile.TemporaryDirectory(prefix='store-lock-order-') as directory:
            store = ArtifactStore(Path(directory) / 'store')
            real_lock = store_module.process_file_lock
            attempted = Event()
            main_thread = current_thread()
            @contextmanager
            def observed(path, **kwargs):
                if Path(path).name == '.gc.lock' and current_thread() is not main_thread:
                    attempted.set()
                with real_lock(path, **kwargs):
                    yield
            def upgrade():
                with store.inplace_asset('native_stage', 'ordered', run_id='20261127_180030__test__python__ordered') as (_, path, _claim, seal):
                    (path / 'evidence').write_bytes(b'ordered')
                    seal()
            with ThreadPoolExecutor(max_workers=1) as pool:
                with store._gc_guard(), patch.object(store_module, 'process_file_lock', observed):
                    future = pool.submit(upgrade)
                    self.assertTrue(attempted.wait(5))
                    with closing(sqlite3.connect(store.root / 'catalog.sqlite', timeout=1)) as db:
                        db.execute('BEGIN IMMEDIATE')
                        db.rollback()
                future.result(timeout=5)

    def test_upgrade_backfills_and_rejects_legacy_writer(self):
        with tempfile.TemporaryDirectory(prefix='store-run-upgrade-') as directory:
            store = ArtifactStore(Path(directory) / 'store')
            old_id = '20261127_180010__test__python__old'
            with store.inplace_asset('native_stage', 'legacy') as (asset, path, _claim, seal):
                run = path / 'runs' / old_id
                run.mkdir(parents=True)
                (run / 'evidence').write_bytes(b'old')
                seal()
            original = (run / 'evidence').read_bytes()
            with store.inplace_asset('native_stage', 'new', run_id='20261127_180011__test__python__new') as (_, path, _claim, seal):
                (path / 'evidence').write_bytes(b'new')
                seal()
            self.assertEqual((run / 'evidence').read_bytes(), original)
            with self.assertRaises(FileExistsError):
                with store.inplace_asset('native_stage', 'retry', run_id=old_id):
                    self.fail('legacy identity was not backfilled')
            with store._db() as db:
                self.assertEqual(db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?', (old_id,)).fetchone()[0], asset)
            old_writer = r'''import sqlite3, sys
c=sqlite3.connect(sys.argv[1])
try:
    c.execute("INSERT INTO assets VALUES(?,?,?,?,?,?,?,?,?,NULL,?)", ('old-writer','old','assets/native_stage/aa/old-writer','publishing','cache','{}',0,0,'time','inplace:old'))
    c.commit()
except sqlite3.IntegrityError as e:
    print(str(e))
else:
    raise SystemExit('old writer bypassed native run protocol')
'''
            result = subprocess.run([sys.executable, '-c', old_writer, str(store.root / 'catalog.sqlite')],
                                    cwd=store.root, capture_output=True, text=True, timeout=15)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('native stage requires registered run identity', result.stdout)

    def test_upgrade_refuses_live_writer_and_ambiguous_legacy_ids(self):
        with tempfile.TemporaryDirectory(prefix='store-run-upgrade-') as directory:
            store = ArtifactStore(Path(directory) / 'store')
            old_id = '20261127_180020__test__python__old'
            with store.inplace_asset('native_stage', 'live') as (_, path, _claim, seal):
                run = path / 'runs' / old_id
                run.mkdir(parents=True)
                (run / 'evidence').write_bytes(b'live')
                with self.assertRaises(TimeoutError):
                    with store.inplace_asset('native_stage', 'new', run_id='20261127_180021__test__python__new'):
                        self.fail('upgrade accepted an active writer')
                seal()
            with store.inplace_asset('native_stage', 'duplicate') as (second, path, _claim, seal):
                run = path / 'runs' / old_id
                run.mkdir(parents=True)
                (run / 'evidence').write_bytes(b'duplicate')
                seal()
            with self.assertRaisesRegex(ValueError, 'native run identity conflict') as caught:
                with store.inplace_asset('native_stage', 'new', run_id='20261127_180021__test__python__new'):
                    self.fail('ambiguous legacy identity was accepted')
            self.assertIn(second, str(caught.exception))
            with store._db() as db:
                self.assertIsNone(db.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='native_run_id_required'").fetchone())

    def test_concurrent_identity_and_retry_after_gc_or_failure(self):
        with tempfile.TemporaryDirectory(prefix='store-run-id-') as directory:
            store = ArtifactStore(Path(directory) / 'store')
            run_id = '20261127_180000__test__python__unique'
            self.assertIsNone(store.native_run_status(run_id))
            with self.assertRaisesRegex(ValueError, 'only valid for a native stage'):
                with store.inplace_asset('field', 'not-a-native-stage', run_id=run_id):
                    self.fail('non-native asset consumed a native run ID')
            barrier = Barrier(2)
            def publish(index):
                barrier.wait()
                try:
                    with store.inplace_asset('native_stage', 'same-science-key', run_id=run_id) as (asset, path, _claim, seal):
                        (path / 'evidence').write_text(str(index), encoding='utf-8')
                        seal()
                        return asset
                except FileExistsError:
                    return None
            with ThreadPoolExecutor(max_workers=2) as pool:
                results = list(pool.map(publish, (1, 2)))
            winners = [value for value in results if value is not None]
            self.assertEqual(len(winners), 1)
            self.assertEqual(store.asset_status(winners[0])['state'], 'ready')
            self.assertEqual(store.native_run_status(run_id), store.asset_status(winners[0]))
            self.assertEqual(len(list((store.root / 'assets/native_stage').glob('*/*'))), 1)
            store.collect(1_000_000)
            self.assertEqual(store.native_run_status(run_id)['state'], 'deleted')
            with self.assertRaises(FileExistsError):
                with store.inplace_asset('native_stage', 'different-key', run_id=run_id):
                    self.fail('a collected run ID was reused')
            failed_id = '20261127_180001__test__python__failed'
            with store.inplace_asset('native_stage', 'failed', run_id=failed_id) as (asset, path, _claim, seal):
                (path / 'evidence').write_bytes(b'failure')
                seal(failure_reason='explicit failure')
            self.assertEqual(store.asset_status(asset)['state'], 'failed')
            self.assertEqual(store.native_run_status(failed_id), store.asset_status(asset))
            with self.assertRaises(FileExistsError):
                with store.inplace_asset('native_stage', 'another-key', run_id=failed_id):
                    self.fail('a failed run ID was reused')
            with store.inplace_asset('native_stage', 'same-science-key', run_id='20261127_180002__test__python__other') as (_, path, _claim, seal):
                (path / 'evidence').write_bytes(b'other')
                seal()


if __name__ == '__main__':
    unittest.main()
