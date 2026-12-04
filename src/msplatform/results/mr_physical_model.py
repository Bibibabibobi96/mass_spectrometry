"""Decode an explicitly selected recorded MR model without admitting a new author."""
from __future__ import annotations

import json
from pathlib import Path
from typing import Any
from msplatform.contracts.machine_contracts import ModelContractError


def read_recorded_mr_model(path: Path) -> dict[str, Any]:
    """Read declared artifact bytes; the caller owns manifest seals and read locks.

    This data codec does not select a default or authorize execution. Upper
    admission applies the physical science and any explicit inherited policy.
    """
    data = json.loads(Path(path).read_text(encoding="utf-8"))
    if (not isinstance(data, dict) or type(data.get("schema_version")) is not int
            or data.get("schema_version") not in (1, 2)
            or data.get("project_id") != "multi_reflection_tof"):
        raise ModelContractError("recorded MR physical model has an unsupported identity")
    if data["schema_version"] == 2 and data.get("role") != "mrtof_physical_model_input":
        raise ModelContractError("recorded MR physical model has an unsupported role")
    return data
