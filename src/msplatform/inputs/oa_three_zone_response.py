"""Explicit independent-response or benchmark-bound third-direction request."""
from __future__ import annotations
from dataclasses import dataclass
from pathlib import Path
from msplatform.contracts.machine_contracts import validate_schema
from msplatform.io.strict_json import load_json_object
from msplatform.inputs.oa_ideal_numerics import parse_ideal_numerics
from msplatform.assembly.models.oa_tof.three_zone_response import response_rows

SCHEMA='oa_three_zone_response_input.schema.json'
DECISION_SCHEMA='oa_three_zone_extension_decision.schema.json'


@dataclass(frozen=True)
class OaThreeZoneResponseRequest:
    input_path: Path
    benchmark_run_id: str | None = None
    operator_decision_path: Path | None = None
    budget_bytes: int = 64 * 1024 * 1024


def load_response_input(path: Path):
    document=load_json_object(path)
    if type(document.get('schema_version')) is not int:
        raise ValueError('response schema_version must be an integer')
    validate_schema(document,SCHEMA)
    context=parse_ideal_numerics(document['numerics'],require_three_zone=True)
    return document,context,response_rows(document['panel'],document['reference_baseline'])


def load_extension_decision(path: Path):
    decision=load_json_object(path)
    if type(decision.get('schema_version')) is not int:
        raise ValueError('extension decision schema_version must be an integer')
    validate_schema(decision,DECISION_SCHEMA)
    return decision
