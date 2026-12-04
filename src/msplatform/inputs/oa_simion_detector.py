"""Explicit in-memory analysis request for a recorded SIMION detector census."""
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class SimionDetectorAnalysisRequest:
    log_path: Path
    ion_path: Path
    mode: str
    distribution: str
    detector_radius_mm: float
    allow_incomplete_census: bool = False
