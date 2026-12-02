"""Direct solver-free OA design compilation from explicit scientific inputs."""
from __future__ import annotations

from dataclasses import dataclass
from hashlib import sha256
from typing import Any

from msplatform.components.single_reflection_oa_tof.design_compilation import compile_design_overrides
from msplatform.backends.simion.tof_geometry import resolve_oatof_contract_documents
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
