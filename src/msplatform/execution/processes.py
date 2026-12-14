"""Explicit JSON transport to the existing PowerShell process/lease owner."""
from __future__ import annotations

import json
import math
import os
from pathlib import Path
import subprocess
import threading
import time
from uuid import uuid4
from typing import Any, Mapping, Sequence

from msplatform.execution.context import ExecutionContext
from msplatform.execution.process_transport import _finish_bridge_after_failure, _host_release
from msplatform.execution.resources import resource_path


class ProcessExecutionError(RuntimeError):
    """A process/owner failure retaining its observation and release facts."""

    def __init__(self, message: str, receipt: dict[str, Any]) -> None:
        super().__init__(message)
        self.receipt = receipt
        observation = receipt.get("observation")
        observation = observation if isinstance(observation, dict) else {}
        error = receipt.get("error")
        data = error.get("data") if isinstance(error, dict) else {}
        data = data if isinstance(data, dict) else {}
        confirmed = bool(observation) and all(type(observation.get(field)) is int for field in
            ("exit_code", "root_process_id", "root_process_started_at_utc_ticks")) and (
                observation["root_process_id"] > 0 and observation["root_process_started_at_utc_ticks"] > 0)
        self.observed_process_exit_confirmed = confirmed or data.get("observed_process_exit_confirmed") is True
        self.observed_process_returncode = observation.get("exit_code", data.get("observed_process_returncode"))
        self.host_release = receipt.get("host_release")


def _interpret_process_result(output: bytes, errors: bytes, returncode: int) -> dict[str, Any]:
    """Keep the original operation failure ahead of release/transport faults."""
    prefix = "EXECUTION_PROCESS_RESULT="
    try:
        lines = [line[len(prefix):] for line in output.decode("utf-8").splitlines() if line.startswith(prefix)]
        if len(lines) != 1:
            raise ValueError("no unique receipt")
        receipt = json.loads(lines[0])
        if not isinstance(receipt, dict) or set(receipt) != {"observation", "error", "host_release"}:
            raise ValueError("receipt fields differ")
    except (UnicodeError, ValueError) as error:
        raise ProcessExecutionError(f"Execution owner result is invalid: {error}; stderr={errors!r}", {}) from error
    failure = None
    error = receipt["error"]
    observation = receipt["observation"]
    if error is not None:
        if not isinstance(error, dict) or not isinstance(error.get("message"), str):
            failure = ProcessExecutionError("Execution owner error record is invalid", receipt)
        else:
            failure = ProcessExecutionError(error["message"], receipt)
    elif (not isinstance(observation, dict) or
          any(type(observation.get(field)) is not int for field in
              ("exit_code", "root_process_id", "root_process_started_at_utc_ticks")) or
          observation["root_process_id"] <= 0 or observation["root_process_started_at_utc_ticks"] <= 0):
        failure = ProcessExecutionError("Execution process exit identity is unconfirmed", receipt)
    elif observation["exit_code"] != 0:
        failure = ProcessExecutionError(f"Observed process failed with exit {observation['exit_code']}", receipt)
    try:
        release = _host_release(receipt)
        if not release["inherited"] and (release["error"] is not None or
                (release["result"] or {}).get("status") != "released"):
            raise ValueError(f"owner release was not confirmed: {release}")
    except ValueError as error:
        if failure is not None:
            failure.add_note(f"Execution host release secondary: {error}")
        else:
            failure = ProcessExecutionError(f"Execution host release is unconfirmed: {error}", receipt)
    if returncode:
        if failure is None:
            failure = ProcessExecutionError(f"Execution owner failed with exit {returncode}", receipt)
        else:
            failure.add_note(f"Execution owner exited with code {returncode}")
    if failure is not None:
        raise failure
    return receipt


def inherited_host_token(context: ExecutionContext, required: bool = False) -> str | None:
    """Return the inherited token only for its original explicit state owner."""
    token = os.environ.get("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN")
    state = os.environ.get("MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH")
    if token and (not state or Path(state).resolve() != context.host_state_path.resolve()):
        raise ValueError("execution context host state differs from the inherited lease owner")
    if required and not token:
        raise ValueError("worker requires its actual inherited host lease")
    return token


