"""Recorded paired mass-spectrum figures; numerical products are supplied."""
from __future__ import annotations

from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
from matplotlib.lines import Line2D
import numpy as np
import pandas as pd


def plot_mass_detector_landings(
    particles: pd.DataFrame,
    summary: pd.DataFrame,
    species: list[dict[str, Any]],
    output: Path,
) -> None:
    """Overlay COMSOL/SIMION detector impacts in one panel per mass."""

    coordinates = particles[["detector_x_mm", "detector_y_mm"]].to_numpy(dtype=float)
    if not np.all(np.isfinite(coordinates)):
        raise ValueError("Mass-spectrum detector coordinates contain non-finite values")
    extent = 1.08 * max(1.0, float(np.max(np.abs(coordinates))))
    column_count = min(3, len(species))
    row_count = int(np.ceil(len(species) / column_count))
    figure, grid = plt.subplots(
        row_count,
        column_count,
        figsize=(5.4 * column_count, 4.5 * row_count),
        constrained_layout=True,
        squeeze=False,
    )
    axes = grid.ravel()
    colors = {"COMSOL": "#1f77b4", "SIMION": "#d62728"}
    for axis, item in zip(axes, species, strict=False):
        species_id = str(item["species_id"])
        nominal = float(item["mz"])
        peak = particles.loc[particles["species_id"] == species_id]
        peak_summary = summary.loc[summary["species_id"] == species_id].set_index("solver")
        for solver in ("COMSOL", "SIMION"):
            solver_peak = peak.loc[peak["solver"] == solver]
            if solver == "COMSOL":
                axis.scatter(
                    solver_peak["detector_x_mm"], solver_peak["detector_y_mm"],
                    s=13, alpha=0.42, color=colors[solver], edgecolors="none",
                )
                centroid_marker = "X"
            else:
                axis.scatter(
                    solver_peak["detector_x_mm"], solver_peak["detector_y_mm"],
                    s=13, alpha=0.55, facecolors="none", edgecolors=colors[solver],
                    linewidths=0.65,
                )
                centroid_marker = "P"
            axis.scatter(
                peak_summary.loc[solver, "impact_centroid_x_mm"],
                peak_summary.loc[solver, "impact_centroid_y_mm"],
                marker=centroid_marker, s=75, linewidths=1.3,
                color=colors[solver], edgecolors="white", zorder=5,
            )
        axis.axhline(0.0, color="0.55", linewidth=0.8, linestyle="-.")
        axis.axvline(0.0, color="0.55", linewidth=0.8, linestyle="-.")
        axis.text(
            0.03, 0.97,
            f"RMS r C/S="
            f"{peak_summary.loc['COMSOL', 'impact_rms_radius_mm']:.3f}/"
            f"{peak_summary.loc['SIMION', 'impact_rms_radius_mm']:.3f} mm\n"
            f"centroid distance="
            f"{peak_summary['cross_solver_centroid_distance_mm'].iloc[0]:.3f} mm\n"
            f"N C/S={int(peak_summary.loc['COMSOL', 'detected'])}/"
            f"{int(peak_summary.loc['SIMION', 'detected'])}",
            transform=axis.transAxes, ha="left", va="top", fontsize=8,
            bbox={"facecolor": "white", "alpha": 0.72, "edgecolor": "none", "pad": 2},
        )
        axis.set(
            title=f"m/z {nominal:g} Th",
            xlim=(-extent, extent), ylim=(-extent, extent),
            xlabel="Detector local x (mm)", ylabel="Detector local y (mm)",
        )
        axis.set_aspect("equal", adjustable="box")
        axis.grid(True, alpha=0.2)
    for axis in axes[len(species):]:
        axis.set_axis_off()
    legend_handles = [
        Line2D([0], [0], marker="o", linestyle="none", markersize=6,
               markerfacecolor=colors["COMSOL"], markeredgecolor="none",
               label="COMSOL impacts"),
        Line2D([0], [0], marker="o", linestyle="none", markersize=6,
               markerfacecolor="none", markeredgecolor=colors["SIMION"],
               label="SIMION impacts"),
        Line2D([0], [0], marker="X", linestyle="none", markersize=8,
               markerfacecolor=colors["COMSOL"], markeredgecolor="white",
               label="COMSOL centroid"),
        Line2D([0], [0], marker="P", linestyle="none", markersize=8,
               markerfacecolor=colors["SIMION"], markeredgecolor="white",
               label="SIMION centroid"),
        Line2D([0], [0], color="0.55", linewidth=0.8, linestyle="-.",
               label="detector axes (x=0 or y=0)"),
    ]
    figure.legend(
        handles=legend_handles, loc="lower center", bbox_to_anchor=(0.5, -0.055),
        ncol=5, frameon=True, borderaxespad=0,
    )
    figure.suptitle("oa-TOF detector landing: COMSOL and SIMION")
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=180, bbox_inches="tight", facecolor="white")
    plt.close(figure)


