"""Strict scalar, vector and direction checks for declared source phase space."""
from __future__ import annotations

from dataclasses import dataclass
import math
from typing import Any, Sequence
from msplatform.contracts.machine_contracts import ModelContractError


def finite_source_value(value: Any, label: str) -> float:
    if type(value) not in (int, float) or not math.isfinite(float(value)):
        raise ModelContractError(f"{label} must be finite")
    return float(value)


def finite_source_vector(value: Any, count: int | None, label: str) -> list[float]:
    """Validate a nonempty finite JSON list, optionally with an exact length."""
    if not isinstance(value, list) or not value or (count is not None and len(value) != count):
        expected = f"{count} values" if count is not None else "at least one value"
        raise ModelContractError(f"{label} must contain {expected}")
    return [finite_source_value(item, label) for item in value]


def source_vector3(values: Sequence[float], label: str) -> tuple[float, float, float]:
    if not isinstance(values, (list, tuple)) or len(values) != 3:
        raise ModelContractError(f"{label} must contain three values")
    return tuple(finite_source_value(value, label) for value in values)


def normalize_source_direction(values: Sequence[float]) -> tuple[float, float, float]:
    """Normalize one MR adapter direction before FLY2 serialization."""
    norm = math.sqrt(sum(value * value for value in values))
    if not math.isfinite(norm) or norm <= 0.0:
        raise ModelContractError("source direction must be nonzero")
    return tuple(value / norm for value in values)


def _project_phase_space_vector3(values: Sequence[float], label: str) -> tuple[float, float, float]:
    if len(values) != 3:
        raise ModelContractError(f"{label} must have exactly three project-frame components")
    result = tuple(float(value) for value in values)
    if not all(math.isfinite(value) for value in result):
        raise ModelContractError(f"{label} must be finite")
    return result


def _project_phase_space_direction(values: Sequence[float], label: str) -> tuple[float, float, float]:
    vector = _project_phase_space_vector3(values, label)
    norm = math.sqrt(sum(value * value for value in vector))
    if norm <= 0.0:
        raise ModelContractError(f"{label} must be nonzero")
    return tuple(value / norm for value in vector)


@dataclass(frozen=True)
class ProjectPhaseSpaceState:
    """One position and nonzero velocity in the declared project frame."""

    position_mm: tuple[float, float, float]
    velocity_mm_per_us: tuple[float, float, float]

    def __post_init__(self) -> None:
        _project_phase_space_vector3(self.position_mm, "phase-space position")
        _project_phase_space_direction(self.velocity_mm_per_us, "phase-space velocity")

    @property
    def unit_direction_project(self) -> tuple[float, float, float]:
        return _project_phase_space_direction(self.velocity_mm_per_us, "phase-space velocity")
