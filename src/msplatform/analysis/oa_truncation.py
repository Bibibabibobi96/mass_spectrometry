"""Matched-population source and detector truncation statistics for OA-TOF."""
from __future__ import annotations

from typing import Any
import numpy as np
import pandas as pd

from msplatform.analysis.peak_metrics import (
    AnalysisSettings, bootstrap_resolution_distribution, compute_peak_metrics,
)


def _family_masks(
    mode: dict[str, Any], frame: pd.DataFrame, family: str, *, source_center: float
) -> list[tuple[str, float, np.ndarray]]:
    diagnostic = mode["truncation_diagnostic"]
    if family == "energy":
        values = frame["initial_energy_eV"].to_numpy()
        result = []
        for low, high in diagnostic["energy_windows_ev"]:
            if low is None:
                result.append(("all", np.inf, np.ones(len(frame), dtype=bool)))
            else:
                result.append((f"{low:g}-{high:g} eV", float(high - low), (values >= low) & (values <= high)))
        return result
    if family == "radius":
        radius = np.hypot(frame["detector_x_mm"], frame["detector_y_mm"])
        return [
            (f"r <= {limit:g} mm", float(limit), radius <= float(limit))
            for limit in diagnostic["active_radius_limits_mm"]
        ]
    if family == "source_z":
        z = frame["initial_z_mm"].to_numpy()
        return [
            (
                f"z width {width:g} mm", float(width),
                np.abs(z - source_center) <= 0.5 * float(width),
            )
            for width in diagnostic["source_z_widths_mm"]
        ]
    raise ValueError(f"Unknown cut family: {family}")


def _evaluate_policy(
    frames: dict[str, pd.DataFrame],
    masks: dict[str, list[tuple[str, float, np.ndarray]]],
    family: str,
    policy: str,
    nominal_mass: float,
    resamples: int,
    seed: int,
    settings: AnalysisSettings,
) -> list[dict[str, Any]]:
    common_count = min(int(np.count_nonzero(mask)) for values in masks.values() for _, _, mask in values)
    if common_count < 20:
        raise ValueError(f"{family}/{policy} retains only {common_count} particles")
    records: list[dict[str, Any]] = []
    ordinal = 0
    for solver, frame in frames.items():
        for label, threshold, mask in masks[solver]:
            ordinal += 1
            tof = frame.loc[mask, "tof_us"].to_numpy()
            exact, _ = compute_peak_metrics(tof, nominal_mass, settings)
            bootstrap = bootstrap_resolution_distribution(
                tof,
                nominal_mass,
                resamples=resamples,
                seed=seed + ordinal,
                sample_size=common_count,
                replace=False,
                settings=settings,
            )
            median_r = bootstrap["resolution_median"]
            records.append(
                {
                    "family": family,
                    "acceptance_policy": policy,
                    "solver": solver,
                    "cut": label,
                    "threshold": threshold,
                    "retained": int(mask.sum()),
                    "retained_fraction": float(mask.mean()),
                    "matched_sample_size": common_count,
                    "exact_fwhm_mass_Da": exact["direct_fwhm_mass_Da"],
                    "exact_resolution": exact["mass_resolution"],
                    "matched_fwhm_mass_Da_median": nominal_mass / median_r,
                    "matched_fwhm_mass_Da_p2p5": nominal_mass / bootstrap["resolution_p97p5"],
                    "matched_fwhm_mass_Da_p97p5": nominal_mass / bootstrap["resolution_p2p5"],
                    "matched_resolution_median": median_r,
                    "tof_skewness": exact["tof_skewness"],
                    "tof_excess_kurtosis": exact["tof_excess_kurtosis"],
                    "tail_fraction_outside_3sigma": exact["tail_fraction_outside_3sigma"],
                    "significant_kde_modes": exact["significant_kde_modes"],
                }
            )
    return records


def _common_intersection_masks(
    left_masks: list[tuple[str, float, np.ndarray]],
    right_masks: list[tuple[str, float, np.ndarray]],
) -> list[tuple[str, float, np.ndarray]]:
    if [item[0] for item in left_masks] != [item[0] for item in right_masks]:
        raise ValueError("Radius cut labels differ across solvers")
    return [
        (left[0], left[1], left[2] & right[2])
        for left, right in zip(left_masks, right_masks, strict=True)
    ]
