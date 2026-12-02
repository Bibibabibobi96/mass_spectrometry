"""Application composition of recorded paired mass-spectrum diagnostics.

The sealed-parent subprocess worker calls this application explicitly; it is a
legacy execution bridge, not a dependency of the pure spectral calculation.
"""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
import numpy as np
import pandas as pd

from msplatform.analysis.spectra.mass_spectrum import compute_mass_spectrum_tables
from msplatform.results.mass_spectrum import write_mass_spectrum_tables
from msplatform.visualization.mass_spectrum import (
    plot_mass_detector_landings, plot_mass_spectrum_comparison,
)


def analyze_mass_spectrum(*, mode: dict[str, Any], comsol_particles: dict[str, pd.DataFrame],
                          simion_particles: pd.DataFrame, input_hashes: dict[str, str],
                          output_dir: Path, python_version: str) -> dict[str, Any]:
    """Analyze normalized tables in us/mm and write the six declared diagnostics.

    The caller decodes and authenticates source files before this calculation.
    COMSOL tables use original species-local IDs and SIMION uses original mixed
    mother IDs. Hashes and the actual Python version are explicit provenance;
    no scientific qualification is implied by the resulting fit or plots.
    """
    if not isinstance(python_version, str) or not python_version:
        raise ValueError("python_version must be an explicit nonempty provenance value")
    simion = simion_particles
    input_hashes = dict(input_hashes)
    total_emitted = sum(item["particle_count"] for item in mode["species"])
    if (simion["particle_id"] > total_emitted).any():
        raise ValueError("SIMION particle ID exceeds the mixed-species mother population")
    species_masks = [
        np.isclose(simion["mass_amu"], float(item["mass_amu"]), rtol=0, atol=1e-9)
        & (simion["charge_state"] == int(item["charge_state"]))
        for item in mode["species"]
    ]
    if np.any(np.sum(species_masks, axis=0) != 1):
        raise ValueError("SIMION particle species must match exactly one declared mass and charge")
    selected_by_species = {}
    for item, species_mask in zip(mode["species"], species_masks, strict=True):
        species_id = str(item["species_id"])
        if int(species_mask.sum()) > int(item["particle_count"]):
            raise ValueError(f"SIMION {species_id} has more particle rows than emitted particles")
        selected_by_species[species_id] = {
            "COMSOL": comsol_particles[species_id],
            "SIMION": simion[species_mask & simion["hit"]],
        }
    computed = compute_mass_spectrum_tables(mode["species"], selected_by_species,
                                            solver_order=("COMSOL", "SIMION"))
    particles = computed["particles"]
    summary = computed["species"].rename(columns={
        "mean_tof_difference_right_minus_left_ns": "simion_minus_comsol_mean_tof_ns"})
    peak_shapes = computed["peak_shape_comparisons"].rename(columns={
        "left_particles": "comsol_particles", "right_particles": "simion_particles",
        "mean_tof_difference_right_minus_left_ns": "simion_minus_comsol_mean_tof_ns"})
    calibrations, fit_samples = computed["calibration"], computed["fit_samples"]
    output_dir.mkdir(parents=True, exist_ok=True)
    table_references = write_mass_spectrum_tables(
        output_dir, tables={"particles": particles, "species": summary,
                            "peak_shape_comparisons": peak_shapes},
        provenance={"inputs": input_hashes, "species": mode["species"]})

    plot_mass_spectrum_comparison(particles, summary, peak_shapes, mode["species"], output_dir,
                                  mass_axis_centroids=computed["mass_axis_centroids"])
    plot_mass_detector_landings(particles, summary, mode["species"],
                                output_dir / "mass_detector_landing_comparison.png")

    result = {
        "schema_version": 3,
        "status": "PASS",
        "role": "oa_tof_candidate_mass_spectrum_analysis",
        "resolution_claim_allowed": False,
        "analysis_metadata": {
            "schema_version": 1,
            "method_id": "sqrt_mz_affine_centroid_fit_v1",
            "status": "computed",
            "scientific_qualification": "not_assessed",
            "settings": {
                "fit_degree": 1, "fit_intercept": True,
                "centroid_statistic": "arithmetic_mean", "centroid_std_ddof": 1,
            },
            "units": {
                "tof": "us", "mass_to_charge": "Th", "mass_to_charge_density": "1/Th",
                "slope": "sqrt(Th)/us", "intercept": "sqrt(Th)",
            },
            "time_reference": {
                "kind": "caller_supplied_tof", "clock_qualification": "unspecified",
            },
            "weight_policy": "equal_species_centroid_weights",
            "sample_unit": "species_centroid",
            "fit_samples": fit_samples,
            "fit_equation": "sqrt(m/z)=a*tof_us+b",
            "fit_method": "numpy_polyfit_degree_1_unweighted",
            "residual_scope": "same_sample_centroids",
            "time_offset_role": "fitted_zero_intercept_not_pulse_epoch",
            "mass_axis": {
                "quantity": "mass_to_charge",
                "unit": "Th",
                "mapping_method": "sqrt_mz_affine_centroid_fit_v1",
                "absolute_calibration": False,
                "calibration_scope": "same_sample_centroids_per_solver",
            },
            "species_identity": {
                "nominal_mass_and_charge_source": "mode_species",
                "comsol_assignment": "species_id_file",
                "simion_assignment": "recorded_mass_and_charge",
                "comsol_particle_id_scope": "original_species_local_id_within_1_to_emitted",
                "simion_particle_id_scope": "original_mixed_source_id_within_1_to_total_emitted",
                "census_bound": "all_supplied_rows_per_species_at_most_emitted; transmission_denominator_is_declared_emitted",
            },
        },
        "python": python_version,
        "inputs": input_hashes,
        "calibration": calibrations,
        "tables": table_references,
        "species_count": len(mode["species"]),
    }
    (output_dir / "mass_spectrum_metrics.json").write_text(
        json.dumps(result, indent=2, ensure_ascii=False, allow_nan=False) + "\n", encoding="utf-8"
    )
    return result
