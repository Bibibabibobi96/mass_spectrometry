"""Resolve and validate the electron-impact ion-source machine contract."""

from __future__ import annotations

import argparse
import copy
import json
import math
from pathlib import Path
from typing import Any, Mapping

from msplatform.contracts.machine_contracts import ContractError as MachineContractError
from msplatform.io import strict_json



class ContractError(ValueError):
    """Raised when the machine contract is not strict, valid JSON."""
















PROJECT_ID = "apertured_tube_electron_impact_ion_source"
MODEL_ID = "ei_source.long_thin_apertured_tube.yield_feasibility.v1"


def validate_baseline(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate the physical-input source without inventing defaults."""

    strict_json.require_exact_keys(
        raw,
        {
            "schema_version",
            "role",
            "project_id",
            "model_id",
            "capability",
            "geometry_mm",
            "electrodes_V",
            "gas",
            "ionization",
            "electron_source",
        },
        "baseline",
     error_type=ContractError)
    if raw["schema_version"] != 1:
        raise ContractError("baseline.schema_version must equal 1")
    if raw["role"] != "electron_impact_ion_source_physical_baseline":
        raise ContractError("baseline.role identity mismatch")
    if raw["project_id"] != PROJECT_ID or raw["model_id"] != MODEL_ID:
        raise ContractError("baseline project/model identity mismatch")

    capability = strict_json.require_dict(raw["capability"], "baseline.capability", error_type=ContractError)
    strict_json.require_exact_keys(
        capability, {"id", "heavy_ion_source_claim_allowed"}, "baseline.capability"
    , error_type=ContractError)
    if capability["id"] != "electron_impact_ionization_yield_feasibility":
        raise ContractError("baseline.capability.id identity mismatch")
    if strict_json.require_bool(
        capability["heavy_ion_source_claim_allowed"],
        "baseline.capability.heavy_ion_source_claim_allowed",
     error_type=ContractError):
        raise ContractError("prototype contract must not claim a heavy-ion source")

    geometry = strict_json.require_dict(raw["geometry_mm"], "baseline.geometry_mm", error_type=ContractError)
    geometry_keys = {
        "tube_bore_radius",
        "cathode_anode_path_length",
        "electrode_disk_thickness",
        "electrode_aperture_radius",
        "boolean_hole_overshoot_each_side",
        "release_volume_radius",
        "release_volume_length",
        "release_volume_start_z",
        "collector_capture_backoff",
    }
    strict_json.require_exact_keys(geometry, geometry_keys, "baseline.geometry_mm", error_type=ContractError)
    for key in geometry_keys:
        strict_json.require_number(
            geometry[key],
            f"baseline.geometry_mm.{key}",
            minimum=0.0,
            strict_minimum=True,
         error_type=ContractError)
    if geometry["electrode_aperture_radius"] >= geometry["tube_bore_radius"]:
        raise ContractError("electrode aperture must be inside the tube bore")
    if geometry["release_volume_radius"] > geometry["electrode_aperture_radius"]:
        raise ContractError("release volume radius must fit through the aperture")
    release_end = (
        geometry["release_volume_start_z"] + geometry["release_volume_length"]
    )
    if release_end >= geometry["cathode_anode_path_length"]:
        raise ContractError("release volume must remain inside the path length")
    if geometry["collector_capture_backoff"] >= geometry["cathode_anode_path_length"]:
        raise ContractError("collector backoff must be smaller than the path length")

    electrodes = strict_json.require_dict(raw["electrodes_V"], "baseline.electrodes_V", error_type=ContractError)
    strict_json.require_exact_keys(electrodes, {"cathode", "anode"}, "baseline.electrodes_V", error_type=ContractError)
    cathode = strict_json.require_number(electrodes["cathode"], "baseline.electrodes_V.cathode", error_type=ContractError)
    anode = strict_json.require_number(electrodes["anode"], "baseline.electrodes_V.anode", error_type=ContractError)
    if anode <= cathode:
        raise ContractError("anode voltage must exceed cathode voltage")

    gas = strict_json.require_dict(raw["gas"], "baseline.gas", error_type=ContractError)
    strict_json.require_exact_keys(
        gas, {"neutral_number_density_per_m3", "relative_permittivity"}, "baseline.gas"
    , error_type=ContractError)
    strict_json.require_number(
        gas["neutral_number_density_per_m3"],
        "baseline.gas.neutral_number_density_per_m3",
        minimum=0.0,
        strict_minimum=True,
     error_type=ContractError)
    strict_json.require_number(
        gas["relative_permittivity"],
        "baseline.gas.relative_permittivity",
        minimum=1.0,
     error_type=ContractError)

    ionization = strict_json.require_dict(raw["ionization"], "baseline.ionization", error_type=ContractError)
    ionization_keys = {
        "cross_section_m2",
        "primary_energy_loss_eV",
        "release_secondary_electron",
        "release_ionized_particle",
        "release_primary_electron",
        "count_all_collisions",
        "count_ionization_collisions",
        "collision_detection",
    }
    strict_json.require_exact_keys(ionization, ionization_keys, "baseline.ionization", error_type=ContractError)
    strict_json.require_number(
        ionization["cross_section_m2"],
        "baseline.ionization.cross_section_m2",
        minimum=0.0,
        strict_minimum=True,
     error_type=ContractError)
    strict_json.require_number(
        ionization["primary_energy_loss_eV"],
        "baseline.ionization.primary_energy_loss_eV",
        minimum=0.0,
        strict_minimum=True,
     error_type=ContractError)
    for key in (
        "release_secondary_electron",
        "release_ionized_particle",
        "release_primary_electron",
        "count_all_collisions",
        "count_ionization_collisions",
    ):
        strict_json.require_bool(ionization[key], f"baseline.ionization.{key}", error_type=ContractError)
    if ionization["release_ionized_particle"]:
        raise ContractError("this prototype must not enable heavy-ion release")
    if not ionization["release_primary_electron"]:
        raise ContractError("primary-electron release must remain enabled")
    if (
        strict_json.require_string(
            ionization["collision_detection"],
            "baseline.ionization.collision_detection",
         error_type=ContractError)
        != "NullCollisionMethodColdGasApproximation"
    ):
        raise ContractError("unsupported collision detection method")

    source = strict_json.require_dict(raw["electron_source"], "baseline.electron_source", error_type=ContractError)
    strict_json.require_exact_keys(
        source, {"release_velocity_m_per_s", "velocity_distribution"}, "source"
    , error_type=ContractError)
    velocity = source["release_velocity_m_per_s"]
    if not isinstance(velocity, list) or len(velocity) != 3:
        raise ContractError("release_velocity_m_per_s must contain x/y/z")
    components = [
        strict_json.require_number(item, f"release_velocity_m_per_s[{index}]", error_type=ContractError)
        for index, item in enumerate(velocity)
    ]
    if math.sqrt(sum(item * item for item in components)) <= 0.0:
        raise ContractError("release velocity magnitude must be positive")
    if source["velocity_distribution"] != "fixed":
        raise ContractError("unsupported velocity distribution")
    return raw


def validate_modes(raw: dict[str, Any]) -> dict[str, Any]:
    """Validate the finite set of supported numerical modes."""

    strict_json.require_exact_keys(
        raw, {"schema_version", "role", "project_id", "modes"}, "numerical modes"
    , error_type=ContractError)
    if raw["schema_version"] != 1:
        raise ContractError("numerical_modes.schema_version must equal 1")
    if raw["role"] != "electron_impact_ion_source_numerical_modes":
        raise ContractError("numerical_modes.role identity mismatch")
    if raw["project_id"] != PROJECT_ID:
        raise ContractError("numerical_modes.project_id identity mismatch")
    modes = strict_json.require_dict(raw["modes"], "numerical_modes.modes", error_type=ContractError)
    if set(modes) != {"build_only_smoke", "functional_reference"}:
        raise ContractError("numerical mode identities are fixed and exhaustive")
    for mode_id, value in modes.items():
        mode = strict_json.require_dict(value, f"mode.{mode_id}", error_type=ContractError)
        strict_json.require_exact_keys(
            mode,
            {
                "execution_mode",
                "evidence_kind",
                "minimum_evidence_particle_count",
                "mesh",
                "time_ns",
                "solver",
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
                raise ContractError("build-only smoke must not declare a functional particle minimum")
        elif strict_json.require_positive_integer(
            minimum_count, f"mode.{mode_id}.minimum_evidence_particle_count"
        , error_type=ContractError) < 100:
            raise ContractError("functional evidence minimum must be at least N=100")
        strict_json.require_string(mode["evidence_kind"], f"mode.{mode_id}.evidence_kind", error_type=ContractError)

        mesh = strict_json.require_dict(mode["mesh"], f"mode.{mode_id}.mesh", error_type=ContractError)
        strict_json.require_exact_keys(mesh, {"automatic_level"}, f"mode.{mode_id}.mesh", error_type=ContractError)
        level = strict_json.require_positive_integer(
            mesh["automatic_level"], f"mode.{mode_id}.mesh.automatic_level"
        , error_type=ContractError)
        if level > 9:
            raise ContractError("mesh automatic level must be in [1, 9]")

        time_ns = strict_json.require_dict(mode["time_ns"], f"mode.{mode_id}.time_ns", error_type=ContractError)
        strict_json.require_exact_keys(time_ns, {"end", "step"}, f"mode.{mode_id}.time_ns", error_type=ContractError)
        end_ns = strict_json.require_number(
            time_ns["end"],
            f"mode.{mode_id}.time_ns.end",
            minimum=0.0,
            strict_minimum=True,
         error_type=ContractError)
        step_ns = strict_json.require_number(
            time_ns["step"],
            f"mode.{mode_id}.time_ns.step",
            minimum=0.0,
            strict_minimum=True,
         error_type=ContractError)
        if step_ns > end_ns:
            raise ContractError("time step must not exceed the end time")

        solver = strict_json.require_dict(mode["solver"], f"mode.{mode_id}.solver", error_type=ContractError)
        strict_json.require_exact_keys(
            solver, {"time_integrator", "strict_time_steps"}, f"mode.{mode_id}.solver"
        , error_type=ContractError)
        if solver["time_integrator"] != "BDF":
            raise ContractError("only the validated BDF integrator is supported")
        strict_json.require_bool(
            solver["strict_time_steps"], f"mode.{mode_id}.solver.strict_time_steps"
        , error_type=ContractError)

        reporting = strict_json.require_dict(mode["reporting"], f"mode.{mode_id}.reporting", error_type=ContractError)
        strict_json.require_exact_keys(
            reporting,
            {"maximum_trajectory_curves", "figure_dpi"},
            f"mode.{mode_id}.reporting",
         error_type=ContractError)
        strict_json.require_positive_integer(
            reporting["maximum_trajectory_curves"],
            f"mode.{mode_id}.reporting.maximum_trajectory_curves",
         error_type=ContractError)
        strict_json.require_positive_integer(
            reporting["figure_dpi"], f"mode.{mode_id}.reporting.figure_dpi"
        , error_type=ContractError)
    return raw


def resolve_contract(
    baseline: dict[str, Any],
    modes: dict[str, Any],
    mode_id: str,
    evidence_particle_count: int | None,
) -> dict[str, Any]:
    """Combine physical baseline and one named numerical mode."""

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
    if selected["execution_mode"] == "full":
        if evidence_particle_count is None:
            raise ContractError("functional mode requires an evidence particle count")
        if evidence_particle_count < minimum_count:
            raise ContractError(
                f"N={evidence_particle_count} is below the functional minimum "
                f"N={minimum_count}"
            )
    evidence = {
        "requested_particle_count": evidence_particle_count,
        "minimum_particle_count": minimum_count,
        "scope": selected["evidence_kind"],
    }
    return {
        "schema_version": 1,
        "role": "electron_impact_ion_source_resolved_contract",
        "project_id": PROJECT_ID,
        "model_id": MODEL_ID,
        "selected_mode_id": mode_id,
        "physical": baseline,
        "numerical": selected,
        "evidence": evidence,
    }


def write_json(path: Path, value: dict[str, Any]) -> None:
    """Write deterministic UTF-8 JSON."""

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, indent=2, ensure_ascii=False, allow_nan=False) + "\n",
        encoding="utf-8",
    )


def build_parser() -> argparse.ArgumentParser:
    """Build the command-line interface."""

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
        if args.check is not None:
            existing = strict_json.load_json_object(args.check, error_type=ContractError)
            if existing != resolved:
                raise ContractError(f"stale resolved contract: {args.check}")
        if args.output is not None:
            write_json(args.output, resolved)
        if args.check is None and args.output is None:
            print(json.dumps(resolved, indent=2, ensure_ascii=False))
    except ContractError as exc:
        print(f"ERROR: {exc}")
        return 2
    return 0



def resolve_ei_build_request(baseline: Mapping[str, Any], modes: Mapping[str, Any], *, mode_id: str,
                             evidence_particle_count: int | None = None) -> dict:
    """Resolve exactly the same build-only applicability for query and execution."""
    resolved = resolve_contract(copy.deepcopy(dict(baseline)), copy.deepcopy(dict(modes)),
                                mode_id, evidence_particle_count)
    if resolved["numerical"]["execution_mode"] != "build_only":
        raise MachineContractError("build_ei_model currently implements only the selected build_only mode")
    return resolved

if __name__ == "__main__":
    raise SystemExit(main())
