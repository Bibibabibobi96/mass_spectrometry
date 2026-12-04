"""Read exact SDS runtime/source records; never select a new native run."""
from __future__ import annotations

import json
from contextlib import contextmanager, ExitStack
import re
from pathlib import Path
from typing import Any

from msplatform.io.file_identity import file_sha256, guarded_file_identity
from msplatform.io.manifest_records import validate_file_record, record_path, verify_record, file_record

SHA256 = re.compile(r"^[0-9A-Fa-f]{64}$")


def _load(path: Path, role: str) -> dict[str, Any]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict) or value.get("role") != role:
        raise ValueError(f"unexpected contract role: {path}")
    return value



def validate_runtime_manifest(path: Path, interface: dict[str, Any]) -> tuple[dict[str, Any], Path]:
    manifest = _load(path, interface["runtime_artifact_contract"]["manifest_role"])
    required = set(interface["runtime_artifact_contract"]["required_manifest_keys"])
    if set(manifest) != required:
        raise ValueError("gas-field manifest keys differ from the governed interface")
    if (interface["schema_version"] != 2 or manifest["schema_version"] != 2
            or manifest["project_id"] != interface["project_id"]):
        raise ValueError("gas-field manifest identity differs")
    source_record = manifest["source"]
    rebuilt_uniform = None
    if not isinstance(source_record, dict):
        raise ValueError("gas-field source record must be an object")
    source_kind = source_record.get("kind")
    if source_kind not in interface["runtime_artifact_contract"]["allowed_source_kinds"]:
        raise ValueError("gas-field source kind is not governed")
    if source_kind == "validated_comsol_axisymmetric_rz":
        expected_source_keys = {"kind", "producer_reference", "field_grid", "metadata", "source_contract_sha256", "source_contract_records"}
        if set(source_record) != expected_source_keys:
            raise ValueError("COMSOL gas-field source record differs")
        reference = source_record["producer_reference"]
        source_base = None
        if reference is not None:
            if not isinstance(reference, dict) or set(reference) != {"manifest", "product_id"}:
                raise ValueError("COMSOL gas source requires its explicit original product")
            verify_record("gas source manifest", reference["manifest"])
            source_base = Path(reference["manifest"]["path"]).parent
            producer = json.loads(Path(reference["manifest"]["path"]).read_text(encoding="utf-8-sig"))
            if producer.get("status") != "success":
                raise ValueError("COMSOL gas source producer is not successful")
            product = producer.get("products", {}).get(reference["product_id"])
            if "products" in producer and (not isinstance(product, dict)
                    or product.get("kind") != "gas_field" or product.get("status") != "complete"):
                raise ValueError("COMSOL gas source differs from explicit producer")
            if "products" not in producer and reference["product_id"] != "gas_field":
                raise ValueError("COMSOL gas source differs from explicit producer")
            for key, role in (("field_grid", "field_grid"), ("metadata", "field_metadata")):
                if product is not None:
                    if product.get("kind") != "gas_field" or product.get("data", {}).get(role) != source_record[key]:
                        raise ValueError("COMSOL gas source differs from explicit producer")
                elif source_record[key] not in producer.get("outputs", []):
                    raise ValueError("COMSOL gas source differs from explicit producer")
        for role in ("field_grid", "metadata"):
            source_file = validate_file_record(source_record[role], "gas " + role)
            if source_base is None and not Path(source_file["path"]).is_absolute():
                raise ValueError("direct gas source records require explicit absolute locations")
            verify_record("gas " + role, dict(source_file, path=str(record_path(source_file, base_dir=source_base))))
        for name, source_name in (("science", "gas_flow_science"), ("numerics", "comsol_solver_numerics"), ("geometry", "resolved_geometry")):
            record = validate_file_record(source_record["source_contract_records"][name], name)
            if source_base is None and not Path(record["path"]).is_absolute():
                raise ValueError("direct gas source records require explicit absolute locations")
            verify_record("gas " + name, dict(record, path=str(record_path(record, base_dir=source_base))))
            if record["sha256"].lower() != source_record["source_contract_sha256"][source_name]:
                raise ValueError("COMSOL gas source-contract identity differs")
        hashes = source_record["source_contract_sha256"]
        if (
            not isinstance(hashes, dict)
            or set(hashes)
            != {
                "gas_flow_science",
                "comsol_solver_numerics",
                "resolved_geometry",
            }
            or any(not SHA256.fullmatch(str(value)) for value in hashes.values())
        ):
            raise ValueError("COMSOL gas-field source-contract identities differ")
    else:
        if set(source_record) != {"kind", "spec_record", "interface_record", "environment_record", "geometry_record", "environment_snapshot"}:
            raise ValueError("uniform gas-field source identities differ")
        for name in ("spec_record", "interface_record", "environment_record", "geometry_record"):
            verify_record("uniform gas " + name, validate_file_record(source_record[name], name))
        def source_document(name):
            return json.loads(Path(source_record[name]["path"]).read_text(encoding="utf-8-sig"))
        if source_document("interface_record") != interface:
            raise ValueError("uniform gas interface differs from selected authority")
        from msplatform.components.dual_cone_tandem_quadrupole.gas_field import prepare_uniform_rear_gas_field
        rebuilt_uniform, rebuilt = prepare_uniform_rear_gas_field(source_document("spec_record"), interface=interface,
            environment_author=source_document("environment_record"), geometry=source_document("geometry_record"),
            environment_record=source_record["environment_record"], geometry_record=source_record["geometry_record"],
            spec_record=source_record["spec_record"], interface_record=source_record["interface_record"])
        if rebuilt["source"]["environment_snapshot"] != source_record["environment_snapshot"]:
            raise ValueError("uniform gas environment snapshot differs from its authors")
    if manifest["coordinate_frame"] != interface["runtime_artifact_contract"]["coordinate_frame"]:
        raise ValueError("gas-field coordinate frame differs")
    if manifest["domain"] != interface["runtime_artifact_contract"]["domain"]:
        raise ValueError("gas-field domain does not cover the governed transport domain exactly")
    if manifest["interpolation_policy"] != interface["runtime_artifact_contract"]["sampling_policies"][source_kind]["interpolation_policy"]:
        raise ValueError("gas-field interpolation policy differs from the governed interface")
    from msplatform.components.dual_cone_tandem_quadrupole.gas_field import runtime_support_domain
    support = runtime_support_domain(interface, source_kind)
    expected_support = dict(minimum_z_mm=support.minimum_z_mm, maximum_z_mm=support.maximum_z_mm,
        minimum_radius_mm=support.minimum_radius_mm, maximum_radius_mm=support.maximum_radius_mm)
    if (manifest["sampling"] != interface["runtime_artifact_contract"]["sampling_policies"][source_kind]
            or manifest["support_domain"] != expected_support):
        raise ValueError("gas-field sampling policy or effective support differs")
    if not isinstance(manifest["field_id"], str) or not manifest["field_id"].strip():
        raise ValueError("gas-field identity must be explicit")
    record = manifest["runtime_lua"]
    if not isinstance(record, dict) or set(record) != {"path", "sha256"}:
        raise ValueError("gas-field runtime_lua record differs")
    runtime = Path(record["path"]).resolve()
    expected = str(record["sha256"])
    if not runtime.is_file() or not SHA256.fullmatch(expected):
        raise ValueError("gas-field runtime Lua is missing or has an invalid SHA-256")
    if file_sha256(runtime).upper() != expected.upper():
        raise ValueError("gas-field runtime Lua SHA-256 differs")
    source = runtime.read_text(encoding="utf-8")
    for name in interface["runtime_artifact_contract"]["runtime_lua_required_functions"]:
        if not re.search(rf"\b{name}\s*=\s*function\b|\bfunction\s+[^\n]*\b{name}\b", source):
            raise ValueError(f"gas-field runtime Lua omits required function {name}")
    if rebuilt_uniform is not None:
        from msplatform.adapters.simion.gas_runtime import compile_gas_runtime
        if source != compile_gas_runtime(rebuilt_uniform):
            raise ValueError("uniform gas runtime differs from its resolved environment")
    return manifest, runtime





