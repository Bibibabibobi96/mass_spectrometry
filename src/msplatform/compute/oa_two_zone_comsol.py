"""Direct original two-zone OA–TOF COMSOL particle calculation."""
from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class OaTwoZoneComsolRequest:
    resolved_contract: Mapping[str, Any]
    analysis_contract: Mapping[str, Any]
    particle_source_record: Mapping[str, Any]
    particle_source_validation_record: Mapping[str, Any]
    particle_source_seed: int
