"""Ephemeral admitted physical workpoints for the split native field codec."""
from __future__ import annotations
import copy
from collections.abc import Mapping
from dataclasses import dataclass


@dataclass(frozen=True)
class SplitFieldFacts:
    _facts: dict

    def __post_init__(self):
        required = {"model_identity_sha256", "geometry_sha256", "workpoints", "member_kinds"}
        if not isinstance(self._facts, Mapping) or set(self._facts) != required:
            raise ValueError("split fields require complete admitted physical facts")
        object.__setattr__(self, "_facts", copy.deepcopy(dict(self._facts)))

    @property
    def document(self):
        return copy.deepcopy(self._facts)
