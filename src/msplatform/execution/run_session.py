"""One existing run package's neutral action/observed-process facts, not another scheduler."""
from __future__ import annotations
from dataclasses import dataclass, field
from contextlib import ExitStack
import copy
import json
import re
import sys
from pathlib import Path
from threading import RLock
from typing import Any, Iterable, Mapping, Sequence
from msplatform.execution.context import ExecutionContext
from msplatform.io.manifest_records import file_record, verify_record
from msplatform.contracts.native_process_receipt import validate_writer_completion
from msplatform.io.file_identity import FileIdentityGuard, canonical_json_sha256, file_sha256_unbuffered, guarded_file_identity
from msplatform.execution.processes import ProcessExecutionError, _prepare_process_request, run_observed_process, run_observed_process_group
from msplatform.execution.recorded_file_removal import write_json_atomic


_ADAPTIVE_PLAN_PATH = Path("inputs/adaptive_operations.json")


def _adaptive_tail(prefix, operation_ids, dependencies):
    if not isinstance(operation_ids, (list, tuple)) or not isinstance(dependencies, Mapping):
        raise ValueError("Adaptive tail requires an ordered operation list and dependency mapping")
    tail = tuple(operation_ids)
    if (not tail or any(not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_.-]*", name)
                        for name in tail) or len(set(tail)) != len(tail) or set(prefix) & set(tail)
            or set(dependencies) != set(tail)):
        raise ValueError("Adaptive tail requires new unique operation IDs with explicit dependencies")
    seen = set(prefix)
    for name in tail:
        parents = dependencies[name]
        if (not isinstance(parents, (list, tuple)) or not parents
                or any(not isinstance(parent, str) or parent not in seen for parent in parents)
                or len(set(parents)) != len(parents)):
            raise ValueError("Adaptive tail dependencies must point to earlier declared operations")
        seen.add(name)
    return tail


def _completed_adaptive_prefix(prefix, operations, releases):
    selected = [row for row in operations if row["operation_id"] in prefix]
    release_ids = {row["resource_release_id"] for row in selected}
    receipts = [row for row in releases if row["release_id"] in release_ids]
    proof = validate_writer_completion(writers_stopped=True, expected_operation_ids=prefix,
        operations=selected, resource_releases=receipts)
    if ({row["operation_id"] for row in selected} != set(prefix)
            or any(row["observation"]["returncode"] != 0 for row in selected)):
        raise ValueError("Adaptive declaration requires actual successful prefix writer completion")
    return canonical_json_sha256(proof)


def effective_stage_operation_ids(root, request, completion, *, read_record=None):
    """Authenticate an optional one-shot expansion without changing the original request."""
    prefix = tuple(request["expected_operation_ids"])
    adaptive = request.get("adaptive_operations", False)
    record = completion.get("adaptive_operation_plan")
    path = Path(root) / _ADAPTIVE_PLAN_PATH
    if adaptive is False:
        if record is not None:
            raise ValueError("Static stage cannot carry an adaptive operation plan")
        return prefix
    if adaptive is not True or not prefix:
        raise ValueError("Adaptive stage requires explicit opt-in and a nonempty prefix")
    if record is None:
        if completion["status"] == "success" or path.exists():
            raise ValueError("Adaptive operation plan is missing from its completion")
        return prefix
    if not isinstance(record, dict) or Path(record["path"]) != path:
        raise ValueError("Adaptive operation plan is outside its canonical run path")
    if read_record is None:
        verify_record("adaptive operation plan", record)
    else:
        path = read_record(record)
    plan = json.loads(path.read_text(encoding="utf-8-sig"))
    writer = completion["writer_completion"]
    if (not isinstance(plan, dict) or set(plan) != {"schema_version", "role", "run_id", "execution_request",
            "prefix_completion_sha256", "tail_operation_ids", "tail_dependencies"}
            or type(plan["schema_version"]) is not int or plan["schema_version"] != 1
            or plan["role"] != "adaptive_native_operation_plan" or plan["run_id"] != completion["run_id"]
            or plan["execution_request"] != completion["execution_request"]
            or plan["prefix_completion_sha256"] != _completed_adaptive_prefix(
                prefix, writer["operations"], writer["resource_releases"])):
        raise ValueError("Adaptive operation plan does not bind its original request and completed prefix")
    return prefix + _adaptive_tail(prefix, plan["tail_operation_ids"], plan["tail_dependencies"])


