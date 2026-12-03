"""Render prepared IP–prism focus statistics without scientific reselection."""
from __future__ import annotations
import math
from pathlib import Path
import numpy as np
from msplatform.visualization import ip_prism_transport as local

def _numerical_label(spec: dict) -> str:
    return f"h={','.join(f'{p:g}' for p in spec['pitch_mm'])} mm; dt <= {spec['maximum_step_us']*1000:g} ns"


def _zero_field_figure(output: Path, cases: list[dict], paired: list[dict]) -> str:
    """Compare identical per-plane common IDs and expose missing-arrival counts."""
    from matplotlib import pyplot as plt

    fig, axes = plt.subplots(len(cases), 3, figsize=(15, 3.1*len(cases)+1), squeeze=False, layout="constrained")
    for case, row_axes in zip(cases, axes):
        case_id = case["case"]["case_id"]
        selected = [r for r in paired if r["case_id"] == case_id and r["cohort"] == "common_extracted_ids"]
        for model, color, line, label in (("actual_local_field", "#0072B2", "-", "Actual local field"),
                                         ("zero_field_reference", "#D55E00", "--", "Zero-field reference")):
            rows = [r for r in selected if r["propagation_model"] == model]
            for ax, key, ylabel in zip(row_axes[:2], ("time_sigma_ns", "central90_ns"), ("Time SD on paired IDs (ns)", "Central 90% on paired IDs (ns)")):
                ax.plot([-r["z_mm"] for r in rows], [r[key] if r[key] is not None and r["paired_count"] >= 2 else np.nan for r in rows],
                        color=color, linestyle=line, label=label)
                ax.set(xlabel="Global -z (mm)", ylabel=ylabel)
        actual = [r for r in selected if r["propagation_model"] == "actual_local_field"]
        for key, color, style, label in (("actual_available_count", "#0072B2", "-", "Actual arrivals"),
                                         ("reference_available_count", "#D55E00", "--", "Reference reachable"),
                                         ("paired_count", "black", ":", "Paired at this plane")):
            row_axes[2].plot([-r["z_mm"] for r in actual], [r[key] for r in actual], color=color, linestyle=style, label=label)
        row_axes[2].set(xlabel="Global -z (mm)", ylabel="Common-cohort ID count", ylim=(0, max([r["declared_count"] for r in actual], default=0)+1))
        row_axes[0].set_title(case_id, loc="left")
        for ax in row_axes:
            ax.grid(alpha=.2)
        row_axes[1].legend(fontsize=7)
        row_axes[2].legend(fontsize=7)
    fig.suptitle("Actual versus zero-field time widths | same per-plane IDs from fixed common upstream cohort\n"
                 "Counterfactual from exact births/clocks; no electrode/collision survival. Width curves omitted for paired N < 2; counts remain visible.\nMissing IDs and full reference minima are separate CSV tables.", fontsize=11)
    local._save_figure(fig, output/"zero_field_reference_comparison")
    return "zero_field_reference_comparison"


