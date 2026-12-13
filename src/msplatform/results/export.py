"""Decode selected scientific tables and stream rows to an owned CSV path."""
from __future__ import annotations

from contextlib import contextmanager
import csv
import math
import os
from pathlib import Path

CSV_KINDS = (
    "oa-truncation", "oa-two-zone-particles", "oa-radial-particles", "ip-prism-field-theory", "ip-prism-transport-snapshots", "ip-prism-focus", "ip-prism-aperture",
    "ip-prism-distance-observations",
    "oa-source-bins", "oa-grid-phase-cases", "oa-transverse-field-curve", "rf-mass-response", "rf-event-census",
    "rf-handoff-census", "rf-analytic-events", "rf-stationary-samples", "oa-axis-field", "oa-trajectory-samples", "oa-peak-comparison",
    "oa-saved-axis-field", "reflectron-axis-samples",
    "ip-geometry-comparison", "ip-extraction-response", "ip-diagnostics", "ip-post-extraction",
    "mr-detector-peak", "oa-ideal-acceptance", "oa-ideal-case-particles", "oa-field-diagnostic", "ip-field-samples", "ip-force-budget", "paired-pulse-differences",
    "paired-pulse-observations", "mr-recorded-joint-diagnostics", "rf-round-rod-field-samples",
)
_NAMED_TABLES = frozenset({
    "ip-prism-field-theory", "ip-prism-transport-snapshots", "ip-prism-focus", "ip-prism-aperture", "oa-peak-comparison", "ip-geometry-comparison",
    "ip-extraction-response", "ip-prism-distance-observations",
    "ip-diagnostics", "ip-post-extraction", "mr-detector-peak", "oa-ideal-acceptance", "oa-field-diagnostic", "ip-force-budget",
    "mr-recorded-joint-diagnostics",
})
_BATCH_SIZE = 4096


def _read_export_table(kind: str, record: dict, table_name: str | None, publication: Path):
    reference = Path(record["path"])
    if kind == "oa-saved-axis-field":
        from msplatform.results.oa_saved_axis_field import read_saved_axis_field

        return read_saved_axis_field({'manifest': record, 'product_id': 'axis_field'})
    if kind == "ip-prism-transport-snapshots":
        from msplatform.results.ip_prism_records import read_transport_snapshot_table

        return read_transport_snapshot_table(record, table_name)
    if kind == "oa-source-bins":
        from msplatform.results.peak_spectrum import read_report_source_mapping_bins

        return read_report_source_mapping_bins(reference)
    if kind == "oa-grid-phase-cases":
        from msplatform.results.oa_grid_phase import read_report_grid_phase_cases

        return read_report_grid_phase_cases(reference)
    if kind == "oa-transverse-field-curve":
        from msplatform.results.oa_transverse_field import read_report_transverse_curve

        return read_report_transverse_curve(reference)
    if kind == "rf-mass-response":
        from msplatform.results.rf_response_comparison import read_report_response_samples

        return read_report_response_samples(reference)
    if kind == "rf-event-census":
        from msplatform.results.rf_particle_event_census import read_report_event_census

        return read_report_event_census(reference, publication / "results")
    if kind == "rf-handoff-census":
        from msplatform.results.rf_cross_solver_census import read_report_handoff_census

        return read_report_handoff_census(reference, publication / "results")

    from msplatform.results.rf_analytic_transport import read_report_analytic_events

    return read_report_analytic_events(reference, publication / "results")


