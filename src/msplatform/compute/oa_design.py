"""Direct solver-free OA design compilation from explicit scientific inputs."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import Any

from msplatform.components.single_reflection_oa_tof.design_compilation import compile_design_overrides
from msplatform.applications.oa_design import resolve_oatof_contract_documents
from msplatform.components.single_reflection_oa_tof.geometry_contract import serialized


@dataclass(frozen=True)
class OaDesignRequest:
    """Catalog overrides, physical reference, and explicitly selected numerical inputs.

    This is a calculation request, independent of proposal approval, campaign,
    native execution and artifact publication. Identities bind the caller's
    explicit resolved input documents using the existing geometry contract.
    """

    baseline: dict[str, Any]
    catalog: dict[str, Any]
    overrides: list[dict[str, Any]]
    mode: dict[str, Any]
    numerics: dict[str, Any]
    input_identity: dict[str, str] | None = None


@dataclass(frozen=True)
class OaDesignProduct:
    """Compiled physical design and resolved geometry; no validation qualification."""

    baseline: dict[str, Any]
    resolved_geometry: dict[str, Any]
    changes: dict[str, Any]


def compile_oa_design(request: OaDesignRequest) -> OaDesignProduct:
    """Compile design dependencies then resolve geometry, with no solver or writes."""
    baseline, changes = compile_design_overrides(
        request.baseline, request.overrides, catalog=request.catalog)
    identity = {
        "baseline": "compute_input:oa_design_baseline",
        "mode": "compute_input:oa_design_mode",
        "solver_numerics": "compute_input:oa_design_solver_numerics",
        "mode_sha256": sha256(serialized(request.mode).encode("utf-8")).hexdigest().upper(),
        "solver_numerics_sha256": sha256(serialized(request.numerics).encode("utf-8")).hexdigest().upper(),
        **(request.input_identity or {}),
        "baseline_sha256": sha256(serialized(baseline).encode("utf-8")).hexdigest().upper(),
    }
    resolved = resolve_oatof_contract_documents(
        baseline, request.mode, request.numerics, input_identity=identity)
    return OaDesignProduct(baseline, resolved, changes)



def prepare_oa_ion11_source(
    *, source_path: Path, particle_count: int, mass_amu: float, charge: int,
    energy_mean_ev: float, energy_std_ev: float, half_width_xyz_mm: tuple[float, float, float],
    center_xyz_mm: tuple[float, float, float], seed: int,
    allow_nonstandard_diagnostic_count: bool = False, validate_existing: bool = False,
    validation_report: Path | None = None,
) -> dict[str, Any]:
    """Admit an explicit standalone OA source generation or read-only validation."""
    from msplatform.applications.oa_design import publish_standalone_oa_ion11_source

    if particle_count not in (100, 1000) and not allow_nonstandard_diagnostic_count:
        raise ValueError("Standard particle count must be N=100 or N=1000; use the explicit diagnostic override otherwise")
    if validate_existing and validation_report is None:
        raise ValueError("--validate-existing requires --validation-report")
    if not validate_existing and validation_report is not None:
        raise ValueError("--validation-report requires --validate-existing")
    parameters = dict(source_path=source_path, particle_count=particle_count, mass_amu=mass_amu,
        charge=charge, energy_mean_ev=energy_mean_ev, energy_std_ev=energy_std_ev,
        half_width_xyz_mm=half_width_xyz_mm, center_xyz_mm=center_xyz_mm, seed=seed)
    return publish_standalone_oa_ion11_source(parameters, validation_report=validation_report)
