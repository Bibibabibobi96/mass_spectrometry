"""Strict scalar, vector and direction checks for declared source phase space."""
from __future__ import annotations

import math
from typing import Any, Sequence
from msplatform.contracts.machine_contracts import CandidateContractError


def finite_source_value(value: Any, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(float(value)):
        raise CandidateContractError(f"{label} must be finite")
    return float(value)


def source_vector3(values: Sequence[float], label: str) -> tuple[float, float, float]:
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        raise CandidateContractError(f"{label} must contain three values")
    return tuple(finite_source_value(value, label) for value in values)


def normalize_source_direction(values: Sequence[float]) -> tuple[float, float, float]:
    """Normalize one MR adapter direction before FLY2 serialization."""
    norm = math.sqrt(sum(value * value for value in values))
    if not math.isfinite(norm) or norm <= 0.0:
        raise CandidateContractError("source direction must be nonzero")
    return tuple(value / norm for value in values)
