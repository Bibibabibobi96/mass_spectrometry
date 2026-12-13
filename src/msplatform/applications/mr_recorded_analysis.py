"""Analyze explicitly recorded measured MR/joint observations without launching a flight."""
from __future__ import annotations
import argparse
from pathlib import Path
from typing import Any
from functools import partial
import matplotlib
matplotlib.use("Agg")
from matplotlib import pyplot as plt
from msplatform.analysis.particle_census import partition_cohort, subset_efficiency
from msplatform.analysis.mr_population import close_event_rows, time_statistics, population_rows, prepare_detector_peak
from msplatform.results.mr_peak_output import write_detector_peak
from msplatform.adapters.simion.mr_observations import read_scientific_events
from msplatform.applications.mr_analysis_contract import validate_posthoc_analysis_contract
from msplatform.results.mr_joint_output import (
    open_joint_diagnostic_table, record_birth_clock_projection, save_figure, record_analysis_file, write_joint_diagnostic_table, _write,
)
from msplatform.analysis import mr_trajectory_diagnostics
from msplatform.analysis.mr_trajectory_diagnostics import (
    prism_rows, prism_statistics, snapshot_times, trajectory_lifetimes, snapshot_rows,
    build_prism_figure, build_snapshot_figure, build_loss_figure, summarize_loss_acceptance,
    build_loss_acceptance_figure, prepare_mirror_domain_rows, prepare_loss_rows,
)
from msplatform.io.manifest_records import record_path, verify_record as _verify_record, file_record as _file_record
from msplatform.execution.retention import classify_file
from msplatform.io.mr_batch_trajectory import read_trajectory
verify_record = partial(_verify_record, retention_classifier=classify_file)
file_record = partial(_file_record, retention_classifier=classify_file)
from msplatform.results.historical_joint_source import (
    read_measured_source, iter_trajectory_rows, project_recorded_events, read_prepared_joint_inputs,
    write_loss_evidence, read_design_reference, validate_birth_clock_projection, validate_completed_source_batches,
    validate_measured_peak_source_reference, read_joint_json,
)
from msplatform.analysis.mr_observations import _prism_phase_space_diagnostic, extract_trajectory_samples
from msplatform.applications.mr_event_report import _collision_geometry_projection, collision_diagnostics
from msplatform.applications.static_field_binding import load_binding


def _bound(record: dict, base: Path) -> Path:
    verify_record("prepared diagnostic input", record, base_dir=base)
    return record_path(record, base_dir=base)


def _check_recorded_output(output: Path, *inputs: Path, source_roots: tuple[Path, ...] = ()) -> None:
    """Keep derived reports outside canonical sources and original stopped owners."""
    target = output.resolve()
    roots = {path.resolve() for path in source_roots}
    for path in inputs:
        resolved = path.resolve()
        for parent in resolved.parents:
            manifest = parent / "run_manifest.json"
            if manifest.is_file():
                document = read_joint_json(manifest)
                if isinstance(document, dict) and document.get("status") in {"success", "failed", "interrupted"}:
                    roots.add(parent)
                break
    if any(target == root or target.is_relative_to(root) for root in roots):
        raise ValueError("Recorded analysis output must be outside original run and source roots")


def analyze_measured_component(log_path: Path, source_receipt_path: Path, output_directory: Path, *,
                               peak_analysis_contract: dict[str, Any] | None = None,
                               contract_base_directory: Path | None = None,
                               scientific_event_output: dict[str, Any] | None = None) -> dict[str, Any]:
    """Publish complete per-ID census and observed timing from absolute-time logs.

    Source receipt is the authority for original IDs, initial 6D, clock and full
    mother census. Invalid/duplicate/unknown/missing lifecycles fail before any
    output. No solver, GUI, propagation or undeclared peak fitting is performed.
    """
    report, _ = _analyze_measured_component(log_path, source_receipt_path, output_directory,
        peak_analysis_contract=peak_analysis_contract, contract_base_directory=contract_base_directory,
        scientific_event_output=scientific_event_output)
    return report


