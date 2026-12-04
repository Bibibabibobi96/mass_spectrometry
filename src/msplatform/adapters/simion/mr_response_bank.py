"""Technical MR corridor PA namespace, native identity and detached receipts.

Native members remain immutable provenance; only independently exported,
manifest-bound standalone responses may be selected for runtime use.
"""
from __future__ import annotations

from pathlib import Path
from typing import Any, Mapping
from msplatform.adapters.simion import standalone_pa_response_set
from msplatform.io.file_identity import file_sha256
from msplatform.adapters.simion.resources import native_resource_path
from msplatform.adapters.simion.pa_identity import canonical_pa_family_cache_key
from msplatform.adapters.simion.standalone_pa_response_set import (
    ResponseExport, select_standalone_pa_records, validate_standalone_pa_response_set,
    write_standalone_pa_response_set,
)
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.contracts.mr_corridor_freeze import FROZEN_NAMES, validate_sha256

RECEIPT_NAME = "mrtof_analyzer_corridor.standalone_responses.json"
RAW_NAME = "mrtof_analyzer_corridor.pa#"
NATIVE_RESPONSE_NAMES = tuple(f"mrtof_analyzer_corridor.pa{identifier}" for identifier in range(1, 9))
STANDALONE_RESPONSE_NAMES = tuple(
    f"mrtof_analyzer_corridor.response{identifier}.pa" for identifier in range(1, 9)
)




def response_bank_filenames() -> tuple[str, ...]:
    """Return the exact immutable payload covered by the response-set receipt."""

    return (RAW_NAME, *NATIVE_RESPONSE_NAMES, *STANDALONE_RESPONSE_NAMES, RECEIPT_NAME)


def derive_response_bank_identity(
    native_identity: Mapping[str, Any],
    plan: Mapping[str, Any],
    recipe: Mapping[str, Any],
    *,
    frozen_package_sha256: Mapping[str, str],
    simion_executable: Path,
    simion_release: str,
    admission_source_sha256: Mapping[str, str],
) -> dict[str, Any]:
    """Derive one bank identity from frozen C4 inputs and current build helpers."""

    if not simion_executable.is_file() or not simion_release.strip():
        raise ModelContractError("response bank requires SIMION executable and release")
    if set(frozen_package_sha256) != set(FROZEN_NAMES[:3]):
        raise ModelContractError('response bank frozen source inventory differs')
    if set(admission_source_sha256) != {'frozen_input_reader_sha256','response_bank_worker_sha256'}:
        raise ModelContractError('response bank admission source inventory differs')
    required = {
        "geometry", "gem", "basis_namespace", "mesh", "grid_phase", "surface",
        "simion_identity", "refine_policy", "builder_identity",
    }
    if set(native_identity) != required:
        raise ModelContractError("native corridor identity fields differ")
    adapter_root = Path(__file__).resolve().parent
    identity = {
        "geometry": {
            "component_role": "mrtof_native_corridor_detached_response_bank",
            "frozen_package_sha256": {
                name: validate_sha256(frozen_package_sha256[name], label="frozen package hash")
                for name in FROZEN_NAMES[:3]
            },
            "source_corridor_geometry": native_identity["geometry"],
        },
        "gem": native_identity["gem"],
        "basis_namespace": {
            "response_ids": list(range(1, 9)),
            "native_response_names": list(NATIVE_RESPONSE_NAMES),
            "standalone_response_names": list(STANDALONE_RESPONSE_NAMES),
            "response_recipe": recipe,
        },
        "mesh": native_identity["mesh"],
        "grid_phase": native_identity["grid_phase"],
        "surface": native_identity["surface"],
        "simion_identity": {
            "release": simion_release,
            "executable_sha256": file_sha256(simion_executable).upper(),
        },
        "refine_policy": {
            "mode": "full_corridor_direct_dirichlet_response_build",
            "solutions": "one_10000_v_response_per_local_id",
            "runtime_input": "detached_standalone_responses_only",
            "published_native_member_opening": "forbidden",
        },
        "builder_identity": {
            "response_bank_adapter_sha256": file_sha256(Path(__file__)).upper(),
            **{name:validate_sha256(value,label='response bank admission source hash')
               for name,value in admission_source_sha256.items()},
            "geometry_generator_sha256": file_sha256(adapter_root / "mr_corridor_geometry.py").upper(),
            "legacy_private_worker_sha256": file_sha256(native_resource_path("run_native_corridor_qualification.ps1")).upper(),
            "standalone_exporter_sha256": file_sha256(native_resource_path('export_standalone_pa.lua')).upper(),
            "response_set_contract_sha256": file_sha256(Path(standalone_pa_response_set.__file__).resolve()).upper(),
        },
    }
    # Touch these explicitly so malformed frozen plans cannot silently become
    # a valid identity through an unused field.
    if plan.get("response_ids") != list(range(1, 9)):
        raise ModelContractError("native corridor plan response IDs differ")
    canonical_pa_family_cache_key(identity)
    return identity


