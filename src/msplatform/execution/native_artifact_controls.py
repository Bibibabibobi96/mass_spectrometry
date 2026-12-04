"""Check existing host ownership and writer-completion evidence for Store controls.

This is not a scheduler or an alternate host ledger. Host state is read-only;
missing/unknown state is never evidence that a process has stopped.
"""
from __future__ import annotations

import json
import re
from contextlib import contextmanager
from pathlib import Path
import sqlite3
import time
from contextlib import closing
from contextvars import ContextVar
from typing import Any, Mapping

from msplatform.execution.owner import validate_writer_completion
from msplatform.execution.host_resource_scheduler import _same_creation_time


_SCOPE = ContextVar("native_artifact_scope", default=None)


@contextmanager
def protect_native_controls(store, *, run_id: str, claim_ids: tuple[str, ...],
                            reservation_ids: tuple[str, ...], work_directory: Path):
    """Associate an already held Store writer and controls with one native call chain."""
    token = _SCOPE.set({"store": store, "run_id": run_id, "claim_ids": claim_ids,
                        "reservation_ids": reservation_ids, "work_directory": Path(work_directory)})
    try:
        yield
    finally:
        _SCOPE.reset(token)


def current_native_artifact_scope():
    """Return this execution context's explicit Store controls, if any."""
    return _SCOPE.get()


@contextmanager
def protect_native_source_claims(store, claim_ids: tuple[str, ...]):
    """Add already-held source claims to the current native owner's binding."""
    if not claim_ids:
        yield
        return
    scope = current_native_artifact_scope()
    if scope is None or scope['store'] is not store:
        raise ValueError('native source claims require an active owner of the same Store')
    with protect_native_controls(store, run_id=scope['run_id'],
            claim_ids=(*scope['claim_ids'], *claim_ids),
            reservation_ids=scope['reservation_ids'], work_directory=scope['work_directory']):
        yield


