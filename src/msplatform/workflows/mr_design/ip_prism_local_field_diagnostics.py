"""Export bounded IP/P1 geometry sections and native nominal-axis field probes.

Geometry is rasterized from the actual frozen CSG at an explicitly off-axis
x section. Field profiles are fixed-axis probes, never particle-force samples.
"""
from __future__ import annotations

import csv
import json
from pathlib import Path

import numpy as np

from msplatform.execution.retention import file_record
from msplatform.components.ion_processor.assembly_geometry import (
    transformed_shape_bounds, transformed_shape_mask, transformed_electrode_mask,
)
from msplatform.components.ion_processor.section_geometry import transformed_section_shapes


def _node_plan(name: str, fixed: int, requested: float, axes: tuple, low: np.ndarray,
               high: np.ndarray, box: np.ndarray, pitch: np.ndarray, dimensions: list) -> dict:
    index = int(np.rint((requested-box[fixed])/pitch[fixed]))
    if index < 0 or index >= dimensions[fixed]:
        raise ValueError("requested mesh plane outside PA")
    grids, indices = [], []
    for axis in axes:
        ii = np.arange(dimensions[axis])
        values = box[axis]+pitch[axis]*ii
        if axis == 0:
            ii = np.concatenate((ii[:0:-1], ii))
            values = np.concatenate((-values[:0:-1], values))
        keep = (values >= low[axis]) & (values <= high[axis])
        if not keep.any():
            raise ValueError("display crop contains no PA nodes")
        grids.append(values[keep]); indices.append(ii[keep])
    return dict(name=name, fixed_axis=fixed, requested_mm=float(requested),
                actual_mm=float(box[fixed]+index*pitch[fixed]), fixed_index=index,
                axes=axes, grids=grids, indices=indices,
                display_bounds_mm=[float(low[a]) for a in axes]+[float(high[a]) for a in axes])


def _lens_slice_plans(prepared: dict) -> list[dict]:
    """Three nearest-node views per finite lens; crop margin is one actual cell."""
    checks = prepared["geometry_checks"]
    box, pitch = np.array(checks["box_mm"], float), np.array(checks["pitch_mm"], float)
    groups = {}
    for electrode in prepared["geometry"].get("lens_electrodes", []):
        groups.setdefault(electrode["element_name"], []).append(electrode)
    plans = []
    for name, electrodes in groups.items():
        if not name or any(c not in "abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ0123456789_-" for c in name):
            raise ValueError("lens element name must be a path-safe identifier")
        spec = electrodes[0]["specification"]
        if any(e["specification"] != spec for e in electrodes):
            raise ValueError("lens element must share one frozen specification")
        bounds = np.array([transformed_shape_bounds(s) for e in electrodes for s in e["solids"]])
        low = np.maximum(bounds[:, :3].min(0)-pitch, [-box[3], box[1], box[2]])
        high = np.minimum(bounds[:, 3:].max(0)+pitch, box[3:])
        pairs = "; ".join(f"{pair} rods {next(e['voltage_v'] for e in electrodes if e['pair'] == pair):+g} V"
                          for pair in ("x", "y"))
        for view, fixed, axes in (("xy_center", 2, (0, 1)), ("xz_center_y", 1, (0, 2)), ("yz_center_x", 0, (1, 2))):
            plan = _node_plan(f"lens_{name}_{view}", fixed, spec["center_mm"][fixed], axes,
                              low, high, box, pitch, checks["grid_dimensions"])
            plan.update(lens_element_name=name, lens_description=f"{name}: finite quadrupole rods; {pairs}")
            plans.append(plan)
    return plans


def _polygon_mask(part: dict, x: float, points: np.ndarray, shape: tuple) -> np.ndarray:
    from matplotlib.path import Path as PlotPath
    if not part["x"][0] <= x <= part["x"][1]:
        return np.zeros(shape, bool)
    return PlotPath(part["polygon_yz_mm"]).contains_points(points).reshape(shape)


