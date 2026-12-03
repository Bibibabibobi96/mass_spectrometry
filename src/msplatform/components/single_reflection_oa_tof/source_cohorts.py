"""Deterministic detector-blind source cohort assignment."""
from __future__ import annotations
import hashlib
from dataclasses import dataclass
from typing import Iterable, Sequence


@dataclass(frozen=True)
class CohortAssignment:
    """Deterministic detector-blind assignment for one particle identifier."""

    particle_id: int
    role: str


def assign_detector_blind_cohorts(
    particle_ids: Iterable[int], *, salt: str,
    role_upper_bounds: Sequence[tuple[str, float]] | None = None,
) -> tuple[CohortAssignment, ...]:
    """Split unique IDs by SHA-256 without consulting any detector-level outcome."""

    if not salt:
        raise ValueError("cohort salt must be non-empty")
    bounds = role_upper_bounds or (
        ("development", 0.50),
        ("validation", 0.70),
        ("optimization", 0.85),
        ("locked_test", 1.00),
    )
    if (
        len(bounds) != 4
        or tuple(role for role, _ in bounds) != (
            "development", "validation", "optimization", "locked_test"
        )
        or any(
            not isinstance(upper, float) or not 0.0 < upper <= 1.0
            for _, upper in bounds
        )
        or any(current[1] >= following[1] for current, following in zip(bounds, bounds[1:]))
        or bounds[-1][1] != 1.0
    ):
        raise ValueError("cohort role upper bounds must be increasing and end at 1.0")
    result: list[CohortAssignment] = []
    seen: set[int] = set()
    for particle_id in particle_ids:
        identifier = int(particle_id)
        if identifier < 1 or identifier in seen:
            raise ValueError("particle IDs must be unique positive integers")
        seen.add(identifier)
        bucket = int.from_bytes(
            hashlib.sha256(f"{salt}:{identifier}".encode("utf-8")).digest()[:8],
            "big",
        ) / 2**64
        role = next(role for role, upper in bounds if bucket < upper)
        result.append(CohortAssignment(identifier, role))
    if not result:
        raise ValueError("at least one particle ID is required")
    return tuple(result)
