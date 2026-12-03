"""Render recorded IP–prism transport without redefining particle cohorts."""
from __future__ import annotations
from pathlib import Path
from typing import Any
import numpy as np
from msplatform.io.figure_export import export_figures
from msplatform.analysis import ip_prism_phase_space as phase_space

def _save_figure(figure: Any, path: Path) -> None:
    from matplotlib import pyplot as plt

    try:
        export_figures({path.with_suffix(""): figure}, formats=("png", "svg"), dpi=200, facecolor="white")
    finally:
        plt.close(figure)


def build_exit_phase_space_figure(cases: list[dict[str, Any]], mass_u: float) -> Any:
    """Render all P1 exit events in directly comparable case rows."""
    from matplotlib import pyplot as plt

    figure, axes = plt.subplots(len(cases), 4, figsize=(14, 3 * len(cases)), squeeze=False,
                                sharex="col", sharey="col", layout="constrained")
    for index, case in enumerate(cases):
        rows = list(case["planes"]["p1_exit"].values())
        values = phase_space.phase_space_quantities(rows, mass_u)
        pairs = [("x_mm", "theta_x_deg", "x (mm)", "xz angle (deg)"),
                 ("y_mm", "theta_y_deg", "y (mm)", "yz angle (deg)"),
                 ("theta_x_deg", "theta_y_deg", "xz angle (deg)", "yz angle (deg)"),
                 ("ky_ev", "kz_ev", "Ky (eV)", "Kz (eV)")]
        for axis, (x, y, xlabel, ylabel) in zip(axes[index], pairs):
            axis.scatter(values[x], values[y], s=13, color="#0072B2", marker="o")
            axis.set(xlabel=xlabel, ylabel=ylabel)
            if not rows:
                axis.text(.5, .5, "No exit events", transform=axis.transAxes, ha="center")
        axes[index, 0].set_title(f"{case['case']['case_id']}: N={len(rows)} (all arrivals)", loc="left")
    figure.suptitle("P1 exit phase space — own cohorts, no tail rejection")
    return figure


def build_time_energy_figure(cases: list[dict[str, Any]], mass_u: float, pulse_time_us: float) -> Any:
    """Show absolute-clock arrival means plus display-only centered widths."""
    from matplotlib import pyplot as plt

    figure, axes = plt.subplots(len(cases), 4, figsize=(16, 3 * len(cases)), squeeze=False,
                                sharex="col", sharey="col", layout="constrained")
    arrivals = [list(case["planes"]["p1_exit"].values()) for case in cases]
    centered = [np.array([row["t_us"] for row in rows]) for rows in arrivals]
    centered = [(time - time.mean()) * 1000 if len(time) else time for time in centered]
    all_centered = np.concatenate(centered)
    bins = np.histogram_bin_edges(all_centered, bins="sqrt") if len(all_centered) else np.array([0.0, 1.0])
    for index, case in enumerate(cases):
        rows = arrivals[index]
        values = phase_space.phase_space_quantities(rows, mass_u)
        times = centered[index]
        if rows:
            mean_after_pulse_ns = float((values["t_us"].mean() - pulse_time_us) * 1000)
            sigma_ns = float(np.std(values["t_us"]) * 1000)
            axes[index, 0].errorbar(mean_after_pulse_ns, 0., xerr=sigma_ns, fmt="o", color="#0072B2", capsize=4)
            axes[index, 0].text(.05, .9, f"Mean {mean_after_pulse_ns:.3f} ns\nSD {sigma_ns:.3f} ns", transform=axes[index, 0].transAxes, va="top")
        axes[index, 0].set(xlabel="Mean arrival after common pulse (ns)", ylabel="Mean with population SD")
        axes[index, 0].set_yticks([])
        axes[index, 1].hist(times, bins=bins, weights=np.full(len(rows), 1 / len(rows)) if rows else None,
                            color="#0072B2", histtype="step", linewidth=1.4)
        axes[index, 1].set(xlabel="t - mean(t_case) (ns; display only)", ylabel="Fraction per bin")
        for axis, key, label in zip(axes[index, 2:], ("kinetic_energy_ev", "kz_ev"), ("Total K (eV)", "Kz (eV)")):
            axis.scatter(times, values[key], s=13, color="#E69F00", marker="^")
            axis.set(xlabel="t - mean(t_case) (ns; display only)", ylabel=label)
        axes[index, 0].set_title(f"{case['case']['case_id']}: N={len(rows)}", loc="left")
        if not rows:
            axes[index, 0].text(.5, .5, "No exit events", transform=axes[index, 0].transAxes, ha="center")
    figure.suptitle("P1 exit time and energy — absolute means retained; centered display only, no FWHM assumption")
    return figure


def build_spatial_snapshots_figure(cases: list[dict[str, Any]], snapshots: list[dict[str, Any]], epoch_us: float,
                                   transverse_axis: str = "y") -> Any:
    """Render simultaneous xz or yz locations on common physical axes."""
    from matplotlib import pyplot as plt

    figure, axes = plt.subplots(len(cases), 5, figsize=(17, 3 * len(cases)), squeeze=False,
                                sharex=True, sharey=True, layout="constrained")
    for i, case in enumerate(cases):
        for index, axis in enumerate(axes[i]):
            rows = [row for row in snapshots if row["case_id"] == case["case"]["case_id"] and row["snapshot_index"] == index]
            axis.set(xlabel="z (mm)", ylabel=f"{transverse_axis} (mm)", aspect="equal")
            if not rows:
                axis.text(.5, .5, "No shared active-time support", transform=axis.transAxes, ha="center", wrap=True)
                continue
            time_us = rows[0]["t_us"]
            axis.scatter([row["z_mm"] for row in rows], [row[f"{transverse_axis}_mm"] for row in rows], s=10, color="#009E73")
            unborn = sum(row["t_us"] > time_us for row in case["births"].values())
            ended = [row for row in case["terminals"].values() if row["t_us"] < time_us]
            arrived = sum(row["reason"] == "reached_exit" for row in ended)
            axis.set_title(f"{(time_us-epoch_us)*1000:.2f} ns after source epoch\nActive {len(rows)}, unborn {unborn}, exit {arrived}, lost {len(ended)-arrived}", fontsize=9)
        axes[i, 0].set_ylabel(f"{case['case']['case_id']}\n{transverse_axis} (mm)")
    figure.suptitle("Simultaneous packet positions — saved-state interpolation, no extrapolation")
    return figure