def _virtual_aperture_figures(output: Path, aperture: list[dict], cases: list[dict]) -> list[str]:
    """Facet existing selector moments by case and plane; never mix locations."""
    from matplotlib import pyplot as plt

    metrics = (("sigma_local_theta_x_deg", "Plane-local x angle SD (deg)"),
               ("sigma_local_theta_y_deg", "Plane-local y angle SD (deg)"),
               ("sigma_local_x_mm", "Plane-local x position SD (mm)"),
               ("sigma_local_y_mm", "Plane-local y position SD (mm)"),
               ("time_sigma_ns", "Absolute arrival-time SD (ns)"),
               ("sigma_kinetic_energy_ev", "Total kinetic-energy SD (eV)"))
    names = []
    for case in cases:
        case_id = case["case"]["case_id"]
        selected = [r for r in aperture if r["case_id"] == case_id]
        for plane in dict.fromkeys(r["plane"] for r in selected):
            rows = [r for r in selected if r["plane"] == plane]
            reference = next(r for r in rows if r["shape"] == "unfiltered")
            fig, axes = plt.subplots(2, 3, figsize=(15, 10), layout="constrained")
            for shape, color, marker, style, label in (("circle", "#0072B2", "o", "-", "Circle (R)"),
                    ("y_slit", "#D55E00", "^", "--", "y slit (half-y width)")):
                points = sorted((r for r in rows if r["shape"] == shape), key=lambda r: r["half_width_mm"])
                for ax, (metric, ylabel) in zip(axes.flat, metrics):
                    ax.plot([100*r["transmission_mother"] for r in points],
                            [r[metric] if r[metric] is not None else np.nan for r in points],
                            color=color, marker=marker, linestyle=style, linewidth=1, markersize=4, label=label)
                    ax.set(xlabel="Accepted / original mother population (%)", ylabel=ylabel, xlim=(0, 100))
            for ax, (metric, _) in zip(axes.flat, metrics):
                if reference[metric] is not None:
                    ax.plot([100*reference["transmission_mother"]], [reference[metric]], marker="D",
                            markerfacecolor="none", markeredgecolor="black", linestyle="none", label="Unfiltered arrivals")
                ax.grid(alpha=.2)
            axes[0, 0].legend(fontsize=8)
            widths = ", ".join(f"{r['half_width_mm']:g}" for r in rows if r["shape"] == "circle")
            x_limit = "unlimited" if reference["slit_x_half_width_mm"] is None else f"{reference['slit_x_half_width_mm']:g} mm"
            center = ", ".join(f"{reference[f'selector_center_{a}_mm']:.6g}" for a in "xyz")
            fig.suptitle(f"{case_id} | {plane}: reference global z={reference['z_mm']:g} mm | frame={reference['frame']}\n"
                f"Declared world center x/y=({reference['center_x_mm']:g}, {reference['center_y_mm']:g}) mm; plane center xyz=({center}) mm\n"
                f"Circle R / y-slit half-y widths: [{widths}] mm; slit half-x={x_limit}; mother / IP exit / plane arrivals={reference['mother_count']}/{reference['exit_count']}/{reference['arrival_count']}\n"
                "Independent virtual selectors; unchanged velocities/energy per ion. All counts in virtual_aperture_summary.csv; N<2 widths undefined.", fontsize=10)
            name = f"virtual_aperture__{case_id}__{plane}"
            local._save_figure(fig, output/name)
            names.append(name)
    return names


def _figures(output: Path, stats: list[dict], aperture: list[dict], cases: list[dict], paired_stats: list[dict]) -> list[str]:
    from matplotlib import pyplot as plt

    colors = {"B": "#0072B2", "C": "#D55E00", "D": "#009E73"}
    groups = list(dict.fromkeys(c["case"]["label"] for c in cases))
    styles = ("-", "--", "-.", ":")
    fig, axes = plt.subplots(len(groups), 3, figsize=(15, 3.4*len(groups)+1), squeeze=False, sharex="col", sharey="col", layout="constrained")
    for case in cases:
        spec = case["case"]
        group = groups.index(spec["label"])
        siblings = [c for c in cases if c["case"]["label"] == spec["label"]]
        style = styles[siblings.index(case) % len(styles)]
        rows = [r for r in stats if r["case_id"] == spec["case_id"] and r["cohort"] == "own_extracted_ids" and r["frame"] == "global_z"]
        color = colors.get(spec["label"][:1], "#555555")
        for ax, metric, label in zip(axes[group], ("time_sigma_ns", "central68_ns", "central90_ns"), ("Population SD t (ns)", "Central 68% width (ns)", "Central 90% width (ns)")):
            ax.plot([-r["z_mm"] for r in rows],
                    [r[metric] if r[metric] is not None and r["count"] >= 2 and not r["missing_ids"] else np.nan for r in rows],
                    label=f"{spec['case_id']} | {_numerical_label(spec)}", color=color, linestyle=style)
            ax.set(xlabel="Global -z (mm); actual sampled crossings", ylabel=label)
        axes[group, 0].set_title(spec["label"], loc="left")
    for row in axes:
        row[-1].legend(fontsize=7, loc="center left", bbox_to_anchor=(1.02, .5))
    fig.suptitle("Actual local-field time widths | complete fixed IP exit cohort only\nGaps mark missing IDs or N < 2; all available-arrival widths and sampled minima remain in CSV")
    local._save_figure(fig, output / "time_focus")
    columns = min(3, len(cases))
    fig, axes = plt.subplots(math.ceil(len(cases)/columns), columns, figsize=(5*columns, 3.6*math.ceil(len(cases)/columns)+1), squeeze=False, layout="constrained")
    for case, ax in zip(cases, axes.flat):
        spec = case["case"]
        for frame, style in (("global_z", "-"), ("reference_normal", "--")):
            rows = [r for r in paired_stats if r["case_id"] == spec["case_id"] and r["cohort"] == "own_extracted_ids" and r["frame"] == frame]
            ax.plot([-r["z_mm"] for r in rows], [r["time_sigma_ns"] if r["time_sigma_ns"] is not None else np.nan for r in rows], style, color=colors.get(spec["label"][:1], "#555555"), label=frame)
        ax.set(xlabel="Reference global -z (mm)", ylabel="Population SD t (ns)", title=spec["case_id"]+"\n"+_numerical_label(spec))
    for ax in list(axes.flat)[len(cases):]:
        ax.set_visible(False)
    fig.legend(*axes.flat[0].get_legend_handles_labels(), loc="outside upper center", ncol=2,
               title="Actual crossing planes | same IDs paired at each plane; missing IDs in CSV")
    local._save_figure(fig, output / "normal_comparison")
    return ["time_focus", "normal_comparison", *_virtual_aperture_figures(output, aperture, cases)]