@dataclass
class RunSession:
    """The explicit package given to one prepared action.

    Files retain canonical identities; run_dir can be the existing short junction.
    The action declares file roles and uses the unique observed-process transport.
    Dependencies are checked, not scheduled or retried by this object.
    """
    context: ExecutionContext
    artifact_root: Path
    run_id: str
    project: str
    mode: str
    package: dict[str, Any]
    capacity_session: dict[str, Any]
    execution_request: Path
    result_path: Path
    expected_operation_ids: tuple[str, ...] = ()
    operation_dependencies: Mapping[str, Sequence[str]] = field(default_factory=dict)
    file_roles: dict[str, str] = field(default_factory=dict)
    operations: list[dict[str, Any]] = field(default_factory=list)
    resource_releases: list[dict[str, Any]] = field(default_factory=list)
    _active: set[str] = field(default_factory=set, repr=False)
    _completed: dict[str, int] = field(default_factory=dict, repr=False)
    _attempted: set[str] = field(default_factory=set, repr=False)
    _lock: Any = field(default_factory=RLock, repr=False)
    _adaptive_request_record: dict[str, Any] | None = field(default=None, init=False, repr=False)
    _adaptive_plan_record: dict[str, Any] | None = field(default=None, init=False, repr=False)
    _input_binding_active: bool = field(default=False, init=False, repr=False)
    _immutable_guard_stacks: dict[str, ExitStack] = field(default_factory=dict, init=False, repr=False)
    _immutable_guards: dict[str, FileIdentityGuard] = field(default_factory=dict, init=False, repr=False)
    _unbuffered_identities: dict[str, tuple[int, str]] = field(default_factory=dict, init=False, repr=False)
    _native_work_store: Any = field(default=None, init=False, repr=False)
    _native_work_path: Path | None = field(default=None, init=False, repr=False)
    _native_work_discarded: bool = field(default=False, init=False, repr=False)
    _native_work_writer_uncertain: bool = field(default=False, init=False, repr=False)
    _holder_started_at_utc_ticks: int | None = field(default=None, init=False, repr=False)

    @property
    def run_dir(self) -> Path:
        return Path(self.package["run_dir"])

    @property
    def artifact_run_dir(self) -> Path:
        return Path(self.package["artifact_run_dir"])

    @property
    def input_dir(self) -> Path:
        return self.run_dir / "inputs"

    @property
    def result_dir(self) -> Path:
        return self.run_dir / "results"

    @property
    def log_dir(self) -> Path:
        return self.run_dir / "logs"

    @property
    def run_config(self) -> Path:
        return self.artifact_run_dir / "run_config.json"

    @property
    def writers_stopped(self) -> bool:
        with self._lock:
            return not self._active and not self._native_work_writer_uncertain

    def append_adaptive_operations(self, operation_ids: Sequence[str],
                                   dependencies: Mapping[str, Sequence[str]]) -> None:
        """Declare the exact tail once, only after the immutable prefix drained."""
        with self._lock:
            request = self._adaptive_request_record
            if request is None or self._adaptive_plan_record is not None:
                raise ValueError("Adaptive operations require explicit opt-in and one declaration")
            prefix = self.expected_operation_ids
            if not self.writers_stopped or set(self._completed) != set(prefix):
                raise ValueError("Adaptive operations require a completed prefix with no active writers")
            digest = _completed_adaptive_prefix(prefix, self.operations, self.resource_releases)
            tail = _adaptive_tail(prefix, operation_ids, dependencies)
            dependencies = {name: list(dependencies[name]) for name in tail}
            verify_record("original adaptive execution request", request)
            path = self.declare_file(self.artifact_run_dir / _ADAPTIVE_PLAN_PATH, "required_evidence")
            write_json_atomic(path, dict(schema_version=1, role="adaptive_native_operation_plan", run_id=self.run_id,
                execution_request=request, prefix_completion_sha256=digest, tail_operation_ids=list(tail),
                tail_dependencies=dependencies), allow_nan=False, replace=False)
            self._adaptive_plan_record = file_record(path, "required_evidence")
            self.expected_operation_ids = prefix + tail
            self.operation_dependencies = dict(self.operation_dependencies, **dependencies)

    @property
    def environment(self) -> dict[str, str]:
        return dict(MASS_SPECTROMETRY_ARTIFACT_ROOT=str(self.artifact_root),
            MASS_SPECTROMETRY_EXECUTION_ROOT=str(self.context.execution_root),
            MASS_SPECTROMETRY_HOST_RESOURCE_STATE_PATH=str(self.context.host_state_path),
            MASS_SPECTROMETRY_RUN_DIRECTORY=str(self.artifact_run_dir),
            MASS_SPECTROMETRY_RUN_EXECUTION_DIRECTORY=str(self.run_dir),
            MASS_SPECTROMETRY_HOST_CONTEXT_JSON=json.dumps(dict(
                workspace=str(self.context.workspace),
                python_executable=str(self.context.python_executable),
                host_state_path=str(self.context.host_state_path),
                policy_path=str(self.context.policy_path))),
            SIMULATION_PYTHON_EXE=str(self.context.python_executable))

    def renew_capacity(self, *, remaining_committed_new_bytes: int | None = None,
                       protected_cache_keys: Sequence[str] = ()) -> dict[str, Any]:
        if not getattr(self, "_store_managed", False):
            raise ValueError("RunSession capacity requires its managed Store reservation")
        return dict(self.capacity_session)

    def canonical_path(self, path: str | Path) -> Path:
        path = Path(path)
        return (self.artifact_run_dir / path).resolve() if not path.is_absolute() else path.resolve()

    def declare_file(self, path: str | Path, retention_role: str) -> Path:
        """Register an explicit role; no suffix-to-physics or undeclared-file fallback."""
        if retention_role not in {"required_evidence", "lightweight_optional", "solver_native_binary",
                                  "dense_trajectory", "large_optional"}:
            raise ValueError("Unknown declared retention role")
        target = self.canonical_path(path)
        with self._lock:
            previous = self.file_roles.setdefault(str(target), retention_role)
            if previous != retention_role:
                raise ValueError("Declared file retention role changed")
            journal = self.artifact_run_dir / "logs/file_roles.json"
            if journal.parent.is_dir():
                self.file_roles[str(journal)] = "required_evidence"
                write_json_atomic(journal, dict(schema_version=1, role="run_session_file_roles",
                                                run_id=self.run_id, file_roles=dict(self.file_roles)))
        return target

    def native_work_directory(self) -> Path:
        """Return one private scratch directory owned by this stage's actual Store."""
        with self._lock:
            store = self._native_work_store
            if (not getattr(self, "_store_managed", False) or store is None
                    or self.capacity_session.get("status") != "active"
                    or store.root.resolve() != self.artifact_root.resolve()):
                raise ValueError("private native work requires the same managed Store and an active reservation")
            if self._native_work_discarded:
                raise ValueError("private native work has already been retired")
            if self._native_work_path is None:
                self._native_work_path = store.new_work()
            return self._native_work_path

    def _native_process_directory(self, *, operation_id: str | None = None) -> Path:
        """Admit only this session's existing scratch under its current Store reservation."""
        from msplatform.execution.native_artifact_controls import current_native_artifact_scope

        with self._lock:
            scope = current_native_artifact_scope()
            store = self._native_work_store
            if (not getattr(self, "_store_managed", False) or store is None or scope is None
                    or scope["store"] is not store or store.root.resolve() != self.artifact_root.resolve()
                    or self.capacity_session.get("status") != "active"
                    or self.capacity_session.get("lease_id") not in scope["reservation_ids"]):
                raise ValueError("private native process work requires the same active Store reservation")
            if self._native_work_path is None or self._native_work_discarded:
                raise ValueError("private native process work requires this session's existing native work")
            expected_active = set() if operation_id is None else {operation_id}
            if self._native_work_writer_uncertain or self._active != expected_active:
                raise ValueError("private native process work requires a single known writer")
            scratch = store._work(self._native_work_path)
            run = self.artifact_run_dir.resolve(strict=True)
            parent = Path(scope["work_directory"]).resolve(strict=True)
            if scratch.resolve(strict=True) != scratch or any(
                    scratch.is_relative_to(path) or path.is_relative_to(scratch) for path in (run, parent)):
                raise ValueError("private native process work must be canonical and disjoint from the run and its owner work")
            if scratch.stat().st_dev != run.stat().st_dev:
                raise ValueError("private native process work and run must be on the same volume")
            return scratch

    def mark_native_work_writer_uncertain(self, uncertain: bool) -> None:
        """Internal owner marker; clear only after independently validating an external writer receipt."""
        with self._lock:
            if (self._native_work_path is None or type(uncertain) is not bool
                    or uncertain == self._native_work_writer_uncertain):
                raise ValueError("private native external-writer transition is invalid")
            self._native_work_writer_uncertain = uncertain

    def discard_native_work(self) -> None:
        """Owner-only cleanup after writer completion; release no science/PA source guard."""
        with self._lock:
            root = self._native_work_path
            if root is None:
                return
            if not self.writers_stopped:
                raise ValueError("private native work still has active or unconfirmed processes")
            self._store_account(root)
            for path, stack in reversed(list(self._immutable_guard_stacks.items())):
                if Path(path).is_relative_to(root):
                    stack.close()
                    self._immutable_guard_stacks.pop(path)
                    self._immutable_guards.pop(path, None)
                    self._unbuffered_identities.pop(path, None)
            self._native_work_store.discard_work(root)
            self._native_work_path = None
            self._native_work_discarded = True

    def add_input(self, name: str, record: Mapping[str, Any]) -> None:
        """Bind one actual record with its original per-record durability."""
        self.add_inputs(((name, record),))

    def add_inputs(self, records: Iterable[tuple[str, Mapping[str, Any]]]) -> None:
        """Bind one ordered batch, committing once or saving its validated prefix.

        This batch is the durability boundary: a crash before its commit does not
        preserve each item separately. A handled iteration/validation failure
        saves the accepted prefix; a failed prefix save annotates the primary.
        The original single-input API retains its per-record durability.
        The existing lock covers verification and the whole batch commit.
        Iterators may declare files, but must not recursively bind inputs on this
        session: nested add_input/add_inputs fail before consuming their records.
        """
        with self._lock:
            if self._input_binding_active:
                raise RuntimeError("Input binding cannot be nested on the same RunSession")
            self._input_binding_active = True
            try:
                config = None
                added = False
                try:
                    for name, record in records:
                        if not isinstance(name, str) or not name or name == "execution_request":
                            raise ValueError("Input name is missing or reserved")
                        verify_record(name, dict(record))
                        if (self._native_work_path is not None
                                and self.canonical_path(record["path"]).is_relative_to(self._native_work_path)):
                            raise ValueError("private native work cannot be a published run input")
                        target = self.declare_file(Path(record["path"]), record["retention_role"])
                        if config is None:
                            config = json.loads(self.run_config.read_text(encoding="utf-8-sig"))
                        if name in config["inputs"]:
                            raise ValueError("Run input name already exists")
                        config["inputs"][name] = str(target)
                        added = True
                except BaseException as primary:
                    if added:
                        try:
                            write_json_atomic(self.run_config, config)
                        except BaseException as secondary:
                            primary.add_note(f"Validated input prefix preservation failed: {secondary!r}")
                    raise
                if added:
                    write_json_atomic(self.run_config, config)
            finally:
                self._input_binding_active = False

    def classify_file(self, path: Path, **_options: Any) -> str:
        """Classify only this action's explicit records and owner-created metadata."""
        target = self.canonical_path(path)
        try:
            return self.file_roles[str(target)]
        except KeyError as error:
            raise ValueError(f"Run contains an undeclared file: {target}") from error

    def _immutable_input_credential(self, operation_id: str,
            records: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
        """Verify new inputs once, then bind later operations to their live handles."""
        with self._lock:
            if self.capacity_session.get("status") != "active":
                raise ValueError("Immutable input session capacity lease is not active")
            for record in records:
                path = str(Path(record["path"]).resolve())
                expected_bytes = record["bytes"]
                expected_sha256 = str(record["sha256"]).upper()
                guard = self._immutable_guards.get(path)
                if guard is not None:
                    unbuffered = self._unbuffered_identities.get(path)
                    if unbuffered is None:
                        guard.assert_matches(path, expected_bytes=expected_bytes, expected_sha256=expected_sha256)
                    elif (guard.bytes_count, expected_sha256) != unbuffered or (expected_bytes, expected_sha256) != unbuffered:
                        raise ValueError("guarded file identity does not match the requested file record")
                    continue
                stack = ExitStack()
                try:
                    guard = stack.enter_context(guarded_file_identity(path))
                    if expected_bytes >= 8 * 1024 * 1024:
                        actual_sha256 = file_sha256_unbuffered(path)
                        if actual_sha256 != expected_sha256:
                            raise ValueError("guarded file SHA-256 does not match the file record")
                        self._unbuffered_identities[path] = (expected_bytes, actual_sha256)
                    else:
                        guard.assert_matches(path, expected_bytes=expected_bytes, expected_sha256=expected_sha256)
                except BaseException:
                    stack.close()
                    raise
                self._immutable_guard_stacks[path] = stack
                self._immutable_guards[path] = guard
            # process_owner independently verifies and holds every supplied
            # immutable_input_record under the current Store reservation.
            return {}

    def close_immutable_inputs(self, *, run_owned_only: bool = False,
                               paths: Sequence[Path] | None = None) -> None:
        """Release selected OS guards while retaining external source protection."""
        with self._lock:
            selected = None if paths is None else {str(path.resolve()) for path in paths}
            if selected is not None and (run_owned_only or self._active
                                         or not selected <= self._immutable_guards.keys()):
                raise ValueError("Exact immutable inputs require stopped operations and held paths")
            failures = []
            run_root = self.artifact_run_dir.resolve()
            for path, stack in reversed(list(self._immutable_guard_stacks.items())):
                if ((selected is not None and path not in selected)
                        or (run_owned_only and not Path(path).is_relative_to(run_root))):
                    continue
                try:
                    stack.close()
                except BaseException as failure:
                    failures.append(failure)
                self._immutable_guard_stacks.pop(path, None)
                self._immutable_guards.pop(path, None)
                self._unbuffered_identities.pop(path, None)
            if failures:
                for failure in failures[1:]:
                    failures[0].add_note(f"Additional immutable input release failed: {failure!r}")
                raise failures[0]

    def _record_process(self, operation_id: str, receipt: dict[str, Any]) -> None:
        if receipt.get("not_started") is True:
            # The protected transport records this only after verifying the
            # owner's exact pre-launch failure and host release evidence.
            with self._lock:
                self._active.remove(operation_id)
            return
        observation = receipt.get("observation")
        if not isinstance(observation, dict):
            error = receipt.get("error")
            data = error.get("data") if isinstance(error, dict) else None
            if isinstance(data, dict) and data.get("observed_process_exit_confirmed") is True:
                # Original public process-owner failure facts; never infer exit from a PID/file.
                observation = dict(exit_code=data.get("observed_process_returncode"),
                    root_process_id=data.get("observed_process_id"),
                    root_process_started_at_utc_ticks=data.get("observed_process_started_at_utc_ticks"))
        if (not isinstance(observation, dict) or any(type(observation.get(name)) is not int
                for name in ("exit_code", "root_process_id", "root_process_started_at_utc_ticks"))
                or observation["root_process_id"] <= 0 or observation["root_process_started_at_utc_ticks"] <= 0):
            return  # An unknown writer keeps its active entry and all protection.
        release = receipt.get("host_release")
        with self._lock:
            release_id = "host-resource-" + str(len(self.resource_releases) + 1)
            if isinstance(release, dict):
                same = next((row for row in self.resource_releases
                    if row["completion_receipt"]["host_release"] == release), None)
                if same is None:
                    self.resource_releases.append(dict(release_id=release_id,
                        completion_receipt={"host_release": release}))
                else:
                    release_id = same["release_id"]
            self.operations.append(dict(operation_id=operation_id,
                observation=dict(exit_confirmed=True, returncode=observation["exit_code"],
                    process_id=observation["root_process_id"],
                    process_started_at_utc_ticks=observation["root_process_started_at_utc_ticks"]),
                resource_release_id=release_id))
            self._completed[operation_id] = observation["exit_code"]
            self._active.remove(operation_id)

    def run_process(self, operation_id: str, *, executable: Path, arguments: Sequence[str],
                    role: str, stage: str, limits: Mapping[str, Any] | None,
                    environment: Mapping[str, str] | None = None,
                    stdout_role: str = "required_evidence",
                    immutable_input_records: Sequence[Mapping[str, Any]] = (),
                    window_style: str = "Hidden",
                    run_in_native_work: bool = False,
                    child_owns_host_grants: bool = False) -> dict[str, Any]:
        """Run one declared operation, optionally metering its existing private scratch."""
        if type(run_in_native_work) is not bool:
            raise ValueError("run_in_native_work requires a boolean")
        if run_in_native_work and limits is None:
            raise ValueError("private native process work requires single-process limits")
        if not isinstance(window_style, str) or window_style not in {"Hidden", "Normal"}:
            raise ValueError("window_style requires exactly Hidden or Normal")
        if not Path(executable).is_file():
            raise FileNotFoundError(f"Execution tool is unavailable: {executable}")
        actual_environment = self.environment
        supplied_environment = dict(environment or {})
        if any(name in actual_environment and value != actual_environment[name]
               for name, value in supplied_environment.items()):
            raise ValueError("Operation cannot override its frozen execution environment")
        actual_environment.update(supplied_environment)
        # Capture caller-owned mutable input before validating or marking a writer.
        arguments = copy.deepcopy(arguments)
        immutable_input_records = copy.deepcopy(immutable_input_records)
        limits = copy.deepcopy(limits)
        actual_environment = copy.deepcopy(actual_environment)
        with self._lock:
            if operation_id not in self.expected_operation_ids or operation_id in self._attempted:
                raise ValueError("Operation is undeclared or has already been attempted")
            if any(self._completed.get(parent) != 0 for parent in self.operation_dependencies.get(operation_id, ())):
                raise ValueError("Operation prerequisites have not completed successfully")
            working_directory = self._native_process_directory() if run_in_native_work else self.run_dir
            ordinal = self.expected_operation_ids.index(operation_id) + 1
            logs = self.artifact_run_dir / "logs" if run_in_native_work else self.log_dir
            base = logs / f"operation_{ordinal:04d}"
            stdout = base.with_suffix(".stdout.log")
            stderr = base.with_suffix(".stderr.log")
            usage = self.canonical_path(base.with_suffix(".usage.json"))
            record_path = self.canonical_path(base.with_suffix(".process.json"))
            _prepare_process_request(self.context, executable=executable, arguments=arguments,
                working_directory=working_directory, run_directory=self.artifact_run_dir,
                stdout_path=stdout, stderr_path=stderr, usage_path=usage,
                role=role, stage=stage, run_id=self.run_id, limits=limits,
                environment=actual_environment, window_style=window_style,
                immutable_input_records=immutable_input_records,
                child_owns_host_grants=child_owns_host_grants)
            self.renew_capacity()
            if self._native_work_path is not None:
                self._store_account(self._native_work_path)
            immutable_session = (self._immutable_input_credential(operation_id, immutable_input_records)
                                 if immutable_input_records else {})
            self.declare_file(stdout, stdout_role)
            self.declare_file(stderr, "required_evidence")
            self.declare_file(usage, "required_evidence")
            self.declare_file(record_path, "required_evidence")
            self._attempted.add(operation_id)
            self._active.add(operation_id)
        receipt = None
        primary = None
        try:
            protected = dict(immutable_session) if immutable_input_records else {}
            if run_in_native_work:
                protected["_native_work_session"] = self
            if child_owns_host_grants:
                protected["child_owns_host_grants"] = True
            receipt = run_observed_process(self.context, executable=executable, arguments=arguments,
                working_directory=working_directory, run_directory=self.artifact_run_dir,
                stdout_path=stdout, stderr_path=stderr, usage_path=usage,
                role=role, stage=stage, run_id=self.run_id, limits=limits,
                environment=actual_environment, window_style=window_style,
                immutable_input_records=immutable_input_records, operation_id=operation_id, **protected)
            if immutable_session:
                receipt = dict(receipt)
                receipt["guards"] = [str(Path(row["path"]).resolve()) for row in immutable_input_records]
            return receipt
        except BaseException as failure:
            primary = failure
            if isinstance(failure, ProcessExecutionError):
                receipt = failure.receipt
            raise
        finally:
            try:
                if receipt is not None:
                    try:
                        self._record_process(operation_id, receipt)
                        write_json_atomic(record_path, receipt)
                    except BaseException as secondary:
                        if primary is None:
                            raise
                        primary.add_note(f"Process receipt preservation failed: {secondary!r}")
            finally:
                self._account_store_growth(primary if primary is not None else sys.exception())


    def run_process_group(self, specifications: Sequence[Mapping[str, Any]], *, dispatch_plan: Mapping[str, Any],
                          group_id: str, role: str, stage: str, observed_operation_id: str | None = None,
                          immutable_input_records: Sequence[Mapping[str, Any]] = (),
                          observation_only: bool = False) -> dict[str, Any]:
        """Record a fixed-unit group executed by the existing public dispatcher.

        Operations have no dependencies on other members of this concurrent
        group. Unstarted members are explicit facts, never invented PID/exit0.
        All started unknown writers remain active until the same holder drains.
        """
        import re
        if not re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]*',group_id):
            raise ValueError('batch group ID must be an explicit filename-safe identifier')
        if not specifications or isinstance(specifications,(str,bytes)):
            raise ValueError('batch specifications must be a nonempty sequence')
        ids = [row['operation_id'] for row in specifications]
        if type(observation_only) is not bool:
            raise ValueError("observation_only requires a boolean")
        if observation_only and (self._adaptive_request_record is None or self._adaptive_plan_record is not None
                or not self.expected_operation_ids or ids != [self.expected_operation_ids[-1]]
                or observed_operation_id != ids[0]):
            raise ValueError("Observation-only group requires the last operation of its adaptive prefix")
        if len(ids) != len(set(ids)):
            raise ValueError('batch operation IDs are duplicated')
        prepared, receipt_paths = [], {}
        for spec in specifications:
            if (set(spec)-{'operation_id','executable','arguments','scheduler_batch','environment','working_directory'}
                    or not {'operation_id','executable','arguments','scheduler_batch'} <= set(spec)):
                raise ValueError('group process specification fields differ')
            if not Path(spec['executable']).is_file():
                raise FileNotFoundError(f"Execution tool is unavailable: {spec['executable']}")
            environment = self.environment
            supplied = dict(spec.get('environment',{}))
            if any(key in environment and environment[key] != value for key,value in supplied.items()):
                raise ValueError('Group operation cannot override frozen execution environment')
            environment.update(supplied)
            if spec['operation_id'] not in self.expected_operation_ids:
                raise ValueError('Group operation is undeclared')
            ordinal = self.expected_operation_ids.index(spec['operation_id'])+1
            base = self.log_dir/f'operation_{ordinal:04d}'
            stdout = self.declare_file(base.with_suffix('.stdout.log'),'required_evidence')
            stderr = self.declare_file(base.with_suffix('.stderr.log'),'required_evidence')
            receipt_paths[spec['operation_id']] = self.declare_file(base.with_suffix('.process.json'),'required_evidence')
            prepared.append(dict(operation_id=spec['operation_id'],executable=Path(spec['executable']),arguments=list(spec['arguments']),
                scheduler_batch=dict(spec['scheduler_batch']),environment=environment,
                working_directory=Path(spec.get('working_directory',self.run_dir)),stdout_path=stdout,stderr_path=stderr,
                receipt_path=receipt_paths[spec['operation_id']]))
        self.renew_capacity()
        if self._native_work_path is not None:
            self._store_account(self._native_work_path)
        base = self.log_dir/('group_'+group_id)
        usage = self.declare_file(base.with_suffix('.usage.json'),'required_evidence')
        self.declare_file(usage.with_suffix('.dispatch.json'),'required_evidence')
        group_path = self.declare_file(base.with_suffix('.process.json'),'required_evidence')
        request_path = self.declare_file(base.with_suffix('.request.json'),'required_evidence')
        if request_path.exists():
            raise FileExistsError('Batch group request already exists')
        write_json_atomic(request_path,dict(operation_ids=ids,dispatch_plan=dict(dispatch_plan),
            specifications=[{key:(str(value) if isinstance(value,Path) else value) for key,value in row.items()} for row in prepared],
            observed_operation_id=observed_operation_id,immutable_input_records=list(immutable_input_records)))
        with self._lock:
            for name in ids:
                if name in self._attempted or any(self._completed.get(parent) != 0 for parent in self.operation_dependencies.get(name,())):
                    raise ValueError('Group operation was attempted or prerequisites are incomplete')
            self._attempted.update(ids);self._active.update(ids)
        receipt, primary = None, None
        try:
            receipt = run_observed_process_group(self.context,specifications=prepared,dispatch_plan=dispatch_plan,
                run_directory=self.artifact_run_dir,usage_path=usage,role=role,stage=stage,run_id=self.run_id,
                observed_operation_id=observed_operation_id,immutable_input_records=immutable_input_records,
                **({"observation_only": True} if observation_only else {}))
            return receipt
        except BaseException as failure:
            primary = failure
            if isinstance(failure,ProcessExecutionError):
                receipt = failure.receipt
            elif not getattr(failure,'execution_bridge_started',False):
                # JSON/specification/Popen preflight failed before a bridge
                # existed; no writer identity is invented for these members.
                with self._lock:
                    self._active.difference_update(ids)
            raise
        finally:
            try:
                if receipt is not None:
                    try:
                        write_json_atomic(group_path,receipt)
                        for name,observation in receipt.get('observations',{}).items():
                            if name not in ids:
                                raise ValueError('Batch owner returned an undeclared operation')
                            child = dict(observation=observation,error=receipt.get('error'),host_release=receipt.get('host_release'))
                            self._record_process(name,child)
                            write_json_atomic(receipt_paths[name],child)
                        not_started = receipt.get('not_started',[])
                        if any(name not in ids or name in receipt.get('observations',{}) for name in not_started):
                            raise ValueError('Batch not-started facts conflict with actual observations')
                        with self._lock:
                            self._active.difference_update(not_started)
                    except BaseException as secondary:
                        if primary is None:
                            raise
                        primary.add_note(f'Batch receipt preservation failed: {secondary!r}')
            finally:
                self._account_store_growth(primary if primary is not None else sys.exception())

    def _account_store_growth(self, primary: BaseException | None) -> None:
        """Charge observed private-stage bytes at a process boundary."""
        if not getattr(self, '_store_managed', False):
            return
        try:
            if self._native_work_path is not None:
                self._store_account(self._native_work_path)
            self._store_account(self._store_stage_directory)
        except BaseException as failure:
            if primary is None:
                raise
            primary.add_note(f'Store process-boundary accounting failed: {failure!r}')
