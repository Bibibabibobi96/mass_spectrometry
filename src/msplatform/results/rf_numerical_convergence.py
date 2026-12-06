"""Verify exact RF same-solver run records and immutable portable input closures."""
from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from types import SimpleNamespace
from typing import Any, Callable
from msplatform.contracts.rf_pa_identity import validate_pa_core_inventory
from msplatform.io.file_identity import file_sha256 as sha256
from msplatform.io.manifest_records import file_record, validate_source_run_identity
from msplatform.io.strict_json import load_json_object
from msplatform.analysis.particle_state_comparison import load_event_table
from msplatform.io.rf_transport_observations import prepared_state_name
from msplatform.results.rf_prepared_field_lineage import attest_prepared_pa_family


def verify_record(name: str, record: dict[str, Any]) -> Path:
    path = Path(record["path"]).resolve()
    if not path.is_file():
        raise ValueError(f"{name} is missing: {path}")
    if path.stat().st_size != int(record["bytes"]):
        raise ValueError(f"{name} byte count changed: {path}")
    if sha256(path) != str(record["sha256"]).upper():
        raise ValueError(f"{name} SHA-256 changed: {path}")
    return path


def load_manifest(path: Path) -> tuple[dict[str, Any], dict[str, Any]]:
    manifest = json.loads(path.read_text(encoding="utf-8-sig"))
    if manifest.get("status") != "success":
        raise ValueError(f"source manifest is not success: {path}")
    config_path = verify_record("run config", manifest["run_config"])
    for name, record in manifest.get("inputs", {}).items():
        verify_record(f"manifest input {name}", record)
    for index, record in enumerate(manifest.get("outputs", []), start=1):
        verify_record(f"manifest output {index}", record)
    config = json.loads(config_path.read_text(encoding="utf-8-sig"))
    for field in ("run_id", "project", "mode"):
        if manifest.get(field) != config.get(field):
            raise ValueError(f"manifest and run config {field} differ")
    portable_closure = manifest.get("portable_closure")
    if portable_closure is not None:
        identity_record = portable_closure.get("source_run_identity")
        if not isinstance(identity_record, dict):
            raise ValueError("portable closure source-run identity is missing")
        identity_path = verify_record("source-run identity", identity_record)
        validate_source_run_identity(identity_path, manifest, config)
    return manifest, config


def find_record(
    records: list[dict[str, Any]], filename: str
) -> tuple[Path, dict[str, Any]]:
    matches = [
        (Path(record["path"]).resolve(), record)
        for record in records
        if Path(record["path"]).name.lower() == filename.lower()
    ]
    if len(matches) != 1:
        raise ValueError(f"manifest must contain exactly one {filename}")
    return matches[0]


def particle_record(manifest: dict[str, Any]) -> tuple[Path, dict[str, Any]]:
    record = manifest.get("inputs", {}).get("particle_table")
    if not isinstance(record, dict):
        raise ValueError("manifest particle_table input is missing")
    return Path(record["path"]).resolve(), record


def canonicalize(value: Any) -> Any:
    if isinstance(value, float) and not math.isfinite(value):
        return str(value)
    if isinstance(value, dict):
        return {key: canonicalize(item) for key, item in value.items()}
    if isinstance(value, list):
        return [canonicalize(item) for item in value]
    return value