def _section(geometry: dict, x: float, box: list, pixel_mm: float) -> tuple[np.ndarray, list]:
    """Evaluate CSG at pixel centres; resolution is a declared display control."""
    ny, nz = [int(np.ceil((box[a+3]-box[a])/pixel_mm)) for a in (1, 2)]
    ys = box[1] + (np.arange(ny)+0.5)*(box[4]-box[1])/ny
    zs = box[2] + (np.arange(nz)+0.5)*(box[5]-box[2])/nz
    image = np.zeros((ny, nz), np.uint8)
    for electrode in geometry["ion_processor_electrodes"]+geometry.get("lens_electrodes", []):
        for solid in electrode["solids"]:
            bounds = transformed_shape_bounds(solid)
            if not bounds[0] <= x <= bounds[3]:
                continue
            yi = np.flatnonzero((ys >= bounds[1]) & (ys <= bounds[4]))
            zi = np.flatnonzero((zs >= bounds[2]) & (zs <= bounds[5]))
            if not len(yi) or not len(zi):
                continue
            y, z = np.meshgrid(ys[yi], zs[zi], indexing="ij")
            mask = transformed_shape_mask(solid, np.broadcast_arrays(x, y, z))
            for hole in electrode["cutouts"]:
                mask &= ~transformed_shape_mask(hole, np.broadcast_arrays(x, y, z))
            region = image[np.ix_(yi, zi)]
            category = (5 if electrode["pair"] == "x" else 6) if electrode.get("namespace") == "quadrupole_lens" else (2 if electrode["electrode_id"] == 14 else 1)
            region[mask] = category
            image[np.ix_(yi, zi)] = region
    y, z = np.meshgrid(ys, zs, indexing="ij")
    points = np.column_stack((y.ravel(), z.ravel()))
    for shield in geometry["prism_ground_shields"]:
        mask = np.zeros(image.shape, bool)
        for body in shield["body_sections"]:
            mask |= _polygon_mask(body, x, points, image.shape)
        mask &= ~_polygon_mask(dict(x=shield["x"], polygon_yz_mm=shield["prism_clearance_polygon_yz_mm"]), x, points, image.shape)
        for slot in shield["rectangular_slots_mm"]:
            mask &= ~transformed_shape_mask(dict(shape="box", min_mm=slot[:3], max_mm=slot[3:]), np.broadcast_arrays(x, y, z))
        image[mask] = 3
    for electrode in geometry["prism_electrodes"]:
        for part in electrode["parts"]:
            image[_polygon_mask(part, x, points, image.shape)] = 4
    return image, [box[2], box[5], box[1], box[4]]


def _geometry_figure(cases: list, box: list, section_x: float, pixel: float):
    from matplotlib import pyplot as plt
    from matplotlib.colors import ListedColormap
    from matplotlib.patches import Patch
    colors = ["white", "#b9b9b9", "#444444", "#56B4E9", "#E69F00"]
    has_lens = any(c["prepared"]["geometry"].get("lens_electrodes") for c in cases)
    if has_lens:
        colors += ["#0072B2", "#D55E00"]
    rows = (len(cases)+1)//2
    figure, axes = plt.subplots(rows, 2, figsize=(16, 5*rows), sharex=True, sharey=True, squeeze=False)
    for ax, case in zip(axes.flat, cases):
        prepared = case["prepared"]
        image, extent = _section(prepared["geometry"], section_x, box, pixel)
        ax.imshow(image, origin="lower", extent=extent, interpolation="nearest",
                  cmap=ListedColormap(colors), vmin=0, vmax=len(colors)-1, aspect="equal")
        exit_z = prepared["exit_z_mm"]
        nominal_y = prepared["geometry_checks"]["nominal_y_mm"]
        shield = prepared["geometry"]["prism_ground_shields"][0]
        front = shield["extension_to_accelerator_exit"]["resolved_end_z_mm"]
        ax.axvline(exit_z, color="black", linewidth=1)
        ax.text(exit_z+1, box[4]-2, f"Source plane\nz={exit_z:.3f} mm", va="top", fontsize=8)
        near_z = prepared["projected_near_z_mm"]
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
    has_lens = any(c["prepared"]["geometry"].get("lens_electrodes") for c in cases)
    for index, case in enumerate(cases):
        color, line, marker = styles[index % len(styles)]
        distance = np.array([case["prepared"]["exit_z_mm"]-r["z_mm"] for r in case["axis"]])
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
    axes[-1].set_xlim(0, max(c["prepared"]["exit_z_mm"]-c["axis"][-1]["z_mm"] for c in cases)*1.08)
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
    rods = [e for e in case["prepared"]["geometry"]["lens_electrodes"] if e["element_name"] == name]
    styles = {"x": ("#0072B2", "///"), "y": ("#D55E00", "...")}
    for ax, plan in zip(axes, plans):
        h, v = np.meshgrid(*plan["grids"], indexing="xy")
        xyz = [None]*3
        xyz[plan["fixed_axis"]] = np.full(h.shape, plan["actual_mm"])
        for axis, values in zip(plan["axes"], (h, v)):
            xyz[axis] = values
        for rod in rods:
            color, hatch = styles[rod["pair"]]
            mask = transformed_electrode_mask([rod], xyz)
            ax.scatter(h[mask], v[mask], s=4, color=color, marker="s" if rod["pair"] == "x" else "o", rasterized=True)
            for solid in rod["solids"]:
                for kind, points in transformed_section_shapes(solid, plan["fixed_axis"], plan["actual_mm"], plan["axes"]):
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


