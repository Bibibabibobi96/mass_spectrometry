"""Atomic host-stage admission; SQLite reservations survive client crashes.

The PowerShell adapter supplies a fresh host/process snapshot. Budgets are
admission promises, not OS limits. No process is killed by this scheduler.
Only process death with matching creation identity releases a crashed grant;
an unresponsive but living process remains reserved.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from contextlib import closing
import copy
import json
import math
from pathlib import Path
import sqlite3
import sys
import uuid
from typing import Any


class StaleSnapshotError(ValueError):
    """The client must recollect telemetry; this transaction changed no state."""


class ReservedIdentityUnavailable(StaleSnapshotError):
    """A reserved identity needs a bounded fresh observation; no state changed."""

    def __init__(self, message: str, pids: set[int]) -> None:
        super().__init__(message)
        self.pids = sorted(pids)

def load_policy(path: Path) -> dict[str, Any]:
    """Read an explicitly supplied policy; no checkout or host default is searched."""
    return json.loads(Path(path).read_text("utf-8"))


def validate_budget(budget: dict[str, Any]) -> dict[str, Any]:
    """Validate v1 budgets; the additive heavy_stage flag defaults to false."""
    fields = {"schema_version", "cpu_cores", "memory_bytes", "io_slots",
              "exclusive_resources", "unknown_peak"}
    if set(budget) - {"heavy_stage"} != fields or budget["schema_version"] != 1:
        raise ValueError("resource budget must contain exactly the version 1 fields")
    for key in ("cpu_cores", "memory_bytes", "io_slots"):
        value = budget[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"{key} must be a finite nonnegative number")
        if key != "cpu_cores" and not isinstance(value, int):
            raise ValueError(f"{key} must be an integer")
    resources = budget["exclusive_resources"]
    if not isinstance(resources, list) or any(not isinstance(x, str) or not x.strip() for x in resources):
        raise ValueError("exclusive_resources must contain nonempty names")
    if len(resources) != len(set(resources)) or not isinstance(budget["unknown_peak"], bool):
        raise ValueError("duplicate resource names or non-boolean unknown_peak")
    if not isinstance(budget.get("heavy_stage", False), bool):
        raise ValueError("heavy_stage must be boolean")
    return {**budget, "heavy_stage": budget.get("heavy_stage", False)}


def _is_heavy(budget: dict[str, Any]) -> bool:
    return budget.get("heavy_stage", False)


def _identity(process: dict[str, Any]) -> tuple[int, str]:
    return int(process["pid"]), str(process["started"])


def _same_creation_time(left: str, right: str) -> bool:
    """Match CIM microseconds to native 100-ns .NET ticks, never a reused PID."""
    if left == right:
        return True
    # Win32_Process.CreationDate loses the final .NET tick digit. Only one
    # microsecond-quantized observation may match a native sub-microsecond one,
    # as in the adapter's Wait-HostResourceProcessCompletion identity check.
    return (left.isdecimal() and right.isdecimal()
            and (int(left) % 10 == 0 or int(right) % 10 == 0)
            and abs(int(left) - int(right)) < 10)


def _same_process(left: dict[str, Any], right: dict[str, Any]) -> bool:
    return int(left["pid"]) == int(right["pid"]) and _same_creation_time(
        str(left["started"]), str(right["started"]))


def _definitely_exited_process_ids(snapshot: dict[str, Any], processes: dict[int, dict[str, Any]]) -> set[int]:
    """Return identities the adapter proved absent after its failed metadata read."""
    values = snapshot.get("definitely_exited_process_ids", [])
    if not isinstance(values, list) or any(isinstance(pid, bool) or not isinstance(pid, int) or pid <= 0 for pid in values):
        raise ValueError("invalid definitely exited process identity observation")
    exited = set(values)
    if len(exited) != len(values) or exited.intersection(processes):
        raise ValueError("definitely exited process identity conflicts with a live process observation")
    return exited


def _completed_work_identities(
    request: dict[str, Any], record: dict[str, Any] | None, processes: dict[int, dict[str, Any]]
) -> set[tuple[int, str]]:
    """Validate owner-supplied synchronous-wait evidence for one release.

    This is intentionally narrower than a process snapshot: the original,
    still-live lease owner may attest only to exact work roots that it already
    registered and synchronously waited for through the host adapter.
    """
    values = request.get("completed_work_processes", [])
    if request["operation"] != "release":
        if values:
            raise ValueError("completion evidence is valid only for release")
        return set()
    if not isinstance(values, list):
        raise ValueError("invalid completed work-process evidence")
    if not values:
        return set()
    if record is None or record["status"] != "acquired":
        raise ValueError("completion evidence requires an acquired reservation")
    owner = request.get("owner")
    if not _same_process(owner, record["owner"]) or not _same_process(owner, processes.get(int(owner["pid"]), {"pid": 0, "started": ""})):
        raise ValueError("completion evidence requires the live reservation owner")
    registered = {_identity(process) for process in record["work_roots"]}
    completed: set[tuple[int, str]] = set()
    for value in values:
        if not isinstance(value, dict) or set(value) != {"pid", "started"}:
            raise ValueError("completed work-process evidence must name one exact identity")
        pid, started = _identity(value)
        if pid <= 0 or not started or (pid, started) not in registered:
            raise ValueError("completion evidence is not an exact registered work process")
        if (pid, started) in completed:
            raise ValueError("completion evidence repeats a work process")
        completed.add((pid, started))
    return completed


def _uncompleted_process_ids(
    processes: Iterable[dict[str, Any]], completed: set[tuple[int, str]],
) -> set[int]:
    """Completion covers only the registered creation identity, never the PID alone."""
    return {pid for pid, started in map(_identity, processes)
            if not any(pid == ended_pid and _same_creation_time(started, ended_at)
                       for ended_pid, ended_at in completed)}


def _processes(snapshot: dict[str, Any]) -> dict[int, dict[str, Any]]:
    if snapshot.get("complete") is not True:
        raise ValueError("host process snapshot is incomplete; admission is closed")
    for key in ("observed_at_ticks", "logical_processors", "total_memory_bytes", "available_memory_bytes", "cpu_percent"):
        value = snapshot.get(key)
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
            raise ValueError(f"invalid or unavailable host telemetry: {key}")
    if snapshot["observed_at_ticks"] <= 0 or snapshot["logical_processors"] < 1 or snapshot["cpu_percent"] > 100:
        raise ValueError("invalid host observation time, processor count, or CPU percentage")
    if snapshot["available_memory_bytes"] > snapshot["total_memory_bytes"] or not isinstance(snapshot.get("io_pressure"), bool):
        raise ValueError("invalid available memory or I/O observation")
    for process in snapshot["processes"]:
        memory = process.get("memory_bytes")
        if isinstance(memory, bool) or not isinstance(memory, int) or memory < 0:
            raise ValueError("invalid process managed memory observation")
    return {int(p["pid"]): p for p in snapshot["processes"]}


def _live_descendants(roots: set[tuple[int, str]], processes: dict[int, dict[str, Any]]) -> set[int]:
    """Follow every retained creation identity, including older reused parents."""
    live = {pid for pid, started in roots if pid in processes and _same_creation_time(str(processes[pid]["started"]), started)}
    parent_births: dict[int, set[str]] = {}
    for pid, started in roots:
        parent_births.setdefault(pid, set()).add(started)
    changed = True
    while changed:
        changed = False
        for pid, process in processes.items():
            parent = int(process.get("parent_pid", 0))
            if pid in live or parent not in parent_births:
                continue
            started = str(process["started"])
            observed_parent = processes.get(parent)
            # A current parent's new child and a still-live child of an older
            # parent identity can coexist. A PID alone must never choose one.
            if not any(started >= birth and (
                observed_parent is None
                or _same_creation_time(str(observed_parent["started"]), birth)
                or started < str(observed_parent["started"])
            ) for birth in parent_births[parent]):
                continue
            live.add(pid)
            parent_births.setdefault(pid, set()).add(started)
            changed = True
    return live


def _refresh(record: dict[str, Any], processes: dict[int, dict[str, Any]]) -> bool:
    """Retain observed descendants, including descendants of an exited owner."""
    roots = {_identity(p) for p in record["processes"]}
    live = _live_descendants(roots, processes)
    # A snapshot can supply the native 100-ns creation tick for a process
    # already recorded with CIM's microsecond tick.  They are one identity
    # under _same_creation_time, so replace the older spelling with the
    # observed one instead of retaining two (pid, started) tuples.
    normalized_roots = set(roots)
    for pid in live:
        observed_started = str(processes[pid]["started"])
        matching = {(root_pid, root_started) for root_pid, root_started in normalized_roots
                    if root_pid == pid and _same_creation_time(root_started, observed_started)}
        if matching:
            normalized_roots.difference_update(matching)
        normalized_roots.add((pid, observed_started))
    record["processes"] = [{"pid": pid, "started": started} for pid, started in sorted(
        normalized_roots)]
    record["resident_bytes"] = sum(int(processes[pid].get("memory_bytes", 0)) for pid in live)
    record["live_process_ids"] = sorted(live)
    # Console hosts stay in identity and managed-memory accounting. Only a
    # verified system image, classified by the OS adapter, is not stage work.
    record["console_host_process_ids"] = sorted(
        pid for pid in live if processes[pid].get("is_system_console_host") is True)
    # A reservation's owner creates short-lived control clients (the atomic
    # scheduler itself, manifest verifiers, and similar helpers).  They are
    # descendants for telemetry, but they do not own a solver stage.  Only a
    # process explicitly registered by the workflow, and descendants it
    # creates, may hold a stage boundary open.
    work_roots = {_identity(p) for p in record.setdefault("work_roots", [])}
    work_live = _live_descendants(work_roots, processes)
    record["live_work_process_ids"] = sorted(work_live)
    if record.get("reason") == "owner_released_descendants_still_live":
        # A completed release may initially lack the console's image identity.
        # Once a fresh snapshot proves only system consoles remain, no work
        # owns the former stage peak; their RAM remains in OS telemetry.
        return bool(live.difference(record["console_host_process_ids"]))
    return bool(live)


def _reserved(record: dict[str, Any]) -> int:
    peak = int(record["budget"]["memory_bytes"]) if record["status"] == "acquired" else 0
    return max(peak, int(record["retained_bytes"]), int(record.get("resident_bytes", 0)))


def _reason(candidate: dict[str, Any], records: list[dict[str, Any]], snapshot: dict[str, Any], policy: dict[str, Any]) -> str:
    active = [r for r in records if r is not candidate and r["status"] == "acquired"]
    parked = [r for r in records if r is not candidate and r["status"] != "acquired" and _reserved(r)]
    budget = candidate["budget"]
    cpu_observation_only = candidate["role"] == "GATE" and not _is_heavy(budget)
    if _is_heavy(budget) and any(_is_heavy(r["budget"]) for r in active):
        return "heavy_stage_active"
    exclusive = set(budget["exclusive_resources"])
    if any(exclusive.intersection(r["budget"]["exclusive_resources"]) for r in active):
        return "exclusive_resource_in_use"
    if snapshot.get("cpu_percent") is None or snapshot.get("available_memory_bytes") is None:
        return "telemetry_unavailable"
    if not cpu_observation_only and snapshot["cpu_percent"] >= policy["cpu_admission_percent"]:
        return "cpu_pressure"
    if not cpu_observation_only and not _is_heavy(budget) and snapshot["cpu_percent"] + 100 * budget["cpu_cores"] / snapshot["logical_processors"] > policy["cpu_admission_percent"]:
        return "cpu_headroom"
    if snapshot["available_memory_bytes"] < policy["memory_admission_reserve_bytes"]:
        return "memory_pressure"
    reserved_cpu = sum(r["budget"]["cpu_cores"] for r in active
                       if r["role"] != "GATE" or _is_heavy(r["budget"]))
    if not cpu_observation_only and reserved_cpu + budget["cpu_cores"] > snapshot["logical_processors"]:
        return "cpu_budget_full"
    if policy["io_slots"] > 0 and sum(r["budget"]["io_slots"] for r in active) + budget["io_slots"] > policy["io_slots"]:
        return "io_budget_full"
    if budget["io_slots"] and snapshot.get("io_pressure", True):
        return "io_pressure"
    others = active + parked
    candidate_peak = max(budget["memory_bytes"], candidate["retained_bytes"], candidate.get("resident_bytes", 0))
    total = sum(_reserved(r) for r in others) + candidate_peak
    # Do not double-count resident RAM already absent from available physical
    # memory. Reserve the not-yet-resident remainder of EVERY active promise.
    headroom = sum(max(0, _reserved(r) - r.get("resident_bytes", 0)) for r in others)
    headroom += max(0, candidate_peak - candidate.get("resident_bytes", 0))
    if total > snapshot["total_memory_bytes"] - policy["memory_admission_reserve_bytes"] or headroom > snapshot["available_memory_bytes"] - policy["memory_admission_reserve_bytes"]:
        return "memory_budget_full"
    return ""


def _admit(records: list[dict[str, Any]], snapshot: dict[str, Any], policy: dict[str, Any]) -> None:
    blocked: list[dict[str, Any]] = []
    barred: list[dict[str, Any]] = []
    for record in sorted((r for r in records if r["status"] == "waiting"), key=lambda r: r["sequence"]):
        heavy = _is_heavy(record["budget"])
        cpu_observation_only = record["role"] == "GATE" and not heavy
        if any(_is_heavy(older["budget"]) == heavy and not (
            cpu_observation_only and older["reason"] in {"cpu_pressure", "cpu_headroom", "cpu_budget_full"}
        ) for older in barred):
            record["reason"] = "same_class_queue_barrier"
            continue
        reason = _reason(record, records, snapshot, policy)
        if reason:
            record["reason"] = reason
            blocked.append(record)
            if record["bypasses"] >= policy["maximum_queue_bypasses"]:
                barred.append(record)
            continue
        record["status"] = "acquired"
        record["reason"] = ""
        record["cpu_percent_at_admission"] = snapshot["cpu_percent"]
        record["logical_processors_at_admission"] = snapshot["logical_processors"]
        for older in blocked:
            if _is_heavy(older["budget"]) == heavy:
                older["bypasses"] += 1
                if older["bypasses"] == policy["maximum_queue_bypasses"]:
                    barred.append(older)


def _release_stale_snapshot(state: dict[str, Any], request: dict[str, Any], snapshot: dict[str, Any],
                            processes: dict[int, dict[str, Any]]) -> dict[str, Any]:
    """Release only an owner proven child-free by both observations; never admit."""
    token = request.get("token")
    record = next((item for item in state["records"] if item["token"] == token), None)
    completed = _completed_work_identities(request, record, processes)
    if record is None:
        return {"status": "released", "token": token}
    owner = request.get("owner")
    if not isinstance(owner, dict) or not _same_process(owner, record["owner"]):
        raise ValueError("stale release requires the reservation owner creation identity")
    unknown = set(snapshot.get("unknown_process_ids", [])) - _definitely_exited_process_ids(snapshot, processes)
    unavailable = unknown.intersection(_uncompleted_process_ids(record["processes"], completed))
    if unavailable:
        raise ReservedIdentityUnavailable(
            "a reserved process creation identity is unavailable; reservations are unchanged; "
            f"unavailable_pids={sorted(unavailable)} reservation_token={record['token']} "
            f"owner_pid={record['owner']['pid']} role={record['role']} stage={record['stage']}",
            unavailable)
    if not _same_process(owner, processes.get(int(owner["pid"]), {"pid": 0, "started": ""})):
        raise ValueError("stale release requires the live reservation owner creation identity")
    observed = copy.deepcopy(record)
    _refresh(observed, processes)
    # The committed observation retains all known identities per PID. If a live
    # PID has another possible identity, require recollection. The supplied
    # snapshot identifies each currently observed live process directly.
    for observation, identities in ((record, record["processes"]), (observed, processes.values())):
        children = set(observation["live_process_ids"]) - set(observation["console_host_process_ids"]) - {int(owner["pid"])}
        active_children = (process for process in identities if int(process["pid"]) in children)
        if _uncompleted_process_ids(active_children, completed):
            raise StaleSnapshotError("a release observation retains live descendants; recollect before release")
    state["records"].remove(record)
    return {"status": "released", "token": token}


def transact(path: Path, request: dict[str, Any], snapshot: dict[str, Any], policy: dict[str, Any] | None = None) -> dict[str, Any]:
    """Apply one atomic operation; errors roll back, never erase other grants."""
    if policy is None:
        raise ValueError("host transaction requires an explicit policy")
    processes = _processes(snapshot)
    path.parent.mkdir(parents=True, exist_ok=True)
    with closing(sqlite3.connect(path, timeout=30)) as connection, connection:
        connection.execute("BEGIN IMMEDIATE")
        connection.execute("CREATE TABLE IF NOT EXISTS state (id INTEGER PRIMARY KEY, document TEXT NOT NULL)")
        row = connection.execute("SELECT document FROM state WHERE id=1").fetchone()
        state = json.loads(row[0]) if row else {"schema_version": 1, "sequence": 0, "records": []}
        if state["schema_version"] != 1:
            raise ValueError("unsupported scheduler state; refusing to reset live reservations")
        if snapshot["observed_at_ticks"] <= state.get("observed_at_ticks", 0):
            if request["operation"] != "release":
                raise StaleSnapshotError("telemetry predates the last committed observation; recollect before retry")
            result = _release_stale_snapshot(state, request, snapshot, processes)
        else:
            result = _apply(state, request, snapshot, processes, policy)
            state["observed_at_ticks"] = snapshot["observed_at_ticks"]
        connection.execute("INSERT OR REPLACE INTO state VALUES (1, ?)", (json.dumps(state),))
        return result


def _validate_capacity(budget: dict[str, Any], snapshot: dict[str, Any], policy: dict[str, Any], *, cpu_observation_only: bool = False) -> dict[str, Any]:
    budget = validate_budget(budget)
    if (not cpu_observation_only and budget["cpu_cores"] > snapshot["logical_processors"]) or (
        policy["io_slots"] > 0 and budget["io_slots"] > policy["io_slots"]
    ):
        raise ValueError("request exceeds configured host CPU or I/O capacity")
    if not cpu_observation_only and not _is_heavy(budget) and 100 * budget["cpu_cores"] / snapshot["logical_processors"] > policy["cpu_admission_percent"]:
        raise ValueError("light request exceeds the CPU admission ceiling even on an idle host")
    if budget["memory_bytes"] > snapshot["total_memory_bytes"] - policy["memory_admission_reserve_bytes"]:
        raise ValueError("request exceeds host memory capacity")
    return budget


def _apply(state: dict[str, Any], request: dict[str, Any], snapshot: dict[str, Any], processes: dict[int, dict[str, Any]], policy: dict[str, Any]) -> dict[str, Any]:
    records = state["records"]
    token = request.get("token")
    requested_record = next((record for record in records if record["token"] == token), None)
    completed = _completed_work_identities(request, requested_record, processes)
    unknown = set(snapshot.get("unknown_process_ids", []))
    exited = _definitely_exited_process_ids(snapshot, processes)
    unavailable = unknown - exited
    operation = request["operation"]
    isolated_release = False
    for record in records:
        unavailable_record_pids = unavailable.intersection(
            _uncompleted_process_ids(record["processes"], completed if record is requested_record else set())
        )
        if unavailable_record_pids:
            if operation == "release" and record is not requested_record:
                isolated_release = True
                continue
            raise ReservedIdentityUnavailable(
                "a reserved process creation identity is unavailable; reservations are unchanged; "
                f"unavailable_pids={sorted(unavailable_record_pids)} "
                f"reservation_token={record['token']} owner_pid={record['owner']['pid']} "
                f"role={record['role']} stage={record['stage']}",
                unavailable_record_pids,
            )
    if isolated_release and requested_record is not None:
        owner = request.get("owner")
        if (not isinstance(owner, dict) or not _same_process(owner, requested_record["owner"])
                or not _same_process(owner, processes.get(int(owner["pid"]), {"pid": 0, "started": ""}))):
            raise ValueError("isolated release requires the live reservation owner creation identity")
    # A release may reduce only its own known reservation while another grant
    # has unavailable identity. Leave every foreign record and commitment exact.
    records[:] = [r for r in records if (isolated_release and r is not requested_record) or _refresh(r, processes)]
    record = next((r for r in records if r["token"] == token), None)
    owner = request.get("owner")
    if operation == "request":
        if record is None:
            if not _same_process(owner, processes.get(int(owner["pid"]), {"pid": 0, "started": ""})):
                raise ValueError("request owner creation identity is not live")
            budget = _validate_capacity(request["budget"], snapshot, policy,
                cpu_observation_only=request["role"] == "GATE" and not _is_heavy(request["budget"]))
            state["sequence"] += 1
            record = {"token": token or uuid.uuid4().hex, "owner": owner, "processes": [owner], "work_roots": [],
                      "role": request["role"], "run_id": request.get("run_id", ""), "stage": request["stage"],
                      "budget": budget, "sequence": state["sequence"], "status": "waiting", "reason": "queued",
                      "retained_bytes": 0, "bypasses": 0}
            _refresh(record, processes)
            records.append(record)
    elif operation == "status":
        _admit(records, snapshot, policy)
        return {"schema_version": 1, "records": records}
    elif record is None:
        if operation == "release":
            return {"status": "released", "token": token}
        raise ValueError("resource token is absent or owner and descendants have exited")
    if operation not in {"request", "status"} and not _same_process(owner, record["owner"]):
        if operation not in {"inherit", "register"} or int(owner["pid"]) not in record["live_process_ids"] or not _same_process(owner, processes[int(owner["pid"])]):
            raise ValueError("only the owner or a live descendant may use this reservation")
    if operation == "transition":
        if record["status"] != "acquired":
            raise ValueError("stage transition requires an acquired grant")
        if any(pid not in record["console_host_process_ids"]
               for pid in record["live_work_process_ids"]):
            raise ValueError("live descendants still own this stage; wait for their terminal state before transition")
        retained = request["retained_memory_bytes"]
        if isinstance(retained, bool) or not isinstance(retained, int) or retained < 0:
            raise ValueError("retained_memory_bytes must be a nonnegative integer")
        if retained > snapshot["total_memory_bytes"] - policy["memory_admission_reserve_bytes"]:
            raise ValueError("declared retained memory exceeds host capacity")
        record["retained_bytes"] = max(retained, record["resident_bytes"])
        record["budget"] = _validate_capacity(request["budget"], snapshot, policy,
            cpu_observation_only=record["role"] == "GATE" and not _is_heavy(request["budget"]))
        state["sequence"] += 1
        record.update(stage=request["stage"], sequence=state["sequence"], status="waiting", bypasses=0)
    elif operation == "register":
        process = processes.get(int(request["process_id"]))
        if process is None or int(process["pid"]) not in record["live_process_ids"]:
            raise ValueError("registered process must be a live descendant of the owner")
        work_identity = {"pid": process["pid"], "started": process["started"]}
        if not any(_same_process(work_identity, item) for item in record["processes"]):
            record["processes"].append(work_identity)
        if not any(_same_process(work_identity, p) for p in record["work_roots"]):
            record["work_roots"].append(work_identity)
    elif operation == "inherit":
        if record["status"] != "acquired":
            raise ValueError("cannot inherit a waiting reservation")
        if request.get("require_heavy_stage") and not _is_heavy(record["budget"]):
            raise ValueError("execution requires an heavy stage grant")
        requested = request.get("budget")
        if requested is not None:
            requested = validate_budget(requested)
            parent = record["budget"]
            if _is_heavy(requested) and not _is_heavy(parent):
                raise ValueError("child requires an heavy stage grant")
            if not _is_heavy(parent) and not set(requested["exclusive_resources"]).issubset(parent["exclusive_resources"]):
                raise ValueError("parent grant does not own the required exclusive resources")
            exceeded = [f"{key}: requested={requested[key]}, parent={parent[key]}"
                        for key in ("cpu_cores", "memory_bytes", "io_slots") if requested[key] > parent[key]]
            if not _is_heavy(parent) and exceeded:
                raise ValueError("child requirements exceed the inherited stage budget: " + "; ".join(exceeded))
    elif operation == "release":
        # An explicit boundary release cannot discard an orphaned solver.
        children = [p for p in record["processes"] if not _same_process(p, record["owner"]) and int(p["pid"]) in record["live_process_ids"]]
        # The console can outlive an interactive caller's completed task. Its
        # ordinary RAM remains in host telemetry, but owns no future task peak.
        work_children = [p for p in children if int(p["pid"]) not in record["console_host_process_ids"]]
        if work_children:
            record["processes"] = children
            record["reason"] = "owner_released_descendants_still_live"
        else:
            records.remove(record)
            return {"status": "released", "token": token}
    elif operation not in {"request", "poll", "transition", "register", "inherit"}:
        raise ValueError(f"unknown operation: {operation}")
    if not isolated_release:
        _admit(records, snapshot, policy)
    return dict(record)


def main(*, policy: dict[str, Any] | None = None) -> int:
    """Internal PowerShell JSON transport; no solver or process launching."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--state", type=Path, required=True)
    parser.add_argument("--policy", type=Path, required=policy is None)
    args = parser.parse_args()
    if policy is None:
        policy = load_policy(args.policy)
    payload = json.load(sys.stdin)
    try:
        result = transact(args.state, payload["request"], payload["snapshot"], policy=policy)
    except ReservedIdentityUnavailable as error:
        print("HOST_RESOURCE_IDENTITY_UNAVAILABLE=" + json.dumps(
            {"message": str(error), "pids": error.pids}, separators=(",", ":")), file=sys.stderr)
        return 76
    except StaleSnapshotError:
        print("HOST_RESOURCE_SNAPSHOT_STALE", file=sys.stderr)
        return 75
    print(json.dumps(result))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