def normalized_frozen_python_identity(
    config: dict[str, Any],
    manifest: dict[str, Any],
) -> dict[str, Any] | None:
    frozen = config.get("frozen_python")
    if frozen is None:
        return None
    if not isinstance(frozen, dict):
        raise ValueError("frozen Python identity is invalid")
    package = frozen.get("package")
    execution = frozen.get("execution")
    if not isinstance(package, dict) or not isinstance(execution, dict):
        raise ValueError("frozen Python package or execution identity is missing")
    files = package.get("files")
    modules = execution.get("frozen_modules")
    third_party = execution.get("third_party")
    if (
        not isinstance(files, list)
        or not files
        or not isinstance(modules, list)
        or not isinstance(third_party, list)
    ):
        raise ValueError("frozen Python inventory is invalid")
    file_identity: list[dict[str, str]] = []
    for entry in files:
        if not isinstance(entry, dict):
            raise ValueError("frozen Python file identity is invalid")
        relative = Path(str(entry.get("relative_path", "")))
        digest = str(entry.get("sha256", "")).upper()
        if (
            relative.as_posix() in {"", "."}
            or relative.is_absolute()
            or ".." in relative.parts
            or len(digest) != 64
        ):
            raise ValueError("frozen Python relative path or SHA-256 is invalid")
        try:
            int(digest, 16)
        except ValueError as error:
            raise ValueError("frozen Python SHA-256 is invalid") from error
        file_identity.append(
            {
                "relative_path": relative.as_posix(),
                "sha256": digest,
            }
        )
    code_records = [
        record
        for name, record in sorted(manifest.get("inputs", {}).items())
        if name.startswith("frozen_python_code_")
    ]
    package_hashes = sorted(entry["sha256"] for entry in file_identity)
    manifest_hashes = sorted(
        str(record["sha256"]).upper() for record in code_records
    )
    if package_hashes != manifest_hashes:
        raise ValueError(
            "frozen Python package differs from manifest code inventory"
        )
    support = manifest.get("inputs", {}).get(
        "frozen_python_package_support"
    )
    if not isinstance(support, dict):
        raise ValueError("frozen Python package support identity is missing")
    module_names = sorted(str(entry.get("name", "")) for entry in modules)
    module = str(execution.get("module", ""))
    if not module or not all(module_names):
        raise ValueError("frozen Python module identity is invalid")
    distributions = sorted(
        (
            {
                "name": str(entry.get("name", "")),
                "version": str(entry.get("version", "")),
            }
            for entry in third_party
        ),
        key=lambda entry: (entry["name"].lower(), entry["version"]),
    )
    if not all(entry["name"] and entry["version"] for entry in distributions):
        raise ValueError("frozen Python distribution identity is invalid")
    return {
        "module": module,
        "files": sorted(
            file_identity,
            key=lambda entry: entry["relative_path"].lower(),
        ),
        "modules": module_names,
        "third_party": distributions,
        "package_support_sha256": str(support["sha256"]).upper(),
    }


def normalized_run_config(
    config: dict[str, Any],
    manifest: dict[str, Any],
    varied_parameter: str,
) -> dict[str, Any]:
    normalized = copy.deepcopy(config)
    for key in list(normalized):
        if (
            key in {"run_id", "project_root", varied_parameter}
            or key.endswith("_dir")
            or key.endswith("_path")
        ):
            normalized.pop(key)
    if varied_parameter == "rf_steps_per_period":
        provenance = normalized.get("provenance")
        if isinstance(provenance, dict):
            provenance.pop("rf_steps_per_period", None)
            provenance.pop("rf_steps_override", None)
    if varied_parameter == "comsol_rf_steps_per_period":
        normalized.pop("solver_numerics_profile_id", None)
        normalized.pop("numerical_experiment_id", None)
        compiled = normalized.get("compiled_solver_numerics")
        if isinstance(compiled, dict):
            compiled["selection"] = {
                "validated_registered_pair_member": True
            }
            trajectory = compiled.get("trajectory")
            if isinstance(trajectory, dict):
                trajectory.pop("rf_steps_per_period", None)
    frozen_python_identity = normalized_frozen_python_identity(
        config, manifest
    )
    if frozen_python_identity is None:
        normalized.pop("frozen_python", None)
    else:
        normalized["frozen_python"] = frozen_python_identity
    normalized["inputs"] = {
        name: {
            "bytes": int(record["bytes"]),
            "sha256": str(record["sha256"]).upper(),
        }
        for name, record in sorted(manifest.get("inputs", {}).items())
        if name != "particle_source_binding"
    }
    return canonicalize(normalized)


