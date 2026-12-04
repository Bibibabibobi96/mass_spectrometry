"""Frozen native tracing request accepted by the shared calculation entry."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Mapping

from msplatform.inputs.native_trace_contract import validate_native


@dataclass(frozen=True, init=False)
class NativeTraceRequest:
    """Frozen current native inputs and resource closure, independent of author files.

    Construction validates the direct input and its captured resources without
    reopening any authored path.
    """
    _document: dict
    source_bytes: bytes | None

    def __init__(self, resolved: Mapping):
        object.__setattr__(self, '_document', validate_native(resolved))
        object.__setattr__(self, 'source_bytes', None)

    def to_dict(self) -> dict:
        """Return an independent copy of the complete frozen native inputs."""
        return copy.deepcopy(self._document)
