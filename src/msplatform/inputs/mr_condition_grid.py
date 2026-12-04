"""Strict author and explicit source inputs for the finite MR condition grid."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from collections.abc import Mapping
from msplatform.components.multi_reflection_tof.condition_grid import condition_points
from msplatform.contracts.machine_contracts import validate_schema
from msplatform.io.manifest_records import validate_file_record
from msplatform.io.strict_json import load_json_object


@dataclass(frozen=True)
class MrConditionGridRequest:
    input_path: Path
    context_path: Path
    composition_plan_path: Path
    origin: str
    local_scope_path: Path | None = None
    provider_reuse_map_path: Path | None = None
    condition_reuse_map_path: Path | None = None
    # Explicit {manifest: FileRecord, checkpoint: FileRecord}; no path inference.
    prior_checkpoint_record: Mapping | None = None


def load_condition_grid(path: Path):
    document = load_json_object(path)
    validate_schema(document,'mr_condition_grid_input.schema.json')
    return document, condition_points(document)


def load_condition_context(path: Path) -> dict:
    document = load_json_object(path)
    if 'legacy_artifact_root' in document:
        raise ValueError('legacy_artifact_root is retired; Store results must provide explicit manifests')
    if type(document.get('schema_version')) is not int or document['schema_version'] != 3 or document.get('role') != 'mr_condition_context':
        raise ValueError('Current MR condition requires its explicit context identity')
    if 'native_runtime_checkpoint_path' in document:
        raise ValueError('MR condition uses a published native_family_manifest')
    validate_file_record(document.get('native_family_manifest'), 'MR condition native_family_manifest')
    return document
