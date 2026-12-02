"""Resolve the Wehnelt build-only applicability through its canonical science."""
from __future__ import annotations

import copy
from typing import Any, Mapping

from msplatform.components.transverse_helical_filament_wehnelt_electron_gun.resolve_contract import resolve_contract
from msplatform.contracts.machine_contracts import ContractError


def resolve_wehnelt_build_request(baseline: Mapping[str, Any], modes: Mapping[str, Any], *,
                                 mode_id: str, evidence_particle_count: int) -> dict:
    """Use the canonical resolver and the same build-only applicability for queries."""
    resolved = resolve_contract(copy.deepcopy(dict(baseline)), copy.deepcopy(dict(modes)),
                                mode_id, evidence_particle_count)
    if resolved["numerical"]["execution_mode"] != "build_only":
        raise ContractError("build_wehnelt_model currently implements only the selected build_only mode")
    return resolved
