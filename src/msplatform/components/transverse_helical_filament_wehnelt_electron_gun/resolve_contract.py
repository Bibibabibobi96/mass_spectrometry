"""Resolve and validate the Wehnelt electron-gun machine contract."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Any

from msplatform.io import strict_json

from msplatform.contracts.particle_physics import (
    ELECTRON_MASS_KG,
    ELECTRON_MASS_U,
    ELECTRON_CONSTANTS,
    ELEMENTARY_CHARGE_C,
)
from msplatform.io.file_identity import canonical_json_sha256


class ContractError(ValueError):
    """Raised when the machine contract is not strict, valid JSON."""
















PROJECT_ID = "transverse_helical_filament_wehnelt_electron_gun"
MODEL_ID = "wehnelt.transverse_helical_filament.thermal_transport.v1"


def contract_sha256(value: dict[str, Any]) -> str:
    """Return the SHA-256 of one canonical JSON contract."""

    try:
        return canonical_json_sha256(value)
    except ValueError as error:
        # Preserve this resolver's native JSON error type/message for callers.
        if isinstance(error.__cause__, (TypeError, ValueError)):
            raise error.__cause__ from None
        raise


def validate_baseline(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate the physical baseline without inserting defaults."""

    strict_json.require_exact_keys(
        raw,
        {
            "schema_version",
            "role",
            "project_id",
            "model_id",
            "constants_authority",
            "capability",
            "coordinate_convention",
            "filament",
            "particle",
            "emission_model",
            "terminal_outcomes",
            "geometry_mm",
            "electrodes_V",
            "usable_final_state_metric",
        },
        "baseline",
     error_type=ContractError)
    if raw["schema_version"] != 1:
        raise ContractError("baseline.schema_version must equal 1")
    if raw["role"] != "wehnelt_electron_gun_physical_baseline":
        raise ContractError("baseline.role identity mismatch")
    if raw["project_id"] != PROJECT_ID or raw["model_id"] != MODEL_ID:
        raise ContractError("baseline project/model identity mismatch")
    if (
        raw["constants_authority"]
        != ELECTRON_CONSTANTS["version"]
    ):
        raise ContractError("baseline constants authority mismatch")

    capability = strict_json.require_dict(raw["capability"], "baseline.capability", error_type=ContractError)
    strict_json.require_exact_keys(
        capability,
        {
            "id",
            "imaging_quality_claim_allowed",
        },
        "baseline.capability",
     error_type=ContractError)
    if capability["id"] != "wehnelt_thermal_electron_transport":
        raise ContractError("baseline.capability.id identity mismatch")
    if strict_json.require_bool(
        capability["imaging_quality_claim_allowed"],
        "baseline.capability.imaging_quality_claim_allowed",
     error_type=ContractError):
        raise ContractError("the transverse prototype cannot claim imaging quality")

    coordinate = strict_json.require_dict(
        raw["coordinate_convention"], "baseline.coordinate_convention"
    , error_type=ContractError)
    strict_json.require_exact_keys(
        coordinate,
        {
            "frame_id",
            "units",
            "origin",
            "beam_axis",
            "filament_helix_axis",
            "handedness",
        },
        "baseline.coordinate_convention",
     error_type=ContractError)
    if (
        coordinate["frame_id"] != "wehnelt_electron_gun_component"
        or coordinate["units"] != "mm"
        or coordinate["beam_axis"] != "+z"
        or coordinate["filament_helix_axis"] != "+x"
        or coordinate["handedness"] != "right_handed"
    ):
        raise ContractError("unsupported Wehnelt coordinate convention")
    strict_json.require_string(coordinate["origin"], "baseline.coordinate_convention.origin", error_type=ContractError)

    filament = strict_json.require_dict(raw["filament"], "baseline.filament", error_type=ContractError)
    strict_json.require_exact_keys(
        filament,
        {
            "material_identity",
            "material_model_scope",
            "coil_major_radius_mm",
            "wire_radius_mm",
            "turn_count",
            "axial_pitch_mm",
            "axis_center_z_mm",
            "temperature_K",
        },
        "baseline.filament",
     error_type=ContractError)
    if filament["material_identity"] != "tungsten":
        raise ContractError("the current filament material must remain tungsten")
    if (
        filament["material_model_scope"]
        != "identity_only_no_thermionic_current_model"
    ):
        raise ContractError("unsupported filament material-model scope")
    for key in (
        "coil_major_radius_mm",
        "wire_radius_mm",
        "axial_pitch_mm",
        "temperature_K",
    ):
        strict_json.require_number(
            filament[key],
            f"baseline.filament.{key}",
            minimum=0.0,
            strict_minimum=True,
         error_type=ContractError)
    strict_json.require_number(
        filament["axis_center_z_mm"], "baseline.filament.axis_center_z_mm"
    , error_type=ContractError)
    strict_json.require_positive_integer(
        filament["turn_count"], "baseline.filament.turn_count"
    , error_type=ContractError)
    particle = strict_json.require_dict(raw["particle"], "baseline.particle", error_type=ContractError)
    strict_json.require_exact_keys(
        particle,
        {"species_id", "mass_kg", "mass_u", "charge_state", "charge_C"},
        "baseline.particle",
     error_type=ContractError)
    if particle["species_id"] != "electron":
        raise ContractError("the current particle species must remain electron")
    mass_kg = strict_json.require_number(
        particle["mass_kg"],
        "baseline.particle.mass_kg",
        minimum=0.0,
        strict_minimum=True,
     error_type=ContractError)
    mass_u = strict_json.require_number(
        particle["mass_u"],
        "baseline.particle.mass_u",
        minimum=0.0,
        strict_minimum=True,
     error_type=ContractError)
    if mass_kg != ELECTRON_MASS_KG or mass_u != ELECTRON_MASS_U:
        raise ContractError("electron masses must match the common CODATA authority")
    if particle["charge_state"] != -1:
        raise ContractError("the current electron charge state must remain -1")
    charge = strict_json.require_number(
        particle["charge_C"], "baseline.particle.charge_C"
    , error_type=ContractError)
    if charge != -ELEMENTARY_CHARGE_C:
        raise ContractError("electron charge must match the common exact authority")

    emission = strict_json.require_dict(raw["emission_model"], "baseline.emission_model", error_type=ContractError)
    strict_json.require_exact_keys(
        emission,
        {
            "release_surface_role",
            "velocity_distribution",
            "particle_weighting",
            "physical_particle_weight_available",
            "beam_current_supported",
        },
        "baseline.emission_model",
     error_type=ContractError)
    if (
        emission["release_surface_role"] != "entire_filament_surface"
        or emission["velocity_distribution"] != "Thermal"
        or emission["particle_weighting"] != "unweighted_test_particles"
    ):
        raise ContractError("unsupported current emission-model assumption")
    if strict_json.require_bool(
        emission["physical_particle_weight_available"],
        "baseline.emission_model.physical_particle_weight_available",
     error_type=ContractError):
        raise ContractError("the current test particles have no physical weight")
    if strict_json.require_bool(
        emission["beam_current_supported"],
        "baseline.emission_model.beam_current_supported",
     error_type=ContractError):
        raise ContractError("unweighted test particles cannot support beam current")

    terminal = strict_json.require_dict(
        raw["terminal_outcomes"], "baseline.terminal_outcomes"
    , error_type=ContractError)
    strict_json.require_exact_keys(
        terminal,
        {
            "wall_condition",
            "nonfinite_final_position_outcome",
            "wall_loss_attribution_supported",
        },
        "baseline.terminal_outcomes",
     error_type=ContractError)
    if (
        terminal["wall_condition"] != "Freeze"
        or terminal["nonfinite_final_position_outcome"]
        != "unclassified_terminal_state"
    ):
        raise ContractError("unsupported terminal-outcome assumption")
    if strict_json.require_bool(
        terminal["wall_loss_attribution_supported"],
        "baseline.terminal_outcomes.wall_loss_attribution_supported",
     error_type=ContractError):
        raise ContractError("the current model cannot attribute wall-resolved losses")

    geometry = strict_json.require_dict(raw["geometry_mm"], "baseline.geometry_mm", error_type=ContractError)
    geometry_keys = {
        "wehnelt_skirt_below_reference",
        "wehnelt_cavity_reference_height",
        "wehnelt_cavity_ceiling_gap",
        "wehnelt_front_wall_thickness",
        "wehnelt_cavity_radius",
        "wehnelt_outer_radius",
        "wehnelt_aperture_radius",
        "wehnelt_to_anode_gap",
        "anode_outer_radius",
        "anode_aperture_radius",
        "anode_thickness",
        "post_anode_drift",
        "vacuum_domain_radius",
        "vacuum_margin_below_wehnelt",
        "electrode_chamfer_distance",
        "boolean_tool_overshoot_each_side",
    }
    strict_json.require_exact_keys(geometry, geometry_keys, "baseline.geometry_mm", error_type=ContractError)
    for key in geometry_keys:
        strict_json.require_number(
            geometry[key],
            f"baseline.geometry_mm.{key}",
            minimum=0.0,
            strict_minimum=True,
         error_type=ContractError)
    if not (
        geometry["wehnelt_aperture_radius"]
        < geometry["wehnelt_cavity_radius"]
        < geometry["wehnelt_outer_radius"]
        < geometry["vacuum_domain_radius"]
    ):
        raise ContractError("Wehnelt radial geometry is not nested")
    if not (
        geometry["anode_aperture_radius"]
        < geometry["anode_outer_radius"]
        < geometry["vacuum_domain_radius"]
    ):
        raise ContractError("anode radial geometry is not nested")
    if geometry["electrode_chamfer_distance"] >= min(
        geometry["wehnelt_aperture_radius"],
        geometry["anode_aperture_radius"],
    ):
        raise ContractError("chamfer distance must remain below both apertures")

    electrodes = strict_json.require_dict(raw["electrodes_V"], "baseline.electrodes_V", error_type=ContractError)
    strict_json.require_exact_keys(
        electrodes, {"cathode", "wehnelt", "anode"}, "baseline.electrodes_V"
    , error_type=ContractError)
    cathode = strict_json.require_number(
        electrodes["cathode"], "baseline.electrodes_V.cathode"
    , error_type=ContractError)
    wehnelt = strict_json.require_number(
        electrodes["wehnelt"], "baseline.electrodes_V.wehnelt"
    , error_type=ContractError)
    anode = strict_json.require_number(electrodes["anode"], "baseline.electrodes_V.anode", error_type=ContractError)
    if not wehnelt < cathode < anode:
        raise ContractError("electrode ordering must remain Wehnelt < cathode < anode")

    metric = strict_json.require_dict(
        raw["usable_final_state_metric"],
        "baseline.usable_final_state_metric",
     error_type=ContractError)
    strict_json.require_exact_keys(
        metric,
        {
            "valid_state_rule",
            "usable_energy_min_eV",
            "usable_energy_max_eV",
            "historical_value_is_current_evidence",
        },
        "baseline.usable_final_state_metric",
     error_type=ContractError)
    if metric["valid_state_rule"] != "finite_final_particle_position":
        raise ContractError("unsupported usable-final-state validity rule")
    minimum_energy = strict_json.require_number(
        metric["usable_energy_min_eV"],
        "baseline.usable_final_state_metric.usable_energy_min_eV",
        minimum=0.0,
     error_type=ContractError)
    maximum_energy = strict_json.require_number(
        metric["usable_energy_max_eV"],
        "baseline.usable_final_state_metric.usable_energy_max_eV",
        minimum=0.0,
        strict_minimum=True,
     error_type=ContractError)
    if minimum_energy >= maximum_energy:
        raise ContractError("usable energy interval must be increasing")
    if strict_json.require_bool(
        metric["historical_value_is_current_evidence"],
        "baseline.usable_final_state_metric.historical_value_is_current_evidence",
     error_type=ContractError):
        raise ContractError("the historical value is not current usable-state evidence")
    return raw


