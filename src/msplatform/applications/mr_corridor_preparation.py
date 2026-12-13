"""Freeze the small, solver-independent inputs for one native corridor build.

The published directory contains only the derived plan, the canonical PA-family
identity, the validated upstream response recipe, and a manifest covering those
three files.  Large PA payloads are never hashed here: their already-published
generation manifests supply the trusted byte counts and SHA-256 identities.
"""
from __future__ import annotations
from msplatform.components.multi_reflection_tof.accelerator_requirements import read_accelerator_geometry_authority

import argparse
import copy
import json
import os
import shutil
import stat
import tempfile
from pathlib import Path
from typing import Any, Mapping

from msplatform.io.file_identity import file_sha256
from msplatform.adapters.simion.pa_identity import PAFamilyCacheError, canonical_pa_family_cache_key
from msplatform.adapters.simion.pa_family_records import validate_store_pa_family_cache
from msplatform.adapters.simion.native_corridor_plan import derive_native_corridor_plan
from msplatform.applications.mr_geometry_admission import mr_geometry_sources_sha256, resolve_mr_geometry
from msplatform.adapters.simion.mr_corridor_geometry import build_native_corridor_gem
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.inputs.mr_physical_model import MrPhysicalModelInput, read_current_physical_model
from msplatform.adapters.simion.mr_corridor_identity import (
    build_native_corridor_identity,
    native_corridor_builder_hashes,
    native_corridor_family_filenames,
)
from msplatform.contracts.mr_corridor_freeze import IDENTITY_NAME, MANIFEST_NAME, PLAN_NAME, PUBLICATION_NAMES, RECIPE_NAME


PROJECT_ID = "multi_reflection_tof"
RESPONSE_BANK_MODE = "native_corridor_detached_response_bank"
FREEZE_RELATIVE_DIRECTORY = Path("inputs") / "native_corridor_freeze"


def _canonical_json(document: object) -> bytes:
    """Return deterministic UTF-8 JSON bytes for a frozen contract."""

    return (
        json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2) + "\n"
    ).encode("utf-8")


def _sha256_text(value: object, label: str) -> str:
    text = str(value).lower()
    if len(text) != 64 or any(character not in "0123456789abcdef" for character in text):
        raise ModelContractError(f"{label} must be one SHA-256")
    return text


def _trusted_generation(manifest_path: Path, label: str) -> dict[str, Any]:
    """Validate generation metadata and sizes without reading PA payload bytes."""

    manifest_path = manifest_path.resolve()
    if manifest_path.name != "cache_manifest.json":
        raise ModelContractError(f"{label} must be a PA cache_manifest.json")
    try:
        generation = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
        if not isinstance(generation, dict) or generation.get("schema_version") != 3:
            raise ModelContractError(f"{label} requires a current Store generation")
        manifest = validate_store_pa_family_cache(
            manifest_path.parent,
            identity=generation["identity"],
            expected_filenames=generation["filenames"],
            verify_payload=False,
        )
    except (OSError, KeyError, UnicodeError, json.JSONDecodeError, PAFamilyCacheError) as exc:
        raise ModelContractError(f"{label} is not a trusted PA generation") from exc
    records = {
        str(record["name"]): {
            "name": str(record["name"]),
            "bytes": int(record["bytes"]),
            "sha256": _sha256_text(record["sha256"], f"{label} member SHA-256"),
        }
        for record in manifest["files"]
    }
    return {
        "generation_directory": manifest_path.parent,
        "cache_key": _sha256_text(manifest["cache_key"], f"{label} cache key"),
        "generation_sha256": _sha256_text(
            manifest["generation_sha256"], f"{label} generation"
        ),
        "manifest": {
            "bytes": manifest_path.stat().st_size,
            "sha256": file_sha256(manifest_path).lower(),
        },
        "records": records,
    }


