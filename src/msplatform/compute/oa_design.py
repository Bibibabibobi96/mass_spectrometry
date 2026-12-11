"""Direct solver-free OA design compilation from explicit scientific inputs."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from msplatform.applications.oa_design import compile_oa_design_documents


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
    return OaDesignProduct(*compile_oa_design_documents(
        request.baseline, request.catalog, request.overrides, request.mode, request.numerics,
        input_identity=request.input_identity))
