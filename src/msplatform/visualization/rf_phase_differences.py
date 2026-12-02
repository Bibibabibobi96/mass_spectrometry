"""Render the single recorded RF phase-difference diagnostic figure."""
from __future__ import annotations

from pathlib import Path
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np


def plot_phase_differences(analysis: dict, resolved: dict, destination: Path) -> None:
    z, dt = analysis["z"], analysis["dt"]
    abs_phase, rod_distance = analysis["abs_phase"], analysis["rod_distance"]
    geometry = resolved["geometry_mm"]
    correlation = analysis["summary"]["rod_phase_distance_pearson_r"]
    correlation_status = analysis["summary"]["rod_phase_distance_correlation_status"]
    figure, axes = plt.subplots(1, 2, figsize=(11, 4.6), constrained_layout=True)
    axes[0].plot(z, np.mean(dt, axis=0) * 1e3, color="tab:red", label="mean Δt")
    axes[0].fill_between(z, *(np.percentile(dt, [5, 95], axis=0) * 1e3), color="tab:red", alpha=0.18, label="5–95%")
    axes[0].axvspan(geometry["rod_z_min"], geometry["rod_z_max"], color="0.9")
    axes[0].set(title="Arrival-time difference at common axial position", xlabel="axial z (mm)", ylabel="COMSOL − SIMION Δt (ns)")
    axes[0].grid(True, alpha=0.3); axes[0].legend()
    axes[1].scatter(abs_phase, rod_distance, s=5, alpha=0.22, color="tab:blue")
    correlation_label = f"r={correlation:.3f}" if correlation is not None else f"r unavailable ({correlation_status})"
    axes[1].set(title=f"Rod region: |wrapped phase| vs transverse distance\n{correlation_label}", xlabel="|wrapped RF phase difference| (deg)", ylabel="same-ID transverse distance (mm)")
    axes[1].grid(True, alpha=0.3)
    figure.savefig(destination, dpi=190)
    plt.close(figure)
