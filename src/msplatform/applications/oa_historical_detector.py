"""Publish a report from explicitly sealed historical COMSOL detector CSV."""
from __future__ import annotations

import csv
from collections import Counter
import json
from pathlib import Path
import shutil
import sys

import matplotlib
import numpy as np
import scipy
import pandas as pd

from msplatform.analysis.peak_metrics import AnalysisSettings
from msplatform.analysis.single_reflection_peak_analysis import analyze_peak_frame
from msplatform.analysis.single_reflection_plotting import plot_single, plot_source_mapping
from msplatform.execution.context import python_runtime_version
from msplatform.execution.native_source_guard import guard_historical_run
from msplatform.io.manifest_records import record_path
from msplatform.results.single_reflection_particle_table import read_particle_table, export_detected_observations as _export_detected_observations
from msplatform.results.peak_spectrum import write_peak_spectrum, write_source_mapping_bins
from msplatform.results.historical_comsol_request import load_request
from msplatform.results.historical_comsol_source import (
    read_historical_detector_records, read_extracted_detector_records,
    read_failed_extracted_detector_records, read_failed_historical_detector_records,
    read_failed_historical_child_records,
)

PROJECT = "single_reflection_oa_tof_mass_analyzer"


def _budget(reserve_bytes):
    if type(reserve_bytes) is not int or reserve_bytes <= 0:
        raise ValueError("reserve_bytes must be a positive integer")


def publish_historical_comsol_report(manifest_record, *, mode, request_output, events_output,
                                     analysis_contract_input, geometry_input, store,
                                     reserve_bytes: int, export_detected_observations: bool = False):
    """Publish observations from one held successful historical source in the supplied Store."""
    if mode not in {"design_candidate", "candidate_comsol_postprocess"}:
        raise ValueError("unsupported historical COMSOL producer mode")
    _budget(reserve_bytes)
    with guard_historical_run(manifest_record, expected_project=PROJECT, expected_mode=mode) as source:
        records = read_historical_detector_records(source, request_output=request_output,
            events_output=events_output, analysis_contract_input=analysis_contract_input, geometry_input=geometry_input)
        return _publish_records(records, manifest_record, store=store, reserve_bytes=reserve_bytes,
            export_detected_observations=export_detected_observations)


