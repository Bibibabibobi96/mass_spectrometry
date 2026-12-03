"""IP-specific comparison Figures from admitted observations and component sections."""
from __future__ import annotations
import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
import numpy as np
from msplatform.analysis.ip_extraction_figures import COLORS, MARKERS
LINESTYLES = ("-", "--", ":", "-.")

def _bounds(values: list[float]) -> tuple[float, float]:
    if not values:
        return -1., 1.
    low, high = min(values), max(values)
    padding = .05*(high-low) if high > low else max(abs(low)*.05, 1.e-6)
    return low-padding, high+padding

def _draw_sections(ax, sections: dict, view: str) -> dict:
    """Draw exact caller-prepared component sections and their actual centroids."""
    from matplotlib.patches import Rectangle, Circle, Polygon
    anchors = {}
    for eid, kind, p, center in sections[view]:
        color = {10:"#E69F00",11:"#0072B2"}.get(eid,"#D9DDE1")
        style = dict(facecolor=color,edgecolor="#444444",linewidth=.65)
        if kind == "rect":
            ax.add_patch(Rectangle((p[0],p[1]),p[2]-p[0],p[3]-p[1],**style))
        elif kind == "circle":
            ax.add_patch(Circle(p[:2],p[2],**style))
        else:
            ax.add_patch(Polygon(p,closed=True,**style))
        anchors.setdefault(eid,[]).append(center)
    return anchors