def _validate_mode(mode_id: str, mode: dict[str, Any]) -> None:
    strict_json.require_exact_keys(
        mode,
        {
            "execution_mode",
            "evidence_kind",
            "minimum_evidence_particle_count",
            "mesh",
            "particle_time_ns",
            "particle_sampling",
            "reporting",
        },
        f"mode.{mode_id}",
     error_type=ContractError)
    expected_execution = "build_only" if mode_id == "build_only_smoke" else "full"
    if mode["execution_mode"] != expected_execution:
        raise ContractError(f"mode.{mode_id}.execution_mode mismatch")
    minimum_count = mode["minimum_evidence_particle_count"]
    if mode_id == "build_only_smoke":
        if minimum_count is not None:
            raise ContractError("build-only smoke must remain evidence-ineligible")
    elif strict_json.require_positive_integer(
        minimum_count, f"mode.{mode_id}.minimum_evidence_particle_count"
    , error_type=ContractError) < 100:
        raise ContractError("functional evidence minimum must be at least N=100")
    strict_json.require_string(mode["evidence_kind"], f"mode.{mode_id}.evidence_kind", error_type=ContractError)

    mesh = strict_json.require_dict(mode["mesh"], f"mode.{mode_id}.mesh", error_type=ContractError)
    strict_json.require_exact_keys(
        mesh,
        {
            "automatic_level",
            "filament_surface_hmax_mm",
            "filament_surface_hmin_mm",
            "maximum_element_growth_rate",
            "element_type",
        },
        f"mode.{mode_id}.mesh",
     error_type=ContractError)
    level = strict_json.require_positive_integer(
        mesh["automatic_level"], f"mode.{mode_id}.mesh.automatic_level"
    , error_type=ContractError)
    if level > 9:
        raise ContractError("mesh automatic level must be in [1, 9]")
    hmax = strict_json.require_number(
        mesh["filament_surface_hmax_mm"],
        f"mode.{mode_id}.mesh.filament_surface_hmax_mm",
        minimum=0.0,
        strict_minimum=True,
     error_type=ContractError)
    hmin = strict_json.require_number(
        mesh["filament_surface_hmin_mm"],
        f"mode.{mode_id}.mesh.filament_surface_hmin_mm",
        minimum=0.0,
        strict_minimum=True,
     error_type=ContractError)
    if hmin > hmax:
        raise ContractError("filament mesh hmin must not exceed hmax")
    strict_json.require_number(
        mesh["maximum_element_growth_rate"],
        f"mode.{mode_id}.mesh.maximum_element_growth_rate",
        minimum=1.0,
     error_type=ContractError)
    if mesh["element_type"] != "FreeTet":
        raise ContractError("the current mesh element type must remain FreeTet")

    time = strict_json.require_dict(mode["particle_time_ns"], f"mode.{mode_id}.particle_time_ns", error_type=ContractError)
    strict_json.require_exact_keys(
        time, {"start", "step", "end"}, f"mode.{mode_id}.particle_time_ns"
    , error_type=ContractError)
    start = strict_json.require_number(time["start"], f"mode.{mode_id}.particle_time_ns.start", error_type=ContractError)
    step = strict_json.require_number(
        time["step"],
        f"mode.{mode_id}.particle_time_ns.step",
        minimum=0.0,
        strict_minimum=True,
     error_type=ContractError)
    end = strict_json.require_number(
        time["end"],
        f"mode.{mode_id}.particle_time_ns.end",
        minimum=0.0,
        strict_minimum=True,
     error_type=ContractError)
    if start != 0.0 or step > end:
        raise ContractError("particle time range must start at zero with step <= end")

    sampling = strict_json.require_dict(
        mode["particle_sampling"], f"mode.{mode_id}.particle_sampling"
    , error_type=ContractError)
    strict_json.require_exact_keys(
        sampling,
        {"random_seed", "seed_control", "reproducible_particle_realization"},
        f"mode.{mode_id}.particle_sampling",
     error_type=ContractError)
    if sampling["random_seed"] is not None:
        raise ContractError("the current COMSOL particle sample has no frozen seed")
    if sampling["seed_control"] != "comsol_default_unfrozen":
        raise ContractError("unsupported particle seed-control policy")
    if strict_json.require_bool(
        sampling["reproducible_particle_realization"],
        f"mode.{mode_id}.particle_sampling.reproducible_particle_realization",
     error_type=ContractError):
        raise ContractError("an unfrozen COMSOL seed is not reproducible")

    reporting = strict_json.require_dict(mode["reporting"], f"mode.{mode_id}.reporting", error_type=ContractError)
    strict_json.require_exact_keys(
        reporting,
        {
            "field_image_width_px",
            "field_image_height_px",
            "trajectory_image_width_px",
            "trajectory_image_height_px",
            "electrostatic_axis_samples_z_mm",
        },
        f"mode.{mode_id}.reporting",
     error_type=ContractError)
    for key in (
        "field_image_width_px",
        "field_image_height_px",
        "trajectory_image_width_px",
        "trajectory_image_height_px",
    ):
        strict_json.require_positive_integer(reporting[key], f"mode.{mode_id}.reporting.{key}", error_type=ContractError)
    samples = reporting["electrostatic_axis_samples_z_mm"]
    if not isinstance(samples, list) or not samples:
        raise ContractError("electrostatic axis samples must be a non-empty array")
    parsed = [
        strict_json.require_number(value, f"mode.{mode_id}.reporting.axis_sample[{index}]", error_type=ContractError)
        for index, value in enumerate(samples)
    ]
    if parsed != sorted(set(parsed)):
        raise ContractError("electrostatic axis samples must be unique and increasing")