def select_runtime_response_bank(generation_directory: Path, manifest: Mapping[str, Any]) -> list[dict[str, Any]]:
    """Select manifest-bound detached responses; native members are never returned."""

    records = select_standalone_pa_records(
        generation_directory,
        manifest,
        RECEIPT_NAME,
        expected_response_ids=range(1, 9),
    )
    return [
        {"response_id": record.response_id, "name": record.name, "bytes": record.bytes, "sha256": record.sha256}
        for record in records
    ]


def write_response_bank_receipt(directory: Path) -> dict[str, Any]:
    """Bind all eight private-build native members to detached response files."""

    return write_standalone_pa_response_set(
        directory,
        native_resource_path("export_standalone_pa.lua"),
        [
            ResponseExport(identifier, NATIVE_RESPONSE_NAMES[identifier - 1], STANDALONE_RESPONSE_NAMES[identifier - 1])
            for identifier in range(1, 9)
        ],
        directory / RECEIPT_NAME,
        source_directory=directory,
    )


def verify_response_bank_staging(directory: Path) -> dict[str, Any]:
    """Verify the complete private bank inventory before cache publication."""

    root = directory.resolve()
    names = response_bank_filenames()
    if not root.is_dir() or {path.name for path in root.iterdir() if path.is_file()} != set(names):
        raise ModelContractError("native corridor response-bank staging inventory differs")
    records = [
        {"name": name, "bytes": (root / name).stat().st_size, "sha256": file_sha256(root / name).upper()}
        for name in names
    ]
    manifest = {"schema_version": 3, "files": records}
    selected = validate_standalone_pa_response_set(
        root, manifest, RECEIPT_NAME, expected_response_ids=range(1, 9)
    )
    if tuple(item.name for item in selected) != STANDALONE_RESPONSE_NAMES:
        raise ModelContractError("native corridor response-bank runtime selection differs")
    return {"role": "mrtof_native_corridor_response_bank_staging", "status": "pass", "responses": len(selected)}


def derive_coarse_basis_identity(
    recipe: Mapping[str, Any], manifest: Mapping[str, Any], *, builder_sha256: str,
    simion_executable_sha256: str, simion_release: str,
) -> tuple[dict[str, Any], tuple[str, ...]]:
    physical_ids = tuple(sorted({
        int(value)
        for response in recipe["response_recipes"]
        for value in response["physical_ids"]
    }))
    names = tuple(f"mrtof_analyzer.pa{value}" for value in physical_ids)
    raw_name = str(recipe["coarse_raw_member"]["name"])
    raw_records = [record for record in manifest["files"] if record["name"] == raw_name]
    if len(raw_records) != 1 or names != tuple(
        sorted(
            {str(name) for response in recipe["response_recipes"] for name in response["scratch_basis_names"]},
            key=lambda value: int(value.rsplit(".pa", 1)[1]),
        )
    ):
        raise ValueError("coarse donor recipe inventory differs")
    generation = recipe["coarse_raw_generation_identity"]
    identity = {
        "geometry": {
            "role": "mrtof_coarse_physical_electrode_donor_bank",
            "coarse_raw": {
                "cache_key": str(generation["cache_key"]).upper(),
                "generation_sha256": str(generation["generation_sha256"]).upper(),
                "member": raw_records[0],
            },
        },
        "gem": {"source": "published_coarse_raw_geometry"},
        "basis_namespace": {
            "physical_ids": list(physical_ids),
            "filenames": list(names),
            "basis_voltage_v": 10000.0,
        },
        "mesh": manifest["identity"]["mesh"],
        "grid_phase": manifest["identity"]["grid_phase"],
        "surface": manifest["identity"]["surface"],
        "simion_identity": {
            "release": simion_release,
            "executable_sha256": validate_sha256(simion_executable_sha256,label="coarse donor executable hash"),
        },
        "refine_policy": {"mode": "native_refine_one_physical_solution_per_member"},
        "builder_identity": {
            "path": "src/msplatform/adapters/simion/resources/build_component_basis.lua",
            "sha256": validate_sha256(builder_sha256,label="coarse donor builder hash"),
        },
    }
    canonical_pa_family_cache_key(identity)
    return identity, names
