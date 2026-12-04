"""Resolve frozen mirror geometry and run its explicit analytic voltage search."""
from __future__ import annotations

import os
from msplatform.execution.context import python_runtime_version
from pathlib import Path
from msplatform.inputs.mr_physical_model import read_current_physical_model

import scipy

from msplatform.io.file_identity import file_sha256
from msplatform.components.multi_reflection_tof.mirror_l0 import derive_mirror_l0_slope_tolerance_per_v
from msplatform.applications.mr_mirror_search import map_l1_family_jobs, parallel_global_l0_family_search
from msplatform.components.multi_reflection_tof.mirror_geometry_parameters import (
    derive_mirror_boundaries,
)
from msplatform.components.multi_reflection_tof.physical_model import derive_mirror_voltage_bounds, derive_operating_energy_envelope


def search_voltage_family(
    contract_path: Path,
) -> dict[str, object]:
    contract = read_current_physical_model(contract_path).document
    mirror = contract["mirror"]
    boundaries = derive_mirror_boundaries(mirror)
    transitions = tuple(float(value) for value in boundaries["analytic_transition_z_mm"])
    l0_budget = mirror["theory_requirements"]["l0_acceptance_budget"]
    profile = mirror["theory_requirements"]["global_l0_search_profile"]
    energy = derive_operating_energy_envelope(contract)
    energies = energy.mirror_energy_nodes_v
    lower, upper = derive_mirror_voltage_bounds(contract)
    slope_tolerance = derive_mirror_l0_slope_tolerance_per_v(
        float(l0_budget["minimum_mass_resolution"]),
        float(l0_budget["mirror_time_width_fraction"]),
        energies,
    )
    logical_processors = os.cpu_count() or 1
    requested_workers = int(profile["maximum_parallel_workers"])
    maximum_workers = min(logical_processors, requested_workers)
    result = parallel_global_l0_family_search(
        float(mirror["theory_requirements"]["berdnikov_transverse_half_gap_mm"]), transitions, lower, upper,
        float(profile["period_slope_derivative_step_v"]), slope_tolerance,
        energies, int(profile["base_random_seed"]), int(profile["restart_count"]), maximum_workers,
        int(profile["population_size_per_restart"]), int(profile["maximum_iterations_per_restart"]),
        float(profile["relative_convergence_tolerance"]), float(boundaries["terminal_electrode_plane_z_mm"]),
        int(profile["maximum_local_function_evaluations"]),
    )
    result["input"] = {
        "contract": str(contract_path),
        "contract_sha256": file_sha256(contract_path),
        "mirror_design_status_at_run": mirror["design_status"],
        "fixed_axial_boundaries_mm": list(transitions),
        "analytic_transverse_half_gap_mm": float(mirror["theory_requirements"]["berdnikov_transverse_half_gap_mm"]),
        "physical_E_active_end_z_mm": float(boundaries["physical_E_active_end_z_mm"]),
        "terminal_electrode_plane_z_mm": float(boundaries["terminal_electrode_plane_z_mm"]),
        "active_start_z_mm": boundaries["active_start_z_mm"],
        "period_slope_derivative_step_v": float(profile["period_slope_derivative_step_v"]),
        "l0_acceptance_budget": l0_budget,
        "maximum_abs_normalized_period_slope_per_v": slope_tolerance,
        "E_midpoint_reference_mm": boundaries["E_midpoint_z_mm"],
        "voltage_envelope_v": mirror["theory_requirements"]["voltage_envelope_v"],
        "resolved_voltage_lower_bounds_v": list(lower),
        "resolved_voltage_upper_bounds_v": list(upper),
        "operating_energy_envelope": energy.__dict__,
        "global_search_profile": profile,
        "available_logical_processors": logical_processors,
        "actual_parallel_workers": maximum_workers,
    }
    result["runtime"] = {
        "python_version": python_runtime_version(),
        "scipy_version": scipy.__version__,
    }
    result["limitations"] = [
        "The ideal Berdnikov model has no physical slot or finite end-plate thickness; its grounded A segment begins at z=0.  It uses the documented terminal-electrode image construction at the derived plane, with terminal voltage equal to E.  H=15 mm is the currently selected ideal boundary parameter.",
        "No result is written into the voltage contract.",
        "The terminal-E retention constraint is electrical, not a zero-voltage boundary condition.  The turning location is an output of the multi-electrode theory; three-dimensional trajectory clearance must still be checked before a voltage candidate is accepted.",
        "Poincare stability, gamma, 3D field errors, PA, IOB, and flight remain unevaluated.",
    ]
    return result



def summarize_voltage_family(contract_path: Path, l0_path: Path, l1_path: Path) -> dict[str, object]:
    """Admit the protected physical author and pass resolved facts to receipt validation."""
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.results.mr_mirror_family import validate_and_summarize

    admitted = read_current_physical_model(contract_path)
    record = admitted.source_record
    with guarded_file_identity(record['path'], expected_bytes=record['bytes'], expected_sha256=record['sha256']):
        contract = admitted.document
        requirements = contract['mirror']['theory_requirements']
        return validate_and_summarize(l0_path, l1_path, physical_model_record=record,
            search_profile=requirements['global_l0_search_profile'],
            screen_profile=requirements['l1_screen_profile'],
            energy_nodes_v=derive_operating_energy_envelope(contract).mirror_energy_nodes_v,
            voltage_bounds_v=derive_mirror_voltage_bounds(contract))


