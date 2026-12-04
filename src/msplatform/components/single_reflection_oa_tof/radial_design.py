"""Governed radial geometry changes and the existing case compilation math."""
from __future__ import annotations
import copy
import hashlib
from pathlib import Path
from typing import Any
from collections.abc import Mapping
from msplatform.contracts.machine_contracts import load_json
from msplatform.components.single_reflection_oa_tof.design_compilation import compile_design_overrides
from msplatform.components.single_reflection_oa_tof.geometry_contract import serialized

PROJECT_ROOT = Path(__file__).resolve().parent

def _assert_only_allowed_changes(
    baseline: dict[str, Any], candidate: dict[str, Any], *, allow_ring_counts: bool,
    allowed_geometry_keys: set[str] | None = None,
) -> None:
    left, right = copy.deepcopy(baseline), copy.deepcopy(candidate)
    allowed_geometry_keys = allowed_geometry_keys or set()
    for document in (left, right):
        geometry = document["geometry_mm"]
        for key in {"bore_r", "ring_outer_r", "flight_tube_r"} | allowed_geometry_keys:
            geometry.pop(key)
        if allow_ring_counts:
            document["rings"].pop("stage1_count")
            document["rings"].pop("stage2_count")
        # This is a generated accelerator-envelope coordinate.  Older baseline
        # contracts predate the field; candidate compilation now materializes
        # it without changing any radial-compaction design freedom.
        document.get("geometry_derivation", {}).get("accelerator", {}).pop(
            "outer_envelope_min_z_mm", None
        )
    if left != right:
        raise ValueError("candidate changed a non-authorized geometry, source, voltage or solver value")


def _overrides(case: dict[str, Any]) -> list[dict[str, Any]]:
    values = [
        ("reflectron_bore_radius", case["bore_radius_mm"], "mm"),
        ("reflectron_ring_outer_radius", case["ring_outer_radius_mm"], "mm"),
        (
            "reflectron_shield_inner_radius",
            case["shared_shield_inner_radius_mm"],
            "mm",
        ),
    ]
    if "stage1_count" in case:
        values.extend(
            [
                ("reflectron_stage1_electrode_count", case["stage1_count"], "count"),
                ("reflectron_stage2_electrode_count", case["stage2_count"], "count"),
            ]
        )
    if "ring_thickness_mm" in case:
        values.append(
            ("reflectron_ring_thickness", case["ring_thickness_mm"], "mm")
        )
    return [
        {"variable": variable, "value": value, "unit": unit}
        for variable, value, unit in values
    ]


def compile_case_inputs(
    case: dict[str, Any], baseline: dict[str, Any], numerics: dict[str, Any],
    mode_sha256: str, default_mesh: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any]]:
    """Share the same governed case compilation before admission and execution."""
    candidate, _ = compile_design_overrides(baseline, _overrides(case), catalog=load_json(PROJECT_ROOT / "config/design_variables.json"))
    _assert_only_allowed_changes(
        baseline, candidate, allow_ring_counts="stage1_count" in case,
        allowed_geometry_keys={
            "ring_thickness", "shield_bore_z_max", "shield_outer_z_max"
        }
        if "ring_thickness_mm" in case else set(),
    )
    numerics = copy.deepcopy(numerics)
    numerics["simion"]["geometry_build"]["reflectron"]["cell_axial_mm"] = float(
        default_mesh["axial"]
    )
    numerics["simion"]["geometry_build"]["reflectron"]["cell_radial_mm"] = float(
        default_mesh["radial"]
    )
    if "reflectron_cell_axial_mm" in case:
        numerics["simion"]["geometry_build"]["reflectron"]["cell_axial_mm"] = float(
            case["reflectron_cell_axial_mm"]
        )
    input_identity = {
        "baseline": "run_input:candidate_baseline.json",
        "baseline_sha256": hashlib.sha256(serialized(candidate).encode("utf-8")).hexdigest().upper(),
        "mode": "run_input:candidate_science_mode.json", "mode_sha256": mode_sha256,
        "solver_numerics": "run_input:candidate_solver_numerics.json",
        "solver_numerics_sha256": hashlib.sha256(serialized(numerics).encode("utf-8")).hexdigest().upper(),
    }
    return candidate, numerics, input_identity




def _radial_case_passes(result: Mapping[str, Any], acceptance: Mapping[str, Any], reference: float) -> bool:
    diagnostics = result['diagnostics']
    metrics = result['canonical_peak_metrics']
    return (diagnostics['Hit'] / diagnostics['Emitted'] >= acceptance['minimum_hit_fraction']
            and metrics['mass_resolution'] / reference >= acceptance['minimum_resolution_ratio_to_reference']
            and metrics['significant_kde_modes'] <= acceptance['maximum_significant_kde_modes'])

def _radial_needs_compensation(config: Mapping[str, Any], target_id: str, actual: Mapping[str, Any],
                               ideal: Mapping[str, Any], reference: float) -> bool:
    acceptance = config['acceptance']
    target = actual[target_id]
    return (config['ring_count_compensation']['execute_when_target_fails']
            and not _radial_case_passes(target, acceptance, reference)
            and target['diagnostics']['Hit'] / target['diagnostics']['Emitted'] >= acceptance['minimum_hit_fraction']
            and ideal.get('ideal_reflectron', {}).get(target_id, {}).get('canonical_peak_metrics', {})
                .get('mass_resolution', 0.0) >= 0.95 * reference)
