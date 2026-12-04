"""Plot recorded dual-cone SIMION trajectories without modifying source evidence."""
from __future__ import annotations
import argparse
import json
import os
from contextlib import ExitStack
from importlib.resources import files
from pathlib import Path
from msplatform.adapters.simion.dual_cone_trajectory import trajectory_tracks, read_terminal_rows
from msplatform.analysis.dual_cone_trajectory import axial_reach_profile, classify_terminal_rows
from msplatform.io.file_identity import guarded_file_identity
from msplatform.io.manifest_records import file_record, verify_record


def add_projection_arguments(parser: argparse.ArgumentParser) -> None:
    parser.add_argument("--trajectory", required=True, type=Path)
    parser.add_argument("--final-state", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    scope = parser.add_mutually_exclusive_group(required=True)
    scope.add_argument("--placement", type=Path, help="Frozen device-to-workbench rigid-transform JSON")
    scope.add_argument("--historical-translation-only", action="store_true",
                       help="Explicitly read historical offset-only workbench data")
    parser.add_argument("--geometry", type=Path)
    parser.add_argument("--numerics", type=Path)


def run_projection(args: argparse.Namespace) -> int:
    package = "msplatform.components.dual_cone_tandem_quadrupole"
    if args.geometry is None:
        args.geometry = Path(str(files(package).joinpath("config", "resolved_geometry.json")))
    if args.numerics is None:
        args.numerics = Path(str(files(package).joinpath("config", "simion_solver_numerics.json")))

    output = args.output.resolve()
    sources = [source for source in (args.trajectory, args.final_state, args.placement, args.geometry, args.numerics)
               if source is not None]
    for source in sources:
        if output == source.resolve() or (
                (output.exists() and source.exists() and output.samefile(source))):
            raise ValueError("projection output must not overwrite an input")
    if os.name != 'nt':
        records = [file_record(source.resolve(strict=True)) for source in sources]
        return _render_projection(args, source_records=records)
    with ExitStack() as held:
        seen = set()
        for source in sources:
            path = source.resolve(strict=True)
            if path not in seen:
                record = file_record(path)
                held.enter_context(guarded_file_identity(path, expected_bytes=record['bytes'],
                                                         expected_sha256=record['sha256']))
                seen.add(path)
        return _render_projection(args)


def _render_projection(args: argparse.Namespace, *, source_records=()) -> int:
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    from matplotlib.ticker import MaxNLocator

    resolved = json.loads(args.geometry.read_text(encoding="utf-8"))
    numerics = json.loads(args.numerics.read_text(encoding="utf-8"))
    from msplatform.adapters.simion.dual_cone_geometry import device_placement
    placement = device_placement(resolved, numerics,
        None if args.placement is None else json.loads(args.placement.read_text(encoding="utf-8-sig")))
    geometry = resolved["geometry_mm"]
    stage_2_end = float(geometry["stage_2_round_quadrupole"]["downstream_flat_end_z_mm"])
    plate = geometry["downstream_aperture_plate"]
    plate_up = float(plate["upstream_face_z_mm"])
    plate_down = float(plate["downstream_face_z_mm"])
    endpoint = float(plate["downstream_observation_end_z_mm"])

    tracks = trajectory_tracks(args.trajectory, placement)
    groups, unsampled_terminal_count = classify_terminal_rows(read_terminal_rows(args.final_state), set(tracks))

    full_limits = (-2.0, endpoint)
    figure, axes = plt.subplots(3, 1, figsize=(11, 9.5), constrained_layout=True)
    for axis, limits in zip(axes[:2], [full_limits, (100.0, endpoint)]):
        for name, label, color, style in (
            ("arrived", "terminal plane", "#0072B2", "solid"),
            ("unknown", "unknown or missing final state", "#777777", "dotted"),
            ("timeout", "time limit", "#E69F00", "dashed"),
            ("coverage_loss", "gas-support loss", "#D55E00", "dashdot"),
        ):
            segments = [list(zip(*tracks[ion])) for ion in sorted(groups[name])]
            axis.add_collection(LineCollection(segments, colors=color, linestyles=style,
                alpha=0.32, linewidths=0.65, label=label))
        axis.axvline(stage_2_end, color="#555555", linestyle="--", linewidth=1.0)
        axis.axvspan(plate_up, plate_down, color="#756bb1", alpha=0.25)
        axis.axhline(float(plate["aperture_radius_mm"]), color="#756bb1",
                     linestyle=":", linewidth=1.0)
        axis.set_xlim(*limits)
        axis.set_ylim(bottom=0)
        axis.grid(alpha=0.2)
        axis.set_ylabel("radial distance r (mm)")
    axes[0].set_title(
        f"SIMION N2/SDS sampled trajectories (N={len(tracks)}; "
        f"terminal rows without tracks={unsampled_terminal_count}); "
        "physical wall loss is not separately identified"
    )
    axes[0].legend()
    axes[1].set_title("Downstream detail: rod end 108 mm, aperture plate 110.22–110.72 mm")
    reach_edges, reach_counts = axial_reach_profile(tracks, *full_limits)
    axes[2].stairs(reach_counts, reach_edges, color="#0072B2", linewidth=1.5)
    axes[2].axvline(stage_2_end, color="#555555", linestyle="--", linewidth=1.0)
    axes[2].axvspan(plate_up, plate_down, color="#756bb1", alpha=0.25)
    axes[2].set_xlim(*full_limits)
    axes[2].set_ylim(0, max(1, max(reach_counts, default=0)) * 1.05)
    axes[2].yaxis.set_major_locator(MaxNLocator(integer=True))
    axes[2].grid(alpha=0.2)
    axes[2].set_ylabel("ions reaching z, N")
    axes[2].set_title("Axial reach: unique ions with maximum sampled z at or beyond position")
    axes[2].set_xlabel("device z (mm)")
    try:
        for record in source_records:
            verify_record('projection input after reading', record)
        args.output.parent.mkdir(parents=True, exist_ok=True)
        figure.savefig(args.output, dpi=180)
    finally:
        plt.close(figure)
    print(f"SIMION_TRAJECTORY_PROJECTION=PASS PATH={args.output.resolve()}")
    return 0
