"""Pure native process identity and Job receipt contracts."""
from __future__ import annotations

import re
from typing import Any, Mapping


def same_process_creation_time(left: str, right: str) -> bool:
    """Match CIM microseconds to native 100-ns .NET ticks, never a reused PID."""
    if left == right:
        return True
    # Win32_Process.CreationDate loses the final .NET tick digit. Only one
    # microsecond-quantized observation may match a native sub-microsecond one,
    # as in the adapter's Wait-HostResourceProcessCompletion identity check.
    return (left.isdecimal() and right.isdecimal()
            and (int(left) % 10 == 0 or int(right) % 10 == 0)
            and abs(int(left) - int(right)) < 10)


def validate_job_requirement(requirement: Mapping[str, Any]) -> None:
    if (not isinstance(requirement, dict) or set(requirement) != {"schema_version", "kind", "nonce"}
            or type(requirement["schema_version"]) is not int or requirement["schema_version"] != 1
            or requirement["kind"] != "windows_job_v1" or not isinstance(requirement["nonce"], str)
            or re.fullmatch(r"[0-9a-f]{32}", requirement["nonce"]) is None):
        raise ValueError("native Job requirement differs")


def validate_job_receipt(binding_id: str, requirement: Mapping[str, Any], row: tuple,
                         native: Mapping[str, Any], *, not_started: bool = False) -> bool:
    """Check bound kernel evidence; query and release ownership stay with the caller."""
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
                or row[1] is None or not same_process_creation_time(str(job["started_at_utc_ticks"]), str(row[1]))):
            raise ValueError("native Job worker or drain proof differs")
        pid = observation.get("root_process_id", observation.get("process_id"))
        started = observation.get("root_process_started_at_utc_ticks", observation.get("process_started_at_utc_ticks"))
        code = observation.get("exit_code", observation.get("returncode"))
        if pid != job["process_id"] or started is None or not same_process_creation_time(str(started), str(job["started_at_utc_ticks"])) or code != job["root_exit_code"]:
            raise ValueError("native Job observation differs")
    return True


def validate_writer_completion(*, writers_stopped: bool, expected_operation_ids: tuple[str, ...],
                               operations: list[dict[str, Any]],
                               resource_releases: list[dict[str, Any]],
                               powershell_owner: bool = False,
                               require_process_identity: bool = True) -> dict[str, Any]:
    """Validate actual exit/release facts before allowing retention or publication."""
    if not writers_stopped:
        raise ValueError("Native writer completion is unknown; retain all protection")
    releases = {}
    tokens = set()
    for row in resource_releases:
        if set(row) != {"release_id", "completion_receipt"} or row["release_id"] in releases:
            raise ValueError("Resource release identity is missing or duplicated")
        completion_receipt = row["completion_receipt"]
        if not isinstance(completion_receipt, dict) or "host_release" not in completion_receipt:
            raise ValueError("Resource release lacks the actual owner receipt")
        if ({"bridge_process_exit_confirmed", "bridge_process_returncode"} & completion_receipt.keys()
                and (completion_receipt.get("bridge_process_exit_confirmed") is not True
                     or type(completion_receipt.get("bridge_process_returncode")) is not int)):
            raise ValueError("Resource bridge completion is unconfirmed")
        if completion_receipt.get("host_release_confirmed") is False:
            raise ValueError("Resource completion contradicts its owner release")
        release = completion_receipt["host_release"]
        if (not {"inherited", "token", "result", "error"}.issubset(release)
                or set(release) - {"inherited", "token", "result", "error",
                                   "admission_wait_seconds", "initial_wait_reason"}
                or type(release["inherited"]) is not bool
                or (release["inherited"] and not powershell_owner)
                or release["error"] is not None
                or not isinstance(release["token"], str) or not release["token"]
                or release["token"] in tokens
                or (release["inherited"] and release["result"] is not None)
                or (not release["inherited"] and release["result"] != {
                    "status": "released", "token": release["token"]})):
            raise ValueError("Resource owner release is unconfirmed or inherited")
        tokens.add(release["token"])
        releases[row["release_id"]] = False
    operation_ids = set()
    for row in operations:
        observation = row["observation"]
        if (row["operation_id"] in operation_ids or row["operation_id"] not in expected_operation_ids
                or observation.get("exit_confirmed") is not True
                or type(observation.get("returncode")) is not int
                or (require_process_identity and (
                    any(type(observation.get(name)) is not int for name in (
                        "process_id", "process_started_at_utc_ticks"))
                    or observation["process_id"] <= 0 or observation["process_started_at_utc_ticks"] <= 0))
                or row["resource_release_id"] not in releases):
            raise ValueError("Native writer observation lacks its actual process or bound release")
        operation_ids.add(row["operation_id"])
        releases[row["resource_release_id"]] = True
    if any(not used for used in releases.values()):
        raise ValueError("Resource release has no corresponding started operation")
    return dict(operations=operations, resource_releases=resource_releases)