def acquired_host_owner(path: Path, token: str) -> dict:
    """Read the one current acquired host owner; absence never proves release."""
    with closing(sqlite3.connect(Path(path).resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT document FROM state WHERE id=1").fetchone()
    state = json.loads(row[0]) if row else {}
    matches = [item for item in state.get("records", []) if item.get("token") == token and item.get("status") == "acquired"]
    if len(matches) != 1:
        raise ValueError("host token has no unique acquired owner")
    owner = matches[0]["owner"]
    validate_host_binding(path, token, owner)
    return owner


def validate_host_binding(path: Path, token: str, owner: Mapping[str, Any]) -> dict[str, Any]:
    """Verify the exact acquired scheduler token and its creation identity."""
    path = Path(path)
    if not path.is_absolute() or not path.is_file() or not isinstance(token, str) or not token:
        raise ValueError("an existing absolute host state and token are required")
    owner = dict(owner)
    if (set(owner) != {"pid", "started"} or type(owner["pid"]) is not int or owner["pid"] <= 0
            or not isinstance(owner["started"], str) or not owner["started"].isdecimal()):
        raise ValueError("host owner requires its PID and creation identity")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT document FROM state WHERE id=1").fetchone()
    if row is None:
        raise ValueError("host scheduler state is unavailable")
    state = json.loads(row[0])
    if state.get("schema_version") != 1 or not isinstance(state.get("records"), list):
        raise ValueError("host scheduler state differs")
    matches = [item for item in state["records"] if item.get("token") == token]
    if len(matches) != 1 or matches[0].get("status") != "acquired" or matches[0].get("owner") != owner:
        raise ValueError("host token is not acquired by the stated owner")
    info = path.stat()
    return {"host_state_path": str(path.resolve()), "host_owner": owner,
            "host_file_id": [info.st_dev, info.st_ino], "record": matches[0]}


def validate_host_worker(path: Path, token: str, owner: Mapping[str, Any],
                         process_id: int, started_at_utc_ticks: int) -> None:
    """Require this worker to be an exact registered host work root."""
    record = validate_host_binding(path, token, owner)["record"]
    roots = record.get("work_roots")
    if not isinstance(roots, list) or not any(
        type(item.get("pid")) is int and item["pid"] == process_id
        and isinstance(item.get("started"), str) and item["started"].isdecimal()
        and int(item["started"]) == started_at_utc_ticks for item in roots if isinstance(item, dict)
    ):
        raise ValueError("worker is not an exact registered host work root")


def validate_native_completion(binding: Mapping[str, Any], completion: Mapping[str, Any]) -> None:
    """Validate exact operation, worker identity and owned host release receipt."""
    operation_id = binding["operation_id"]
    operations = completion.get("operations")
    releases = completion.get("resource_releases")
    if not isinstance(operations, list) or len(operations) != 1 or not isinstance(releases, list) or len(releases) != 1:
        raise ValueError("one exact native operation and release are required")
    validate_writer_completion(writers_stopped=completion.get("writers_stopped") is True,
        expected_operation_ids=(operation_id,), operations=operations, resource_releases=releases)
    observation = operations[0]["observation"]
    release = releases[0]["completion_receipt"]["host_release"]
    if (operations[0]["operation_id"] != operation_id or release["token"] != binding["host_token"]
            or observation["process_id"] != binding["worker_pid"]
            or not _same_creation_time(str(observation["process_started_at_utc_ticks"]), str(binding["worker_started"]))):
        raise ValueError(f"native completion does not match the bound operation, token and worker: "
                         f"operation={operation_id} expected=({binding['worker_pid']},{binding['worker_started']}) "
                         f"observed=({observation['process_id']},{observation['process_started_at_utc_ticks']})")
    _validate_released_host(binding)


def validate_native_group_completion(*, host_token, host_state_path, host_file_id, members, attempts, completion):
    """Validate the complete recorded group attempt set and its released host."""
    operations, not_started, releases = (completion.get(name) for name in
                                          ("operations", "not_started", "resource_releases"))
    if not isinstance(operations, list) or not operations or not isinstance(not_started, list) or not isinstance(releases, list):
        raise ValueError("group completion requires actual started operations and release")
    by_attempt = {(name, attempt): (pid, birth) for name, attempt, pid, birth in attempts}
    expected = {item[0] for item in members}
    keys = [(item.get("operation_id"), item.get("attempt")) for item in operations]
    started = {item[0] for item in keys}
    if (len(keys) != len(set(keys)) or set(keys) != set(by_attempt)
            or len(not_started) != len(set(not_started)) or started & set(not_started)
            or started | set(not_started) != expected):
        raise ValueError("group completion does not cover its exact declared attempts")
    for operation in operations:
        worker = by_attempt[(operation["operation_id"], operation["attempt"])]
        binding = {"host_token": host_token, "operation_id": operation["operation_id"],
                   "worker_pid": worker[0], "worker_started": worker[1],
                   "host_state_path": host_state_path, "host_file_id": host_file_id}
        validate_native_completion(binding, {"writers_stopped": completion.get("writers_stopped"),
            "operations": [operation], "resource_releases": releases})
    if any(item[0] in not_started and item[1:] != (None, None) for item in members):
        raise ValueError("registered group worker cannot be declared not started")


def _validate_released_host(binding: Mapping[str, Any]) -> None:
    path = Path(binding["host_state_path"])
    if not path.is_file():
        raise ValueError("host state is unavailable; completion cannot be reconciled")
    info = path.stat()
    if [info.st_dev, info.st_ino] != binding["host_file_id"]:
        raise ValueError("host state identity changed; completion cannot be reconciled")
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        row = db.execute("SELECT document FROM state WHERE id=1").fetchone()
    state = json.loads(row[0]) if row else None
    if (not isinstance(state, dict) or state.get("schema_version") != 1
            or not isinstance(state.get("records"), list)):
        raise ValueError("host state is unavailable; completion cannot be reconciled")
    if any(item.get("token") == binding["host_token"] for item in state["records"]):
        raise ValueError("host token remains present; its work may still be live")


def validate_job_requirement(requirement: Mapping[str, Any]) -> None:
    if (not isinstance(requirement, dict) or set(requirement) != {"schema_version", "kind", "nonce"}
            or type(requirement["schema_version"]) is not int or requirement["schema_version"] != 1
            or requirement["kind"] != "windows_job_v1" or not isinstance(requirement["nonce"], str)
            or re.fullmatch(r"[0-9a-f]{32}", requirement["nonce"]) is None):
        raise ValueError("native Job requirement differs")


def validate_native_job_receipt(store, binding_id: str, native: Mapping[str, Any], *, not_started=False) -> bool:
    """Validate required Job proof, without changing legacy bindings."""
    with store._db() as db:
        req = db.execute("SELECT document FROM native_job_requirements WHERE binding_id=?", (binding_id,)).fetchone()
        row = db.execute("SELECT worker_pid,worker_started FROM native_bindings WHERE id=?", (binding_id,)).fetchone()
    if row is None:
        raise KeyError(binding_id)
    if req is None:
        return False
    requirement = json.loads(req[0])
    validate_job_requirement(requirement)
    observation = native.get("observation")
    if not_started:
        error = native.get("error")
        job = error.get("data", {}).get("job") if isinstance(error, dict) and isinstance(error.get("data"), dict) else None
    else:
        job = observation.get("job") if isinstance(observation, dict) else None
    fields = {"schema_version", "kind", "nonce", "binding_id", "state", "active_processes", "process_id", "started_at_utc_ticks", "root_exit_code"}
    if (not isinstance(job, dict) or set(job) != fields or type(job["schema_version"]) is not int
            or job["schema_version"] != 1 or job["kind"] != requirement["kind"]
            or job["nonce"] != requirement["nonce"] or job["binding_id"] != binding_id
            or type(job["active_processes"]) is not int or job["active_processes"] != 0):
        raise ValueError("native Job proof differs")
    if not_started:
        if job["state"] != "not_created" or row != (None, None) or any(job[k] is not None for k in ("process_id", "started_at_utc_ticks", "root_exit_code")):
            raise ValueError("native Job not-created proof differs")
    else:
        if (job["state"] not in {"resumed_drained", "created_suspended_drained"}
                or type(job["process_id"]) is not int or job["process_id"] <= 0
                or type(job["started_at_utc_ticks"]) is not int or job["started_at_utc_ticks"] <= 0
                or type(job["root_exit_code"]) is not int or job["process_id"] != row[0]
                or row[1] is None or not _same_creation_time(str(job["started_at_utc_ticks"]), str(row[1]))):
            raise ValueError("native Job worker or drain proof differs")
        pid = observation.get("root_process_id", observation.get("process_id"))
        started = observation.get("root_process_started_at_utc_ticks", observation.get("process_started_at_utc_ticks"))
        code = observation.get("exit_code", observation.get("returncode"))
        if pid != job["process_id"] or started is None or not _same_creation_time(str(started), str(job["started_at_utc_ticks"])) or code != job["root_exit_code"]:
            raise ValueError("native Job observation differs")
    return True


def reconcile_native_receipt(store, receipt_path: Path) -> bool:
    """Reconcile the original owner's durable receipt after a controller exits."""
    path = Path(receipt_path).absolute()
    if not path.name.endswith(".receipt.json"):
        raise ValueError("native receipt role differs")
    prefix = str(path)[:-len(".receipt.json")]
    receipt = json.loads(path.read_text(encoding="utf-8"))
    host = json.loads(Path(prefix + ".host.json").read_text(encoding="utf-8"))
    ack = json.loads(Path(prefix + ".ack.json").read_text(encoding="utf-8"))
    nonce, binding_id = receipt.get("nonce"), receipt.get("binding_id")
    if (not isinstance(nonce, str) or not nonce or ack.get("nonce") != nonce
            or host.get("nonce") != nonce or ack.get("binding_id") != binding_id):
        raise ValueError("native registration and release receipts differ")
    with store._db() as db:
        row = db.execute("""SELECT b.run_id,b.host_token,b.operation_id,b.worker_pid,b.worker_started,
            b.host_state_path,b.host_file_id,e.work FROM native_bindings b
            JOIN run_execution e ON e.id=b.run_id WHERE b.id=?""", (binding_id,)).fetchone()
    if row is None or path.parent != store.root / "work" / row[7] or host.get("token") != row[1]:
        raise ValueError("native receipt is not bound to this run and host")
    native = receipt.get("receipt")
    if not isinstance(native, dict):
        raise ValueError("native owner completion is unavailable")
    if "not_started" in receipt:
        proof = receipt["not_started"]
        release = native.get("host_release")
        error = native.get("error")
        if (proof != {"operation_id": row[2], "reason": "os_start_failed"}
                or row[2] == "group" or row[3:5] != (None, None)
                or native.get("observation") is not None or not isinstance(error, dict)
                or not isinstance(error.get("message"), str) or not error["message"]
                or not isinstance(release, dict) or release.get("inherited") is not False
                or release.get("token") != row[1] or release.get("error") is not None
                or release.get("result") != {"status": "released", "token": row[1]}
                or Path(prefix + ".worker.json").exists()):
            raise ValueError("native not-started proof differs")
        _validate_released_host(dict(host_token=row[1], host_state_path=row[5], host_file_id=json.loads(row[6])))
        return store._complete_native_not_started(binding_id, receipt=receipt)
    worker = json.loads(Path(prefix + ".worker.json").read_text(encoding="utf-8"))
    if worker.get("nonce") != nonce or worker.get("binding_id") != binding_id:
        raise ValueError("native registration identity differs")
    with store._db() as db:
        is_group = db.execute("SELECT 1 FROM native_group_workers WHERE binding_id=? LIMIT 1",
                              (binding_id,)).fetchone() is not None
    if is_group:
        return _reconcile_group(store, binding_id, row, worker, native)
    if not isinstance(native.get("observation"), dict):
        raise ValueError("native owner completion is unavailable")
    job_verified = validate_native_job_receipt(store, binding_id, native)
    if native.get("error") is not None and not job_verified:
        raise ValueError("native owner completion is unavailable")
    observation = native["observation"]
    completion = {"writers_stopped": True, "operations": [{"operation_id": row[2], "resource_release_id": "host",
        "observation": {"exit_confirmed": True, "returncode": observation["exit_code"],
                        "process_id": observation["root_process_id"],
                        "process_started_at_utc_ticks": observation["root_process_started_at_utc_ticks"],
                        **({"job": observation["job"]} if job_verified else {})}}],
        "resource_releases": [{"release_id": "host", "completion_receipt": {"host_release": native["host_release"]}}]}
    if worker.get("registration") not in {"registered", "quick_exit"}:
        raise ValueError("native registration status differs")
    process_id, started = worker.get("process_id"), worker.get("started_at_utc_ticks")
    binding = {"host_token": row[1], "operation_id": row[2], "worker_pid": process_id,
               "worker_started": started, "host_state_path": row[5], "host_file_id": json.loads(row[6])}
    validate_native_completion(binding, completion)
    with store._transaction() as db:
        current = db.execute("SELECT worker_pid,worker_started,state FROM native_bindings WHERE id=?", (binding_id,)).fetchone()
        if current[2] == "complete":
            return False
        if current[:2] == (None, None):
            db.execute("UPDATE native_bindings SET worker_pid=?,worker_started=? WHERE id=? AND state='active'",
                       (process_id, started, binding_id))
        elif current[:2] != (process_id, started):
            raise ValueError("native registration identity differs from Store")
    return store.complete_native_controls(binding_id, completion=completion)


def _reconcile_group(store, binding_id: str, row, worker: dict, native: dict) -> bool:
    """Reconcile each original process attempt against its drained owner receipt."""
    registrations, observations, pending, attempts = (worker.get("workers"), native.get("observations"),
                                                       native.get("not_started"), native.get("attempts"))
    if not isinstance(registrations, list) or not isinstance(observations, dict) or not isinstance(pending, list) or not isinstance(attempts, list):
        raise ValueError("native group receipt lacks its exact attempt set")
    # A pre-attempt receipt can prove only one registered execution per operation.
    legacy = all("attempt" not in item for item in registrations + attempts)
    if legacy:
        if len({item.get("operation_id") for item in registrations}) != len(registrations):
            raise ValueError("legacy group receipt cannot prove repeated attempts")
        registrations = [dict(item, attempt=1) for item in registrations]
        attempts = [dict(item, attempt=1) for item in attempts]
    def registration_key(item):
        name, ordinal, pid, birth = (item.get(key) for key in
                                     ("operation_id", "attempt", "process_id", "started_at_utc_ticks"))
        if not isinstance(name, str) or not name or any(type(value) is not int or value <= 0 for value in (ordinal, pid, birth)):
            raise ValueError("native group attempt identity differs")
        if item.get("registration") not in {"registered", "quick_exit"}:
            raise ValueError("native group registration status differs")
        return name, ordinal, pid, birth
    registered = [registration_key(item) for item in registrations]
    if len(registered) != len(set(registered)) or len({(r[0], r[1]) for r in registered}) != len(registered):
        raise ValueError("native group attempt registrations are duplicated")
    for name in {item[0] for item in registered}:
        ordinals = sorted(item[1] for item in registered if item[0] == name)
        if ordinals != list(range(1, len(ordinals) + 1)):
            raise ValueError("native group attempt sequence is incomplete")
    with store._db() as db:
        members = db.execute("SELECT operation_id,worker_pid,worker_started FROM native_group_workers WHERE binding_id=?",
                             (binding_id,)).fetchall()
        recorded = db.execute("SELECT operation_id,attempt,worker_pid,worker_started FROM native_group_attempts WHERE binding_id=?",
                              (binding_id,)).fetchall()
    declared = {item[0] for item in members}
    for name, pid, birth in members:
        if pid is not None:
            first = [item for item in registered if item[:2] == (name, 1)]
            if len(first) != 1 or first[0][2] != pid or not _same_creation_time(str(first[0][3]), str(birth)):
                raise ValueError("native group first attempt differs from Store")
    if (set(observations) | set(pending) != declared or set(observations) & set(pending)
            or {item[0] for item in registered} != set(observations)
            or not set(recorded).issubset(set(registered))):
        raise ValueError("native group receipt does not cover its declared operations and recorded attempts")
    release = [{"release_id": "host", "completion_receipt": {"host_release": native["host_release"]}}]
    operations, drained = [], []
    for item in attempts:
        observation = item["observation"]
        name, ordinal = item["operation_id"], item["attempt"]
        matches = [identity for identity in registered if identity[:2] == (name, ordinal)]
        if len(matches) != 1:
            raise ValueError("drained native group attempt is not registered")
        identity = matches[0]
        binding = {"host_token": row[1], "operation_id": name, "worker_pid": identity[2],
                   "worker_started": identity[3], "host_state_path": row[5], "host_file_id": json.loads(row[6])}
        operation = {"operation_id": name, "attempt": ordinal, "resource_release_id": "host", "observation": {
            "exit_confirmed": True, "returncode": observation["exit_code"],
            "process_id": observation["root_process_id"],
            "process_started_at_utc_ticks": observation["root_process_started_at_utc_ticks"]}}
        validate_native_completion(binding, {"writers_stopped": True, "operations": [operation], "resource_releases": release})
        operations.append(operation)
        drained.append(identity)
    if len(drained) != len(set(drained)) or set(drained) != set(registered):
        raise ValueError("native group attempt drain set differs")
    for name, observation in observations.items():
        if not any(item["operation_id"] == name and item["observation"]["process_id"] == observation["root_process_id"] and
                   item["observation"]["returncode"] == observation["exit_code"] and
                   _same_creation_time(str(item["observation"]["process_started_at_utc_ticks"]),
                                       str(observation["root_process_started_at_utc_ticks"]))
                   for item in operations):
            raise ValueError("native final group observation is not a drained attempt")
    with store._transaction() as db:
        for name, ordinal, pid, birth in registered:
            existing = db.execute("SELECT worker_pid,worker_started FROM native_group_attempts WHERE binding_id=? AND operation_id=? AND attempt=?",
                                  (binding_id, name, ordinal)).fetchone()
            if existing is None:
                db.execute("INSERT INTO native_group_attempts VALUES(?,?,?,?,?)", (binding_id, name, ordinal, pid, birth))
            elif existing != (pid, birth):
                raise ValueError("native group registration differs from Store")
            db.execute("UPDATE native_group_workers SET worker_pid=?,worker_started=? WHERE binding_id=? AND operation_id=? AND worker_pid IS NULL",
                       (pid, birth, binding_id, name))
    return store.complete_native_group_controls(binding_id, completion={"writers_stopped": True,
        "operations": operations, "not_started": pending, "resource_releases": release})


def require_active_store_worker(store_root: Path, store_run_id: str, operation_id: str,
        process_id: int, started: int | None = None, *, label: str) -> dict:
    """Read the existing exact Store/host writer registration; never acquire a grant."""
    database = Path(store_root).resolve(strict=True) / 'catalog.sqlite'
    row = None
    # Common process_owner records the worker before acknowledging launch. Allow
    # only that bounded initial registration handoff, never native work meanwhile.
    deadline = time.monotonic() + 5.0
    while row is None:
        with closing(sqlite3.connect(database.as_uri() + '?mode=ro', uri=True)) as db:
            rows = db.execute('''SELECT host_state_path,host_token,host_owner,worker_started
                FROM native_bindings WHERE run_id=? AND operation_id=? AND worker_pid=?
                AND state='active' ''',
                (store_run_id, operation_id, process_id)).fetchall()
        if len(rows) > 1:
            raise ValueError('ambiguous '+label+' active worker')
        row = rows[0] if rows else None
        if row is None:
            if time.monotonic() >= deadline:
                raise ValueError(label+' has no exact active Store worker')
            time.sleep(.03)
    state, token, owner, birth = row
    if started is not None and not _same_creation_time(str(birth),str(started)):
        raise ValueError(label+' worker creation identity differs')
    host=validate_host_binding(Path(state),token,json.loads(owner))['record']
    validate_host_worker(Path(state), token, json.loads(owner), process_id, birth)
    return host
