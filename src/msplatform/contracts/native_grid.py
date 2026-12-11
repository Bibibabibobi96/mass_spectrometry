"""Validate scalar grid spacing, generation-grid quantum and exact cell extents.

Historical consumers retain their own pitch contracts and do not call these
new-grid-only checks. No geometry, PA parser or solver is owned here.
"""
from __future__ import annotations
import math
from typing import Any, Mapping
from msplatform.contracts.machine_contracts import ModelContractError

def validate_scalar_grid_pitch_mm(grid: dict[str, Any]) -> list[float]:
    """Require current scalar-grid spacing [dx, dy, dz] in mm; no scalar fallback."""
    pitch = grid.get("pitch_mm")
    if not isinstance(pitch, list) or len(pitch) != 3 or any(
            isinstance(v, bool) or not isinstance(v, (int, float))
            or not math.isfinite(v) or v <= 0 for v in pitch):
        raise ValueError("pitch_mm must be [dx, dy, dz] with finite positive numeric spacing")
    return [float(v) for v in pitch]


def validate_generation_grid_pitch(contract: Mapping[str, Any], pitch_mm: object) -> float:
    """Validate new target spacing against the contract quantum; never round a grid.

    Historical PA consumers do not call this generation-only check. Eight ULPs
    allow binary representation of an integer ratio, not a physical tolerance.
    """
    try:
        quantum = contract["simion"]["numerical_profiles"]["grid_generation"]["spacing_quantum_mm"]
    except (KeyError, TypeError) as error:
        raise ModelContractError("new grid requires its spacing_quantum_mm contract") from error
    if (isinstance(quantum, bool) or not isinstance(quantum, (int, float))
            or not math.isfinite(quantum) or quantum <= 0):
        raise ModelContractError("spacing_quantum_mm must be finite and positive")
    if (not isinstance(pitch_mm, list) or len(pitch_mm) != 3
            or any(isinstance(v, bool) or not isinstance(v, (int, float))
                   or not math.isfinite(v) or v <= 0 for v in pitch_mm)):
        raise ModelContractError("new grid pitch must contain three finite positive numeric spacings")
    for value in pitch_mm:
        ratio = value / quantum
        if not math.isfinite(ratio):
            raise ModelContractError("new grid spacing/quantum ratio must be finite")
        multiple = round(ratio)
        if multiple < 1 or abs(ratio - multiple) > 8 * math.ulp(ratio):
            raise ModelContractError("new grid spacing must be a positive integer multiple of spacing_quantum_mm")
    return float(quantum)


def _grid_shape(box: list[float], mesh: list[float]) -> list[int]:
    shape: list[int] = []
    for axis in range(3):
        cells = (box[axis + 3] - box[axis]) / mesh[axis]
        rounded = round(cells)
        if abs(cells - rounded) > 1e-8:
            raise ModelContractError("native corridor extent is not aligned to its mesh")
        shape.append(int(rounded) + 1)
    return shape