def _transport_figures(output: Path, cases: list[dict], stats: list[dict], snapshots: list[dict], epoch: float) -> list[str]:
    """Reuse canonical actual-state plots and display existing along-plane moments."""
    from matplotlib import pyplot as plt

    names = []
    # The established renderers use one case per row, never superpose nine clouds.
    for mass in sorted({c["case"]["mass_u"] for c in cases}):
        subset = [c for c in cases if c["case"]["mass_u"] == mass]
        suffix = "" if len(subset) == len(cases) else f"_mass_{mass:g}"
        for name, builder in (("exit_phase_space", lambda: local.build_exit_phase_space_figure(subset, mass)),
                              ("exit_time_energy", lambda: local.build_time_energy_figure(subset, mass, epoch))):
            local._save_figure(builder(), output/(name+suffix))
            names.append(name+suffix)
    for axis in ("y", "x"):
        name = f"packet_spatial_evolution_{axis}z"
        local._save_figure(local.build_spatial_snapshots_figure(cases, snapshots, epoch, axis), output/name)
        names.append(name)
    groups = list(dict.fromkeys(c["case"]["label"] for c in cases))
    fig, axes = plt.subplots(len(groups), 6, figsize=(23, 3.2*len(groups)+1), squeeze=False, sharex="col", sharey="col", layout="constrained")
    metrics = (("sigma_x_mm", "x position SD (mm)"), ("sigma_y_mm", "y position SD (mm)"),
               ("sigma_theta_x_deg", "xz angle SD (deg)"), ("sigma_theta_y_deg", "yz angle SD (deg)"),
               ("sigma_kinetic_energy_ev", "Total K SD (eV)"), ("count", "Arriving / fixed source IDs"))
    colors = {"B": "#0072B2", "C": "#D55E00", "D": "#009E73"}
    for group, label in enumerate(groups):
        for index, case in enumerate(c for c in cases if c["case"]["label"] == label):
            spec = case["case"]
            rows = [r for r in stats if r["case_id"] == spec["case_id"] and r["cohort"] == "own_extracted_ids" and r["frame"] == "global_z"]
            for ax, (key, ylabel) in zip(axes[group], metrics):
                ax.plot([-r["z_mm"] for r in rows], [r[key] if r[key] is not None else np.nan for r in rows],
                        linestyle=("-", "--", "-.", ":")[index % 4], color=colors.get(label[:1], "#555555"),
                        label=spec["case_id"]+" | "+_numerical_label(spec))
                ax.set(xlabel="Global -z (mm)", ylabel=ylabel)
        axes[group, 0].set_title(label, loc="left")
        axes[group, -1].legend(fontsize=6, loc="center left", bbox_to_anchor=(1.02, .5))
    fig.suptitle("Actual local-field transport | projected global angles, population SD, all available IDs; arrival counts expose loss selection")
    local._save_figure(fig, output/"transport_widths")
    return [*names, "transport_widths"]
