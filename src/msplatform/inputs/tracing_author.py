"""Public author snapshot and validation for tracing, independent of execution."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
import tomllib
from typing import Any, Mapping


@dataclass(frozen=True, init=False)
class TraceAuthorSnapshot:
    """Validated resolved trace input and optional immutable author bytes.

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
    """Validate a resolved request using its declared scientific input contract."""
    if not isinstance(resolved, Mapping):
        raise ValueError("resolved trace input must be a mapping")
    schema = resolved.get("schema_version")
    if type(schema) is not int:
        raise ValueError("trace input schema_version must be an integer")
    if schema == 4:
        from .native_trace_contract import validate_native
        return validate_native(resolved)
    if schema == 3:
        from .reference_trace_contract import validate_reference
        return validate_reference(resolved)
    raise ValueError("unsupported trace input schema_version")


def read_trace_author(path: str | Path) -> TraceAuthorSnapshot:
    """Read an author once; parsing, archive and provenance share these bytes."""
    location = Path(path)
    if location.suffix.lower() not in {".json", ".toml"}:
        raise ValueError("trace input must be a native JSON or reference TOML file")
    source = location.read_bytes()
    if location.suffix.lower() == ".json":
        from .native_trace_author import resolve_native
        from msplatform.io.strict_json import parse_json_object

        raw = parse_json_object(source, source=str(location))
        document = resolve_native(raw, location)
    else:
        from .reference_trace_contract import resolve_reference

        raw = tomllib.loads(source.decode("utf-8"), parse_float=Decimal)
        if type(raw.get("schema_version")) is not int or raw["schema_version"] != 3:
            raise ValueError("reference tracing requires schema 3 TOML; native tracing requires direct schema 4 JSON")
        document = resolve_reference(raw)
    return TraceAuthorSnapshot(document, source_bytes=source)


def bind_native_trace_author(author: TraceAuthorSnapshot):
    """Build the same native request and carry the captured author bytes."""
    from .native_trace_request import NativeTraceRequest

    if not isinstance(author, TraceAuthorSnapshot):
        raise TypeError("native tracing author must be a captured trace input")
    request = NativeTraceRequest(author.to_dict())
    object.__setattr__(request, 'source_bytes', author.source_bytes)
    return request
