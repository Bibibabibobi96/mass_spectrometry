"""Compile scientific assembly content into SIMION GEM specifications only."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Mapping




@dataclass(frozen=True)
class CompiledSimionGeometry:
    """One pure compile result; specifications do not imply built PA assets.

    Downstream templates retain the provider's original GEM preprocessing;
    ``template_variables`` is the complete corresponding ``_G.var`` value.
    Only an explicit execution call may materialize or run these inputs.
    """

    frontend_gems: dict[str, str]
    frontend_geometry: dict[str, Any]
    downstream_specs: tuple[dict[str, Any], ...]
    provider_content_identities: dict[str, dict[str, str]]
    components_resolved: dict[str, dict[str, Any]]


def compile_geometry(assembly: Mapping[str, Any], *, numerics: Mapping[str, Any]) -> CompiledSimionGeometry:
    """Compile frontend plus all three TOF downstream GEM specifications.

    Assembly supplies only ``composition_plan`` and ``components_resolved``.
    Backend numerics supplies ``frontend_domains``, ``geometry_build`` and
    ``detector_marker``. Optional ``electrode_group_native_ids`` is an expert
    backend override; otherwise stable sequential native slots are allocated.
    No source, path, receipt, workspace, process or execution context is used.
    """
    if isinstance(assembly, Mapping) and isinstance(assembly.get("composition_plan"), Mapping) and assembly["composition_plan"].get("schema_version") == 6:
        from .split_compiler import compile_split_geometry
        return compile_split_geometry(assembly, numerics=numerics)
    raise ValueError('current geometry compilation requires independent OA + TOF composition plan6; plan5 is historical read-only')
