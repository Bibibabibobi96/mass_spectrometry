"""Private transport of fixed MR scientific actions through the shared managed owner.

This module selects no science, registers no commands, and owns no recovery lifecycle.
"""

from __future__ import annotations

from contextlib import ExitStack
from datetime import datetime
from functools import partial
from importlib.resources import files
from pathlib import Path
from typing import Any, Mapping, Sequence

from msplatform.execution.completion import no_particle_batch_completion_api
from msplatform.execution.context import ExecutionContext
from msplatform.execution.owner import run_managed_stage
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.execution.run_session import RunSession
from msplatform.execution.stage_policy import read_stage_policy
from msplatform.execution import stage_sources
from msplatform.execution.stage_sources import (
    declare_stage_payload, guard_source_file, guard_terminal_source, read_stage_json,
)
from msplatform.io.manifest_records import file_record
from msplatform.storage import ArtifactStore


def default_stage_policy() -> Path:
    return Path(
        str(files("msplatform.components.multi_reflection_tof").joinpath("config/mr_calculation_policy.json"))
    ).resolve(strict=True)


def _restore_owner_inputs(session: RunSession) -> None:
    config = read_stage_json(session.run_config)
    inputs = config.setdefault("inputs", {})
    required = {
        "execution_request": str(session.execution_request),
        "capacity_policy": str(session.artifact_run_dir / "inputs/capacity_policy.json"),
    }
    if all(inputs.get(name) == value for name, value in required.items()):
        return
    inputs.update(required)
    write_json_atomic(session.run_config, config)


def hold_sources(stack: ExitStack, paths: Sequence[Path]) -> list[dict[str, Any]]:
    records = []
    seen = set()
    for value in paths:
        path = Path(value).resolve(strict=True)
        if path.is_dir():
            path = path / "run_manifest.json"
        if path in seen:
            continue
        seen.add(path)
        if path.name == "run_manifest.json" or path.name.endswith("_manifest.json"):
            guard_terminal_source(stack, path)
            records.append(file_record(path, "required_evidence"))
        else:
            records.append(guard_source_file(stack, path))
    return records


def _execute(
    session: RunSession,
    *,
    operation_id: str,
    process_stage: str,
    script: Path,
    arguments: Mapping[str, Any],
    limits: Mapping[str, Any],
    source_records: Sequence[Mapping[str, Any]],
) -> dict[str, Any]:
    package = session.declare_file(session.input_dir / "mr_action_inputs.json", "required_evidence")
    write_json_atomic(
        package,
        dict(
            schema_version=1,
            role="mr_action_inputs",
            run_id=session.run_id,
            workspace_root=str(session.context.workspace),
            artifact_root=str(session.artifact_root),
            python_exe=str(session.context.python_executable),
            simion_exe=str(session.context.tools.get("simion", "")),
            artifact_run_dir=str(session.artifact_run_dir),
            run_dir=str(session.run_dir),
            input_dir=str(session.input_dir),
            result_dir=str(session.result_dir),
            log_dir=str(session.log_dir),
            run_config=str(session.run_config),
            summary=str(session.artifact_run_dir / "summary.json"),
            parameters=dict(arguments),
        ),
    )
    session.add_input("mr_action_inputs", file_record(package, "required_evidence"))
    records = [file_record(script, "required_evidence"), file_record(package, "required_evidence"), *source_records]
    unique = list({str(Path(record["path"]).resolve()): record for record in records}.values())
    process_failure = None
    try:
        try:
            session.run_process(
                operation_id,
                executable=session.context.powershell_executable,
                arguments=[
                    "-NoLogo",
                    "-NoProfile",
                    "-NonInteractive",
                    "-File",
                    str(script),
                    "-PackagePath",
                    str(package),
                ],
                role="GATE",
                stage=process_stage,
                limits=limits,
                immutable_input_records=unique,
            )
        except BaseException as failure:
            process_failure = failure
            raise
        finally:
            try:
                _restore_owner_inputs(session)
            except BaseException as secondary:
                if process_failure is None:
                    raise
                process_failure.add_note(f"MR owner input restoration failed: {secondary!r}")
        summary_path = session.artifact_run_dir / "summary.json"
        summary = read_stage_json(summary_path)
        if not isinstance(summary, dict) or not isinstance(summary.get("status"), str) or not summary["status"]:
            raise ValueError("MR scientific action did not publish its terminal scientific summary")
        if summary["status"] != "success":
            summary = dict(summary, scientific_status=summary["status"])
        outputs = declare_stage_payload(session)
        return dict(
            status="success",
            summary=summary,
            output_paths=outputs,
            required_output_paths=[summary_path],
            retention_preserve_paths=[],
            manifest_extra_fields={},
        )
    except BaseException as failure:
        if failure is process_failure:
            for stream in ("stdout", "stderr"):
                log = session.artifact_run_dir / f"logs/operation_0001.{stream}.log"
                if log.is_file():
                    failure.add_note(
                        f"MR action {stream}: " + log.read_text(encoding="utf-8", errors="replace")[-4000:]
                    )
        try:
            failure.failure_output_paths = declare_stage_payload(session)
        except BaseException as secondary:
            failure.add_note(f"MR failure evidence selection failed: {secondary!r}")
        raise


def submit_action(
    context: ExecutionContext,
    *,
    artifact_store: ArtifactStore,
    action: str,
    mode: str,
    suffix: str,
    software: list[str],
    arguments: Mapping[str, Any],
    source_records: Sequence[Mapping[str, Any]],
    owner_source: Path,
    script: Path,
    run_id: str | None = None,
    committed_new_bytes: int | None = None,
    process_stage: str = "theory_compute",
) -> dict[str, Any]:
    """Publish one caller-selected action using only the existing lifecycle owner."""
    stage, policy = read_stage_policy(context, "mr_" + action)
    committed = stage["limits"]["transient_run_directory_bytes"] if committed_new_bytes is None else committed_new_bytes
    if type(committed) is not int or committed <= 0 or committed > stage["limits"]["transient_run_directory_bytes"]:
        raise ValueError("MR calculation reservation exceeds its selected stage budget")
    if run_id is None:
        run_id = datetime.now().strftime("%Y%m%d_%H%M%S") + "__analysis__python__" + suffix
    elif not isinstance(run_id, str) or not run_id:
        raise ValueError("MR calculation run_id must be a nonempty string")
    script = script.resolve(strict=True)
    operation_id = action
    with ExitStack() as code_guards:
        action_record = guard_source_file(code_guards, Path(_execute.__code__.co_filename))
        implementation = [guard_source_file(code_guards, path) for path in (owner_source, script, Path(stage_sources.__file__))]
        return run_managed_stage(
            context,
            artifact_store=artifact_store,
            descriptor=dict(project="multi_reflection_tof", mode=mode, software=software),
            run_id=run_id,
            payload=dict(parameters=dict(arguments)),
            committed_new_bytes=committed,
            commitment_inputs=[policy, *implementation, *source_records],
            retention=stage["artifact_retention"],
            expected_operation_ids=(operation_id,),
            operation_dependencies={},
            action=partial(
                _execute,
                operation_id=operation_id,
                process_stage=process_stage,
                script=script,
                arguments=arguments,
                limits=stage["limits"],
                source_records=source_records,
            ),
            action_record=action_record,
            completion_api=no_particle_batch_completion_api,
            use_short_execution_path=True,
        )