def _derived_recipe(
    plan: Mapping[str, Any],
    coarse_manifest_path: Path,
) -> tuple[dict[str, Any], Path, dict[str, Any]]:
    """Derive eight response groups from one coarse raw generation."""

    coarse = _trusted_generation(coarse_manifest_path, "coarse raw generation")
    mapping_value = plan.get("physical_to_local_electrode_id")
    if not isinstance(mapping_value, dict):
        raise ModelContractError("corridor plan has no physical-to-local mapping")
    mapping = {int(physical): int(local) for physical, local in mapping_value.items()}
    grouped = {
        local: sorted(physical for physical, mapped in mapping.items() if mapped == local)
        for local in range(1, 9)
    }
    if any(not physical_ids for physical_ids in grouped.values()):
        raise ModelContractError("corridor plan does not define all local response IDs 1..8")
    if set(coarse["records"]) != {"mrtof_analyzer.pa#"}:
        raise ModelContractError(
            "coarse generation must contain only mrtof_analyzer.pa#"
        )
    output_names = native_corridor_family_filenames()[2:]
    responses: list[dict[str, Any]] = []
    for local_id in range(1, 9):
        physical_ids = grouped[local_id]
        responses.append(
            {
                "group": f"local_response_{local_id}",
                "local_id": local_id,
                "physical_ids": physical_ids,
                "scratch_basis_names": [
                    f"mrtof_analyzer.pa{physical_id}" for physical_id in physical_ids
                ],
                "output_filename": output_names[local_id - 1],
            }
        )
    coarse_record = coarse["records"]["mrtof_analyzer.pa#"]
    coarse_raw_path = (
        coarse["generation_directory"] / coarse_record["name"]
    ).resolve()
    recipe = {
        "schema_version": 2,
        "role": "mrtof_native_corridor_response_recipe",
        "coarse_raw_generation_identity": {
            "cache_key": coarse["cache_key"],
            "generation_sha256": coarse["generation_sha256"],
        },
        "coarse_raw_member": {
            "name": coarse_record["name"],
            "bytes": coarse_record["bytes"],
            "sha256": coarse_record["sha256"],
        },
        "response_recipes": responses,
    }
    provenance = {
        "coarse_raw_generation": {
            "cache_key": coarse["cache_key"],
            "generation_sha256": coarse["generation_sha256"],
            "manifest": coarse["manifest"],
        },
    }
    return recipe, coarse_raw_path, provenance


def _file_record(path: Path) -> dict[str, Any]:
    return {
        "name": path.name,
        "bytes": path.stat().st_size,
        "sha256": file_sha256(path).lower(),
    }


def _same_frozen_directory(existing: Path, staged: Path) -> bool:
    if not existing.is_dir() or existing.is_symlink():
        return False
    if {item.name for item in existing.iterdir()} != set(PUBLICATION_NAMES):
        return False
    return all((existing / name).read_bytes() == (staged / name).read_bytes() for name in PUBLICATION_NAMES)


def _seal_frozen_directory(directory: Path) -> None:
    """Make the four small frozen contracts read-only after publication."""

    for name in PUBLICATION_NAMES:
        path = directory / name
        path.chmod(path.stat().st_mode & ~stat.S_IWRITE)