def export_field_diagnostics(run: Path) -> dict:
    """Write English PNG/SVG and source-bound metadata into the analysis run.

    Consumes frozen geometry and native axis CSV only; no solver, GUI, source
    edits, interpolation, smoothing, trajectory filtering or field inference.
    """
    import matplotlib
    matplotlib.use("Agg")
    from matplotlib import pyplot as plt
    run = Path(run).resolve()
    resolved_path = run/"inputs/resolved_study.json"
    resolved = json.loads(resolved_path.read_text(encoding="utf-8-sig"))
    if not resolved["cases"]:
        raise ValueError("at least one declared distance case required for the comparison figure")
    output = run/"results/local_field_diagnostics"
    output.mkdir(parents=True, exist_ok=True)
    cases, sources = [], [file_record(resolved_path)]
    required = {"z_mm", "potential_v", "ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm", "electrode"}
    for case in resolved["cases"]:
        directory = Path(case["directory"])
        geometry_path, axis_path = directory/"geometry.json", directory/"axis_field.csv"
        prepared = json.loads(geometry_path.read_text(encoding="utf-8-sig"))
        with axis_path.open(encoding="utf-8-sig", newline="") as stream:
            reader = csv.DictReader(stream)
            if set(reader.fieldnames or ()) != required:
                raise ValueError("native axis field columns differ")
            rows = [{key: float(value) for key, value in row.items()} for row in reader]
        if len(rows) < 2 or not all(np.isfinite(v) for row in rows for v in row.values()):
            raise ValueError("axis profile needs finite native samples")
        if any(a["z_mm"] <= b["z_mm"] for a, b in zip(rows, rows[1:])):
            raise ValueError("axis samples must follow negative-z flight")
        cases.append(dict(case, prepared=prepared, axis=rows))
        sources.extend((file_record(geometry_path), file_record(axis_path)))
    box = resolved["contract"]["numerics"]["box_mm"]
    pitch = resolved["contract"]["numerics"]["pitch_mm"]
    positive_parts = [p for p in cases[0]["prepared"]["geometry"]["prism_electrodes"][0]["parts"] if p["x"][0] > 0]
    section_x = min(p["x"][0] for p in positive_parts)+pitch[0]
    pixel = min(pitch)
    figures = {"local_geometry_yz_sections": _geometry_figure(cases, box, section_x, pixel),
               "nominal_axis_field_profiles": _field_figure(cases)}
    lens_sections = []
    for index, case in enumerate(cases):
        plans = _lens_slice_plans(case["prepared"])
        for offset in range(0, len(plans), 3):
            group = plans[offset:offset+3]
            figures[f"case_{index:02d}__lens_{group[0]['lens_element_name']}_sections"] = _lens_geometry_figure(case, group)
        lens_sections.extend(dict(case_id=case["case_id"], **{k: v for k, v in p.items() if k not in {"grids", "indices"}}) for p in plans)
    assets = []
    for name, figure in figures.items():
        for extension in ("png", "svg"):
            destination = output/f"{name}.{extension}"
            figure.savefig(destination, dpi=200, facecolor="white")
            assets.append(file_record(destination))
        plt.close(figure)
    metadata = dict(schema_version=1, role="ip_p1_local_geometry_field_diagnostics", source_run=run.name,
                    sources=sources, generator=file_record(Path(__file__)), figures=assets,
                    frame="MR instrument frame; z acceleration, y slow drift, x transverse", units="mm, V, V/mm",
                    section_x_mm=section_x, geometry_display_pixel_mm=pixel,
                    geometry_scope="Pixel-centre evaluation of actual frozen CSG at the stated off-axis x; no projection or CAD qualification",
                    field_scope="Native fixed-axis potential_vc/field_vc probes; not particle forces",
                    transform="Forward distance_mm = relocated_exit_z_mm - native_probe_z_mm",
                    clipping="Common local PA box for all panels; IP conductors outside it are excluded; negative-x half represented by symmetry",
                    filtering="No axis samples removed; no smoothing, interpolation or extrapolation",
                    geometry_gap_mm=[c["prepared"]["gap_mm"] for c in cases],
                    source_feedback_validated=False, full_analyzer_flight_executed=False, gui_executed=False,
                    dpi=200, geometry_size_inches=[16,5*((len(cases)+1)//2)], field_size_inches=[12,10])
    if lens_sections:
        metadata.update(lens_sections=lens_sections, lens_size_inches=[15, 5],
                        lens_scope="All four canonical rods; XY center plus XZ/YZ center sections. Requested and nearest actual planes retained; crop is rod bounds plus one PA cell, clipped to the field domain. CSG node membership is not native collision validation.")
    metadata_path = output/"figure_metadata.json"
    metadata_path.write_text(json.dumps(metadata, indent=2, allow_nan=False)+"\n", encoding="utf-8")
    return dict(status="success", output_directory=str(output), metadata=file_record(metadata_path), figures=assets)
