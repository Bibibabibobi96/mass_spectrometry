"""Existing native dual-stripe L0 calculation; execution remains caller-owned."""
from __future__ import annotations
from typing import Any
from collections.abc import Mapping, Sequence

def analyze_native_dual_stripe_l0(contract: dict[str, Any], biases_v: Sequence[float], *,
                                  accelerator_geometry_authority: Mapping[str, Any],
                                  axial_energy_per_charge_v: float | None = None) -> dict[str, Any]:
    """Analyze selected MR Stripe response with its original native OA-envelope checks.

    Bias/energy errors precede geometry errors, which precede width/mapping errors.
    Inputs retain volts per charge and mm; this performs no native execution.
    """
    from msplatform.components.multi_reflection_tof.dual_stripe_l0 import (
        _nominal_dual_stripe_response, _complete_dual_stripe_response,
    )
    stripe, values = _nominal_dual_stripe_response(
        contract, biases_v, axial_energy_per_charge_v=axial_energy_per_charge_v)
    from msplatform.backends.simion.mr_geometry import resolve_mr_geometry
    resolved = resolve_mr_geometry(contract, accelerator_geometry_authority=accelerator_geometry_authority)
    return _complete_dual_stripe_response(stripe, values, resolved)
