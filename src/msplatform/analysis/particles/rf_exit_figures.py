"""Select shared RF exit-state scales and render diagnostic comparisons."""

from __future__ import annotations

from typing import Iterable, Sequence

import matplotlib

matplotlib.use("Agg")
from matplotlib import pyplot as plt  # noqa: E402
import numpy as np  # noqa: E402

from msplatform.analysis import particle_styles  # noqa: E402
from msplatform.analysis.particles.rf_exit_state import ExitState  # noqa: E402


HISTOGRAMS = (
    ("radial_position_mm", "Radial position (mm)"),
    ("divergence_angle_deg", "Divergence angle (deg)"),
    ("kinetic_energy_eV", "Kinetic energy (eV)"),
    ("elapsed_time_us", "Elapsed time (us)"),
)


def _expanded_range(
    values: Iterable[np.ndarray], *, symmetric: bool = False, nonnegative: bool = False
) -> tuple[float, float]:
    pooled = np.concatenate(tuple(values))
    low, high = float(np.min(pooled)), float(np.max(pooled))
    if nonnegative:
        if low < 0:
            raise ValueError("Nonnegative exit-state quantity contains a negative value.")
        return (0.0, 1.05 * high if high > 0 else 1.0)
    if symmetric:
        bound = max(abs(low), abs(high))
        bound = bound if bound > 0 else 1.0
        return (-1.05 * bound, 1.05 * bound)
    width = high - low
    padding = 0.05 * width if width > 0 else max(abs(low) * 0.05, 0.5)
    return (low - padding, high + padding)


def prepare_scales(states: Sequence[ExitState], bin_count: int = 24) -> dict:
    if not states:
        raise ValueError("At least one exit-state series is required.")
    if bin_count < 2:
        raise ValueError("bin_count must be at least 2.")
    transverse = _expanded_range(
        [
            state.values[column]
            for state in states
            for column in ("transverse_x_mm", "transverse_y_mm")
        ],
        symmetric=True,
    )
    histograms = {}
    for column, _ in HISTOGRAMS:
        low, high = _expanded_range(
            [state.values[column] for state in states],
            nonnegative=column in {"radial_position_mm", "divergence_angle_deg"},
        )
        histograms[column] = np.linspace(low, high, bin_count + 1)
    return {
        "transverse_mm": transverse,
        "histogram_edges": histograms,
        "radial_vs_divergence": {
            "x": _expanded_range([s.values["radial_position_mm"] for s in states], nonnegative=True),
            "y": _expanded_range([s.values["divergence_angle_deg"] for s in states], nonnegative=True),
        },
    }


def validate_comparison_states(
    states: Sequence[ExitState], *, require_paired_ids: bool = False
) -> dict:
    if not states:
        raise ValueError("At least one exit-state series is required.")
    labels = [state.label for state in states]
    if any(not label for label in labels) or len(set(labels)) != len(labels):
        raise ValueError("Comparison series labels must be non-empty and unique.")
    reference = states[0]
    planes = []
    for state in states:
        unique_planes = np.unique(state.values["axial_z_mm"])
        if len(unique_planes) != 1:
            raise ValueError(f"Comparison series {state.label} spans multiple axial planes.")
        planes.append(float(unique_planes[0]))
    if any(plane != planes[0] for plane in planes[1:]):
        raise ValueError("Comparison series select different axial planes.")
    requirements = (
        ("event", "events"),
        ("statuses", "statuses"),
        ("source_particle_ids", "source particle-ID cohorts"),
    )
    for state in states[1:]:
        for attribute, label in requirements:
            if getattr(state, attribute) != getattr(reference, attribute):
                raise ValueError(f"Comparison series use different {label}.")
        if require_paired_ids and state.selected_particle_ids != reference.selected_particle_ids:
            raise ValueError("Paired comparison series use different selected particle IDs.")
    return {
        "event": reference.event,
        "statuses": list(reference.statuses),
        "source_particle_ids": list(reference.source_particle_ids),
        "selected_axial_z_mm": planes[0],
        "paired_particle_ids_required": require_paired_ids,
        "selected_particle_ids": list(reference.selected_particle_ids) if require_paired_ids else None,
    }



