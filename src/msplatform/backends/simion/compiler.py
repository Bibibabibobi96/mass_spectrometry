"""Compile scientific assembly content into SIMION GEM specifications only."""
from __future__ import annotations

from msplatform.adapters.simion import model_types
from typing import Any, Mapping







def compile_geometry(assembly: Mapping[str, Any], *, numerics: Mapping[str, Any]) -> model_types.CompiledSimionGeometry:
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
