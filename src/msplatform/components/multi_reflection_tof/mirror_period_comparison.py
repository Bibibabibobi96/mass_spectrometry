"""Construct and compare bare-mirror period diagnostics from frozen records.

The comparison keeps the manufactured three-dimensional electrodes and the
accepted mirror voltages, but grounds both Stripe sets and both prisms.  It is
therefore a finite-geometry mirror diagnostic, not a complete-analyser result.
"""
from __future__ import annotations

import math
from pathlib import Path
from typing import Any, Mapping

from msplatform.contracts.machine_contracts import ContractError
from msplatform.io.strict_json import load_json_object


def _object(path: Path, label: str) -> dict[str, Any]:
    try:
        return load_json_object(path, error_type=ContractError)
    except ContractError as error:
        raise ContractError(f"{label}: {error}") from error


def fixed_grid_point_qualification(selection: Mapping[str, Any]) -> str:
    """Preserve the frozen point's bounded qualification in downstream evidence."""

    qualification = str(selection.get("qualification", ""))
    if qualification not in {
        "diagnostic_secant_point_only__not_a_candidate_operating_point",
        "secant_model_proposal_fixed_grid_validation_only__not_accepted",
    }:
        raise ContractError("fixed-grid voltage point qualification is unsupported")
    return qualification


def load_exact_k_point(run_dir: Path) -> dict[str, Any]:
    """Load the manifest-bound exact-K summary used by the active field."""
    root = run_dir.resolve()
    manifest = _object(root / "run_manifest.json", "exact-K run manifest")
    if (
        manifest.get("project") != "multi_reflection_tof"
        or manifest.get("status") != "success"
    ):
        raise ContractError("exact-K run is not a successful MR-TOF run")
    summary_path = root / "summary.json"
    matches = [
        item for item in manifest.get("outputs", [])
        if isinstance(item, dict)
        and Path(str(item.get("path", ""))).resolve() == summary_path
    ]
    if len(matches) != 1:
        raise ContractError("exact-K summary is not a unique manifest output")
    summary = _object(summary_path, "exact-K summary")
    point = summary.get("selected_operating_point")
    roots = summary.get("roots")
    root_index = summary.get("selected_root_index")
    if (
        not isinstance(point, dict)
        or not isinstance(roots, list)
        or not roots
        or not isinstance(root_index, int)
        or isinstance(root_index, bool)
        or not 0 <= root_index < len(roots)
    ):
        raise ContractError("exact-K summary lacks an explicit selected mirror root")
    selected_root = roots[root_index]
    root_point = selected_root.get("point") if isinstance(selected_root, dict) else None
    if (
        not isinstance(root_point, dict)
        or any(point.get(key) != value for key, value in root_point.items())
    ):
        raise ContractError("exact-K selected root and operating point differ")
    receipt = selected_root.get("refined_mirror_receipt")
    l0 = receipt.get("l0_receipt") if isinstance(receipt, dict) else None
    if not isinstance(l0, dict):
        raise ContractError("exact-K summary lacks its L0 mirror receipt")
    if point.get("mirror_voltages_v") != l0.get("electrode_voltages_v"):
        raise ContractError("selected mirror voltages differ from the L0 receipt")
    return {"root": root, "manifest": manifest, "summary": summary, "point": point, "l0": l0}


def compare_period_events(contract: dict[str, Any], events: Mapping[int, dict[str, float | int]]) -> dict[str, Any]:
    """Compare a complete recorded cohort with its frozen theoretical periods."""
    expected = {int(item["particle_id"]): item for item in contract["particles"]}
    if set(events) != set(expected):
        raise ContractError("mirror period events do not cover the frozen probe cohort")
    by_energy: dict[float, dict[str, Any]] = {}
    for ion, event in events.items():
        source = expected[ion]
        if not math.isclose(float(event["target_energy_ev"]), float(source["target_energy_ev"]), rel_tol=0, abs_tol=1e-9):
            raise ContractError(f"ion {ion} energy label differs from its source")
        if event["turns"] != 2 or float(event["return_vz_mm_us"]) <= 0.0:
            raise ContractError(f"ion {ion} did not complete one two-mirror period")
        theory = float(source["theory_period_us"])
        event["theory_period_us"] = theory
        event["period_residual_us"] = float(event["period_us"]) - theory
        event["period_residual_ppm"] = 1e6 * (float(event["period_us"]) - theory) / theory
        by_energy[float(source["target_energy_ev"])] = event
    step = float(contract["derivative_step_ev"])
    real_slopes = []
    center_records = []
    for center in contract["energy_centers_ev"]:
        center = float(center)
        low, mid, high = by_energy[center - step], by_energy[center], by_energy[center + step]
        slope = (float(high["period_us"]) - float(low["period_us"])) / (2.0 * step * float(mid["period_us"]))
        real_slopes.append(slope)
        center_records.append(mid)
    theory_slopes = [float(value) for value in contract["theory_normalized_period_slopes_per_v"]]
    return {
        "schema_version": 1,
        "role": "mrtof_bare_mirror_real_field_period_comparison",
        "status": "candidate_diagnostic",
        "qualification": "one_y_slice_finite_3d_period_test__not_grid_converged",
        "probe_y_mm": contract["probe_y_mm"],
        "energy_centers_ev": contract["energy_centers_ev"],
        "derivative_step_ev": step,
        "theory_normalized_period_slopes_per_v": theory_slopes,
        "simion_normalized_period_slopes_per_v": real_slopes,
        "slope_difference_per_v": [real - theory for real, theory in zip(real_slopes, theory_slopes, strict=True)],
        "center_period_residual_ppm": [float(item["period_residual_ppm"]) for item in center_records],
        "particles": [by_energy[energy] for energy in sorted(by_energy)],
        "interpretation": {
            "stripes_and_prisms_grounded": True,
            "manufactured_slots_covers_and_finite_y_geometry_retained": True,
            "absolute_energy_axis_central_potential_correction_applied": False,
            "acceptance_threshold_assigned": False,
        },
    }
