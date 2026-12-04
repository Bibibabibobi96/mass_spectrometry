"""Explicit MR scientific calculation requests."""
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class MirrorFamilyRequest:
    contract: Path


@dataclass(frozen=True)
class TimestepConvergenceRequest:
    run_manifests: tuple[Path, Path, Path]


@dataclass(frozen=True)
class BunchPulseScheduleRequest:
    bunch_source_manifest: Path
    static_pilot_manifest: Path
    pilot_trial_receipt: Path
    pilot_log: Path
    guard_us: float
    pulse_off_time_us: float | None = None
