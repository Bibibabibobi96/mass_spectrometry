"""Render admitted IP field samples and already resolved section outlines."""
from pathlib import Path
from typing import Any
import numpy as np
from msplatform.io.file_identity import file_sha256
PRODUCER_SOURCE_PATH = Path(__file__).resolve()
PRODUCER_SOURCE_SHA256 = file_sha256(PRODUCER_SOURCE_PATH)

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


def build_transfer_line_figure(rows: list[dict], config: dict, viewport_mm: tuple[float, float]) -> tuple[Any, Any]:
    """Show capture/transfer DC on the HP and first 15 mm of LP, without rebasing.

    The 15 mm extension is the requested diagnostic display window only; it
    changes no scientific input, sampled potential, field, or fit definition.
    """
    lower, upper = viewport_mm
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



def add_electrode_outlines(ax: Any, outlines: list[dict]) -> None:
    """Draw exact section facts resolved by the owning application/component."""
    from matplotlib.patches import Rectangle, Polygon, Circle
    for outline in outlines:
        kind,p = outline['kind'],outline['points']
        style = dict(fill=False,edgecolor='black',linewidth=.7)
        if kind == 'rect':
            y0,z0,y1,z1 = p
            ax.add_patch(Rectangle((y0,z0),y1-y0,z1-z0,**style))
        elif kind == 'circle':
            ax.add_patch(Circle(p[:2],p[2],**style))
        elif kind == 'polygon':
            ax.add_patch(Polygon(p,closed=True,**style))
        else:
            raise ValueError('unsupported resolved field section outline')
        ax.text(*outline['center'],str(outline['electrode_id']),fontsize=7,ha='center',va='center',clip_on=True)

def build_section_figure(rows: list[dict], config: dict, section_outlines: dict, stage_id: str,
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
        add_electrode_outlines(ax, section_outlines[section["section_id"]])
        ax.set_xlim(ys[0], ys[-1]); ax.set_ylim(zs[0], zs[-1]); ax.set_aspect("equal")
        ax.set_xlabel(f"{horizontal[0]} (mm)")
        section_axis = "y" if project else "x"
        ax.set_title(f"{section['section_id']}\n{section_axis}={local_x:g} mm", fontsize=8)
    axes[0].set_ylabel(f"{vertical[0]} (mm)")
    figure.colorbar(image, ax=list(axes), label="Native potential (V)", shrink=.7)
    figure.suptitle(stage_id, fontsize=10)
    return figure, axes
