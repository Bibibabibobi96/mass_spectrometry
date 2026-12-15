"""Validate scalar grid spacing, generation-grid quantum and exact cell extents.

Historical consumers retain their own pitch contracts and do not call these
new-grid-only checks. No geometry, PA parser or solver is owned here.
"""
from __future__ import annotations
import math
import copy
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


def validate_active_box_mm(box: Any, grid: dict[str, Any]) -> list[list[float]]:
    """Require a finite 3-D takeover box with full native gradient support halo."""
    if not isinstance(box, list) or len(box) != 3 or any(
            not isinstance(axis, list) or len(axis) != 2 or any(
                isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v)
                for v in axis) or axis[0] >= axis[1] for axis in box):
        raise ValueError("active_box_mm must contain three finite increasing [min,max] bounds")
    pitch = validate_scalar_grid_pitch_mm(grid)
    origin, dimensions = grid.get("origin_mm"), grid.get("dimensions")
    if not isinstance(origin, list) or len(origin) != 3 or any(
            isinstance(v, bool) or not isinstance(v, (int, float)) or not math.isfinite(v) for v in origin):
        raise ValueError("refinement grid requires three finite origin_mm coordinates")
    if not isinstance(dimensions, list) or len(dimensions) != 3 or any(
            isinstance(v, bool) or not isinstance(v, int) or v < 3 for v in dimensions):
        raise ValueError("refinement grid requires three integer dimensions with support halo")
    for a, (lower, upper) in enumerate(box):
        qlo, qhi = (lower-origin[a])/pitch[a], (upper-origin[a])/pitch[a]
        if not all(math.isfinite(q) for q in (qlo, qhi)) or (
                math.floor(qlo)-1 < 0 or math.ceil(qhi)+1 >= dimensions[a]):
            raise ValueError(f"refinement active_box_mm axis {a} lacks floor-1..ceil+1 support halo")
    return [[float(v) for v in axis] for axis in box]


def validate_native_active_box(box: Any, grid: dict[str, Any]) -> list[list[float]]:
    """Allow x-axis support across the symmetry plane, never across the outer faces."""
    if (not isinstance(box, list) or len(box) != 3 or not isinstance(box[0], list)
            or len(box[0]) != 2 or any(isinstance(v, bool) or not isinstance(v, (int, float))
                                    or not math.isfinite(v) for v in box[0]) or box[0][0] >= box[0][1]):
        raise ValueError("invalid native active_box_mm")
    mirrored = copy.deepcopy(box)
    extent = max(abs(v) for v in box[0])
    # Validate y/z unchanged; x lower halo is supplied by the actual native mirror.
    mirrored[0] = [0, extent]
    support_grid = copy.deepcopy(grid)
    support_grid["origin_mm"][0] = -grid["pitch_mm"][0]
    support_grid["dimensions"][0] += 1
    validate_active_box_mm(mirrored, support_grid)
    return [[float(v) for v in axis] for axis in box]
