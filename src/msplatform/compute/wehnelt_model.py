"""Calculate an explicit Wehnelt unsolved model through the existing native owner."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any, Mapping

from msplatform.components.transverse_helical_filament_wehnelt_electron_gun import build_request
from msplatform.components.transverse_helical_filament_wehnelt_electron_gun.resolve_contract import ContractError
from msplatform.io.manifest_records import verify_record
from msplatform.io.strict_json import load_json_object

PROJECT_ID = "transverse_helical_filament_wehnelt_electron_gun"
BUILD_ONLY_MODE = "build_only_smoke"
COMPILED_INPUT_PATHS = {
    "baseline": "config/baseline.json",
    "numerical_modes": "config/numerical_modes.json",
    "resolved_contract": "config/resolved_model.json",
    "mode": "config/modes/build_only_smoke.json",
}


@dataclass(frozen=True)
class WehneltBuildRequest:
    """Explicit author science, numerical mode and unsolved electron inlet count."""

    baseline: Mapping[str, Any]
    modes: Mapping[str, Any]
    mode_id: str
    evidence_particle_count: int


def calculate_wehnelt_model(request: WehneltBuildRequest, *, context, artifact_store=None):
    """Retain the technical builder's canonical validation and protected Store."""
    from msplatform.adapters.comsol.wehnelt_model import build_wehnelt_model

    return build_wehnelt_model(request.baseline, request.modes, mode_id=request.mode_id,
        evidence_particle_count=request.evidence_particle_count, context=context, artifact_store=artifact_store)


def load_compiled_wehnelt_inputs(path: Path) -> tuple[dict[str, Any], dict[str, Any], int]:
    """Verify the registered input bundle and return its public-operation arguments."""
    document = load_json_object(path, error_type=ContractError)
    if (document.get("schema_version") != 1 or document.get("role") != "compiled_execution_inputs"
            or document.get("project_id") != PROJECT_ID):
        raise ValueError("Compiled Wehnelt input identity differs")
    records = document.get("files")
    if not isinstance(records, list):
        raise ValueError("Compiled Wehnelt input files must be an array")
    by_name: dict[str, dict[str, Any]] = {}
    for record in records:
        if not isinstance(record, dict) or not isinstance(record.get("name"), str):
            raise ValueError("Compiled Wehnelt input record is invalid")
        name = record["name"]
        if name in by_name or name not in COMPILED_INPUT_PATHS:
            raise ValueError("Compiled Wehnelt input is missing, unknown or ambiguous: " + name)
        by_name[name] = record
    if set(by_name) != set(COMPILED_INPUT_PATHS):
        missing = sorted(set(COMPILED_INPUT_PATHS) - set(by_name))
        raise ValueError("Compiled Wehnelt input is missing: " + ", ".join(missing))
    root = Path(document["root"]).resolve(strict=True)
    documents = {}
    for name, relative in COMPILED_INPUT_PATHS.items():
        record = by_name[name]
        if record.get("relative_path") != relative:
            raise ValueError("Compiled Wehnelt input path differs: " + name)
        target = (root / relative).resolve(strict=True)
        if not target.is_relative_to(root):
            raise ValueError("Compiled Wehnelt input escapes its frozen root: " + name)
        verify_record(name, dict(path=str(target), exists=True,
                                 bytes=record["bytes"], sha256=record["sha256"]))
        documents[name] = load_json_object(target, error_type=ContractError)
    mode = documents["mode"]
    if (mode.get("mode") != BUILD_ONLY_MODE or mode.get("numerical_contract")
            != "../numerical_modes.json#/modes/" + BUILD_ONLY_MODE):
        raise ValueError("Compiled Wehnelt mode identity differs")
    evidence = documents["resolved_contract"].get("evidence", {})
    count = evidence.get("requested_particle_count") if isinstance(evidence, dict) else None
    if type(count) is not int:
        raise ValueError("Compiled Wehnelt resolved contract requires an explicit particle count")
    expected = build_request.resolve_wehnelt_build_request(
        documents["baseline"], documents["numerical_modes"],
        mode_id=BUILD_ONLY_MODE, evidence_particle_count=count,
    )
    if documents["resolved_contract"] != expected:
        raise ValueError("Frozen Wehnelt baseline, numerical mode, and resolved contract differ")
    return documents["baseline"], documents["numerical_modes"], count
