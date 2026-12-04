"""Independent original-birth OA focus flight inputs."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Mapping, TYPE_CHECKING

if TYPE_CHECKING:
    from msplatform.inputs.oa_focus_request import FocusFlightRequest


def calculate_focus_flight(request: FocusFlightRequest, *, context, artifact_store, run_id: str):
    from msplatform.applications.oa_focus_flight import fly_focus

    return fly_focus(request, context=context, artifact_store=artifact_store, run_id=run_id)


@dataclass(frozen=True)
class FocusAdjustmentRequest:
    pa_build_manifest: Mapping
    runtime_controller: Path
    campaign: Mapping
    release_spec: Mapping
    initial_flight_manifest: Mapping
    maximum_trials: int = 7


def calculate_focus_adjustment(request: FocusAdjustmentRequest, *, context, artifact_store, run_id: str, trial_run_prefix: str | None = None):
    from msplatform.applications.oa_focus_adjustment import adjust_focus

    return adjust_focus(request, context=context, artifact_store=artifact_store, run_id=run_id, trial_run_prefix=trial_run_prefix)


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


def calculate_focus_field_contrast(request: FocusFieldContrastRequest, *, context, artifact_store, run_id: str,
                                   contrast_run_prefix: str | None = None):
    from msplatform.applications.oa_focus_field_contrast import contrast_focus_fields

    return contrast_focus_fields(request, context=context, artifact_store=artifact_store, run_id=run_id,
                                 contrast_run_prefix=contrast_run_prefix)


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


def calculate_focus_controller(request: FocusControllerRequest, *, context, artifact_store, run_id: str,
                               committed_new_bytes: int | None = None):
    from msplatform.applications.oa_focus_controller import build_focus_controller

    return build_focus_controller(request,context=context,artifact_store=artifact_store,run_id=run_id,
                                  committed_new_bytes=committed_new_bytes)


@dataclass(frozen=True)
class FocusMrHandoffRequest:
    pa_build_manifest: Mapping
    runtime_controller: Path
    campaign: Mapping
    release_spec: Mapping
    accepted_flight_manifest: Mapping


def calculate_focus_mr_handoff(request: FocusMrHandoffRequest, *, context, artifact_store, run_id: str):
    from msplatform.applications.oa_focus_handoff import publish_focus_handoff

    return publish_focus_handoff(request,context=context,artifact_store=artifact_store,run_id=run_id)
