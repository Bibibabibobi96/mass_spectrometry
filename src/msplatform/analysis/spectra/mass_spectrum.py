"""Pure paired spectrum tables and centroid estimates in explicit recorded units.

Inputs are selected detector-hit tables in us/mm with original integer IDs.
Selection, provenance, file I/O and figures belong to the application boundary.
"""
from __future__ import annotations

from typing import Any, Mapping
import numpy as np
import pandas as pd

from msplatform.analysis.spectra import calibration
from msplatform.analysis.peak_metrics import AnalysisSettings, compare_peak_shapes, compute_detector_metrics


def compute_mass_spectrum_tables(species: list[dict[str, Any]],
                                 particles_by_species: Mapping[str, Mapping[str, pd.DataFrame]], *,
                                 solver_order: tuple[str, str]) -> dict[str, Any]:
    """Compare a declared pair with unchanged equal-centroid-weight calibration.

    Return distinct in-memory tables and small calibration/sample estimates.
    Caller-provided solver labels are identities, not implementation selectors.
    """
    if len(solver_order) != 2 or len(set(solver_order)) != 2:
        raise ValueError("a distinct ordered pair of solver labels is required")
    combined_frames: list[pd.DataFrame] = []
    summary_rows: list[dict[str, Any]] = []
    peak_shape_rows: list[dict[str, Any]] = []
    for item in species:
        species_id = str(item["species_id"])
        mass = float(item["mass_amu"])
        charge = int(item["charge_state"])
        mz = float(item["mz"])
        emitted = int(item["particle_count"])
        abundance = float(item["relative_abundance"])
        solver_frames = {solver: particles_by_species[species_id][solver].copy()
                         for solver in solver_order}
        for solver, frame in solver_frames.items():
            if len(frame) < 3:
                raise ValueError(f"{solver} {species_id} has fewer than three hits")
            if len(frame) > emitted:
                raise ValueError(f"{solver} {species_id} has more hits than emitted particles")
        comparison, _ = compare_peak_shapes(
            solver_frames[solver_order[0]]["tof_us"].to_numpy(dtype=float),
            solver_frames[solver_order[1]]["tof_us"].to_numpy(dtype=float),
            AnalysisSettings(),
        )
        peak_shape_rows.append(
            {
                "species_id": species_id,
                "mz": mz,
                "left_particles": comparison["left_particles"],
                "right_particles": comparison["right_particles"],
                "mean_tof_difference_right_minus_left_ns": comparison[
                    "mean_tof_difference_right_minus_left_ns"
                ],
                "standardized_kde_overlap": comparison[
                    "standardized_kde_overlap"
                ],
                "standardized_ks_distance": comparison[
                    "standardized_ks_distance"
                ],
                "standardized_ks_pvalue": comparison[
                    "standardized_ks_pvalue"
                ],
            }
        )
        for solver, frame in solver_frames.items():
            frame["solver"] = solver
            frame["species_id"] = species_id
            frame["mass_amu"] = mass
            frame["charge_state"] = charge
            frame["mz"] = mz
            frame["relative_abundance"] = abundance
            combined_frames.append(frame)
            mean_tof = float(frame["tof_us"].mean())
            std_tof = float(frame["tof_us"].std(ddof=1))
            summary_rows.append(
                {
                    "solver": solver,
                    "species_id": species_id,
                    "mass_amu": mass,
                    "charge_state": charge,
                    "mz": mz,
                    "emitted": emitted,
                    "detected": int(len(frame)),
                    "transmission": float(len(frame) / emitted),
                    "mean_tof_us": mean_tof,
                    "std_tof_ns": 1000.0 * std_tof,
                    "centroid_standard_error_ns": 1000.0 * std_tof / np.sqrt(len(frame)),
                    "relative_abundance": abundance,
                    **compute_detector_metrics(
                        frame["detector_x_mm"].to_numpy(dtype=float),
                        frame["detector_y_mm"].to_numpy(dtype=float),
                    ),
                }
            )

    particles = pd.concat(combined_frames, ignore_index=True, sort=False)
    summary = pd.DataFrame(summary_rows)
    peak_shapes = pd.DataFrame(peak_shape_rows).sort_values("mz").reset_index(drop=True)
    calibrations: dict[str, Any] = {}
    fit_samples: dict[str, Any] = {}
    for solver in solver_order:
        selected = summary[summary["solver"] == solver].sort_values("mz")
        fit_samples[solver] = {
            "sample_count": len(selected),
            "weight_sum": float(len(selected)),
            "effective_sample_count": float(len(selected)),
            "particle_count_by_species": {
                str(row["species_id"]): int(row["detected"])
                for _, row in selected.iterrows()
            },
        }
        fit = calibration.fit_calibration(selected["mean_tof_us"].to_numpy(), selected["mz"].to_numpy())
        calibrations[solver] = {
            key: value for key, value in fit.items()
            if not isinstance(value, np.ndarray)
        }
        summary.loc[selected.index, "calibrated_centroid_mz"] = fit["fitted_mz"]
        summary.loc[selected.index, "calibration_residual_mz"] = fit["residual_mz"]
        summary.loc[selected.index, "calibration_residual_ppm"] = (
            1.0e6 * fit["residual_mz"] / selected["mz"].to_numpy()
        )
        mask = particles["solver"] == solver
        particles.loc[mask, "calibrated_mz"] = (
            fit["slope_sqrt_mz_per_us"] * particles.loc[mask, "tof_us"]
            + fit["intercept_sqrt_mz"]
        ) ** 2

    pivot = summary.pivot(index="species_id", columns="solver", values="mean_tof_us")
    summary["mean_tof_difference_right_minus_left_ns"] = summary["species_id"].map(
        1000.0 * (pivot[solver_order[1]] - pivot[solver_order[0]])
    )
    centroid_x = summary.pivot(
        index="species_id", columns="solver", values="impact_centroid_x_mm"
    )
    centroid_y = summary.pivot(
        index="species_id", columns="solver", values="impact_centroid_y_mm"
    )
    centroid_distance = np.hypot(
        centroid_x[solver_order[1]] - centroid_x[solver_order[0]],
        centroid_y[solver_order[1]] - centroid_y[solver_order[0]],
    )
    summary["cross_solver_centroid_distance_mm"] = summary["species_id"].map(
        centroid_distance
    )
    summary = summary.sort_values(["mz", "solver"]).reset_index(drop=True)
    mass_axis_centroids = {}
    for item in species:
        species_id, nominal = str(item["species_id"]), float(item["mz"])
        peak = particles.loc[particles["species_id"] == species_id]
        mass_axis_centroids[species_id] = {
            solver: float((peak.loc[peak["solver"] == solver, "calibrated_mz"] - nominal).mean())
            for solver in solver_order
        }
    return {"mass_axis_centroids": mass_axis_centroids,
            "particles": particles, "species": summary,
            "peak_shape_comparisons": peak_shapes, "calibration": calibrations,
            "fit_samples": fit_samples}
