"""Resolve one governed multipole transport profile and verify its file identities."""

from __future__ import annotations

import copy
import json
import math
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256 as _sha256
from msplatform.components.rf_multipole.design_request_files import (
    MultipoleDesignCompileError,
    apply_typed_operating_mode,
    compile_applied_design_values,
    operating_mode_source_label,
)
from msplatform.inputs.rf_design import resolve_design_profile, rf_project_root
from msplatform.contracts.transport_interface import normalize_simion_solver_numerics
from msplatform.components.rf_multipole.source_validation import load_release_spec


def _load(path: Path) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"JSON object required: {path}")
    return value


def _require_keys(value: dict[str, Any], expected: set[str], label: str) -> None:
    if set(value) != expected:
        raise ValueError(f"{label} keys differ: {sorted(value)}")


def resolve_runtime_profile(repo_root: Path, project_id: str, runtime_profile_id: str) -> dict[str, Any]:
    project_root = rf_project_root(repo_root)
    registry_path = project_root / "config" / "runtime_profiles.json"
    registry = _load(registry_path)
    registry_keys = {"schema_version", "role", "project_id", "profiles"}
    optional_registry_keys = {
        "solver_numerics_registry_paths",
        "engineering_budget_path",
    }
    if not registry_keys.issubset(registry) or set(registry) - (registry_keys | optional_registry_keys):
        raise ValueError(f"runtime profile registry keys differ: {sorted(registry)}")
    if (
        registry["schema_version"] != 2
        or registry["role"] != "multipole_transport_runtime_profiles"
        or registry["project_id"] != project_id
    ):
        raise ValueError("runtime profile registry identity differs")
    profiles = registry["profiles"]
    if not isinstance(profiles, dict) or runtime_profile_id not in profiles:
        raise ValueError(f"unknown runtime profile: {runtime_profile_id}")
    profile = profiles[runtime_profile_id]
    required_profile_keys = {
        "design_profile_id",
        "particle_source_profile_id",
        "comsol_solver_numerics_profile_id",
        "simion_solver_numerics_profile_id",
    }
    allowed_profile_keys = required_profile_keys | {
        "stop_stage",
        "engineering_budget_path",
        "design_variable_values",
        "design_variable_limits",
        "simion_solver_numerics_record",
        "case_set",
    }
    if not required_profile_keys.issubset(profile) or set(profile) - allowed_profile_keys:
        raise ValueError(f"runtime profile keys differ: {sorted(profile)}")
    stop_stage = profile.get("stop_stage", "transport")
    if stop_stage not in {"transport", "mesh_build", "field_solve"}:
        raise ValueError(f"unsupported runtime stop stage: {stop_stage}")
    if 'case_set' in profile and profile['case_set'] not in ('primary_only','primary_and_zero_axial_control','primary_and_rf_off_energy_control'):
        raise ValueError('unknown RF finite case_set')
    design = resolve_design_profile(repo_root, project_id, profile["design_profile_id"])
    if ('design_variable_values' in profile) != ('design_variable_limits' in profile):
        raise ValueError('named applied design requires both values and narrow limits')
    if 'design_variable_values' in profile:
        sources = {'runtime_profile_registry': registry_path}
        mode_id = design['profile'].get('mode_id')
        if mode_id is not None:
            sources[operating_mode_source_label(mode_id)] = design['paths']['operating_mode_registry']
        applied = compile_applied_design_values(_typed_base_request(design),
            expected_identity=design['profile']['identity'],base_request_path=design['paths']['design_request'],
            design_variables_path=design['paths']['design_variables'],optimization_envelope_path=design['paths']['optimization_envelope'],
            values=profile['design_variable_values'],variable_limits=profile['design_variable_limits'],
            source_root=repo_root,source_files=sources)
        design['resolved_design'] = applied['resolved_design']
        design['applied_design_request'] = applied['request']
        design['applied_design_request_sha256'] = applied['request_sha256']
        design['applied_design_variables'] = {name: applied[name] for name in
            ('catalog_sha256','optimization_envelope_sha256','variable_limits','applied_values')}
    design_serializable = _serializable_design(design)
    source = _resolve_particle_source(
        repo_root,
        project_root,
        project_id,
        profile["particle_source_profile_id"],
        resolved=design["resolved_design"],
    )
    registry_paths, _, _ = _solver_registry_paths(project_root, project_id, registry)
    numerics_record = None
    if 'simion_solver_numerics_record' in profile:
        from msplatform.io.manifest_records import guarded_input_records, validate_file_record
        numerics_record = validate_file_record(profile['simion_solver_numerics_record'], 'SIMION numerical definition')
        if not Path(numerics_record['path']).is_absolute():
            raise ValueError('SIMION numerical definition requires an absolute FileRecord')
        registry_paths['simion'] = Path(numerics_record['path'])
        with guarded_input_records([numerics_record]):
            explicit_simion = _resolve_solver_profile(registry_paths['simion'],project_id,'simion',profile['simion_solver_numerics_profile_id'])
    numerics = {
        solver: _resolve_solver_profile(path, project_id, solver, profile[f"{solver}_solver_numerics_profile_id"])
        for solver, path in registry_paths.items() if solver != "simion" or numerics_record is None
    }
    if numerics_record is not None:
        numerics["simion"] = explicit_simion
        numerics["simion"]["definition_record"] = copy.deepcopy(numerics_record)

    budget_relative_path = profile.get(
        "engineering_budget_path",
        registry.get("engineering_budget_path"),
    )
    if not isinstance(budget_relative_path, str) or not budget_relative_path:
        raise ValueError("runtime profile registry engineering_budget_path is missing")
    budget_path = (project_root / budget_relative_path).resolve()
    if not budget_path.is_relative_to(project_root.resolve()):
        raise ValueError("engineering-budget path escapes the project")
    if not budget_path.is_file():
        raise ValueError(f"engineering-budget contract is missing: {budget_path}")

    return {
        **({"case_set": profile["case_set"]} if "case_set" in profile else {}),
        "schema_version": 1,
        "role": "multipole_resolved_runtime_profile",
        "project_id": project_id,
        "runtime_profile_id": runtime_profile_id,
        "runtime_profile_registry_path": str(registry_path.resolve()),
        "runtime_profile_registry_sha256": _sha256(registry_path),
        "stop_stage": stop_stage,
        "design_profile_id": profile["design_profile_id"],
        "design_profile_resolution": design_serializable,
        "particle_source": source,
        "solver_numerics": numerics,
        "solver_numerics_registry_paths": {solver: str(path) for solver, path in registry_paths.items()},
        "engineering_budget": {
            "path": str(budget_path),
            "sha256": _sha256(budget_path),
            "inline_contract": _load(budget_path),
        },
    }