def prepare_shared_scale_contract(
    states: Sequence[ExitState],
    *,
    bin_count: int = 24,
    require_paired_ids: bool = False,
) -> dict:
    labels = sorted(state.label for state in states)
    styles = particle_styles.prepare_visual_style_map(labels)
    scales = prepare_scales(states, bin_count=bin_count)
    return {
        "comparison": validate_comparison_states(states, require_paired_ids=require_paired_ids),
        "bin_count": bin_count,
        "shared_scales": {
            "histogram_edges": {
                key: value.tolist() for key, value in scales["histogram_edges"].items()
            }
        },
        "style_map": styles,
    }


def validate_shared_scale_contract(
    contract: dict,
    states: Sequence[ExitState],
) -> None:
    styles = contract.get("style_map")
    bin_count = contract.get("bin_count")
    scales = contract.get("shared_scales")
    edges_by_column = scales.get("histogram_edges") if isinstance(scales, dict) else None
    comparison = contract.get("comparison")
    if (
        not isinstance(styles, dict)
        or not isinstance(bin_count, int)
        or bin_count < 2
        or not isinstance(edges_by_column, dict)
        or not isinstance(comparison, dict)
    ):
        raise ValueError("Shared scale contract is invalid.")
    unknown = sorted({state.label for state in states}.difference(styles))
    if unknown:
        raise ValueError(
            "Comparison series are absent from the shared scale contract: "
            + ", ".join(unknown)
        )
    active_styles = []
    for state in states:
        style = styles[state.label]
        style_keys = set(style) if isinstance(style, dict) else set()
        if (
            not isinstance(style, dict)
            or style_keys
            not in (
                {"color", "linestyle"},
                {"color", "marker", "linestyle"},
            )
            or not matplotlib.colors.is_color_like(style["color"])
            or (
                "marker" in style
                and style["marker"] not in particle_styles.MARKERS
            )
            or style["linestyle"] not in particle_styles.LINESTYLES
        ):
            raise ValueError(f"Shared scale contract style is invalid for {state.label}.")
        active_styles.append(
            (style["color"], style.get("marker"), style["linestyle"])
        )
    if len(set(active_styles)) != len(active_styles):
        raise ValueError("Active comparison series must use unique styles.")
    observed = validate_comparison_states(
        states,
        require_paired_ids=bool(comparison.get("paired_particle_ids_required")),
    )
    for key in (
        "event",
        "statuses",
        "source_particle_ids",
        "selected_axial_z_mm",
        "paired_particle_ids_required",
        "selected_particle_ids",
    ):
        if observed[key] != comparison.get(key):
            raise ValueError(f"Comparison series differ from scale-contract {key}.")
    for column, _ in HISTOGRAMS:
        edges = np.asarray(edges_by_column.get(column, ()), dtype=float)
        nonnegative = column in {"radial_position_mm", "divergence_angle_deg"}
        if (
            len(edges) != bin_count + 1
            or not np.isfinite(edges).all()
            or not np.all(np.diff(edges) > 0)
            or (nonnegative and edges[0] != 0.0)
        ):
            raise ValueError(f"Shared scale contract edges are invalid for {column}.")
        for state in states:
            values = state.values[column]
            if float(np.min(values)) < edges[0] or float(np.max(values)) > edges[-1]:
                raise ValueError(
                    f"Comparison series {state.label} exceeds shared edges for {column}."
                )


def _plot_histograms(
    axes: Iterable[plt.Axes],
    states: Sequence[ExitState],
    edges_by_column: dict,
    styles: dict | None = None,
) -> None:
    for axis, (column, xlabel) in zip(axes, HISTOGRAMS, strict=True):
        edges = np.asarray(edges_by_column[column], dtype=float)
        for index, state in enumerate(states):
            style = styles[state.label] if styles else {
                "color": particle_styles.COLORS[index % len(particle_styles.COLORS)],
                "marker": particle_styles.MARKERS[index % len(particle_styles.MARKERS)],
                "linestyle": "-",
            }
            label = state.label
            if styles:
                label += f" (N={state.selected_count}/{state.source_particle_count})"
            probability, _ = np.histogram(state.values[column], bins=edges)
            probability = probability.astype(float) / state.selected_count
            centers = 0.5 * (edges[:-1] + edges[1:])
            axis.plot(
                centers,
                probability,
                linewidth=1.7,
                markersize=3.5,
                markevery=2,
                label=label,
                **style,
            )
        axis.set(xlabel=xlabel, ylabel="Selected-cohort probability per fixed bin")
        axis.set_xlim(float(edges[0]), float(edges[-1]))


