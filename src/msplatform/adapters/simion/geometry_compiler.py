"""Compile scientific assembly content into SIMION GEM specifications only."""
from __future__ import annotations

import copy
from dataclasses import replace
from typing import Any, Mapping

from msplatform.assembly.model import Assembly, require_current_composition
from msplatform.contracts.machine_contracts import ContractError

from .model_types import CompiledSimionGeometry
from msplatform.contracts.split_geometry import SplitGeometryFacts


def compile_geometry(assembly: SplitGeometryFacts, *, numerics: Mapping[str, Any]) -> CompiledSimionGeometry:
    """Compile frontend plus all three TOF downstream GEM specifications.

    The upstream Assembly admission supplies immutable resolved physical facts.
    Backend numerics supplies ``frontend_domains``, ``geometry_build`` and
    ``detector_marker``. Optional ``electrode_group_native_ids`` is an expert
    backend override; otherwise stable sequential native slots are allocated.
    No source, path, receipt, workspace, process or execution context is used.
    """
    if not isinstance(assembly, SplitGeometryFacts):
        raise ValueError('split geometry compilation requires upstream admitted physical facts')
    from msplatform.adapters.simion.split_compiler import compile_split_geometry
    return compile_split_geometry(assembly, numerics=numerics)



def compile_assembly_geometry(assembly: Assembly, *, numerics: Mapping[str, Any], split_facts: SplitGeometryFacts | None = None) -> CompiledSimionGeometry:
    """Compile native geometry specifications only; no source, writes, solve or Fly."""
    if not isinstance(assembly, Assembly):
        raise ContractError("SIMION geometry compilation requires an explicitly assembled design")
    require_current_composition({'composition_plan': assembly.composition_plan})
    if isinstance(numerics, Mapping) and numerics.get("representation") == "neutral_multi_domain_collision":
        from msplatform.adapters.simion.generic_geometry import compile_generic_multi_domain_geometry
        return compile_generic_multi_domain_geometry(assembly, numerics=numerics)
    if isinstance(numerics, Mapping) and numerics.get("representation") == "neutral_world_collision":
        from msplatform.adapters.simion.generic_geometry import compile_generic_collision_geometry
        return compile_generic_collision_geometry(assembly, numerics=numerics)
    plan = assembly.composition_plan
    selected = plan["scope"]["instance_ids"]
    projects = [plan["components"][name]["component_id"] for name in selected]
    if len(projects) == 2 and set(projects) == {"rf_multipole_ion_optics", "ion_processor"}:
        from msplatform.adapters.simion.ip_compiler import compile_ip_assembly_geometry
        return compile_ip_assembly_geometry(assembly, numerics=copy.deepcopy(dict(numerics)))
    if len(projects) == 2 and set(projects) == {"rf_multipole_ion_optics", "orthogonal_accelerator"}:
        from msplatform.adapters.simion.rf_oa_compiler import compile_rf_oa_geometry
        return compile_rf_oa_geometry(assembly, numerics=copy.deepcopy(dict(numerics)))
    if len(projects) == 2 and set(projects) == {"orthogonal_accelerator", "multi_reflection_tof"}:
        from msplatform.adapters.simion.mr_compiler import compile_complete_mr_geometry
        return compile_complete_mr_geometry(assembly, numerics=copy.deepcopy(dict(numerics)))
    if (len(projects) in (2, 3) and set(projects) in (
            {"ion_processor", "multi_reflection_tof"},
            {"rf_multipole_ion_optics", "ion_processor", "multi_reflection_tof"})):
        from msplatform.adapters.simion.mr_compiler import compile_complete_mr_geometry
        return compile_complete_mr_geometry(assembly, numerics=copy.deepcopy(dict(numerics)))
    if selected and all(plan["components"][name]["component_id"] == "rf_multipole_ion_optics" for name in selected):
        from msplatform.adapters.simion.rf_compiler import compile_independent_multipoles
        return compile_independent_multipoles(
            dict(composition_plan=plan, components_resolved=assembly.components_resolved),
            numerics=copy.deepcopy(dict(numerics)),
        )
    if selected and all(plan["components"][name]["component_id"] == "orthogonal_accelerator" for name in selected):
        from msplatform.adapters.simion.oa_compiler import compile_independent_accelerators
        return compile_independent_accelerators(
            dict(composition_plan=plan, components_resolved={name:assembly.components_resolved[name] for name in selected}),
            numerics=copy.deepcopy(dict(numerics)))
    if not isinstance(split_facts, SplitGeometryFacts):
        raise ValueError("split assembly compilation requires explicit admitted physical facts")
    facts = split_facts.document
    if facts['plan'] != plan or facts['components'] != {name:assembly.components_resolved[name] for name in selected}:
        raise ValueError("split admitted facts differ from the selected Assembly")
    compiled = compile_geometry(split_facts, numerics=copy.deepcopy(dict(numerics)))
    return replace(compiled, components_resolved=assembly.components_resolved)
