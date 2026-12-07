"""Publish the canonical three-table lifecycle/zoom product in its owning analysis run."""
from __future__ import annotations

from pathlib import Path
from matplotlib import pyplot as plt

from msplatform.analysis import ip_prism_transport_snapshots as science
from msplatform.analysis import ip_prism_transport_figures as figures
from msplatform.results import ip_prism_records as records
from msplatform.io.figure_export import export_figures
from msplatform.io.manifest_records import file_record


def export_transport_snapshots(output: Path, cases: list[dict], epoch_us: float) -> dict:
    """Keep every mother/status and write one typed payload per real table."""
    output = Path(output)
    prepared = science.prepare_transport_snapshots(cases)
    tables = {
        "transport_time_census": records.write_transport_snapshot_table(
            output/"transport_time_census.parquet", "transport_time_census", prepared["rows"]),
        "transport_time_counts": records.write_transport_snapshot_table(
            output/"transport_time_counts.parquet", "transport_time_counts", prepared["counts"]),
    }
    names = []
    for name, axis in (("transport_packet_spatial_evolution_xz", "x"),
                       ("transport_packet_spatial_evolution_yz", "y"),
                       ("transport_lifecycle_status", None)):
        figure = (figures.build_transport_status_figure(prepared, cases, epoch_us) if axis is None else
                  figures.build_transport_positions_figure(prepared, cases, epoch_us, axis))
        try:
            export_figures({output/name: figure}, formats=("png", "svg"), dpi=200, facecolor="white")
        finally:
            plt.close(figure)
        names.append(name)
    centers = science.prepare_display_zoom_centers(prepared)
    tables["display_zoom_centers"] = records.write_transport_snapshot_table(
        output/"display_zoom_centers.parquet", "display_zoom_centers", centers)
    for axis in ("x", "y"):
        name = f"transport_packet_zoom_{axis}z"
        figure = figures.build_transport_positions_figure(prepared, cases, epoch_us, axis, centers)
        try:
            export_figures({output/name: figure}, formats=("png", "svg"), dpi=200, facecolor="white")
        finally:
            plt.close(figure)
        names.append(name)
    return dict(schema_version=2, role="ip_prism_transport_snapshots", format=records.TRANSPORT_SNAPSHOT_FORMAT,
                tables={name: dict(record, path=name+".parquet") for name, record in tables.items()},
                source_code=[file_record(Path(module.__file__)) for module in (science, figures, records)]
                + [file_record(Path(__file__))], figure_names=names, times_us=prepared["times_us"],
                exit_anchor_times_us=prepared["exit_anchor_times_us"], status_definitions=prepared["status_definitions"],
                display_zoom_centers_table="display_zoom_centers.parquet",
                display_zoom="Identical supported active IDs; per-panel mean xyz subtracted solely for display. Absolute positions/times unchanged in transport_time_census.parquet. Active membership changes must not imply focusing or cooling; empty groups have no mean.",
                interpolation="Exact saved state, otherwise adjacent canonical bracket <= sample_interval_us + maximum_step_us + serialization; no post-terminal halo or extrapolation",
                policy="Five shared first-birth to last-terminal times plus earliest and median actual exit, exact automatic deduplication; active lifetime [birth,terminal); all mother IDs retained")
