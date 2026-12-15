"""Single-owner local immutable assets and published run records.

Only a newly created, dedicated root is admitted. SQLite serializes protection
and deletion decisions; payload I/O happens outside its short transactions.
"""
from __future__ import annotations

from contextlib import ExitStack, contextmanager, nullcontext, suppress
from datetime import datetime, timezone
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import sqlite3
import stat
from typing import Iterator
from uuid import uuid4
from msplatform.contracts.native_process_receipt import validate_job_receipt, validate_job_requirement
from msplatform.storage.native_control_evidence import (
    reconcile_native_receipt, validate_host_binding, validate_host_worker,
    validate_native_completion, validate_native_group_completion,
)
from msplatform.execution.file_lock import process_file_lock


# Alias c is the control linked to the asset's original in-place writer.
# Marked bindings use exactly that writer claim; legacy bindings retain
# their previous strict all-linked-claims interpretation.
NATIVE_STAGE_WRITER_PREDICATE = """(c.kind='stage_writer' OR
    (c.kind='claim' AND NOT EXISTS (SELECT 1 FROM native_binding_controls owner
        WHERE owner.binding_id=c.binding_id AND owner.kind='stage_writer')))"""


def _check_entry(path: Path) -> os.stat_result:
    info = path.lstat()
    if stat.S_ISLNK(info.st_mode) or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
        raise ValueError("links and reparse points are not permitted")
    return info


def _entries(root: Path) -> Iterator[tuple[Path, os.stat_result]]:
    _check_entry(root)
    with os.scandir(root) as entries:
        paths = sorted(Path(entry.path) for entry in entries)
    for path in paths:
        info = _check_entry(path)
        yield path, info
        if stat.S_ISDIR(info.st_mode):
            yield from _entries(path)


def _records(root: Path) -> dict[str, dict[str, object]]:
    records = {}
    for path, info in _entries(root):
        if stat.S_ISREG(info.st_mode):
            if info.st_nlink != 1:
                raise ValueError("hard-linked payload files are not permitted")
            digest = hashlib.sha256()
            with path.open("rb") as stream:
                for block in iter(lambda: stream.read(1024 * 1024), b""):
                    digest.update(block)
            records[path.relative_to(root).as_posix()] = {
                "bytes": path.stat().st_size, "sha256": digest.hexdigest()
            }
    if not records:
        raise ValueError("an empty payload cannot be published")
    return records


def _token(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z0-9_]+", value):
        raise ValueError("kind must contain lowercase ASCII letters, digits or underscores")
    return value


def _directory_label(value: str) -> str:
    """Use short canonical names in both Windows and POSIX paths."""
    if not isinstance(value, str):
        raise ValueError("a path label must be a short lowercase ASCII name")
    value = re.sub(r"[-_]+", "-", value)
    if (not re.fullmatch(r"[a-z0-9][a-z0-9-]{0,119}", value)
            or re.fullmatch(r"con|prn|aux|nul|com[0-9]|lpt[0-9]", value)):
        raise ValueError("a path label must be a short lowercase ASCII name")
    return value