def run_worker_package(package_path: Path) -> dict[str, object]:
    """Evaluate frozen mirror science inside an already admitted Store action."""
    from contextlib import ExitStack
    from importlib.resources import files
    from msplatform.components.multi_reflection_tof.mirror_family_selection import select_mapping_family
    from msplatform.io.manifest_records import freeze_file
    from msplatform.execution.recorded_file_removal import write_json_atomic
    from msplatform.io.file_identity import guarded_file_identity
    from msplatform.io.strict_json import load_json_object
    from msplatform.io.manifest_records import file_record
    package = load_json_object(package_path)
    if type(package.get("schema_version")) is not int or package["schema_version"] != 1 or package.get("role") != "mr_action_inputs":
        raise ValueError("Mirror geometry requires the current managed action package")
    config_path = Path(package["run_config"]).resolve(strict=True)
    config = load_json_object(config_path)
    if config.get("run_id") != package["run_id"]:
        raise ValueError("Mirror package and frozen run identity differ")
    run_root = Path(package["artifact_run_dir"]).resolve(strict=True)
    paths = {name: Path(package[name]).resolve() for name in ("input_dir", "result_dir", "summary")}
    if config_path.parent != run_root or any(not value.is_relative_to(run_root) for value in paths.values()):
        raise ValueError("Mirror action paths must belong to the admitted run")
    input_dir, result_dir = paths["input_dir"], paths["result_dir"]
    source_root = Path(str(files("msplatform"))).resolve(strict=True)
    source = Path(package["parameters"]["ContractPath"]).resolve(strict=True)
    # Validate the current physical contract before starting an expensive family search.
    read_current_physical_model(source)
    source_files = [
        source_root / name for name in (
            "applications/mr_mirror_geometry.py", "applications/mr_mirror_search.py",
            "components/multi_reflection_tof/mirror_l0.py",
            "components/multi_reflection_tof/mirror_l1.py",
            "components/multi_reflection_tof/mirror_family_selection.py",
            "components/multi_reflection_tof/mirror_geometry_parameters.py",
            "inputs/mr_physical_model.py", "components/multi_reflection_tof/physical_model.py", "results/mr_mirror_family.py",
        )
    ]
    with ExitStack() as guards:
        records = []
        for original in [source, *source_files]:
            expected = file_record(original)
            record = guards.enter_context(guarded_file_identity(original, expected_bytes=expected["bytes"], expected_sha256=expected["sha256"]))
            destination = input_dir / ("physical_model.json" if original == source else "source/" + original.relative_to(source_root).as_posix())
            destination.parent.mkdir(parents=True, exist_ok=True)
            frozen = freeze_file(original, destination)
            records.append({"path": str(destination), "sha256": record.sha256, "bytes": record.bytes_count})
            if frozen["sha256"] != record.sha256:
                raise ValueError("Mirror scientific source changed during freezing")
        contract_path = input_dir / "physical_model.json"
        identity = input_dir / "analytic_source_identity.json"
        write_json_atomic(identity, {"schema_version": 1, "role": "mr_mirror_source_identity", "files": records})
        config.setdefault("inputs", {}).update(physical_model=str(contract_path), analytic_source_identity=str(identity))
        for index, record in enumerate(records[1:]):
            config["inputs"][f"analytic_source_{index + 1:02d}"] = record["path"]
        write_json_atomic(config_path, config)
        result_dir.mkdir(parents=True, exist_ok=True)
        family_path = result_dir / "mirror_l0_family_receipt.json"
        mapping_path = result_dir / "mirror_mapping_selection.json"
        family = search_voltage_family(contract_path)
        write_json_atomic(family_path, family)
        contract = read_current_physical_model(contract_path).document
        mapping = select_mapping_family(family, contract, map_jobs=map_l1_family_jobs)
        mapping["input"] = {
            "l0_receipt": {"filename": family_path.name, "sha256": file_sha256(family_path)},
            "contract": {"filename": contract_path.name, "sha256": file_sha256(contract_path)},
        }
        mapping["runtime"] = {"python_version": python_runtime_version(), "scipy_version": scipy.__version__}
        write_json_atomic(mapping_path, mapping)
        summary = summarize_voltage_family(contract_path, family_path, mapping_path)
        write_json_atomic(paths["summary"], summary)
        return summary


def main(argv: list[str] | None = None) -> int:
    """Consume only a private, already admitted managed action package."""
    import argparse
    from msplatform.execution.host_resource_python import ensure_heavy_entry
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--package", required=True, type=Path)
    args = parser.parse_args(argv)
    ensure_heavy_entry("msplatform.applications.mr_mirror_geometry")
    run_worker_package(args.package)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