def validate_source_numerics_authority(
    solver: str,
    manifest: dict[str, Any],
    config: dict[str, Any],
    authority_path: Path,
) -> None:
    input_role = (
        "comsol_solver_numerics"
        if solver == "COMSOL"
        else "numerical_contract"
    )
    record = manifest.get("inputs", {}).get(input_role)
    if not isinstance(record, dict):
        raise ValueError(f"{solver} solver-numerics input is missing")
    authority_digest = sha256(authority_path)
    if str(record["sha256"]).upper() != authority_digest:
        raise ValueError(
            f"{solver} solver-numerics input differs from workflow authority"
        )
    if solver == "COMSOL":
        authority = json.loads(
            authority_path.read_text(encoding="utf-8-sig")
        )
        provenance = config.get("provenance", {})
        if (
            authority.get("role")
            != "rf_quadrupole_comsol_solver_numerics"
            or config.get("solver_numerics_contract_id")
            != authority.get("contract_id")
            or config.get("solver_numerics_contract_logical_sha256")
            != authority.get("logical_sha256")
            or provenance.get("solver_numerics_sha256") != authority_digest
        ):
            raise ValueError(
                "COMSOL solver-numerics authority identity differs"
            )
    else:
        authority = json.loads(
            authority_path.read_text(encoding="utf-8-sig")
        )
        provenance = config.get("provenance", {})
        if (
            authority.get("role")
            != "rf_quadrupole_simion_solver_numerics"
            or provenance.get("solver_numerics_contract_sha256")
            != authority_digest
        ):
            raise ValueError(
                "SIMION solver-numerics authority identity differs"
            )


def validate_derived_numerical_identity(
    solver: str,
    config: dict[str, Any],
    numerical_value: int,
) -> None:
    if solver != "COMSOL":
        return
    expected = {
        80: ("baseline", ""),
        160: (
            "time_refined_160",
            "same_solver_numerical_convergence",
        ),
    }
    if numerical_value not in expected:
        raise ValueError("COMSOL numerical value has no registered profile")
    profile_id, experiment_id = expected[numerical_value]
    usage = "production" if numerical_value == 80 else "registered_experiment"
    compiled = config.get("compiled_solver_numerics")
    if not isinstance(compiled, dict):
        raise ValueError("COMSOL compiled numerical identity is missing")
    authority = compiled.get("authority")
    selection = compiled.get("selection")
    mesh = compiled.get("mesh")
    trajectory = compiled.get("trajectory")
    if (
        config.get("solver_numerics_profile_id") != profile_id
        or config.get("numerical_experiment_id") != experiment_id
        or compiled.get("schema_version") != 1
        or compiled.get("role")
        != "rf_quadrupole_compiled_comsol_solver_numerics"
        or not isinstance(authority, dict)
        or authority.get("contract_id")
        != config.get("solver_numerics_contract_id")
        or authority.get("logical_sha256")
        != config.get("solver_numerics_contract_logical_sha256")
        or selection
        != {
            "profile_id": profile_id,
            "usage": usage,
            "numerical_experiment_id": experiment_id,
        }
        or not isinstance(mesh, dict)
        or mesh.get("global_auto_level")
        != config.get("comsol_mesh_auto_level")
        or not isinstance(trajectory, dict)
        or trajectory.get("rf_steps_per_period") != numerical_value
        or trajectory.get("maximum_time_us")
        != config.get("maximum_time_us")
    ):
        raise ValueError(
            "COMSOL numerical profile identity differs from its RF step count"
        )


def solver_from_role(role: str) -> str:
    roles = {
        "rf_quadrupole_simion_run_config": "SIMION",
        "rf_quadrupole_comsol_run_config": "COMSOL",
    }
    if role not in roles:
        raise ValueError(f"unsupported transport run-config role: {role}")
    return roles[role]


