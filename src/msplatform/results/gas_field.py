"""Read published axisymmetric gas fields independently of native execution."""

from collections.abc import Mapping
from typing import Any
from dataclasses import dataclass
from msplatform.contracts.gas_field import GasFieldData, read_gas_field_data, read_gas_grid
from .artifacts import ArtifactResolver, OpenedArtifact, open_artifact


@dataclass(frozen=True)
class OpenedGasField:
    """Original product identity together with its actual neutral data scan."""

    artifact: OpenedArtifact
    data: GasFieldData


def read_gas_field(reference: Mapping[str, Any], *, resolver: ArtifactResolver | None = None) -> OpenedGasField:
    """Verify selected gas data, including the explicit historical manifest format."""
    import json
    from pathlib import Path
    from msplatform.io.manifest_records import validate_file_record, require_completed_terminal_publication
    from .artifacts import _verified_path

    if not isinstance(reference, Mapping) or set(reference) != {"manifest", "product_id"}:
        raise ValueError("Gas field requires explicit manifest and product identity")
    manifest_record = validate_file_record(reference["manifest"], "manifest")
    location = _verified_path(manifest_record, label="manifest", base=None, resolver=resolver)
    require_completed_terminal_publication(location)
    manifest = json.loads(location.read_text(encoding="utf-8-sig"))
    historical = "products" not in manifest
    if not historical:
        artifact = open_artifact(reference, expected_kind="gas_field", resolver=resolver)
    else:
        if (
            type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] not in (1, 2)
            or manifest.get("role") != "simulation_run_manifest"
            or manifest.get("status") != "success"
            or manifest.get("project") not in {"dual_cone_tandem_quadrupole_ion_interface", "dual_cone_tandem_quadrupole"}
            or manifest.get("mode") != "axisymmetric_gas_flow_screening"
            or manifest.get("lifecycle_state") == "provisional"
            or reference["product_id"] != "gas_field"
        ):
            raise ValueError("Unsupported historical gas-field producer")
        inputs, outputs = manifest.get("inputs"), manifest.get("outputs")
        if not isinstance(inputs, dict) or not isinstance(outputs, list):
            raise ValueError("Historical gas-field records are missing")
        records, paths = {}, {}
        for name, old_name in (
            ("science", "gas_flow_science"),
            ("numerics", "comsol_solver_numerics"),
            ("geometry", "resolved_geometry"),
        ):
            records[name] = validate_file_record(inputs.get(old_name), name)
            paths[name] = _verified_path(records[name], label=name, base=location.parent, resolver=resolver)
        numerical = json.loads(paths["numerics"].read_text(encoding="utf-8-sig"))
        for name, output_name in (
            ("field_csv", numerical["artifact_names"]["field_csv"]),
            ("field_metadata", numerical["artifact_names"]["field_metadata"]),
        ):
            matches = [
                record
                for record in outputs
                if isinstance(record, dict) and Path(str(record.get("path", ""))).name == output_name
            ]
            if len(matches) != 1:
                raise ValueError("Historical gas-field output is missing or ambiguous: " + name)
            records[name] = validate_file_record(matches[0], name)
            paths[name] = _verified_path(records[name], label=name, base=location.parent, resolver=resolver)
        metadata = json.loads(paths["field_metadata"].read_text(encoding="utf-8-sig"))
        artifact = OpenedArtifact(
            kind="gas_field",
            product_id="gas_field",
            reference=dict(reference),
            metadata=dict(field_type="axisymmetric_gas", claim_scope=metadata["claim_scope"], legacy_manifest=True),
            records=records,
            paths=paths,
            producer={name: manifest.get(name) for name in ("run_id", "project", "mode", "status")},
            manifest_location=location,
        )
    paths = artifact.data_locations
    if historical:
        data = read_gas_field_data(
            paths["field_csv"], paths["field_metadata"], paths["science"], paths["numerics"], paths["geometry"]
        )
    else:
        if "field_grid" not in paths or "field_csv" in paths:
            raise ValueError("current gas_field requires only the canonical field_grid member")
        data = read_gas_grid(*(artifact.data_path(name) for name in
            ("field_grid", "field_metadata", "science", "numerics", "geometry")))
    return OpenedGasField(artifact=artifact, data=data)