def _analyze_measured_component(log_path: Path, source_receipt_path: Path, output_directory: Path, *,
                                peak_analysis_contract: dict[str, Any] | None = None,
                                contract_base_directory: Path | None = None,
                                scientific_event_output: dict[str, Any] | None = None,
                                merge_receipt: Path | None = None) -> tuple[dict[str, Any], list[dict[str, Any]]]:
    if output_directory.exists():
        raise FileExistsError(f"Refusing to overwrite measured analysis: {output_directory}")
    _check_recorded_output(output_directory, log_path, source_receipt_path,
                           source_roots=(source_receipt_path.parent,))
    receipt, states, census, census_path = read_measured_source(source_receipt_path)
    actual, completions, log_identity = read_scientific_events(log_path, scientific_event_output=scientific_event_output)
    events, terminals, detectors = close_event_rows(actual, completions, states)
    rows = population_rows(census, states, terminals, detectors)
    mother = [int(row["particle_id"]) for row in census]
    partition = partition_cohort(mother, [(row["particle_id"], row["downstream_status"]) for row in rows],
        categories=("not_transferred", "detected", "timeout", "loss", "topology_rejected", "unknown"), relative_weights=None)
    # Missing historical mother weights are unknown, never inferred as unit weights.
    complete_weights = all(row.get("particle_weight") for row in census)
    weights = {int(row["particle_id"]): float(row["particle_weight"]) for row in census} if complete_weights else None
    mother_efficiency = subset_efficiency(mother, detectors, mother, relative_weights=weights) if complete_weights else None
    handoff_weights = {pid: row["particle_weight"] for pid, row in states.items()}
    handoff_efficiency = subset_efficiency(list(states), detectors, list(states), relative_weights=handoff_weights)
    counts = {"mother_source": len(census), "upstream_not_transferred": receipt["counts"]["not_transferred"],
              "downstream_released": len(states), "detected": len(detectors),
              "downstream_timeout": sum(row["downstream_status"] == "timeout" for row in rows),
              "downstream_loss": sum(row["downstream_status"] == "loss" for row in rows),
              "downstream_topology_rejected": sum(row["downstream_status"] == "topology_rejected" for row in rows),
              "downstream_unknown": sum(row["downstream_status"] == "unknown" for row in rows)}
    arrivals = [float(event["t_us"]) for event in detectors.values()]
    elapsed = [float(event["t_us"])-states[particle]["instrument_time_us"] for particle, event in detectors.items()]
    pulse = (validate_measured_peak_source_reference(peak_analysis_contract, contract_base_directory or source_receipt_path.parent, receipt, states)
             if peak_analysis_contract is not None else None)
    peak, spectra = prepare_detector_peak(peak_analysis_contract, pulse, receipt, states, detectors)
    # Retain the already admitted original census identity, never a second table/copy.
    source_census = dict(receipt["outputs"]["source_census"], path=str(census_path))
    output_directory.mkdir(parents=True)
    tables = {"particle_census": write_joint_diagnostic_table(output_directory, "particle_census", rows,
              frame_id=receipt["frame_id"], clock_epoch_id=receipt["clock_epoch_id"])}
    if peak_analysis_contract is not None:
        write_detector_peak(output_directory, peak, spectra, states, detectors,
                            dict(counts=counts, clock_epoch_id=receipt["clock_epoch_id"],
                                 inputs={"log": dict(path=str(log_path.resolve()), bytes=log_path.stat().st_size, sha256=log_identity.upper()), "source_receipt": record_analysis_file(source_receipt_path)},
                                 producer=record_analysis_file(Path(__file__))))
    inputs = {"log": dict(path=str(log_path.resolve()), bytes=log_path.stat().st_size, sha256=log_identity.upper()),
              "source_receipt": record_analysis_file(source_receipt_path), "source_census": source_census}
    if merge_receipt is not None:
        inputs["batch_log_merge_receipt"] = record_analysis_file(merge_receipt)
    report = {"schema_version": 2, "role": "mrtof_measured_component_analysis", "status": "population_closed",
              "qualification": "recorded_lifecycle_and_timing_only", "physical_performance_pass": None,
              "counts": counts, "clock_epoch_id": receipt["clock_epoch_id"], "frame_id": receipt["frame_id"],
              "detected_fraction_of_mother": len(detectors)/len(census),
              "detected_fraction_of_handoff": len(detectors)/len(states),
              "population_partition_counts": partition["counts"],
              "weighted_efficiency": {"mother": mother_efficiency,
                  "mother_unavailable_reason": None if complete_weights else "incomplete_mother_weights",
                  "handoff": handoff_efficiency},
              "absolute_arrival": time_statistics(arrivals, "canonical_absolute_instrument_time_us"),
              "elapsed_since_handoff": time_statistics(elapsed, "per_particle_elapsed_since_measured_handoff_diagnostic_only"),
              "detector_peak": peak,
              "peak_time_policy": "Use common absolute arrival axis for packet width; never subtract individual handoff times for peak analysis.",
              "plot_consumer": "The typed census and bound event source retain original IDs and absolute times; no OA ideal-source receipt is fabricated.",
              "inputs": inputs,
              "tables": tables,
              "outputs": {path.stem: record_analysis_file(path) for path in sorted(output_directory.iterdir())}}
    _write(output_directory / "analysis_receipt.json", report)
    return report, events


