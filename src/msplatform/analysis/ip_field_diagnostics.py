"""Analyze read-only native PA samples; fits diagnose fields and never replace them."""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any

import numpy as np

from msplatform.io.file_identity import file_sha256
from msplatform.components.ion_processor.coordinates import (
    to_project_position, to_project_vector, transform_from_config,
)


NUMERIC_COLUMNS = ("t_us", "x_mm", "y_mm", "z_mm", "potential_v", "ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm")
PRODUCER_SOURCE_PATH = Path(__file__).resolve()
# Capture at module import: a later worktree edit must not relabel the source
# that this process actually loaded as though it were the newly edited file.
PRODUCER_SOURCE_SHA256 = file_sha256(PRODUCER_SOURCE_PATH)


def field_gu_to_v_per_mm(field_v_per_gu: np.ndarray, grid_mm: float) -> np.ndarray:
    """Convert official negative-gradient field components once, preserving sign."""
    if not math.isfinite(grid_mm) or grid_mm <= 0:
        raise ValueError("grid_mm must be positive and finite")
    field = np.asarray(field_v_per_gu, dtype=float)
    if not np.isfinite(field).all():
        raise ValueError("nonfinite native electric field")
    return field / grid_mm


def fit_transverse_quadratic(rows: list[dict], radius_mm: float) -> dict[str, Any]:
    """Fit phi=a0+ay*y+az*z+ayy*y²+ayz*y*z+azz*z² inside a circle.

    Input potentials are native PA samples [V], positions [mm]. Electrode nodes
    remain recorded but are excluded from this diagnostic least-squares fit.
    No threshold or convergence classification is attached to the residual.
    """
    selected = [r for r in rows if not r["electrode"] and math.hypot(r["y_mm"], r["z_mm"]) <= radius_mm + 1e-12]
    if len(selected) < 6:
        raise ValueError("quadratic fit needs at least six vacuum samples")
    y = np.array([r["y_mm"] for r in selected]); z = np.array([r["z_mm"] for r in selected])
    potential = np.array([r["potential_v"] for r in selected])
    matrix = np.column_stack((np.ones_like(y), y, z, y*y, y*z, z*z))
    if not np.isfinite(matrix).all() or not np.isfinite(potential).all():
        raise ValueError("nonfinite quadratic fit input")
    coefficients, _, rank, _ = np.linalg.lstsq(matrix, potential, rcond=None)
    if rank != 6:
        raise ValueError("quadratic fit sample geometry is rank deficient")
    residual = potential - matrix @ coefficients
    return {"sample_count": len(selected), "radius_mm": radius_mm,
            "phi0_v": float(coefficients[0]), "linear_y_v_per_mm": float(coefficients[1]),
            "linear_z_v_per_mm": float(coefficients[2]),
            "curvature_yy_v_per_mm2": float(2*coefficients[3]),
            "mixed_yz_v_per_mm2": float(coefficients[4]),
            "curvature_zz_v_per_mm2": float(2*coefficients[5]),
            "residual_rms_v": float(np.sqrt(np.mean(residual**2))), "qualification": "diagnostic_only_no_pass_threshold"}


def parse_field_samples(raw: list[dict], config: dict) -> list[dict]:
    """Validate explicit native-field observations without resolving any files."""
    if not raw or len(raw) > config["maximum_samples"]:
        raise ValueError("empty or over-budget native field samples")
    stages = {r["stage_id"] for r in config["stages"]}
    sections = {r["section_id"] for r in config["sections"]}
    rows, seen = [], set()
    for row in raw:
        if row["stage_id"] not in stages or row["sample_kind"] not in {"axial", "orthogonal", "cross_section"}:
            raise ValueError("unknown native field stage/sample kind")
        if row["section_id"] not in sections | {"axis", "lp_exit"}:
            raise ValueError("unknown native field section")
        parsed = {**row, **{key: float(row[key]) for key in NUMERIC_COLUMNS}}
        if not all(math.isfinite(parsed[key]) for key in NUMERIC_COLUMNS) or row["electrode"] not in {"0", "1"}:
            raise ValueError("nonfinite field sample or invalid electrode mask")
        parsed["electrode"] = int(row["electrode"])
        identity = tuple(parsed[key] for key in ("stage_id", "section_id", "sample_kind", "x_mm", "y_mm", "z_mm"))
        if identity in seen:
            raise ValueError("duplicate native field sample")
        seen.add(identity); rows.append(parsed)
    return rows


def project_field_rows(rows: list[dict], config: dict) -> list[dict]:
    """Rotate native sample positions and E vectors; potential/time/mask are scalars."""
    transformed = []
    for row in rows:
        xyz = to_project_position(config, [row[key] for key in ("x_mm", "y_mm", "z_mm")])
        field = to_project_vector(config, [row[key] for key in ("ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm")])
        transformed.append({**row, **dict(zip(("x_mm", "y_mm", "z_mm"), xyz)),
                            **dict(zip(("ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm"), field))})
    return transformed


