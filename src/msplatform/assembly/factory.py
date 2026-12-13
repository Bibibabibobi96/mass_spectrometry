"""Validated assembly construction from explicit compositions and provider objects."""
from __future__ import annotations

from collections.abc import Mapping

from msplatform.components.model import ResolvedComponent
from .connection import validate_selected_geometry_connections
from .model import Assembly
from .resolve_assembly import _project_assembly_geometry_members


def assemble(composition: Mapping[str, object], components: Mapping[str, ResolvedComponent], *,
             local_scope: Mapping[str, object] | None = None) -> Assembly:
    """Compile the explicit parent composition through the canonical assembly validator."""
    return Assembly._from_composition(composition, components, local_scope=local_scope)


def assembly_geometry_members(assembly: Mapping[str, object]) -> tuple[dict, ...]:
    """Admit named connection mechanics after canonical snapshot projection."""
    members, poses = _project_assembly_geometry_members(assembly)
    plan = assembly['composition_plan']
    validate_selected_geometry_connections(plan, assembly['components_resolved'],
                                           assembly['components_source'], poses)
    return members
