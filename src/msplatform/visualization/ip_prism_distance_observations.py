"""Longitudinal chirp display for recorded IP–prism distance observations."""
from __future__ import annotations
from typing import Any
import numpy as np
from msplatform.analysis import ip_prism_phase_space as phase_space

def build_longitudinal_chirp_figure(cases: list[dict[str, Any]], snapshots: list[dict[str, Any]]) -> Any:
    """Show middle common-time s/u correlations, centered for display only."""
    from matplotlib import pyplot as plt

    figure, axes = plt.subplots(1, len(cases), figsize=(4 * len(cases), 4.5), squeeze=False,
                                sharex=True, sharey=True, layout="constrained")
    indices = sorted({row["snapshot_index"] for row in snapshots})
    middle = indices[len(indices) // 2] if indices else None
    for case, axis in zip(cases, axes[0]):
        rows = [row for row in snapshots if row["case_id"] == case["case"]["case_id"] and row["snapshot_index"] == middle]
        axis.set(xlabel="s - mean(s) (mm; s = -z; display only)", ylabel="u - mean(u) (mm/us; u = -vz)")
        if not rows:
            axis.text(.5, .5, "No shared active-time support", transform=axis.transAxes, ha="center", wrap=True)
            continue
        s = np.array([-row["z_mm"] for row in rows])
        u = np.array([-row["vz_mm_us"] for row in rows])
        chirp = phase_space.compute_longitudinal_chirp(rows)
        axis.scatter(s - s.mean(), u - u.mean(), s=15, marker="o", color="#0072B2", label=f"All {len(rows)} active ions")
        slope = chirp["regression_u_on_s_per_us"]
        if slope is not None:
            limits = np.array([s.min() - s.mean(), s.max() - s.mean()])
            axis.plot(limits, slope * limits, color="#D55E00", linestyle="--", label="Linear regression")
        axis.set_title(f"{case['case']['case_id']}\nt = {rows[0]['t_us']:.9f} us\nMean z = {-s.mean():.4f} mm", fontsize=10)
        axis.legend(fontsize=8)
    figure.suptitle("Longitudinal chirp at the automatic middle common time — local observations, not an in-field focus")
    return figure
