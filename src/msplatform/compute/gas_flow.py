"""Calculate an explicit dual-cone gas field through the existing native owner."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


@dataclass(frozen=True)
class GasFlowRequest:
    """The five selected scientific paths; deployment remains an execution option."""

    baseline_path: Path
    geometry_path: Path
    science_path: Path
    numerics_path: Path
    environment_path: Path


def calculate_gas_flow(request: GasFlowRequest, *, context, resume=None, run_id=None, artifact_store=None):
    """Resolve/freeze the selected paths in the same protected COMSOL operation."""
    from msplatform.applications.comsol_gas_flow import solve_axisymmetric_gas_flow

    return solve_axisymmetric_gas_flow(
        request.baseline_path, request.geometry_path, request.science_path,
        request.numerics_path, request.environment_path, context=context,
        resume=resume, run_id=run_id, artifact_store=artifact_store,
    )
