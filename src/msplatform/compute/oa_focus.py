"""Independent original-birth OA focus flight inputs."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

@dataclass(frozen=True)
class FocusAdjustmentRequest:
    pa_build_manifest: Mapping
    runtime_controller: Path
    campaign: Mapping
    release_spec: Mapping
    initial_flight_manifest: Mapping
    maximum_trials: int = 7


@dataclass(frozen=True)
class FocusTraceAnalysisRequest:
    """Analyze the original births and recorded surfaces of a sealed native trace."""

    source_run_id: str
    budget_bytes: int


def calculate_focus_trace_analysis(request: FocusTraceAnalysisRequest, *, artifact_store):
    from msplatform.applications.oa_focus_results import publish_focus_analysis

    return publish_focus_analysis(
        store=artifact_store, source_run_id=request.source_run_id, budget_bytes=request.budget_bytes,
        exit_surface_id="oa_focus_exit", focus_surface_id="oa_focus_plane",
    )


@dataclass(frozen=True)
class FocusAdjustmentStepRequest:
    """Advance the existing focus adjustment using an explicitly recorded trial."""

    base_analysis_run_id: str
    analysis_run_id: str
    budget_bytes: int
    maximum_trials: int | None = None
    previous_run_id: str | None = None


def calculate_focus_adjustment_step(request: FocusAdjustmentStepRequest, *, artifact_store):
    from msplatform.applications.oa_focus_adjustment import publish_focus_adjustment_step

    return publish_focus_adjustment_step(
        store=artifact_store, base_analysis_run_id=request.base_analysis_run_id,
        analysis_run_id=request.analysis_run_id, budget_bytes=request.budget_bytes,
        maximum_trials=request.maximum_trials, previous_run_id=request.previous_run_id,
    )


@dataclass(frozen=True)
class FocusFieldContrastRequest:
    pa_build_manifest: Mapping
    runtime_controller: Path
    campaign: Mapping
    release_spec: Mapping
    native_flight_manifest: Mapping


@dataclass(frozen=True)
class FocusDesignRequest:
    request: Mapping
    release: Mapping
    geometry_profile: Mapping


def calculate_focus_design(request: FocusDesignRequest):
    from msplatform.components.orthogonal_accelerator.focus_design import design_focus

    return design_focus(dict(request.request),dict(request.release),geometry_profile=dict(request.geometry_profile))


@dataclass(frozen=True)
class FocusControllerRequest:
    campaign: Mapping
    mesh_mm_per_gu: tuple[float,float,float]
    materialize_private_runtime: bool = False
    runtime_checkpoint: Mapping | None = None


@dataclass(frozen=True)
class FocusMrHandoffRequest:
    pa_build_manifest: Mapping
    runtime_controller: Path
    campaign: Mapping
    release_spec: Mapping
    accepted_flight_manifest: Mapping