def plot_mass_spectrum_comparison(particles: pd.DataFrame, summary: pd.DataFrame,
                                  peak_shapes: pd.DataFrame, species: list[dict[str, Any]],
                                  output_dir: Path, *, mass_axis_centroids: dict[str, dict[str, float]]) -> None:
    """Draw existing histograms and diagnostics without recomputing estimates."""
    colors = {"COMSOL": "#1f77b4", "SIMION": "#d62728"}
    species_count = len(species)
    column_count = min(3, species_count)
    row_count = int(np.ceil(species_count / column_count))
    fig, grid = plt.subplots(
        row_count, column_count, figsize=(5.4 * column_count, 4.0 * row_count),
        constrained_layout=True, squeeze=False,
    )
    axes = grid.ravel()
    for axis, item in zip(axes, species, strict=False):
        species_id = str(item["species_id"])
        nominal = float(item["mz"])
        peak = particles.loc[particles["species_id"] == species_id]
        offsets = peak["calibrated_mz"].to_numpy(dtype=float) - nominal
        bin_edges = np.histogram_bin_edges(offsets, bins="auto")
        for solver in ("COMSOL", "SIMION"):
            values = peak.loc[peak["solver"] == solver, "calibrated_mz"] - nominal
            axis.hist(
                values, bins=bin_edges, density=True, histtype="step", linewidth=1.7,
                color=colors[solver], label=solver,
            )
            axis.axvline(
                mass_axis_centroids[species_id][solver], color=colors[solver], linewidth=1.1,
                linestyle="--", alpha=0.9,
            )
        peak_summary = summary.loc[summary["species_id"] == species_id].set_index("solver")
        centroid_delta_ns = float(peak_summary["simion_minus_comsol_mean_tof_ns"].iloc[0])
        comsol_std_ns = float(peak_summary.loc["COMSOL", "std_tof_ns"])
        simion_std_ns = float(peak_summary.loc["SIMION", "std_tof_ns"])
        shape = peak_shapes.loc[peak_shapes["species_id"] == species_id].iloc[0]
        axis.text(
            0.03, 0.97,
            f"Δmean TOF={centroid_delta_ns:.3f} ns\n"
            f"σt COMSOL/SIMION={comsol_std_ns:.3f}/{simion_std_ns:.3f} ns\n"
            f"shape overlap={shape['standardized_kde_overlap']:.3f}; "
            f"KS={shape['standardized_ks_distance']:.3f}\n"
            f"N COMSOL/SIMION={int(peak_summary.loc['COMSOL', 'detected'])}/"
            f"{int(peak_summary.loc['SIMION', 'detected'])}",
            transform=axis.transAxes, ha="left", va="top", fontsize=8,
        )
        axis.axvline(0, color="0.4", linewidth=1)
        axis.set_title(f"m/z {nominal:g} Th")
        axis.set_xlabel("calibrated m/z - nominal (Th)")
        axis.set_ylabel("probability density (1/Th)")
        axis.grid(alpha=0.2)
    unused_axes = axes[species_count:]
    if len(unused_axes) > 0:
        centroid_axis = unused_axes[0]
        centroid_summary = (
            summary.loc[summary["solver"] == "COMSOL"]
            .sort_values("mz")
        )
        centroid_axis.plot(
            centroid_summary["mz"],
            centroid_summary["simion_minus_comsol_mean_tof_ns"],
            "o-", color="#6a3d9a", linewidth=1.5,
        )
        centroid_axis.axhline(0, color="0.4", linewidth=1)
        centroid_axis.set_title("cross-solver centroid closure")
        centroid_axis.set_xlabel("nominal m/z (Th)")
        centroid_axis.set_ylabel("SIMION - COMSOL mean TOF (ns)")
        centroid_axis.grid(alpha=0.25)
    for axis in unused_axes[1:]:
        axis.set_axis_off()
    legend_handles = [
        Line2D([0], [0], color=colors["COMSOL"], linewidth=1.7,
               label="COMSOL peak density"),
        Line2D([0], [0], color=colors["SIMION"], linewidth=1.7,
               label="SIMION peak density"),
        Line2D([0], [0], color="0.2", linewidth=1.1, linestyle="--",
               label="solver peak mean"),
        Line2D([0], [0], color="0.4", linewidth=1.0,
               label="nominal m/z (Δ(m/z)=0)"),
        Line2D([0], [0], color="#6a3d9a", linewidth=1.5, marker="o",
               label="SIMION − COMSOL mean TOF"),
    ]
    fig.legend(
        handles=legend_handles, loc="lower center", bbox_to_anchor=(0.5, -0.065),
        ncol=5, frameon=True, borderaxespad=0,
    )
    fig.suptitle("oa-TOF m/z peaks: same-sample centroid calibration")
    fig.savefig(output_dir / "mass_spectrum_comparison.png", dpi=180, bbox_inches="tight")
    plt.close(fig)