class ArtifactStore:
    """Own one dedicated artifact root; no operation targets legacy owners."""

    def __init__(self, root: str | Path, *, high_water_bytes: int | None = None,
                 low_water_bytes: int | None = None, safety_bytes: int = 0, create: bool = True):
        root = Path(root).absolute()
        if any((p / ".git").exists() for p in (root, *root.parents)):
            raise ValueError("artifact root must be outside a Git worktree")
        if any((p / ".msplatform-store").exists() for p in root.parents):
            raise ValueError("a managed store cannot contain another store")
        if root.name.lower() in {"artifacts", "projects", "common", "platform"} or any(
            p.name.lower() in {"projects", "common", "platform"} and p.parent.name.lower() == "artifacts"
            for p in root.parents
        ):
            raise ValueError("legacy owner roots cannot be adopted")
        if root.is_symlink() or root.resolve() != root:
            raise ValueError("artifact root must not traverse links")
        if safety_bytes < 0 or ((high_water_bytes is None) != (low_water_bytes is None)):
            raise ValueError("invalid capacity policy")
        if high_water_bytes is not None and not 0 <= low_water_bytes <= high_water_bytes:
            raise ValueError("invalid watermarks")
        if type(create) is not bool:
            raise ValueError("artifact Store creation requires an explicit boolean")
        if create:
            root.mkdir(parents=True, exist_ok=True)
        marker = root / ".msplatform-store"
        catalog = root / "catalog.sqlite"
        owned = os.path.lexists(marker)
        if not owned:
            if not create:
                raise ValueError("artifact root requires an existing ArtifactStore")
            if any(root.iterdir()) and not os.path.lexists(marker):
                raise ValueError("artifact root must be empty or already owned by this store")
            try:
                # The marker is the exclusive creation claim, not evidence that
                # initialization finished. A stopped creator never enables adoption.
                with marker.open("xb"):
                    pass
            except FileExistsError:
                owned = True
        if not stat.S_ISREG(_check_entry(marker).st_mode):
            raise ValueError("artifact Store ownership marker must be an ordinary file")
        self.root = root
        self.high = high_water_bytes
        self.low = low_water_bytes
        self.safety = safety_bytes
        self._owned_work: set[Path] = set()
        self._active_run_writers: set[str] = set()
        self._active_control_ids: set[str] = set()
        if not owned:
            for part in ("work", "assets", "runs", "cache", "control"):
                (root / part).mkdir()
            # Reserve the exact catalog path. No code ever opens an existing
            # database with SQLite's implicit create-if-missing mode.
            with catalog.open("xb"):
                pass
            with self._db(initializing=True) as db:
                self._create_schema(db)
        else:
            self._validate_reopened_catalog()

    @staticmethod
    def _create_schema(db: sqlite3.Connection) -> None:
        db.executescript("""
            BEGIN IMMEDIATE;
            CREATE TABLE IF NOT EXISTS assets(id TEXT PRIMARY KEY, key TEXT NOT NULL,
              path TEXT NOT NULL, state TEXT NOT NULL, retention TEXT NOT NULL,
              records TEXT NOT NULL, size INTEGER NOT NULL, pinned INTEGER NOT NULL DEFAULT 0,
              created TEXT NOT NULL, failure TEXT, work TEXT NOT NULL);
            CREATE INDEX IF NOT EXISTS asset_key ON assets(key, state);
            CREATE TABLE IF NOT EXISTS claims(id TEXT PRIMARY KEY, asset_id TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS runs(id TEXT PRIMARY KEY, path TEXT NOT NULL,
              state TEXT NOT NULL, records TEXT NOT NULL, work TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS refs(run_id TEXT NOT NULL, asset_id TEXT NOT NULL,
              required INTEGER NOT NULL, PRIMARY KEY(run_id, asset_id));
            CREATE TABLE IF NOT EXISTS reservations(id TEXT PRIMARY KEY, remaining INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS controls(id TEXT PRIMARY KEY, kind TEXT NOT NULL, owner_pid INTEGER NOT NULL);
            CREATE TABLE IF NOT EXISTS run_execution(id TEXT PRIMARY KEY, path TEXT NOT NULL, work TEXT NOT NULL,
              status TEXT NOT NULL, reason TEXT);
            CREATE TABLE IF NOT EXISTS run_writers(run_id TEXT PRIMARY KEY, token TEXT NOT NULL UNIQUE);
            CREATE TABLE IF NOT EXISTS native_bindings(id TEXT PRIMARY KEY, run_id TEXT NOT NULL,
              host_token TEXT NOT NULL, host_state_path TEXT NOT NULL, host_owner TEXT NOT NULL,
              host_file_id TEXT NOT NULL,
              operation_id TEXT NOT NULL, worker_pid INTEGER,
              worker_started INTEGER, state TEXT NOT NULL, completion TEXT);
            CREATE TABLE IF NOT EXISTS native_job_requirements(binding_id TEXT PRIMARY KEY, document TEXT NOT NULL);
            CREATE TABLE IF NOT EXISTS native_binding_controls(binding_id TEXT NOT NULL,
              control_id TEXT NOT NULL, kind TEXT NOT NULL, PRIMARY KEY(binding_id,control_id));
            CREATE TABLE IF NOT EXISTS native_group_workers(binding_id TEXT NOT NULL, operation_id TEXT NOT NULL,
              worker_pid INTEGER, worker_started INTEGER, PRIMARY KEY(binding_id,operation_id));
            CREATE TABLE IF NOT EXISTS native_group_attempts(binding_id TEXT NOT NULL, operation_id TEXT NOT NULL,
              attempt INTEGER NOT NULL, worker_pid INTEGER NOT NULL, worker_started INTEGER NOT NULL,
              PRIMARY KEY(binding_id,operation_id,attempt));
            CREATE TABLE IF NOT EXISTS native_recovery_issues(binding_id TEXT NOT NULL,
              receipt_path TEXT NOT NULL, reason TEXT NOT NULL, PRIMARY KEY(binding_id,receipt_path));
            CREATE TABLE IF NOT EXISTS gc_lock(id INTEGER PRIMARY KEY CHECK(id=1));
            COMMIT;
            """)

    @staticmethod
    def _catalog_schema(db: sqlite3.Connection) -> set[tuple[str, str, str]]:
        return set(db.execute("SELECT type,name,sql FROM sqlite_schema "
                              "WHERE sql IS NOT NULL AND name NOT LIKE 'sqlite_%'"))

    @staticmethod
    @lru_cache(maxsize=1)
    def _required_catalog_schema() -> frozenset[tuple[str, str, str]]:
        db = sqlite3.connect(":memory:")
        try:
            ArtifactStore._create_schema(db)
            return frozenset(ArtifactStore._catalog_schema(db))
        finally:
            db.close()

    def _validate_reopened_catalog(self) -> None:
        try:
            with self._db() as db:
                schema = self._catalog_schema(db)
                if not self._required_catalog_schema() <= schema:
                    raise ValueError("owned artifact Store catalog is incomplete or incompatible")
                objects = {(kind, name) for kind, name, _ in schema}
                # These are installed together by the existing explicit native
                # identity upgrade, which must not repair a partial catalog.
                if (("table", "native_run_ids") in objects) != (("trigger", "native_run_id_required") in objects):
                    raise ValueError("owned artifact Store catalog native run identity schema is incomplete")
                if db.execute("PRAGMA quick_check(1)").fetchall() != [("ok",)]:
                    raise ValueError("owned artifact Store catalog is corrupt")
                empty = db.execute("SELECT EXISTS(SELECT 1 FROM assets) OR EXISTS(SELECT 1 FROM runs) "
                                   "OR EXISTS(SELECT 1 FROM run_execution)").fetchone()[0] == 0
        except sqlite3.DatabaseError as exc:
            raise ValueError("owned artifact Store catalog cannot be opened or verified") from exc
        for part in ("work", "assets", "runs", "cache", "control"):
            if not (self.root / part).exists() or not stat.S_ISDIR(_check_entry(self.root / part).st_mode):
                raise ValueError(f"owned artifact Store directory is missing or invalid: {part}")
        # An empty *valid* replacement database cannot erase the ownership
        # of already published payloads. Normal nonempty opens never scan them.
        if empty and (any((self.root / "assets").glob("*/*/*")) or any((self.root / "runs").iterdir())):
            raise ValueError("owned artifact Store catalog has no entries for existing payloads")

    def _connect(self, *, initializing: bool = False) -> sqlite3.Connection:
        catalog = self.root / "catalog.sqlite"
        try:
            info = _check_entry(catalog)
        except FileNotFoundError as exc:
            raise ValueError("owned artifact Store catalog is missing") from exc
        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or (not initializing and info.st_size == 0):
            raise ValueError("owned artifact Store catalog is empty or not an ordinary file")
        db = sqlite3.connect(catalog.as_uri() + '?mode=rw', uri=True, timeout=30, isolation_level=None)
        try:
            db.execute("PRAGMA foreign_keys=ON")
            return db
        except BaseException:
            db.close()
            raise

    @contextmanager
    def _db(self, *, initializing: bool = False) -> Iterator[sqlite3.Connection]:
        db = self._connect(initializing=initializing)
        try:
            yield db
        finally:
            db.close()

    @contextmanager
    def _transaction(self) -> Iterator[sqlite3.Connection]:
        db = self._connect()
        try:
            db.execute("BEGIN IMMEDIATE")
            yield db
            db.commit()
        except BaseException:
            db.rollback()
            raise
        finally:
            db.close()

    def _next_directory_number(self) -> int:
        # Old catalogs acquire this table on their first write under the new
        # policy. A committed number is not recycled after deletion or failure.
        with self._transaction() as db:
            db.execute("CREATE TABLE IF NOT EXISTS directory_sequence "
                       "(id INTEGER PRIMARY KEY CHECK(id=1), number INTEGER NOT NULL)")
            db.execute("INSERT INTO directory_sequence VALUES(1,1) "
                       "ON CONFLICT(id) DO UPDATE SET number=number+1")
            return db.execute("SELECT number FROM directory_sequence WHERE id=1").fetchone()[0]

    def _prepare_payload_parent(self, destination: Path) -> None:
        directory = self.root
        _check_entry(directory)
        for part in destination.parent.relative_to(self.root).parts:
            if part == "..":
                raise ValueError("artifact destination escapes its Store")
            directory /= part
            directory.mkdir(exist_ok=True)
            if not stat.S_ISDIR(_check_entry(directory).st_mode):
                raise ValueError("artifact parent must be an ordinary directory")

    def _asset_path(self, kind: str, scope: str) -> Path:
        return Path("assets") / kind / _directory_label(scope) / f"asset-{self._next_directory_number():04d}"

    def _run_path(self, scope: str, operation: str) -> Path:
        return (Path("runs") / _directory_label(scope) / _directory_label(operation)
                / f"run-{self._next_directory_number():04d}")

    def asset_id_at_path(self, relative: Path) -> str | None:
        """Look up an exact catalog path without taking identity from its name."""
        with self._db() as db:
            identities = db.execute("SELECT id FROM assets WHERE path=?", (relative.as_posix(),)).fetchall()
        if len(identities) > 1:
            raise ValueError("artifact directory has more than one catalog owner")
        return identities[0][0] if identities else None

    def new_work(self, *, operation: str = "staging") -> Path:
        """Create an exclusive private writable directory."""
        path = self.root / "work" / f"{_directory_label(operation)}-{self._next_directory_number():04d}"
        self._prepare_payload_parent(path)
        path.mkdir()
        self._owned_work.add(path)
        return path

    def discard_work(self, path: str | Path) -> int:
        """Remove this instance's private work after its outputs are safely published."""
        path = self._work(path)
        if path not in self._owned_work:
            raise ValueError("work directory is not owned by this store instance")
        total = 0
        for child, info in _entries(path):
            if stat.S_ISREG(info.st_mode):
                total += info.st_size
        shutil.rmtree(path)
        self._owned_work.remove(path)
        return total

    def _work(self, path: str | Path) -> Path:
        path = Path(path).absolute()
        if (path.parent != self.root / "work" or not path.is_dir()
                or path not in self._owned_work):
            raise ValueError("payload must be an immediate private work directory")
        _check_entry(path)
        return path

    def put_asset(self, kind: str, key: str, source_dir: str | Path, *, retention: str = "cache",
                  scope: str = "shared") -> str:
        """Publish a complete immutable asset. Its source is a private work directory."""
        return self._put_asset(kind, key, source_dir, retention=retention, scope=scope, claim_id=None)[0]

    def _put_asset(self, kind: str, key: str, source_dir: str | Path, *, retention: str,
                   scope: str, claim_id: str | None) -> tuple[str, Path]:
        _token(kind)
        if not isinstance(key, str) or not key or retention not in {"cache", "preserve"}:
            raise ValueError("explicit key and supported retention are required")
        source = self._work(source_dir)
        records = _records(source)
        asset_id = uuid4().hex
        relative = self._asset_path(kind, scope)
        destination = self.root / relative
        self._prepare_payload_parent(destination)
        with self._transaction() as db:
            db.execute("INSERT INTO assets VALUES(?,?,?,?,?,?,?,?,?,NULL,?)",
                       (asset_id, key, relative.as_posix(), "publishing", retention,
                        json.dumps(records, sort_keys=True), sum(r["bytes"] for r in records.values()),
                        0, datetime.now(timezone.utc).isoformat(), source.name))
        os.replace(source, destination)
        self._owned_work.discard(source)
        with self._transaction() as db:
            db.execute("UPDATE assets SET state='ready' WHERE id=? AND state='publishing'", (asset_id,))
            if claim_id is not None:
                db.execute("INSERT INTO claims VALUES(?,?)", (claim_id, asset_id))
                db.execute("INSERT INTO controls VALUES(?,?,?)", (claim_id, "claim", os.getpid()))
        return asset_id, destination

    @contextmanager
    def put_asset_claimed(self, kind: str, key: str, source_dir: str | Path,
                          *, retention: str = "cache", scope: str = "shared") -> Iterator[tuple[str, Path]]:
        """Publish with a claim established atomically with the ready state."""
        claim_id = uuid4().hex
        with self._control_lock(claim_id):
            identity, path = self._put_asset(kind, key, source_dir, retention=retention, scope=scope, claim_id=claim_id)
            self._active_control_ids.add(claim_id)
            try:
                yield identity, path
            finally:
                self._active_control_ids.discard(claim_id)
                self._release_claim(claim_id)

    def _enable_native_run_protocol(self, db: sqlite3.Connection) -> None:
        """Install the single-writer protocol and backfill registered stages once."""
        if db.execute("SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='native_run_id_required'").fetchone():
            return
        with ExitStack() as locks:
            rows = db.execute("SELECT id,path,state,work FROM assets WHERE path LIKE 'assets/native_stage/%'").fetchall()
            for identity, relative, state, work in rows:
                if work.startswith('inplace:'):
                    token = work[len('inplace:'):]
                    if not (self.root / 'control' / (token + '.lock')).is_file():
                        raise ValueError('native stage writer lock evidence is unavailable: ' + identity)
                    locks.enter_context(self._control_lock(token))
                    if db.execute('''SELECT 1 FROM native_binding_controls c JOIN native_bindings b
                            ON b.id=c.binding_id WHERE c.control_id=? AND b.state='active' ''', (token,)).fetchone():
                        raise ValueError('active native worker prevents run identity upgrade: ' + identity)
                elif state == 'publishing':
                    raise ValueError('unowned publishing stage prevents run identity upgrade: ' + identity)
            db.execute('CREATE TABLE IF NOT EXISTS native_run_ids(run_id TEXT PRIMARY KEY, asset_id TEXT NOT NULL UNIQUE)')
            for identity, relative, state, _work in rows:
                asset = self.root / relative
                if not asset.exists() and state == 'delete_pending':
                    raise ValueError('deleted pending stage lacks recoverable run identity: ' + identity)
                _check_entry(asset)
                runs = asset / 'runs'
                if not runs.is_dir():
                    raise ValueError('native stage lacks its registered run directory: ' + identity)
                _check_entry(runs)
                children = list(runs.iterdir())
                if len(children) != 1 or not stat.S_ISDIR(_check_entry(children[0]).st_mode):
                    raise ValueError('native stage has no unique run identity: ' + identity)
                existing = db.execute('SELECT asset_id FROM native_run_ids WHERE run_id=?', (children[0].name,)).fetchone()
                if existing is not None and existing[0] != identity:
                    raise ValueError('native run identity conflict: ' + children[0].name + ' assets ' + existing[0] + ' and ' + identity)
                if existing is None:
                    db.execute('INSERT INTO native_run_ids VALUES(?,?)', (children[0].name, identity))
            db.execute('''CREATE TRIGGER native_run_id_required BEFORE INSERT ON assets
                WHEN NEW.path LIKE 'assets/native_stage/%' AND NOT EXISTS
                    (SELECT 1 FROM native_run_ids WHERE asset_id=NEW.id)
                BEGIN SELECT RAISE(ABORT, 'native stage requires registered run identity'); END''')

    @contextmanager
    def inplace_asset(self, kind: str, key: str, *, retention: str = "cache", run_id: str | None = None,
                      scope: str = "shared"):
        """Write at a stable Store-owned asset path, then seal under the same claim.

        A failed or interrupted writer remains publishing and cannot be reused or
        collected. The caller must establish worker termination before sealing;
        scope exit never infers completion from a dead parent or elapsed time.
        Explicit native run IDs are unique across this Store even after collection;
        after protocol activation, unregistered legacy native-stage writers fail.
        """
        _token(kind)
        if not isinstance(key, str) or not key or retention not in {"cache", "preserve"}:
            raise ValueError("explicit key and supported retention are required")
        if run_id is not None and (not isinstance(run_id, str) or not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*', run_id)):
            raise ValueError('native run identity must be an explicit path-safe identifier')
        if run_id is not None and kind != 'native_stage':
            raise ValueError('native run identity is only valid for a native stage')
        identity, claim_id = uuid4().hex, uuid4().hex
        relative = self._asset_path(kind, scope)
        destination = self.root / relative
        self._prepare_payload_parent(destination)
        with self._control_lock(claim_id):
            destination.mkdir()
            try:
                with self._db() as db:
                    upgrading = run_id is not None and not db.execute(
                        "SELECT 1 FROM sqlite_master WHERE type='trigger' AND name='native_run_id_required'").fetchone()
                guard = process_file_lock(self.root / '.gc.lock', timeout_seconds=30) if upgrading else nullcontext()
                with guard, self._transaction() as db:
                    if run_id is not None:
                        self._enable_native_run_protocol(db)
                        try:
                            db.execute('INSERT INTO native_run_ids VALUES(?,?)', (run_id, identity))
                        except sqlite3.IntegrityError as error:
                            raise FileExistsError('native run identity already exists: ' + run_id) from error
                    db.execute("INSERT INTO assets VALUES(?,?,?,?,?,?,?,?,?,NULL,?)",
                        (identity, key, relative.as_posix(), "publishing", retention, "{}", 0, 0,
                         datetime.now(timezone.utc).isoformat(), "inplace:" + claim_id))
                    db.execute("INSERT INTO claims VALUES(?,?)", (claim_id, identity))
                    db.execute("INSERT INTO controls VALUES(?,?,?)", (claim_id, "claim", os.getpid()))
            except BaseException as failure:
                try:
                    destination.rmdir()
                except OSError as cleanup:
                    failure.add_note(f'Empty native stage cleanup failed: {cleanup!r}')
                raise
            self._active_control_ids.add(claim_id)
            sealed = False
            def seal(*, failure_reason=None):
                nonlocal sealed
                if sealed:
                    raise ValueError("in-place asset is already sealed")
                self._seal_held_inplace_asset(identity, claim_id, destination, failure_reason=failure_reason)
                sealed = True
            try:
                yield identity, destination, claim_id, seal
            finally:
                self._active_control_ids.discard(claim_id)
                self._release_claim(claim_id)

    def _seal_held_inplace_asset(self, identity: str, token: str, destination: Path, *, failure_reason=None) -> None:
        """Seal only this instance's OS-held writer after its native binding drains."""
        if token not in self._active_control_ids:
            raise ValueError('in-place asset writer control is not held')
        if failure_reason is not None and (not isinstance(failure_reason, str) or not failure_reason.strip()):
            raise ValueError('failure evidence requires a nonempty reason')
        records = _records(destination)
        state = 'failed' if failure_reason is not None else 'ready'
        with self._transaction() as db:
            if db.execute("""SELECT 1 FROM native_binding_controls c JOIN native_bindings b
                ON b.id=c.binding_id WHERE c.control_id=? AND b.state='active'""", (token,)).fetchone():
                raise ValueError('in-place native worker is still protected')
            changed = db.execute("""UPDATE assets SET state=?,records=?,size=?,failure=?
                WHERE id=? AND state='publishing' AND work=? AND path=?""",
                (state, json.dumps(records, sort_keys=True), sum(row['bytes'] for row in records.values()),
                 failure_reason, identity, 'inplace:' + token, destination.relative_to(self.root).as_posix())).rowcount
            if not changed:
                raise ValueError('in-place asset writer identity differs')

    def _recover_inplace_asset(self, identity: str, *, verify, after_inventory=None) -> bool:
        """Replay an explicitly verified terminal stage after its writer lock drains."""
        with self._db() as db:
            row = db.execute("SELECT path,state,work FROM assets WHERE id=?", (identity,)).fetchone()
        if row is None or not row[2].startswith("inplace:"):
            raise ValueError("asset is not an in-place native stage")
        if row[1] in {"ready", "failed"}:
            return False
        if row[1] != "publishing":
            raise ValueError("in-place asset is not publishing")
        token = row[2][len("inplace:"):]
        if not (self.root / "control" / (token + ".lock")).is_file():
            raise ValueError("in-place writer lock evidence is unavailable")
        with self._control_lock(token):
            with self._db() as db:
                active = db.execute("""SELECT 1 FROM native_binding_controls c JOIN native_bindings b
                    ON b.id=c.binding_id WHERE c.control_id=? AND b.state='active'""", (token,)).fetchone()
            if active:
                raise ValueError("in-place native worker is still protected")
            path = self.root / row[0]
            state, reason = verify(path)
            if state not in {"ready", "failed"} or (state == "failed" and not reason):
                raise ValueError("native stage terminal proof differs")
            records = _records(path)
            if after_inventory is not None:
                # A terminal acknowledgement may retire its exact inventoried journal under this writer lock.
                retired = after_inventory(path, records)
                if retired is not None:
                    del records[retired]
            with self._transaction() as db:
                changed = db.execute("""UPDATE assets SET state=?,records=?,size=?,failure=?
                    WHERE id=? AND state='publishing' AND work=? AND NOT EXISTS
                    (SELECT 1 FROM native_binding_controls c JOIN native_bindings b ON b.id=c.binding_id
                     WHERE c.control_id=? AND b.state='active')""",
                    (state, json.dumps(records, sort_keys=True), sum(item["bytes"] for item in records.values()),
                     reason, identity, row[2], token)).rowcount
        if changed:
            self._recover_controls((token,))
        return bool(changed)

    def find_asset(self, key: str) -> tuple[str, Path] | None:
        """Probe a cache; callers must claim it again before consuming the path."""
        with self.claim_key(key) as result:
            return result

    @contextmanager
    def claim_key(self, key: str, *, strict: bool = False) -> Iterator[tuple[str, Path] | None]:
        """Atomically protect a valid cache through the caller's consumption."""
        with self._db() as db:
            rows = db.execute("SELECT id,records FROM assets WHERE key=? AND state='ready' ORDER BY created DESC", (key,)).fetchall()
        if strict and len(rows) > 1:
            raise ValueError("Ambiguous READY assets for the requested key")
        for asset_id, records in rows:
            manager = self.claim(asset_id)
            try:
                path = manager.__enter__()
            except (OSError, ValueError, KeyError):
                if strict:
                    raise
                continue
            try:
                valid = _records(path) == json.loads(records)
            except (OSError, ValueError):
                valid = False
            if not valid:
                manager.__exit__(None, None, None)
                if strict:
                    raise ValueError("READY asset inventory differs from its sealed records")
                continue
            try:
                yield asset_id, path
            finally:
                manager.__exit__(None, None, None)
            return
        yield None

    def production_lock(self, key: str):
        """Serialize cache lookup through publication, without holding a SQLite transaction."""
        return self._control_lock("production-" + hashlib.sha256(key.encode("utf-8")).hexdigest())

    @contextmanager
    def claim_or_produce(self, key: str):
        """Share guarded reads; on a clean miss reserve the key and recheck before production."""
        with self.claim_key(key, strict=True) as hit:
            if hit is not None:
                yield hit
                return
        with self.production_lock(key), self.claim_key(key, strict=True) as current:
            yield current

    def asset_status(self, asset_id: str) -> dict[str, object]:
        """Read a catalog identity and state; callers still acquire a claim or guard."""
        with self._db() as db:
            row = db.execute('SELECT path,state FROM assets WHERE id=?', (asset_id,)).fetchone()
        if row is None:
            raise KeyError(asset_id)
        return {'asset_id': asset_id, 'state': row[1], 'path': self.root / row[0]}

    def native_run_status(self, run_id: str) -> dict[str, object] | None:
        """Look up one registered native run without inspecting other roots or upgrading the catalog."""
        with self._db() as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='native_run_ids'").fetchone():
                return None
            row = db.execute("""SELECT r.asset_id, a.path, a.state FROM native_run_ids r
                LEFT JOIN assets a ON a.id = r.asset_id WHERE r.run_id = ?""", (run_id,)).fetchone()
        if row is None:
            return None
        asset_id, relative_path, state = row
        if relative_path is None:
            raise ValueError(f"Native run catalog identity has no corresponding asset: {run_id}")
        return {'asset_id': asset_id, 'state': state, 'path': self.root / relative_path}

    @contextmanager
    def claim_with_records(self, asset_id: str):
        """Hold one ready asset and read its sealed member identities from the catalog."""
        with self.claim_token_with_records(asset_id) as (_, path, records):
            yield path, records

    @contextmanager
    def claim_token_with_records(self, asset_id: str, *, verify: bool = False):
        """Hold a ready asset and expose this exact claim for native binding."""
        with self.claim_token(asset_id) as (claim_id, path):
            with self._db() as db:
                row = db.execute("SELECT records FROM assets WHERE id=? AND state='ready'", (asset_id,)).fetchone()
            if row is None:
                raise ValueError("asset is no longer ready")
            records = json.loads(row[0])
            if verify and _records(path) != records:
                raise ValueError("published asset is incomplete or modified")
            yield claim_id, path, records

    @contextmanager
    def claim_verified(self, asset_id: str):
        """Hold and revalidate one explicitly identified ready asset."""
        with self.claim_token_with_records(asset_id, verify=True) as (_, path, _records_by_name):
            yield path

    def _release_claim(self, claim_id: str) -> None:
        with self._transaction() as db:
            bound = db.execute("""SELECT 1 FROM native_binding_controls c JOIN native_bindings b
                ON b.id=c.binding_id WHERE c.control_id=? AND b.state='active'""", (claim_id,)).fetchone()
            if not bound:
                db.execute("DELETE FROM claims WHERE id=?", (claim_id,))
                db.execute("DELETE FROM controls WHERE id=?", (claim_id,))

    def _control_lock(self, identity: str):
        return process_file_lock(self.root / "control" / (identity + ".lock"), timeout_seconds=0)

    @contextmanager
    def adopt_inplace_asset(self, asset_id: str, *, expected_key: str):
        """Hold an abandoned, unsealed in-place asset using its original control.

        This only acquires ownership; the caller must separately authenticate
        the previous producer and its stopped native workers before using it.
        """
        with self._db() as db:
            row = db.execute("SELECT work FROM assets WHERE id=? AND key=? AND state='publishing'",
                             (asset_id, expected_key)).fetchone()
        if row is None or not row[0].startswith('inplace:'):
            raise ValueError('in-place asset identity or state differs')
        token = row[0][len('inplace:'):]
        _token(token)
        if not (self.root / "control" / (token + ".lock")).is_file():
            raise ValueError("in-place writer lock evidence is unavailable")
        with self._control_lock(token):
            with self._transaction() as db:
                row = db.execute("SELECT path FROM assets WHERE id=? AND key=? AND state='publishing' AND work=?",
                                 (asset_id, expected_key, 'inplace:' + token)).fetchone()
                active = db.execute("""SELECT 1 FROM native_binding_controls c JOIN native_bindings b
                    ON b.id=c.binding_id WHERE c.control_id=? AND b.state='active'""", (token,)).fetchone()
                existing = db.execute('SELECT 1 FROM controls WHERE id=?', (token,)).fetchone()
                claim = db.execute('SELECT 1 FROM claims WHERE id=?', (token,)).fetchone()
                if row is None or active or existing or claim:
                    raise ValueError('in-place asset is held, changed or has unresolved native controls')
                db.execute('INSERT INTO claims VALUES(?,?)', (token, asset_id))
                db.execute('INSERT INTO controls VALUES(?,?,?)', (token, 'claim', os.getpid()))
            self._active_control_ids.add(token)
            path = self.root / row[0]
            def seal(*, failure_reason=None):
                self._seal_held_inplace_asset(asset_id, token, path, failure_reason=failure_reason)
            try:
                yield token, path, seal
            finally:
                self._active_control_ids.discard(token)
                self._release_claim(token)

    @contextmanager
    def claim(self, asset_id: str) -> Iterator[Path]:
        """Protect a ready asset from GC until explicitly released, with no TTL expiry."""
        with self.claim_token(asset_id) as (_, path):
            yield path

    @contextmanager
    def claim_token(self, asset_id: str) -> Iterator[tuple[str, Path]]:
        """Hold an asset claim and expose its identity for native binding."""
        claim_id = uuid4().hex
        with self._control_lock(claim_id):
            with self._transaction() as db:
                row = db.execute("SELECT path FROM assets WHERE id=? AND state='ready'", (asset_id,)).fetchone()
                if row is None:
                    raise KeyError(asset_id)
                db.execute("INSERT INTO claims VALUES(?,?)", (claim_id, asset_id))
                db.execute("INSERT INTO controls VALUES(?,?,?)", (claim_id, "claim", os.getpid()))
            self._active_control_ids.add(claim_id)
            try:
                yield claim_id, self.root / row[0]
            finally:
                self._active_control_ids.discard(claim_id)
                self._release_claim(claim_id)

    def pin(self, asset_id: str, pinned: bool = True) -> None:
        with self._transaction() as db:
            changed = db.execute("UPDATE assets SET pinned=? WHERE id=? AND state='ready'", (int(pinned), asset_id)).rowcount
            if not changed:
                raise KeyError(asset_id)

    def bind_native_controls(self, run_id: str, *, host_state_path: Path, host_token: str,
                             host_owner: dict, operation_id: str, claim_ids: tuple[str, ...],
                             reservation_ids: tuple[str, ...], job_requirement: dict | None = None,
                             stage_writer: tuple[str, str, Path] | None = None) -> str:
        """Bind held controls to an acquired host grant before permitting native launch."""
        host = validate_host_binding(host_state_path, host_token, host_owner)
        ids = [*claim_ids, *reservation_ids]
        if (not isinstance(operation_id, str) or not operation_id or not claim_ids or not reservation_ids
                or len(ids) != len(set(ids)) or not set(ids).issubset(self._active_control_ids)
                or run_id not in self._active_run_writers):
            raise ValueError("native binding requires this instance's active writer, claims and reservations")
        if job_requirement is not None:
            validate_job_requirement(job_requirement)
        binding_id = uuid4().hex
        with self._transaction() as db:
            writer = db.execute("""SELECT 1 FROM run_writers w JOIN run_execution e ON e.id=w.run_id
                WHERE w.run_id=? AND e.status='running'""", (run_id,)).fetchone()
            if not writer:
                raise ValueError("native binding requires a running writer")
            for identity, kind in [(value, "claim") for value in claim_ids] + [(value, "reservation") for value in reservation_ids]:
                row = db.execute("SELECT kind,owner_pid FROM controls WHERE id=?", (identity,)).fetchone()
                already = db.execute("""SELECT 1 FROM native_binding_controls c JOIN native_bindings b
                    ON b.id=c.binding_id WHERE c.control_id=? AND b.state='active'""", (identity,)).fetchone()
                if row != (kind, os.getpid()) or already:
                    raise ValueError("native control identity is missing, foreign or already bound")
            writer_claim = None
            if stage_writer is not None:
                stage_run_id, writer_claim, directory = stage_writer
                stage = db.execute("""SELECT a.path,a.state,a.work FROM native_run_ids n
                    JOIN assets a ON a.id=n.asset_id WHERE n.run_id=?""", (stage_run_id,)).fetchone()
                if (writer_claim not in claim_ids or stage is None
                        or stage[1:] != ('publishing', 'inplace:' + writer_claim)
                        or directory != self.root / stage[0] / 'runs' / stage_run_id):
                    raise ValueError('native stage writer claim or run identity differs')
            db.execute("INSERT INTO native_bindings VALUES(?,?,?,?,?,?,?,?,?,?,NULL)",
                (binding_id, run_id, host_token, host["host_state_path"], json.dumps(host["host_owner"], sort_keys=True),
                 json.dumps(host["host_file_id"]), operation_id, None, None, "active"))
            if job_requirement is not None:
                db.execute("INSERT INTO native_job_requirements VALUES(?,?)", (binding_id, json.dumps(job_requirement, sort_keys=True)))
            db.executemany("INSERT INTO native_binding_controls VALUES(?,?,?)",
                [(binding_id, value, "stage_writer" if value == writer_claim else "claim") for value in claim_ids]
                + [(binding_id, value, "reservation") for value in reservation_ids])
        return binding_id

    def record_native_worker(self, binding_id: str, *, process_id: int, started_at_utc_ticks: int) -> None:
        """Record the process owner's observed exact worker creation identity."""
        if any(type(value) is not int or value <= 0 for value in (process_id, started_at_utc_ticks)):
            raise ValueError("worker requires positive process and creation identities")
        with self._db() as db:
            row = db.execute("""SELECT host_state_path,host_token,host_owner FROM native_bindings
                WHERE id=? AND state='active' AND worker_pid IS NULL""", (binding_id,)).fetchone()
        if row is None:
            raise ValueError("unknown, completed or already bound native worker")
        validate_host_worker(Path(row[0]), row[1], json.loads(row[2]), process_id, started_at_utc_ticks)
        with self._transaction() as db:
            changed = db.execute("""UPDATE native_bindings SET worker_pid=?,worker_started=?
                WHERE id=? AND state='active' AND worker_pid IS NULL""",
                (process_id, started_at_utc_ticks, binding_id)).rowcount
            if not changed:
                raise ValueError("unknown, completed or already bound native worker")

    def bind_native_group_controls(self, run_id: str, *, host_state_path: Path, host_token: str,
                                   host_owner: dict, operation_ids: tuple[str, ...], claim_ids: tuple[str, ...],
                                   reservation_ids: tuple[str, ...],
                                   stage_writer: tuple[str, str, Path] | None = None) -> str:
        """Bind one shared control set to an explicit complete native operation set."""
        if not operation_ids or len(set(operation_ids)) != len(operation_ids) or any(
                not isinstance(item, str) or not item for item in operation_ids):
            raise ValueError("native group operation identities must be unique and nonempty")
        binding = self.bind_native_controls(run_id, host_state_path=host_state_path, host_token=host_token,
            host_owner=host_owner, operation_id="group", claim_ids=claim_ids,
            reservation_ids=reservation_ids, stage_writer=stage_writer)
        with self._transaction() as db:
            db.executemany("INSERT INTO native_group_workers VALUES(?,?,NULL,NULL)",
                           [(binding, operation_id) for operation_id in operation_ids])
        return binding

    def record_native_group_worker(self, binding_id: str, operation_id: str, *, process_id: int,
                                   started_at_utc_ticks: int, attempt: int = 1) -> None:
        """Bind an exact declared group attempt to a registered host work root."""
        if any(type(value) is not int or value <= 0 for value in (process_id, started_at_utc_ticks, attempt)):
            raise ValueError("worker requires positive process, creation and attempt identities")
        with self._db() as db:
            row = db.execute("SELECT host_state_path,host_token,host_owner FROM native_bindings WHERE id=? AND state='active'",
                             (binding_id,)).fetchone()
        if row is None:
            raise ValueError("unknown or completed native group")
        validate_host_worker(Path(row[0]), row[1], json.loads(row[2]), process_id, started_at_utc_ticks)
        with self._transaction() as db:
            member = db.execute("SELECT 1 FROM native_group_workers WHERE binding_id=? AND operation_id=?",
                                (binding_id, operation_id)).fetchone()
            if not member:
                raise ValueError("group worker is undeclared")
            db.execute("INSERT INTO native_group_attempts VALUES(?,?,?,?,?)",
                       (binding_id, operation_id, attempt, process_id, started_at_utc_ticks))
            db.execute("UPDATE native_group_workers SET worker_pid=?,worker_started=? WHERE binding_id=? AND operation_id=? AND worker_pid IS NULL",
                       (process_id, started_at_utc_ticks, binding_id, operation_id))

    def _validate_native_job_receipt(self, binding_id: str, native: dict, *, not_started: bool = False) -> bool:
        """Read the binding in this Store; never infer a missing Job proof."""
        with self._db() as db:
            requirement = db.execute("SELECT document FROM native_job_requirements WHERE binding_id=?",
                                     (binding_id,)).fetchone()
            worker = db.execute("SELECT worker_pid,worker_started FROM native_bindings WHERE id=?",
                                (binding_id,)).fetchone()
        if worker is None:
            raise KeyError(binding_id)
        if requirement is None:
            return False
        return validate_job_receipt(binding_id, json.loads(requirement[0]), worker, native, not_started=not_started)

    def complete_native_controls(self, binding_id: str, *, completion: dict) -> bool:
        """Release bound controls after exact existing owner completion, idempotently."""
        with self._db() as db:
            row = db.execute("""SELECT host_token,operation_id,worker_pid,worker_started,state,host_state_path,host_file_id
                FROM native_bindings WHERE id=?""", (binding_id,)).fetchone()
        if row is None:
            raise KeyError(binding_id)
        if row[4] == "complete":
            return False
        binding = dict(zip(("host_token", "operation_id", "worker_pid", "worker_started"), row[:4]))
        binding.update(host_state_path=row[5], host_file_id=json.loads(row[6]))
        validate_native_completion(binding, completion)
        self._validate_native_job_receipt(binding_id, {"observation": completion["operations"][0]["observation"]})
        with self._transaction() as db:
            current = db.execute("SELECT state FROM native_bindings WHERE id=?", (binding_id,)).fetchone()
            if current is None:
                raise KeyError(binding_id)
            if current[0] == "complete":
                return False
            bound_ids = tuple(row[0] for row in db.execute(
                "SELECT control_id FROM native_binding_controls WHERE binding_id=?", (binding_id,)))
            db.execute("UPDATE native_bindings SET state='complete',completion=? WHERE id=? AND state='active'",
                       (json.dumps(completion, sort_keys=True), binding_id))
        # Existing holders still own their controls across later stages. Dead
        # holders are released only by the normal per-token OS-lock recovery.
        self._recover_controls(bound_ids)
        return True

    def _complete_native_not_started(self, binding_id: str, *, receipt: dict) -> bool:
        """Close a proved pre-launch failure without releasing live outer controls."""
        with self._db() as db:
            row = db.execute("""SELECT host_token,operation_id,worker_pid,worker_started,state,host_state_path,host_file_id
                FROM native_bindings WHERE id=?""", (binding_id,)).fetchone()
        if row is None:
            raise KeyError(binding_id)
        native = receipt.get("receipt", {})
        self._validate_native_job_receipt(binding_id, native, not_started=True)
        proof = receipt.get("not_started")
        release = native.get("host_release", {})
        if (proof != {"operation_id": row[1], "reason": "os_start_failed"} or row[1] == "group"
                or row[2:4] != (None, None) or native.get("observation") is not None
                or not isinstance(native.get("error"), dict) or not native["error"].get("message")
                or release.get("inherited") is not False or release.get("token") != row[0]
                or release.get("error") is not None
                or release.get("result") != {"status": "released", "token": row[0]}):
            raise ValueError("native not-started completion differs")
        with self._transaction() as db:
            current = db.execute("SELECT state,worker_pid,worker_started FROM native_bindings WHERE id=?", (binding_id,)).fetchone()
            if current[0] == "complete":
                return False
            if current[1:] != (None, None):
                raise ValueError("native worker exists")
            bound_ids = tuple(item[0] for item in db.execute(
                "SELECT control_id FROM native_binding_controls WHERE binding_id=?", (binding_id,)))
            db.execute("UPDATE native_bindings SET state='complete',completion=? WHERE id=? AND state='active'",
                       (json.dumps(receipt, sort_keys=True), binding_id))
        self._recover_controls(bound_ids)
        return True

    def complete_native_group_controls(self, binding_id: str, *, completion: dict) -> bool:
        """Release only after every declared started worker and host release is proven."""
        with self._db() as db:
            row = db.execute("""SELECT host_token,state,host_state_path,host_file_id FROM native_bindings
                WHERE id=? AND operation_id='group'""", (binding_id,)).fetchone()
            members = db.execute("SELECT operation_id,worker_pid,worker_started FROM native_group_workers WHERE binding_id=?",
                                 (binding_id,)).fetchall()
        if row is None:
            raise KeyError(binding_id)
        if row[1] == "complete":
            return False
        with self._db() as db:
            attempts = db.execute("SELECT operation_id,attempt,worker_pid,worker_started FROM native_group_attempts WHERE binding_id=?",
                                  (binding_id,)).fetchall()
        validate_native_group_completion(host_token=row[0], host_state_path=row[2], host_file_id=json.loads(row[3]),
                                         members=members, attempts=attempts, completion=completion)
        with self._transaction() as db:
            changed = db.execute("UPDATE native_bindings SET state='complete',completion=? WHERE id=? AND state='active'",
                                 (json.dumps(completion, sort_keys=True), binding_id)).rowcount
            bound_ids = tuple(item[0] for item in db.execute(
                "SELECT control_id FROM native_binding_controls WHERE binding_id=?", (binding_id,)))
        if changed:
            self._recover_controls(bound_ids)
        return bool(changed)

    def begin_run(self, *, run_id: str | None = None, scope: str = "platform",
                  operation: str = "calculation") -> tuple[str, Path]:
        """Register a queued run and its private workspace before admission."""
        if run_id is None:
            run_id = uuid4().hex
        if not isinstance(run_id, str) or re.fullmatch(r"[0-9a-f]{32}", run_id) is None:
            raise ValueError("run_id must be a lowercase hexadecimal Store identity")
        relative = self._run_path(scope, operation).as_posix()
        work = self.new_work(operation=operation)
        try:
            with self._transaction() as db:
                result = db.execute("INSERT INTO run_execution VALUES(?,?,?,?,NULL) ON CONFLICT(id) DO NOTHING",
                                    (run_id, relative, work.name, "queued"))
                if result.rowcount == 0:
                    raise FileExistsError(f"Store run identity is already registered: {run_id}")
        except BaseException:
            self.discard_work(work)
            raise
        return run_id, work

    def _change_status(self, run_id: str, status: str, reason: str | None, allowed: tuple[str, ...]) -> None:
        with self._transaction() as db:
            row = db.execute("SELECT status FROM run_execution WHERE id=?", (run_id,)).fetchone()
            if row is None or row[0] not in allowed:
                raise ValueError("invalid run execution transition")
            db.execute("UPDATE run_execution SET status=?,reason=? WHERE id=?", (status, reason, run_id))

    def mark_running(self, run_id: str) -> None:
        if run_id not in self._active_run_writers:
            raise ValueError("mark_running requires an active run_writer")
        self._change_status(run_id, "running", None, ("queued",))

    @contextmanager
    def run_writer(self, run_id: str) -> Iterator[None]:
        """Hold the run's OS writer lock from before running until publication ends.

        The context only protects its holder. External/native consumers must
        hold their own claims and may not rely on this process's lifetime.
        """
        token = uuid4().hex
        with self._control_lock(token):
            with self._transaction() as db:
                row = db.execute("SELECT status FROM run_execution WHERE id=?", (run_id,)).fetchone()
                if row is None or row[0] != "queued":
                    raise ValueError("writer requires a queued run")
                db.execute("INSERT INTO run_writers VALUES(?,?)", (run_id, token))
            self._active_run_writers.add(run_id)
            try:
                yield
            finally:
                self._active_run_writers.discard(run_id)
                with self._transaction() as db:
                    db.execute("""DELETE FROM run_writers WHERE run_id=? AND token=?
                        AND EXISTS(SELECT 1 FROM run_execution WHERE id=? AND status!='running')
                        AND NOT EXISTS(SELECT 1 FROM runs WHERE id=? AND state='publishing')
                        AND NOT EXISTS(SELECT 1 FROM native_bindings WHERE run_id=? AND state='active')""",
                               (run_id, token, run_id, run_id, run_id))

    def recover_interrupted_runs(self) -> list[str]:
        """Mark unlocked pre-publication running writers failed, retaining their work.

        Running records without a writer token and all publishing records are
        preserved for explicit investigation or publication recovery.
        """
        self.recover_controls()
        with self._db() as db:
            rows = db.execute("""SELECT w.run_id,w.token FROM run_writers w
                JOIN run_execution e ON e.id=w.run_id WHERE e.status='running'
                AND NOT EXISTS(SELECT 1 FROM native_bindings b WHERE b.run_id=w.run_id AND b.state='active')""").fetchall()
        recovered = []
        for run_id, token in rows:
            if not (self.root / "control" / (token + ".lock")).is_file():
                continue
            try:
                with self._control_lock(token), self._transaction() as db:
                    changed = db.execute("""UPDATE run_execution SET status='failed',reason=?
                        WHERE id=? AND status='running' AND NOT EXISTS
                        (SELECT 1 FROM runs WHERE id=?) AND EXISTS
                        (SELECT 1 FROM run_writers WHERE run_id=? AND token=?) AND NOT EXISTS
                        (SELECT 1 FROM native_bindings WHERE run_id=? AND state='active')""",
                        ("writer interrupted before publication", run_id, run_id, run_id, token, run_id)).rowcount
                    if changed:
                        recovered.append(run_id)
            except TimeoutError:
                continue
        return recovered

    def set_queued_reason(self, run_id: str, reason: str) -> None:
        self._change_status(run_id, "queued", reason, ("queued",))

    def finish_run(self, run_id: str, execution_status: str, *, reason: str | None = None) -> None:
        if execution_status not in {"succeeded", "failed", "cancelled"}:
            raise ValueError("invalid terminal execution status")
        self._change_status(run_id, execution_status, reason, ("running",))

    def list_assets(self, *, scope: str | None = None, kind: str | None = None) -> list[dict[str, object]]:
        """Find registered assets without traversing the payload directories."""
        scope = _directory_label(scope) if scope is not None else None
        kind = _token(kind) if kind is not None else None
        with self._db() as db:
            rows = db.execute("SELECT id,path,state FROM assets ORDER BY rowid DESC").fetchall()
        results = []
        for identity, path, state in rows:
            parts = Path(path).parts
            named = len(parts) == 4 and re.fullmatch(r"asset-[0-9]+", parts[-1]) is not None
            if ((scope is not None and (not named or parts[2] != scope))
                    or (kind is not None and (len(parts) < 2 or parts[1] != kind))):
                continue
            results.append(dict(asset_id=identity, asset_number=parts[-1] if named else None,
                                asset_path=path, state=state))
        return results

    def list_runs(self, *, scope: str | None = None, operation: str | None = None) -> list[dict[str, object]]:
        """Find published and in-progress runs using their catalog paths."""
        scope = _directory_label(scope) if scope is not None else None
        operation = _directory_label(operation) if operation is not None else None
        with self._db() as db:
            rows = db.execute("SELECT id,path,status,reason FROM run_execution ORDER BY rowid DESC").fetchall()
        results = []
        for identity, path, status, reason in rows:
            parts = Path(path).parts
            named = len(parts) == 4 and re.fullmatch(r"run-[0-9]+", parts[-1]) is not None
            if ((scope is not None and (not named or parts[1] != scope))
                    or (operation is not None and (not named or parts[2] != operation))):
                continue
            results.append(dict(run_id=identity, run_number=parts[-1] if named else None,
                                run_path=path, execution_status=status, reason=reason))
        return results

    def resolve_run_id(self, selector: str) -> str:
        """Resolve a human run number without changing the stable Store ID."""
        if not re.fullmatch(r"run-[0-9]+", selector):
            return selector
        with self._db() as db:
            matches = db.execute("SELECT id FROM run_execution WHERE path LIKE ?", ("%/" + selector,)).fetchall()
        if len(matches) != 1:
            raise KeyError(selector)
        return matches[0][0]

    def run_status(self, run_id: str) -> dict[str, object]:
        with self._db() as db:
            row = db.execute("SELECT e.status,e.reason,e.path,r.state,e.work FROM run_execution e LEFT JOIN runs r ON r.id=e.id WHERE e.id=?", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        return {"execution_status": row[0], "reason": row[1], "run_path": row[2],
                "publication_status": row[3] or "unpublished", "work_path": f"work/{row[4]}"}

    @contextmanager
    def exclusive_run_control(self, run_id: str) -> Iterator[None]:
        """Exclusively coordinate consumers of one completed Store run."""
        if not isinstance(run_id, str) or re.fullmatch(r"[0-9a-f]{32}", run_id) is None:
            raise ValueError("run control requires a Store run identity")
        status = self.run_status(run_id)
        if status["execution_status"] != "succeeded" or status["publication_status"] != "ready":
            raise ValueError("run control requires a stopped successful publication")
        with self._control_lock("run-owner-" + run_id):
            status = self.run_status(run_id)
            if status["execution_status"] != "succeeded" or status["publication_status"] != "ready":
                raise ValueError("run control requires a stopped successful publication")
            yield

    def publish_run(self, work_dir: str | Path, *, required_assets: tuple[str, ...] = (),
                    provenance_assets: tuple[str, ...] = (), run_id: str | None = None,
                    execution_status: str = "succeeded") -> tuple[str, Path]:
        """Publish a run and retain its explicitly necessary asset dependencies."""
        work = self._work(work_dir)
        if execution_status not in {"succeeded", "failed", "cancelled"}:
            raise ValueError("invalid terminal execution status")
        implicit_run = run_id is None
        if implicit_run:
            run_id = uuid4().hex
            relative = self._run_path("platform", "calculation")
            with self._transaction() as db:
                db.execute("INSERT INTO run_execution VALUES(?,?,?,?,NULL)", (run_id, relative.as_posix(), work.name, "running"))
        else:
            with self._db() as db:
                row = db.execute("SELECT path,work,status FROM run_execution WHERE id=?", (run_id,)).fetchone()
            if row is None or row[1] != work.name or row[2] != "running":
                raise ValueError("run must be running and own the work directory")
            relative = Path(row[0])
        now = datetime.now(timezone.utc)
        manifest_path = work / "run_manifest.json"
        if manifest_path.exists():
            raise ValueError("run manifest is owned by ArtifactStore")
        payload_records = _records(work)
        manifest = {"schema_version": 1, "run_id": run_id, "created_utc": now.isoformat(),
                    "files": payload_records, "required_assets": sorted(set(required_assets)),
                    "provenance_assets": sorted(set(provenance_assets)), "execution_status": execution_status}
        with manifest_path.open("x", encoding="utf-8", newline="\n") as stream:
            json.dump(manifest, stream, sort_keys=True, allow_nan=False, indent=2)
            stream.write("\n")
        records = _records(work)
        if "run_manifest.json" not in records or payload_records != {
                key: value for key, value in records.items() if key != "run_manifest.json"}:
            reason = "run payload changed while sealing publication"
            # With an explicit run the writer/owner records terminal failure.
            # The convenience path registered its own run and must not leave it running.
            if implicit_run:
                self.finish_run(run_id, "failed", reason=reason)
            raise ValueError(reason)
        destination = self.root / relative
        self._prepare_payload_parent(destination)
        with self._transaction() as db:
            for asset_id in set(required_assets) | set(provenance_assets):
                if not db.execute("SELECT 1 FROM assets WHERE id=? AND state='ready'", (asset_id,)).fetchone():
                    raise KeyError(asset_id)
            db.execute("INSERT INTO runs VALUES(?,?,?,?,?)", (run_id, relative.as_posix(), "publishing", json.dumps(records, sort_keys=True), work.name))
            for asset_id in set(required_assets) | set(provenance_assets):
                db.execute("INSERT INTO refs VALUES(?,?,?)", (run_id, asset_id, int(asset_id in required_assets)))
        os.replace(work, destination)
        self._owned_work.discard(work)
        with self._transaction() as db:
            db.execute("UPDATE runs SET state='ready' WHERE id=? AND state='publishing'", (run_id,))
            db.execute("UPDATE run_execution SET status=? WHERE id=? AND status='running'", (execution_status, run_id))
        return run_id, destination

    def inspect_run(self, run_id: str) -> Path:
        with self._db() as db:
            row = db.execute("SELECT path,records FROM runs WHERE id=? AND state='ready'", (run_id,)).fetchone()
        if row is None:
            raise KeyError(run_id)
        path = self.root / row[0]
        records = _records(path)
        if records != json.loads(row[1]):
            raise ValueError("published run is incomplete or modified")
        manifest = json.loads((path / "run_manifest.json").read_text(encoding="utf-8"))
        if (manifest.get("schema_version") != 1 or manifest.get("run_id") != run_id
                or manifest.get("files") != {k: v for k, v in records.items() if k != "run_manifest.json"}):
            raise ValueError("run manifest does not close over the published payload")
        return path

    @contextmanager
    def _gc_guard(self) -> Iterator[None]:
        """Hold an OS lock released automatically if the GC process exits."""
        with process_file_lock(self.root / ".gc.lock", timeout_seconds=0):
            yield

    def collect(self, target_bytes: int = 0, *, asset_ids: tuple[str, ...] | None = None) -> dict[str, object]:
        """Delete only unprotected cache assets, retaining failures for recovery.

        target_bytes is the number of bytes sought, not a guarantee. Passing zero
        processes previously pending deletes only. Bytes are credited after removal;
        protected skips count only candidates actually considered in this pass.
        An explicit asset list confines the pass, including pending retries, to
        the supplied IDs; it never changes eligibility or protection.
        """
        if type(target_bytes) is not int or target_bytes < 0:
            raise ValueError("target_bytes must be a nonnegative integer")
        if asset_ids is not None and (type(asset_ids) is not tuple
                or any(type(item) is not str or not item.strip() for item in asset_ids)):
            raise ValueError("asset_ids must be a tuple of nonempty asset IDs")
        selected = None if asset_ids is None else frozenset(asset_ids)
        released = 0
        protected = 0
        failures = []
        with self._gc_guard():
            # Freeze candidate identities for this pass: a failed pending delete
            # is reported once, while other eligible objects can still be tried.
            with self._db() as db:
                candidates = db.execute("""SELECT id,state FROM assets
                    WHERE state IN ('delete_pending','ready')
                    ORDER BY CASE state WHEN 'delete_pending' THEN 0 ELSE 1 END,created,id""").fetchall()
            for asset_id, initial_state in candidates:
                if selected is not None and asset_id not in selected:
                    continue
                if initial_state == "ready" and released >= target_bytes:
                    break
                with self._transaction() as db:
                    if initial_state == "ready":
                        db.execute("""UPDATE assets SET state='delete_pending' WHERE id=?
                            AND state='ready' AND retention='cache' AND pinned=0
                            AND NOT EXISTS(SELECT 1 FROM claims c WHERE c.asset_id=assets.id)
                            AND NOT EXISTS(SELECT 1 FROM refs r WHERE r.asset_id=assets.id AND r.required=1)""",
                            (asset_id,))
                    row = db.execute("SELECT path,state FROM assets WHERE id=? AND state IN ('delete_pending','ready')",
                                     (asset_id,)).fetchone()
                if row is None:
                    continue
                relative, state = row
                if state == "ready":
                    protected += 1
                    continue
                path = self.root / relative
                try:
                    removed_bytes = 0
                    try:
                        _check_entry(path)
                        exists = True
                    except FileNotFoundError:
                        exists = False
                    if exists:
                        for child, info in _entries(path):
                            if stat.S_ISREG(info.st_mode):
                                removed_bytes += info.st_size
                        shutil.rmtree(path)
                    with self._transaction() as db:
                        db.execute("UPDATE assets SET state='deleted',failure=NULL WHERE id=? AND state='delete_pending'", (asset_id,))
                    released += removed_bytes
                except (OSError, ValueError) as exc:
                    with self._transaction() as db:
                        db.execute("UPDATE assets SET failure=? WHERE id=?", (str(exc), asset_id))
                    failures.append({"asset_id": asset_id, "reason": str(exc)})
        return {"released_bytes": released, "failures": failures, "protected_assets_skipped": protected}

    @contextmanager
    def reserve(self, peak_bytes: int) -> Iterator[str]:
        """Reserve unwritten capacity; soft watermark pressure never blocks alone."""
        if type(peak_bytes) is not int or peak_bytes < 0:
            raise ValueError("peak_bytes must be a nonnegative integer")
        if self.high is not None:
            with self._db() as db:
                used = db.execute("SELECT COALESCE(SUM(size),0) FROM assets WHERE state IN ('ready','delete_pending')").fetchone()[0]
                used += db.execute("""SELECT COALESCE(SUM(json_extract(item.value, '$.bytes')),0)
                    FROM runs, json_each(runs.records) AS item WHERE runs.state IN ('ready','publishing')""").fetchone()[0]
            if used > self.high:
                with suppress(TimeoutError):
                    self.collect(max(0, used - self.low))
        free = shutil.disk_usage(self.root).free
        with self._db() as db:
            remaining = db.execute("SELECT COALESCE(SUM(remaining),0) FROM reservations").fetchone()[0]
        def capacity_facts(free_bytes, reserved_bytes):
            return (f"free_bytes={free_bytes}, safety_bytes={self.safety}, "
                    f"reserved_remaining_bytes={reserved_bytes}, requested_peak_bytes={peak_bytes}, "
                    f"shortfall_bytes={self.safety + reserved_bytes + peak_bytes - free_bytes}")

        needed = self.safety + remaining + peak_bytes
        collection = None
        if free < needed:
            try:
                collection = self.collect(needed - free)
            except TimeoutError as failure:
                raise TimeoutError(f"{failure}; physical_gc=lock_busy, {capacity_facts(free, remaining)}") from failure
        reservation = uuid4().hex
        with self._control_lock(reservation):
            with self._transaction() as db:
                remaining = db.execute("SELECT COALESCE(SUM(remaining),0) FROM reservations").fetchone()[0]
                free = shutil.disk_usage(self.root).free
                if free < self.safety + remaining + peak_bytes:
                    gc_facts = "physical_gc=not_run"
                    if collection is not None:
                        gc_facts = (f"gc_released_bytes={collection['released_bytes']}, "
                                    f"gc_protected_assets_skipped={collection['protected_assets_skipped']}, "
                                    f"gc_failed_assets={len(collection['failures'])}")
                    raise OSError(f"insufficient physical capacity after cache collection; "
                                  f"{capacity_facts(free, remaining)}, {gc_facts}")
                db.execute("INSERT INTO reservations VALUES(?,?)", (reservation, peak_bytes))
                db.execute("INSERT INTO controls VALUES(?,?,?)", (reservation, "reservation", os.getpid()))
            self._active_control_ids.add(reservation)
            try:
                yield reservation
            finally:
                self._active_control_ids.discard(reservation)
                with self._transaction() as db:
                    bound = db.execute("""SELECT 1 FROM native_binding_controls c JOIN native_bindings b
                        ON b.id=c.binding_id WHERE c.control_id=? AND b.state='active'""", (reservation,)).fetchone()
                    if not bound:
                        db.execute("DELETE FROM reservations WHERE id=?", (reservation,))
                        db.execute("DELETE FROM controls WHERE id=?", (reservation,))

    def recover_controls(self) -> list[str]:
        """Release dead token holders; every external consumer must hold its own claim.

        No TTL or process ancestry inference is used. Rows without a matching
        control token remain protected for manual investigation.
        """
        self._reconcile_native_receipts()
        return self._recover_controls(None)

    def native_recovery_issues(self) -> list[dict[str, str]]:
        """Return exact native receipt failures retained during automatic recovery."""
        with self._db() as db:
            rows = db.execute("SELECT binding_id,receipt_path,reason FROM native_recovery_issues ORDER BY binding_id,receipt_path").fetchall()
        return [dict(binding_id=row[0], receipt_path=row[1], reason=row[2]) for row in rows]

    def _reconcile_native_receipts(self) -> None:
        """Inspect only each active binding's registered private work directory."""
        with self._db() as db:
            rows = db.execute("""SELECT b.id,e.work FROM native_bindings b
                JOIN run_execution e ON e.id=b.run_id WHERE b.state='active'""").fetchall()
        for binding_id, work_name in rows:
            directory = self.root / "work" / work_name
            if directory.parent != self.root / "work":
                continue
            try:
                _check_entry(directory)
                receipts = sorted(directory.glob("native-control-*.receipt.json"))
            except (OSError, ValueError):
                continue
            for receipt in receipts:
                try:
                    _check_entry(receipt)
                    content = json.loads(receipt.read_text(encoding="utf-8"))
                    if not isinstance(content, dict) or not isinstance(content.get("binding_id"), str):
                        raise ValueError("native receipt lacks its binding identity")
                    if content.get("binding_id") != binding_id:
                        continue
                    reconcile_native_receipt(self, receipt)
                except (OSError, ValueError, KeyError, TypeError, sqlite3.Error) as error:
                    with self._transaction() as db:
                        if db.execute("SELECT 1 FROM native_bindings WHERE id=? AND state='active'", (binding_id,)).fetchone():
                            db.execute("""INSERT INTO native_recovery_issues VALUES(?,?,?)
                                ON CONFLICT(binding_id,receipt_path) DO UPDATE SET reason=excluded.reason""",
                                (binding_id, str(receipt.relative_to(self.root)), str(error)))
                    continue
                with self._transaction() as db:
                    db.execute("DELETE FROM native_recovery_issues WHERE binding_id=? AND receipt_path=?",
                               (binding_id, str(receipt.relative_to(self.root))))

    def _recover_controls(self, selected: tuple[str, ...] | None) -> list[str]:
        with self._db() as db:
            controls = db.execute("SELECT id,kind FROM controls").fetchall()
        recovered = []
        for identity, kind in controls:
            if selected is not None and identity not in selected:
                continue
            token = self.root / "control" / (identity + ".lock")
            if not token.is_file() or kind not in {"claim", "reservation"}:
                continue
            try:
                with self._control_lock(identity):
                    with self._transaction() as db:
                        bound = db.execute("""SELECT 1 FROM native_binding_controls c JOIN native_bindings b
                            ON b.id=c.binding_id WHERE c.control_id=? AND b.state='active'""", (identity,)).fetchone()
                        if bound:
                            continue
                        if kind == "claim":
                            db.execute("DELETE FROM claims WHERE id=?", (identity,))
                        else:
                            db.execute("DELETE FROM reservations WHERE id=?", (identity,))
                        db.execute("DELETE FROM controls WHERE id=? AND kind=?", (identity, kind))
                    recovered.append(identity)
            except TimeoutError:
                continue
        return recovered

    def reservation_written(self, reservation: str, remaining_bytes: int) -> None:
        """Replace a reservation by its still-unwritten amount after payload growth."""
        if type(remaining_bytes) is not int or remaining_bytes < 0:
            raise ValueError("remaining_bytes must be a nonnegative integer")
        with self._transaction() as db:
            changed = db.execute("UPDATE reservations SET remaining=? WHERE id=? AND remaining>=?",
                                 (remaining_bytes, reservation, remaining_bytes)).rowcount
            if not changed:
                raise ValueError("unknown reservation or growth beyond original reservation")

    def _recover_run_payload(self, run_id: str, row, *, require_no_active: bool) -> bool:
        """Replay one registered run publication while the caller holds its guards."""
        relative, expected, work_name = row
        destination = self.root / relative
        source = self.root / 'work' / work_name
        if destination.exists() and source.exists():
            raise ValueError('ambiguous interrupted publication')
        payload = destination if destination.exists() else source
        records = _records(payload)
        if records != json.loads(expected):
            raise ValueError('interrupted publication payload is missing or modified')
        manifest = json.loads((payload / 'run_manifest.json').read_text(encoding='utf-8'))
        status = manifest.get('execution_status')
        if (manifest.get('schema_version') != 1 or manifest.get('run_id') != run_id
                or (status not in {'succeeded', 'failed', 'cancelled'} and not (status is None and not require_no_active))
                or manifest.get('files') != {key: value for key, value in records.items() if key != 'run_manifest.json'}):
            raise ValueError('interrupted run manifest differs')
        if require_no_active:
            with self._db() as db:
                if db.execute("SELECT 1 FROM native_bindings WHERE run_id=? AND state='active'", (run_id,)).fetchone():
                    raise ValueError('active native binding prevents run publication recovery')
        if payload == source:
            self._prepare_payload_parent(destination)
            os.replace(source, destination)
        with self._transaction() as db:
            if require_no_active and db.execute("SELECT 1 FROM native_bindings WHERE run_id=? AND state='active'", (run_id,)).fetchone():
                raise ValueError('active native binding prevents run publication recovery')
            changed = db.execute("""UPDATE runs SET state='ready' WHERE id=? AND state='publishing'
                AND path=? AND records=? AND work=?""", (run_id, relative, expected, work_name)).rowcount
            if changed and status is not None:
                db.execute("UPDATE run_execution SET status=?,reason=NULL WHERE id=? AND status='running'", (status, run_id))
        return bool(changed)

    def recover_run_publication(self, run_id: str) -> bool:
        """Recover exactly one stopped run, or verify an already ready run.

        The original writer token's OS lock proves it no longer holds the run;
        active native bindings and missing lock evidence fail closed. Existing
        failed/cancelled execution status and its reason are never overwritten.
        """
        with self._gc_guard():
            with self._db() as db:
                row = db.execute('''SELECT r.path,r.records,r.work,r.state,w.token FROM runs r
                    LEFT JOIN run_writers w ON w.run_id=r.id WHERE r.id=?''', (run_id,)).fetchone()
                active = db.execute("SELECT 1 FROM native_bindings WHERE run_id=? AND state='active'", (run_id,)).fetchone()
            if row is None:
                raise KeyError(run_id)
            if active:
                raise ValueError('active native binding prevents run publication recovery')
            relative, expected, work_name, state, token = row
            if state not in {'ready', 'publishing'}:
                raise ValueError('run publication state does not support recovery')
            if token is None and state == 'publishing':
                raise ValueError('run writer lock evidence is unavailable')
            if token is not None and not (self.root / 'control' / (token + '.lock')).is_file():
                raise ValueError('run writer lock evidence is unavailable')
            lock = self._control_lock(token) if token is not None else nullcontext()
            with lock:
                with self._db() as db:
                    current = db.execute('SELECT state FROM runs WHERE id=?', (run_id,)).fetchone()
                    active = db.execute("SELECT 1 FROM native_bindings WHERE run_id=? AND state='active'", (run_id,)).fetchone()
                if current is None or active:
                    raise ValueError('run publication changed or native binding is active')
                if current[0] == 'ready':
                    self.inspect_run(run_id)
                    recovered = False
                elif current[0] == 'publishing':
                    recovered = self._recover_run_payload(run_id, (relative, expected, work_name), require_no_active=True)
                else:
                    raise ValueError('run publication state changed')
                if token is not None:
                    with self._transaction() as db:
                        db.execute('''DELETE FROM run_writers WHERE run_id=? AND token=?
                            AND NOT EXISTS(SELECT 1 FROM native_bindings WHERE run_id=? AND state='active')''',
                            (run_id, token, run_id))
                return recovered

    def recover_publications(self) -> list[str]:
        """Resume interrupted publications after confirming their writers stopped.

        Caller must establish exclusive administrative access before recovery;
        elapsed time alone is not evidence that a writer or native child stopped.
        """
        recovered = []
        with self._gc_guard():
            with self._db() as db:
                assets = db.execute("SELECT id,path,records,work FROM assets WHERE state='publishing'").fetchall()
                runs = db.execute("SELECT id,path,records,work FROM runs WHERE state='publishing'").fetchall()
            for table, rows in (("assets", assets), ("runs", runs)):
                for identity, relative, expected, work_name in rows:
                    if table == "assets" and work_name.startswith("inplace:"):
                        # No persisted terminal proof: preserve the original path
                        # and partial evidence for explicit owner reconciliation.
                        continue
                    if table == 'runs':
                        if self._recover_run_payload(identity, (relative, expected, work_name), require_no_active=False):
                            recovered.append(identity)
                        continue
                    destination = self.root / relative
                    source = self.root / "work" / work_name
                    if destination.exists() and source.exists():
                        raise ValueError("ambiguous interrupted publication")
                    payload = destination if destination.exists() else source
                    if _records(payload) != json.loads(expected):
                        raise ValueError("interrupted publication payload is missing or modified")
                    if payload == source:
                        self._prepare_payload_parent(destination)
                        os.replace(source, destination)
                    with self._transaction() as db:
                        db.execute(f"UPDATE {table} SET state='ready' WHERE id=? AND state='publishing'", (identity,))
                    recovered.append(identity)
        return recovered
