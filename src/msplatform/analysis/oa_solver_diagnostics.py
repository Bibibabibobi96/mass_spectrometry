"""Pure OA reference timing, measured scaling and field-sample diagnostics."""
from __future__ import annotations

import math
from typing import Any

import numpy as np
import pandas as pd


def calculate_pulse_timing(
    frame: pd.DataFrame,
    *,
    source_center_x_mm: float,
    target_origin_x_mm: float,
) -> dict[str, float]:
    required = {"instrument_time_us", "velocity_x_m_s"}
    missing = required - set(frame.columns)
    if missing:
        raise ValueError(f"Canonical handoff CSV misses columns: {sorted(missing)}")
    if frame.empty or not np.isfinite(frame[list(required)].to_numpy()).all():
        raise ValueError("Canonical handoff timing inputs must be finite and nonempty")
    entry_to_center_mm = source_center_x_mm - target_origin_x_mm
    mean_velocity_mm_us = float(frame["velocity_x_m_s"].mean() / 1000.0)
    if entry_to_center_mm <= 0 or mean_velocity_mm_us <= 0:
        raise ValueError("Effective entry-plane timing inputs are invalid")
    mean_handoff_us = float(frame["instrument_time_us"].mean())
    return {
        "mean_handoff_time_us": mean_handoff_us,
        "mean_injection_velocity_mm_per_us": mean_velocity_mm_us,
        "entry_to_source_center_mm": entry_to_center_mm,
        "pulse_time_us": mean_handoff_us + entry_to_center_mm / mean_velocity_mm_us,
    }


def line_fit(frame: pd.DataFrame, value_column: str) -> dict[str, float]:
    x = frame["particle_count"].to_numpy(dtype=float)
    y = frame[value_column].to_numpy(dtype=float)
    if x.size < 2 or np.ptp(x) == 0:
        raise ValueError("Linear fit needs at least two distinct particle counts")
    slope, intercept = np.polyfit(x, y, 1)
    residual = y - (intercept + slope * x)
    total = y - np.mean(y)
    denominator = float(np.sum(total**2))
    r_squared = (
        1.0 - float(np.sum(residual**2)) / denominator
        if denominator > 0
        else 1.0
    )
    return {
        "intercept_seconds": float(intercept),
        "slope_seconds_per_particle": float(slope),
        "r_squared": r_squared,
    }


def build_benchmark_metrics(
    samples: pd.DataFrame,
    *,
    run_id: str,
    mass_amu: float,
    charge_state: int,
    simion_repeats: int,
) -> dict[str, Any]:
    required = {"solver", "particle_count", "wall_seconds"}
    missing = required - set(samples.columns)
    if missing:
        raise ValueError(f"Timing samples miss columns: {sorted(missing)}")
    comsol = samples[samples["solver"] == "COMSOL"]
    simion = samples[samples["solver"] == "SIMION"]
    if "particle_seconds" not in comsol:
        raise ValueError("Timing samples miss COMSOL particle_seconds")
    return {
        "schema_version": 1,
        "role": "oa_tof_single_mass_scaling_benchmark",
        "run_id": run_id,
        "mass_amu": mass_amu,
        "charge_state": charge_state,
        "particle_counts": sorted(
            int(value) for value in samples["particle_count"].unique()
        ),
        "simion_repeats": simion_repeats,
        "comsol_wall_fit": line_fit(comsol, "wall_seconds"),
        "comsol_particle_fit": line_fit(comsol, "particle_seconds"),
        "simion_wall_fit": line_fit(simion, "wall_seconds"),
    }


def mass_spectrum_max_tof_us(mode: dict, reference_mass_amu: float) -> float:
    masses = [float(species["mass_amu"]) for species in mode["species"]]
    if not masses or min(masses) <= 0 or reference_mass_amu <= 0:
        raise ValueError("Masses used for TOF scaling must be positive")
    return float(math.ceil(90.0 * math.sqrt(max(masses) / reference_mass_amu)))


def compare_field_samples(left: dict[str, np.ndarray], right: dict[str, np.ndarray]) -> dict[str, float | int]:
    if set(left) != set(right):
        raise ValueError("Field report sample coverage differs")
    relative: list[float] = []
    maximum_absolute = 0.0
    for key in sorted(left):
        difference = float(np.linalg.norm(right[key] - left[key]))
        scale = max(float(np.linalg.norm(left[key])), float(np.linalg.norm(right[key])))
        maximum_absolute = max(maximum_absolute, difference)
        relative.append(difference / scale if scale > np.finfo(float).eps else 0.0)
    return {
        "sample_points": len(left),
        "max_symmetric_relative_difference": max(relative),
        "max_absolute_difference_V_per_mm": maximum_absolute,
    }