def build_electrode_comparison_figures(cases: list[dict], sections: list[dict]) -> tuple[dict, dict]:
    """Compare equal-scale LP cuts and explicitly cropped auxiliary profiles."""
    if not cases:
        raise ValueError("electrode comparison requires at least one declared case")
    names = {5:"Pull",6:"Push",7:"Upper side",8:"Lower side",10:"Outer auxiliary",11:"Inner auxiliary",14:"LP shield"}
    cross, cross_axes = plt.subplots(1,len(cases),figsize=(5*len(cases),5),squeeze=False,constrained_layout=True)
    auxiliary, aux_axes = plt.subplots(len(cases),2,figsize=(13,3.3*len(cases)),squeeze=False,constrained_layout=True)
    all_bounds, outer_bounds, inner_bounds = [], [], []
    for section in sections:
        for eid, bounds in section["bounds"]:
            all_bounds.extend(bounds)
            if eid == 10:
                outer_bounds.extend(bounds)
            if eid == 11:
                inner_bounds.extend(bounds)
    if not outer_bounds or not inner_bounds:
        raise ValueError("frozen geometry requires both outer and inner auxiliary electrodes")
    x_limits = _bounds([p[a][0] for p in all_bounds for a in (0,1)])
    z_limits = _bounds([p[a][2] for p in all_bounds for a in (0,1)])
    outer_y = _bounds([p[a][1] for p in outer_bounds for a in (0,1)])
    inner_y = _bounds([p[a][1] for p in inner_bounds for a in (0,1)])
    planes = []
    for index,(case, section) in enumerate(zip(cases, sections, strict=True)):
        config = case["config"]
        center = config["baseline"]["geometry"]["lp_center_mm"]
        origin = config["coordinate_transform"]["translation_mm"][2]
        ax = cross_axes[0,index]
        anchors = _draw_sections(ax,section,"cross")
        # Keep one label per electrical group, with sorted anchors to avoid overlap.
        targets = [(eid,max(points,key=lambda p:p[0])) for eid,points in anchors.items()]
        label_margin = .1*(z_limits[1]-z_limits[0])
        label_positions = np.linspace(z_limits[0]+label_margin,z_limits[1]-label_margin,len(targets))
        for (eid,target),z_text in zip(sorted(targets,key=lambda p:p[1][1]),label_positions,strict=True):
            ax.annotate(f"E{eid} {names[eid]}",xy=target,xytext=(x_limits[1]+.7,z_text),fontsize=7,
                        va="center",arrowprops=dict(arrowstyle="-",linewidth=.6,color="#444444"))
        ax.set(xlim=(x_limits[0],x_limits[1]+5),ylim=z_limits,xlabel="x transverse (mm)",ylabel="z extraction (mm)",
               title=f"{case['label']}\nActual section at slow y = {center:g} mm")
        ax.set_aspect("equal")
        for column,limits in enumerate((outer_y,inner_y)):
            ax = aux_axes[index,column]
            aux_anchors = _draw_sections(ax,section,"top")
            annotation_height = x_limits[1]+.15*(x_limits[1]-x_limits[0])
            for eid in (10,11):
                positions = [p for p in aux_anchors.get(eid,[]) if limits[0] <= p[0] <= limits[1]]
                if positions:
                    target = max(positions,key=lambda p:p[1])
                    label_y = limits[0]+(limits[1]-limits[0])*(.25 if eid==10 else .75)
                    label = f"E{eid} {names[eid]}" if column==0 else f"E{eid}"
                    label_height = annotation_height
                    if column==1:
                        label_height += (.07 if eid==10 else -.07)*(x_limits[1]-x_limits[0])
                    ax.annotate(label,xy=target,xytext=(label_y,label_height),ha="center",fontsize=8,
                                arrowprops=dict(arrowstyle="-",linewidth=.6,color="#444444"))
            auxiliary_limits = (x_limits[0],x_limits[1]+.3*(x_limits[1]-x_limits[0]))
            ax.set(xlim=limits,ylim=auxiliary_limits,xlabel="y slow drift (mm)",ylabel="x transverse (mm)",
                   title=f"{case['label']} | Full outer length; stretched scale" if column==0 else "Inner close-up | equal scale")
            ax.set_aspect("auto" if column==0 else "equal")
            ax.grid(alpha=.15)
        planes.append(dict(case=case["label"],cross_slow_y_mm=center,equatorial_z_mm=origin))
    cross.suptitle("LP extraction electrode sections | Gray main conductors; orange E10; blue E11")
    auxiliary.suptitle("Actual equatorial CSG sections | Full outer profile and inner close-up\n"
                       "Views are cropped to auxiliary regions; gray context is intersected metal, not projected bounds")
    metadata = dict(planes=planes,cross_x_limits_mm=list(x_limits),cross_z_limits_mm=list(z_limits),
                    outer_y_limits_mm=list(outer_y),inner_y_limits_mm=list(inner_y),
                    auxiliary_transverse_limits_mm=[x_limits[0],x_limits[1]+.3*(x_limits[1]-x_limits[0])],
                    geometry_scope="Actual frozen CSG plane intersections and cutout subtraction; no bounding boxes substituted for electrodes",
                    scales="Cross sections and inner close-ups equal physical scale; full outer longitudinal profiles explicitly stretched",
                    clipping="Auxiliary-region close-ups only; not a full-apparatus view; all cases use identical limits")
    return {"geometry_main_sections":cross,"geometry_auxiliary_profiles":auxiliary},metadata

