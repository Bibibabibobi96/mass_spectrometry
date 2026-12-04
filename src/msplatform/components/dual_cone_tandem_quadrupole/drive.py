"""Physical static and opposed-group RF drive validation for the dual-cone device."""
from __future__ import annotations

import copy
import math


def _finite(value, name):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ValueError(name + " must be finite")
    return value


def validate_dual_cone_drive(electric_field):
    """Select physical voltages and waveform parameters without native electrode IDs."""
    static = electric_field["static_electrodes_v"]
    if set(static) != {"first_cone", "second_cone", "downstream_aperture_plate"}:
        raise ValueError("dual-cone static electrode bindings differ")
    for name in ("first_cone", "second_cone", "downstream_aperture_plate"):
        _finite(static[name], name)
    selected = dict(static_electrodes_v=copy.deepcopy(static))
    for name in ("stage_1", "stage_2"):
        stage = electric_field[name]
        if stage["waveform"] not in {"sine", "cosine"}:
            raise ValueError("unsupported actual RF waveform")
        for key in (
            "frequency_hz", "phase_rad", "rf_amplitude_v_zero_to_peak_per_group",
            "dc_amplitude_v_per_group", "common_mode_offset_v",
        ):
            _finite(stage[key], name + "." + key)
        if stage["frequency_hz"] <= 0 or stage["rf_amplitude_v_zero_to_peak_per_group"] < 0:
            raise ValueError("RF frequency/amplitude outside its physical domain")
        selected[name] = {key: copy.deepcopy(stage[key]) for key in (
            "waveform", "frequency_hz", "phase_rad", "rf_amplitude_v_zero_to_peak_per_group",
            "dc_amplitude_v_per_group", "common_mode_offset_v")}
    return selected