@contextmanager
def _open_export_batches(kind: str, record: dict, table_name: str | None, publication: Path,
                         *, store_run_id: str | None = None):
    if kind == "oa-truncation":
        from msplatform.results.oa_truncation import open_truncation_metrics

        with open_truncation_metrics(record, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "paired-pulse-differences":
        from msplatform.results.paired_pulse_differences import open_paired_pulse_differences

        with open_paired_pulse_differences(record, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "paired-pulse-observations":
        from msplatform.results.paired_pulse_observations import open_observation_report_batches

        with open_observation_report_batches(record, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "oa-radial-particles":
        from msplatform.results.oa_radial_particles import open_particles

        with open_particles(record, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == 'oa-two-zone-particles':
        from msplatform.results.oa_two_zone_products import open_transport_particles

        with open_transport_particles(record, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "ip-prism-field-theory":
        from msplatform.results.ip_prism_records import open_field_theory_table

        with open_field_theory_table(record, table_name, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == 'ip-prism-focus':
        from msplatform.results.ip_prism_recorded_focus import open_focus_table

        with open_focus_table(record, table_name, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == 'ip-prism-aperture':
        from msplatform.results.ip_prism_recorded_aperture import open_aperture_table

        with open_aperture_table(record, table_name, batch_size=_BATCH_SIZE, store_run_id=store_run_id) as source:
            yield source
    elif kind == 'ip-prism-distance-observations':
        from msplatform.results.ip_prism_distance_observations import open_distance_table

        with open_distance_table(record, table_name, batch_size=_BATCH_SIZE, store_run_id=store_run_id) as source:
            yield source
    elif kind in {"oa-axis-field", "oa-trajectory-samples"}:
        from msplatform.results.oa_export_comparison import open_report_comparison_batches

        product = "oa_axis_field_comparison" if kind == "oa-axis-field" else "oa_trajectory_comparison_samples"
        with open_report_comparison_batches(Path(record['path']), expected_kind=product) as source:
            yield source
    elif kind == "reflectron-axis-samples":
        from msplatform.results.axis_response_samples import open_axis_response_batches

        with open_axis_response_batches(record, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "rf-stationary-samples":
        from msplatform.results.rf_stationary_samples import open_stationary_batches

        with open_stationary_batches(record, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "oa-peak-comparison":
        from msplatform.results.oa_peak_comparison_tables import open_report_comparison_table

        with open_report_comparison_table(Path(record['path']), product=table_name, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "ip-geometry-comparison":
        from msplatform.results.ip_geometry_comparison import open_geometry_comparison_table

        with open_geometry_comparison_table(record, table_name, batch_size=_BATCH_SIZE,
                                            store_run_id=store_run_id) as source:
            yield source
    elif kind == "ip-extraction-response":
        from msplatform.results.ip_extraction_response import open_extraction_response_table

        with open_extraction_response_table(record, table_name, batch_size=_BATCH_SIZE,
                                            store_run_id=store_run_id) as source:
            yield source
    elif kind == "ip-diagnostics":
        from msplatform.results.ip_diagnostics import open_ip_diagnostic_table

        with open_ip_diagnostic_table(record, table_name, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "ip-post-extraction":
        from msplatform.results.ip_post_extraction import open_ip_post_extraction_table

        with open_ip_post_extraction_table(record, table_name, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "mr-recorded-joint-diagnostics":
        from msplatform.results.mr_joint_output import open_joint_diagnostic_table

        with open_joint_diagnostic_table(record, table_name, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "mr-detector-peak":
        from msplatform.results.mr_peak_output import open_detector_peak_table

        with open_detector_peak_table(record, table_name, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "oa-ideal-acceptance":
        from msplatform.results.oa_ideal_source import open_ideal_table

        with open_ideal_table(record, table_name, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "oa-ideal-case-particles":
        from msplatform.results.oa_ideal_source import open_ideal_case_table

        with open_ideal_case_table(record, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "oa-field-diagnostic":
        from msplatform.results.oa_field_diagnostic_tables import open_report_table

        with open_report_table(record, table_name, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "ip-field-samples":
        from msplatform.results.ip_field_diagnostics import open_project_field_samples

        with open_project_field_samples(record, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "rf-round-rod-field-samples":
        from msplatform.results.rf_round_rod_screen import open_round_rod_field_samples

        with open_round_rod_field_samples(record, batch_size=_BATCH_SIZE) as source:
            yield source
    elif kind == "ip-force-budget":
        from msplatform.results.ip_force_budget import open_force_budget_table

        with open_force_budget_table(record, table_name, batch_size=_BATCH_SIZE) as source:
            yield source
    else:
        table = _read_export_table(kind, record, table_name, publication)
        yield table.schema, table.to_batches(max_chunksize=_BATCH_SIZE)


def _csv_value(value):
    if isinstance(value, float) and math.isnan(value):
        return None
    return value


def _write_csv(path: Path, schema, batches) -> None:
    with path.open("x", encoding="utf-8", newline="") as stream:
        writer = csv.writer(stream, lineterminator="\r\n")
        writer.writerow(schema.names)
        for batch in batches:
            # Dicts are limited to one validated Arrow batch; Arrow null is written as an empty cell.
            writer.writerows([_csv_value(row[name]) for name in schema.names] for row in batch.to_pylist())
        stream.flush()
        os.fsync(stream.fileno())
