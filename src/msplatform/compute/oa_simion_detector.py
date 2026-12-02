"""Analyze an existing SIMION detector log without launching a native tool."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any


@dataclass(frozen=True)
class SimionDetectorAnalysisRequest:
    log_path: Path
    ion_path: Path
    particle_csv: Path | None
    mode: str
    distribution: str
    detector_radius_mm: float
    allow_incomplete_census: bool = False


def analyze_simion_detector(request: SimionDetectorAnalysisRequest) -> dict[str, Any]:
    """Use the original decoder and neutral census; missing events stay unobserved."""
    from msplatform.adapters.simion.detector_census import analyze_simion_log

    particles, summary = analyze_simion_log(
        request.log_path, request.ion_path, mode=request.mode,
        distribution=request.distribution, detector_radius_mm=request.detector_radius_mm,
        allow_incomplete_census=request.allow_incomplete_census,
    )
    if request.particle_csv is not None:
        request.particle_csv.parent.mkdir(parents=True, exist_ok=True)
        particles.to_csv(request.particle_csv, index=False)
    return summary
