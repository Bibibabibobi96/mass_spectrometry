"""Admit existing OA-MR PA source receipts and build/rebind one runtime metadata bundle.

This private stage worker never opens PA payloads for copying, hashing or Refine.
"""
from __future__ import annotations
import argparse
import json
import sys
from pathlib import Path
from typing import Any, Mapping
from msplatform.io.file_identity import file_sha256, canonical_json_sha256
from msplatform.adapters.simion.standalone_pa_response_set import validate_standalone_pa_response_set
from msplatform.contracts.machine_contracts import ModelContractError
from msplatform.results.oa_mr_runtime import native_bank_identity, _COMPONENT_ROLES
from msplatform.adapters.simion import oa_mr_runtime as _runtime

def _load_json(path: Path, label: str) -> dict[str, Any]:
    if not path.is_file():
        raise ModelContractError(f"{label} is missing: {path}")
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except json.JSONDecodeError as exc:
        raise ModelContractError(f"{label} is not JSON: {path}") from exc
    if not isinstance(value, dict):
        raise ModelContractError(f"{label} must be an object: {path}")
    return value


def _provider_accelerator_record(provider_receipt_path: Path) -> dict[str, Any]:
    """Bind an OA-owned standalone response bank through its provider receipt."""
    receipt_path = provider_receipt_path.resolve()
    receipt = _load_json(receipt_path, "accelerator provider receipt")
    response_bank = receipt.get("standalone_response_bank")
    if (receipt.get("role") != "orthogonal_accelerator_mrtof_runtime_receipt"
            or receipt.get("status") != "published_standalone_response_bank"
            or not isinstance(response_bank, Mapping)
            or response_bank.get("published_native_members_opened") is not False):
        raise ModelContractError("accelerator provider receipt is not a runtime-safe standalone response bank")
    generation = Path(str(response_bank.get("generation_directory", ""))).resolve()
    response_ids = response_bank.get("response_ids")
    if (not generation.is_dir() or response_ids != list(range(1, len(response_ids) + 1))
            or not isinstance(response_bank.get("receipt_name"), str)):
        raise ModelContractError("accelerator provider response-bank identity is unavailable")
    return {"role": "accelerator", "source_kind": "orthogonal_accelerator_provider_receipt",
            "provider_receipt_path": str(receipt_path), "provider_receipt_sha256": file_sha256(receipt_path),
            "provider_pa_family": receipt.get("pa_family"),
            "standalone_response_bank": dict(response_bank)}


def build_native_system_runtime_bundle(
    *, native_corridor_runtime_receipt: Mapping[str, Any],
    component_requests: Mapping[str, Mapping[str, Any]],
    accelerator_provider_receipt: Path,
    project_id: str = "multi_reflection_tof",
) -> dict[str, Any]:
    """Create a no-payload-copy native system dependency receipt.

    The caller must have performed the normal run-manifest consumer projection
    before construction.  This function consumes only its compact manifest and
    records the PA identity already frozen there.
    """
    if set(component_requests) != {"global_fallback", "detector"}:
        raise ModelContractError("native system bundle requires exactly global_fallback and detector; accelerator is OA provider-owned")
    accelerator = _provider_accelerator_record(accelerator_provider_receipt)
    components = [_runtime._component_record("global_fallback", component_requests["global_fallback"], project_id=project_id, read_document=_load_json), accelerator,
                  _runtime._component_record("detector", component_requests["detector"], project_id=project_id, read_document=_load_json)]
    return {
        "schema_version": 1,
        "role": "mrtof_native_system_runtime_bundle",
        "status": "prepared",
        "project": project_id,
        "native_bank_identity": native_bank_identity(native_corridor_runtime_receipt),
        "components": components,
        "pa_copy_performed": False,
        "pa_refine_performed": False,
        "legacy_local_workbench_allowed": False,
    }


