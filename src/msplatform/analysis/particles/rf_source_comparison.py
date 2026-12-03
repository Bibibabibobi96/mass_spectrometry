"""Pure descriptive comparison of two verified RF source populations."""
from __future__ import annotations

import math
from typing import Any

from msplatform.contracts.particle_physics import AMU_KG, ELEMENTARY_CHARGE_C
from msplatform.analysis.particles.rf_transport_comparison import SERIES_DELTA_FIELDS

ROLE = "multipole_source_model_comparison"


def source_distribution(rows: list[dict[str, str]]) -> dict[str, Any]:
    """Compute empirical phase-space moments from the canonical rows."""
    try:
        x = [float(row["x_mm"]) for row in rows]
        y = [float(row["y_mm"]) for row in rows]
        z = [float(row["z_mm"]) for row in rows]
        vx = [float(row["vx_m_s"]) for row in rows]
        vy = [float(row["vy_m_s"]) for row in rows]
        vz = [float(row["vz_m_s"]) for row in rows]
        births = [float(row["birth_time_s"]) for row in rows]
        masses = [float(row["mass_amu"]) for row in rows]
        charges = [int(row["charge_state"]) for row in rows]
    except (KeyError, TypeError, ValueError) as error:
        raise ValueError("source-model arm lacks a readable canonical particle source") from error
    if not z or any(len(values) != len(z) for values in (x, y, vx, vy, vz, births, masses, charges)):
        raise ValueError("source-model arm has an empty or inconsistent particle source")
    count = len(z)
    mean_z, mean_vz = sum(z) / count, sum(vz) / count
    centered_z = [value - mean_z for value in z]
    centered_vz = [value - mean_vz for value in vz]
    z_sum_sq = sum(value * value for value in centered_z)
    vz_sum_sq = sum(value * value for value in centered_vz)
    covariance_sum = sum(left * right for left, right in zip(centered_z, centered_vz))
    correlation = None if z_sum_sq == 0 or vz_sum_sq == 0 else covariance_sum / math.sqrt(z_sum_sq * vz_sum_sq)
    slope = None if z_sum_sq == 0 else covariance_sum / z_sum_sq
    radial = [math.hypot(x_value, y_value) for x_value, y_value in zip(x, y)]
    energy = [
        0.5 * mass * AMU_KG * (x_velocity * x_velocity + y_velocity * y_velocity + z_velocity * z_velocity)
        / (abs(charge) * ELEMENTARY_CHARGE_C)
        for mass, charge, x_velocity, y_velocity, z_velocity in zip(masses, charges, vx, vy, vz)
    ]
    mean_energy = sum(energy) / count
    return {
        "particle_count": count,
        "birth_time_min_s": min(births),
        "birth_time_max_s": max(births),
        "z_min_mm": min(z),
        "z_max_mm": max(z),
        "z_mean_mm": mean_z,
        "z_rms_spread_mm": math.sqrt(z_sum_sq / count),
        "radial_rms_mm": math.sqrt(sum(value * value for value in radial) / count),
        "radial_max_mm": max(radial),
        "vz_mean_m_s": mean_vz,
        "vz_rms_spread_m_s": math.sqrt(vz_sum_sq / count),
        "kinetic_energy_mean_eV": mean_energy,
        "kinetic_energy_rms_spread_eV": math.sqrt(sum((value - mean_energy) ** 2 for value in energy) / count),
        "z_vz_pearson_correlation": correlation,
        "z_vz_linear_slope_m_s_per_mm": slope,
    }



def loss_census(rows: list[dict[str, str]], lost_particle_ids: set[int]) -> dict[str, Any]:
    latest: dict[int, dict[str, str]] = {}
    for row in rows:
        particle_id = int(row["particle_id"])
        if particle_id in lost_particle_ids:
            latest[particle_id] = row
    reasons: dict[str, int] = {}
    unavailable = 0
    for particle_id in lost_particle_ids:
        row = latest.get(particle_id)
        reason = "" if row is None else str(row.get("terminal_reason", ""))
        if not reason or reason == "none":
            unavailable += 1
        else:
            reasons[reason] = reasons.get(reason, 0) + 1
    return {
        "available": unavailable == 0,
        "lost_particle_count": len(lost_particle_ids),
        "classified_particle_count": len(lost_particle_ids) - unavailable,
        "unclassified_particle_count": unavailable,
        "by_terminal_reason": dict(sorted(reasons.items())),
    }



def require_equal_identity(baseline: dict[str, Any], candidate: dict[str, Any]) -> None:
    left, right = baseline["identity"], candidate["identity"]
    for field in (
        "project_id",
        "solver",
        "design_profile_id",
        "physical_resolved_design_sha256",
        "numerics",
        "terminal_fingerprint_sha256",
        "source_particle_ids",
        "source_particle_count",
    ):
        if left[field] != right[field]:
            raise ValueError(f"source-model arms differ in required identity: {field}")
    if left["particle_source_authority_sha256"] == right["particle_source_authority_sha256"]:
        raise ValueError("source-model arms must have different source authorities")



def compare_source_models(baseline: dict[str, Any], candidate: dict[str, Any]) -> dict[str, Any]:
    require_equal_identity(baseline, candidate)
    baseline_summary, candidate_summary = baseline["summary"], candidate["summary"]
    resource_delta = None
    if baseline["resource_metrics"] is not None and candidate["resource_metrics"] is not None:
        resource_delta = {
            name: candidate["resource_metrics"][name] - baseline["resource_metrics"][name]
            for name in baseline["resource_metrics"]
        }
    return {
        "schema_version": 1,
        "role": ROLE,
        "analysis_class": "POSTHOC_DESCRIPTIVE",
        "identity": {
            key: baseline["identity"][key]
            for key in (
                "project_id", "solver", "design_profile_id", "physical_resolved_design_sha256",
                "numerics", "terminal_fingerprint_sha256", "source_particle_ids", "source_particle_count",
            )
        },
        "baseline": baseline,
        "candidate": candidate,
        "candidate_minus_baseline": {
            "transport_exit_metrics": {
                name: candidate_summary[name] - baseline_summary[name] for name in SERIES_DELTA_FIELDS
            },
            "centroid_shift_mm": math.hypot(
                candidate_summary["centroid_x_mm"] - baseline_summary["centroid_x_mm"],
                candidate_summary["centroid_y_mm"] - baseline_summary["centroid_y_mm"],
            ),
            "resource_metrics": resource_delta,
        },
        "claim_limit": (
            "Paired N=1000 source-model transport comparison only; no convergence, detector, "
            "Candidate, or Formal claim."
        ),
    }
