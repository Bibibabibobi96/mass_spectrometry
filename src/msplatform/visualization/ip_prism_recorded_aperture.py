"""Render prepared recorded aperture statistics without changing cohorts."""

from __future__ import annotations
import numpy as np


def build_aperture_comparison_figure(rows: list, comparison_id: str):
    """Render prepared population widths and explicit collection counts, English."""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg

    figure = Figure(figsize=(10, 8.5), layout="constrained")
    FigureCanvasAgg(figure)
    axes = figure.subplots(3, 3)
    metrics = [
        ("sigma_theta_x_deg", "xz angle SD (deg)"),
        ("sigma_theta_y_deg", "yz angle SD (deg)"),
        ("time_sigma_ns", "Time SD (ns)"),
        ("sigma_x_mm", "x SD (mm)"),
        ("sigma_y_mm", "y SD (mm)"),
        ("sigma_kinetic_energy_ev", "Total K SD (eV)"),
        ("central68_ns", "Central 68% time (ns)"),
        ("central90_ns", "Central 90% time (ns)"),
        ("transmission_mother", "Collection / mother (%)"),
    ]
    for channel, color, marker, line in (
        ("baseline_unfiltered", "black", "D", "-"),
        ("baseline_virtual", "#0072B2", "o", "--"),
        ("physical_actual", "#D55E00", "s", "-."),
    ):
        selected = [r for r in rows if r["comparison_id"] == comparison_id and r["channel"] == channel]
        for axis, (metric, label) in zip(axes.flat, metrics):
            scale = 100 if metric == "transmission_mother" else 1
            axis.plot(
                range(len(selected)),
                [scale * r[metric] if r[metric] is not None else np.nan for r in selected],
                marker=marker,
                linestyle=line,
                color=color,
                label=channel.replace("_", " "),
            )
            axis.set(ylabel=label, xticks=range(len(selected)), xticklabels=[r["plane"] for r in selected])
            axis.tick_params(axis="x", labelsize=8, rotation=20)
    handles, labels = axes[0, 0].get_legend_handles_labels()
    figure.legend(handles, labels, loc="outside lower center", ncol=3, fontsize=8)
    first = next(r for r in rows if r["comparison_id"] == comparison_id)
    opening = (
        f"circle R={first['aperture_radius_mm']:g} mm"
        if first["aperture_shape"] == "circle"
        else f"y-slit half x/y={first['slit_half_x_mm']:g}/{first['slit_half_y_mm']:g} mm"
    )
    figure.suptitle(
        f"{comparison_id}: {opening}; thin {first['virtual_thin_plane']} at z={first['selector_z_mm']:g} mm\n"
        f"Center x/y/z={first['aperture_center_x_mm']:g}/{first['aperture_center_y_mm']:g}/{first['aperture_center_z_mm']:g} mm; plate thickness={first['aperture_thickness_mm']:g} mm\n"
        f"Downstream z={next(r['z_mm'] for r in rows if r['comparison_id'] == comparison_id and r['plane'] == 'downstream'):g} mm; mother / IP exit={first['mother_count']}/{first['exit_count']}\n"
        "Discrete planes; full tails; population SD; no MR qualification",
        fontsize=10,
    )
    return figure, axes