def numerical_pair(
    solver: str,
    matrix: dict[str, Any],
    contract: dict[str, Any],
    simion_numerics_path: Path | None,
) -> tuple[int, int]:
    if solver != "SIMION":
        return int(matrix["baseline_value"]), int(matrix["refined_value"])
    relative = contract.get("simion_solver_numerics_contract")
    if relative != "variants/quadrupole/config/simion_solver_numerics.json":
        raise ValueError("SIMION solver-numerics contract identity is missing")
    numerics_path = simion_numerics_path
    if numerics_path is None:
        raise ValueError("SIMION solver-numerics authority is required")
    if not numerics_path.is_file():
        raise ValueError("SIMION solver-numerics contract is missing")
    numerics = json.loads(numerics_path.read_text(encoding="utf-8-sig"))
    if numerics.get("role") != "rf_quadrupole_simion_solver_numerics":
        raise ValueError("SIMION solver-numerics contract role is invalid")
    baseline_key = matrix.get("baseline_value_source")
    values_key = matrix.get("comparison_values_source")
    baseline = int(numerics[baseline_key])
    values = [int(value) for value in numerics[values_key]]
    if len(values) != 2 or baseline not in values:
        raise ValueError("SIMION convergence values must be one baseline/refined pair")
    refined = next(value for value in values if value != baseline)
    return baseline, refined


def load_pa_core_inventory(
    manifest: dict[str, Any], *, manifest_path: Path | None = None,
    original_manifest: dict[str, Any] | None = None,
) -> dict[str, dict[str, Any]]:
    _, record = find_record(manifest.get("outputs", []), "summary.json")
    summary = load_json_object(verify_record("RF transport summary", record))
    if (type(summary.get("schema_version")) is not int or summary["schema_version"] != 2
            or summary.get("role") != "rf_quadrupole_transport_summary"
            or summary.get("status") != "success"
            or summary.get("mode") != manifest.get("mode")):
        raise ValueError("SIMION PA core inventory requires the current transport summary")
    reused = summary.get("reused_fly_batches")
    if type(reused) is not int or reused < 0:
        raise ValueError("SIMION PA core inventory cannot attest inherited or unknown Fly batches")
    inputs = manifest.get("inputs", {})
    continuation = any(name in inputs for name in ("continuation_plan", "continuation_predecessor_manifest"))
    declared = summary.get("field_pa_core_inventory")
    if reused == 0 and not continuation:
        return validate_pa_core_inventory(declared, stem="quad_monolithic")

    if "portable_closure" in manifest:
        if original_manifest is None:
            raise ValueError("SIMION PA core inventory requires the original resumed manifest")
        identity_record = manifest["portable_closure"]["source_run_identity"]
        identity = load_json_object(verify_record("source-run identity", identity_record))["source_manifest"]
        if any(identity.get(key) != original_manifest.get(key) for key in ("bytes", "sha256")):
            raise ValueError("Original resumed manifest differs from the portable source-run identity")
    elif original_manifest is None:
        if manifest_path is None:
            raise ValueError("SIMION PA core inventory cannot attest inherited or unknown Fly batches without its original manifest")
        original_manifest = file_record(manifest_path, "required_evidence")
    elif manifest_path is None or Path(original_manifest["path"]).resolve() != manifest_path.resolve():
        raise ValueError("Original resumed manifest differs from the selected source")
    if manifest.get("mode") != "transport_interface_readiness":
        raise ValueError("SIMION PA core inventory requires the registered prepared interface mode")
    proof = attest_prepared_pa_family(
        original_manifest, project=manifest["project"], mode=manifest["mode"],
        case="interface_readiness", transport_summary=record,
    )
    if proof["reused_fly_batches"] != reused:
        raise ValueError("RF transport summary reused Fly count differs from the verified partition")
    inventory = proof["inventory"]
    if declared is not None:
        if validate_pa_core_inventory(declared, stem="quad_monolithic") != inventory:
            raise ValueError("RF transport summary PA identity differs from proved Fly batches")
    elif reused == 0:
        raise ValueError("SIMION PA core inventory is incomplete")
    return inventory


