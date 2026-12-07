"""Scientific layout compiler promoted from the real frozen author implementation.

Only the numerical SIMION placement tail is excluded; no source is sampled.
"""
from __future__ import annotations
import copy
import math
from typing import Any
from msplatform.contracts.machine_contracts import ContractError
from msplatform.contracts.oa_three_zone_design import validate_resolved_design
from .design_compilation import compile_design_overrides, derive_accelerator_outer_envelope_min_z, derive_shield_bounds


def _derive_three_zone_ring_placement(
    profile: dict[str, Any],
    plane_values: dict[str, float],
    *,
    ring_count: int,
    ring_thickness_mm: float,
) -> dict[str, Any] | None:
    """Resolve a profile-owned zonewise equal-subdivision ring placement."""

    policy = profile.get("accelerator_ring_placement_policy")
    if policy is None:
        return None
    zone_counts = {
        "zone2": int(policy["zone2_ring_count"]),
        "zone3": int(policy["zone3_ring_count"]),
    }
    if sum(zone_counts.values()) != ring_count:
        raise ContractError("three-zone ring placement count differs from accelerator_count")
    zones = (
        ("zone2", "intermediate1", "intermediate2"),
        ("zone3", "intermediate2", "exit"),
    )
    centers: list[float] = []
    observed_clearances: list[float] = []
    half_thickness = ring_thickness_mm / 2.0
    for zone, left_role, right_role in zones:
        left = plane_values[left_role]
        right = plane_values[right_role]
        count = zone_counts[zone]
        pitch = (right - left) / (count + 1)
        zone_centers = [left + index * pitch for index in range(1, count + 1)]
        centers.extend(zone_centers)
        observed_clearances.extend(
            (zone_centers[0] - half_thickness - left,
             right - zone_centers[-1] - half_thickness)
        )
    required_clearance = float(policy["minimum_grid_to_ring_edge_clearance_mm"])
    observed_clearance = min(observed_clearances)
    if observed_clearance + 1e-12 < required_clearance:
        raise ContractError("three-zone grid-to-ring edge clearance is below policy")
    return {
        "policy_id": policy["policy_id"],
        "zone_ring_counts": zone_counts,
        "minimum_grid_to_ring_edge_clearance_mm": required_clearance,
        "minimum_observed_grid_to_ring_edge_clearance_mm": observed_clearance,
        "ring_z_mm": centers,
    }

