"""Validated assembly construction from explicit compositions and provider objects."""
from __future__ import annotations

import copy
from collections.abc import Mapping

from msplatform.contracts.machine_contracts import ContractError, validate_schema
from msplatform.components.model import ResolvedComponent
from msplatform.components.catalog import _from_provider
from .model import Assembly
from .resolve_assembly import compile_assembly_layout


def assemble(composition: Mapping[str, object], components: Mapping[str, ResolvedComponent], *,
             local_scope: Mapping[str, object] | None = None) -> Assembly:
    """Compile the explicit parent composition through the canonical assembly validator."""
    if not components or any(not isinstance(value, ResolvedComponent) for value in components.values()):
        raise ContractError("assembly components must be resolved provider objects")
    validate_schema(dict(composition), "assembly_composition_authoring.schema.json")
    for value in components.values():
        _from_provider(value.provider_id, value.resolved_design, value.assembly_interface,
                       source_design=value.source_design)
    interfaces = {name: copy.deepcopy(dict(value.assembly_interface)) for name, value in components.items()}
    plan = compile_assembly_layout(copy.deepcopy(dict(composition)), interfaces, local_scope=copy.deepcopy(local_scope))
    return Assembly(plan, components)