def resolve_native_system_runtime_bundle(
    bundle_path: Path | None,
    *, native_corridor_runtime_receipt: Mapping[str, Any],
) -> dict[str, Path]:
    """Validate a bundle and return the three static PA paths for one flight.

    A native flight must pass the bundle.
    """
    if bundle_path is None:
        raise ModelContractError("native system runtime bundle is required for a native corridor flight")
    bundle_location = Path(bundle_path).resolve()
    bundle = _load_json(bundle_location, "native system runtime bundle")
    if (bundle.get("schema_version") != 1
            or bundle.get("role") != "mrtof_native_system_runtime_bundle"
            or bundle.get("status") != "prepared"
            or bundle.get("pa_copy_performed") is not False
            or bundle.get("pa_refine_performed") is not False
            or bundle.get("legacy_local_workbench_allowed") is not False):
        raise ModelContractError("native system runtime bundle contract is invalid")
    if bundle.get("native_bank_identity") != native_bank_identity(native_corridor_runtime_receipt):
        raise ModelContractError("native system runtime bundle belongs to another native bank")
    components = bundle.get("components")
    if not isinstance(components, list) or [item.get("role") for item in components if isinstance(item, Mapping)] != list(_COMPONENT_ROLES):
        raise ModelContractError("native system runtime bundle component roles are invalid")
    resolved: dict[str, Path] = {}
    for component in components:
        if not isinstance(component, Mapping):
            raise ModelContractError("native system runtime component is invalid")
        if component.get("source_kind") == "orthogonal_accelerator_provider_receipt":
            refreshed = _provider_accelerator_record(Path(str(component.get("provider_receipt_path", ""))))
            if (refreshed["provider_receipt_sha256"] != component.get("provider_receipt_sha256")
                    or refreshed["standalone_response_bank"] != component.get("standalone_response_bank")):
                raise ModelContractError("accelerator provider receipt identity changed")
            resolved["accelerator"] = Path(refreshed["provider_receipt_path"])
            continue
        manifest_path = Path(str(component.get("source_manifest_path", ""))).resolve()
        if file_sha256(manifest_path) != component.get("source_manifest_sha256"):
            raise ModelContractError("native system runtime source manifest identity changed")
        pa_path = Path(str(component.get("pa_path", ""))).resolve()
        expected_bytes = component.get("bytes")
        expected_sha = component.get("sha256")
        if (pa_path.suffix.lower() != ".pa" or not isinstance(expected_bytes, int)
                or not isinstance(expected_sha, str) or _runtime._SHA256.fullmatch(expected_sha) is None
                or not pa_path.is_file() or pa_path.stat().st_size != expected_bytes):
            raise ModelContractError(f"native system runtime {component.get('role')} PA is unavailable")
        resolved[str(component["role"])] = pa_path
    return resolved


