"""Current unqualified OA–TOF design identity, independent of solver and Store."""

from collections.abc import Mapping
from typing import Any

from msplatform.contracts.machine_contracts import ContractError, validate_schema

RESOLVED_DESIGN_SCHEMA = "oa_three_zone_resolved_design.schema.json"
RESOLVED_DESIGN_VERSION = 3


def resolved_design_identity() -> dict[str, int | str]:
    """Identity of a new assembly-owned design; not a physical composition ID."""
    return {
        "schema_version": RESOLVED_DESIGN_VERSION,
        "role": "oa_tof_three_zone_resolved_design",
        "owner_kind": "assembly",
        "owner_id": "instrument_assembly",
        "scientific_qualification": "not_granted",
    }


def validate_resolved_design(document: Mapping[str, Any]) -> None:
    """Admit only the current complete design; archived v2 is not normalized."""
    if type(document.get("schema_version")) is not int or document["schema_version"] != RESOLVED_DESIGN_VERSION:
        raise ContractError("OA three-zone resolved design requires integer schema_version 3")
    validate_schema(dict(document), RESOLVED_DESIGN_SCHEMA)