def read_comparison_inputs(baseline_manifest: Path, refined_manifest: Path, contract: Path,
                           particle_count_policy: Path, *,
                           admit_source_binding: Callable[[dict[str, Any], str, Path], dict[str, Any]],
                           comsol_numerics: Path | None = None,
                           simion_numerics: Path | None = None,
                           original_manifests: dict[str, dict[str, Any]] | None = None) -> dict:
    args = SimpleNamespace(baseline_manifest=baseline_manifest,refined_manifest=refined_manifest,
        contract=contract,particle_count_policy=particle_count_policy,
        comsol_numerics=comsol_numerics,simion_numerics=simion_numerics)
    contract = json.loads(args.contract.read_text(encoding="utf-8-sig"))
    particle_policy = json.loads(
        args.particle_count_policy.read_text(encoding="utf-8-sig")
    )
    if (
        contract.get("role")
        != "rf_quadrupole_same_solver_numerical_convergence_contract"
        or contract.get("status") != "numerical_screen_candidate_only"
    ):
        raise ValueError("same-solver numerical convergence contract is invalid")
    if particle_policy.get("role") != "repository_particle_count_policy":
        raise ValueError("particle-count policy identity differs")
    baseline_manifest, baseline_config = load_manifest(args.baseline_manifest)
    refined_manifest, refined_config = load_manifest(args.refined_manifest)
    baseline_solver = solver_from_role(str(baseline_config.get("role")))
    refined_solver = solver_from_role(str(refined_config.get("role")))
    if baseline_solver != refined_solver:
        raise ValueError("same-solver comparison received different solvers")
    solver = baseline_solver
    matrix = contract["comparisons"][solver]
    if baseline_config.get("role") != matrix["run_config_role"]:
        raise ValueError("run-config role differs from the preregistered matrix")
    authority_path = (
        args.comsol_numerics if solver == "COMSOL" else args.simion_numerics
    )
    if authority_path is None:
        raise ValueError(f"{solver} solver-numerics authority is required")
    validate_source_numerics_authority(
        solver, baseline_manifest, baseline_config, authority_path
    )
    validate_source_numerics_authority(
        solver, refined_manifest, refined_config, authority_path
    )
    varied = matrix["varied_parameter"]
    baseline_value, refined_value = numerical_pair(
        solver, matrix, contract, args.simion_numerics
    )
    if (
        baseline_config.get(varied) != baseline_value
        or refined_config.get(varied) != refined_value
    ):
        raise ValueError("numerical step pair differs from the preregistered matrix")
    validate_derived_numerical_identity(
        solver, baseline_config, baseline_value
    )
    validate_derived_numerical_identity(
        solver, refined_config, refined_value
    )
    for field in ("project", "mode", "operating_point"):
        if baseline_config.get(field) != refined_config.get(field):
            raise ValueError(f"source run {field} differs")
    if baseline_config.get("mode") != contract["required_mode"]:
        raise ValueError("source run mode differs from the preregistered matrix")
    particles = int(baseline_config.get("particles", 0))
    if particles <= 0 or int(refined_config.get("particles", 0)) != particles:
        raise ValueError("source particle count differs or is empty")
    minimum_particles = int(particle_policy["functional_check_count"])
    sample_size_eligible = particles >= minimum_particles
    _, baseline_particle_record = particle_record(baseline_manifest)
    _, refined_particle_record = particle_record(refined_manifest)
    if (
        str(baseline_particle_record["sha256"]).upper()
        != str(refined_particle_record["sha256"]).upper()
    ):
        raise ValueError("source particle SHA-256 differs")
    source_identity_fields = (
        "bundle_metadata_sha256",
        "source_sample_family_sha256",
        "source_family_sha256",
        "distribution_sha256",
        "latent_sha256",
        "coordinate_mapping_version",
        "operating_point_id",
        "particle_count",
        "representation",
        "consumed_sha256",
        "ion11_sha256",
        "canonical10_sha256",
        "canonical_table_format",
        "canonical_states_sha256",
        "ordered_particle_ids_sha256",
        "representation_equivalence",
        "ion11_n1000_parent",
        "canonical10_n1000_parent",
    )
    source_identity: dict[str, Any] = {}
    if sample_size_eligible:
        expected_representation = (
            "canonical10" if solver == "SIMION" else "ion11"
        )
        baseline_binding = admit_source_binding(
            baseline_config, expected_representation, args.particle_count_policy
        )
        refined_binding = admit_source_binding(
            refined_config, expected_representation, args.particle_count_policy
        )
        if (
            int(baseline_binding["particle_count"]) != particles
            or int(refined_binding["particle_count"]) != particles
        ):
            raise ValueError("bound particle count differs from run config")
        if any(
            baseline_binding[field] != refined_binding[field]
            for field in source_identity_fields
        ):
            raise ValueError(
                "same-solver paired source binding identity differs"
            )
        source_identity = {
            field: baseline_binding[field] for field in source_identity_fields
        }
    if normalized_run_config(
        baseline_config, baseline_manifest, varied
    ) != normalized_run_config(refined_config, refined_manifest, varied):
        raise ValueError(
            "run configs differ outside the preregistered numerical parameter"
        )

    baseline_state_path, _ = find_record(
        baseline_manifest.get("outputs", []), prepared_state_name(baseline_config)
    )
    refined_state_path, _ = find_record(
        refined_manifest.get("outputs", []), prepared_state_name(refined_config)
    )
    baseline_summary_path, _ = find_record(
        baseline_manifest.get("outputs", []), "solver_summary.json"
    )
    refined_summary_path, _ = find_record(
        refined_manifest.get("outputs", []), "solver_summary.json"
    )
    baseline_summary = json.loads(
        baseline_summary_path.read_text(encoding="utf-8-sig")
    )
    refined_summary = json.loads(
        refined_summary_path.read_text(encoding="utf-8-sig")
    )
    asset_identity: dict[str, Any]
    mesh_element_identity = True
    if solver == "SIMION":
        originals = {} if original_manifests is None else original_manifests
        if original_manifests is not None and set(originals) != {"baseline", "refined"}:
            raise ValueError("Supply both original convergence manifest records")
        baseline_pa = load_pa_core_inventory(
            baseline_manifest, manifest_path=args.baseline_manifest,
            original_manifest=originals.get("baseline"),
        )
        refined_pa = load_pa_core_inventory(
            refined_manifest, manifest_path=args.refined_manifest,
            original_manifest=originals.get("refined"),
        )
        if baseline_pa != refined_pa:
            raise ValueError("SIMION PA core SHA-256 inventory differs")
        asset_identity = {"pa_core_inventory": baseline_pa}
    else:
        baseline_elements = baseline_summary.get("mesh_elements_total")
        refined_elements = refined_summary.get("mesh_elements_total")
        if not isinstance(baseline_elements, int) or not isinstance(
            refined_elements, int
        ):
            raise ValueError("COMSOL solver summary lacks integer mesh element count")
        mesh_element_identity = baseline_elements == refined_elements
        asset_identity = {
            "baseline_mesh_elements_total": baseline_elements,
            "refined_mesh_elements_total": refined_elements,
            "policy": matrix["mesh_element_policy"],
        }

    return dict(contract=contract, particles=particles, minimum_particles=minimum_particles,
        sample_size_eligible=sample_size_eligible, source_identity=source_identity,
        baseline_config=baseline_config, refined_config=refined_config, solver=solver,
        varied=varied, asset_identity=asset_identity, mesh_element_identity=mesh_element_identity,
        baseline_rows=load_event_table(baseline_state_path), refined_rows=load_event_table(refined_state_path),
        identities=dict(baseline_manifest_sha256=sha256(args.baseline_manifest),
            refined_manifest_sha256=sha256(args.refined_manifest),
            particle_source_sha256=str(baseline_particle_record["sha256"]).upper(),
            contract_sha256=sha256(args.contract),particle_count_policy_sha256=sha256(args.particle_count_policy)))
