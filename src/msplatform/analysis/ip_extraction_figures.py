"""Render complete recorded IP extraction cohorts without selecting tails."""
from __future__ import annotations
import math
import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
COLORS = ("#0072B2", "#E69F00", "#009E73", "#D55E00")
MARKERS = ("o", "s", "^", "D")

def build_spatial_figures(cases: list[dict], statistics: list[dict], planes: list[float]) -> dict:
    """Render transverse dynamics along actual observation planes, preserving tails."""
    common_count = next(r["cohort_count"] for r in statistics if r["cohort"] == "common_extracted_ids")
    fig, axes = plt.subplots(3,2,figsize=(12,11), constrained_layout=True)
    for ax,(metric,label) in zip(axes.flat,(("sigma_vx_m_s","SD vx (m/s)"),("mean_Ex_eV","Mean Ex (eV)"),("cov_x_vx_mm_m_s","Covariance x,vx (mm m/s)"),("sigma_x_mm","SD x (mm)"),
                                          ("observed_count",f"Valid crossings (of common N={common_count})"),("r_x_vx","Pearson r(x,vx) (dimensionless)"))):
        for index,case in enumerate(cases):
            rows = [r for r in statistics if r["case"] == case["label"] and r["cohort"] == "common_extracted_ids"]
            ax.plot(planes,[r[metric] for r in rows],color=COLORS[index],marker=MARKERS[index],label=case["label"],linewidth=1)
        ax.set(xlabel="Observation plane z (mm); flight toward decreasing z",ylabel=label)
        ax.invert_xaxis()
        ax.grid(alpha=.2)
    axes[0,0].legend(fontsize=8)
    fig.suptitle("Extraction dynamics | First -z crossings after actual pulse; common extracted IDs")
    figures = {"extraction_control__spatial_widths":fig}
    all_rows = [r for case in cases for r in case["states"] if r["status"] == "alive"]
    bounds = {}
    for key,scale in (("x_mm",1),("vx_mm_us",1000)):
        values = [r[key]*scale for r in all_rows]
        if values:
            lo,hi=min(values),max(values)
            pad = (hi-lo)*.05 if hi>lo else max(abs(lo)*.05,1.)
            bounds[key] = (lo-pad,hi+pad)
    for index,case in enumerate(cases):
        fig,axes = plt.subplots(math.ceil(len(planes)/4),4,figsize=(15,10),sharex=True,sharey=True,constrained_layout=True)
        for ax,z in zip(axes.flat,planes):
            rows = [r for r in case["states"] if r["plane_z_mm"] == z and r["status"] == "alive"]
            ax.scatter([r["x_mm"] for r in rows],[r["vx_mm_us"]*1000 for r in rows],s=12,color=COLORS[index],marker=MARKERS[index])
            ax.set(xlabel="x (mm)",ylabel="vx (m/s)",title=f"z={z:g} mm | N={len(rows)}/{len(case['sources'])}")
            if bounds:
                ax.set(xlim=bounds["x_mm"],ylim=bounds["vx_mm_us"])
        for ax in list(axes.flat)[len(planes):]:
            ax.set_visible(False)
        fig.suptitle(f"{case['label']} | Extraction x-vx; all valid crossings, common panel scales")
        figures[f"extraction_control__spatial_phase_space_{index:02d}"] = fig
    return figures

def build_comparison_figures(cases: list[dict], statistics: list[dict]) -> dict:
    """Render full-range common-cohort panels with shared comparison scales."""
    figures = {}
    fig, axes = plt.subplots(2, 3, figsize=(15, 8), constrained_layout=True)
    metrics = (("sigma_vx_m_s", "SD vx (m/s)"), ("mean_Ex_eV", "Mean Ex (eV)"), ("sigma_x_mm", "SD x (mm)"),
               ("rms_emittance_x_vx_mm_m_s", "RMS emittance x-vx (mm m/s)"), ("sigma_theta_x_deg", "SD theta x, directed states only (deg)"), ("rms_emittance_x_theta_mm_mrad", "RMS emittance x-theta (mm mrad)"))
    for ax, (metric, ylabel) in zip(axes.flat, metrics):
        for index, case in enumerate(cases):
            rows = [r for r in statistics if r["case"] == case["label"] and r["cohort"] == "common_extracted_ids"]
            ax.plot(range(len(rows)), [r[metric] for r in rows], color=COLORS[index], marker=MARKERS[index], label=case["label"], linewidth=1)
        ax.set(ylabel=ylabel, xticks=range(len(cases[0]["stages"])), xticklabels=cases[0]["stages"])
        ax.tick_params(axis="x", rotation=65)
        ax.grid(alpha=.2)
    axes[0,0].legend(fontsize=8)
    fig.suptitle("Stage evolution | Common extracted IDs tracked backward; population SD")
    figures["extraction_control__stage_widths"] = fig
    fig, axes = plt.subplots(4, 3, figsize=(12, 12), sharex="col", sharey="col", constrained_layout=True)
    for index, case in enumerate(cases):
        rows = [r for r in case["states"] if r["stage"] == "exit_z0" and r["status"] == "extracted"]
        for column, (horizontal, vertical, xlabel, ylabel) in enumerate((("x_mm", "vx_mm_us", "x (mm)", "vx (m/s)"), ("x_mm", "theta_x_deg", "x (mm)", "Theta x, xz plane (deg)"), ("y_mm", "theta_y_deg", "y (mm)", "Theta y, yz plane (deg)"))):
            ax = axes[index,column]
            ax.scatter([r[horizontal] for r in rows], [r[vertical] * (1000 if vertical == "vx_mm_us" else 1) for r in rows], color=COLORS[index], marker=MARKERS[index], s=13, alpha=.8)
            ax.set(xlabel=xlabel, ylabel=ylabel, title=f"{case['label']} | N={len(rows)}/{len(case['sources'])}")
    fig.suptitle("Exit phase space | Each ion at its own z=0 crossing, vz<0")
    figures["extraction_control__exit_phase_space"] = fig
    # The original design is defined by the long/low factor cell, never by run name.
    original = min(cases, key=lambda c: (-c["lp_length_mm"], c["lift_v"]))
    stages = [s for s in original["stages"] if s not in {"capture_mid", "transfer_mid", "lift_mid", "extraction_100"}]
    fig, axes = plt.subplots(2, math.ceil(len(stages)/2), figsize=(15, 7), sharex=True, sharey=True, constrained_layout=True)
    ids = set(original["exits"])
    for ax, stage in zip(axes.flat, stages):
        rows = [r for r in original["states"] if r["stage"] == stage and r["particle_id"] in ids and r["status"] == ("extracted" if stage == "exit_z0" else "alive")]
        ax.scatter([r["x_mm"] for r in rows], [r["vx_mm_us"]*1000 for r in rows], s=13, color=COLORS[0])
        ax.set(xlabel="x (mm)", ylabel="vx (m/s)", title=f"{stage} | available N={len(rows)}/{len(ids)}")
    for ax in list(axes.flat)[len(stages):]:
        ax.set_visible(False)
    fig.suptitle("Original design | Own extracted IDs tracked backward; common phase-space scale")
    figures["extraction_control__original_stage_phase_space"] = fig
    return figures
