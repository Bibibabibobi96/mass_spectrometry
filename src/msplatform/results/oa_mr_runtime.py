"""Read the stable native bank identity without per-flight runtime paths."""
from __future__ import annotations
import re
from typing import Any, Mapping
from msplatform.contracts.machine_contracts import ModelContractError

_COMPONENT_ROLES = ("global_fallback", "accelerator", "detector")

def native_bank_identity(receipt: Mapping[str, Any]) -> dict[str, str]:
    """Return stable scientific identity, excluding private per-flight paths."""
    if (receipt.get("schema_version") != 1
            or receipt.get("role") != "mrtof_private_native_corridor_family"
            or receipt.get("status") != "prepared"
            or receipt.get("response_refine_performed") is not False
            or receipt.get("published_native_members_opened") is not False
            or receipt.get("controller_refine") != "solutions={0}"):
        raise ModelContractError("native corridor runtime receipt is invalid")
    result = {}
    for name in ("cache_key", "generation_sha256"):
        value = receipt.get(name)
        if not isinstance(value, str) or re.fullmatch(r"[0-9a-fA-F]{64}", value) is None:
            raise ModelContractError(f"native corridor receipt lacks {name}")
        result[name] = value.upper()
    return result