@contextmanager
def guard_runtime_manifest(path: Path, interface: dict[str, Any]):
    """Hold the selected raw ABI and every consumed original seal without executing it."""
    path = Path(path).resolve(strict=True)
    with ExitStack() as stack:
        manifest_record = file_record(path, 'required_evidence')
        stack.enter_context(guarded_file_identity(path, expected_bytes=manifest_record['bytes'],
            expected_sha256=manifest_record['sha256']))
        manifest = _load(path, interface['runtime_artifact_contract']['manifest_role'])
        source = manifest.get('source', {})
        if not isinstance(source, dict):
            raise ValueError('gas-field source must be an explicit object')
        base = None
        def hold(record, label, *, base_dir=None, complete=True):
            if complete:
                value = validate_file_record(record, label)
                selected = record_path(value, base_dir=base_dir)
                size, sha = value['bytes'], value['sha256']
            else:
                selected = Path(record['path']).resolve(strict=True)
                size, sha = selected.stat().st_size, record['sha256']
            try:
                stack.enter_context(guarded_file_identity(selected, expected_bytes=size, expected_sha256=sha))
            except ValueError:
                if complete:
                    # Preserve the original attested source-record rejection contract.
                    verify_record(label, dict(value, path=str(selected)))
                raise
        reference = source.get('producer_reference')
        if source.get('kind') == 'validated_comsol_axisymmetric_rz':
            if reference is not None:
                hold(reference['manifest'], 'runtime producer manifest')
                base = Path(reference['manifest']['path']).parent
            for name in ('field_grid', 'metadata'):
                hold(source[name], name, base_dir=base)
            for name, record in source['source_contract_records'].items():
                hold(record, name, base_dir=base)
        elif source.get('kind') == 'prescribed_uniform_rear_gas':
            for name in ('spec_record', 'interface_record', 'environment_record', 'geometry_record'):
                hold(source[name], name)
        hold(manifest['runtime_lua'], 'runtime Lua', complete=False)
        yield validate_runtime_manifest(path, interface)
