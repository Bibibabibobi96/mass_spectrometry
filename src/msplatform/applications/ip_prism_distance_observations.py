"""Publish immutable recorded local distance observations through the shared Store."""
from __future__ import annotations
from contextlib import ExitStack, contextmanager
import math
from pathlib import Path
from matplotlib import pyplot as plt
from msplatform.analysis.ip_prism_distance_observations import prepare_distance_observations
from msplatform.visualization.ip_prism_distance_observations import build_longitudinal_chirp_figure
from msplatform.visualization.ip_prism_transport import (
    build_exit_phase_space_figure, build_time_energy_figure, build_spatial_snapshots_figure)
from msplatform.applications.ip_prism_distance_field import _write_distance_field_figures
from msplatform.results.ip_prism_recorded_source import read_completed_local_observations
from msplatform.results import ip_prism_distance_observations as records
from msplatform.io.manifest_records import file_record, freeze_file, guarded_input_records, record_path, verify_record
from msplatform.io.file_identity import file_sha256
from msplatform.io.strict_json import load_json_object
from msplatform.io.figure_export import export_figures
from msplatform.execution.owner import publish_guarded_analysis
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.inputs.ip_prism_distance_observations import RecordedPrismDistanceObservationsRequest


def _load_recorded_case(run: Path, case: dict, source_count: int, maximum_step_us: float) -> dict:
    """Admit recorded event identities and native lens-contact evidence."""
    from msplatform.analysis import ip_prism_phase_space as phase_space
    from msplatform.analysis.ip_prism_distance_observations import PLANES
    from msplatform.results.ip_prism_records import read_particle_rows
    from msplatform.results.ip_prism_contacts import _validate_lens_contacts
    directory = run / case['directory']
    events = read_particle_rows(directory / 'events.csv', states=True)
    samples = read_particle_rows(directory / 'samples.csv', states=True)
    births, terminals = phase_space.admit_local_event_cohort(events, source_count, str(directory))
    _validate_lens_contacts(directory, terminals)
    return phase_space.build_local_case_tracks(case, events, samples, births, terminals,
        maximum_step_us, str(directory), plane_names=PLANES)


def _prepare_recorded_distance_observations(run: Path, contract: dict) -> dict:
    """Resolve recorded sources at the application boundary before publication."""
    from msplatform.results.ip_prism_records import read_particle_rows
    maximum_step_us = float(contract['contract']['numerics']['maximum_step_us'])
    if not math.isfinite(maximum_step_us) or maximum_step_us <= 0:
        raise ValueError('maximum_step_us must be finite and positive')
    cases = [_load_recorded_case(run, case, contract['source_count'], maximum_step_us)
             for case in contract['cases']]
    return prepare_distance_observations(contract, cases=cases,
        census_rows=read_particle_rows(run / 'inputs/source_census.csv'),
        source_rows=read_particle_rows(run / 'inputs/component_particle_state.csv'))


def _write_distance_observations(resolved: dict, output: Path, source_binding: dict,
                                 *, prepared: dict) -> dict:
    """Write inside a caller-owned unpublished Store stage; never modify the source."""
    output.mkdir(parents=True, exist_ok=True)
    tables = {}
    for name, rows in prepared["tables"].items():
        record = records.write_distance_table(output / (name + ".parquet"), name, rows)
        tables[name] = dict(record, path=name + ".parquet")
    cases, snapshots = prepared["cases"], prepared["snapshots"]
    mass, epoch = resolved["mass_u"], resolved["source_epoch_us"]
    builders = {
        "exit_phase_space": lambda: build_exit_phase_space_figure(cases, mass),
        "exit_time_energy": lambda: build_time_energy_figure(cases, mass, resolved["pulse_time_us"]),
        "packet_spatial_evolution": lambda: build_spatial_snapshots_figure(cases, snapshots, epoch),
        "packet_spatial_evolution_xz": lambda: build_spatial_snapshots_figure(cases, snapshots, epoch, "x"),
        "common_time_longitudinal_chirp": lambda: build_longitudinal_chirp_figure(cases, snapshots),
    }
    for name, build in builders.items():
        figure = build()
        try:
            export_figures({output / name: figure}, formats=("png", "svg"), dpi=200, facecolor="white")
        finally:
            plt.close(figure)
    metadata = dict(prepared["summary"], role="recorded_ip_prism_distance_observations",
        format=records.FORMAT, tables=tables, source_binding=source_binding,
        figure_names=list(builders), new_solver_execution=False,
        clock="Absolute instrument us; display centering alone does not alter scientific clocks",
        statistics="Population moments, all tails, own and same-ID intersection; no FWHM proxy",
        snapshot_policy="Five common all-active times; bounded saved-state interpolation without extrapolation",
        raw_scope="Post-terminal actual-step halo retained in observation_overshoot and raw Hamiltonian scope",
        chirp_scope="Unconstrained constant-velocity mathematical extrapolation, not actual in-field focusing")
    from msplatform.analysis import ip_prism_distance_observations as science
    from msplatform.visualization import ip_prism_distance_observations as figures
    metadata.update(analysis_code_sha256=file_sha256(Path(science.__file__)),
        visualization_code_sha256=file_sha256(Path(figures.__file__)),
        publication_code_sha256=file_sha256(Path(__file__)))
    write_json_atomic(output / "metadata.json", metadata, allow_nan=False)
    return prepared["summary"]