def _prepare_process_request(
    context: ExecutionContext, *, executable: Path, arguments: Sequence[str],
    working_directory: Path, run_directory: Path, stdout_path: Path, stderr_path: Path,
    usage_path: Path, role: str, stage: str, run_id: str,
    limits: Mapping[str, Any] | None, environment: Mapping[str, str] | None = None,
    immutable_input_records: Sequence[Mapping[str, Any]] = (),
    window_style: str = "Hidden", child_owns_host_grants: bool = False,
) -> dict[str, Any]:
    """Validate and freeze the original single-process owner request."""
    if not isinstance(window_style, str) or window_style not in {"Hidden", "Normal"}:
        raise ValueError("window_style requires exactly Hidden or Normal")
    inherited = inherited_host_token(context)
    if type(child_owns_host_grants) is not bool:
        raise ValueError("child_owns_host_grants requires a boolean")
    if child_owns_host_grants and (role != "GATE" or limits is None or inherited
            or (environment or {}).get("MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN")):
        raise ValueError("A grant-owning child requires a bounded GATE wrapper without an inherited token")
    paths = dict(executable=executable, working_directory=working_directory,
                 run_directory=run_directory, stdout_path=stdout_path,
                 stderr_path=stderr_path, usage_path=usage_path)
    if any(not Path(path).is_absolute() for path in paths.values()):
        raise ValueError("process execution paths must be absolute")
    if isinstance(arguments, str) or any(not isinstance(arg, str) or "\0" in arg for arg in arguments):
        raise ValueError("process arguments must be a string sequence without NUL")
    if role not in {"GATE", "SIMION", "COMSOL"} or not stage or not run_id:
        raise ValueError("process execution requires a known role, stage and run ID")
    settings = {name: str(getattr(context, name)) for name in
                ("workspace", "python_executable", "host_state_path", "policy_path")}
    request = {**{name: str(path) for name, path in paths.items()}, "context": settings,
               "argument_line": subprocess.list2cmdline(list(arguments)), "role": role,
               "stage": stage, "run_id": run_id, "limits": None if limits is None else dict(limits),
               "environment": {} if environment is None else dict(environment), "window_style": window_style}
    if child_owns_host_grants:
        request["child_owns_host_grants"] = True
    if immutable_input_records:
        records = [dict(record) for record in immutable_input_records]
        seen = set()
        for record in records:
            path = Path(record.get("path", ""))
            digest = record.get("sha256")
            if (not path.is_absolute() or record.get("exists") is not True
                    or type(record.get("bytes")) is not int or record["bytes"] < 0
                    or not isinstance(digest, str) or len(digest) != 64
                    or any(char not in "0123456789abcdefABCDEF" for char in digest)
                    or str(path.resolve()).casefold() in seen):
                raise ValueError("immutable inputs require unique absolute frozen file records")
            seen.add(str(path.resolve()).casefold())
        request["immutable_input_records"] = records
    # Validate JSON before any owner or writer can start.
    json.dumps(request, ensure_ascii=False, allow_nan=False)
    return request


