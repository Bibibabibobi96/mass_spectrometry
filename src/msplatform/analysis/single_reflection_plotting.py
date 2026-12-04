"""Plots for normalized single-reflection peak reports."""
from pathlib import Path
from typing import Any

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from scipy import stats


def plot_single(
    frame: pd.DataFrame,
    metrics: dict[str, Any],
    spectra: dict[str, np.ndarray],
    label: str,
    output: Path,
    *,
    result_schema_version: int,
) -> None:
    resolution_key = {3: "mass_resolution", 4: "nominal_mass_resolution_fwhm"}[result_schema_version]
    figure, axes = plt.subplots(2, 2, figsize=(12.5, 8.0), constrained_layout=True)

    time_axis = axes[0, 0]
    time_axis.plot(
        spectra["time_grid_us"], spectra["time_density_normalized"], linewidth=1.8
    )
    time_axis.axhline(0.5, color="0.4", linestyle=":")
    time_axis.axvline(float(spectra["time_half_left_us"]), color="0.4", linestyle="--")
    time_axis.axvline(float(spectra["time_half_right_us"]), color="0.4", linestyle="--")
    time_axis.set(xlabel="TOF [us]", ylabel="Normalized intensity", title="Intensity-time spectrum")
    time_axis.grid(True, alpha=0.3)

    mass_axis = axes[0, 1]
    mass_axis.plot(
        spectra["mass_grid_Da"], spectra["mass_density_normalized"], linewidth=1.8
    )
    mass_axis.axhline(0.5, color="0.4", linestyle=":")
    mass_axis.axvline(float(spectra["mass_half_left_Da"]), color="0.4", linestyle="--")
    mass_axis.axvline(float(spectra["mass_half_right_Da"]), color="0.4", linestyle="--")
    mass_axis.set(
        xlabel="Nominal-relative apparent mass [Da]",
        ylabel="Normalized intensity",
        title=f"Direct FWHM={metrics['direct_fwhm_mass_Da']:.8g} Da; R={metrics[resolution_key]:.1f}",
    )
    mass_axis.grid(True, alpha=0.3)

    qq_axis = axes[1, 0]
    standardized = np.sort(
        (spectra["tof_us"] - np.mean(spectra["tof_us"]))
        / np.std(spectra["tof_us"], ddof=1)
    )
    probabilities = (np.arange(1, standardized.size + 1) - 0.5) / standardized.size
    normal_quantiles = stats.norm.ppf(probabilities)
    qq_axis.scatter(normal_quantiles, standardized, s=8, alpha=0.5)
    limits = [min(normal_quantiles[0], standardized[0]), max(normal_quantiles[-1], standardized[-1])]
    qq_axis.plot(limits, limits, "k--", linewidth=1.0)
    qq_axis.set(
        xlabel="Normal quantile",
        ylabel="Observed standardized TOF",
        title=f"Q-Q: skew={metrics['tof_skewness']:.3f}, excess kurtosis={metrics['tof_excess_kurtosis']:.3f}",
    )
    qq_axis.grid(True, alpha=0.3)

    impact_axis = axes[1, 1]
    if {"detector_x_mm", "detector_y_mm"}.issubset(frame.columns):
        impact = impact_axis.hexbin(
            frame["detector_x_mm"],
            frame["detector_y_mm"],
            gridsize=45,
            mincnt=1,
            cmap="viridis",
        )
        figure.colorbar(impact, ax=impact_axis, label="Impacts per hexagon")
        impact_axis.set_aspect("equal", adjustable="box")
        impact_axis.set(
            xlabel="Detector local x [mm]",
            ylabel="Detector local y [mm]",
            title="Detector-plane impact density",
        )
        impact_axis.grid(True, alpha=0.2)
    else:
        impact_axis.axis("off")
        impact_axis.text(
            0.5,
            0.5,
            "Detector coordinates are not present\nin this source table.",
            ha="center",
            va="center",
        )

    figure.suptitle(
        f"{label}: N={metrics['particles']}, mean TOF={metrics['mean_tof_us']:.9f} us"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=200, facecolor="white")
    plt.close(figure)



def plot_source_mapping(
    frame: pd.DataFrame,
    arrays: dict[str, np.ndarray],
    metrics: dict[str, Any],
    output: Path,
) -> None:
    figure, axis = plt.subplots(figsize=(10.5, 6.5), constrained_layout=True)
    points = axis.scatter(
        frame["initial_z_mm"],
        frame["tof_us"],
        c=frame["initial_energy_eV"],
        s=14,
        alpha=0.45,
        cmap="viridis",
    )
    axis.plot(
        arrays["z_plot_mm"],
        arrays["z_quadratic_fit_tof_us"],
        color="black",
        linewidth=2.0,
        label="z-only quadratic fit",
    )
    vertex = metrics["quadratic_vertex_z_mm"]
    if metrics["vertex_inside_source"] and vertex is not None:
        axis.axvline(vertex, color="red", linestyle="--", label="quadratic vertex")
    figure.colorbar(points, ax=axis, label="Initial energy [eV]")
    axis.set(
        xlabel="Initial z [mm]",
        ylabel="Detector TOF [us]",
        title=(
            "Initial-z to TOF mapping: "
            f"quadratic R²={metrics['z_only_quadratic_r_squared']:.4f}"
        ),
    )
    axis.grid(True, alpha=0.3)
    axis.legend()
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=220, facecolor="white")
    plt.close(figure)



