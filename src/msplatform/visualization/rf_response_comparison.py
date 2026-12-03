"""Render the original sampled three-source RF mass response with L0 passband."""
from __future__ import annotations
from pathlib import Path
from typing import Any
import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt  # noqa: E402

def plot_comparison(
    path: Path,
    analyses: dict[str, dict[str, Any]],
    passband: tuple[float, float],
) -> None:
    """Render the diagnostic comparison figure."""
    styles = (
        ("L1", "L1 ideal finite length", "#009E73", "o"),
        ("SIMION", "SIMION finite geometry", "#0072B2", "s"),
        ("COMSOL", "COMSOL finite geometry", "#D55E00", "^"),
    )
    with plt.rc_context(
        {"font.size": 8, "axes.labelsize": 9, "legend.fontsize": 8}
    ):
        figure, axis = plt.subplots(
            figsize=(160 / 25.4, 90 / 25.4),
            constrained_layout=True,
        )
        axis.axvspan(
            *passband,
            color="#56B4E9",
            alpha=0.2,
            label="L0 ideal passband",
        )
        for key, label, color, marker in styles:
            axis.plot(
                analyses[key]["mass_samples_Th"],
                analyses[key]["transmission_fraction_samples"],
                marker=marker,
                markersize=4,
                linewidth=1.2,
                color=color,
                label=label,
            )
        axis.set(
            xlabel="Mass-to-charge ratio (Th)",
            ylabel="Transmission fraction",
            ylim=(-0.03, 1.03),
        )
        axis.grid(axis="y", linewidth=0.5, alpha=0.3)
        axis.legend(frameon=False, loc="lower center")
        figure.savefig(path, format="png", dpi=240, facecolor="white")
        plt.close(figure)
