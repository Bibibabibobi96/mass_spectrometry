"""Pure presentation of IP–prism drift, optics and supplied field scales."""
from __future__ import annotations


def build_field_theory_figure(statistics: list[dict], probes: list[dict], owners: list[dict], optics: list[dict]):
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(len(owners), 5, figsize=(21, max(3, 2.7*len(owners))), squeeze=False, layout="constrained")
    for index, owner in enumerate(owners):
        name = owner["field_case_id"]
        rows = [r for r in statistics if r["field_case_id"] == name]
        rows.sort(key=lambda r: -r["z_mm"])
        z = [-r["z_mm"] for r in rows]
        for axis, color, line, marker in zip("xy", ("#0072B2", "#D55E00"), ("-", "--"), ("o", "s")):
            axes[index, 0].plot(z, [r[f"sigma_{axis}_mm"] for r in rows], label=f"SD {axis}", color=color,
                                linestyle=line, marker=marker, markevery=max(1, len(rows)//12), markersize=3)
            lens = [r for r in optics if r["field_case_id"] == name and r["axis"] == axis and r["residual_slope_lower_bound"] is not None]
            axes[index, 1].plot([r["sigma_position_mm"] for r in lens], [r["residual_slope_lower_bound"] for r in lens], marker, ms=3, label=axis, color=color)
        axes[index, 2].plot(z, [r["time_sigma_ns"] for r in rows], color="#0072B2")
        for col, key in [(3, "abs_delta_potential_energy_over_birth_ke"), (4, "local_field_hold_kick_over_birth_speed")]:
            for plane in rows:
                values = [r[key] for r in probes if r["field_case_id"] == name and r["plane_name"] == plane["plane_name"] and r.get(key) is not None]
                if values:
                    axes[index, col].plot([-plane["z_mm"]]*len(values), values, ".", ms=2, alpha=.3, color="#0072B2")
        for ax, ylabel in zip(axes[index], ("Drift SD position (mm)", "Ideal collimated SD slope", "Drift SD arrival time (ns)", "|q delta V| / birth KE", "Local-field-hold |delta v| / birth speed")):
            ax.set(xlabel="-global z (mm)", ylabel=ylabel)
        axes[index, 1].set(xlabel="Lens-plane SD position (mm)", title="Each dot: declared lens plane")
        axes[index, 0].set_title(f"{name} | source N={owner['source_count']}", loc="left")
        if index == 0:
            axes[index, 0].legend()
            axes[index, 1].legend()
    fig.suptitle("Pre-flight theory: unconstrained straight drift, not actual trajectories\nLocal field scales can flag possible breakdown; small values do NOT prove drift validity. Hold kicks are NOT integrated deflections.", fontsize=11)
    return fig
