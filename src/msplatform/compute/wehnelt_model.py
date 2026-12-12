"""Calculate an explicit Wehnelt unsolved model through the existing native owner."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping


PROJECT_ID = "transverse_helical_filament_wehnelt_electron_gun"
BUILD_ONLY_MODE = "build_only_smoke"


@dataclass(frozen=True)
class WehneltBuildRequest:
    """Explicit author science, numerical mode and unsolved electron inlet count."""

    baseline: Mapping[str, Any]
    modes: Mapping[str, Any]
    mode_id: str
    evidence_particle_count: int

    @classmethod
    def from_files(cls, baseline: Path, modes: Path, *, evidence_particle_count: int) -> WehneltBuildRequest:
        """Admit an explicit build-only author request before deployment setup."""
        from msplatform.components.transverse_helical_filament_wehnelt_electron_gun import build_request
        from msplatform.contracts.machine_contracts import ContractError
        from msplatform.io.strict_json import load_json_object

        request = cls(
            load_json_object(baseline, error_type=ContractError),
            load_json_object(modes, error_type=ContractError),
            BUILD_ONLY_MODE,
            evidence_particle_count,
        )
        build_request.resolve_wehnelt_build_request(
            request.baseline,
            request.modes,
            mode_id=request.mode_id,
            evidence_particle_count=request.evidence_particle_count,
        )
        return request


def calculate_wehnelt_model(request: WehneltBuildRequest, *, context, artifact_store=None):
    """Retain the technical builder's canonical validation and protected Store."""
    from msplatform.applications.electron_source_models import build_wehnelt_model

    return build_wehnelt_model(request.baseline, request.modes, mode_id=request.mode_id,
        evidence_particle_count=request.evidence_particle_count, context=context, artifact_store=artifact_store)