def _plot_source_mapping_comparison(
    left_frame: pd.DataFrame,
    right_frame: pd.DataFrame,
    source_frame: pd.DataFrame,
    left_arrays: dict[str, np.ndarray],
    right_arrays: dict[str, np.ndarray],
    left_metrics: dict[str, Any],
    right_metrics: dict[str, Any],
    left_label: str,
    right_label: str,
    output: Path,
) -> None:
    figure, axes = plt.subplots(1, 2, figsize=(13.5, 5.8), constrained_layout=True)
    z = source_frame["initial_z_mm"].to_numpy()
    energy = source_frame["initial_energy_eV"].to_numpy()
    left_tof = left_frame["tof_us"].to_numpy()
    right_tof = right_frame["tof_us"].to_numpy()
    left_mean = float(np.mean(left_tof))
    right_mean = float(np.mean(right_tof))

    axes[0].scatter(
        z,
        1.0e3 * (left_tof - left_mean),
        c=energy,
        cmap="viridis",
        marker="o",
        s=22,
        alpha=0.45,
        label=f"{left_label} particles",
    )
    axes[0].scatter(
        z,
        1.0e3 * (right_tof - right_mean),
        c=energy,
        cmap="viridis",
        marker="x",
        s=24,
        alpha=0.55,
        label=f"{right_label} particles",
    )
    axes[0].plot(
        left_arrays["z_plot_mm"],
        1.0e3 * (left_arrays["z_quadratic_fit_tof_us"] - left_mean),
        linewidth=2.2,
        label=f"{left_label} quadratic fit",
    )
    axes[0].plot(
        right_arrays["z_plot_mm"],
        1.0e3 * (right_arrays["z_quadratic_fit_tof_us"] - right_mean),
        linewidth=2.2,
        label=f"{right_label} quadratic fit",
    )
    axes[0].set(
        xlabel="Initial z [mm]",
        ylabel="TOF - solver mean [ns]",
        title=(
            "Initial-z transfer mapping\n"
            f"vertices: {left_label}={left_metrics['quadratic_vertex_z_mm']:.4f} mm, "
            f"{right_label}={right_metrics['quadratic_vertex_z_mm']:.4f} mm"
        ),
    )
    axes[0].legend(fontsize=8)
    axes[0].grid(True, alpha=0.3)

    difference_ns = 1.0e3 * (right_tof - left_tof)
    fit_difference_ns = 1.0e3 * (
        right_arrays["z_quadratic_fit_tof_us"]
        - left_arrays["z_quadratic_fit_tof_us"]
    )
    points = axes[1].scatter(z, difference_ns, c=energy, cmap="viridis", s=24, alpha=0.65)
    axes[1].plot(
        left_arrays["z_plot_mm"],
        fit_difference_ns,
        color="black",
        linewidth=2.2,
        label=f"quadratic fit: {right_label} - {left_label}",
    )
    axes[1].axhline(float(np.mean(difference_ns)), color="red", linestyle="--", label="mean difference")
    axes[1].set(
        xlabel="Initial z [mm]",
        ylabel=f"{right_label} - {left_label} TOF [ns]",
        title="Paired solver TOF difference",
    )
    axes[1].legend(fontsize=8)
    axes[1].grid(True, alpha=0.3)
    figure.colorbar(points, ax=axes[1], label="Initial energy [eV]")
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=220, facecolor="white")
    plt.close(figure)


