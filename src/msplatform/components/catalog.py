"""Registered provider dispatch and cross-object component validation."""
from __future__ import annotations

import copy
from collections.abc import Mapping
from typing import Any

from msplatform.contracts.machine_contracts import ContractError, validate_schema
from .model import ResolvedComponent
from .registry import provider_descriptor


def _from_provider(provider: str, resolved: Mapping[str, Any], interface: Mapping[str, Any],
                   *, source_design: Mapping[str, Any]) -> ResolvedComponent:
    """Revalidate a complete provider object against its source and interface."""
    descriptor = provider_descriptor(provider)
    if not isinstance(resolved, Mapping) or not isinstance(interface, Mapping) or not isinstance(source_design, Mapping):
        raise ContractError('provider design, interface and source must be mappings')
    design = copy.deepcopy(dict(resolved))
    canonical = copy.deepcopy(dict(interface))
    source = copy.deepcopy(dict(source_design))
    validate_schema(canonical, "component_geometry_interface_v5.schema.json")
    if canonical.get('component_id') != descriptor.component_id:
        raise ContractError('registered provider component identity differs from its interface')
    before = copy.deepcopy((source, design, canonical))
    descriptor.validate(source, design, canonical)
    if (source, design, canonical) != before:
        raise ContractError('provider validation mutated its input authorities')
    return ResolvedComponent(provider, design, canonical, source_design=source)


def resolve_component(request: Mapping[str, Any]) -> ResolvedComponent:
    """Resolve one explicitly registered provider without execution or discovery."""
    required = {'provider_id', 'design'}
    if not isinstance(request, Mapping) or not required <= request.keys() or set(request)-required-{'geometry_profile_id'}:
        raise ContractError('component request requires provider_id and design; only geometry_profile_id is optional')
    descriptor = provider_descriptor(request['provider_id'])
    source = copy.deepcopy(request['design'])
    before = copy.deepcopy(source)
    design, interface = descriptor.resolve(source, request.get('geometry_profile_id'))
    if source != before:
        raise ContractError('provider resolver mutated its source authority')
    return _from_provider(descriptor.provider_id, design, interface, source_design=source)


def resolved_multipole_connection_facts(design: Mapping[str, Any], interface: Mapping[str, Any], *,
                                        sides: tuple[str, ...]) -> dict:
    """Project one multipole's local geometry and requested contact faces."""
    from msplatform.components.rf_multipole.assembly_interface import build_assembly_interface
    from msplatform.components.rf_multipole.drive import scientific_multipole_drive
    from msplatform.components.rf_multipole.electrode_topology import build_electrode_topology
    from msplatform.components.rf_multipole.face_sections import local_face_conductor_sections
    from msplatform.components.rf_multipole.geometry_members import conservative_local_bounds

    if build_assembly_interface(design, geometry_profile_id=interface["geometry_profile_id"]) != interface:
        raise ValueError("RF resolved provider differs from its interface")
    return dict(topology=build_electrode_topology(design), bounds=conservative_local_bounds(design),
                drive=scientific_multipole_drive(design),
                faces={side: local_face_conductor_sections(design, side=side) for side in sides})


def downstream_detector_active_face(design: Mapping[str, Any]) -> dict:
    """Return the provider's authored detector face in its component frame."""
    from msplatform.components.single_reflection_tof.geometry import resolve_downstream_geometry

    resolved = resolve_downstream_geometry(design['geometry_mm'], design['coordinate_convention'],
                                           design['rings'], design['electrodes_v'])
    return resolved['detector_active_face']
