"""Export bounded IP/P1 geometry sections and native nominal-axis field probes.

Geometry is rasterized from the actual frozen CSG at an explicitly off-axis
x section. Field profiles are fixed-axis probes, never particle-force samples.
"""
from __future__ import annotations


import numpy as np











def _geometry_figure(cases: list, box: list, section_x: float, pixel: float):
    from matplotlib import pyplot as plt
    from matplotlib.colors import ListedColormap
    from matplotlib.patches import Patch
    colors = ["white", "#b9b9b9", "#444444", "#56B4E9", "#E69F00"]
    has_lens = any(c["has_lens"] for c in cases)
    if has_lens:
        colors += ["#0072B2", "#D55E00"]
    rows = (len(cases)+1)//2
    figure, axes = plt.subplots(rows, 2, figsize=(16, 5*rows), sharex=True, sharey=True, squeeze=False)
    for ax, case in zip(axes.flat, cases):
        image, extent = case["section_image"], case["section_extent"]
        ax.imshow(image, origin="lower", extent=extent, interpolation="nearest",
                  cmap=ListedColormap(colors), vmin=0, vmax=len(colors)-1, aspect="equal")
        exit_z = case["exit_z_mm"]
        nominal_y = case["nominal_y_mm"]
        front = case["shield_front_z_mm"]
        ax.axvline(exit_z, color="black", linewidth=1)
        ax.text(exit_z+1, box[4]-2, f"Source plane\nz={exit_z:.3f} mm", va="top", fontsize=8)
        near_z = case["projected_near_z_mm"]
        ax.plot(near_z, nominal_y, marker="+", color="black", markersize=7)
        ax.text(near_z-2, nominal_y+2, f"Near edge\nz={near_z:.3f}", ha="right", fontsize=7,
                bbox=dict(facecolor="white", alpha=0.8, edgecolor="none", pad=1))
        ax.annotate("E14 to shield: 1 mm", xy=(front+0.5, nominal_y-16),
                    xytext=(exit_z+12, box[1]+8), fontsize=8,
                    arrowprops=dict(arrowstyle="->", color="#444444"))
        ax.annotate("P1", xy=(-65, -47), xytext=(-86, -29), fontsize=9,
                    arrowprops=dict(arrowstyle="->", color="black"))
        ax.annotate("Ground shield", xy=(-95, -75), xytext=(-118, -91), fontsize=8,
                    arrowprops=dict(arrowstyle="->", color="black"))
        label = case["case_id"] if has_lens else f"D = {case['distance_mm']:.3f} mm"
        ax.set_title(f"{label}; equal physical scale", fontsize=11)
        ax.set_xlim(box[2], box[5]);ax.set_ylim(box[1], box[4])
        ax.set_xlabel("MR z (mm); forward flight toward -z")
        ax.set_ylabel("MR y (mm)")
    for ax in axes.flat[len(cases):]:
        ax.set_visible(False)
    figure.suptitle(f"Actual CSG YZ section at x = +{section_x:g} mm (off-axis)\n"
                   "Source and P1-distance references belong to the beam axis x = 0", fontsize=13)
    labels = [(1, "IP conductors"), (2, "E14 LP shield"), (3, "P1 ground shield"), (4, "P1 biased side electrode")]
    if has_lens:
        labels += [(5, "Quadrupole x rods"), (6, "Quadrupole y rods")]
    figure.legend(handles=[Patch(facecolor=colors[k], edgecolor="black", label=label) for k, label in labels],
                  loc="lower center", ncol=3 if has_lens else 4, frameon=False)
    figure.tight_layout(rect=(0, 0.05, 1, 0.92))
    return figure