def build_geometry_figures(cases: list[dict], plane_statistics: list[dict], planes: list[float], common: list[int], sections: list[dict]) -> tuple[dict, dict]:
    """Use shared full-range axes and globally fixed bins; display every own exit."""
    exits = [[r for r in c["states"] if r["stage"] == "exit_z0" and r["status"] == "extracted"] for c in cases]
    prepared = []
    for rows in exits:
        times = [r["t_us"] for r in rows]
        center = float(np.mean(times)) if times else 0.
        prepared.append([{**r, "centered_t_ns": (r["t_us"]-center)*1000} for r in rows])
    keys = ("x_mm", "y_mm", "theta_x_deg", "theta_y_deg", "centered_t_ns", "total_energy_eV")
    bounds = {key: _bounds([r[key] for rows in prepared for r in rows]) for key in keys}
    bins = {key: np.linspace(*bounds[key], 21) for key in ("theta_x_deg", "theta_y_deg", "centered_t_ns", "total_energy_eV")}
    phase, axes = plt.subplots(len(cases), 3, figsize=(12, 3.4*len(cases)), squeeze=False, constrained_layout=True)
    pairs = (("x_mm", "theta_x_deg", "x (mm)", "xz angle (deg)"),
             ("y_mm", "theta_y_deg", "y (mm)", "yz angle (deg)"),
             ("centered_t_ns", "total_energy_eV", "Arrival time minus case mean (ns)", "Total kinetic energy (eV)"))
    for index, (case, rows) in enumerate(zip(cases, prepared, strict=True)):
        for ax, (x, y, xlabel, ylabel) in zip(axes[index], pairs, strict=True):
            ax.scatter([r[x] for r in rows], [r[y] for r in rows], s=13, color=COLORS[index], marker=MARKERS[index])
            ax.set(xlim=bounds[x], ylim=bounds[y], xlabel=xlabel, ylabel=ylabel,
                   title=f"{case['label']} | own exits {len(rows)}/{len(case['sources'])}")
            ax.grid(alpha=.2)
    phase.suptitle("Exit z=0 phase space | Individual crossing states; all tails retained")
    distributions, axes = plt.subplots(2, 2, figsize=(11, 8), constrained_layout=True)
    for ax, key, label in zip(axes.flat, bins, ("xz angle (deg)", "yz angle (deg)", "Arrival time minus case mean (ns)", "Total kinetic energy (eV)"), strict=True):
        for index, (case, rows) in enumerate(zip(cases, prepared, strict=True)):
            if rows:
                ax.hist([r[key] for r in rows], bins=bins[key], weights=np.ones(len(rows))/len(rows), histtype="step",
                        color=COLORS[index], linestyle=LINESTYLES[index], label=f"{case['label']} N={len(rows)}")
        ax.set(xlabel=label, ylabel="Probability per bin", xlim=bounds[key])
        ax.grid(alpha=.2)
    axes[0, 0].legend(fontsize=8)
    distributions.suptitle("Own-exit distributions | Shared bins; full range; each case normalized by its exit N")
    evolution, axes = plt.subplots(4, 2, figsize=(11, 12), constrained_layout=True)
    cohort = "common_extracted_ids" if common else "all_available_alive"
    metrics = (("sigma_x_mm", "SD x (mm)"), ("sigma_y_mm", "SD y (mm)"),
               ("sigma_theta_x_deg", "SD xz angle (deg)"), ("sigma_theta_y_deg", "SD yz angle (deg)"),
               ("rms_emittance_x_theta_mm_mrad", "RMS x-angle emittance (mm mrad)"),
               ("rms_emittance_y_theta_mm_mrad", "RMS y-angle emittance (mm mrad)"),
               ("sigma_t_ns", "Arrival-time SD (ns)"), ("sigma_total_energy_eV", "Total kinetic energy SD (eV)"))
    for ax, (metric, label) in zip(axes.flat, metrics, strict=True):
        for index, case in enumerate(cases):
            rows = [r for r in plane_statistics if r["case"] == case["label"] and r["cohort"] == cohort]
            observed = [r["observed_count"] for r in rows]
            counts = (f"{observed[0]} at all {len(rows)} planes" if len(set(observed)) == 1
                      else f"{min(observed)}-{max(observed)}; per-plane counts in CSV")
            ax.plot(planes, [np.nan if r[metric] is None else r[metric] for r in rows], color=COLORS[index],
                    marker=MARKERS[index], linestyle=LINESTYLES[index], label=f"{case['label']} | valid N={counts}")
        ax.set(xlabel="Observation z (mm); flight toward decreasing z", ylabel=label)
        ax.invert_xaxis()
        ax.grid(alpha=.2)
    handles,labels = axes[0,0].get_legend_handles_labels()
    evolution.legend(handles,labels,loc="outside upper center",ncol=2,fontsize=8,frameon=False,
                     title=f"Extraction plane evolution\n{cohort}; common exit N={len(common)} | Recorded bounded crossings")
    geometry_figures, geometry_metadata = build_electrode_comparison_figures(cases, sections)
    return {**geometry_figures,"geometry_exit_phase_space": phase, "geometry_exit_distributions": distributions,
            "geometry_plane_evolution": evolution}, dict(bounds=bounds, histogram_bins={k: v.tolist() for k, v in bins.items()},
                                                       histogram_normalization="one case exit ensemble sums to probability one", plane_plot_cohort=cohort,
                                                       geometry_views=geometry_metadata)
