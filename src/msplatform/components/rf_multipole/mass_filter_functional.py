"""Governed RF+DC mass-response decisions on decoded COMSOL and SIMION observations."""
from __future__ import annotations
from typing import Any
from msplatform.analysis.mass_response import evaluate_functional_contrast
from msplatform.components.rf_multipole.mass_filter_reference import theory_masses

def evaluate_comsol_response(response: list[dict[str, Any]], mode: dict[str, Any]) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Preserve the governed mass grid, per-mass population and original contrast gates."""
    scan_spec = mode["mass_scan_spec"]
    expected = [float(value) for value in scan_spec["paired_source_masses_Th"]]
    response.sort(key=lambda row: float(row["mass_Th"]))
    if [float(row["mass_Th"]) for row in response] != expected:
        raise ValueError("COMSOL mass cases differ from mass_scan_spec")
    particle_counts = {int(row["particles"]) for row in response}
    if len(particle_counts) != 1 or next(iter(particle_counts)) <= 0:
        raise ValueError("COMSOL particles per mass are empty or inconsistent")
    calibration_mass = float(scan_spec["calibration_mass_Th"])
    functional = evaluate_functional_contrast(
        response,
        calibration_mass,
        scan_spec["acceptance"],
    )
    metrics = {
        "schema_version": 1,
        "role": "rf_quadrupole_comsol_mass_filter_functional_metrics",
        **functional,
        "solver": "COMSOL 6.4",
        "calibration_mass_Th": calibration_mass,
        "particles_per_mass": next(iter(particle_counts)),
        "claim_limit": mode["comsol_screen"]["claim_limit"],
    }
    return response, metrics


def evaluate_simion_response(
    response: list[dict[str, Any]], baseline: dict[str, Any], mode: dict[str, Any]
) -> dict[str, Any]:
    """Evaluate the frozen SIMION functional contrast checks."""
    theory = theory_masses(baseline, mode)
    scan_spec = mode["mass_scan_spec"]
    acceptance = scan_spec["acceptance"]
    functional = evaluate_functional_contrast(
        response,
        float(scan_spec["calibration_mass_Th"]),
        acceptance,
    )
    return {
        "schema_version": 1,
        "role": "rf_quadrupole_simion_mass_filter_functional_metrics",
        **functional,
        "solver": "SIMION 2020",
        "particles_per_mass": int(response[0]["particles"]),
        "theory": theory,
        "claim_limit": mode["simion_screen"]["claim_limit"],
    }


def validate_simion_response_grid(response: list[dict[str, Any]], mode: dict[str, Any]) -> None:
    """Check the full native scan before evaluating its functional response."""
    expected_masses = [float(value) for value in mode['mass_scan_spec']['paired_source_masses_Th']]
    if [float(row['mass_Th']) for row in response] != expected_masses:
        raise ValueError('observed mass groups differ from mass_scan_spec')
    particle_counts = {int(row['particles']) for row in response}
    if len(particle_counts) != 1 or next(iter(particle_counts)) <= 0:
        raise ValueError('observed particles per mass are empty or inconsistent')