def _compile_three_zone_design(
    base_geometry: dict[str, Any],
    profile: dict[str, Any],
    design: dict[str, Any],
    design_binding: dict[str, str],
    *, design_catalog: dict[str, Any],
) -> tuple[dict[str, Any], dict[str, Any]]:
    """Map one hash-bound three-zone design into the layout surface."""

    validate_resolved_design(design)
    if set(design_binding) != {"path", "sha256"}:
        raise ContractError("three-zone design binding is invalid")
    identities = design.get("identities", {})
    expected_identities = {
        "topology_id": profile["topology_id"],
        "geometry_id": profile["geometry_id"],
        "field_id": profile["design_field_id"],
    }
    if identities != expected_identities:
        raise ContractError("three-zone design scientific identity differs")
    topology = design.get("accelerator_topology")
    if (
        not isinstance(topology, dict)
        or topology.get("topology_id") != profile["topology_id"]
    ):
        raise ContractError("three-zone design topology differs")
    planes = topology.get("planes_global_z_mm", {})
    potentials = topology.get("potentials_v", {})
    plane_keys = {"repeller", "intermediate1", "intermediate2", "exit"}
    if set(planes) != plane_keys or set(potentials) != plane_keys:
        raise ContractError("three-zone design planes or potentials are incomplete")
    order = ("repeller", "intermediate1", "intermediate2", "exit")
    plane_values = {key: float(planes[key]) for key in order}
    potential_values = {key: float(potentials[key]) for key in order}
    if (
        not all(
            math.isfinite(value)
            for value in (*plane_values.values(), *potential_values.values())
        )
        or not all(
            plane_values[left] < plane_values[right]
            for left, right in zip(order, order[1:])
        )
        or not all(
            potential_values[left] > potential_values[right]
            for left, right in zip(order, order[1:])
        )
    ):
        raise ContractError("three-zone design topology is not ordered")

    physics = design.get("accelerator_physics", {})
    lengths = physics.get("lengths_mm", {})
    if set(lengths) != {"d1", "d2", "d3"}:
        raise ContractError("three-zone design lengths are incomplete")
    d1 = float(lengths["d1"])
    d2 = float(lengths["d2"])
    d3 = float(lengths["d3"])
    focus_drift = float(physics.get("focus_drift_after_exit_mm", math.nan))
    if not all(
        math.isfinite(value) and value > 0.0 for value in (d1, d2, d3)
    ):
        raise ContractError("three-zone design lengths must be positive")
    axial_translation_z_mm = 0.0
    if design["derivation_method"] in {
        "IDEAL_ACCEPTANCE_250MM_SELECTED_POINT_V2",
        "IDEAL_ACCEPTANCE_250MM_GRID_REALIZED_V2",
        "IDEAL_ACCEPTANCE_300MM_SELECTED_POINT_V2",
        "IDEAL_ACCEPTANCE_300MM_GRID_REALIZED_V2",
    }:
        source_center = float(design["source_identity"]["frozen_source"]["center_x_mm"])
        axial_translation_z_mm = float(base_geometry["particle_source"]["center_z_mm"]) - (
            plane_values["repeller"] + source_center
        )
        plane_values = {
            key: value + axial_translation_z_mm for key, value in plane_values.items()
        }
    for label, actual, expected in (
        ("d1", plane_values["intermediate1"] - plane_values["repeller"], d1),
        ("d2", plane_values["intermediate2"] - plane_values["intermediate1"], d2),
        ("d3", plane_values["exit"] - plane_values["intermediate2"], d3),
    ):
        if not math.isclose(actual, expected, rel_tol=0.0, abs_tol=1e-9):
            raise ContractError(f"three-zone design {label} geometry differs")
    if (
        design["derivation_method"] not in {
            "IDEAL_ACCEPTANCE_250MM_SELECTED_POINT_V2",
            "IDEAL_ACCEPTANCE_250MM_GRID_REALIZED_V2",
            "IDEAL_ACCEPTANCE_300MM_SELECTED_POINT_V2",
            "IDEAL_ACCEPTANCE_300MM_GRID_REALIZED_V2",
        }
        and not math.isclose(-plane_values["exit"], focus_drift, rel_tol=0.0, abs_tol=1e-9)
    ):
        raise ContractError("three-zone design focus geometry differs")

    geometry = copy.deepcopy(base_geometry)
    geom = geometry["geometry_mm"]
    accelerator = geometry["geometry_derivation"]["accelerator"]
    source = design.get("source_identity", {}).get("frozen_source", {})
    reflectron = design.get("reflectron", {})
    source_center = float(source.get("center_x_mm", math.nan))
    source_width = float(profile["source_release_full_width_mm"])
    stage1_voltage = float(reflectron.get("u_r1_v", math.nan))
    stage2_field = float(reflectron.get("f_r2_v_per_mm", math.nan))
    focus_to_reflectron = float(profile["focus_to_reflectron_mm"])
    if not (
        math.isfinite(source_center)
        and 0.0 < source_center < d1
        and math.isfinite(source_width)
        and source_width > 0.0
        and math.isfinite(stage1_voltage)
        and stage1_voltage > 0.0
        and math.isfinite(stage2_field)
        and stage2_field > 0.0
        and math.isfinite(focus_to_reflectron)
        and focus_to_reflectron > 0.0
    ):
        raise ContractError("three-zone T5 source or reflectron mapping is invalid")

    total_l23 = d2 + d3
    geom["L_accel"] = d1 + total_l23
    geom["accelerator_repeller_z"] = plane_values["repeller"]
    geom["accelerator_grid1_z"] = plane_values["intermediate1"]
    geom["accelerator_grid2_z"] = plane_values["exit"]
    geom["accelerator_focus_z"] = axial_translation_z_mm
    geom["L_flight"] = focus_to_reflectron
    geometry["accelerator_topology"] = {
        "topology_id": topology["topology_id"],
        "planes_global_z_mm": dict(plane_values),
        "potentials_v": dict(potential_values),
    }
    geometry["electrodes_V"].update(
        {
            "repeller": potential_values["repeller"],
            "grid1": potential_values["intermediate1"],
            "intermediate2": potential_values["intermediate2"],
            "grid2": potential_values["exit"],
            "midgrid": stage1_voltage,
            "backplate": stage1_voltage
            + stage2_field * float(geom["L_stage2"]),
        }
    )
    geometry["particle_source"]["center_z_mm"] = (
        plane_values["repeller"] + source_center
    )
    geometry["particle_source"]["center_z_rule"] = (
        "accelerator_topology.planes_global_z_mm.repeller + "
        "geometry_derivation.accelerator.source_center_from_repeller_mm"
    )
    geometry["particle_source"]["size_z_mm"] = source_width
    # The catalog invariant uses d2/ring_count only as a non-overlap guard.
    # In the three-zone realization its physical span is zone2+zone3.
    accelerator["d1_mm"] = d1
    accelerator["d2_mm"] = total_l23
    if profile.get("design_overrides"):
        try:
            geometry, _ = compile_design_overrides(
                geometry, profile["design_overrides"], catalog=design_catalog
            )
        except (KeyError, TypeError, ValueError) as error:
            raise ContractError(
                f"three-zone realization compilation failed: {error}"
            ) from error
        # The design compiler returns a fresh resolved object.  Rebind these
        # handles before restoring the design-owned longitudinal topology;
        # otherwise the restoration mutates the discarded pre-override map.
        geom = geometry["geometry_mm"]
        accelerator = geometry["geometry_derivation"]["accelerator"]
    ring_placement = _derive_three_zone_ring_placement(
        profile,
        plane_values,
        ring_count=int(geometry["rings"]["accelerator_count"]),
        ring_thickness_mm=float(geom["accelerator_ring_thickness"]),
    )
    if ring_placement is not None:
        geometry["rings"]["accelerator_placement"] = ring_placement
    accelerator.clear()
    accelerator.update(
        {
            "topology_id": profile["topology_id"],
            "geometry_id": profile["geometry_id"],
            "d1_mm": d1,
            "d2_mm": total_l23,
            "zone2_length_mm": d2,
            "zone3_length_mm": d3,
            "canonical_repeller_z_mm": plane_values["repeller"],
            "canonical_grid1_z_mm": plane_values["intermediate1"],
            "canonical_intermediate2_z_mm": plane_values["intermediate2"],
            "canonical_grid2_z_mm": plane_values["exit"],
            "canonical_focus_z_mm": axial_translation_z_mm,
            "focus_drift_after_grid2_mm": focus_drift,
            "source_center_from_repeller_mm": source_center,
            "source_release_full_width_mm": source_width,
            "rule": (
                "Consume the hash-bound three-zone design and preserve its "
                "exact four-plane topology."
            ),
            "realization_id": profile.get("accelerator_realization_id", "square_3d"),
        }
    )
    reflectron_derivation = geometry["geometry_derivation"]["reflectron"]
    reflectron_derivation.update(
        {
            "model_id": "oatof.three_zone_reflectron.v1",
            "total_field_free_length_mm": 2.0 * focus_to_reflectron,
            "outbound_field_free_length_mm": focus_to_reflectron,
            "return_field_free_length_mm": focus_to_reflectron,
            "stage1_length_mm": float(geom["L_stage1"]),
            "stage1_voltage_drop_V": stage1_voltage,
            "stage2_field_V_per_mm": stage2_field,
            "nominal_energy_per_charge_V": float(
                source["nominal_energy_per_charge_v"]
            ),
            "source_release_full_width_mm": source_width,
            "rule": (
                "Consume the hash-bound design U_R1 and F_R2; retain "
                "the published reflectron lengths."
            ),
        }
    )
    derive_shield_bounds(
        geometry, derive_accelerator_outer_envelope_min_z(geometry)
    )
    if "working_point" in design:
        evidence_identity = {"source_working_point_sha256": design["working_point"]["sha256"]}
    elif "ideal_acceptance_evidence" in design:
        evidence_identity = {"ideal_acceptance_selected_design_id": design["ideal_acceptance_evidence"]["selected_design_id"]}
    elif "j2_evidence" in design:
        evidence_identity = {"j2_candidate_id": design["j2_evidence"]["candidate_id"]}
    else:
        raise ContractError("three-zone design source identity is missing")
    if "c3_j3_evidence" in design:
        evidence_identity["c3_physical_family"] = copy.deepcopy(design["c3_j3_evidence"])
    compilation = {
        "schema_version": 2,
        "role": "oa_tof_three_zone_layout_derivation",
        "method": profile["method"],
        "resolved_design": copy.deepcopy(design_binding),
        **evidence_identity,
        "changed_variables": [
            "three_zone_accelerator_topology",
            "source_release_full_width",
            "reflectron_voltage",
            *(["accelerator_ring_placement"] if ring_placement is not None else []),
        ],
        "rebuild_effects": [
            "accelerator_geometry",
            "accelerator_voltage",
            "accelerator_axial_position",
            "reflectron_voltage",
        ],
        "accelerator_realization_id": profile.get(
            "accelerator_realization_id", "square_3d"
        ),
        "axial_translation_z_mm": axial_translation_z_mm,
        "simion_rebuild_plan": {
            "frontend_pa": True,
            "flight_tube_pa": True,
            "reflectron_pa": False,
        },
    }
    # Current provenance is explicit; archived layout dictionaries keep their
    # original bytes and are not normalized by this compiler.
    compilation["resolved_design_derivation_method"] = design["derivation_method"]
    return geometry, compilation
