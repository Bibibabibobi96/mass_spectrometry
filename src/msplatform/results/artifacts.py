"""Read one published product without restoring its execution environment.

The existing run manifest owns product metadata and file records. This reader
checks only the requested data closure; it never replays a journal or workflow.
Consumers validate the scientific applicability of a product to their inputs.
"""
from __future__ import annotations

import copy
from collections.abc import Callable, Mapping
from dataclasses import dataclass
import json
from pathlib import Path
from typing import Any

from msplatform.io.manifest_records import (
    record_path, verify_record, validate_file_record, require_completed_terminal_publication,
)


ArtifactResolver = Callable[[Mapping[str, Any], Path | None], Path]
ARTIFACT_KINDS = frozenset({
    "historical_detector_export", "cad_geometry", "geometry_artifact", "prepared_model",
    "field_bundle", "field_solution", "scalar_field_samples", "axis_response_samples", "gas_field", "trajectory_result",
    "oa_two_zone_saved_model", "oa_two_zone_simion_evaluation", "solidworks_saved_model_cad",
    "simion_layout_template", "oa_saved_particle_trajectory", "oa_saved_axis_field", "vector_field_sample_comparison",
})


def _verified_path(record: dict[str, Any], *, label: str, base: Path | None,
                   resolver: ArtifactResolver | None) -> Path:
    if resolver is not None:
        path = Path(resolver(copy.deepcopy(record), base))
        if not path.is_absolute():
            raise ValueError("artifact resolver must return an explicit absolute path")
    else:
        if base is None and not Path(record["path"]).is_absolute():
            raise ValueError("artifact manifest reference must be absolute or have an explicit resolver")
        path = record_path(record, base_dir=base)
    verify_record(label, dict(record, path=str(path)))
    return path


@dataclass(frozen=True, init=False)
class OpenedArtifact:
    """An independent metadata snapshot and verified, read-only file locations."""

    kind: str
    product_schema_version: int | None
    product_id: str
    _reference: dict[str, Any]
    _metadata: dict[str, Any]
    _records: dict[str, dict[str, Any]]
    _paths: dict[str, Path]
    _producer: dict[str, Any]
    _manifest_location: Path

    def __init__(self, *, kind: str, product_id: str, reference: dict[str, Any],
                 metadata: dict[str, Any], records: dict[str, dict[str, Any]],
                 paths: dict[str, Path], producer: dict[str, Any], manifest_location: Path | None = None,
                 product_schema_version: int | None = None):
        location = Path(reference['manifest']['path']) if manifest_location is None else Path(manifest_location)
        if not location.is_absolute():
            raise ValueError('opened artifact requires an explicit absolute manifest location')
        for name, value in (("kind", kind), ("product_id", product_id), ("_reference", reference),
                            ("_metadata", metadata), ("_records", records), ("_paths", paths),
                            ("_producer", producer)):
            object.__setattr__(self, name, copy.deepcopy(value))
        object.__setattr__(self, '_manifest_location', location)
        object.__setattr__(self, 'product_schema_version', product_schema_version)
        object.__setattr__(self, '_verified_product', None)

    def verify_product_record(self) -> dict[str, Any] | None:
        """Recheck only a previously authenticated product's manifest, not its payloads.

        Direct manual construction has no authenticated product snapshot. Member
        bytes retain their existing verified-at-open/data_path semantics.
        """
        product = self._verified_product
        if product is None:
            return None
        verify_record("manifest", dict(self._reference["manifest"], path=str(self._manifest_location)))
        require_completed_terminal_publication(self._manifest_location)
        if (product["schema_version"] != self.product_schema_version or product["kind"] != self.kind
                or product["metadata"] != self._metadata or product["data"] != self._records):
            raise ValueError("opened artifact snapshot differs from its authenticated product")
        return copy.deepcopy(product)

    @property
    def reference(self) -> dict[str, Any]:
        return copy.deepcopy(self._reference)

    @property
    def manifest_location(self) -> Path:
        """Location verified at open, preserving the original reference identity.

        Direct manual construction does not validate these bytes. This path
        snapshot is not a second manifest authority or a later integrity check.
        """
        return self._manifest_location

    @property
    def metadata(self) -> dict[str, Any]:
        return copy.deepcopy(self._metadata)

    @property
    def data_records(self) -> dict[str, dict[str, Any]]:
        return copy.deepcopy(self._records)

    def data_record(self, name: str, *, recheck: bool = False) -> dict[str, Any]:
        """Copy one member record, optionally rechecking the bytes at its resolved path."""
        record = copy.deepcopy(self._records[name])
        record["path"] = str(self.data_path(name) if recheck else self._paths[name])
        return record

    @property
    def data_locations(self) -> dict[str, Path]:
        """Return the locations verified when this product was opened.

        This independent snapshot preserves its explicit resolver. It does not
        recheck later bytes or replace an owner's immutable input protection;
        use data_path for another read, or guard these locations by their records.
        """
        return copy.deepcopy(self._paths)

    @property
    def producer(self) -> dict[str, Any]:
        return copy.deepcopy(self._producer)

    def data_path(self, name: str) -> Path:
        """Recheck the selected bytes before another consumer reads them."""
        if name not in self._records:
            raise ValueError(f"product has no declared data member: {name}")
        path = self._paths[name]
        verify_record(name, dict(self._records[name], path=str(path)))
        return path


