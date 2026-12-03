"""Plots of already-computed OA field and trajectory comparisons."""
from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd


def plot_axis_field_comparison(merged: pd.DataFrame, output: Path) -> None:
    source = merged[merged["region"] == "accelerator_source"]
    accelerator = merged[merged["region"] == "accelerator_full"]
    reflectron = merged[merged["region"] == "reflectron"]
    figure, axes = plt.subplots(2, 2, figsize=(13.5, 8.5), constrained_layout=True)
    for label in ("COMSOL", "SIMION"):
        axes[0, 0].plot(
            source["z_mm"], source[f"{label}_Ez_V_per_m"] / 1.0e3, label=label
        )
    axes[0, 0].set(
        xlabel="Source z [mm]", ylabel="Ez [V/mm]", title="Release-region axis field"
    )
    axes[0, 0].legend()

    axes[0, 1].plot(source["z_mm"], source["relative_difference_pct"], color="black")
    axes[0, 1].axhline(0, color="0.5", linestyle="--")
    axes[0, 1].set(
        xlabel="Source z [mm]",
        ylabel="(SIMION-COMSOL)/COMSOL [%]",
        title="Release-region solver difference",
    )

    for label in ("COMSOL", "SIMION"):
        axes[1, 0].plot(
            accelerator["z_mm"],
            accelerator[f"{label}_Ez_V_per_m"] / 1.0e3,
            label=label,
        )
        axes[1, 1].plot(
            reflectron["z_mm"],
            reflectron[f"{label}_Ez_V_per_m"] / 1.0e3,
            label=label,
        )
    axes[1, 0].set(
        xlabel="Accelerator z [mm]", ylabel="Ez [V/mm]", title="Accelerator axis field"
    )
    axes[1, 1].set(
        xlabel="Reflectron z [mm]", ylabel="Ez [V/mm]", title="Reflectron axis field"
    )
    for axis in axes.flat:
        axis.grid(True, alpha=0.3)
    axes[1, 0].legend()
    axes[1, 1].legend()

    figure.savefig(output / "axis_field_comparison.png", dpi=220, facecolor="white")
    plt.close(figure)


def plot_trajectory_comparison(plot_data: list, output: Path) -> None:
    particle_ids = [row[0] for row in plot_data]
    figure, axes = plt.subplots(
        3, len(particle_ids), figsize=(5.2 * len(particle_ids), 11), squeeze=False,
        constrained_layout=True,
    )

    for column, (particle_id, c_dynamic, s, dynamic) in enumerate(plot_data):
        axes[0, column].plot(c_dynamic["time_us"], c_dynamic["z_mm"], label="COMSOL")
        axes[0, column].scatter(s["time_us"], s["z_mm"], s=10, label="SIMION")
        axes[0, column].set(title=f"Particle {particle_id}: longitudinal phase", xlabel="Time [us]", ylabel="z [mm]")
        axes[1, column].plot(c_dynamic["z_mm"], c_dynamic["x_mm"], label="COMSOL")
        axes[1, column].scatter(s["z_mm"], s["x_mm"], s=10, label="SIMION")
        axes[1, column].set(title="Geometric ray path", xlabel="z [mm]", ylabel="x [mm]")
        axes[2, column].plot(dynamic["time_us"], 1.0e3 * dynamic["delta_z_mm"], label="delta z")
        axes[2, column].plot(
            dynamic["time_us"], 1.0e3 * np.sqrt(dynamic["delta_x_mm"] ** 2 + dynamic["delta_y_mm"] ** 2),
            label="transverse delta",
        )
        axes[2, column].set(title="SIMION - COMSOL at same time", xlabel="Time [us]", ylabel="Difference [um]")
        for row in range(3):
            axes[row, column].grid(True, alpha=0.3)
            axes[row, column].legend()

    figure.savefig(output / "representative_trajectory_comparison.png", dpi=220, facecolor="white")
    plt.close(figure)


def plot_grid_phase(summary, manifest, output):
    """Plot the original three independent phase diagnostics without crop rows."""
    reference_name = "expanded_p0000"
    expanded = summary[summary["back_margin_mm"] > 0].copy()
    fig, axes = plt.subplots(1, 3, figsize=(13.5, 4.2), constrained_layout=True)
    phase0_tof_us = float(
        expanded.loc[expanded["name"] == reference_name, "mean_tof_us"].iloc[0]
    )
    phase0_source_ez = float(
        expanded.loc[expanded["name"] == reference_name, "source_mean_ez_v_per_m"].iloc[0]
    )
    axes[0].plot(
        expanded["phase_mm"],
        (expanded["mean_tof_us"] - phase0_tof_us) * 1000.0,
        "o-",
    )
    axes[0].set(
        xlabel="grid phase (mm)",
        ylabel="mean TOF shift from phase 0 (ns)",
        title=f"Fixed N={int(summary['particles'].iloc[0])} mean TOF",
    )
    axes[1].plot(expanded["phase_mm"], expanded["direct_fwhm_tof_ns"], "o-")
    axes[1].set(xlabel="grid phase (mm)", ylabel="direct FWHM (ns)", title="Canonical direct FWHM")
    axes[2].plot(
        expanded["phase_mm"],
        1.0e6 * (expanded["source_mean_ez_v_per_m"] - phase0_source_ez) / abs(phase0_source_ez),
        "o-",
    )
    axes[2].set(
        xlabel="grid phase (mm)",
        ylabel="mean Ez shift from phase 0 (ppm)",
        title="Source-region axial field",
    )
    for axis in axes:
        axis.grid(alpha=0.3)
    fig.suptitle(
        "SIMION accelerator grid-phase diagnostic: "
        f"dz=0.05 mm, margins=0.2 mm, grid={manifest['ideal_grid_model']}"
    )
    fig.savefig(output, dpi=180)
    plt.close(fig)
