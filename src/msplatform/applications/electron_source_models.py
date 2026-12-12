"""Resolve authored electron source inputs before unsolved COMSOL model builds."""
from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from msplatform.adapters.comsol import ei_model, model_execution, wehnelt_model
from msplatform.components.apertured_tube_electron_impact_ion_source.resolve_contract import resolve_ei_build_request
from msplatform.components.transverse_helical_filament_wehnelt_electron_gun.build_request import (
    resolve_wehnelt_build_request,
)
from msplatform.execution.context import ExecutionContext
from msplatform.results.artifacts import OpenedArtifact


def build_ei_model(baseline: Mapping[str, Any], modes: Mapping[str, Any], *, mode_id: str,
                   context: ExecutionContext, evidence_particle_count: int | None = None,
                   artifact_store=None) -> OpenedArtifact:
    """Save and independently reopen the unsolved EI model."""
    resolved = resolve_ei_build_request(
        baseline, modes, mode_id=mode_id, evidence_particle_count=evidence_particle_count)
    return model_execution.build_unsolved_model(resolved, baseline, modes, action_name="build_ei_model",
        spec=ei_model.NATIVE_MODEL, context=context, artifact_store=artifact_store)


def build_wehnelt_model(baseline: Mapping[str, Any], modes: Mapping[str, Any], *, mode_id: str,
                        evidence_particle_count: int, context: ExecutionContext, artifact_store=None) -> OpenedArtifact:
    """Build and independently reopen the unsolved three-stage Wehnelt model."""
    resolved = resolve_wehnelt_build_request(
        baseline, modes, mode_id=mode_id, evidence_particle_count=evidence_particle_count)
    return model_execution.build_unsolved_model(resolved, baseline, modes, action_name="build_wehnelt_model",
        spec=wehnelt_model.NATIVE_MODEL, context=context, artifact_store=artifact_store)
