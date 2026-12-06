"""Guard recorded stage sources and declare the exact managed payload."""
from __future__ import annotations
from contextlib import ExitStack
import json
from pathlib import Path
from typing import Any, Mapping
from msplatform.execution.run_session import RunSession
from msplatform.execution.retention import classify_file
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, record_path, require_completed_terminal_publication

def read_stage_json(path: Path) -> Any:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def guard_source_file(stack: ExitStack, path: Path) -> dict[str, Any]:
    path = path.resolve(strict=True)
    record = file_record(path, "required_evidence")
    stack.enter_context(guarded_file_identity(path, expected_bytes=record["bytes"], expected_sha256=record["sha256"]))
    return record


def guard_terminal_source(
    stack: ExitStack, path: Path, *, allowed_statuses: tuple[str, ...] = ("success",)
) -> dict[str, Any]:
    guard_source_file(stack, path)
    require_completed_terminal_publication(path)
    document = read_stage_json(path)
    if not isinstance(document, dict) or document.get("status") not in allowed_statuses:
        raise ValueError("Recorded stage source has an unsupported terminal status: " + str(path))
    if document.get("run_id") != path.parent.name:
        raise ValueError("Recorded stage source run identity differs: " + str(path))
    config_record = document.get("run_config")
    if isinstance(config_record, Mapping):
        config_path = record_path(config_record, base_dir=path.parent)
        if config_path != path.parent / "run_config.json":
            raise ValueError("Recorded stage source config path differs: " + str(path))
        stack.enter_context(
            guarded_file_identity(
                config_path, expected_bytes=config_record["bytes"], expected_sha256=config_record["sha256"]
            )
        )
    return document


def guard_source_output_path(stack: ExitStack, manifest_path: Path, target: Path) -> dict[str, Any]:
    manifest_path = manifest_path.resolve(strict=True)
    target = target.resolve(strict=True)
    manifest = read_stage_json(manifest_path)
    matches = [
        record
        for record in manifest.get("outputs", [])
        if isinstance(record, Mapping) and record_path(record, base_dir=manifest_path.parent) == target
    ]
    if len(matches) != 1:
        raise ValueError("Recorded stage source output is not uniquely manifest-bound: " + str(target))
    expected = matches[0]
    stack.enter_context(
        guarded_file_identity(target, expected_bytes=expected["bytes"], expected_sha256=expected["sha256"])
    )
    return file_record(target, "required_evidence")


def guard_source_output(stack: ExitStack, manifest_path: Path, relative: str) -> dict[str, Any]:
    return guard_source_output_path(stack, manifest_path, manifest_path.parent / relative)


def _declare_stage_roles(session: RunSession) -> None:
    for path in session.artifact_run_dir.rglob("*"):
        if path.is_file() and path.name != "run_manifest.json" and str(path) not in session.file_roles:
            session.declare_file(path, classify_file(path))


def _stage_inventory(root: Path) -> list[Path]:
    # Role declaration can create logs/file_roles.json; take the inventory after it.
    return [
        path for path in root.rglob("*")
        if path.is_file() and path.name not in {"run_config.json", "run_manifest.json"}
    ]


def declare_stage_inventory(session: RunSession) -> list[Path]:
    """Record file roles and list payload members, excluding the two owner documents."""
    _declare_stage_roles(session)
    return _stage_inventory(session.artifact_run_dir)


def _stage_input_path(root: Path, value: Any) -> Path | None:
    if isinstance(value, Mapping) and "path" in value:
        return record_path(value, base_dir=root)
    if isinstance(value, str):
        path = Path(value)
        return path if path.is_absolute() else root / path
    return None


def declare_stage_payload(session: RunSession, *, declare_path_inputs: bool = False) -> list[Path]:
    """Declare stage files and exclude bound inputs from the published outputs.

    Some native stages supply direct path inputs that still need retention roles;
    already-declared roles always win. Record inputs already carry their own roles.
    """
    _declare_stage_roles(session)
    config = read_stage_json(session.run_config)
    if not isinstance(config, Mapping):
        raise ValueError(f"Stage run config must be a JSON object: {session.run_config}")
    inputs = set()
    root = session.artifact_run_dir
    for value in config.get("inputs", {}).values():
        for item in value if isinstance(value, list) else (value,):
            path = _stage_input_path(root, item)
            if path is None:
                continue
            if declare_path_inputs and isinstance(value, str) and path.is_file() and str(path) not in session.file_roles:
                session.declare_file(path, classify_file(path))
            inputs.add(path.resolve())
    return [path for path in _stage_inventory(root) if path.resolve() not in inputs]
