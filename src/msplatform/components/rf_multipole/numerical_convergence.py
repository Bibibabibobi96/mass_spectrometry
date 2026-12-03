"""The preregistered RF same-solver time-discretization decision and row census."""
from __future__ import annotations

from typing import Any
from msplatform.analysis.particle_state_comparison import (
    aggregate_handoff, event_ids, optional_symmetric_relative_difference, residual_values,
)


def within_acceptance(value: float | None, maximum: float) -> bool:
    return value is not None and value <= maximum


def residual_row(
    particle_id: int,
    baseline: dict[str, str] | None,
    refined: dict[str, str] | None,
) -> dict[str, float | int | str]:
    status = (
        "paired"
        if baseline is not None and refined is not None
        else "baseline_only"
        if baseline is not None
        else "refined_only"
        if refined is not None
        else "neither"
    )
    row: dict[str, float | int | str] = {
        "particle_id": particle_id,
        "handoff_pair_status": status,
        "position_residual_mm": "",
        "velocity_residual_m_s": "",
        "tof_residual_us": "",
        "energy_residual_eV": "",
        "rf_phase_residual_rad": "",
    }
    if baseline is None or refined is None:
        return row
    row.update(residual_values(particle_id, baseline, refined))
    return row


def evaluate_numerical_convergence(data: dict) -> dict:
    particles = data["particles"]
    contract = data["contract"]
    sample_size_eligible = data["sample_size_eligible"]
    asset_identity = data["asset_identity"]
    mesh_element_identity = data["mesh_element_identity"]
    baseline_config = data["baseline_config"]
    refined_config = data["refined_config"]
    solver = data["solver"]
    varied = data["varied"]
    minimum_particles = data["minimum_particles"]
    source_identity = data["source_identity"]
    baseline_rows = data["baseline_rows"]
    refined_rows = data["refined_rows"]
    identities = data["identities"]
    expected_ids = set(range(1, particles + 1))
    if event_ids(baseline_rows, "source") != expected_ids or event_ids(
        refined_rows, "source"
    ) != expected_ids:
        raise ValueError("particle-state source IDs differ from the particle source")
    baseline_aggregate = aggregate_handoff(baseline_rows, particles)
    refined_aggregate = aggregate_handoff(refined_rows, particles)
    baseline_handoff = event_ids(baseline_rows, "handoff")
    refined_handoff = event_ids(refined_rows, "handoff")
    acceptance = contract["acceptance"]
    metrics = {
        "transmission_absolute_difference": abs(
            float(baseline_aggregate["transmission"])
            - float(refined_aggregate["transmission"])
        ),
        "mean_tof_relative_difference": optional_symmetric_relative_difference(
            baseline_aggregate["mean_tof_us"],
            refined_aggregate["mean_tof_us"],
        ),
        "rms_radius_relative_difference": optional_symmetric_relative_difference(
            baseline_aggregate["rms_radius_mm"],
            refined_aggregate["rms_radius_mm"],
        ),
        "rms_divergence_relative_difference": optional_symmetric_relative_difference(
            baseline_aggregate["rms_divergence_deg"],
            refined_aggregate["rms_divergence_deg"],
        ),
        "mean_energy_relative_difference": optional_symmetric_relative_difference(
            baseline_aggregate["mean_energy_eV"],
            refined_aggregate["mean_energy_eV"],
        ),
    }
    evaluated_gates = {
        "handoff_particle_id_sets": baseline_handoff == refined_handoff
        and bool(baseline_handoff),
        "transmission": within_acceptance(
            metrics["transmission_absolute_difference"],
            acceptance["transmission_absolute_difference"],
        ),
        "mean_tof": within_acceptance(
            metrics["mean_tof_relative_difference"],
            acceptance["mean_tof_relative_difference"],
        ),
        "rms_radius": within_acceptance(
            metrics["rms_radius_relative_difference"],
            acceptance["rms_radius_relative_difference"],
        ),
        "rms_divergence": within_acceptance(
            metrics["rms_divergence_relative_difference"],
            acceptance["rms_divergence_relative_difference"],
        ),
        "mean_energy": within_acceptance(
            metrics["mean_energy_relative_difference"],
            acceptance["mean_energy_relative_difference"],
        ),
        "mesh_element_identity": mesh_element_identity,
    }
    gates = evaluated_gates if sample_size_eligible else {}
    events = contract["event_census_schema"]
    census_rows: list[dict[str, Any]] = []
    for particle_id in range(1, particles + 1):
        row: dict[str, Any] = {"particle_id": particle_id}
        for event in events:
            row[f"baseline_{event}"] = int((particle_id, event) in baseline_rows)
            row[f"refined_{event}"] = int((particle_id, event) in refined_rows)
        row.update(
            residual_row(
                particle_id,
                baseline_rows.get((particle_id, "handoff")),
                refined_rows.get((particle_id, "handoff")),
            )
        )
        census_rows.append(row)
    event_census = {
        side: {
            event: sum(
                1
                for particle_id in expected_ids
                if (particle_id, event) in rows
            )
            for event in events
        }
        for side, rows in (
            ("baseline", baseline_rows),
            ("refined", refined_rows),
        )
    }
    result = {
        "schema_version": 1,
        "role": "rf_quadrupole_same_solver_numerical_convergence_result",
        "status": (
            "NOT_EVALUATED"
            if not sample_size_eligible
            else "PASS"
            if all(gates.values())
            else "FAIL"
        ),
        "execution_status": "success",
        "claim_status": contract["status"],
        "solver": solver,
        "mode": baseline_config["mode"],
        "operating_point": baseline_config["operating_point"],
        "particles": particles,
        "minimum_functional_particles": minimum_particles,
        "sample_size_eligible": sample_size_eligible,
        "numerical_parameter": {
            "name": varied,
            "baseline": baseline_config[varied],
            "refined": refined_config[varied],
        },
        "inputs": identities,
        "source_identity": source_identity,
        "asset_identity": asset_identity,
        "event_census": event_census,
        "baseline": baseline_aggregate,
        "refined": refined_aggregate,
        "thresholds": {
            key: value
            for key, value in acceptance.items()
            if key != "handoff_particle_id_sets"
        },
        "metrics": metrics,
        "gates": gates,
    }
    census_fields = [
        "particle_id",
        *[
            field
            for event in events
            for field in (f"baseline_{event}", f"refined_{event}")
        ],
        "handoff_pair_status",
        "position_residual_mm",
        "velocity_residual_m_s",
        "tof_residual_us",
        "energy_residual_eV",
        "rf_phase_residual_rad",
    ]
    return dict(result=result,census_rows=census_rows,census_fields=census_fields)