def _validate_governed_freeze_scope(
    run_config_path: Path, output_directory: Path
) -> tuple[Path, dict[str, Any]]:
    """Require the pre-registered response-bank input range before writing.

    The freeze is a small immutable input bundle, but it is still a durable
    artifact.  Keep it in the owning response-bank run rather than a project
    cache, so its normal run manifest and failed/interrupted closure own it.
    """

    config_path = run_config_path.resolve()
    output = output_directory.resolve()
    if not config_path.is_file() or config_path.name != "run_config.json":
        raise ModelContractError("corridor freeze requires an owning run_config.json")
    run_directory = config_path.parent
    expected_output = (run_directory / FREEZE_RELATIVE_DIRECTORY).resolve()
    if output != expected_output:
        raise ModelContractError(
            "corridor freeze output must be the pre-registered response-bank input range"
        )
    if not expected_output.parent.is_dir():
        raise ModelContractError("corridor freeze input range was not pre-created")
    try:
        configuration = json.loads(config_path.read_text(encoding="utf-8-sig"))
        manifest = json.loads(
            (run_directory / "run_manifest.json").read_text(encoding="utf-8-sig")
        )
    except (OSError, json.JSONDecodeError) as exc:
        raise ModelContractError(
            "corridor freeze requires a pre-registered response-bank run"
        ) from exc
    owner = configuration.get("project")
    try:
        capacity = json.loads(
            (run_directory / "logs/capacity_session.json").read_text(encoding="utf-8-sig")
        )
        store_root = Path(capacity["artifact_root"]).resolve(strict=True)
        path_root = Path(configuration["paths"]["artifact_root"]).resolve(strict=True)
        relative_run = run_directory.relative_to(store_root)
    except (KeyError, TypeError, ValueError, OSError, json.JSONDecodeError) as exc:
        raise ModelContractError(
            "corridor freeze requires its active Store native-stage identity"
        ) from exc
    valid_store_run = (
        len(relative_run.parts) == 6
        and relative_run.parts[:2] == ("assets", "native_stage")
        and relative_run.parts[4] == "runs"
    )
    if (
        owner not in {PROJECT_ID, "instrument_assembly"}
        or configuration.get("run_id") != run_directory.name
        or configuration.get("mode") != RESPONSE_BANK_MODE
        or not isinstance(configuration.get("artifact_retention"), dict)
        or not isinstance(configuration.get("inputs"), dict)
        or "capacity_ledger_lifecycle" in configuration
        or capacity.get("role") != "store_native_stage_capacity"
        or capacity.get("status") != "active"
        or store_root != path_root
        or not valid_store_run
        or manifest.get("role") != "simulation_run_manifest"
        or manifest.get("status") != "checkpoint"
        or manifest.get("run_id") != run_directory.name
        or manifest.get("project") != owner
        or manifest.get("mode") != RESPONSE_BANK_MODE
    ):
        raise ModelContractError(
            "corridor freeze requires owner, Store lifecycle, and checkpoint closure evidence"
        )
    config_record = manifest.get("run_config")
    if not isinstance(config_record, dict):
        raise ModelContractError("corridor freeze manifest lacks its run config identity")
    record_path = Path(str(config_record.get("path", "")))
    if not record_path.is_absolute():
        record_path = run_directory / record_path
    if record_path.resolve() != config_path:
        raise ModelContractError("corridor freeze manifest binds a different run config")
    return run_directory, configuration


