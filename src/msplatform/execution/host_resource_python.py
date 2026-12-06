"""Shared heavy-entry adapter for repository Python 3.11 computations.

MR/OA theory and multipole transport consumers call ``ensure_heavy_entry`` at
their CLI boundary, before computation or pool creation. This module owns no
ledger or worker scheduler. Existing worker counts, numerical algorithms and
checkpoint behavior remain the responsibility of each consumer.
"""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import subprocess
import sys
from typing import Any

_TOKEN = "MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN"
_REENTRY = "MASS_SPECTROMETRY_PYTHON_HEAVY_REENTRY"
_RESULT = "HOST_RESOURCE_PYTHON_RESULT="


from msplatform.execution.process_transport import (
    await_managed_process_start as await_managed_process_start,
    _finish_bridge_after_failure,
)


def _bridge(operation: str, **payload: Any) -> subprocess.CompletedProcess:
    if sys.version_info[:2] != (3, 11):
        raise RuntimeError("Repository heavy Python entry requires Python 3.11")
    if os.name != "nt":
        raise RuntimeError("Host resource execution requires Windows PowerShell 7")
    request = {"schema_version": 1, "operation": operation,
               "python": str(Path(sys.executable).resolve()), **payload}
    host_context = (payload.get("environment") or {}).get("MASS_SPECTROMETRY_HOST_CONTEXT_JSON",
        os.environ.get("MASS_SPECTROMETRY_HOST_CONTEXT_JSON"))
    if host_context:
        request["host_context"] = json.loads(host_context)
    command = ["pwsh", "-NoLogo", "-NoProfile", "-NonInteractive", "-File",
               str(Path(__file__).parent / "resources" / "host_resource_python.ps1")]
    request_bytes = json.dumps(request, ensure_ascii=False).encode("utf-8")
    capture = operation != "enter"
    # subprocess.run kills its direct child after communication exceptions,
    # including KeyboardInterrupt. Here that child is the process owner, not
    # the native computation, so retain this exact handle and wait naturally.
    process = subprocess.Popen(command, cwd=Path.cwd(), stdin=subprocess.PIPE,
                               stdout=subprocess.PIPE if capture else None,
                               stderr=subprocess.PIPE if capture else None)
    failure = None
    try:
        output, errors = process.communicate(request_bytes, timeout=None)
        return subprocess.CompletedProcess(command, process.returncode, output, errors)
    except BaseException as error:
        failure = error
        _finish_bridge_after_failure(process, error)
        raise
    finally:
        close_failure = None
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is None:
                continue
            try:
                stream.close()
            except BaseException as error:
                primary = failure if failure is not None else close_failure
                if primary is not None:
                    primary.add_note(f"Bridge stream close failed: {type(error).__name__}: {error}")
                else:
                    close_failure = error
        if close_failure is not None:
            _finish_bridge_after_failure(process, close_failure)
            raise close_failure


def _read_result(result: subprocess.CompletedProcess, *, check_exit: bool = True) -> dict[str, Any]:
    if check_exit and result.returncode:
        raise RuntimeError(f"Host resource bridge failed ({result.returncode}): {result.stderr!r}")
    lines = result.stdout.decode("utf-8").splitlines()
    records = [line[len(_RESULT):] for line in lines if line.startswith(_RESULT)]
    if len(records) != 1:
        raise RuntimeError("Host resource bridge returned no unique result")
    value = json.loads(records[0])
    if not isinstance(value, dict):
        raise RuntimeError("Host resource bridge result must be an object")
    return value


def run_managed_python_process(
    arguments: list[str], *, cwd: Path, stdout: Path, stderr: Path,
    environment: dict[str, str] | None = None,
) -> dict[str, Any]:
    """Wait a controlled actual worker and drain logs, without a resource grant.

    Its first operation must be ``await_managed_process_start``. Scientific
    entry points still own resource admission and native completion evidence.
    A nonzero actual-worker exit is returned intact in the completion receipt.
    """
    if not arguments or any(not isinstance(argument, str) or "\0" in argument for argument in arguments):
        raise ValueError("managed Python arguments must be strings without NUL")
    completion = None
    try:
        result = _bridge("managed_process", argv=list(arguments), working_directory=str(cwd.resolve()),
                         stdout_path=str(stdout.resolve()), stderr_path=str(stderr.resolve()),
                         environment=environment or {})
        envelope = _read_result(result, check_exit=False)
        if set(envelope) != {"completion", "error"}:
            raise ValueError("managed Python transport envelope differs")
        value = envelope["completion"]
        if value is not None:
            flags = ("ownership_confirmed", "worker_exit_confirmed", "launcher_exit_confirmed", "stdout_drained", "stderr_drained")
            if (not isinstance(value, dict) or type(value.get("schema_version")) is not int
                    or value["schema_version"] != 1 or value.get("role") != "repository_managed_python_completion"
                    or any(type(value.get(field)) is not bool for field in flags)
                    or (value.get("exit_code") is not None and type(value["exit_code"]) is not int)):
                raise ValueError("managed Python completion receipt differs")
            completion = value
        error = envelope["error"]
        if error is not None:
            if not isinstance(error, dict) or set(error) != {"type", "message"} or any(not isinstance(item, str) for item in error.values()):
                raise ValueError("managed Python error receipt differs")
            raise RuntimeError(f"Managed Python owner failed: {error['type']}: {error['message']}")
        if (result.returncode or completion is None or not all(completion[field] for field in flags)
                or type(completion["exit_code"]) is not int):
            raise RuntimeError(f"Managed Python owner completion was not confirmed ({result.returncode})")
        if (any(type(completion.get(field)) is not int or completion[field] <= 0 for field in
                ("launcher_process_id", "worker_process_id", "worker_started_at_utc_ticks"))):
            completion = None
            raise ValueError("managed Python completion identity differs")
        return completion
    except BaseException as error:
        error.managed_python_completion = completion
        raise


def ensure_heavy_entry(
    module: str, argv: list[str] | None = None, *, role: str = "GATE", stage: str = "theory_compute",
) -> None:
    """Verify a live heavy grant, or reenter this module once under that grant.

    Call with the importable module name, not ``__main__`` or a shell command.
    The original invocation exits with the managed invocation's exit code.
    Arguments are transported as strings, never interpolated into shell code.
    """
    if not re.fullmatch(r"[A-Za-z_]\w*(?:\.[A-Za-z_]\w*)*", module) or module == "__main__":
        raise ValueError("heavy entry requires an importable Python module name")
    if role not in {"GATE", "SIMION", "COMSOL"} or not re.fullmatch(r"[A-Za-z_]\w*", stage):
        raise ValueError("heavy entry requires a known role and named stage")
    arguments = list(sys.argv[1:] if argv is None else argv)
    if any(not isinstance(argument, str) or "\0" in argument for argument in arguments):
        raise ValueError("heavy entry arguments must be strings without NUL")
    if os.environ.get(_TOKEN):
        if _read_result(_bridge("assert")).get("heavy") is not True:
            raise RuntimeError("Host resource bridge did not verify a heavy grant")
        return
    if os.environ.get(_REENTRY):
        raise RuntimeError("Managed Python reentry lost its heavy token; refusing another reentry")
    raise SystemExit(_bridge("enter", module=module, argv=arguments, role=role, stage=stage).returncode)
