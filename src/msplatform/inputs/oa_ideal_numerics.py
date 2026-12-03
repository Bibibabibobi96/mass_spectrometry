"""Author inputs shared by the OA–TOF ideal field calculations."""
from __future__ import annotations

from collections.abc import Mapping

from msplatform.assembly.models.oa_tof.three_zone_numerics import ThreeZoneNumerics
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import AffineSource
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import (
    InnerSolution, PhysicsGateLimits, ReflectronGeometry,
)
from msplatform.contracts.machine_contracts import validate_schema


SCHEMA = "oa_ideal_numerics.schema.json"
BENCHMARK_SCHEMA = "oa_two_zone_benchmark_input.schema.json"


def parse_ideal_numerics(document: Mapping, *, require_three_zone: bool = True) -> ThreeZoneNumerics:
    """Resolve one explicit physical model for response, search and confirmation."""
    if type(document.get("schema_version")) is not int:
        raise ValueError("OA ideal model schema_version must be an integer")
    validate_schema(document, SCHEMA if require_three_zone else BENCHMARK_SCHEMA)
    source = dict(document["source"])
    source.pop("charge_sign")
    domain = document["domain"]
    branch = document.get("branch_reference")
    inner = None
    if branch is not None:
        inner = InnerSolution(**branch["inner"])
    if not require_three_zone:
        domain = {"d1_mm": domain["zone1_length_mm"], "l23_mm": domain["downstream_length_mm"],
                  "delta_v1_v": domain["zone1_voltage_drop_v"]}
    return ThreeZoneNumerics(
        source=AffineSource.from_velocity(**source),
        reflectron=ReflectronGeometry(**document["reflectron"]),
        mass_to_charge_th=float(source["mass_to_charge_th"]),
        nominal_energy_per_charge_v=float(document["nominal_energy_per_charge_v"]),
        physics_limits=PhysicsGateLimits(**document["physics_limits"]),
        root_policy=document["root_search"], scientific_gates=document["numerical_limits"],
        sampling_policy=document["sampling"], theory_domain=domain, ranking_policy=document["ranking"],
        branch_reference_id=None if branch is None else branch["reference_id"], branch_reference_inner=inner,
    )


def require_matching_benchmark(numerics: Mapping, benchmark: Mapping) -> None:
    """Compare only the physical and numerical facts shared with a two-zone evaluation."""
    groups = ("source", "reflectron", "nominal_energy_per_charge_v", "physics_limits")
    if any(numerics[name] != benchmark[name] for name in groups):
        raise ValueError("OA ideal model and two-zone benchmark have different physical inputs")
    for group in ("numerical_limits", "root_search", "sampling", "ranking"):
        selected = dict(numerics[group])
        if group == "root_search":
            selected["scaled_bounds"] = {key: selected["scaled_bounds"][key] for key in ("u", "f")}
            selected["post_root_composite_audit"] = {
                key: selected["post_root_composite_audit"][key]
                for key in benchmark[group]["post_root_composite_audit"]
            }
        if any(selected.get(name) != value for name, value in benchmark[group].items()):
            raise ValueError(f"OA ideal model and two-zone benchmark differ in {group}")
