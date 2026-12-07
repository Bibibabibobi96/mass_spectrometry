"""Complete assembly data with independent views and no execution state."""
from __future__ import annotations

import copy
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from msplatform.contracts.machine_contracts import ContractError, validate_composition_plan_contract, validate_schema
from msplatform.components.model import ResolvedComponent
from msplatform.components.catalog import _from_provider
from .resolve_assembly import compile_assembly_layout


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
        interfaces = _validated_interfaces(components)
        plan = copy.deepcopy(dict(composition_plan))
        validate_composition_plan_contract(plan)
        canonical = compile_assembly_layout(plan["composition"], interfaces, local_scope=plan.get("local_scope"))
        if plan != canonical:
            raise ContractError("assembly layout differs from its complete component designs")
        object.__setattr__(self, "_composition_plan", plan)
        object.__setattr__(self, "_components", copy.deepcopy(dict(components)))

    @classmethod
    def _from_composition(cls, composition, components, *, local_scope=None):
        """Construct from authors only; the compiler validates the resulting plan."""
        if not components or any(not isinstance(value, ResolvedComponent) for value in components.values()):
            raise ContractError("assembly components must be resolved provider objects")
        composition = dict(composition)
        validate_schema(composition, "assembly_composition_authoring.schema.json")
        interfaces = _validated_interfaces(components)
        plan = compile_assembly_layout(copy.deepcopy(composition), interfaces, local_scope=copy.deepcopy(local_scope))
        result = cls.__new__(cls)
        object.__setattr__(result, "_composition_plan", plan)
        object.__setattr__(result, "_components", copy.deepcopy(dict(components)))
        return result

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


def _validated_interfaces(components: Mapping[str, ResolvedComponent]) -> dict[str, dict]:
    interfaces = {}
    for name, value in components.items():
        interface = value.assembly_interface
        _from_provider(value.provider_id, value.resolved_design, interface, source_design=value.source_design)
        interfaces[name] = interface
    return interfaces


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