def open_artifact(reference: Mapping[str, Any] | OpenedArtifact, *, expected_kind: str,
                  resolver: ArtifactResolver | None = None) -> OpenedArtifact:
    """Verify a manifest-bound complete product; no tools, writes, locks or replay.

    Products are extra_fields in the existing manifest, not a separate index:
    {schema_version, kind, status: 'complete', metadata, data: {name: file_record}}.
    Trajectory v2 names its particle tracer; field-solution v2 names its field solver.
    Every selected data record must also be one of that manifest's input/output
    records. Missing unrelated execution code does not invalidate readable data.
    """
    opened = reference if isinstance(reference, OpenedArtifact) else None
    if opened is not None:
        if resolver is not None:
            raise ValueError("opened artifact already has explicit locations; resolver is ambiguous")
        reference = opened.reference
    if expected_kind not in ARTIFACT_KINDS:
        raise ValueError(f"unsupported artifact kind: {expected_kind}")
    if not isinstance(reference, Mapping) or set(reference) != {"manifest", "product_id"}:
        raise ValueError("artifact reference requires manifest record and product_id")
    product_id = reference["product_id"]
    if not isinstance(product_id, str) or not product_id.strip():
        raise ValueError("artifact product_id must be explicit")
    manifest_record = validate_file_record(reference["manifest"], "manifest")
    if opened is None:
        manifest_path = _verified_path(manifest_record, label="manifest", base=None, resolver=resolver)
    else:
        manifest_path = opened.manifest_location
        if not manifest_path.is_absolute():
            raise ValueError("opened artifact manifest location must be absolute")
        verify_record("manifest", dict(manifest_record, path=str(manifest_path)))
    require_completed_terminal_publication(manifest_path)
    manifest = json.loads(manifest_path.read_text(encoding="utf-8-sig"))
    if (not isinstance(manifest, dict) or type(manifest.get("schema_version")) is not int
            or manifest["schema_version"] not in (1, 2) or manifest.get("role") != "simulation_run_manifest"
            or manifest.get("status") not in {"success", "failed", "interrupted", "superseded"}
            or manifest.get("lifecycle_state") == "provisional"):
        raise ValueError("artifact requires an explicitly published terminal run manifest")
    products = manifest.get("products")
    product = products.get(product_id) if isinstance(products, dict) else None
    versions = (2,) if expected_kind == "oa_two_zone_saved_model" else (
        (1, 2) if expected_kind in {"trajectory_result", "field_solution", "axis_response_samples", "scalar_field_samples"}
        else (1,))
    if (not isinstance(product, dict) or type(product.get("schema_version")) is not int
            or product["schema_version"] not in versions
            or product.get("kind") != expected_kind
            or product.get("status") != "complete" or not isinstance(product.get("metadata"), dict)
            or not isinstance(product.get("data"), dict) or not product["data"]):
        raise ValueError("artifact product is missing, incomplete, unknown-version or the wrong kind")
    if expected_kind == "trajectory_result":
        if product["schema_version"] == 2:
            from .trajectory_product import validate_trajectory_metadata
            validate_trajectory_metadata(2, product["metadata"])
        elif "particle_tracer" in product["metadata"]:
            raise ValueError("trajectory metadata name differs from its declared product version")
    if expected_kind == "field_solution":
        from msplatform.contracts.field_solution import validate_field_solution_metadata
        validate_field_solution_metadata(product["schema_version"], product["metadata"], require_solver=False)
    if expected_kind == "oa_two_zone_saved_model":
        from .oa_two_zone_products import validate_two_zone_saved_model
        validate_two_zone_saved_model(product, manifest["status"])
    if expected_kind == "oa_two_zone_simion_evaluation":
        from .oa_two_zone_products import validate_two_zone_simion_evaluation
        validate_two_zone_simion_evaluation(product, manifest["status"])
    if expected_kind == "solidworks_saved_model_cad":
        from .oa_two_zone_products import validate_saved_model_cad
        validate_saved_model_cad(product, manifest["status"])
    if expected_kind == "simion_layout_template":
        from .simion_layout_registration import validate_layout_registration
        validate_layout_registration(product, manifest["status"])
    if expected_kind == "historical_detector_export":
        metadata = product["metadata"]
        if (manifest.get("status") != "success"
                or set(product["data"]) != {"events", "request", "report", "geometry", "analysis_contract", "saved_context"}
                or set(metadata) != {"backend", "scope", "native_particle_solve_count",
                                    "native_field_solve_count", "source_manifest", "source_model", "source_execution_status"}
                or metadata["backend"] != "comsol" or metadata["scope"] != "saved_solution_read_only"
                or not isinstance(metadata["source_execution_status"], str)
                or metadata["source_execution_status"] not in {"success", "failed"}
                or type(metadata["native_particle_solve_count"]) is not int
                or metadata["native_particle_solve_count"] != 0
                or type(metadata["native_field_solve_count"]) is not int
                or metadata["native_field_solve_count"] != 0):
            raise ValueError("historical detector export metadata or data differs")
        validate_file_record(metadata["source_manifest"], "historical source manifest")
        validate_file_record(metadata["source_model"], "historical source model")
    inputs, outputs = manifest.get("inputs"), manifest.get("outputs")
    if not isinstance(inputs, dict) or not isinstance(outputs, list):
        raise ValueError("artifact manifest input/output records are invalid")
    if expected_kind == "historical_detector_export":
        for metadata_name, input_name in (("source_manifest", "source_manifest"), ("source_model", "source_model")):
            identity = product["metadata"][metadata_name]
            declared = validate_file_record(inputs.get(input_name), "historical source input")
            if (record_path(identity, base_dir=manifest_path.parent) != record_path(declared, base_dir=manifest_path.parent)
                    or identity["bytes"] != declared["bytes"]
                    or identity["sha256"].lower() != declared["sha256"].lower()):
                raise ValueError("historical detector source identity is not bound by its producer")
    if expected_kind == "cad_geometry":
        roster_has_request = "cad_export_request" in inputs
        data_has_request = "export_request" in product["data"]
        if (roster_has_request != data_has_request
                or (roster_has_request and inputs["cad_export_request"] != product["data"]["export_request"])):
            raise ValueError("CAD export request differs from the producer input roster")
    bound = [*inputs.values(), *outputs]
    records, paths = {}, {}
    prior_records = opened.data_records if opened is not None else {}
    prior_paths = opened.data_locations if opened is not None else {}
    if opened is not None and (set(prior_records) != set(product["data"]) or set(prior_paths) != set(product["data"])):
        raise ValueError("opened artifact data locations differ from published product")
    located_records = [(manifest_record, manifest_path.resolve())]
    for name, value in product["data"].items():
        if not isinstance(name, str) or not name.strip():
            raise ValueError("artifact data member names must be explicit")
        record = validate_file_record(value, name)
        if record not in bound:
            raise ValueError(f"artifact data member is not bound by the run manifest: {name}")
        records[name] = record
        if opened is None:
            paths[name] = _verified_path(record, label=name, base=manifest_path.parent, resolver=resolver)
        else:
            if prior_records[name] != record:
                raise ValueError(f"opened artifact data record differs from published product: {name}")
            path = Path(prior_paths[name])
            if not path.is_absolute():
                raise ValueError("opened artifact data location must be absolute")
            if any(previous == record and location != path.resolve() for previous, location in located_records):
                raise ValueError("same artifact record has ambiguous locations")
            verify_record(name, dict(record, path=str(path)))
            paths[name] = path
            located_records.append((record, path.resolve()))
    producer = {name: copy.deepcopy(manifest.get(name)) for name in ("run_id", "project", "mode", "status")}
    result = OpenedArtifact(kind=expected_kind, product_id=product_id,
        reference=dict(reference), metadata=product["metadata"], records=records, paths=paths, producer=producer,
        manifest_location=manifest_path, product_schema_version=product["schema_version"])
    object.__setattr__(result, '_verified_product', copy.deepcopy(product))
    return result
