"""Decode the recorded MR event wire without importing scientific analysis."""
from __future__ import annotations

from collections.abc import Iterable
from io import StringIO
import math
import re
from typing import Any


EVENT = re.compile(r"^MRTOF_EVENT\s+(?P<kind>\w+)\s+(?P<fields>.*)$")


FIELD = re.compile(r"(?P<key>[A-Za-z_]+)=(?P<value>[^\s]+)")


REQUIRED_FIELDS = {
    "turn": {"ion", "n", "t_us", "z_mm"},
    "fast_turn": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "slow_turn": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm"},
    "p1_plane": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "prism_entry": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "prism_pass": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "pre_injection_mirror_turn": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "p2_low_field_reference": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "p2_low_field_crossing": {
        "ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us",
        "inside_aperture", "direction_ok",
    },
    "pre_origin_positive_mirror_turn": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "drift_phase_origin": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "drift_phase_candidate": {"ion", "k", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "drift_phase_return": {"ion", "k", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "drift_coordinate_return": {"ion", "k_before", "fractional_k", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "target_k_phase_sample": {"ion", "k", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "prism_voltage_switch": {"ion", "electrode", "t_us", "from_v", "to_v"},
    "post_return_mirror_turn": {"ion", "n", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "return_origin_mirror_turn": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "return_p2_entry": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "return_p2_pass": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "return_positive_mirror_turn": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "nonmirror_reversal": {
        "ion", "direction_before", "direction_after", "t_us",
        "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us",
    },
    "accelerator_launch_vz_zero": {
        "ion", "direction_before", "direction_after", "t_us",
        "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us",
    },
    "return_p1_entry": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "return_p1_pass": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "slow_coordinate_y0": {"ion", "n", "direction_y", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "central_plane": {"ion", "n", "t_us", "x_mm", "y_mm"},
    "central_plane_directional": {"ion", "n", "direction_z", "t_us", "x_mm", "y_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "detector": {"ion", "t_us", "x_mm", "y_mm", "z_mm"},
    "detector_plane": {"ion", "direction_z", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"},
    "observation_candidate": {"ion", "field", "status", "reason", "t_us"},
    "instance_transition": {"ion", "t_us", "instance", "x_mm", "y_mm", "z_mm"},
    "accelerator_pulse_off": {
        "ion", "t_us", "from_instance", "to_instance", "x_mm", "y_mm", "z_mm",
    },
    "accelerator_safe_exit": {
        "ion", "t_us", "from_instance", "to_instance", "x_mm", "y_mm", "z_mm",
        "vx_mm_us", "vy_mm_us", "vz_mm_us",
    },
    "accelerator_geometric_exit": {
        "ion", "localization", "t_us", "x_mm", "y_mm", "z_mm",
        "vx_mm_us", "vy_mm_us", "vz_mm_us",
    },
    "accelerator_reentry": {
        "ion", "t_us", "instance", "x_mm", "y_mm", "z_mm",
        "vx_mm_us", "vy_mm_us", "vz_mm_us",
    },
    "accelerator_global_pulse_applied": {
        "ion", "t_us", "scheduled_t_us", "instance", "x_mm", "y_mm", "z_mm", "trigger",
    },
    "local_field_handoff": {"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us", "to_instance"},
    "target_k": {"ion", "k", "t_us", "x_mm", "y_mm", "z_mm"},
    "splat": {"ion", "code", "t_us", "turns"},
    "terminal": {"ion", "splat", "t_us", "turns"},
}


LOG_REQUIRED_FIELDS = {
    **REQUIRED_FIELDS,
    "terminal": REQUIRED_FIELDS["terminal"] | {
        "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us", "central_crossings",
    },
    "splat": REQUIRED_FIELDS["splat"] | {"x_mm", "y_mm", "z_mm", "central_crossings"},
}


def is_integer(value: object, *, minimum: int | None = None) -> bool:
    return (type(value) in (int, float) and math.isfinite(value)
            and int(value) == value and (minimum is None or value >= minimum))


def is_half_integer(value: object, *, minimum: float | None = None) -> bool:
    return (type(value) in (int, float) and math.isfinite(value)
            and int(round(2.0 * value)) == 2.0 * value
            and (minimum is None or value >= minimum))


def event_error(event: dict[str, Any]) -> str | None:
    kind = event.get("kind")
    if kind not in REQUIRED_FIELDS or not REQUIRED_FIELDS[kind] <= event.keys():
        return "unknown_event_or_missing_fields"
    string_fields = {
        "name", "region", "face", "trigger", "termination_kind", "reason", "localization",
        "field", "status",
    }
    if any(type(value) not in (float, int) or not math.isfinite(value)
           for key, value in event.items()
           if key not in {"kind", *string_fields}):
        return "nonfinite_or_nonnumeric_event_field"
    for key in string_fields:
        if key in event and (not isinstance(event[key], str) or not event[key]):
            return "invalid_event_identity"
    if kind == "observation_candidate":
        dispositions = {
            "rejected": "terminal_precedes_candidate_event",
            "unknown": "terminal_precedes_candidate_interval_end",
        }
        if (event["field"] not in REQUIRED_FIELDS or event["field"] == kind
                or dispositions.get(event["status"]) != event["reason"]):
            return "invalid_observation_candidate_disposition"
    if not is_integer(event["ion"], minimum=1) or event["t_us"] < 0:
        return "invalid_particle_id_or_time"
    for key in (
        "turns", "central_crossings", "n", "half_cycles", "electrode", "to_instance",
        "inside_aperture", "direction_ok",
    ):
        if key in event and not is_integer(event[key], minimum=0):
            return "invalid_event_counter"
    for key in ("inside_aperture", "direction_ok"):
        if key in event and event[key] not in (0, 1):
            return "invalid_boolean_flag"
    for key in ("k", "k_before"):
        if key in event and not is_half_integer(event[key], minimum=0):
            return "invalid_event_phase_ratio"
    for key in ("instance", "from_instance", "to_instance"):
        if key in event and not is_integer(event[key], minimum=0):
            return "invalid_instance_number"
    for key in ("splat", "code"):
        if key in event and not is_integer(event[key]):
            return "invalid_splat_code"
    for key in ("direction", "direction_y", "direction_z", "direction_before", "direction_after"):
        if key in event and event[key] not in (-1, 1):
            return "invalid_direction_sign"
    return None


def log_event_error(event: dict[str, Any]) -> str | None:
    """Require the native log/declared-row fields in addition to the event shape."""
    error = event_error(event)
    if not error and not LOG_REQUIRED_FIELDS[event["kind"]] <= event.keys():
        return "incomplete_log_event"
    return error


def parse_events(text: str) -> list[dict[str, Any]]:
    """Read only explicitly emitted MR events from a SIMION log."""
    return parse_event_lines(StringIO(text))


def parse_event_lines(lines: Iterable[str]) -> list[dict[str, Any]]:
    """Legacy stdout adapter; each input line is consumed once."""
    events: list[dict[str, Any]] = []
    for line_number, line in enumerate(lines, 1):
        match = EVENT.match(line.strip())
        if not match:
            continue
        event: dict[str, Any] = {"kind": match.group("kind")}
        for token in match.group("fields").split():
            field = FIELD.fullmatch(token)
            if field is None or field.group("key") in event:
                raise ValueError(f"malformed or duplicate event field at line {line_number}")
            value = field.group("value")
            try:
                event[field.group("key")] = float(value)
            except ValueError:
                event[field.group("key")] = value
        error = log_event_error(event)
        if error:
            raise ValueError(f"{error} at line {line_number}")
        events.append(event)
    return events
