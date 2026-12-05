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
