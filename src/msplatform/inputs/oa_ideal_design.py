"""Named author inputs for OA–TOF design search and robust comparison."""
from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from msplatform.contracts.machine_contracts import validate_schema
from msplatform.inputs.oa_ideal_numerics import parse_ideal_numerics
from msplatform.io.strict_json import load_json_object


SEARCH_SCHEMA = "oa_three_zone_search_input.schema.json"
ROBUSTNESS_SCHEMA = "oa_three_zone_robustness_input.schema.json"
DECISION_SCHEMA = "oa_parameter_search_decision.schema.json"


@dataclass(frozen=True)
class OaThreeZoneSearchRequest:
    input_path: Path
    benchmark_run_id: str
    evidence_run_id: str | None = None
    decision_path: Path | None = None
    budget_bytes: int = 64 * 1024 * 1024


@dataclass(frozen=True)
class OaThreeZoneRobustnessRequest:
    input_path: Path
    benchmark_run_id: str
    selection_run_id: str
    decision_path: Path | None = None
    budget_bytes: int = 64 * 1024 * 1024


def load_design_input(path: Path, schema: str):
    document = load_json_object(path)
    if type(document.get("schema_version")) is not int:
        raise ValueError("OA design input schema_version must be an integer")
    validate_schema(document, schema)
    return document, parse_ideal_numerics(document["numerics"])


def load_design_decision(path: Path) -> dict:
    decision = load_json_object(path)
    if type(decision.get("schema_version")) is not int:
        raise ValueError("OA design decision schema_version must be an integer")
    validate_schema(decision, DECISION_SCHEMA)
    if not decision["approved_by"].strip() or not decision["reason"].strip():
        raise ValueError("The OA design decision requires a named author and scientific reason")
    return decision