def _project_file(project_root: Path, path: Path | str, label: str) -> Path:
    candidate = Path(path)
    if not candidate.is_absolute():
        candidate = project_root / candidate
    candidate = candidate.resolve()
    if not candidate.is_relative_to(project_root.resolve()):
        raise ValueError(f"{label} escapes the project")
    if not candidate.is_file():
        raise ValueError(f"{label} is missing: {candidate}")
    return candidate




def _serializable_design(design: dict[str, Any]) -> dict[str, Any]:
    definitions = {key: _load(Path(value)) for key, value in design["paths"].items()}
    if "applied_design_request" in design:
        definitions["base_design_request"] = definitions["design_request"]
        definitions["design_request"] = design["applied_design_request"]
    return {
        **design,
        "project_root": str(design["project_root"]),
        "profiles_path": str(design["profiles_path"]),
        "paths": {key: str(value) for key, value in design["paths"].items()},
        "input_definitions": definitions,
    }


def _research_path(repo_root: Path, recorded_path: str) -> Path:
    """Map a stable src-relative scientific input into the selected resource layout."""
    relative = Path(recorded_path)
    if not (repo_root / "src").is_dir() and relative.parts[0] == "src":
        relative = relative.relative_to("src")
    return (repo_root / relative).resolve()


_TYPED_SOURCE_FIELDS = {
    "canonical_table_format", "particle_count", "canonical_states_sha256", "ordered_particle_ids_sha256",
}


