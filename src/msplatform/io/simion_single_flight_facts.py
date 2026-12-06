"""Lossless typed scientific rows of the single-flight (non-RF) stdout collector."""
from __future__ import annotations

import math
from collections.abc import Mapping
from pathlib import Path

import pyarrow as pa

from msplatform.io.manifest_records import file_record
from msplatform.io.scientific_parquet import iter_rows, publish_rows


FORMAT = "simion_single_flight_facts_parquet_v1"
ROLE = "single_flight_facts"
ROLES = ("canonical_events", "native_terminals", "native_shared_states", "native_pulse_states")
_POS = ("x_mm", "y_mm", "z_mm")
_VEL = ("vx_mm_per_us", "vy_mm_per_us", "vz_mm_per_us")
_STATE = ("instrument_time_us", *_POS, *_VEL)
_BRACKET = ("step_start_instrument_time_us", "step_end_instrument_time_us", "step_start_x_mm", "step_end_x_mm")
_COMMON = ("particle_id", *_STATE)
_ENERGY = "kinetic_energy_eV"
_ELAPSED = "pulse_effective_elapsed_us"
_EVENT_EXTRAS = ("event", _ENERGY, "pulse_eligibility", _ELAPSED, "survival_status")
_FIELDS = dict(zip(ROLES, (
    (*_COMMON, *_EVENT_EXTRAS), (*_COMMON, "instance", "raw_line_number"),
    (*_COMMON, "event", "instance", "raw_line_number", "candidate_time_us", _ENERGY),
    (*_COMMON, "event"),
), strict=True))
_INT = ("particle_id", "instance", "raw_line_number")
_TEXT = ("role", "event", "pulse_eligibility", "survival_status")
_NUM = (*_STATE, _ENERGY, _ELAPSED, "candidate_time_us", *_BRACKET)
_SCHEMA = pa.schema([
    pa.field(key, kind, nullable=(key not in {"role", "particle_id", "instrument_time_us", *_POS}))
    for fields, kind in ((_TEXT, pa.string()), (_INT, pa.int64()), (_NUM, pa.float64()))
    for key in fields
], metadata={b"msplatform.table": FORMAT.encode("ascii")})


def _blanks(role: str, row: Mapping) -> frozenset[str]:
    if role != "canonical_events":
        return frozenset()
    return frozenset((_ELAPSED, *_VEL, _ENERGY) if row["event"] == "detector_crossing" else (_ELAPSED,))


def _validate(role: str, row: Mapping) -> None:
    fields = set(_FIELDS[role])
    if role == "canonical_events" and any(key in row for key in _BRACKET):
        fields.update(_BRACKET)
    if set(row) != fields:
        raise ValueError(f"{role} fields differ from the committed single-flight row")
    if (role == "canonical_events" and ((not isinstance(row["event"], str) or not row["event"])
                                       or not isinstance(row["pulse_eligibility"], str)
                                       or not isinstance(row["survival_status"], str)
                                       or not row["survival_status"])
            or role == "native_shared_states" and row["event"] != "native_shared_time"
            or role == "native_pulse_states" and row["event"] != "handoff_pulse_on"):
        raise ValueError(f"{role} has a different native event")
    blanks = _blanks(role, row)
    detector = role == "canonical_events" and row["event"] == "detector_crossing"
    for key, value in row.items():
        if key in _INT:
            if key == "instance" and role == "native_terminals":
                if (type(value) is not float or not value.is_integer()
                        or value == 0. and math.copysign(1., value) < 0.):
                    raise ValueError(f"{role} instance is not the native integral float")
                value = int(value)
            if type(value) is not int or not (0 if key == "instance" else 1) <= value < 2**63:
                raise ValueError(f"{role} invalid integer {key}")
        elif key in _NUM:
            must_be_blank = detector and key in {*_VEL, _ENERGY}
            if must_be_blank or value == "":
                if value != "" or key not in blanks:
                    raise ValueError(f"{role} invalid explicit blank {key}")
                continue
            if type(value) not in (int, float) or not math.isfinite(value) or float(value) != value:
                raise ValueError(f"{role} invalid binary64 {key}")
    if detector and any(key in row for key in _BRACKET):
        raise ValueError("unbracketed detector callback cannot contain a checkpoint bracket")


def _encode(role: str, row: Mapping) -> dict:
    _validate(role, row)
    return dict(role=role, **{key: (int(value) if key == "instance" else
                                   None if key in _NUM and value == "" else value)
                             for key, value in row.items()})


def _decode(row: dict) -> tuple[str, dict]:
    role = row["role"]
    if role not in _FIELDS:
        raise ValueError("unknown single-flight scientific row role")
    blanks = _blanks(role, row)
    ordered = {}
    for key, value in row.items():
        if key == "role":
            continue
        if value is not None:
            ordered[key] = float(value) if role == "native_terminals" and key == "instance" else value
        elif key in blanks:
            ordered[key] = ""
    _validate(role, ordered)
    return role, ordered


def _require_cohort(sections: Mapping, execution_ids) -> None:
    ids = list(execution_ids)
    if not ids or any(type(pid) is not int or not 1 <= pid < 2**63 for pid in ids) or len(set(ids)) != len(ids):
        raise ValueError("single-flight facts require unique ordered execution IDs")
    if [row["particle_id"] for row in sections["native_terminals"]] != ids:
        raise ValueError("single-flight terminal order differs from exact execution IDs")
    expected = set(ids)
    for role, subkey in (("canonical_events", "event"), ("native_shared_states", "candidate_time_us"),
                         ("native_pulse_states", None)):
        keys = [(row["particle_id"], row[subkey] if subkey is not None else None) for row in sections[role]]
        if any(pid not in expected for pid, _ in keys) or len(set(keys)) != len(keys):
            raise ValueError(f"{role} has duplicate or foreign single-flight identities")


def write_single_flight_facts(path: Path, collection: Mapping, execution_ids, *,
                              recorded_path: Path | None = None) -> tuple[dict, dict]:
    """Store the four explicit committed role lists and return compact metadata and its exact FileRecord."""
    if ROLE in collection or any(type(collection.get(role)) is not list for role in ROLES):
        raise ValueError("all four explicit committed single-flight lists are required")
    encoded = (_encode(role, row) for role in ROLES for row in collection[role])
    _require_cohort(collection, execution_ids)
    publish_rows(path, _SCHEMA, encoded)
    member = file_record(path, "required_evidence", recorded_path=recorded_path)
    compact = {key: value for key, value in collection.items() if key not in ROLES}
    compact[ROLE] = dict(format=FORMAT, bytes=member["bytes"], sha256=member["sha256"])
    return compact, member


def read_single_flight_facts(path: Path, execution_ids) -> dict:
    """Restore the decoded shape from an already authenticated member path."""
    sections = {role: [] for role in ROLES}
    previous = 0
    for encoded in iter_rows(path, _SCHEMA):
        role, row = _decode(encoded)
        index = ROLES.index(role)
        if index < previous:
            raise ValueError("single-flight table scientific roles differ from canonical order")
        sections[role].append(row)
        previous = index
    _require_cohort(sections, execution_ids)
    return sections
