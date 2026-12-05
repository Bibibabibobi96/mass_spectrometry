"""Complete assembly data with independent views and no execution state."""
from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from msplatform.contracts.machine_contracts import ContractError
from msplatform.components.model import ResolvedComponent
from msplatform.components.catalog import _from_provider
from .resolve_assembly import compile_assembly_layout
from msplatform.contracts.machine_contracts import validate_composition_plan_contract


@dataclass(frozen=True, init=False)
class Assembly:
    """The complete canonical parent plan plus the corresponding provider designs."""

    _composition_plan: dict[str, Any]
    _components: dict[str, ResolvedComponent]

    def __init__(self, composition_plan: Mapping[str, Any], components: Mapping[str, ResolvedComponent]):
        if not isinstance(composition_plan, Mapping) or not components:
            raise ContractError("assembly requires a parent plan and complete resolved components")
        if any(not isinstance(value, ResolvedComponent) for value in components.values()):
            raise ContractError("assembly requires complete resolved component objects")
        for value in components.values():
            _from_provider(value.provider_id, value.resolved_design, value.assembly_interface,
                           source_design=value.source_design)
        plan = copy.deepcopy(dict(composition_plan))
        validate_composition_plan_contract(plan)
        interfaces = {name: value.assembly_interface for name, value in components.items()}
        canonical = compile_assembly_layout(plan["composition"], interfaces, local_scope=plan.get("local_scope"))
        if plan != canonical:
            raise ContractError("assembly layout differs from its complete component designs")
        object.__setattr__(self, "_composition_plan", plan)
        object.__setattr__(self, "_components", copy.deepcopy(dict(components)))

    @property
    def composition_plan(self) -> dict[str, Any]:
        return copy.deepcopy(self._composition_plan)

    @property
    def components(self) -> dict[str, ResolvedComponent]:
        return copy.deepcopy(self._components)

    @property
    def components_resolved(self) -> dict[str, dict[str, Any]]:
        return {name: value.resolved_design for name, value in self._components.items()}

    @property
    def components_source(self) -> dict[str, dict[str, Any]]:
        return {name: value.source_design for name, value in self._components.items()}


def require_current_composition(geometry: Mapping[str, Any]) -> None:
    """Reject retired composite geometry at the current computation boundary."""
    plan = geometry.get('composition_plan')
    if plan is None:
        plan = geometry.get('source_snapshot', {}).get('composition_plan', {})
    selected = plan.get('scope', {}).get('instance_ids', [])
    interfaces = plan.get('components', {})
    # Frozen plans called this field project_id. Read it only to reject
    # legacy execution; do not normalize or promote it to a new plan.
    if any('single_reflection_oa_tof_mass_analyzer' in
           (interfaces.get(name, {}).get('component_id'), interfaces.get(name, {}).get('project_id'))
           for name in selected):
        raise ContractError('legacy composite OA–TOF is historical read-only; use independent OA + single_reflection_tof')