def freeze_native_corridor_inputs(*, accelerator_geometry_authority, physical_model: MrPhysicalModelInput, coarse_generation_manifest: Path, simion_executable: Path, simion_release: str, output_directory: Path, run_config_path: Path, canonical_gem_path: Path | None=None) -> dict[str, Any]:
    """Atomically publish one deterministic four-file corridor freeze package.

    Existing identical output is a cache hit.  Existing non-identical output,
    any recipe/generation mismatch, or any missing source fails without
    replacing the prior package.
    """

    contract_path = Path(physical_model.source_record["path"])
    simion_executable = simion_executable.resolve()
    output_directory = output_directory.resolve()
    run_directory, configuration = _validate_governed_freeze_scope(
        run_config_path, output_directory
    )
    if not contract_path.is_file() or not simion_executable.is_file():
        raise ModelContractError("corridor freeze requires contract and SIMION executable")
    if not isinstance(simion_release, str) or not simion_release.strip():
        raise ModelContractError("corridor freeze requires a SIMION release label")
    stage = Path(
        tempfile.mkdtemp(prefix=f".{output_directory.name}.freeze-", dir=output_directory.parent)
    )
    try:
        geometry = resolve_mr_geometry(physical_model.document, accelerator_geometry_authority=accelerator_geometry_authority)
        plan = derive_native_corridor_plan(physical_model.document, resolved_geometry=geometry)
        canonical_gem = build_native_corridor_gem(plan, geometry, contract_path).encode("utf-8")
        recipe, coarse_raw_path, upstream = _derived_recipe(
            plan,
            coarse_generation_manifest,
        )
        plan_path = stage / PLAN_NAME
        recipe_path = stage / RECIPE_NAME
        plan_path.write_bytes(_canonical_json(plan))
        recipe_path.write_bytes(_canonical_json(recipe))
        transient_gem = canonical_gem_path is None
        gem_path = stage / ".canonical_corridor.gem" if transient_gem else canonical_gem_path.resolve()
        if transient_gem:
            gem_path.write_bytes(canonical_gem)
        identity = build_native_corridor_identity(
            plan,
            canonical_gem,
            gem_path,
            simion_executable,
            simion_release,
            recipe_path,
            coarse_raw_path,
            geometry_sources_sha256=mr_geometry_sources_sha256(),
        )
        identity_path = stage / IDENTITY_NAME
        identity_path.write_bytes(_canonical_json(identity))
        if transient_gem:
            gem_path.unlink()
        files = [_file_record(path) for path in (identity_path, plan_path, recipe_path)]
        files.sort(key=lambda item: item["name"])
        manifest = {
            "schema_version": 1,
            "role": "mrtof_native_corridor_frozen_inputs",
            "status": "frozen",
            "owner_run": {
                "run_id": configuration["run_id"],
                "project": configuration["project"],
                "mode": configuration["mode"],
                "run_config_path": str(run_directory / "run_config.json"),
            },
            "pa_family_cache_key": canonical_pa_family_cache_key(identity),
            "inputs": {
                "baseline_contract": {
                    "bytes": physical_model.source_record["bytes"],
                    "sha256": physical_model.source_record["sha256"].lower(),
                },
                "accelerator_geometry_authority": copy.deepcopy(accelerator_geometry_authority),
                "canonical_gem": identity["gem"],
                "simion_identity": identity["simion_identity"],
                **upstream,
            },
            "files": files,
        }
        (stage / MANIFEST_NAME).write_bytes(_canonical_json(manifest))
        if {item.name for item in stage.iterdir()} != set(PUBLICATION_NAMES):
            raise ModelContractError("corridor freeze staging contains unexpected files")
        if output_directory.exists():
            if not _same_frozen_directory(output_directory, stage):
                raise ModelContractError(
                    "existing corridor freeze directory differs from requested inputs"
                )
            _seal_frozen_directory(output_directory)
            disposition = "hit"
        else:
            try:
                os.replace(stage, output_directory)
            except FileExistsError:
                if not _same_frozen_directory(output_directory, stage):
                    raise ModelContractError(
                        "concurrent corridor freeze publication differs"
                    )
                disposition = "hit"
            else:
                _seal_frozen_directory(output_directory)
                disposition = "published"
        return {
            "disposition": disposition,
            "output_directory": str(output_directory),
            "pa_family_cache_key": manifest["pa_family_cache_key"],
            "files": list(PUBLICATION_NAMES),
        }
    finally:
        if stage.exists():
            shutil.rmtree(stage)


def require_current_corridor_builder(frozen_directory: Path) -> None:
    """Refuse to add members to a generation frozen under different writer sources."""
    from msplatform.results.mr_corridor_inputs import read_frozen_corridor_inputs

    identity, _, _, _ = read_frozen_corridor_inputs(frozen_directory)
    builder = identity.get("builder_identity")
    if not isinstance(builder, dict) or any(
        not isinstance(builder.get(name), str) or builder[name].upper() != digest.upper()
        for name, digest in {**native_corridor_builder_hashes(),
                             "geometry_sources_sha256": mr_geometry_sources_sha256()}.items()
    ):
        raise ModelContractError("native corridor writer sources differ from the frozen generation")


def require_frozen_physical_model(physical_model: MrPhysicalModelInput, manifest_path: Path) -> None:
    """Keep the exact admitted author bound to the prepared native PA geometry."""
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if (
        not isinstance(manifest, dict)
        or manifest.get("schema_version") != 1
        or manifest.get("role") != "mrtof_native_corridor_frozen_inputs"
        or manifest.get("status") != "frozen"
        or not isinstance(manifest.get("inputs"), dict)
    ):
        raise ModelContractError("native corridor freeze manifest identity differs")
    expected = manifest["inputs"].get("baseline_contract")
    actual = physical_model.source_record
    if (
        not isinstance(expected, dict)
        or expected.get("bytes") != actual["bytes"]
        or _sha256_text(expected.get("sha256"), "frozen physical model SHA-256")
        != actual["sha256"].lower()
    ):
        raise ModelContractError("MR physical model differs from its corridor freeze")


