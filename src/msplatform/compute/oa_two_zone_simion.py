"""Request one independent managed two-zone OA SIMION N100/Q8 evaluation."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


@dataclass(frozen=True)
class OaTwoZoneSimionEvaluationRequest:
    """Existing exact materials; this operation builds its own protected runtime.

    File records preserve original byte authority, including the resolved
    contract's baseline hash. No prior run plan or mutable runtime is accepted.
    """

    resolved_contract: Mapping[str, Any]
    baseline: Mapping[str, Any]
    source_ion: Mapping[str, Any]
    source_validation: Mapping[str, Any]
    template_iob: Mapping[str, Any]
    template_con: Mapping[str, Any]
    template_registration: Mapping[str, Any]
    particle_seed: int
    pa_producer_handoffs: tuple[tuple[Path, Path], ...] = ()
    handoff_artifact_root: Path | None = None


def evaluate_two_zone_simion(request: OaTwoZoneSimionEvaluationRequest, *, context, artifact_store=None):
    """Use the sole managed application; no aggregate preparation is required."""
    if type(request) is not OaTwoZoneSimionEvaluationRequest:
        raise TypeError("expected OaTwoZoneSimionEvaluationRequest")
    from msplatform.applications.oa_two_zone_simion import evaluate_two_zone_simion as evaluate
    return evaluate(request, context=context, artifact_store=artifact_store)