def run_observed_process(
    context: ExecutionContext, *, executable: Path, arguments: Sequence[str],
    working_directory: Path, run_directory: Path, stdout_path: Path, stderr_path: Path,
    usage_path: Path, role: str, stage: str, run_id: str,
    limits: Mapping[str, Any] | None, environment: Mapping[str, str] | None = None,
    immutable_input_records: Sequence[Mapping[str, Any]] = (),
    window_style: str = "Hidden",
    operation_id: str | None = None,
    _native_work_session: Any = None,
    child_owns_host_grants: bool = False,
    require_store_worker_ack: bool = False,
) -> dict[str, Any]:
    """Execute one explicit process under the unchanged owner, without a timeout.

    The caller supplies authorization/stage, frozen engineering limits and native
    arguments. Scientific/native completion remains the backend's responsibility.
    A communication error drains and waits the same healthy owner handle.
    """
    request = _prepare_process_request(context, executable=executable, arguments=arguments,
        working_directory=working_directory, run_directory=run_directory, stdout_path=stdout_path,
        stderr_path=stderr_path, usage_path=usage_path, role=role, stage=stage, run_id=run_id,
        limits=limits, environment=environment, immutable_input_records=immutable_input_records,
        window_style=window_style, child_owns_host_grants=child_owns_host_grants)
    from msplatform.execution.native_artifact_controls import current_native_artifact_scope
    scope = current_native_artifact_scope()
    if type(require_store_worker_ack) is not bool or require_store_worker_ack and scope is None:
        raise ValueError("Store worker ACK requires an opted-in protected process")
    if require_store_worker_ack:
        request["require_store_worker_ack"] = True
    if child_owns_host_grants and scope is None:
        raise ValueError("A grant-owning child requires the protected native Store scope")
    if scope is not None:
        if not operation_id:
            raise ValueError("native artifact protection requires an explicit operation ID")
        request["native_artifact_operation_id"] = operation_id
    if _native_work_session is not None:
        from msplatform.execution.run_session import RunSession

        if (not isinstance(_native_work_session, RunSession) or scope is None or not operation_id
                or limits is None or _native_work_session.context is not context
                or _native_work_session.run_id != run_id or _native_work_session.artifact_run_dir != run_directory
                or _native_work_session._native_process_directory(operation_id=operation_id) != working_directory):
            raise ValueError("private native process work must be bound to the active RunSession operation")
        request["run_in_native_work"] = True
    return _invoke_process_owner(context, request, 'process_owner.ps1', _interpret_process_result)


