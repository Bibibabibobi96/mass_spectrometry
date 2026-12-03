"""Numerical comparison of paired recorded axial fields and potential gradients."""
from __future__ import annotations

import numpy as np
import pandas as pd

from msplatform.analysis.field_comparison import merge_complete_samples


KEY_COLUMNS = ["region", "sample_index", "x_mm", "y_mm", "z_mm"]


def analyze_longitudinal_axis_frames(comsol: pd.DataFrame, simion: pd.DataFrame) -> dict[str, dict]:
    """Integrate the original complete sample pairs and compare potential gradients."""
    required_comsol = set(KEY_COLUMNS + ["potential_V", "Ez_V_per_m"])
    required_simion = set(KEY_COLUMNS + ["Ez_V_per_m"])
    if not required_comsol.issubset(comsol.columns):
        raise ValueError("COMSOL axis profile lacks required columns")
    if not required_simion.issubset(simion.columns):
        raise ValueError("SIMION axis profile lacks required columns")
    merged = merge_complete_samples(
        comsol,
        simion,
        keys=KEY_COLUMNS,
        left_label="COMSOL",
        right_label="SIMION",
        suffixes=("_COMSOL", "_SIMION"),
    )

    result: dict[str, dict] = {}
    for region, frame in merged.groupby("region", sort=False):
        frame = frame.sort_values("z_mm")
        z_m = frame["z_mm"].to_numpy(dtype=float) * 1.0e-3
        comsol_ez = frame["Ez_V_per_m_COMSOL"].to_numpy(dtype=float)
        simion_ez = frame["Ez_V_per_m_SIMION"].to_numpy(dtype=float)
        potential = frame["potential_V"].to_numpy(dtype=float)
        if len(frame) < 5 or not np.all(np.diff(z_m) > 0):
            raise ValueError(f"Region {region!r} needs at least five increasing z samples")
        potential_gradient_ez = -np.gradient(potential, z_m, edge_order=2)
        interior = slice(2, -2)
        cross_solver_delta = simion_ez - comsol_ez
        interpolation_delta = potential_gradient_ez - comsol_ez
        cross_solver_rms = float(np.sqrt(np.mean(cross_solver_delta**2)))
        interpolation_rms = float(
            np.sqrt(np.mean(interpolation_delta[interior] ** 2))
        )
        result[str(region)] = {
            "samples": int(len(frame)),
            "z_min_mm": float(frame["z_mm"].iloc[0]),
            "z_max_mm": float(frame["z_mm"].iloc[-1]),
            "simion_minus_comsol_ez_mean_V_per_m": float(
                np.mean(cross_solver_delta)
            ),
            "simion_minus_comsol_ez_rms_V_per_m": cross_solver_rms,
            "simion_minus_comsol_ez_max_abs_V_per_m": float(
                np.max(np.abs(cross_solver_delta))
            ),
            "integrated_ez_COMSOL_V": float(np.trapezoid(comsol_ez, z_m)),
            "integrated_ez_SIMION_V": float(np.trapezoid(simion_ez, z_m)),
            "integrated_ez_SIMION_minus_COMSOL_V": float(
                np.trapezoid(cross_solver_delta, z_m)
            ),
            "comsol_endpoint_potential_drop_V": float(
                potential[0] - potential[-1]
            ),
            "comsol_potential_gradient_minus_direct_ez_rms_V_per_m": (
                interpolation_rms
            ),
            "comsol_gradient_rms_fraction_of_cross_solver_rms": (
                float(interpolation_rms / cross_solver_rms)
                if cross_solver_rms > np.finfo(float).eps
                else None
            ),
        }
    return result
