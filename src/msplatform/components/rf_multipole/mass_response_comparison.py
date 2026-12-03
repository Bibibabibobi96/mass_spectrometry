"""Scientific L0/L1/COMSOL/SIMION mass-response decisions on decoded observations."""
from __future__ import annotations
from typing import Any
from msplatform.analysis.mass_response import prepare_response_analysis
from msplatform.components.rf_multipole.mass_filter_reference import theory_masses

def evaluate_response_comparison(
    responses: dict[str, dict[float, dict[str, Any]]], baseline: dict, mode: dict,
    source_metrics: dict[str, dict[str, Any]], comsol_source_particles: int,
    simion_source_particles: int,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Build the diagnostic comparison and its comparison-owned decision."""
    if (
        mode.get("schema_version") != 3
        or mode.get("mode") != "mass_filter_reference"
    ):
        raise ValueError("mass-response comparison mode identity differs")
    failed_sources = [
        name
        for name, document in source_metrics.items()
        if document["status"] != "PASS"
    ]
    if failed_sources:
        raise ValueError(
            "source functional metrics failed: "
            + ", ".join(sorted(failed_sources))
        )
    expected = [
        float(value)
        for value in mode["mass_scan_spec"]["paired_source_masses_Th"]
    ]
    for name in ("COMSOL", "SIMION"):
        response = responses[name]
        if sorted(response) != sorted(expected):
            raise ValueError(f"{name} response masses differ from the governed mode")
    l1_grid = mode["functional_screen"]["mass_scan_Th"]
    l1_min = float(l1_grid["min"])
    l1_max = float(l1_grid["max"])
    l1_step = float(l1_grid["step"])
    l1_count = round((l1_max - l1_min) / l1_step) + 1
    expected_l1 = [l1_min + index * l1_step for index in range(l1_count)]
    if sorted(responses["L1"]) != expected_l1:
        raise ValueError("L1 response grid is incomplete or differs from the mode")
    solver_particle_counts = {
        name: {
            int(row["particles"]) for row in responses[name].values()
        }
        for name in ("COMSOL", "SIMION")
    }
    if (
        any(len(counts) != 1 for counts in solver_particle_counts.values())
        or solver_particle_counts["COMSOL"] != solver_particle_counts["SIMION"]
    ):
        raise ValueError("COMSOL and SIMION particles per mass differ")
    response_particles = next(iter(solver_particle_counts["COMSOL"]))
    if (
        comsol_source_particles <= 0
        or simion_source_particles <= 0
        or comsol_source_particles != simion_source_particles
        or response_particles != comsol_source_particles
    ):
        raise ValueError("solver response particle count differs from source N")
    if (
        int(source_metrics["COMSOL"].get("particles_per_mass", 0))
        != comsol_source_particles
        or int(source_metrics["SIMION"].get("particles_per_mass", 0))
        != simion_source_particles
    ):
        raise ValueError("solver source metrics particle count differs from source N")
    l1_counts = {
        int(row["particles"]) for row in responses["L1"].values()
    }
    if (
        len(l1_counts) != 1
        or int(source_metrics["L1"].get("particle_count_per_mass", 0))
        != next(iter(l1_counts))
    ):
        raise ValueError("L1 response particle count differs from source metrics")
    theory = theory_masses(baseline, mode)
    response_analyses = {
        name: prepare_response_analysis(list(response.values()))
        for name, response in responses.items()
    }
    passband = (theory["low_mass_Th"], theory["high_mass_Th"])
    rows: list[dict[str, Any]] = []
    for mass in expected:
        comsol_value = float(responses["COMSOL"][mass]["transmission_fraction"])
        simion_value = float(responses["SIMION"][mass]["transmission_fraction"])
        l1_value = float(
            responses["L1"][mass]["transmission_fraction"]
        )
        rows.append(
            {
                "mass_Th": mass,
                "l0_class": (
                    "inside"
                    if passband[0] <= mass <= passband[1]
                    else "outside"
                ),
                "l1_transmission": l1_value,
                "simion_transmission": simion_value,
                "comsol_transmission": comsol_value,
                "comsol_minus_simion": comsol_value - simion_value,
            }
        )
    maximum_difference = max(
        abs(float(row["comsol_minus_simion"])) for row in rows
    )
    cross_policy = mode["cross_solver_functional_comparison"]
    threshold = cross_policy["maximum_absolute_transmission_difference"]
    tolerance_frozen = bool(cross_policy["acceptance_tolerance_frozen"])
    if not tolerance_frozen or threshold is None:
        decision = "NOT_EVALUATED"
    else:
        decision = (
            "PASS"
            if maximum_difference <= float(threshold)
            else "FAIL"
        )
    metrics = {
        "schema_version": 1,
        "role": "rf_quadrupole_mass_filter_response_comparison",
        "status": "success",
        "decision_status": decision,
        "mode": "mass_filter_reference",
        "maximum_absolute_comsol_simion_transmission_difference": (
            maximum_difference
        ),
        "source_functional_status": {
            name: document["status"]
            for name, document in sorted(source_metrics.items())
        },
        "theory": theory,
        "sampled_response_analysis": response_analyses,
        "particles_per_mass": response_particles,
        "acceptance": {
            "maximum_absolute_transmission_difference": threshold,
            "acceptance_tolerance_frozen": tolerance_frozen,
        },
        "claim_limit": cross_policy["claim_limit"],
    }
    return rows, metrics
