"""Authoritative continuous OA–MR original-birth flight request."""
from dataclasses import dataclass
from typing import Any, Mapping


@dataclass(frozen=True)
class OaMrContinuousFlightRequest:
    """Bind the exact scientific request independently of deployment and Store."""

    request: Mapping[str, Any]
