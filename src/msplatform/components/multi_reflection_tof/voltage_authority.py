"""Pure MR P/S electrode grouping and complete candidate voltage projection."""
from __future__ import annotations

import copy
import math
from typing import Any

PS_GROUPS = {"s1": (11, 12), "s2": (13, 14), "p1": (16,), "p2": (17,)}


def resolve_voltage_authority(
    source: dict[str, Any],
    candidate: dict[str, float],
    *,
    mirror_voltages_v: list[float] | None = None,
) -> dict[str, Any]:
    """Derive the single complete voltage authority without changing fixed fields."""
    if set(candidate) != set(PS_GROUPS):
        raise ValueError("candidate must specify exactly s1, s2, p1, p2 in volts")
    voltages = source["analyzer_electrode_voltages_v"]
    if len(voltages) != 20 or any(not math.isfinite(float(v)) for v in voltages):
        raise ValueError("source requires twenty finite analyzer voltages")
    result = copy.deepcopy(source)
    if mirror_voltages_v is not None:
        if len(mirror_voltages_v) != 5 or any(not math.isfinite(float(v)) for v in mirror_voltages_v):
            raise ValueError("mirror requires five finite absolute physical voltages")
        result["analyzer_electrode_voltages_v"][:10] = list(mirror_voltages_v) * 2
    for name, ids in PS_GROUPS.items():
        value = float(candidate[name])
        if not math.isfinite(value):
            raise ValueError("candidate voltages must be finite")
        for electrode in ids:
            result["analyzer_electrode_voltages_v"][electrode - 1] = value
    return result


def candidate_from_mirror_reference(
    source_authority: dict[str, Any], candidate: dict[str, float], *,
    trajectory: dict[str, Any], contract: dict[str, Any],
    reference_authority: dict[str, Any], mirror_summary: dict[str, Any],
    dual_summary: dict[str, Any], reference_trial: dict[str, Any], variation: dict[str, Any],
) -> dict[str, Any]:
    """Derive absolute physical voltages from admitted reference documents.

    This calculation consumes values only; evidence paths and seal admission
    belong to the result reader. Repeated candidates never accumulate mirrors.
    """
    from .operating_authority import apply_terminal_mirror_variation, fixed_mirror_stripe_source_state

    _, _, energy, base_mirror, _ = fixed_mirror_stripe_source_state(
        reference_authority, mirror_summary, dual_summary, contract,
    )
    scale = float(contract["simion"]["nonaccelerator_scale"])
    if not math.isfinite(scale) or scale <= 0 or scale != float(trajectory["simion"]["nonaccelerator_scale"]):
        raise ValueError("mirror reference and active voltage scales differ or are invalid")
    if reference_trial["selected_axial_energy_per_charge_v"] != energy or any(
        not math.isclose(float(a), float(b), rel_tol=0, abs_tol=1e-9)
        for a, b in zip(
            source_authority["analyzer_electrode_voltages_v"][:10],
            reference_trial["analyzer_electrode_voltages_v"][:10], strict=True,
        )
    ):
        raise ValueError("source MPH mirror voltages differ from the reference actual authority")
    mirror_target, _ = apply_terminal_mirror_variation(
        variation=variation, base_voltages=base_mirror, contract=contract, axial_energy_v=energy,
    )
    return resolve_voltage_authority(source_authority, candidate,
                               mirror_voltages_v=[v * scale for v in mirror_target])
