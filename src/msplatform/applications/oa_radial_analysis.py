"""Analyze completed radial SIMION flight logs without executing native work."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np

from msplatform.analysis import detector_census
from msplatform.analysis.peak_metrics import compute_peak_metrics
from msplatform.adapters.simion.detector_census import read_detector_census
from msplatform.execution.recorded_file_removal import write_json_atomic
from msplatform.results.oa_radial_particles import write_particles
from msplatform.io.manifest_records import file_record, guarded_input_records


def canonical_metrics(particles) -> dict[str, Any]:
    """Use ordered observed hits directly, without a CSV round trip."""
    tof = particles.loc[particles["Hit"], "TofUs"].to_numpy(dtype=float)
    if len(tof) < 3:
        return {"status": "unavailable", "reason": "insufficient_hit_samples", "sample_count": len(tof)}
    metrics, _ = compute_peak_metrics(np.asarray(tof), 524.0)
    return metrics


def analyze_flight(case: dict[str, Any], mode: str, log: Path, ion: Path, particle_count: int,
                   elapsed: float | None, reused: bool, resource_profile: dict[str, Any]) -> dict[str, Any]:
    """Publish diagnostics for a completed or reused native flight."""
    sources = {"log": file_record(log.resolve()), "ion": file_record(ion.resolve())}
    with guarded_input_records(list(sources.values())):
        return _analyze_flight(case, mode, log, ion, particle_count, elapsed, reused, resource_profile, sources)


def _analyze_flight(case, mode, log, ion, particle_count, elapsed, reused, resource_profile, sources):
    results = case["case_root"] / "results"
    particle_path = results / f"{mode}_particles.parquet"
    initial, crossings = read_detector_census(log, ion, allow_incomplete_census=True)
    if len(initial) != particle_count:
        raise ValueError("radial source particle count differs from request")
    particles, diagnostics = detector_census.analyze_detector_census(
        initial, crossings, log_path=log, ion_path=ion,
        mode=mode, distribution=f"fixedN{particle_count}",
        detector_radius_mm=40, allow_incomplete_census=True,
    )
    particle_table = write_particles(particle_path, particles)
    diagnostics = json.loads(json.dumps(diagnostics, allow_nan=False))
    summary = {
        "schema_version": 2, "role": "oatof_radial_compaction_case_result", "status": "success",
        "case_id": case["case_id"], "mode": mode, "run_id": case["run_id"],
        "context_sha256": case["context_sha256"], "flight_seconds": elapsed,
        "flight_reused_from_interrupted_run": reused, "resource_profile": resource_profile,
        "diagnostics": diagnostics, "canonical_peak_metrics": canonical_metrics(particles),
        "particle_table": particle_table, "sources": sources,
    }
    write_json_atomic(results / f"{mode}_summary.json", summary)
    return summary
