"""Admit the physical contents of a caller-bound recorded MR field/model asset."""
from __future__ import annotations
from pathlib import Path
from typing import Any

from msplatform.results.mr_physical_model import read_recorded_mr_model
from msplatform.components.multi_reflection_tof.physical_model import validate_physical_contents


def admit_recorded_mr_model(path: Path, *,
        inherited_detector_return_path: dict[str, Any] | None = None,
        inherited_mirror_power_supply_limits_v: dict[str, dict[str, float]] | None = None) -> dict[str, Any]:
    """Validate declared artifact contents, retaining the caller's existing seals/locks.

    This never selects a current author or fills missing physical coefficients.
    The established inherited inputs are non-geometric policies only.
    """
    return validate_physical_contents(read_recorded_mr_model(path),
        inherited_detector_return_path=inherited_detector_return_path,
        inherited_mirror_power_supply_limits_v=inherited_mirror_power_supply_limits_v)