def _has_typed_particle_source(source: dict[str, Any]) -> bool:
    # Removing a marker must not route a Parquet input to legacy text counting.
    return ("recorded_source_receipt" in source or bool(_TYPED_SOURCE_FIELDS.intersection(source))
            or Path(source["path"]).suffix.casefold() == ".parquet")


def _source_receipt_record(value: Any, label: str) -> dict[str, str]:
    if (not isinstance(value, dict) or set(value) != {"path", "sha256"}
            or not isinstance(value["path"], str) or not value["path"]
            or not isinstance(value["sha256"], str)
            or len(value["sha256"]) != 64
            or any(character not in "0123456789ABCDEF" for character in value["sha256"])):
        raise ValueError(f"{label} receipt profile is invalid")
    return value


def _validated_typed_particle_count(path: Path, source: dict[str, Any]) -> int:
    from msplatform.io.rf_transport_source import read_recorded_rf_source

    binding = _source_receipt_record(source.get("recorded_source_receipt"), "recorded particle-source")
    receipt_path = Path(binding["path"])
    if not receipt_path.is_absolute():
        raise ValueError("recorded particle-source receipt requires its resolved path")
    receipt, rows = read_recorded_rf_source(path, receipt_path, expected_receipt_sha256=binding["sha256"])
    recorded_table = receipt["particle_source"]
    if path.name != recorded_table["path"]:
        raise ValueError("finite RF typed particle-source basename differs from its receipt")
    if type(source.get("particle_count")) is not int:
        raise ValueError("finite RF typed particle-source count is invalid")
    for key in ("sha256", *sorted(_TYPED_SOURCE_FIELDS)):
        if source.get(key) != recorded_table[key]:
            raise ValueError(f"finite RF typed particle-source {key} differs from its receipt")
    if receipt["mode"] == "volume":
        volume = _source_receipt_record(source.get("volume_snapshot_receipt"), "volume-source")
        declared = receipt["recorded_origin"]["volume_snapshot_receipt"]
        volume_path = Path(volume["path"])
        if (not volume_path.is_absolute() or volume_path.name != declared["path"]
                or volume["sha256"] != declared["sha256"]
                or _sha256(volume_path) != volume["sha256"]):
            raise ValueError("volume-source receipt differs from the recorded particle-source authority")
    elif "volume_snapshot_receipt" in source:
        raise ValueError("planar recorded particle source cannot name a volume-source receipt")
    return len(rows)


def _resolve_source_receipt_record(repo_root: Path, value: Any, label: str) -> dict[str, str]:
    record = _source_receipt_record(value, label)
    path = _research_path(repo_root, record["path"])
    if not path.is_relative_to(repo_root.resolve()) or not path.is_file():
        raise ValueError(f"{label} receipt profile escapes the repository")
    return {"path": str(path), "sha256": record["sha256"]}