def build_line_figure(rows: list[dict], config: dict, kind: str) -> tuple[Any, Any]:
    """Plot actual PA potential and field samples; metal nodes are visible gaps."""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    figure = Figure(figsize=(config["figure_width_mm"]/25.4, config["figure_height_mm"]/25.4), layout="constrained")
    FigureCanvasAgg(figure)
    axes = figure.subplots(2, 1, sharex=True)
    project = config.get("_project_coordinates", False)
    if project:
        coordinate, component = ("y_mm", "ey_v_per_mm") if kind == "axial" else ("z_mm", "ez_v_per_mm")
    else:
        coordinate, component = ("x_mm", "ex_v_per_mm") if kind == "axial" else ("y_mm", "ey_v_per_mm")
    styles = ("-", "--", "-.", ":")
    colors = ("#0072B2", "#E69F00", "#009E73", "#D55E00", "#56B4E9", "#CC79A7", "#000000")
    for index, stage in enumerate(config["stages"]):
        group = sorted([r for r in rows if r["stage_id"] == stage["stage_id"] and r["sample_kind"] == kind], key=lambda r: r[coordinate])
        if not group:
            raise ValueError(f"missing native line samples: {stage['stage_id']} {kind}")
        x = [r[coordinate] for r in group]
        for ax, key in zip(axes, ("potential_v", component)):
            values = [np.nan if r["electrode"] else r[key] for r in group]
            ax.plot(x, values, label=stage["stage_id"], color=colors[index % len(colors)], linestyle=styles[index % len(styles)], linewidth=1)
    axes[0].set_ylabel("Potential (V)"); axes[1].set_ylabel(f"E_{coordinate[0]} (V/mm)")
    axes[1].set_xlabel(f"{coordinate[0]} (mm)")
    axes[0].legend(fontsize=7, ncol=2, loc="best")
    axes[0].set_title(f"Native electrode field: {kind} cut", fontsize=10)
    return figure, axes


def build_transfer_line_figure(rows: list[dict], config: dict, baseline: dict) -> tuple[Any, Any]:
    """Show capture/transfer DC on the HP and first 15 mm of LP, without rebasing.

    The 15 mm extension is the requested diagnostic display window only; it
    changes no scientific input, sampled potential, field, or fit definition.
    """
    lower = baseline["geometry"]["guide_length_mm"]
    upper = lower + baseline["geometry"]["hp_length_mm"] + 15
    subset_config = {**config, "stages": [stage for stage in config["stages"]
                                         if stage["stage_id"] in {"capture_dc", "transfer_dc"}]}
    if len(subset_config["stages"]) != 2:
        raise ValueError("transfer detail requires capture_dc and transfer_dc stages")
    coordinate = "y_mm" if config.get("_project_coordinates") else "x_mm"
    component = "ey_v_per_mm" if config.get("_project_coordinates") else "ex_v_per_mm"
    subset = [row for row in rows if row["sample_kind"] == "axial" and lower <= row[coordinate] <= upper]
    figure, axes = build_line_figure(subset, subset_config, "axial")
    selected_ids = {stage["stage_id"] for stage in subset_config["stages"]}
    visible = [row for row in subset if row["stage_id"] in selected_ids and not row["electrode"]]
    for ax, key in zip(axes, ("potential_v", component)):
        values = [row[key] for row in visible]
        if not values:
            raise ValueError("transfer detail has no vacuum samples inside its viewport")
        minimum, maximum = min(values), max(values)
        margin = .05*(maximum-minimum) if maximum > minimum else .05*max(abs(maximum),1)
        ax.set_ylim(minimum-margin,maximum+margin)
        ax.set_xlim(lower,upper)
    axes[0].set_title(f"Capture/transfer DC; {coordinate[0]}={lower:g} to {upper:g} mm (cropped)", fontsize=10)
    return figure, axes


def section_metal_rectangles(electrode: dict, x_mm: float) -> list[tuple[float, float, float, float]]:
    """Retain the legacy rectangle-only view of exact shared CSG sections."""
    return sorted(set(p for kind,p in section_metal_parts(electrode,x_mm) if kind == "rect"))


def section_metal_parts(electrode: dict, x_mm: float) -> list[tuple[str, tuple]]:
    """Return shared CSG sections in local (y,z), preserving actual polygons."""
    from msplatform.components.ion_processor.section_geometry import parts
    result = []
    for kind,p in parts(electrode,"cross",x_mm,0):
        if kind == "rect":
            result.append((kind,(-p[3],-p[2],-p[1],-p[0])))
        elif kind == "circle":
            result.append((kind,(-p[1],-p[0],p[2])))
        else:
            result.append((kind,tuple((-v,-h) for h,v in p)))
    return result


