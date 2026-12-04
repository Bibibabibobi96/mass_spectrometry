"""Compile the Ion Processor native electrode schedule on the instrument clock."""
from __future__ import annotations

import math
from typing import Any


def require_zero_schedule_epoch(epoch_us: Any, *, authority: str = 'IP schedule') -> None:
    """Require the zero instrument epoch supported by the joint IP schedule."""
    if type(epoch_us) not in (int, float) or epoch_us != 0:
        raise ValueError(f'{authority} requires the existing zero instrument epoch')


def derive_native_timing(baseline: dict[str, Any]) -> dict[str, Any]:
    """Compile author-selected LP switch alignment on the instrument clock.

    Eight ULPs of the computed half-cycle index cover phase arithmetic roundoff
    at an already-zero request; this is not a physical switching tolerance.
    Other consumers read the frozen result and never recompute alignment.
    """
    electric, clock, schedule = (baseline[key] for key in ("electric", "clock", "schedule"))
    frequency = electric["rf_frequency_hz"] * 1e-6
    phase_cycles = clock["rf_phase_rad"] / (2 * math.pi)
    requested = schedule["extraction_start_us"]
    delay = electric["rf_quench_delay_cycles"]
    alignment = electric["rf_quench_alignment"]
    if not isinstance(alignment, str) or alignment not in {"requested_time", "next_cosine_zero"}:
        raise ValueError("unsupported electric.rf_quench_alignment")
    if not all(math.isfinite(value) for value in (frequency, phase_cycles, requested, delay, clock["epoch_us"])) or frequency <= 0 or delay <= 0:
        raise ValueError("invalid native RF timing inputs")
    if alignment == "requested_time":
        primary = requested
        roundoff_us = 0
        policy = "requested_instrument_time_v1"
    else:
        if 2 * delay != round(2 * delay):
            raise ValueError("side RF zero switching requires a positive integer number of half-cycles")
        index = 2 * (frequency * (clock["epoch_us"] + requested) + phase_cycles) - .5
        if not math.isfinite(index):
            raise ValueError("native RF timing phase overflows its finite clock")
        roundoff = 8 * math.ulp(index)
        nearest = round(index)
        if abs(index - nearest) <= roundoff:
            primary = requested
        else:
            primary = (.25 + .5 * math.ceil(index) - phase_cycles) / frequency - clock["epoch_us"]
            if primary < requested:
                raise ValueError("derived primary RF quench precedes its requested time")
        roundoff_us = roundoff/(2*frequency)
        policy = "cosine_zero_at_or_after_requested_v1"
    pulse = primary + delay / frequency
    if not schedule["lift_end_us"] <= primary < pulse < schedule["terminal_us"]:
        raise ValueError("derived RF quench/pulse must follow lift and precede terminal time")
    return dict(schema_version=1, role="native_electrode_timing",
                policy=policy, requested_quench_us=requested,
                primary_quench_us=primary, side_quench_us=pulse, pulse_start_us=pulse,
                alignment_roundoff_us=roundoff_us)


def validate_schedule_authority(schedule, clock, resolved):
    """Validate the physical IP schedule, selected design and instrument clock."""
    import copy
    from msplatform.contracts.clock import ClockIdentity, require_same_clock
    from msplatform.components.ion_processor.native_geometry import select_physical_design
    def _exact(value, fields, label):
        from collections.abc import Mapping
        if not isinstance(value, Mapping) or set(value) != fields:
            raise ValueError(f'{label} fields differ')
    def _finite(value, label):
        if type(value) not in (int, float) or not math.isfinite(value):
            raise ValueError(f'{label} must be finite')
        return float(value)
    _exact(schedule, {'baseline', 'native_operating_point', 'clock'}, 'IP schedule authority')
    _exact(schedule['clock'], {'clock_epoch_id', 'authority_sha256'}, 'IP schedule clock')
    require_same_clock(ClockIdentity(**dict(schedule['clock'])), ClockIdentity(
        clock['clock_epoch_id'], clock['authority_sha256']))
    baseline, point = schedule['baseline'], schedule['native_operating_point']
    require_zero_schedule_epoch(baseline['clock']['epoch_us'])
    choice = baseline.get('physical_design_selection')
    if not isinstance(choice, dict) or set(choice) != {'native_grid_mm', 'native_aux_segments'}:
        raise ValueError('IP schedule requires its explicit selected geometry authority')
    actual = select_physical_design(baseline, selection_grid_mm=choice['native_grid_mm'],
                                          auxiliary_segments=choice['native_aux_segments'])
    if actual != resolved:
        raise ValueError('IP schedule baseline differs from selected physical authority')
    point_fields = set('schema_version capture_hp_offset_v capture_lp_offset_v guide_offset_v hp_aux_capture_relative_v hp_aux_transfer_relative_v hp_transfer_offset_v lp_outer_relative_v lp_inner_relative_v entrance_lens_v end_lens_relative_v extraction_push_relative_v extraction_pull_relative_v extraction_shield_relative_v lift_v'.split())
    _exact(point, point_fields, 'IP native operating point')
    if type(point['schema_version']) is not int or point['schema_version'] != 1:
        raise ValueError('unsupported IP native operating point')
    for key in point_fields - {'schema_version'}: _finite(point[key], 'IP operating point '+key)
    stage = baseline['schedule']
    if not (0 < stage['capture_end_us'] < stage['transfer_end_us'] < stage['lift_end_us']
            == stage['extraction_start_us'] < stage['terminal_us']):
        raise ValueError('IP stage schedule differs from the existing ordered policy')
    if _finite(baseline['electric']['rf_peak_to_peak_v'], 'IP RF amplitude') <= 0 or _finite(
            baseline['electric']['guide_rf_peak_to_peak_v'], 'IP guide RF amplitude') <= 0:
        raise ValueError('IP RF and guide amplitudes must be positive')
    timing = derive_native_timing(baseline)
    return dict(baseline=copy.deepcopy(baseline), native_operating_point=copy.deepcopy(point),
                native_timing=timing, clock=copy.deepcopy(schedule['clock']))