def _geometry(args, model, accelerator_geometry_authority) -> int:
    if args.frozen_input_manifest is not None:
        require_frozen_physical_model(model, args.frozen_input_manifest)
    if args.active_physical_ids and args.physical_to_local_map:
        raise ModelContractError("active physical IDs and local-ID map are mutually exclusive")
    voltages = None
    if args.active_physical_ids:
        identifiers = [int(value) for value in args.active_physical_ids.split(",")]
        if not identifiers or len(set(identifiers)) != len(identifiers):
            raise ModelContractError("active physical IDs must be a unique nonempty list")
        voltages = {identifier: args.basis_voltage_v for identifier in identifiers}
    local_mapping = None
    if args.physical_to_local_map:
        pairs = [value.split(":", maxsplit=1) for value in args.physical_to_local_map.split(",")]
        if any(len(pair) != 2 for pair in pairs):
            raise ModelContractError("physical-to-local map must use physical:local pairs")
        local_mapping = {int(pair[0]): int(pair[1]) for pair in pairs}
        if len(local_mapping) != len(pairs):
            raise ModelContractError("physical-to-local map contains duplicate physical IDs")
    geometry = resolve_mr_geometry(model.document, accelerator_geometry_authority=accelerator_geometry_authority)
    plan = derive_native_corridor_plan(model.document, resolved_geometry=geometry)
    text = build_native_corridor_gem(
        plan, geometry,
        Path(model.source_record["path"]),
        physical_electrode_voltages_v=voltages,
        physical_to_local_electrode_id=local_mapping,
    )
    output = args.output.resolve()
    protected = (args.contract, args.accelerator_component_contract)
    if args.frozen_input_manifest is not None:
        protected = (*protected, args.frozen_input_manifest)
    for path in protected:
        if output == path.resolve() or (output.exists() and output.samefile(path)):
            raise ModelContractError("corridor GEM output aliases a declared input")
    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(text, encoding="utf-8", newline="\n")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="phase", required=True)
    geometry = commands.add_parser("geometry")
    freeze = commands.add_parser("freeze")
    for command in (geometry, freeze):
        command.add_argument("--accelerator-component-contract", type=Path, required=True)
        command.add_argument("--accelerator-geometry-profile-id", required=True)
        command.add_argument("--contract", type=Path, required=True)
    geometry.add_argument("--output", type=Path, required=True)
    geometry.add_argument("--active-physical-ids", default="")
    geometry.add_argument("--basis-voltage-v", type=float, default=10_000.0)
    geometry.add_argument("--physical-to-local-map", default="")
    geometry.add_argument("--frozen-input-manifest", type=Path)
    freeze.add_argument("--coarse-generation-manifest", type=Path, required=True)
    freeze.add_argument("--simion-executable", type=Path, required=True)
    freeze.add_argument("--simion-release", required=True)
    freeze.add_argument("--output-directory", type=Path, required=True)
    freeze.add_argument("--run-config", type=Path, required=True)
    freeze.add_argument("--canonical-gem", type=Path)
    args = parser.parse_args()
    model = read_current_physical_model(args.contract)
    accelerator_geometry_authority = read_accelerator_geometry_authority(
        model.document,
        component_contract_path=args.accelerator_component_contract,
        geometry_profile_id=args.accelerator_geometry_profile_id,
    )
    if args.phase == "geometry":
        return _geometry(args, model, accelerator_geometry_authority)
    result = freeze_native_corridor_inputs(
        physical_model=model,
        coarse_generation_manifest=args.coarse_generation_manifest,
        simion_executable=args.simion_executable,
        simion_release=args.simion_release,
        output_directory=args.output_directory,
        run_config_path=args.run_config,
        canonical_gem_path=args.canonical_gem,
        accelerator_geometry_authority=accelerator_geometry_authority,
    )
    print(json.dumps(result, ensure_ascii=False, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
