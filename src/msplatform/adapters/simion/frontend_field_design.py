"""Translate admitted split workpoints into native domains, samples and convergence."""
from __future__ import annotations
import math
from msplatform.adapters.simion.field_validation import require_split_field_facts


def prepare_split_field_design(geometry: dict, *, field_facts, frontend_domains: dict) -> dict:
    """Render the same native field design without provider/physical admission."""
    facts = require_split_field_facts(geometry, field_facts)
    state = facts["workpoints"]
    kinds_by_member = facts["member_kinds"]
    pulse_required = any(point["kind"] == "pulse_delta" for point in state["working_points"])
    kinds = list(dict.fromkeys(point["kind"] for point in state["working_points"]))
    names = ["parent", *(["entrance_refinement"] if "entrance_refinement" in geometry["numerical_domains"] else [])]
    if set(frontend_domains) != set(names) or set(geometry["numerical_domains"]) != set(names):
        raise ValueError("split field design requires its compiled parent and optional fixed entrance domain")
    domains = []
    for name in names:
        numerical = geometry["numerical_domains"][name]
        author = frontend_domains[name]
        for key, actual in (("cell_mm_xyz", numerical["cell_mm_xyz"]), ("pa_bounds_mm", numerical["bounds_mm"])):
            if key in author and author[key] != actual:
                raise ValueError("split field numerical inputs differ from compiled domain: " + name)
        if name == "entrance_refinement" and "guard_cells" in author and author["guard_cells"] != numerical["guard_cells"]:
            raise ValueError("split field guard cells differ from compiled domain")
        convergence = author["refine_convergence_v"]
        if (not isinstance(convergence, dict) or not set(kinds) <= set(convergence)
                or set(convergence) - set(kinds) - ({"pulse_delta"} if not pulse_required else set())
                or any(type(value) not in (int, float) or not math.isfinite(value) or value <= 0 for value in convergence.values())):
            raise ValueError("split domain convergence must cover the actual working fields: " + name)
        samples = []
        for row in geometry["raw_physical_samples"][name]:
            if "electrode_id" not in row:
                continue
            kind = "physical_solid" if ":" in row["label"] else kinds_by_member[row["label"]]
            samples.append(dict(label=row["label"], kind=kind, electrode_id=row["electrode_id"], gu=row["gu"]))
        domain = dict(domain_id=name, **numerical,
            boundary_policy="parent_dirichlet" if name == "entrance_refinement" else "native_zero_neumann",
            physical_samples=samples, refine_convergence_v={kind: convergence[kind] for kind in kinds})
        if name == "entrance_refinement":
            domain["parent_domain_id"] = "parent"
        domains.append(domain)
    result = dict(schema_version=3, role="frontend_native_field_design", scope=state["scope"],
        domains=domains, surface="none", working_points=state["working_points"],
        accelerator_voltage_states=state["accelerator_voltage_states"])
    if "rf_reference_voltage_v" in state:
        result["rf_reference_voltage_v"] = state["rf_reference_voltage_v"]
    return result
