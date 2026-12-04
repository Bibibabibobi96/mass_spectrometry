"""Public tracing author snapshot and validation, independent of execution."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
import tomllib
from typing import Any, Mapping




@dataclass(frozen=True, init=False)
class TraceAuthorSnapshot:
    """Validated resolved trace input and optional immutable author byte snapshot.

    ``read_trace_author`` supplies source_bytes from its single external read. Source
    bytes are provenance, separate from the resolved scientific identity.
    """
    _document: dict
    source_bytes: bytes | None

    def __init__(self, resolved: Mapping[str, Any], *, source_bytes: bytes | None = None):
        object.__setattr__(self, "_document", validate_trace_input(resolved))
        object.__setattr__(self, "source_bytes", source_bytes)

    def to_dict(self) -> dict:
        return copy.deepcopy(self._document)


def validate_trace_input(resolved: Mapping[str, Any]) -> dict:
    """Validate using the declared current schema; never infer a backend."""
    if not isinstance(resolved, Mapping):
        raise ValueError("resolved trace input must be a mapping")
    schema = resolved.get("schema_version")
    if type(schema) is not int:
        raise ValueError("trace input schema_version must be an integer")
    if schema == 2:
        from msplatform.inputs.native_trace_contract import validate_native
        return validate_native(resolved)
    if schema == 3:
        from msplatform.inputs.reference_trace_contract import validate_reference
        return validate_reference(resolved)
    raise ValueError("unsupported trace input schema_version")


def read_trace_author(path: str | Path) -> TraceAuthorSnapshot:
    """Read an author once; parsing, archive and provenance share these bytes."""
    source = Path(path).read_bytes()
    raw = tomllib.loads(source.decode("utf-8"), parse_float=Decimal)
    schema = raw.get("schema_version")
    if type(schema) is not int:
        raise ValueError("trace input schema_version must be an integer")
    if schema == 2:
        from msplatform.inputs.native_trace_contract import resolve_native
        document = resolve_native(raw, Path(path))
    elif schema == 3:
        from msplatform.inputs.reference_trace_contract import resolve_reference
        document = resolve_reference(raw)
    else:
        raise ValueError("unsupported trace input schema_version")
    return TraceAuthorSnapshot(document, source_bytes=source)


__all__ = ["TraceAuthorSnapshot", "read_trace_author", "validate_trace_input"]
