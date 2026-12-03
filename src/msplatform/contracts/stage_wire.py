"""Exact versioned managed-stage wire structure, without source admission.

Decoding an old document does not establish a sealed source or stopped writer;
the caller must first use its existing manifest/Store proof and file guards.
"""
from collections.abc import Mapping
from typing import Any

_CURRENT = {"request": "managed_stage_request", "completion": "managed_stage_completion",
            "result": "managed_stage_result"}
_OLD = {"request": "run_artifact_workflow_request", "completion": "run_artifact_workflow_completion",
        "result": "run_artifact_workflow_result"}


def stage_wire_version(document: Mapping[str, Any], kind: str) -> int:
    """Require a matching version/role pair and reject mixed-version fields."""
    if kind not in _CURRENT or not isinstance(document, Mapping):
        raise ValueError("unsupported stage wire document")
    version = document.get("schema_version")
    if type(version) is not int or (version, document.get("role")) not in {(1, _OLD[kind]), (2, _CURRENT[kind])}:
        raise ValueError("stage wire role or version differs")
    if kind == "request":
        descriptor, action = ("package", "prepared") if version == 1 else ("stage", "action")
        other = ("stage", "action") if version == 1 else ("package", "prepared")
        if any(name in document for name in other) or not all(isinstance(document.get(name), Mapping) for name in (descriptor, action)):
            raise ValueError("stage request fields differ from its version")
    elif kind == "completion":
        current, other = ("package", "runtime") if version == 1 else ("runtime", "package")
        if other in document or (current in document and not isinstance(document[current], Mapping)) or (version == 2 and current not in document):
            raise ValueError("stage completion fields differ from its version")
    return version


def request_stage_action(document: Mapping[str, Any]) -> tuple[Mapping[str, Any], Mapping[str, Any]]:
    version = stage_wire_version(document, "request")
    return (document["package"], document["prepared"]) if version == 1 else (document["stage"], document["action"])


def completion_runtime(document: Mapping[str, Any]) -> Mapping[str, Any]:
    version = stage_wire_version(document, "completion")
    return document.get("package", {}) if version == 1 else document["runtime"]


def require_current_stage_wire(document: Mapping[str, Any], kind: str) -> None:
    if stage_wire_version(document, kind) != 2:
        raise ValueError("current managed stage requires version 2")
