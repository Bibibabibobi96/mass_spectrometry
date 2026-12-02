"""Frozen native tracing request accepted by the shared calculation entry."""
from __future__ import annotations

import copy
from dataclasses import dataclass
from typing import Mapping

from msplatform.recipes import SimulationRecipe, validate_recipe


@dataclass(frozen=True, init=False)
class NativeTraceRequest:
    """Frozen current native inputs and resource closure, independent of author files.

    The resolved schema2 contract retains its existing scientific identities.
    Construction validates all captured snapshots without resolving source paths.
    """
    _document: dict
    source_bytes: bytes | None

    def __init__(self, resolved: Mapping):
        document = validate_recipe(resolved)
        if document['schema_version'] != 2:
            raise ValueError('native tracing requires the current schema2 resolved native inputs')
        object.__setattr__(self, '_document', copy.deepcopy(document))
        object.__setattr__(self, 'source_bytes', None)

    @classmethod
    def from_author(cls, author: SimulationRecipe) -> NativeTraceRequest:
        """Preserve the adapter's actual one-read author bytes without rereading."""
        request = cls(author.to_dict())
        object.__setattr__(request, 'source_bytes', author.source_bytes)
        return request

    def to_dict(self) -> dict:
        """Return an independent copy of the complete frozen native inputs."""
        return copy.deepcopy(self._document)
