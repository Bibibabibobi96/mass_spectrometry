"""Calculate an explicit dual-cone gas field through the existing native owner."""
from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path

from msplatform.io.manifest_records import verify_record

PROJECT = "dual_cone_tandem_quadrupole"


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


def compiled_gas_flow_paths(path: Path) -> tuple[Path, Path, Path, Path, Path]:
    """Consume the five actually frozen scientific members of a compiled profile."""
    document = json.loads(path.read_text(encoding="utf-8-sig"))
    if document.get("role") != "compiled_execution_inputs" or document.get("project_id") != PROJECT:
        raise ValueError("Compiled gas-flow input identity differs")
    root = Path(document["root"]).resolve(strict=True)
    paths = []
    for name in ("geometry_baseline", "resolved_geometry", "gas_flow_science", "comsol_solver_numerics", "gas_environment"):
        members = [member for member in document["files"] if member["name"] == name]
        if len(members) != 1:
            raise ValueError("Compiled gas-flow input is missing or ambiguous: " + name)
        member = members[0]
        target = (root / member["relative_path"]).resolve(strict=True)
        if not target.is_relative_to(root):
            raise ValueError("Compiled gas-flow input escapes its frozen root")
        verify_record(name, dict(path=str(target), exists=True, bytes=member["bytes"], sha256=member["sha256"]))
        paths.append(target)
    return tuple(paths)
