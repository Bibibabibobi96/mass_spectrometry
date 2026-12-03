"""Explicit request for one governed RF round-rod field screen."""
from dataclasses import dataclass
from typing import Any, Mapping
from pathlib import Path


@dataclass(frozen=True)
class RoundRodFieldRequest:
    design_profile_id: str
    field_screen: Mapping[str, Any] | Path

    def __post_init__(self):
        if self.design_profile_id not in {'hexapole_no_acceleration_full_length', 'octupole_no_acceleration_full_length'}:
            raise ValueError('round-rod field screen requires a registered six- or eight-pole baseline')
        if not isinstance(self.field_screen, (Mapping, Path)):
            raise ValueError('field_screen requires an explicit mapping or author file path')
