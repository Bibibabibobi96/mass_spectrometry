"""Pure presentation of supported full-mother transport snapshots."""
from __future__ import annotations

import numpy as np

from msplatform.analysis.ip_prism_transport_snapshots import STATUSES, LABELS


COLORS = ("#999999", "#A6CEE3", "#009E73", "#0072B2", "#D55E00", "#CC79A7")


def build_transport_positions_figure(prepared: dict, cases: list[dict], epoch_us: float, transverse_axis: str,
                                     display_centers: list[dict] | None = None):
    """Display supported active positions only; every panel includes census counts."""
    from matplotlib import pyplot as plt

    if transverse_axis not in ("x", "y"):
        raise ValueError("Transverse axis must be x or y")
    times = prepared["times_us"]
    fig, axes = plt.subplots(len(cases), len(times), figsize=(3.2*len(times), 2.7*len(cases)),
                             squeeze=False, sharex=True, sharey=True, layout="constrained")
    for i, case in enumerate(cases):
        case_id = case["case"]["case_id"]
        for j, time_us in enumerate(times):
            ax = axes[i, j]
            active = [r for r in prepared["rows"] if r["case_id"] == case_id and r["snapshot_index"] == j and r["status"] == "active"]
            count = next(r for r in prepared["counts"] if r["case_id"] == case_id and r["snapshot_index"] == j)
            center = (next(r for r in display_centers if r["case_id"] == case_id and r["snapshot_index"] == j)
                      if display_centers is not None else None)
            z_offset = center["mean_z_mm"] if center is not None and active else 0.
            transverse_offset = center[f"mean_{transverse_axis}_mm"] if center is not None and active else 0.
            ax.scatter([r["z_mm"]-z_offset for r in active],
                       [r[f"{transverse_axis}_mm"]-transverse_offset for r in active], s=10, color=COLORS[2])
            if not active:
                ax.text(.5, .5, "No supported active ions", transform=ax.transAxes, ha="center", fontsize=8)
            if center is None:
                ax.set_title(f"{(time_us-epoch_us)*1000:.3f} ns from display epoch\n"
                             f"Active {count['active']}; unborn {count['not_born']}; exit {count['reached_exit']}; lost {count['lost']}\n"
                             f"Upstream {count['upstream_not_transferred']}; unsupported {count['numerical_unsupported']}", fontsize=8)
            else:
                means = (f"mean z={center['mean_z_mm']:.5f} mm\n"
                         f"mean {transverse_axis}={center[f'mean_{transverse_axis}_mm']:.5f} mm"
                         if active else "No active-position mean")
                ax.set_title(f"{(time_us-epoch_us)*1000:.3f} ns; active {len(active)}\n{means}", fontsize=8)
            ax.set(xlabel="Display delta z from panel mean (mm)" if center is not None else "Global z (mm)",
                   ylabel=f"Display delta {transverse_axis} (mm)" if center is not None else f"{transverse_axis} (mm)")
        label = f"Display delta {transverse_axis}" if display_centers is not None else transverse_axis
        axes[i, 0].set_ylabel(f"{case_id}\n{label} (mm); mother {len(case['census'])}, input {len(case['births'])}")
    title = ("Active-cloud zoom | identical active IDs and states as absolute-position panels\n"
             "Panel means subtracted for display only. Membership changes; these panels do not establish focusing or cooling."
             if display_centers is not None else
             "Full-transport simultaneous positions | shared absolute instrument times\n"
             "Only active ions with saved-state support are plotted; ended ions have status only, never extrapolated positions.")
    fig.suptitle(title)
    return fig


def build_transport_status_figure(prepared: dict, cases: list[dict], epoch_us: float):
    """Show every mother's lifecycle category, including unsupported observations."""
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(len(cases), 1, figsize=(12, 2.8*len(cases)), squeeze=False, layout="constrained")
    for ax, case in zip(axes[:, 0], cases):
        group = [r for r in prepared["counts"] if r["case_id"] == case["case"]["case_id"]]
        bottom = np.zeros(len(group))
        for status, label, color in zip(STATUSES, LABELS, COLORS):
            values = np.asarray([r[status] for r in group])
            ax.bar(range(len(group)), values, bottom=bottom, label=label, color=color, edgecolor="white", linewidth=.4)
            bottom += values
        ax.set_xticks(range(len(group)), [f"{(r['t_us']-epoch_us)*1000:.3f}" for r in group])
        ax.set(xlabel="Shared time from display epoch (ns)", ylabel="Mother-ion count",
               ylim=(0, len(case["census"])), title=f"{case['case']['case_id']} | mothers {len(case['census'])}, inputs {len(case['births'])}")
    handles, labels = axes[0, 0].get_legend_handles_labels()
    fig.legend(handles, labels, loc="outside lower center", ncol=3, fontsize=9)
    fig.suptitle("Full-transport lifecycle census | all categories sum to the complete mother population")
    return fig
