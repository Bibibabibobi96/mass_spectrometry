"""Pure rebuild-effect coverage for explicit OA consumer declarations."""
from __future__ import annotations

def verify_routing_coverage(consumer_contract: dict, variable_catalog: dict) -> None:
    if (type(consumer_contract.get("schema_version")) is not int or consumer_contract["schema_version"]!=2
            or consumer_contract.get("role")!="oa_tof_two_zone_consumer_routing"
            or consumer_contract.get("project_id")!="single_reflection_oa_tof_mass_analyzer"
            or consumer_contract.get("coverage_semantics")!="static_input_routing_only"):
        raise ValueError("unsupported OA two-zone consumer routing")
    consumers = set(consumer_contract.get("consumers", {}))
    routed_effects = {"comsol", "simion"}
    if consumers - routed_effects:
        raise ValueError("OA two-zone consumer routing only accepts scientific consumers")
    missing = []
    for variable in variable_catalog.get("variables", []):
        for effect in set(variable.get("rebuild_effects", [])) & routed_effects:
            if effect not in consumers:
                missing.append(f"{variable['variable_id']}:{effect}")
    if missing:
        raise ValueError("OA two-zone consumer routing is incomplete: " + ", ".join(sorted(missing)))