def _resolve_particle_source(
    repo_root: Path,
    project_root: Path,
    project_id: str,
    source_id: str,
    *,
    resolved: dict[str, Any] | None = None,
) -> dict[str, Any]:
    registry_path = project_root / "config" / "particle_source_profiles.json"
    registry = _load(registry_path)
    _require_keys(
        registry,
        {"schema_version", "role", "project_id", "profiles"},
        "particle-source registry",
    )
    if (
        registry["schema_version"] != 1
        or registry["role"] != "multipole_particle_source_profiles"
        or registry["project_id"] != project_id
    ):
        raise ValueError("particle-source registry identity differs")
    selected = registry["profiles"].get(source_id)
    if not isinstance(selected, dict):
        raise ValueError(f"unknown particle-source profile: {source_id}")
    if set(selected) == {"release_spec"}:
        if resolved is None:
            raise ValueError(
                "release-spec sources require the resolved RF design"
            )
        spec_path = _project_file(project_root, selected["release_spec"], "release spec")
        spec, record = load_release_spec(spec_path, resolved)
        return {
            "profile_id": source_id,
            "release_spec": record,
            "particle_count": spec["particle_count"],
            "registry_path": str(registry_path.resolve()),
            "registry_sha256": _sha256(registry_path),
        }
    base_fields = {"path", "sha256"}
    if not base_fields.issubset(selected):
        raise ValueError("particle-source profile keys differ")
    typed = _has_typed_particle_source(selected)
    if typed:
        typed_fields = base_fields | _TYPED_SOURCE_FIELDS | {"recorded_source_receipt"}
        allowed_fields = (typed_fields, typed_fields | {"volume_snapshot_receipt"})
    else:
        allowed_fields = (base_fields, base_fields | {"volume_snapshot_receipt"}, base_fields | {"matched_source"})
    if set(selected) not in allowed_fields:
        raise ValueError("particle-source profile keys differ")
    source_path = _research_path(repo_root, selected["path"])
    if not source_path.is_relative_to(repo_root.resolve()):
        raise ValueError("particle-source profile escapes the repository")
    if typed:
        source_sha256 = selected["sha256"]
    else:
        source_sha256 = _sha256(source_path)
        if source_sha256 != str(selected["sha256"]).upper():
            raise ValueError("particle-source SHA-256 differs from its profile")
    result: dict[str, Any] = {
        "profile_id": source_id,
        "path": str(source_path),
        "sha256": source_sha256,
        "registry_path": str(registry_path.resolve()),
        "registry_sha256": _sha256(registry_path),
    }
    if typed:
        result.update({name: selected[name] for name in sorted(_TYPED_SOURCE_FIELDS)})
        result["recorded_source_receipt"] = _resolve_source_receipt_record(
            repo_root, selected["recorded_source_receipt"], "recorded particle-source",
        )
        if "volume_snapshot_receipt" in selected:
            result["volume_snapshot_receipt"] = _resolve_source_receipt_record(
                repo_root, selected["volume_snapshot_receipt"], "volume-source",
            )
        _validated_typed_particle_count(source_path, result)
        return result
    if "matched_source" in selected:
        from msplatform.components.rf_multipole.phase_matched_source import read_phase_matched_source
        from msplatform.io.manifest_records import file_record, validate_file_record
        if resolved is None:
            raise ValueError('matched-source profiles require a resolved RF design')
        binding = selected['matched_source']
        if (not isinstance(binding, dict) or not {'proof','baseline_source'} <= set(binding)
                or set(binding)-{'proof','baseline_source','n1000_reference','reference_relationship'}):
            raise ValueError('matched-source profile requires explicit proof and baseline FileRecords')
        relationship = binding.get('reference_relationship')
        bound = {name: validate_file_record(record, 'matched_source '+name) for name, record in binding.items() if name!='reference_relationship'}
        if any(not Path(record['path']).is_absolute() for record in bound.values()):
            raise ValueError('matched-source profile requires absolute FileRecords')
        proof = read_phase_matched_source(file_record(source_path), bound['proof'], bound['baseline_source'],
            n1000_reference_record=bound.get('n1000_reference'),
            expected_frequency_hz=resolved['drive']['frequency_Hz'], reference_relationship=relationship)
        result['matched_source'] = copy.deepcopy(bound)
        if relationship is not None:
            result['matched_source']['reference_relationship'] = relationship
        if 'reference_verification' in proof:
            result['matched_source']['reference_verification'] = proof['reference_verification']
        result['matched_source']['source'] = file_record(source_path)
        result['matched_source']['target_kinetic_energy_eV'] = proof.get('kinetic_energy_scaling', {}).get('target_kinetic_energy_eV')
    if "volume_snapshot_receipt" in selected:
        receipt = selected["volume_snapshot_receipt"]
        if not isinstance(receipt, dict) or set(receipt) != {"path", "sha256"}:
            raise ValueError("volume-source receipt profile is invalid")
        receipt_path = _research_path(repo_root, receipt["path"])
        if not receipt_path.is_relative_to(repo_root.resolve()) or not receipt_path.is_file():
            raise ValueError("volume-source receipt profile escapes the repository")
        receipt_sha256 = _sha256(receipt_path)
        if receipt_sha256 != str(receipt["sha256"]).upper():
            raise ValueError("volume-source receipt SHA-256 differs from its profile")
        result["volume_snapshot_receipt"] = {
            "path": str(receipt_path),
            "sha256": receipt_sha256,
        }
    return result