def _invoke_process_owner(context, request, resource_name, interpret):
    """Use the same healthy-owner transport/drain for single and group calls."""
    from msplatform.execution.native_artifact_controls import (
        current_native_artifact_scope, native_stage_writer_for_process,
    )
    scope = current_native_artifact_scope()
    if scope is not None:
        stage_writer = native_stage_writer_for_process(scope, run_id=request['run_id'],
                                                       run_directory=Path(request['run_directory']))
        return _invoke_native_artifact_owner(context, request, scope, interpret, resource_name, stage_writer=stage_writer)
    command = [str(context.powershell_executable), "-NoLogo", "-NoProfile", "-NonInteractive",
               "-File", str(resource_path(resource_name))]
    child_environment = dict(os.environ)
    child_environment.pop("MSPLATFORM_STORE_WORKER_ACK_PIPE", None)
    child_environment["MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH"] = str(context.host_state_path)
    child_environment["SIMULATION_PYTHON_EXE"] = str(context.python_executable)
    payload = json.dumps(request, ensure_ascii=False, allow_nan=False).encode("utf-8")
    process = subprocess.Popen(command, cwd=resource_path(resource_name).parent, env=child_environment,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    primary = None
    close_errors = []
    try:
        output, errors = process.communicate(payload)
    except BaseException as error:
        error.execution_bridge_started = True
        primary = error
        _finish_bridge_after_failure(process, error)
        raise
    finally:
        for stream in (process.stdin, process.stdout, process.stderr):
            if stream is not None:
                try:
                    stream.close()
                except BaseException as error:
                    if primary is not None:
                        primary.add_note(f"Execution bridge stream close failed: {error}")
                    else:
                        close_errors.append(error)
    try:
        receipt = interpret(output, errors, process.returncode)
    except BaseException as failure:
        failure.execution_bridge_started = True
        for error in close_errors:
            failure.add_note(f"Execution bridge stream close secondary: {error}")
        raise
    if close_errors:
        failure = ProcessExecutionError(f"Execution bridge stream close failed: {close_errors[0]}", receipt)
        for error in close_errors[1:]:
            failure.add_note(f"Execution bridge stream close secondary: {error}")
        raise failure
    return receipt


def run_job_bound_worker(context: ExecutionContext, *, executable: Path, arguments: Sequence[str],
        working_directory: Path, run_directory: Path, stdout_path: Path, stderr_path: Path,
        environment: Mapping[str, str], run_id: str,
        immutable_input_records: Sequence[Mapping[str, Any]] = ()) -> dict[str, Any]:
    """Broker a selected inner Job/grant without holding an outer light lease."""
    from msplatform.execution.native_artifact_controls import current_native_artifact_scope
    scope = current_native_artifact_scope()
    if scope is None:
        raise ValueError('Job worker requires its protected native Store scope')
    request = _prepare_process_request(context, executable=executable, arguments=arguments,
        working_directory=working_directory, run_directory=run_directory, stdout_path=stdout_path,
        stderr_path=stderr_path, usage_path=run_directory/'logs/job_owner.usage.json',
        role='COMSOL',stage='solver',run_id=run_id,limits=None,environment=environment,
        immutable_input_records=immutable_input_records)
    request.update(native_artifact_operation_id='comsol-mass-launcher',containment='windows_job_v1')
    return _invoke_native_artifact_owner(context,request,scope,_interpret_process_result,'rf_job_owner.ps1')


def _read_native_control_json(path):
    """Read an atomically published control record through transient Windows replace locks."""
    for attempt in range(100):
        try:
            return json.loads(Path(path).read_text(encoding="utf-8"))
        except (PermissionError, FileNotFoundError):
            if attempt == 99:
                raise
            time.sleep(0.02)


def _invoke_native_artifact_owner(context, request, scope, interpret, resource_name, *, stage_writer=None):
    """Handshake with the existing process owner before permitting native launch."""
    from msplatform.contracts.native_process_receipt import same_process_creation_time
    from msplatform.storage.native_control_evidence import acquired_host_owner, reconcile_native_receipt
    work = Path(scope["work_directory"])
    if not work.is_absolute() or not work.is_dir():
        raise ValueError("native control work directory must be an existing absolute directory")
    nonce = uuid4().hex
    prefix = work / ("native-control-" + nonce)
    paths = {name: str(prefix.with_suffix("." + name + ".json")) for name in ("host", "ack", "worker", "worker-ack", "receipt")}
    if request.get('containment') == 'windows_job_v1':
        paths['job_owner'] = str(prefix.with_suffix('.job-owner.json'))
    require_ack = request.get("require_store_worker_ack") is True

    def publish(name, data, *, authorize=False):
        path = Path(paths[name])
        temporary = path.with_suffix(path.suffix + ".tmp")
        install = os.rename if require_ack else os.replace  # Windows rename never replaces a decision.
        temporary.write_text(json.dumps(data), encoding="utf-8")
        for attempt in range(100):
            try:
                if authorize:
                    with acknowledgement_lock:
                        if "error" in outcome:
                            raise outcome["error"]
                        if process.poll() is not None or control.closed:
                            raise ValueError("Store worker bridge or control pipe closed before acknowledgement")
                        install(temporary, path)
                else:
                    install(temporary, path)
                break
            except PermissionError as error:
                if (authorize and error is outcome.get("error")) or attempt == 99:
                    raise
                time.sleep(0.02)  # Never hold the acknowledgement lock while retrying.
    request = dict(request, native_artifact={"nonce": nonce, "parent_pid": os.getpid(), **paths})
    command = [str(context.powershell_executable), "-NoLogo", "-NoProfile", "-NonInteractive",
               "-File", str(resource_path(resource_name))]
    environment = dict(os.environ, MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(context.host_state_path),
                       SIMULATION_PYTHON_EXE=str(context.python_executable))
    for name in ('MASS_SPECTROMETRY_HOST_RESOURCE_TOKEN', 'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_OWNER_PID',
                 'MASS_SPECTROMETRY_HOST_EXECUTION_LEASE_ROLE'):
        environment.pop(name, None)
    # Only the opted-in owner retains the request pipe as out-of-band cancellation.
    environment.pop("MSPLATFORM_STORE_WORKER_ACK_PIPE", None)
    if require_ack:
        environment["MSPLATFORM_STORE_WORKER_ACK_PIPE"] = "1"
    process = subprocess.Popen(command, cwd=resource_path(resource_name).parent, env=environment,
                               stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
    control = process.stdin if require_ack else None
    if require_ack:
        process.stdin = None  # communicate() must not close the live control pipe.
    outcome = {}
    acknowledgement_lock = threading.Lock() if require_ack else None

    def close_control(error=None):
        if control is not None:
            with acknowledgement_lock:
                try:
                    control.close()
                except OSError as close_error:
                    if error is not None:
                        error.add_note(f"Store worker control pipe close failed: {close_error}")

    def communicate():
        try:
            payload = json.dumps(request, ensure_ascii=False, allow_nan=False).encode("utf-8")
            if control is not None:
                control.write(payload + b"\n")
                control.flush()
                payload = None
            outcome["result"] = process.communicate(payload)
        except BaseException as error:
            if require_ack:
                with acknowledgement_lock:
                    outcome["error"] = error
                close_control(error)
                _finish_bridge_after_failure(process, error)
            else:
                outcome["error"] = error
        finally:
            close_control()
    thread = threading.Thread(target=communicate, daemon=True)
    thread.start()
    binding_id = None
    worker_recorded = False
    group = resource_name == "batch_process_owner.ps1"
    group_recorded = set()
    failure = None
    try:
        while thread.is_alive():
            if binding_id is None and Path(paths["host"]).is_file():
                host = _read_native_control_json(paths["host"])
                if host.get("nonce") != nonce or host.get("inherited") is not False:
                    raise ValueError("native host handshake identity differs or is inherited")
                owner = acquired_host_owner(context.host_state_path, host["token"])
                if require_ack and (owner["pid"] != process.pid or host.get("owner_pid") != process.pid
                        or type(host.get("owner_started")) is not int
                        or not same_process_creation_time(str(int(owner["started"])), str(host["owner_started"]))):
                    raise ValueError("Store worker bridge differs from the acquired host owner")
                common = dict(host_state_path=context.host_state_path, host_token=host["token"], host_owner=owner,
                              claim_ids=scope["claim_ids"], reservation_ids=scope["reservation_ids"])
                if stage_writer is not None:
                    common['stage_writer'] = stage_writer
                if request.get('containment') == 'windows_job_v1':
                    common['job_requirement'] = dict(schema_version=1,kind='windows_job_v1',nonce=nonce)
                if group:
                    binding_id = scope["store"].bind_native_group_controls(scope["run_id"],
                        operation_ids=tuple(row["operation_id"] for row in request["specifications"]), **common)
                else:
                    binding_id = scope["store"].bind_native_controls(scope["run_id"],
                        operation_id=request["native_artifact_operation_id"], **common)
                publish("ack", {"nonce": nonce, "binding_id": binding_id})
            if binding_id and Path(paths["worker"]).is_file() and (group or not worker_recorded):
                worker = _read_native_control_json(paths["worker"])
                if worker.get("nonce") != nonce or worker.get("binding_id") != binding_id:
                    raise ValueError("native worker handshake identity differs")
                updated = not worker_recorded
                if group:
                    for item in worker["workers"]:
                        identity = (item["operation_id"], item["attempt"], item["process_id"], item["started_at_utc_ticks"])
                        if identity not in group_recorded:
                            if item.get("registration") == "registered":
                                scope["store"].record_native_group_worker(binding_id, item["operation_id"],
                                    process_id=item["process_id"], started_at_utc_ticks=item["started_at_utc_ticks"], attempt=item["attempt"])
                            elif item.get("registration") != "quick_exit":
                                raise ValueError("native group registration status differs")
                            group_recorded.add(identity)
                            updated = True
                else:
                    if worker.get("registration") == "registered":
                        scope["store"].record_native_worker(binding_id, process_id=worker["process_id"],
                            started_at_utc_ticks=worker["started_at_utc_ticks"])
                    elif worker.get("registration") == "denied" and require_ack:
                        raise ValueError(f"Store worker startup denied: {worker.get('error')}")
                    elif worker.get("registration") != "quick_exit" or require_ack:
                        raise ValueError("native registration status differs")
                worker_recorded = True
                if updated:
                    acknowledgement = {"nonce": nonce, "binding_id": binding_id, "attempts": [dict(operation_id=name, attempt=attempt, process_id=pid, started_at_utc_ticks=birth)
                                 for name, attempt, pid, birth in sorted(group_recorded)]}
                    if request.get('containment') == 'windows_job_v1':
                        acknowledgement.update(process_id=worker['process_id'],
                            started_at_utc_ticks=worker['started_at_utc_ticks'],
                            job_started_at_utc_ticks=worker['job_started_at_utc_ticks'])
                    if require_ack:
                        actual_started = worker.get("actual_started_at_utc_ticks")
                        if type(actual_started) is not int or actual_started <= 0:
                            raise ValueError("Store worker has no original launch creation identity")
                        acknowledgement.update(process_id=worker["process_id"], started_at_utc_ticks=actual_started)
                    publish('worker-ack',acknowledgement,authorize=require_ack)
            time.sleep(0.02)
    except BaseException as error:
        failure = error
    if failure is not None:
        # Failure before launch denies the ACK; failure after launch leaves the
        # binding active. The owner drains the native process before returning.
        if require_ack:
            try:
                name = "ack" if binding_id is None else "worker-ack"
                if not Path(paths[name]).exists():  # Never overwrite positive authority.
                    publish(name, {"nonce": nonce, "binding_id": binding_id, "error": str(failure)})
            except (OSError, ValueError) as denial_error:
                failure.add_note(f"Store worker denial publication failed: {denial_error}")
            finally:
                close_control(failure)
        else:
            if binding_id is None:
                publish("ack", {"nonce": nonce, "error": str(failure)})
            publish("worker-ack", {"nonce": nonce, "error": str(failure)})
    thread.join()
    if failure is not None:
        raise failure
    if "error" in outcome:
        raise outcome["error"]
    output, errors = outcome["result"]
    interpretation_failure = None
    try:
        receipt = interpret(output, errors, process.returncode)
    except ProcessExecutionError as error:
        interpretation_failure = error
        receipt = error.receipt
    if binding_id is None:
        detail = ': ' + str(interpretation_failure) if interpretation_failure is not None else ''
        failure = ValueError("native owner did not complete the protected handshake" + detail)
        failure.execution_bridge_started = True
        failure.owner_stdout = output
        failure.owner_stderr = errors
        failure.owner_returncode = process.returncode
        failure.unverified_owner_receipt = receipt
        raise failure from interpretation_failure
    durable = json.loads(Path(paths["receipt"]).read_text(encoding="utf-8"))
    if durable.get("nonce") != nonce or durable.get("binding_id") != binding_id or durable.get("receipt") != receipt:
        raise ValueError("native durable receipt does not match the owner response")
    if not worker_recorded and "not_started" not in durable:
        raise ValueError("native owner did not complete the protected handshake")
    if group:
        reconcile_native_receipt(scope["store"], Path(paths["receipt"]))
        Path(paths["worker-ack"]).unlink(missing_ok=True)
        if interpretation_failure is not None:
            raise interpretation_failure
        return receipt
    reconcile_native_receipt(scope["store"], Path(paths["receipt"]))
    if not worker_recorded:
        receipt["not_started"] = True  # Proven by the original owner and exact bound release.
    Path(paths["worker-ack"]).unlink(missing_ok=True)
    if interpretation_failure is not None:
        raise interpretation_failure
    return receipt


def _interpret_batch_result(output: bytes, errors: bytes, returncode: int) -> dict[str, Any]:
    """Preserve every real child result and the original group failure."""
    prefix = 'EXECUTION_BATCH_RESULT='
    try:
        lines = [line[len(prefix):] for line in output.decode('utf-8').splitlines() if line.startswith(prefix)]
        if len(lines) != 1:
            raise ValueError('no unique batch receipt')
        receipt = json.loads(lines[0])
        if (not isinstance(receipt, dict)
                or set(receipt) - {'initial_observation'} != {'observations','attempts','not_started','error','host_release'}
                or not isinstance(receipt['observations'], dict) or not isinstance(receipt['not_started'], list)
                or not isinstance(receipt['attempts'], list)):
            raise ValueError('batch result fields differ')
    except (UnicodeError, ValueError) as error:
        raise ProcessExecutionError(f'Execution batch result is invalid: {error}; stderr={errors!r}', {}) from error
    original = receipt['error']
    if original is not None:
        if not isinstance(original, dict) or not isinstance(original.get('message'), str):
            raise ProcessExecutionError('Execution batch error record is invalid', receipt)
        failure = ProcessExecutionError(original['message'], receipt)
    else:
        failure = None
    for name, observation in receipt['observations'].items():
        try:
            _interpret_process_result(('EXECUTION_PROCESS_RESULT='+json.dumps(dict(
                observation=observation,error=None,host_release=receipt['host_release']))).encode('utf-8'), b'', 0)
        except ProcessExecutionError as error:
            if failure is None:
                failure = ProcessExecutionError(f'{name}: {error}', receipt)
            else:
                failure.add_note(f'Batch child {name}: {error}')
    if receipt['not_started'] and failure is None:
        failure = ProcessExecutionError('Execution batch did not start all declared operations', receipt)
    try:
        release = _host_release(receipt)
        if not release['inherited'] and (release['error'] is not None or (release['result'] or {}).get('status') != 'released'):
            raise ValueError('batch host release unconfirmed')
    except ValueError as error:
        if failure is None:
            failure = ProcessExecutionError(str(error),receipt)
        else:
            failure.add_note(f'Execution batch release secondary: {error}')
    if returncode and failure is None:
        failure = ProcessExecutionError(f'Execution batch owner failed with exit {returncode}',receipt)
    if failure is not None:
        if errors:
            failure.add_note(f'Execution batch bridge stderr: {errors.decode("utf-8", errors="replace")}')
        raise failure
    return receipt


def run_observed_process_group(context: ExecutionContext, *, specifications: Sequence[Mapping[str, Any]],
                               dispatch_plan: Mapping[str, Any], run_directory: Path, usage_path: Path,
                               role: str, stage: str, run_id: str, observed_operation_id: str | None = None,
                               immutable_input_records: Sequence[Mapping[str, Any]] = (),
                               observation_only: bool = False) -> dict[str, Any]:
    """Transport a fixed-unit group to the sole existing installed dispatcher.

    There is no Python pool, retry, resource policy or lifecycle here. An observed
    recovery operation is the real largest missing fixed unit. Observation-only
    runs one cold prefix to exit and returns the installed observer's metrics, so
    the caller can declare the unseen tail afterwards. Native/semantic completion
    remains the consuming backend's responsibility.
    """
    from msplatform.execution.recorded_file_removal import write_json_atomic
    inherited_host_token(context)
    if (role not in {'GATE','SIMION','COMSOL'} or not stage or not run_id
            or not Path(run_directory).is_absolute() or not Path(usage_path).is_absolute()):
        raise ValueError('batch requires explicit owner, role and absolute output paths')
    if isinstance(specifications,(str,bytes)) or not specifications:
        raise ValueError('batch specifications must be a nonempty explicit sequence')
    seen, rows = set(), []
    for spec in specifications:
        expected = {'operation_id','executable','arguments','working_directory','stdout_path','stderr_path',
                    'receipt_path','environment','scheduler_batch'}
        if not isinstance(spec,Mapping) or set(spec) != expected:
            raise ValueError('batch process specification fields differ')
        name = spec['operation_id']
        if not isinstance(name,str) or not name or name in seen:
            raise ValueError('batch operation IDs must be unique')
        seen.add(name)
        if any(not Path(spec[key]).is_absolute() for key in ('executable','working_directory','stdout_path','stderr_path','receipt_path')):
            raise ValueError('batch process paths must be absolute')
        args = spec['arguments']
        if isinstance(args,(str,bytes)) or any(not isinstance(value,str) or '\0' in value for value in args):
            raise ValueError('batch argv must be an explicit string sequence without NUL')
        if not isinstance(spec['environment'],Mapping) or not isinstance(spec['scheduler_batch'],Mapping):
            raise ValueError('batch environment and ordinal unit must be objects')
        rows.append({**{key:str(spec[key]) for key in ('operation_id','executable','working_directory','stdout_path','stderr_path','receipt_path')},
                     'argument_line':subprocess.list2cmdline(list(args)), 'environment':dict(spec['environment']),
                     'scheduler_batch':dict(spec['scheduler_batch'])})
    if dispatch_plan.get('role') != 'simion_repository_dispatch_plan':
        raise ValueError('batch requires the existing repository dispatch plan')
    if type(observation_only) is not bool:
        raise ValueError('observation_only requires a boolean')
    if observation_only:
        estimation = dispatch_plan.get('estimation', {})
        waves = dispatch_plan.get('waves', [])
        if (role != 'SIMION' or dispatch_plan.get('schema_version') != 3 or estimation.get('kind') != 'initial_observation'
                or 'recovered_missing_observation' in estimation or len(rows) != 1 or observed_operation_id not in seen
                or len(waves) != 1 or waves[0].get('coverage') != 'initial_observation_only'):
            raise ValueError('observation-only requires the sole cold SIMION prefix of an initial-observation plan')
        first = waves[0].get('batches', [])
        unit = rows[0]['scheduler_batch']
        if len(first) != 1 or not first[0] or any(
                key not in unit or type(unit[key]) is not type(value) or unit[key] != value
                for key, value in first[0].items()):
            raise ValueError('observation-only operation differs from the planned first batch')
    elif observed_operation_id is not None:
        if observed_operation_id not in seen or dispatch_plan.get('estimation',{}).get('recovered_missing_observation') is not True:
            raise ValueError('observed operation requires the existing fixed-partition missing-unit observation plan')
    records, paths = [], set()
    for value in immutable_input_records:
        row = dict(value);path = Path(row.get('path',''));digest = row.get('sha256')
        if (not path.is_absolute() or row.get('exists') is not True or type(row.get('bytes')) is not int or row['bytes'] < 0
                or not isinstance(digest,str) or len(digest) != 64 or any(c not in '0123456789abcdefABCDEF' for c in digest)
                or str(path.resolve()).casefold() in paths):
            raise ValueError('batch immutable inputs require unique absolute frozen records')
        paths.add(str(path.resolve()).casefold());records.append(row)
    runtime_plan = Path(usage_path).with_suffix('.dispatch.json')
    if runtime_plan.exists():
        raise FileExistsError('batch runtime dispatch output already exists')
    write_json_atomic(runtime_plan,dict(dispatch_plan))
    request = dict(specifications=rows,dispatch_plan_path=str(runtime_plan),observed_operation_id=observed_operation_id,
        run_directory=str(run_directory),usage_path=str(usage_path),role=role,stage=stage,run_id=run_id,
        immutable_input_records=records,context={name:str(getattr(context,name)) for name in
            ('workspace','python_executable','host_state_path','policy_path')})
    if observation_only:
        request['observation_only'] = True
    def checked(output, errors, returncode):
        receipt = _interpret_batch_result(output,errors,returncode)
        completed = set(receipt['observations'])
        pending = receipt['not_started']
        if len(pending) != len(set(pending)) or completed.intersection(pending) or completed.union(pending) != seen:
            raise ProcessExecutionError('Batch result does not cover its exact declared operations',receipt)
        if observation_only:
            initial = receipt.get('initial_observation')
            memory = ('observed_peak_process_tree_managed_memory_bytes', 'available_memory_bytes', 'total_physical_memory_bytes')
            cpu = ('observed_process_cpu_percent', 'observed_background_cpu_percent')
            attempts = receipt['attempts']
            attempt = attempts[0] if len(attempts) == 1 else None
            if (not isinstance(initial, dict) or set(initial) != {'operation_id', *memory, *cpu}
                    or initial['operation_id'] != observed_operation_id
                    or any(type(initial[key]) is not int or initial[key] <= 0 for key in memory)
                    or initial['available_memory_bytes'] > initial['total_physical_memory_bytes']
                    or any(type(initial[key]) not in (float, int) or not math.isfinite(initial[key]) or initial[key] < 0 for key in cpu)
                    or not isinstance(attempt, dict) or attempt.get('operation_id') != observed_operation_id
                    or attempt.get('attempt') != 1 or attempt.get('pressure_terminated') is not False
                    or attempt.get('observation') != receipt['observations'][observed_operation_id]):
                raise ProcessExecutionError('Invalid stopped SIMION initial observation', receipt)
        elif 'initial_observation' in receipt:
            raise ProcessExecutionError('Unexpected SIMION initial observation', receipt)
        return receipt
    return _invoke_process_owner(context,request,'batch_process_owner.ps1',checked)