def validate_modes(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate the finite numerical-mode set."""

    strict_json.require_exact_keys(
        raw, {"schema_version", "role", "project_id", "modes"}, "numerical modes"
    , error_type=ContractError)
    if raw["schema_version"] != 1:
        raise ContractError("numerical_modes.schema_version must equal 1")
    if raw["role"] != "wehnelt_electron_gun_numerical_modes":
        raise ContractError("numerical_modes.role identity mismatch")
    if raw["project_id"] != PROJECT_ID:
        raise ContractError("numerical_modes.project_id identity mismatch")
    modes = strict_json.require_dict(raw["modes"], "numerical_modes.modes", error_type=ContractError)
    if set(modes) != {"build_only_smoke", "functional_reference"}:
        raise ContractError("numerical mode identities are fixed and exhaustive")
    for mode_id, mode in modes.items():
        _validate_mode(mode_id, strict_json.require_dict(mode, f"mode.{mode_id}", error_type=ContractError))
    return raw


def derive_geometry(baseline: dict[str, Any]) -> dict[str, float]:
    """Derive all shared axial coordinates once from the physical baseline."""

    filament = baseline["filament"]
    geometry = baseline["geometry_mm"]
    coil_length = float(filament["turn_count"]) * float(
        filament["axial_pitch_mm"]
    )
    wehnelt_bottom = -float(geometry["wehnelt_skirt_below_reference"])
    wehnelt_ceiling = float(geometry["wehnelt_cavity_reference_height"]) + float(
        geometry["wehnelt_cavity_ceiling_gap"]
    )
    wehnelt_top = wehnelt_ceiling + float(
        geometry["wehnelt_front_wall_thickness"]
    )
    anode_bottom = wehnelt_top + float(geometry["wehnelt_to_anode_gap"])
    anode_top = anode_bottom + float(geometry["anode_thickness"])
    domain_bottom = wehnelt_bottom - float(
        geometry["vacuum_margin_below_wehnelt"]
    )
    domain_top = anode_top + float(geometry["post_anode_drift"])
    radial_extent = float(filament["coil_major_radius_mm"]) + float(
        filament["wire_radius_mm"]
    )
    if (
        float(filament["axis_center_z_mm"]) - radial_extent <= wehnelt_bottom
        or float(filament["axis_center_z_mm"]) + radial_extent >= wehnelt_ceiling
    ):
        raise ContractError("filament does not fit inside the Wehnelt cavity")
    return {
        "coil_length_mm": coil_length,
        "coil_x_min_mm": -coil_length / 2.0,
        "coil_x_max_mm": coil_length / 2.0,
        "wehnelt_bottom_z_mm": wehnelt_bottom,
        "wehnelt_cavity_ceiling_z_mm": wehnelt_ceiling,
        "wehnelt_top_z_mm": wehnelt_top,
        "anode_bottom_z_mm": anode_bottom,
        "anode_top_z_mm": anode_top,
        "vacuum_domain_bottom_z_mm": domain_bottom,
        "vacuum_domain_top_z_mm": domain_top,
    }


def resolve_contract(
    baseline: dict[str, Any],
    modes: dict[str, Any],
    mode_id: str,
    evidence_particle_count: int | None,
) -> dict[str, Any]:
    """Combine physical input and one named numerical mode."""

    validate_baseline(baseline)
    validate_modes(modes)
    if mode_id not in modes["modes"]:
        raise ContractError(f"unknown numerical mode: {mode_id}")
    selected = modes["modes"][mode_id]
    if evidence_particle_count is not None:
        evidence_particle_count = strict_json.require_positive_integer(
            evidence_particle_count, "evidence_particle_count"
        , error_type=ContractError)
    minimum_count = selected["minimum_evidence_particle_count"]
    if evidence_particle_count is None:
        raise ContractError("every mode requires an explicit particle count")
    if minimum_count is not None and evidence_particle_count < minimum_count:
        raise ContractError(
            f"N={evidence_particle_count} is below the functional minimum "
            f"N={minimum_count}"
        )

    return {
        "schema_version": 1,
        "role": "wehnelt_electron_gun_resolved_contract",
        "project_id": PROJECT_ID,
        "model_id": MODEL_ID,
        "selected_mode_id": mode_id,
        "source_identity": {
            "hash_algorithm": "SHA-256",
            "serialization": "canonical_json_sorted_keys_compact_utf8",
            "baseline_path": "config/baseline.json",
            "baseline_sha256": contract_sha256(baseline),
            "numerical_modes_path": "config/numerical_modes.json",
            "numerical_modes_sha256": contract_sha256(modes),
        },
        "physical": baseline,
        "derived_geometry_mm": derive_geometry(baseline),
        "numerical": selected,
        "evidence": {
            "requested_particle_count": evidence_particle_count,
            "minimum_particle_count": minimum_count,
            "scope": selected["evidence_kind"],
        },
    }


def write_json(path: Path, value: dict[str, Any]) -> None:
    """Write deterministic UTF-8 JSON."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
        newline="\n",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the resolver command-line interface."""

    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", type=Path, required=True)
    parser.add_argument("--modes", type=Path, required=True)
    parser.add_argument("--mode", required=True)
    parser.add_argument("--evidence-particle-count", type=int)
    parser.add_argument("--output", type=Path)
    parser.add_argument(
        "--check",
        type=Path,
        help="Require an existing resolved file to match canonical resolution.",
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    """Resolve, write, or freshness-check the contract."""

    args = build_parser().parse_args(argv)
    try:
        resolved = resolve_contract(
            strict_json.load_json_object(args.baseline, error_type=ContractError),
            strict_json.load_json_object(args.modes, error_type=ContractError),
            args.mode,
            args.evidence_particle_count,
        )
        if args.check is not None and strict_json.load_json_object(args.check, error_type=ContractError) != resolved:
            raise ContractError(f"stale resolved contract: {args.check}")
        if args.output is not None:
            write_json(args.output, resolved)
        if args.check is None and args.output is None:
            print(json.dumps(resolved, indent=2, ensure_ascii=False))
    except ContractError as exc:
        print(f"ERROR: {exc}")
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
