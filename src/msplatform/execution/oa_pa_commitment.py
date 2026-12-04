"""Account for shared SIMION PA publication and each private OA runtime."""
from __future__ import annotations

from typing import Any, Iterable, Mapping

ROLE = "oatof_simion_component_pa_plan"


def sum_component_commitments(plans: Iterable[Mapping[str, Any]]) -> int:
    """Reserve shared cached construction once, every private runtime separately."""
    total, seen = 0, set()
    for plan in plans:
        if plan.get("role") != ROLE or plan.get("schema_version") != 1:
            raise ValueError("component capacity plan role differs")
        total += int(plan["evidence_allowance_bytes"])
        for item in plan["components"]:
            sizes = item["bytes"]
            if any(type(value) is not int or value < 0 for value in sizes.values()):
                raise ValueError("component capacity plan contains invalid bytes")
            total += sizes["private_runtime"]
            if item["cacheable"] and item["cache_key"] not in seen:
                total += sizes["native_staging"] + sizes["publication_and_parity"]
                seen.add(item["cache_key"])
    return total