def analyze_recorded_joint_flight(preparation_receipt: Path, merged_log: Path, output_directory: Path,
                                  *, merge_receipt: Path | None = None,
                                  analysis_contract: Path | None = None) -> dict[str, Any]:
    """Automatically publish full-census Prism, time-cloud and loss diagnostics.

    Inputs must be frozen measured-source trial/clock identities and a complete
    merged original-ID log. No solver, GUI, interpolation outside support,
    particle filtering or whole-beam acceptance/performance gate is performed.
    """
    if output_directory.exists():
        raise FileExistsError(output_directory)
    _check_recorded_output(output_directory, preparation_receipt, merged_log)
    prepared, source_path, source, states, mother, contract = read_prepared_joint_inputs(preparation_receipt, verify=verify_record)
    _check_recorded_output(output_directory, source_path, source_roots=(source_path.parent,))
    contract_base = _bound(prepared["trajectory_contract"], preparation_receipt.parent).parent
    analysis_provenance = None
    if analysis_contract is not None:
        replacement = read_joint_json(analysis_contract)
        execution = validate_posthoc_analysis_contract(contract, replacement, contract_base=analysis_contract.parent)
        analysis_provenance = dict(contract=file_record(analysis_contract),
            original_trajectory_contract=prepared["trajectory_contract"],
            change=execution["analysis_change"], qualification="explicit_post_hoc_analysis_only__native_flight_unchanged")
        contract, contract_base = replacement, analysis_contract.parent
    if contract.get("peak_analysis") is not None:
        validate_measured_peak_source_reference(contract["peak_analysis"], contract_base, source, states)
    elif analysis_contract is not None:
        raise ValueError("Post-hoc analysis contract requires an explicit measured peak declaration")
    binding_path = _bound(prepared["field_binding"], preparation_receipt.parent)
    binding = load_binding(binding_path)
    if binding["geometry"]["frame_id"] != source["frame_id"]:
        raise ValueError("Loss diagnostic native geometry and measured source frame differ")
    scientific_event_output = None
    if merge_receipt is not None:
        merged = read_joint_json(merge_receipt)
        if (merged.get("schema_version") != 1 or merged.get("role") != "mrtof_measured_batch_log_merge"
                or merged.get("status") != "success" or merged.get("id_rebasing_applied") is not False
                or merged.get("all_batch_losses_retained") is not True
                or merged.get("particle_count") != len(states)
                or merged.get("original_particle_ids") != prepared["expected_particle_ids"]
                or merged.get("mother_particle_count") != prepared["mother_particle_count"]
                or merged.get("solver_epoch_instrument_time_us") != prepared["solver_epoch_instrument_time_us"]):
            raise ValueError("Measured merge receipt differs from prepared population/clock")
        if (_bound(merged["preparation"], merge_receipt.parent).resolve() != preparation_receipt.resolve()
                or _bound(merged["merged_log"], merge_receipt.parent).resolve() != merged_log.resolve()):
            raise ValueError("Measured merge receipt differs from preparation/log identity")
        scientific_event_output = merged.get("scientific_event_output")
        batches = merged["batches"]
        if not batches:
            raise ValueError("Measured merge receipt lacks completed source batches")
        # Normalize only file records in memory. Recovery adds provenance fields
        # to its copied records; those do not change the actual file identities.
        existing = prepared.get("completed_source_batches")
        if existing is not None:
            def identities(rows: list[dict], base: Path) -> list[dict]:
                return [{key: file_record(_bound(row[key], base)) for key in ("log", "batch_receipt", "fly2")}
                        for row in rows]
            if identities(existing, preparation_receipt.parent) != identities(batches, merge_receipt.parent):
                raise ValueError("Embedded and merged completed source batches conflict")
        prepared = dict(prepared, completed_source_batches=batches)
        # Resolve records relative to their receipt before the existing source
        # TOB validator consumes them relative to the preparation directory.
        prepared["completed_source_batches"] = [
            {key: file_record(_bound(row[key], merge_receipt.parent)) for key in ("log", "batch_receipt", "fly2")}
            for row in batches]
    output_directory.mkdir(parents=True)
    event_log = merged_log
    if scientific_event_output is None:
        event_log = output_directory / "events.log"
        project_recorded_events(merged_log, event_log)
    population, events = _analyze_measured_component(event_log, source_path, output_directory / "population",
        peak_analysis_contract=contract.get("peak_analysis"), contract_base_directory=contract_base,
        scientific_event_output=scientific_event_output, merge_receipt=merge_receipt)
    census_receipt = file_record(output_directory / "population/analysis_receipt.json", "required_evidence")
    with open_joint_diagnostic_table(census_receipt, "particle_census") as (_, batches):
        census = [row for batch in batches for row in batch.to_pylist()]
    trajectory = extract_trajectory_samples(
        log_path=merged_log, output_path=output_directory / "trajectory_samples.parquet",
        receipt_path=output_directory / "trajectory_receipt.json", recording_config=prepared["trajectory_recording"],
        scientific_event_output=scientific_event_output,
        typed_inline_particle_ids=set(states) if scientific_event_output is None else None,
    )

    def trajectory_rows():
        if trajectory.get("schema_version") == 2:
            return read_trajectory(trajectory["trajectory_record"])
        return iter_trajectory_rows(Path(trajectory["trajectory_csv"]))
    birth_authority = validate_birth_clock_projection(source, states, source_path.parent)
    birth_authority["actual_launch_evidence"] = validate_completed_source_batches(prepared, states, preparation_receipt.parent)
    lifetimes = trajectory_lifetimes(trajectory_rows(), states,
                                     {int(event["ion"]): event for event in events if event["kind"] == "terminal"},
                                     initialization_epoch_us=birth_authority["epoch_us"])
    if any(value["birth_clock_projected"] for value in lifetimes.values()) and birth_authority["actual_launch_evidence"]["status"] != "verified_actual_launched_sources":
        raise ValueError("Initialize birth-clock projection requires verified actual launched batch FLY2 evidence")
    table_context = dict(frame_id=source["frame_id"], clock_epoch_id=source["clock_epoch_id"])
    birth_projection = record_birth_clock_projection(output_directory, lifetimes, birth_authority, **table_context)
    times = snapshot_times(lifetimes, events)
    snapshots, gap = snapshot_rows(trajectory_rows(), lifetimes, mother,
                                  {int(r["particle_id"]): r["downstream_status"] for r in census}, times)
    prism = prism_rows(events, states)
    design = read_design_reference(prepared, preparation_receipt.parent, verify=verify_record)
    for row in prism:
        row["raw_signed_angle_difference_to_reference_deg"] = (
            row["signed_yz_angle_deg"]-design["p2_target_signed_angle_deg"]
            if row["stage"] == "p2_fixed_plane" and row["signed_yz_angle_deg"] != "" and "p2_target_signed_angle_deg" in design else "")
        row["positive_turn_y_difference_to_reference_mm"] = (
            row["y_mm"]-design["positive_turn_target_y_mm"]
            if row["stage"] == "first_positive_turn" and "positive_turn_target_y_mm" in design else "")
    tables = {name: write_joint_diagnostic_table(output_directory, name, rows, **table_context)
              for name, rows in (("timed_spatial_clouds", snapshots), ("prism_phase_space", prism))}
    species = {(float(r["mass_amu"]), int(r["charge_state"])) for r in states.values()}
    standard = _prism_phase_space_diagnostic(events, tuple(sorted(states)), *next(iter(species))) if len(species) == 1 else None
    loss = write_loss_evidence(merged_log, output_directory / "loss_evidence", census, source, scientific_event_output=scientific_event_output, verify=verify_record, record_file=file_record)
    acceptance_rows, collisions = prepare_loss_rows(events, states, census, collision_diagnostics(
        events, _collision_geometry_projection(binding["geometry"])))
    domain_rows, crossing_rows, domain = prepare_mirror_domain_rows(
        trajectory_rows(), binding, set(states),
        {int(e["ion"]): e for e in events if e["kind"] == "terminal"})
    loss_tables = {name: write_joint_diagnostic_table(output_directory, name, rows, **table_context)
                   for name, rows in (("loss_acceptance", acceptance_rows), ("mirror_domain_samples", domain_rows),
                                      ("mirror_x_boundary_crossings", crossing_rows))}
    acceptance = summarize_loss_acceptance(acceptance_rows, collisions, domain)
    acceptance.update(schema_version=2, tables=loss_tables, **table_context)
    acceptance["inputs"] = dict(field_binding=file_record(binding_path))
    acceptance["producer"] = file_record(Path(mr_trajectory_diagnostics.__file__))
    _write(output_directory / "loss_acceptance_receipt.json", acceptance)
    metadata = dict(schema_version=1, role="mrtof_recorded_joint_diagnostic_figure", counts=population["counts"],
                    frame_id=source["frame_id"], clock_epoch_id=source["clock_epoch_id"],
                    units=dict(position="mm", velocity="mm/us", time="absolute instrument us", energy="eV/abs(q)", angle="deg"),
                    inputs=dict(preparation=file_record(preparation_receipt), merged_log=file_record(merged_log),
                                source_receipt=file_record(source_path), field_binding=file_record(binding_path)),
                    producer=file_record(Path(__file__)), style="English, color plus marker/line, 180 DPI PNG and vector SVG", design_reference=design,
                    filtering="no mother exclusion; first crossing plots preserve every raw branch in the typed table; no detector-conditioned selection",
                    interpolation="linear only between adjacent recorded states; no extrapolation; terminal points separately marked",
                    maximum_interpolation_gap_us=gap, automatic_snapshot_selection=times,
                    recording_policy=prepared["trajectory_recording"], uncertainty="descriptive finite cohort; no inferred acceptance or confidence interval",
                    birth_clock_projection=birth_projection,
                    loss_acceptance=acceptance,
                    potential_correction="not evaluated; terminal ion_volts is not used as scalar-field potential; raw K differences are not conservation residuals",
                    qualification="diagnostic_only_no_physics_GUI_or_scientific_pass")
    if analysis_provenance is not None:
        metadata["inputs"]["analysis_contract"] = analysis_provenance["contract"]
        metadata["analysis_contract_provenance"] = analysis_provenance
    if merge_receipt is not None:
        metadata["inputs"]["batch_log_merge_receipt"] = file_record(merge_receipt)
    with plt.rc_context({"font.size": 9, "axes.titlesize": 9}):
        for role, builder, args in (("prism_phase_space", build_prism_figure, (prism, len(mother), design)),
                                    ("timed_spatial_clouds", build_snapshot_figure, (snapshots, times, len(mother), source["solver_epoch_instrument_time_us"])),
                                    ("population_and_losses", build_loss_figure, (census,)),
                                    ("loss_acceptance", build_loss_acceptance_figure, (acceptance_rows, binding["geometry"]))):
            figure, _ = builder(*args)
            save_figure(figure, output_directory / role, metadata, record_file=file_record)
    result = dict(schema_version=3, role="mrtof_recorded_joint_diagnostics", status="complete_recorded_diagnostics",
                  inputs=metadata["inputs"], analysis_contract_provenance=analysis_provenance,
                  tables={**tables, **birth_projection["tables"], **loss_tables}, **table_context,
                  counts=population["counts"], figure_roles=["prism_phase_space", "timed_spatial_clouds", "population_and_losses", "loss_acceptance"],
                  detector_peak=population["detector_peak"],
                  snapshot_count=len(times), maximum_interpolation_gap_us=gap, trajectory=trajectory,
                  birth_clock_projection=birth_projection,
                  prism_phase_space_reference=standard, signed_angle_definition="atan2(vy,vz), full quadrant; zero yz speed undefined",
                  prism_statistics=prism_statistics(prism, {int(row["particle_id"]) for row in mother}),
                  frozen_design_reference=design,
                  legacy_reference_angle_definition="existing reference diagnostic uses atan2(vy,abs(vz)); use prism_phase_space.signed_yz_angle_deg for full quadrant",
                  loss_evidence=loss, loss_acceptance=acceptance,
                  qualification="descriptive_diagnostics_only_no_whole_beam_acceptance_or_performance_pass",
                  outputs=[file_record(path) for path in sorted(output_directory.rglob("*")) if path.is_file()])
    _write(output_directory / "diagnostics_receipt.json", result)
    return result


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--preparation", required=True, type=Path)
    parser.add_argument("--log", required=True, type=Path)
    parser.add_argument("--output", required=True, type=Path)
    parser.add_argument("--analysis-contract", type=Path)
    parser.add_argument("--historical-log-read-only", action="store_true",
                        help="Analyze a historical inline event and trajectory log without a merge receipt")
    args = parser.parse_args(argv)
    merge_receipt = args.preparation.parent / "batch_log_merge_receipt.json"
    if args.historical_log_read_only:
        # Structured current outputs require their merge receipt; the historical
        # format carries both recorded events and trajectories in the log itself.
        found = set()
        with args.log.open(encoding="utf-8-sig") as stream:
            for line in stream:
                for marker in ("MRTOF_EVENT ", "MRTOF_TRAJECTORY "):
                    if line.startswith(marker):
                        found.add(marker)
                if len(found) == 2:
                    break
        if len(found) != 2:
            raise ValueError("Historical read-only analysis requires inline event and trajectory records")
        merge_receipt = None
    analyze_recorded_joint_flight(args.preparation, args.log, args.output,
        merge_receipt=merge_receipt, analysis_contract=args.analysis_contract)
    print("RECORDED_JOINT_ANALYSIS=PASS")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