def _write_new_json(path: Path, value: Mapping[str, Any]) -> None:
    """Persist a newly prepared receipt without replacing another receipt."""
    location = Path(path).resolve()
    if location.exists():
        raise ModelContractError(f"native system runtime bundle output already exists: {location}")
    location.parent.mkdir(parents=True, exist_ok=True)
    location.write_text(json.dumps(value, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def rebind_accelerator_provider(*, base_bundle_path: Path, native_corridor_runtime_receipt: Mapping[str, Any],
                                accelerator_provider_receipt: Path) -> dict[str, Any]:
    """Retain MR's static records and replace only its accelerator binding."""
    base = _load_json(base_bundle_path.resolve(), "base native system runtime bundle")
    components = base.get("components")
    if (base.get("role") != "mrtof_native_system_runtime_bundle" or not isinstance(components, list)
            or [item.get("role") for item in components if isinstance(item, Mapping)] != list(_COMPONENT_ROLES)):
        raise ModelContractError("base native system runtime bundle contract is invalid")
    retained = {str(item["role"]): dict(item) for item in components if isinstance(item, Mapping)}
    if base.get("native_bank_identity") != native_bank_identity(native_corridor_runtime_receipt):
        raise ModelContractError("base native system runtime bundle belongs to another native bank")
    for role in ("global_fallback", "detector"):
        component = retained[role]
        manifest_path = Path(str(component.get("source_manifest_path", ""))).resolve()
        pa_path = Path(str(component.get("pa_path", ""))).resolve()
        if (file_sha256(manifest_path) != component.get("source_manifest_sha256")
                or pa_path.suffix.lower() != ".pa"
                or not isinstance(component.get("bytes"), int)
                or not pa_path.is_file() or pa_path.stat().st_size != component.get("bytes")):
            raise ModelContractError(f"base native system runtime {role} identity changed")
    accelerator = _provider_accelerator_record(accelerator_provider_receipt)
    return {
        "schema_version": 1,
        "role": "mrtof_native_system_runtime_bundle",
        "status": "prepared",
        "project": base.get("project"),
        "native_bank_identity": native_bank_identity(native_corridor_runtime_receipt),
        "components": [retained["global_fallback"], accelerator, retained["detector"]],
        "pa_copy_performed": False,
        "pa_refine_performed": False,
        "legacy_local_workbench_allowed": False,
    }


def rebind_analyzer(*, base_bundle_path: Path, native_corridor_runtime_receipt: Mapping[str, Any],
                    global_fallback_manifest: Path, global_fallback_pa: Path) -> dict[str, Any]:
    """Replace the analyzer bank/fallback while retaining verified static components."""
    base_path = base_bundle_path.resolve()
    base = _load_json(base_path, "base native system runtime bundle")
    components = base.get("components")
    if (base.get("role") != "mrtof_native_system_runtime_bundle" or not isinstance(components, list)
            or [item.get("role") for item in components if isinstance(item, Mapping)] != list(_COMPONENT_ROLES)):
        raise ModelContractError("base native system runtime bundle contract is invalid")
    prior_identity = base.get("native_bank_identity")
    if not isinstance(prior_identity, Mapping):
        raise ModelContractError("base native system runtime bundle lacks native bank identity")
    prior_receipt = {
        "schema_version": 1, "role": "mrtof_private_native_corridor_family", "status": "prepared",
        "response_refine_performed": False, "published_native_members_opened": False,
        "controller_refine": "solutions={0}", **prior_identity,
    }
    resolve_native_system_runtime_bundle(base_path, native_corridor_runtime_receipt=prior_receipt)
    retained = {str(item["role"]): dict(item) for item in components if isinstance(item, Mapping)}
    global_fallback = _runtime._component_record("global_fallback", {
        "manifest_path": str(global_fallback_manifest), "pa_path": str(global_fallback_pa),
    }, project_id=str(base.get("project")), read_document=_load_json)
    return {
        "schema_version": 1,
        "role": "mrtof_native_system_runtime_bundle",
        "status": "prepared",
        "project": base.get("project"),
        "native_bank_identity": native_bank_identity(native_corridor_runtime_receipt),
        "components": [global_fallback, retained["accelerator"], retained["detector"]],
        "pa_copy_performed": False,
        "pa_refine_performed": False,
        "legacy_local_workbench_allowed": False,
    }


def _read_receipt_argument(path: str) -> dict[str, Any]:
    return _load_json(Path(path).resolve(), "native corridor runtime receipt")


def _component_request_arguments(arguments: argparse.Namespace) -> dict[str, dict[str, str]]:
    return {
        role: {
            "manifest_path": str(getattr(arguments, f"{role}_manifest")),
            "pa_path": str(getattr(arguments, f"{role}_pa")),
        }
        for role in ("global_fallback", "detector")
    }


def _add_component_arguments(parser: argparse.ArgumentParser) -> None:
    for role in ("global_fallback", "detector"):
        option = role.replace("_", "-")
        parser.add_argument(f"--{option}-manifest", required=True, metavar="PATH")
        parser.add_argument(f"--{option}-pa", required=True, metavar="PATH")


def build_argument_parser() -> argparse.ArgumentParser:
    """Return the transport-only CLI for the native system dependency receipt."""
    parser = argparse.ArgumentParser(description="Prepare or resolve an MR-TOF native system runtime bundle.")
    commands = parser.add_subparsers(dest="command", required=True)

    build = commands.add_parser("build", help="Bind existing static PA identities without opening PA payloads.")
    build.add_argument("--native-corridor-runtime-receipt", required=True, metavar="PATH")
    build.add_argument("--bundle-output", required=True, metavar="PATH")
    _add_component_arguments(build)
    build.add_argument("--accelerator-provider-receipt", required=True, metavar="PATH")

    resolve = commands.add_parser("resolve", help="Resolve a prepared bundle for a native flight.")
    resolve.add_argument("--native-corridor-runtime-receipt", required=True, metavar="PATH")
    resolve.add_argument("--bundle", required=True, metavar="PATH")
    rebind = commands.add_parser("rebind-accelerator", help="Replace only the accelerator with an OA receipt.")
    rebind.add_argument("--native-corridor-runtime-receipt", required=True, metavar="PATH")
    rebind.add_argument("--base-bundle", required=True, metavar="PATH")
    rebind.add_argument("--accelerator-provider-receipt", required=True, metavar="PATH")
    rebind.add_argument("--bundle-output", required=True, metavar="PATH")
    analyzer = commands.add_parser("rebind-analyzer", help="Replace the native bank and global fallback.")
    analyzer.add_argument("--native-corridor-runtime-receipt", required=True, metavar="PATH")
    analyzer.add_argument("--base-bundle", required=True, metavar="PATH")
    analyzer.add_argument("--global-fallback-manifest", required=True, metavar="PATH")
    analyzer.add_argument("--global-fallback-pa", required=True, metavar="PATH")
    analyzer.add_argument("--bundle-output", required=True, metavar="PATH")
    return parser


def main(argv: list[str] | None = None) -> int:
    """Execute a compact manifest-only bundle command and print JSON to stdout."""
    arguments = build_argument_parser().parse_args(argv)
    receipt = _read_receipt_argument(arguments.native_corridor_runtime_receipt)
    try:
        if arguments.command == "build":
            bundle = build_native_system_runtime_bundle(
                native_corridor_runtime_receipt=receipt,
                component_requests=_component_request_arguments(arguments),
                accelerator_provider_receipt=Path(arguments.accelerator_provider_receipt),
            )
            _write_new_json(Path(arguments.bundle_output), bundle)
            output: Mapping[str, Any] = bundle
        elif arguments.command == "rebind-accelerator":
            bundle = rebind_accelerator_provider(base_bundle_path=Path(arguments.base_bundle),
                                                 native_corridor_runtime_receipt=receipt,
                                                 accelerator_provider_receipt=Path(arguments.accelerator_provider_receipt))
            _write_new_json(Path(arguments.bundle_output), bundle)
            output = bundle
        elif arguments.command == "rebind-analyzer":
            bundle = rebind_analyzer(
                base_bundle_path=Path(arguments.base_bundle),
                native_corridor_runtime_receipt=receipt,
                global_fallback_manifest=Path(arguments.global_fallback_manifest),
                global_fallback_pa=Path(arguments.global_fallback_pa),
            )
            _write_new_json(Path(arguments.bundle_output), bundle)
            output = bundle
        else:
            resolved = resolve_native_system_runtime_bundle(
                Path(arguments.bundle), native_corridor_runtime_receipt=receipt,
            )
            output = {role: str(path) for role, path in resolved.items()}
    except ModelContractError as exc:
        print(json.dumps({"status": "error", "error": str(exc)}, sort_keys=True), file=sys.stderr)
        return 2
    print(json.dumps(output, indent=2, sort_keys=True))
    return 0


# Current Store response metadata only; no native PA bytes are copied or hashed.

_RAW_NAME='orthogonal_accelerator_focus.pa#'
_RECEIPT_NAME='orthogonal_accelerator_focus.standalone_responses.json'


def _record(path):
    resolved=path.resolve()
    if not resolved.is_file():
        raise ModelContractError('required provider file is missing: '+str(resolved))
    return dict(path=str(resolved),bytes=resolved.stat().st_size,sha256=file_sha256(resolved).lower())


def _record_path(record,base):
    path=Path(record['path'])
    return path.resolve() if path.is_absolute() else (base/path).resolve()


def _record_matches(path,record):
    return path.is_file() and path.stat().st_size==record.get('bytes') and file_sha256(path).lower()==str(record.get('sha256','')).lower()


def _store_response_bank_record(
    store, generation: Path, cache_key: str, generation_sha256: str, electrode_count: int, asset_id: str,
    manifest_record: dict[str, Any],
) -> tuple[dict[str, Any], Path]:
    """Read response metadata while holding its exact Store asset."""
    with store.claim(asset_id) as claimed:
        if claimed != generation:
            raise ModelContractError('provider Store response-bank path differs')
        manifest_path = generation/'focus_manifest.json'
        if (_record_path(manifest_record, generation) != manifest_path
                or not _record_matches(manifest_path, manifest_record)):
            raise ModelContractError('provider Store response-bank manifest is incomplete or modified')
        cache = _load_json(manifest_path, 'provider Store response-bank manifest')
        if (cache.get('role') != 'oa_focus_store_response_bank' or cache.get('cache_key') != cache_key
                or cache.get('generation_sha256') != generation_sha256
                or canonical_json_sha256(cache.get('identity')) != cache_key):
            raise ModelContractError('provider Store response-bank identity differs')
        expected = {
            _RAW_NAME,
            *(f'orthogonal_accelerator_focus.pa{index}' for index in range(electrode_count + 1)),
            *(f'orthogonal_accelerator_focus.response{index}.pa' for index in range(1, electrode_count + 1)),
            _RECEIPT_NAME,
        }
        if {row.get('name') for row in cache.get('files', []) if isinstance(row, dict)} != expected:
            raise ModelContractError('provider Store response-bank inventory differs')
        responses = validate_standalone_pa_response_set(generation, cache, _RECEIPT_NAME,
            expected_response_ids=range(1, electrode_count+1), inventory_is_verified=True)
        indexed = {item['name']: item for item in cache['files']}
        return {
            'generation_directory': str(generation), 'store_asset_id': asset_id,
            'raw': indexed[_RAW_NAME], 'receipt_name': _RECEIPT_NAME, 'receipt': indexed[_RECEIPT_NAME],
            'response_ids': list(range(1, electrode_count+1)),
            'responses': [dict(response_id=item.response_id, name=item.name,
                bytes=item.bytes, sha256=item.sha256) for item in responses],
            'published_native_members_opened': False,
        }, manifest_path

def _private_runtime_record(
    result: dict[str, Any], cache_key: str, generation_sha256: str, electrode_count: int,
) -> dict[str, Any]:
    checkpoint_path = Path(str(result.get("runtime_checkpoint_path", ""))).resolve()
    checkpoint = _load_json(checkpoint_path, "provider private runtime checkpoint")
    directory = Path(str(checkpoint.get("directory", ""))).resolve()
    expected_names = [f"orthogonal_accelerator_focus.pa{index}" for index in range(electrode_count + 1)]
    members = checkpoint.get("members")
    if (
        checkpoint.get("role") != "orthogonal_accelerator_shared_runtime_checkpoint"
        or checkpoint.get("status") != "prepared"
        or checkpoint.get("cache_key") != cache_key
        or checkpoint.get("generation_sha256") != generation_sha256
        or checkpoint.get("controller_refine") != "solutions={0}"
        or checkpoint.get("response_refine_performed") is not False
        or checkpoint.get("published_native_members_opened") is not False
        or not directory.is_dir()
        or not isinstance(members, list)
        or [item.get("name") for item in members if isinstance(item, dict)] != expected_names
    ):
        raise ModelContractError("provider private runtime checkpoint identity differs")
    for item in members:
        path = directory / str(item["name"])
        if not path.is_file() or path.stat().st_size != item.get("bytes"):
            raise ModelContractError("provider private runtime member size differs")
    controller = (directory / expected_names[0]).resolve()
    if controller != Path(str(result.get("runtime_controller_path", ""))).resolve():
        raise ModelContractError("provider PA result points at another private runtime controller")
    return {
        "checkpoint": _record(checkpoint_path),
        "directory": str(directory),
        "controller_path": str(controller),
        "member_count": len(expected_names),
    }


if __name__ == "__main__":
    raise SystemExit(main())
