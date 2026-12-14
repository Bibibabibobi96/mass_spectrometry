"""Submit one explicit captured tracing author through the shared calculation API."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable


def validate_trace_path(input_path: str | Path, *, context=None,
                        artifact_root: str | Path | None = None) -> dict:
    """Compile an explicit trace input through its normal preflight."""
    from msplatform.inputs.tracing_author import read_trace_author

    resolved = read_trace_author(input_path).to_dict()
    if resolved["schema_version"] == 4:
        from msplatform.applications.native_tracing import preflight_native
        from msplatform.storage import ArtifactStore

        store = ArtifactStore(artifact_root, create=False) if artifact_root else None
        return {"resolved": resolved, "capabilities": preflight_native(
            resolved, context=context, artifact_store=store, check_host=False)}
    if context is not None:
        raise ValueError("reference validation does not consume a native deployment")
    from msplatform.tracing import preflight

    preflight(resolved)
    return resolved


def calculate_trace_input(input_path: str | Path, *, artifact_root: str | Path,
               high_water_bytes: int | None = None, low_water_bytes: int | None = None,
               safety_bytes: int = 0, reserve_bytes: int = 0,
               source_revision: str | None = None,
               cancelled: Callable[[], bool] | None = None, context=None,
               tracing_execution: dict[str, Any] | None = None) -> dict[str, Any]:
    """Capture the trace input and submit its resolved scientific request once."""
    from msplatform.compute.api import ReferenceTraceRequest, calculate
    from msplatform.inputs.tracing_author import bind_native_trace_author, read_trace_author
    loaded = read_trace_author(input_path)
    schema = loaded.to_dict()["schema_version"]
    if schema == 3:
        if tracing_execution is not None:
            raise ValueError("tracing execution controls require native SIMION inputs")
        if context is not None:
            raise ValueError("reference tracing does not consume a native execution context")
        return calculate(ReferenceTraceRequest.from_author(loaded), artifact_root=artifact_root,
            high_water_bytes=high_water_bytes, low_water_bytes=low_water_bytes,
            safety_bytes=safety_bytes, reserve_bytes=reserve_bytes,
            source_revision=source_revision, cancelled=cancelled)
    return calculate(bind_native_trace_author(loaded), artifact_root=artifact_root,
        high_water_bytes=high_water_bytes, low_water_bytes=low_water_bytes,
        safety_bytes=safety_bytes, reserve_bytes=reserve_bytes,
        source_revision=source_revision, cancelled=cancelled, context=context,
        **({"tracing_execution": tracing_execution} if tracing_execution is not None else {}))