def _publish_records(records, manifest_record, *, store, reserve_bytes, extra_inputs=None, provenance=None,
                    export_detected_observations: bool = False, current_cohort: bool = False):
    if type(export_detected_observations) is not bool:
        raise ValueError("export_detected_observations must be an explicit boolean")
    request_record = records["request"]
    event_record = records["events"]
    contract_record = records["analysis_contract"]
    geometry_record = records["geometry"]
    request_path = Path(request_record["path"])
    event_path = Path(event_record["path"])
    if current_cohort:
        from msplatform.results.oa_saved_detector_cohort import read_detector_handoff

        cohort, request = read_detector_handoff(event_path, request_path)
        rows = cohort.to_dict(orient="records")
        status_counts = dict(Counter(cohort["Status"].fillna("")))
    else:
        request = load_request(request_path)
        if Path(request["raw_events_csv"]).resolve() != event_path:
            raise ValueError("analysis request and sealed detector CSV differ")
        with event_path.open(encoding="utf-8-sig", newline="") as stream:
            rows = list(csv.DictReader(stream))
        try:
            ids = [int(row["Ion"]) for row in rows]
        except (KeyError, TypeError, ValueError) as error:
            raise ValueError("historical detector IDs are invalid") from error
        if len(ids) != 100 or set(ids) != set(range(1, 101)):
            raise ValueError("historical detector export requires exactly 100 original IDs")
        status_counts = dict(Counter(row.get("Status", "") for row in rows))
    contract = json.loads(Path(contract_record["path"]).read_text(encoding="utf-8-sig"))
    geometry = json.loads(Path(geometry_record["path"]).read_text(encoding="utf-8-sig"))
    kde = contract["kde"]
    settings = AnalysisSettings(grid_points=int(kde["grid_points"]),
        bandwidth_multiplier=float(kde["bandwidth_multiplier"]),
        mode_threshold_fraction=float(kde["significant_mode_threshold_fraction"]))
    detector_x = float(geometry["coordinate_convention"]["detector_x"])
    if current_cohort:
        from msplatform.results.single_reflection_particle_table import normalize_particle_table

        frame, metadata = normalize_particle_table(cohort, "COMSOL saved detector cohort Parquet",
            detector_x, 0.0, minimum_detected=0)
    else:
        frame, metadata = read_particle_table(event_path, detector_x, 0.0, minimum_detected=0)
    if len(frame) < 3:
        metrics, spectra, source_arrays = None, None, None
    else:
        metrics, spectra, source_arrays = analyze_peak_frame(
            frame, float(request["nominal_mass_Da"]), settings)
    run_id, work = store.begin_run(scope="orthogonal-accelerator-single-reflection-tof", operation="detector-analysis")
    with store.run_writer(run_id):
        try:
            with store.reserve(reserve_bytes):
                store.mark_running(run_id)
                inputs = work / "inputs"
                inputs.mkdir()
                for name, record in (("request.json", request_record), (event_path.name if current_cohort else "events.csv", event_record),
                                     ("analysis_contract.json", contract_record), ("geometry.json", geometry_record)):
                    shutil.copyfile(record["path"], inputs / name)
                (inputs / "source_manifest.json").write_bytes(Path(record_path(manifest_record)).read_bytes())
                for name, path in (extra_inputs or {}).items():
                    shutil.copyfile(path, inputs / name)
                if provenance is not None:
                    (inputs / "native_product_provenance.json").write_text(
                        json.dumps(provenance, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
                output = work / "results"
                output.mkdir()
                result = {"schema_version": 4, "status": "PASS" if spectra is not None else "unavailable",
                    "reason": None if spectra is not None else "fewer_than_three_detector_events",
                    "label": request["label"],
                    "analysis_contract_schema_version": int(contract["schema_version"]),
                    "input": {"path": str(event_path), "bytes": event_record["bytes"],
                              "sha256": event_record["sha256"], **metadata},
                    "settings": settings.to_dict(),
                    "runtime": {"python_version": python_runtime_version(), "python_executable": sys.executable,
                                "numpy_version": np.__version__, "scipy_version": scipy.__version__,
                                "pandas_version": pd.__version__, "matplotlib_version": matplotlib.__version__,
                                "analysis_contract": contract_record["path"],
                                "analysis_contract_sha256": contract_record["sha256"]},
                    "metrics": metrics}
                result["detector_observation"] = {
                    "expected_mother_count": None if provenance is None else provenance.get("expected_mother_count"),
                    "raw_cohort_rows": len(rows), "detector_observed_count": len(frame),
                    "unobserved_count": len(rows) - len(frame),
                    "unobserved_semantics": "not confirmed as detector observations; no physical-loss inference",
                    "recorded_status_counts": status_counts,
                }
                if provenance is not None and provenance.get("source_execution_status") in ("success", "failed"):
                    result["source_execution_status"] = provenance["source_execution_status"]
                    result["analysis_scope"] = "historical_detector_observations_only"
                if provenance is not None and "extraction_execution_status" in provenance:
                    result["extraction_execution_status"] = provenance["extraction_execution_status"]
                def convert(value):
                    if isinstance(value, np.generic):
                        return value.item()
                    if isinstance(value, np.ndarray):
                        return value.tolist()
                    raise TypeError(f"Cannot serialize {type(value)!r}")
                result["spectrum_product"] = (write_peak_spectrum(
                    output, spectra, analysis_metadata=metrics["analysis_metadata"])
                    if spectra is not None else None)
                result["detected_observation_export"] = (_export_detected_observations(
                    output, frame, source_input=result["input"]) if export_detected_observations else None)
                result["source_mapping_bin_product"] = (write_source_mapping_bins(output, source_arrays)
                    if source_arrays is not None else None)
                (output / "metrics.json").write_text(json.dumps(result, ensure_ascii=False, indent=2,
                    sort_keys=True, default=convert) + "\n", encoding="utf-8")
                if spectra is not None:
                    plot_single(frame, metrics, spectra, request["label"], output / "peak_overview.png")
                if source_arrays is not None:
                    plot_source_mapping(frame, source_arrays, metrics["source_mapping"], output / "initial_z_tof_mapping.png")
                store.publish_run(work, run_id=run_id)
        except Exception as error:
            status = store.run_status(run_id)["execution_status"]
            if status == "queued":
                store.set_queued_reason(run_id, str(error))
            elif status == "running":
                store.finish_run(run_id, "failed", reason=str(error))
            raise

    return run_id, store.inspect_run(run_id)


def publish_extracted_comsol_report(reference, *, store, reserve_bytes: int, export_detected_observations: bool = False):
    """Publish observations from one held Store-native read-only historical export."""
    from msplatform.execution.native_source_guard import guard_native_source
    _budget(reserve_bytes)
    with guard_native_source(reference, expected_kind="historical_detector_export",
                             expected_artifact_root=store.root, artifact_store=store) as artifact:
        records, extra_inputs, provenance = read_extracted_detector_records(artifact, reference)
        return _publish_records(records, reference["manifest"], store=store, reserve_bytes=reserve_bytes,
            extra_inputs=extra_inputs, provenance=provenance,
            export_detected_observations=export_detected_observations, current_cohort=True)


def publish_failed_extracted_comsol_report(manifest_record, *, events_record, request_record, store,
                                           reserve_bytes: int, export_detected_observations: bool = False):
    """Retain the failed cold export's real status while publishing available observations."""
    from msplatform.execution.native_source_guard import guard_stopped_store_evidence
    from msplatform.adapters.comsol.native_execution import validate_stopped_cold_launcher
    _budget(reserve_bytes)
    with guard_stopped_store_evidence(store, manifest_record) as (manifest, hold):
        records, extra_inputs, provenance = read_failed_extracted_detector_records(manifest, hold,
            manifest_record=manifest_record, events_record=events_record, request_record=request_record,
            launcher_validator=validate_stopped_cold_launcher)
        return _publish_records(records, manifest_record, store=store, reserve_bytes=reserve_bytes,
            extra_inputs=extra_inputs, provenance=provenance,
            export_detected_observations=export_detected_observations, current_cohort=True)


def publish_failed_historical_comsol_report(child_manifest, producer_manifest, *, events_output, request_output,
                                            analysis_contract_input, geometry_input, store, reserve_bytes: int,
                                            export_detected_observations: bool = False):
    """Hold the failed child and exact original science owner throughout publication."""
    from contextlib import ExitStack
    from msplatform.contracts.native_process_receipt import validate_writer_completion
    from msplatform.results.historical_comsol_source import guard_oa_failed_historical_run
    from msplatform.io.manifest_records import validate_file_record
    _budget(reserve_bytes)
    expected = validate_file_record(producer_manifest, "original producer manifest")
    with ExitStack() as held:
        child = held.enter_context(guard_oa_failed_historical_run(child_manifest, writer_validator=validate_writer_completion))
        # Original direct CSV uses its own producer; the cold child requires both held owners.
        producer = None
        child_records = None
        if child.manifest.get("mode") == "candidate_comsol_postprocess":
            child_records = read_failed_historical_child_records(child, expected,
                events_output=events_output, request_output=request_output)
            producer = held.enter_context(guard_oa_failed_historical_run(producer_manifest, writer_validator=validate_writer_completion))
        records, extra_inputs, provenance = read_failed_historical_detector_records(child, producer,
            child_manifest=child_manifest, producer_manifest=expected, events_output=events_output,
            request_output=request_output, analysis_contract_input=analysis_contract_input, geometry_input=geometry_input,
            child_records=child_records)
        return _publish_records(records, child_manifest, store=store, reserve_bytes=reserve_bytes,
            extra_inputs=extra_inputs, provenance=provenance, export_detected_observations=export_detected_observations)
