"""Finite ideal quadrupole scans and their unchanged L1 sampled-response acceptance."""
from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any
import numpy as np
from scipy.constants import electron_volt
from msplatform.analysis.mass_response import prepare_response_analysis
from msplatform.components.rf_multipole import finite_length_transport as _transport
from msplatform.components.rf_multipole import mass_filter_theory as _mathieu
from msplatform.components.rf_multipole import mass_filter_reference as _reference


def load_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8-sig"))


def validate_l1_contract(
    baseline: dict[str, Any], mode: dict[str, Any], source: dict[str, Any]
) -> dict[str, Any]:
    """Validate the L1 inputs and return derived scan and passband values."""
    l0_result = _reference.validate_mass_filter_reference(baseline, mode)
    screen = mode.get("functional_screen", {})
    if screen.get("model_level") != "L1":
        raise ValueError("functional_screen.model_level must be L1")
    if screen.get("source_contract") != "../../variants/quadrupole/config/official_particle_source.json":
        raise ValueError("functional_screen.source_contract must reference the official source")
    if int(screen.get("particle_count", 0)) < 64:
        raise ValueError("functional_screen.particle_count must be at least 64")
    if int(screen.get("steps_per_rf_period", 0)) < 40:
        raise ValueError("functional_screen.steps_per_rf_period must be at least 40")
    charge = source.get("charge_state")
    if isinstance(charge, bool) or not isinstance(charge, (int, float)) or charge != 1:
        raise ValueError("L1 reference currently requires singly charged positive ions")

    scan = screen.get("mass_scan_Th", {})
    start = float(scan.get("min", math.nan))
    stop = float(scan.get("max", math.nan))
    step = float(scan.get("step", math.nan))
    if not all(math.isfinite(value) for value in (start, stop, step)) or not start < stop or step <= 0:
        raise ValueError("functional_screen.mass_scan_Th must define finite min < max and step > 0")
    masses = np.arange(start, stop + 0.5 * step, step, dtype=float)

    rf = mode["rf"]
    q_at_tune = float(l0_result["q_at_tune_mass"])
    passband = l0_result["ideal_scanline"]
    tune_mass = float(rf["tune_mass_Th"])
    theory_low = tune_mass * q_at_tune / float(passband["q_out"])
    theory_high = tune_mass * q_at_tune / float(passband["q_in"])
    if not start < theory_low < theory_high < stop:
        raise ValueError("L1 mass scan must bracket both ideal passband boundaries")
    return {
        "masses_Th": masses,
        "theory_low_mass_Th": theory_low,
        "theory_high_mass_Th": theory_high,
        "calibration_mass_Th": _mathieu.mass_to_charge_th(
            float(passband["q_cal"]),
            float(rf["amplitude_V_zero_to_peak_per_group"]),
            float(rf["effective_radius_mm"]),
            float(rf["frequency_Hz"]),
        ),
    }


def _l1_particles_from_release(
    source: dict[str, Any], particle_count: int, random_seed: int
) -> dict[str, np.ndarray]:
    """Project the common source release to the L1 integrator's SI state."""
    from msplatform.particle_release.numpy_box_cone import sample_numpy_box_cone_phase_space

    release = sample_numpy_box_cone_phase_space(
        source=source,
        seed=random_seed,
        particle_count=particle_count,
    )
    return {
        "x_m": release["transverse_1_mm"] * 1e-3,
        "y_m": release["transverse_2_mm"] * 1e-3,
        "energy_j": release["energy_eV"] * electron_volt,
        "direction_x": release["direction_transverse_1"],
        "direction_y": release["direction_transverse_2"],
        "direction_z": release["direction_axial"],
        "rf_phase_rad": release["phase_rad"],
    }


def evaluate_response(
    rows: list[dict[str, float | int]], derived: dict[str, Any], mode: dict[str, Any]
) -> dict[str, Any]:
    """Evaluate the frozen functional acceptance rules against a mass response."""
    analysis = prepare_response_analysis(rows)
    masses = np.asarray(analysis["mass_samples_Th"], dtype=float)
    transmission = np.asarray(analysis["transmission_fraction_samples"], dtype=float)
    low = float(derived["theory_low_mass_Th"])
    high = float(derived["theory_high_mass_Th"])
    acceptance = mode["functional_screen"]["acceptance"]
    inside = (masses >= low) & (masses <= high)
    if not np.any(inside):
        raise ValueError("mass response has no samples inside the theory passband")
    observed_band = analysis["observed_half_maximum_band_Th"]
    step = float(mode["functional_screen"]["mass_scan_Th"]["step"])
    checks = {
        "peak_transmission": float(np.max(transmission)) >= float(acceptance["minimum_peak_transmission"]),
        "inside_band_transmission": float(np.min(transmission[inside])) >= float(acceptance["minimum_inside_band_transmission"]),
        "outside_endpoint_rejection": max(float(transmission[0]), float(transmission[-1])) <= float(acceptance["maximum_endpoint_transmission"]),
        "low_boundary_alignment": observed_band is not None and abs(observed_band[0] - low) <= step,
        "high_boundary_alignment": observed_band is not None and abs(observed_band[1] - high) <= step,
    }
    return {
        "status": "PASS" if all(checks.values()) else "FAIL",
        "checks": checks,
        "peak_mass_Th": analysis["peak_mass_Th"],
        "peak_transmission": analysis["peak_transmission"],
        "minimum_inside_theory_band_transmission": float(np.min(transmission[inside])),
        "maximum_scan_endpoint_transmission": max(float(transmission[0]), float(transmission[-1])),
        "theory_passband_Th": [low, high],
        "observed_half_maximum_band_Th": observed_band,
        "mass_step_Th": step,
        "sampled_response_analysis": analysis,
    }


def scan_response(baseline: dict[str, Any], resolved: dict[str, Any], mode: dict[str, Any], source: dict[str, Any]) -> list[dict[str, float | int]]:
    """Use one unchanged sampled source for every explicit mass in this L1 scan."""
    derived = validate_l1_contract(baseline, mode, source)
    screen = mode["functional_screen"]
    particles = _l1_particles_from_release(source, int(screen["particle_count"]), int(screen["random_seed"]))
    return [_transport.simulate_mass(float(mass), particles, resolved, int(screen["steps_per_rf_period"]))
            for mass in derived["masses_Th"]]