def _plot_comparison(
    left_metrics: dict[str, Any],
    left_spectra: dict[str, np.ndarray],
    right_metrics: dict[str, Any],
    right_spectra: dict[str, np.ndarray],
    comparison: dict[str, Any],
    comparison_spectra: dict[str, np.ndarray],
    left_label: str,
    right_label: str,
    output: Path,
) -> None:
    figure, axes = plt.subplots(2, 2, figsize=(12.5, 8.0), constrained_layout=True)
    axes[0, 0].plot(left_spectra["mass_grid_Da"], left_spectra["mass_density_normalized"], label=left_label)
    axes[0, 0].plot(right_spectra["mass_grid_Da"], right_spectra["mass_density_normalized"], label=right_label)
    axes[0, 0].set(
        xlabel="Nominal-relative apparent mass [Da]",
        ylabel="Normalized intensity", title="Nominal-relative mass peaks",
    )
    axes[0, 0].legend()

    grid = comparison_spectra["standardized_grid"]
    left_density = comparison_spectra["left_density_normalized"]
    right_density = comparison_spectra["right_density_normalized"]
    axes[0, 1].plot(grid, left_density, label=left_label)
    axes[0, 1].plot(grid, right_density, label=right_label)
    axes[0, 1].set(
        xlabel="(TOF-mean)/sample std",
        ylabel="Normalized intensity",
        title=f"Shape overlap={comparison['standardized_kde_overlap']:.3f}",
    )
    axes[0, 1].legend()

    axes[1, 0].plot(grid, left_density - right_density, color="black")
    axes[1, 0].axhline(0, color="0.4", linestyle="--")
    axes[1, 0].set(
        xlabel="(TOF-mean)/sample std",
        ylabel=f"{left_label} - {right_label}",
        title="Signed standardized-shape difference",
    )

    quantiles = np.linspace(0.01, 0.99, 99)
    left_quantiles = np.quantile(comparison_spectra["left_standardized_tof"], quantiles)
    right_quantiles = np.quantile(comparison_spectra["right_standardized_tof"], quantiles)
    axes[1, 1].scatter(right_quantiles, left_quantiles, s=12)
    axes[1, 1].plot([-3, 3], [-3, 3], "k--")
    axes[1, 1].set_aspect("equal", adjustable="box")
    paired_correlation = comparison["paired_standardized_tof_correlation"]
    relationship_text = (
        f"paired r={paired_correlation:.4f}"
        if paired_correlation is not None
        else "independent samples"
    )
    axes[1, 1].set(
        xlim=(-3, 3),
        ylim=(-3, 3),
        xlabel=f"{right_label} standardized TOF quantile",
        ylabel=f"{left_label} standardized TOF quantile",
        title=f"KS={comparison['standardized_ks_distance']:.3f}; {relationship_text}",
    )
    for axis in axes.flat:
        axis.grid(True, alpha=0.3)
    figure.suptitle(
        f"Peak comparison: R={left_metrics['mass_resolution']:.1f} vs {right_metrics['mass_resolution']:.1f}"
    )
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=200, facecolor="white")
    plt.close(figure)


def _plot_detector_comparison(
    left_frame: pd.DataFrame,
    right_frame: pd.DataFrame,
    left_metrics: dict[str, float],
    right_metrics: dict[str, float],
    left_label: str,
    right_label: str,
    paired: bool,
    output: Path,
) -> None:
    left_x = left_frame["detector_x_mm"].to_numpy(dtype=float)
    left_y = left_frame["detector_y_mm"].to_numpy(dtype=float)
    right_x = right_frame["detector_x_mm"].to_numpy(dtype=float)
    right_y = right_frame["detector_y_mm"].to_numpy(dtype=float)
    extent = 1.08 * max(
        1.0,
        float(np.max(np.abs(np.concatenate((left_x, left_y, right_x, right_y))))),
    )

    figure, axes = plt.subplots(1, 3, figsize=(15.5, 5.2), constrained_layout=True)
    datasets = (
        (axes[0], left_x, left_y, left_metrics, left_label, "tab:blue"),
        (axes[1], right_x, right_y, right_metrics, right_label, "tab:orange"),
    )
    for axis, x, y, metrics, label, color in datasets:
        axis.scatter(x, y, s=22, alpha=0.75, color=color, edgecolors="none")
        axis.scatter(
            metrics["impact_centroid_x_mm"],
            metrics["impact_centroid_y_mm"],
            marker="x",
            s=90,
            linewidths=2.0,
            color="black",
            label="centroid",
        )
        axis.set_title(
            f"{label}\nRMS radius={metrics['impact_rms_radius_mm']:.3f} mm"
        )
        axis.legend(loc="upper right")

    axes[2].scatter(
        left_x,
        left_y,
        s=26,
        alpha=0.65,
        color="tab:blue",
        label=left_label,
    )
    axes[2].scatter(
        right_x,
        right_y,
        s=24,
        alpha=0.65,
        facecolors="none",
        edgecolors="tab:orange",
        linewidths=1.0,
        label=right_label,
    )
    if paired:
        for left_x_value, left_y_value, right_x_value, right_y_value in zip(
            left_x, left_y, right_x, right_y, strict=True
        ):
            axes[2].plot(
                (left_x_value, right_x_value),
                (left_y_value, right_y_value),
                color="0.65",
                linewidth=0.35,
                alpha=0.55,
                zorder=0,
            )
        axes[2].set_title("Paired landing displacement")
    else:
        axes[2].set_title("Landing overlay")
    axes[2].legend(loc="upper right")

    for axis in axes:
        axis.axhline(0.0, color="0.75", linewidth=0.8)
        axis.axvline(0.0, color="0.75", linewidth=0.8)
        axis.set(
            xlim=(-extent, extent),
            ylim=(-extent, extent),
            xlabel="Detector local x [mm]",
            ylabel="Detector local y [mm]",
        )
        axis.set_aspect("equal", adjustable="box")
        axis.grid(True, alpha=0.25)
    figure.suptitle("Detector-plane landing comparison")
    output.parent.mkdir(parents=True, exist_ok=True)
    figure.savefig(output, dpi=200, facecolor="white")
    plt.close(figure)
