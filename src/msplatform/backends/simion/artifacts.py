"""Narrow native result data; only the existing execution owner publishes these."""
from __future__ import annotations

from dataclasses import dataclass
import json
from typing import Any


@dataclass(frozen=True)
class CompiledPreparedModel:
    """Pure unsolved-model snapshot; each public view is an independent copy.

    This is not a published artifact or permission to execute a solver. The
    canonical serialized document contains no live source/particle/runtime state.
    """

    _document_json: str

    @property
    def document(self) -> dict[str, Any]:
        return json.loads(self._document_json)
