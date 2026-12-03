"""Explicit requests for ideal and measured-field RF transport."""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class RFIdealTransportRequest:
    design_profile_id: str


@dataclass(frozen=True)
class RFRoundRodTransportRequest:
    design_profile_id: str
    field_screen_manifest: Mapping[str, Any]
