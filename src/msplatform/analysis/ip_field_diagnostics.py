"""Analyze read-only native PA samples; fits diagnose fields and never replace them."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from msplatform.io.file_identity import file_sha256


NUMERIC_COLUMNS = ("t_us", "x_mm", "y_mm", "z_mm", "potential_v", "ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm")
PRODUCER_SOURCE_PATH = Path(__file__).resolve()
# Capture at module import: a later worktree edit must not relabel the source
# that this process actually loaded as though it were the newly edited file.
PRODUCER_SOURCE_SHA256 = file_sha256(PRODUCER_SOURCE_PATH)


def field_gu_to_v_per_mm(field_v_per_gu: np.ndarray, grid_mm: float) -> np.ndarray:
    """Convert official negative-gradient field components once, preserving sign."""
    if not math.isfinite(grid_mm) or grid_mm <= 0:
        raise ValueError("grid_mm must be positive and finite")
    field = np.asarray(field_v_per_gu, dtype=float)
    if not np.isfinite(field).all():
        raise ValueError("nonfinite native electric field")
    return field / grid_mm


def fit_transverse_quadratic(rows: list[dict], radius_mm: float) -> dict[str, Any]:
    """Fit phi=a0+ay*y+az*z+ayy*y²+ayz*y*z+azz*z² inside a circle.

    Input potentials are native PA samples [V], positions [mm]. Electrode nodes
    remain recorded but are excluded from this diagnostic least-squares fit.
    No threshold or convergence classification is attached to the residual.
    """
    selected = [r for r in rows if not r["electrode"] and math.hypot(r["y_mm"], r["z_mm"]) <= radius_mm + 1e-12]
    if len(selected) < 6:
        raise ValueError("quadratic fit needs at least six vacuum samples")
    y = np.array([r["y_mm"] for r in selected]); z = np.array([r["z_mm"] for r in selected])
    potential = np.array([r["potential_v"] for r in selected])
    matrix = np.column_stack((np.ones_like(y), y, z, y*y, y*z, z*z))
    if not np.isfinite(matrix).all() or not np.isfinite(potential).all():
        raise ValueError("nonfinite quadratic fit input")
    coefficients, _, rank, _ = np.linalg.lstsq(matrix, potential, rcond=None)
    if rank != 6:
        raise ValueError("quadratic fit sample geometry is rank deficient")
    residual = potential - matrix @ coefficients
    return {"sample_count": len(selected), "radius_mm": radius_mm,
            "phi0_v": float(coefficients[0]), "linear_y_v_per_mm": float(coefficients[1]),
            "linear_z_v_per_mm": float(coefficients[2]),
            "curvature_yy_v_per_mm2": float(2*coefficients[3]),
            "mixed_yz_v_per_mm2": float(coefficients[4]),
            "curvature_zz_v_per_mm2": float(2*coefficients[5]),
            "residual_rms_v": float(np.sqrt(np.mean(residual**2))), "qualification": "diagnostic_only_no_pass_threshold"}


def parse_field_samples(raw: list[dict], config: dict) -> list[dict]:
    """Validate explicit native-field observations without resolving any files."""
    if not raw or len(raw) > config["maximum_samples"]:
        raise ValueError("empty or over-budget native field samples")
    stages = {r["stage_id"] for r in config["stages"]}
    sections = {r["section_id"] for r in config["sections"]}
    rows, seen = [], set()
    for row in raw:
        if row["stage_id"] not in stages or row["sample_kind"] not in {"axial", "orthogonal", "cross_section"}:
            raise ValueError("unknown native field stage/sample kind")
        if row["section_id"] not in sections | {"axis", "lp_exit"}:
            raise ValueError("unknown native field section")
        parsed = {**row, **{key: float(row[key]) for key in NUMERIC_COLUMNS}}
        if not all(math.isfinite(parsed[key]) for key in NUMERIC_COLUMNS) or row["electrode"] not in {"0", "1"}:
            raise ValueError("nonfinite field sample or invalid electrode mask")
        parsed["electrode"] = int(row["electrode"])
        identity = tuple(parsed[key] for key in ("stage_id", "section_id", "sample_kind", "x_mm", "y_mm", "z_mm"))
        if identity in seen:
            raise ValueError("duplicate native field sample")
        seen.add(identity); rows.append(parsed)
    return rows
