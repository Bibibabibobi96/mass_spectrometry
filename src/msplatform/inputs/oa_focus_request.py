"""Typed original-birth OA focus requests shared by all entry points."""
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping


@dataclass(frozen=True)
class FocusFlightRequest:
    pa_build_manifest: Mapping
    runtime_controller: Path
    campaign: Mapping
    release_spec: Mapping
    field_mode: str = "native"


@dataclass(frozen=True)
class FocusAdjustmentRequest:
    pa_build_manifest: Mapping
    runtime_controller: Path
    campaign: Mapping
    release_spec: Mapping
    initial_flight_manifest: Mapping
    maximum_trials: int = 7


@dataclass(frozen=True)
class FocusControllerRequest:
    campaign: Mapping
    mesh_mm_per_gu: tuple[float,float,float]
    materialize_private_runtime: bool = False
    runtime_checkpoint: Mapping | None = None


@dataclass(frozen=True)
class FocusFieldContrastRequest:
    pa_build_manifest: Mapping
    runtime_controller: Path
    campaign: Mapping
    release_spec: Mapping
    native_flight_manifest: Mapping


@dataclass(frozen=True)
class FocusMrHandoffRequest:
    pa_build_manifest: Mapping
    runtime_controller: Path
    campaign: Mapping
    release_spec: Mapping
    accepted_flight_manifest: Mapping