def _field_figure(cases: list):
    from matplotlib import pyplot as plt
    figure, axes = plt.subplots(3, 1, figsize=(12, 10), sharex=True)
    styles = [("#000000", "-", "o"), ("#0072B2", "--", "s"),
              ("#D55E00", ":", "^"), ("#009E73", "-.", "D")]
    quantities = [("potential_v", "Potential (V)"), ("ey_v_per_mm", "Ey (V/mm)"), ("ez_v_per_mm", "Ez (V/mm)")]
    has_lens = any(c["has_lens"] for c in cases)
    for index, case in enumerate(cases):
        color, line, marker = styles[index % len(styles)]
        distance = np.array([case["exit_z_mm"]-r["z_mm"] for r in case["axis"]])
        case_label = case["case_id"] if has_lens else f"D = {case['distance_mm']:.3f} mm"
        for ax, (key, label) in zip(axes, quantities):
            values = [r[key] for r in case["axis"]]
            ax.plot(distance, values, color=color, linestyle=line, marker=marker,
                    markevery=max(1, len(distance)//14), markersize=3, linewidth=1.3,
                    label=case_label)
            ax.set_ylabel(label);ax.grid(alpha=0.2)
        axes[-1].annotate(case_label if has_lens else f"{case['distance_mm']:.3f} mm", xy=(distance[-1], case["axis"][-1]["ez_v_per_mm"]),
                          xytext=(3, 7), textcoords="offset points", fontsize=8, color=color)
    axes[0].legend(loc="best", ncol=2, frameon=False)
    axes[-1].set_xlim(0, max(c["exit_z_mm"]-c["axis"][-1]["z_mm"] for c in cases)*1.08)
    axes[-1].set_xlabel("Forward distance from relocated source plane (mm)")
    figure.suptitle("Native nominal-axis field probes: x = 0, y = source nominal y\n"
                   "Actual finite fields; these are not trajectory-force samples or sharp field-entry boundaries", fontsize=12)
    figure.tight_layout(rect=(0, 0, 1, 0.93))
    return figure


def _lens_geometry_figure(case: dict, plans: list[dict]):
    """Show every finite rod in three geometry sections at actual PA node planes."""
    from matplotlib import pyplot as plt
    from matplotlib.patches import Circle, Polygon, Patch

    figure, axes = plt.subplots(1, 3, figsize=(15, 5), layout="constrained")
    name = plans[0]["lens_element_name"]
    rods = plans[0]["rods"]
    styles = {"x": ("#0072B2", "///"), "y": ("#D55E00", "...")}
    for ax, plan in zip(axes, plans):
        h, v = plan["horizontal_mm"], plan["vertical_mm"]
        for rod in plan["rods"]:
            color, hatch = styles[rod["pair"]]
            mask = rod["mask"]
            ax.scatter(h[mask], v[mask], s=4, color=color, marker="s" if rod["pair"] == "x" else "o", rasterized=True)
            for kind, points in rod["sections"]:
                style = dict(facecolor=color, alpha=.25, edgecolor="black", hatch=hatch, linewidth=.8)
                ax.add_patch(Circle(points[:2], points[2], **style) if kind == "circle" else Polygon(points, closed=True, **style))
                center = points[:2] if kind == "circle" else np.mean(points, axis=0)
                ax.annotate(rod["name"], center, ha="center", va="center", fontsize=7)
        a, b = plan["axes"]
        ax.set(xlabel=f"MR {'xyz'[a]} (mm)", ylabel=f"MR {'xyz'[b]} (mm)", aspect="equal",
               title=f"{'xyz'[a].upper()}{'xyz'[b].upper()}: requested {'xyz'[plan['fixed_axis']]}={plan['requested_mm']:g}\nActual node plane={plan['actual_mm']:g} mm",
               xlim=(plan["display_bounds_mm"][0], plan["display_bounds_mm"][2]),
               ylim=(plan["display_bounds_mm"][1], plan["display_bounds_mm"][3]))
    handles = [Patch(facecolor=color, edgecolor="black", hatch=hatch,
                     label=f"{pair} rods: {next(e['voltage_v'] for e in rods if e['pair'] == pair):+g} V")
               for pair, (color, hatch) in styles.items()]
    figure.legend(handles=handles, loc="outside lower center", ncol=2)
    figure.suptitle(f"{case['case_id']} | {name}: finite quadrupole geometry\nCSG samples at native grid coordinates; outlines are exact sections, not a Fly collision qualification", fontsize=11)
    return figure
