"""Path-free identity of one sealed fractional RF PA family."""

from __future__ import annotations

import re
from typing import Any


def validate_pa_core_inventory(
    records: Any, *, stem: str, response_ids: list[int] | None = None,
) -> dict[str, dict[str, Any]]:
    """Validate content identities, without reopening PA files or accepting layout members."""
    mandatory = {stem + suffix for suffix in (".pa#", ".pa0", ".pa-surf")}
    if not isinstance(records, dict) or not mandatory < records.keys():
        raise ValueError("SIMION PA core inventory is incomplete")
    if response_ids is not None and records.keys() != mandatory | {f"{stem}.pa{n}" for n in response_ids}:
        raise ValueError("SIMION PA core inventory is incomplete or differs from the response namespace")
    response_name = re.escape(stem) + r"\.pa[1-9][0-9]*"
    for filename, identity in records.items():
        if ((filename not in mandatory and (not isinstance(filename, str)
                                            or re.fullmatch(response_name, filename) is None))
                or not isinstance(identity, dict) or set(identity) != {"bytes", "sha256"}
                or type(identity["bytes"]) is not int or identity["bytes"] <= 0
                or not isinstance(identity["sha256"], str)
                or re.fullmatch(r"[A-F0-9]{64}", identity["sha256"]) is None):
            raise ValueError("Invalid SIMION PA core inventory identity")
    return dict(sorted(records.items()))