def add_electrode_outlines(ax: Any, projection: dict, x_mm: float, transform_config: dict | None = None) -> None:
    """Overlay actual CSG section outlines and electrode ID labels."""
    from matplotlib.patches import Rectangle, Polygon, Circle
    from msplatform.components.ion_processor.section_geometry import section_centroid
    for electrode in projection["electrodes"]:
        for kind,p in section_metal_parts(electrode,x_mm):
            style = dict(fill=False,edgecolor="black",linewidth=.7)
            if kind == "rect":
                y0,z0,y1,z1 = p
                if transform_config is not None:
                    corners = [to_project_position(transform_config,(x_mm,y,z)) for y,z in ((y0,z0),(y1,z1))]
                    y0,y1 = sorted(point[2] for point in corners)
                    z0,z1 = sorted(point[0] for point in corners)
                ax.add_patch(Rectangle((y0,z0),y1-y0,z1-z0,**style))
                center = ((y0+y1)/2,(z0+z1)/2)
            elif kind == "circle":
                center = p[:2]
                if transform_config is not None:
                    position = to_project_position(transform_config,(x_mm,*center))
                    center = (position[2],position[0])
                ax.add_patch(Circle(center,p[2],**style))
            else:
                vertices = p
                if transform_config is not None:
                    vertices = [to_project_position(transform_config,(x_mm,y,z)) for y,z in vertices]
                    vertices = [(p[2],p[0]) for p in vertices]
                ax.add_patch(Polygon(vertices,closed=True,**style))
                center = section_centroid("polygon",vertices)
            ax.text(*center,str(electrode["electrode_id"]),fontsize=7,ha="center",va="center",clip_on=True)


def build_section_figure(rows: list[dict], config: dict, projection: dict, stage_id: str,
                         limit_v: float, quiver_scale_v_per_mm: float | None = None) -> tuple[Any, Any]:
    """Render equal-aspect cross sections with one shared symmetric color scale."""
    from matplotlib.figure import Figure
    from matplotlib.backends.backend_agg import FigureCanvasAgg
    from matplotlib.colors import Normalize
    figure = Figure(figsize=(config["figure_width_mm"]/25.4, config["figure_height_mm"]/25.4), layout="constrained")
    FigureCanvasAgg(figure)
    axes = np.atleast_1d(figure.subplots(1, len(config["sections"]), sharex=True, sharey=True))
    project = config.get("_project_coordinates", False)
    horizontal, vertical = ("z_mm", "x_mm") if project else ("y_mm", "z_mm")
    horizontal_field, vertical_field = ("ez_v_per_mm", "ex_v_per_mm") if project else ("ey_v_per_mm", "ez_v_per_mm")
    norm = Normalize(vmin=-limit_v, vmax=limit_v)
    arrow_scale = limit_v if quiver_scale_v_per_mm is None else quiver_scale_v_per_mm
    for ax, section in zip(axes, config["sections"]):
        group = [r for r in rows if r["stage_id"] == stage_id and r["sample_kind"] == "cross_section" and r["section_id"] == section["section_id"]]
        if not group:
            raise ValueError("missing native cross section")
        ys, zs = sorted({r[horizontal] for r in group}), sorted({r[vertical] for r in group})
        if len(group) != len(ys)*len(zs):
            raise ValueError("native cross section is not a complete rectangular sample grid")
        lookup = {(r[horizontal], r[vertical]): r for r in group}
        arrays = {key: np.array([[np.nan if lookup[y,z]["electrode"] else lookup[y,z][key] for y in ys] for z in zs])
                  for key in ("potential_v", horizontal_field, vertical_field)}
        image = ax.pcolormesh(ys, zs, arrays["potential_v"], shading="nearest", cmap="RdBu_r", norm=norm)
        stride = config["quiver_stride"]
        yy, zz = np.meshgrid(ys, zs)
        ax.quiver(yy[::stride,::stride], zz[::stride,::stride], arrays[horizontal_field][::stride,::stride], arrays[vertical_field][::stride,::stride],
                  angles="xy", scale_units="xy", scale=arrow_scale, width=.005, color="black")
        ax.quiverkey(ax.collections[-1], .5, -.35, arrow_scale/2, f"{arrow_scale/2:.2g} V/mm", coordinates="axes", fontproperties={"size":7})
        local_x = group[0]["y_mm"] if project else group[0]["x_mm"]
        add_electrode_outlines(ax, projection, local_x, config.get("_transform_config"))
        ax.set_xlim(ys[0], ys[-1]); ax.set_ylim(zs[0], zs[-1]); ax.set_aspect("equal")
        ax.set_xlabel(f"{horizontal[0]} (mm)")
        section_axis = "y" if project else "x"
        ax.set_title(f"{section['section_id']}\n{section_axis}={local_x:g} mm", fontsize=8)
    axes[0].set_ylabel(f"{vertical[0]} (mm)")
    figure.colorbar(image, ax=list(axes), label="Native potential (V)", shrink=.7)
    figure.suptitle(stage_id, fontsize=10)
    return figure, axes