def render_exit_state_figure(
    states: Sequence[ExitState],
    scales: dict,
    title: str,
    *,
    style_map: dict[str, dict[str, str]] | None = None,
) -> tuple[plt.Figure, np.ndarray]:
    styles = style_map or particle_styles.prepare_visual_style_map(
        [state.label for state in states]
    )
    figure, axes = plt.subplots(2, 3, figsize=(14.5, 7.2))
    xy = axes[0, 0]
    for state in states:
        style = styles[state.label]
        xy.scatter(
            state.values["transverse_x_mm"],
            state.values["transverse_y_mm"],
            s=17,
            alpha=0.62,
            color=style["color"],
            marker=style["marker"],
            label=f"{state.label} (N={state.selected_count})",
        )
    xy.set(xlabel="Transverse x (mm)", ylabel="Transverse y (mm)")
    xy.set_xlim(scales["transverse_mm"])
    xy.set_ylim(scales["transverse_mm"])
    xy.set_aspect("equal", adjustable="box")

    _plot_histograms(
        (axes[0, 1], axes[0, 2], axes[1, 0], axes[1, 1]),
        states,
        scales["histogram_edges"],
        styles,
    )

    correlation = axes[1, 2]
    for state in states:
        style = styles[state.label]
        correlation.scatter(
            state.values["radial_position_mm"],
            state.values["divergence_angle_deg"],
            s=17,
            alpha=0.62,
            color=style["color"],
            marker=style["marker"],
            label=state.label,
        )
    correlation.set(xlabel="Radial position (mm)", ylabel="Divergence angle (deg)")
    correlation.set_xlim(scales["radial_vs_divergence"]["x"])
    correlation.set_ylim(scales["radial_vs_divergence"]["y"])
    for axis in axes.flat:
        axis.grid(True, alpha=0.22)
    handles, labels = xy.get_legend_handles_labels()
    figure.legend(
        handles,
        labels,
        loc="center left",
        bbox_to_anchor=(0.80, 0.5),
        fontsize=8,
        frameon=False,
    )
    figure.suptitle(title, y=0.99)
    figure.tight_layout(rect=(0.0, 0.0, 0.79, 0.96))
    return figure, axes


def render_four_domain_comparison(
    states: Sequence[ExitState],
    scale_contract: dict,
    title: str,
) -> tuple[plt.Figure, np.ndarray]:
    validate_shared_scale_contract(scale_contract, states)
    scales = scale_contract["shared_scales"]
    styles = scale_contract["style_map"]
    figure, axes = plt.subplots(2, 2, figsize=(8.0, 6.4))
    _plot_histograms(axes.flat, states, scales["histogram_edges"], styles)
    for axis in axes.flat:
        axis.grid(True, alpha=0.22)
    for axis in axes[:, 1]:
        axis.set_ylabel("")
    figure.tight_layout(rect=(0.0, 0.0, 1.0, 0.86))
    handles, labels = axes[0, 0].get_legend_handles_labels()
    figure.legend(
        handles,
        labels,
        loc="upper center",
        bbox_to_anchor=(0.5, 0.93),
        ncol=min(3, len(labels)),
        fontsize=8,
    )
    figure.suptitle(title, y=0.99)
    return figure, axes


def _jsonable_scales(scales: dict) -> dict:
    return {
        "transverse_mm": list(scales["transverse_mm"]),
        "histogram_edges": {
            key: value.tolist() for key, value in scales["histogram_edges"].items()
        },
        "radial_vs_divergence": {
            key: list(value) for key, value in scales["radial_vs_divergence"].items()
        },
    }
