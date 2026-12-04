"""Exact workpoint checkpoint records shared by cold reconstruction and admission.

These readers classify no scientific outcome, create no checkpoint, and authorize
no execution. Current Store admission supplies its separate owner/stop proofs.
"""
from __future__ import annotations

from dataclasses import dataclass
import hashlib
import json
from pathlib import Path
from typing import Any, Mapping
from msplatform.contracts.machine_contracts import ModelContractError

CHILD_MODE = 'oa_mr'

def load_checkpoint_object(path: Path, label: str) -> dict[str, Any]:
    try:
        value = json.loads(path.read_text(encoding="utf-8-sig"))
    except (OSError, json.JSONDecodeError) as exc:
        raise ModelContractError(f"{label} is unreadable: {path}") from exc
    if not isinstance(value, dict):
        raise ModelContractError(f"{label} must be a JSON object")
    return value

def checkpoint_sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()

def manifest_output(manifest_path: Path, name: str) -> Path:
    manifest = load_checkpoint_object(manifest_path, "child manifest")
    matches = [item for item in manifest.get("outputs", []) if Path(str(item.get("path", ""))).name == name]
    if len(matches) != 1:
        raise ModelContractError(f"child manifest must bind exactly one {name}")
    result = Path(str(matches[0]["path"]))
    if not result.is_absolute():
        result = manifest_path.parent / result
    if not result.is_file() or checkpoint_sha256(result).lower() != str(matches[0].get("sha256", "")).lower():
        raise ModelContractError(f"child manifest output is missing or changed: {name}")
    return result.resolve()

def require_successful_child(path: Path) -> dict[str, Any]:
    value = load_checkpoint_object(path, "child manifest")
    if (
        value.get("schema_version") != 2
        or value.get("role") != "simulation_run_manifest"
        or value.get("project") != "instrument_assembly"
        or value.get("mode") != CHILD_MODE
        or value.get("status") != "success"
    ):
        raise ModelContractError(f"child manifest is not verified success: {path}")
    return value

@dataclass(frozen=True)
class LineageEntries:
    manifests: dict[int, Path]
    run_ids: dict[int, str]
    decisions: dict[int, Path]
    ignored_trailing_iterations: list[int]


def read_lineage_entries(lineage: Mapping[str, Any], *, completed: int | None = None,
                         base_dir: Path | None = None) -> LineageEntries:
    """Use the original continuous row and exact file-hash checks once.

    completed limits cold reconstruction of a retained prefix. Current admission
    reads all rows, then applies its same-Store status and causal-parent guards.
    """
    children = lineage.get('children')
    if not isinstance(children, list):
        raise ModelContractError('old parent lineage children are invalid')
    if completed is None:
        completed = len(children)
    manifests, run_ids, decisions, ignored = {}, {}, {}, []
    for expected_iteration, item in enumerate(children, 1):
        if not isinstance(item, Mapping) or item.get('iteration') != expected_iteration:
            raise ModelContractError('old parent lineage iterations are not continuous')
        child_path = Path(str(item.get('child_manifest', '')))
        if base_dir is not None and not child_path.is_absolute():
            child_path = base_dir / child_path
        child_run_id = item.get('run_id')
        if (not isinstance(child_run_id, str) or not child_run_id
                or not child_path.is_file()
                or checkpoint_sha256(child_path).lower() != str(item.get('child_manifest_sha256', '')).lower()):
            raise ModelContractError('old parent lineage child manifest identity differs')
        if expected_iteration > completed:
            ignored.append(expected_iteration)
            continue
        manifests[expected_iteration] = child_path
        run_ids[expected_iteration] = child_run_id
        decision_text = item.get('decision')
        if decision_text is not None:
            decision = Path(str(decision_text))
            if base_dir is not None and not decision.is_absolute():
                decision = base_dir / decision
            if not decision.is_file() or checkpoint_sha256(decision).lower() != str(item.get('decision_sha256', '')).lower():
                raise ModelContractError('old parent lineage decision identity differs')
            decisions[expected_iteration] = decision
    return LineageEntries(manifests, run_ids, decisions, ignored)
