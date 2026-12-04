"""Ephemeral admitted physical facts for the independent OA/TOF geometry renderer."""
from __future__ import annotations
import copy
from dataclasses import dataclass
from collections.abc import Mapping


@dataclass(frozen=True)
class SplitGeometryFacts:
    _facts: dict

    def __post_init__(self):
        required = {"plan", "components", "rf", "oa", "tof", "members", "poses", "relatives", "rf_topologies", "rf_bounds", "opening", "rf_drives"}
        if not isinstance(self._facts, Mapping) or set(self._facts) != required:
            raise ValueError("split renderer requires complete admitted physical facts")
        object.__setattr__(self, "_facts", copy.deepcopy(dict(self._facts)))

    @property
    def document(self):
        return copy.deepcopy(self._facts)