def analyze_recorded_distance_observations(request: RecordedPrismDistanceObservationsRequest, *, artifact_store,
                                         budget_bytes: int) -> dict:
    """Consume one sealed distance producer; publish a separate run without native execution."""
    if type(request) is not RecordedPrismDistanceObservationsRequest:
        raise TypeError("expected RecordedPrismDistanceObservationsRequest")
    source_run = request.source_run
    include_field_figures = request.include_field_figures
    request.validate_artifact_root(artifact_store.root)
    if type(budget_bytes) is not int or budget_bytes <= 0:
        raise ValueError("budget_bytes must be a positive integer")
    if type(include_field_figures) is not bool:
        raise ValueError("include_field_figures must be boolean")
    @contextmanager
    def prepare():
        with ExitStack() as stack:
            manifest = file_record(source_run / "run_manifest.json")
            stack.enter_context(guarded_input_records([manifest]))
            resolved, consumed, _, _, reference = read_completed_local_observations(source_run)
            if resolved["role"] != "resolved_ip_prism_distance_study":
                raise ValueError("exact recorded non-contour distance producer required")
            paths = [source_run / "inputs" / name for name in (
                "resolved_study.json", "source_census.csv", "component_particle_state.csv")]
            for case in resolved["cases"]:
                directory = source_run / case["directory"]
                paths.extend(directory / name for name in ("events.csv", "samples.csv"))
                if (directory / "lens_contacts.csv").is_file():
                    paths.extend(directory / name for name in ("lens_contacts.csv", "geometry.json"))
                if include_field_figures:
                    paths.extend(directory / name for name in ("geometry.json", "axis_field.csv"))
            for path in dict.fromkeys(paths):
                reference(path.relative_to(source_run).as_posix())
                consumed[str(path)] = file_record(path)
            producer_config = load_json_object(source_run / "run_manifest.json")["run_config"]
            original_config = record_path(producer_config, base_dir=source_run)
            verify_record("recorded distance producer config", producer_config, base_dir=source_run)
            source_records = [manifest, dict(producer_config, path=str(original_config)), *consumed.values()]
            verify = stack.enter_context(guarded_input_records(source_records))
            # Scientific rejection precedes Store registration and any output.
            prepared = _prepare_recorded_distance_observations(source_run, resolved)
            verify()
            def build(work, _final_path):
                inputs = work / "inputs"
                inputs.mkdir()
                # Freeze just the producer identity and author contract, not its large raw tables.
                freeze_file(source_run / "run_manifest.json", inputs / "source_manifest.json")
                freeze_file(source_run / "inputs/resolved_study.json", inputs / "recorded_input.json")
                freeze_file(original_config, inputs / "source_run_config.json")
                receipt = inputs / "source_binding.json"
                write_json_atomic(receipt, dict(schema_version=1, role=records.SOURCE_ROLE,
                    producer=file_record(inputs / "source_manifest.json", recorded_path=records.PRODUCER_PATH),
                    producer_directory=source_run.name,
                    source_records=[dict(record, path=Path(record["path"]).relative_to(source_run).as_posix())
                                    for record in consumed.values()]), allow_nan=False)
                output = work / "results/recorded_distance_observations"
                summary = _write_distance_observations(resolved, output,
                    file_record(receipt, recorded_path=records.BINDING_PATH), prepared=prepared)
                if include_field_figures:
                    _write_distance_field_figures(source_run, resolved, output / "field_figures")
                verify()
                return summary

            yield build, ()

    summary, run_id, published = publish_guarded_analysis(artifact_store, reserve_bytes=budget_bytes,
        prepare=prepare(), enforce_budget=True)
    return dict(store_run_id=run_id, store_run_path=str(published), summary=summary,
        metadata=str(published / "results/recorded_distance_observations/metadata.json"),
        new_solver_execution=False)
