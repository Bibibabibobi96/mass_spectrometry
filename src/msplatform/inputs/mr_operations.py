"""Explicit MR CAD delivery request."""
from dataclasses import dataclass
from pathlib import Path

@dataclass(frozen=True)
class ManagedMrCadRequest:
    field_run: Path
    assembly_run: Path
    check_only: bool = False
    smoke: bool = False
    approved: bool = False
    inspect_machining_holes: bool = False
    omit_mounting_holes: bool = False
    connected_step_contacts: bool = False
    frozen_mirror_pose: bool = False
    smoke_part: str | None = None
    reuse_cad_run: Path | None = None
    original_stripe_run: Path | None = None
    stripe_pose_run: Path | None = None
    publish_cad_run: Path | None = None
    english_overview: Path | None = None
    overview_manifest: Path | None = None
    machining_hole_audit_run: Path | None = None
    electrical_step_cad_run: Path | None = None
    individual_step_delivery_run: Path | None = None
    exchange_format: str = "step"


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
