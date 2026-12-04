"""Public recipe execution across supported tracers."""
from __future__ import annotations

from pathlib import Path
from typing import Any, Callable

from msplatform.inputs.tracing_author import read_trace_author


def run_recipe(recipe_path: str | Path, *, artifact_root: str | Path,
               high_water_bytes: int | None = None, low_water_bytes: int | None = None,
               safety_bytes: int = 0, reserve_bytes: int = 0,
               source_revision: str | None = None,
               cancelled: Callable[[], bool] | None = None, context=None,
               tracing_execution: dict[str, Any] | None = None) -> dict[str, Any]:
    """Snapshot one author, then execute the selected validated recipe exactly once."""
    from msplatform.compute.api import ReferenceTraceRequest, calculate
    loaded = read_trace_author(recipe_path)
    schema = loaded.to_dict()["schema_version"]
    if schema == 3:
        if tracing_execution is not None:
            raise ValueError("tracing execution controls require a native SIMION recipe")
        if context is not None:
            raise ValueError("reference tracing does not consume a native execution context")
        return calculate(ReferenceTraceRequest.from_author(loaded), artifact_root=artifact_root,
            high_water_bytes=high_water_bytes, low_water_bytes=low_water_bytes,
            safety_bytes=safety_bytes, reserve_bytes=reserve_bytes,
            source_revision=source_revision, cancelled=cancelled)
    from msplatform.inputs.native_trace_request import NativeTraceRequest
    return calculate(NativeTraceRequest.from_author(loaded), artifact_root=artifact_root,
        high_water_bytes=high_water_bytes, low_water_bytes=low_water_bytes,
        safety_bytes=safety_bytes, reserve_bytes=reserve_bytes,
        source_revision=source_revision, cancelled=cancelled, context=context,
        **({"tracing_execution": tracing_execution} if tracing_execution is not None else {}))