def _solver_registry_paths(
    project_root: Path, project_id: str, runtime_registry: dict[str, Any] | None = None
) -> tuple[dict[str, Path], dict[str, Any], Path]:
    runtime_registry_path = project_root / "config" / "runtime_profiles.json"
    if runtime_registry is None:
        runtime_registry = _load(runtime_registry_path)
    if (
        runtime_registry.get("schema_version") != 2
        or runtime_registry.get("role") != "multipole_transport_runtime_profiles"
        or runtime_registry.get("project_id") != project_id
    ):
        raise ValueError("runtime profile registry identity differs")
    configured = runtime_registry.get("solver_numerics_registry_paths", {})
    if not isinstance(configured, dict) or set(configured) - {"comsol", "simion"}:
        raise ValueError("solver-numerics registry paths are invalid")
    for solver, value in configured.items():
        if not isinstance(value, str):
            raise ValueError(f"{solver} solver-numerics registry path is invalid")
    paths = {
        solver: _project_file(
            project_root,
            configured.get(solver, f"config/{solver}_solver_numerics.json"),
            f"{solver} solver-numerics registry",
        )
        for solver in ("comsol", "simion")
    }
    return paths, runtime_registry, runtime_registry_path


def _resolve_solver_profile(path: Path, project_id: str, solver: str, profile_id: str) -> dict[str, Any]:
    registry = _load(path)
    _require_keys(
        registry,
        {"schema_version", "role", "project_id", "profiles"},
        f"{solver} solver-numerics registry",
    )
    if (
        registry["schema_version"] != 1
        or registry["role"] != f"multipole_{solver}_solver_numerics_profiles"
        or registry["project_id"] != project_id
    ):
        raise ValueError(f"{solver} solver-numerics registry identity differs")
    selected = registry["profiles"].get(profile_id)
    if not isinstance(selected, dict):
        raise ValueError(f"unknown {solver} solver-numerics profile: {profile_id}")
    if solver == "simion":
        selected = normalize_simion_solver_numerics(selected)
    elif "minimum_element_size_mm" in selected.get("mesh", {}):
        mesh = selected["mesh"]
        minimum = mesh["minimum_element_size_mm"]
        maximum = mesh.get("working_region_maximum_element_size_mm")
        if (isinstance(minimum, bool) or not isinstance(minimum, (int, float))
                or not math.isfinite(minimum) or minimum <= 0
                or (maximum is not None and minimum > maximum)
                or mesh.get("strategy", "selected_region_free_tetrahedral")
                   != "selected_region_free_tetrahedral"):
            raise ValueError("COMSOL minimum_element_size_mm must be positive finite, no greater than hmax, and selected-region only")
    return {
        "profile_id": profile_id,
        "values": selected,
        "registry_sha256": _sha256(path),
    }


def _particle_count(path: Path) -> int:
    with path.open(encoding="utf-8-sig") as stream:
        return max(sum(1 for line in stream if line.strip()) - 1, 0)












def _typed_base_request(design: dict[str, Any]) -> dict[str, Any]:
    request = _load(design["paths"]["design_request"])
    mode_id = design["profile"].get("mode_id")
    if mode_id is None:
        return request
    mode_path = design["paths"].get("operating_mode_registry")
    if mode_path is None:
        raise ValueError("typed design profile omits its operating-mode registry")
    try:
        return apply_typed_operating_mode(request, _load(mode_path), mode_id)
    except MultipoleDesignCompileError as error:
        raise ValueError(f"typed base design is invalid: {error}") from error
