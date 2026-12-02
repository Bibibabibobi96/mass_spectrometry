"""Pure rebuild-effect coverage for explicit OA consumer declarations."""
from __future__ import annotations

def verify_routing_coverage(consumer_contract: dict, variable_catalog: dict) -> None:
    if consumer_contract.get("role") != "oa_tof_candidate_consumer_contract":
        raise ValueError("unsupported candidate consumer contract")
    consumers = set(consumer_contract.get("consumers", {}))
    routed_effects = {"comsol", "simion", "cad"}
    missing = []
    for variable in variable_catalog.get("variables", []):
        for effect in set(variable.get("rebuild_effects", [])) & routed_effects:
            if effect not in consumers:
                missing.append(f"{variable['variable_id']}:{effect}")
    if missing:
        raise ValueError("candidate consumer routing is incomplete: " + ", ".join(sorted(missing)))
