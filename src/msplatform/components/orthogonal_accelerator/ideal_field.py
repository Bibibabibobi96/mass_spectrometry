"""Public two-zone OA ideal FieldProvider in a local SI frame."""
from __future__ import annotations

import numpy as np

from msplatform.fields import FieldRegion, PiecewiseUniformField
from .accelerator_time_focus import accelerator_state

MODEL_ID = "orthogonal_accelerator.two_zone_piecewise_uniform.v1"
FRAME_ID = "orthogonal_accelerator_repeller_to_exit_si_v1"


def two_zone_ideal_field(
    *, repeller_v: float, intermediate_v: float, exit_v: float,
    gap_1_mm: float, gap_2_mm: float, release_position_mm: float | None = None,
) -> PiecewiseUniformField:
    """Project the existing OA theory into static E/B intervals and explicit zero outside field.

    The local z origin is the repeller and +z points toward the exit. Regions are
    lower-inclusive/upper-exclusive. The model has no fringe field, collision,
    space charge or relativistic correction and does not qualify native geometry.
    """
    state = accelerator_state(
        repeller_v, intermediate_v, gap_1_mm, gap_2_mm, exit_v=exit_v,
        release_position_mm=release_position_mm, require_downstream_focus=False,
    )
    zero = np.zeros(3, dtype=np.float64)
    gap_1_m = state.gap1_mm * 1e-3
    gap_2_m = state.gap2_mm * 1e-3
    regions = (
        FieldRegion(0.0, gap_1_m, np.array([0.0, 0.0, state.field1_v_per_mm * 1000.0]), zero),
        FieldRegion(gap_1_m, gap_1_m + gap_2_m,
                    np.array([0.0, 0.0, state.field2_v_per_mm * 1000.0]), zero),
    )
    return PiecewiseUniformField(FRAME_ID, MODEL_ID, "two_zone", 2, regions, zero, zero)
