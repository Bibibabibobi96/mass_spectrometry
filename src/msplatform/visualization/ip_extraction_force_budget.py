"""Render recorded IP extraction force-budget observations."""
import numpy as np
from matplotlib.backends.backend_agg import FigureCanvasAgg
from matplotlib.figure import Figure
from msplatform.analysis.ip_extraction_force_budget import AXES, TERMS


def build_force_budget_figure(data: dict) -> Figure:
    """Render signed impulses, collision/closure, phase space and covariance with English labels."""
    figure = Figure(figsize=(12, 10), layout="constrained")
    FigureCanvasAgg(figure)
    axes = figure.subplots(3, 2)
    available = [row for row in data["particles"] if row["availability"] == "available"]
    names = [*TERMS]
    for column, axis_name in enumerate("xy"):
        panel = axes[0, column]
        for i, component in enumerate(names):
            values = ([row[f"delta_v_{axis_name}_m_s"] for row in data["electrodes"] if f"E{row['electrode_id']}" == component]
                      if i < 15 else [row[f"{component if i == 15 else 'field_residual'}_delta_v_{axis_name}_m_s"] for row in available])
            if values:
                panel.errorbar(i, np.mean(values), yerr=np.std(values), fmt="o" if i < 15 else "s", color="#0072B2" if i < 15 else "#D55E00", capsize=2)
        panel.axhline(0, color="0.5", linewidth=.6)
        panel.set(xticks=range(17), xticklabels=names, ylabel=f"Delta v{axis_name} (m/s)", title=f"Signed {axis_name} impulse: mean +/- population SD")
        panel.tick_params(axis="x", labelrotation=65, labelsize=7)
    for column, axis_name in enumerate("xy"):
        panel = axes[1, column]
        for prefix, label, marker, color in (("audit_start", "Audit start", "o", "#0072B2"), ("audit_last", "Actual last post-collision", "x", "#D55E00")):
            velocity = "initial_v" if prefix == "audit_start" else "actual_last_v"
            panel.scatter([r[f"{prefix}_{axis_name}_mm"] for r in available], [r[f"{velocity}_{axis_name}_m_s"] for r in available], label=label, marker=marker, color=color, s=16)
        panel.set(xlabel=f"World {axis_name} (mm)", ylabel=f"v{axis_name} (m/s)", title=f"{axis_name} phase space; individual audit endpoints")
        panel.legend(fontsize=8)
    for axis_name, marker, color in zip(AXES, ("o", "s", "^"), ("#0072B2", "#D55E00", "#009E73"), strict=True):
        axes[2, 0].scatter([r["particle_id"] for r in available], [r[f"field_residual_delta_v_{axis_name}_m_s"] for r in available], marker=marker, color=color, label=axis_name, s=14)
    axes[2, 0].set(xlabel="Particle ID", ylabel="Actual electric - 15-electrode sum (m/s)", title="Unassigned field residual (never redistributed)")
    axes[2, 0].legend()
    covariance = data["covariance"]["matrix_m2_s2"]
    if covariance is not None:
        matrix = np.asarray(covariance).reshape(18, 3, 18, 3)[:, 0, :, 0]
        maximum = max(float(np.max(np.abs(matrix))), np.finfo(float).tiny)
        artist = axes[2, 1].imshow(matrix, vmin=-maximum, vmax=maximum, cmap="RdBu_r")
        figure.colorbar(artist, ax=axes[2, 1], label="Cov(vx terms) (m2/s2)")
        axes[2, 1].set(xticks=range(18), yticks=range(18), xticklabels=["initial", *names], yticklabels=["initial", *names], title="All signed vx covariance terms")
        axes[2, 1].tick_params(axis="x", labelrotation=90, labelsize=6)
        axes[2, 1].tick_params(axis="y", labelsize=6)
    else:
        axes[2, 1].text(.5, .5, "No recorded extraction audit states", ha="center", transform=axes[2, 1].transAxes)
    figure.suptitle(f"Extraction force audit: recorded N={len(available)}/{data['source_count']}; losses retained\nActual callback endpoints; interpolated exit events are separate observations", fontsize=12)
    return figure
