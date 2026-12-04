"""Evaluate controlled real-field paired central differences.

This scientific kernel reduces supplied paired observations without launching a
solver or granting research authorization. It accepts only explicitly declared
``+/-`` arrival-time observations for each canonical source-state coordinate;
it neither fits a source model nor reads FWHM, transmission, tails, modes, or
locked outcomes.
"""

from __future__ import annotations

from hashlib import sha256
import json
import math
from typing import Any, Mapping

from msplatform.contracts.particle_events import POSITION_MM_VELOCITY_M_PER_S_FIELDS as STATE_NAMES
from msplatform.io.manifest_records import validate_file_record

STATE_UNITS = ("mm", "mm", "mm", "m/s", "m/s", "m/s")


def _canonical_sha256(value: object) -> str:
    return sha256(json.dumps(value, sort_keys=True, separators=(",", ":")).encode()).hexdigest().upper()


def _finite_vector(value: object, *, label: str, positive: bool = False) -> list[float]:
    if not isinstance(value, list) or len(value) != len(STATE_NAMES):
        raise ValueError(f"{label} must contain six values in canonical state order")
    result: list[float] = []
    for index, item in enumerate(value):
        if isinstance(item, bool):
            raise ValueError(f"{label}[{index}] must be finite")
        number = float(item)
        if not math.isfinite(number) or (positive and number <= 0.0):
            raise ValueError(f"{label}[{index}] must be {'positive and ' if positive else ''}finite")
        result.append(number)
    return result


def evaluate_paired_field_sensitivity(observations: Mapping[str, Any]) -> dict[str, Any]:
    """Return six-state gradients and observation identities, without an evidence role."""

    required = {
        "schema_version", "role", "source_id", "source_state", "cohort_salt",
        "reference_particle_id", "recorded_instrument_time_us", "pool_sha256",
        "state_names", "state_units", "state_steps", "numerics", "alternatives",
    }
    if (set(observations) != required or type(observations.get("schema_version")) is not int
            or observations["schema_version"] != 1 or observations.get("role") != "oa_paired_field_observations"):
        raise ValueError("paired field observation fields or current version differ")
    source_id, pool_sha = observations.get("source_id"), observations.get("pool_sha256")
    if (not isinstance(source_id, str) or not source_id.strip() or not isinstance(pool_sha, str)
            or len(pool_sha) != 64 or any(c not in "0123456789abcdefABCDEF" for c in pool_sha)
            or not isinstance(observations.get("cohort_salt"), str) or not observations["cohort_salt"].strip()):
        raise ValueError("paired field source, cohort or pool identities are invalid")
    if (type(observations.get("reference_particle_id")) is not int or observations["reference_particle_id"] < 1
            or type(observations.get("recorded_instrument_time_us")) not in (int, float)
            or not math.isfinite(observations["recorded_instrument_time_us"])):
        raise ValueError("paired field reference particle or clock is invalid")
    for field in ("source_state", "numerics"):
        record = validate_file_record(observations[field], "paired " + field)
        if record["bytes"] < 1:
            raise ValueError("paired evidence must be nonempty")
    if tuple(observations.get("state_names", ())) != STATE_NAMES:
        raise ValueError("paired field state order differs from the canonical order")
    if tuple(observations.get("state_units", ())) != STATE_UNITS:
        raise ValueError("paired field state units differ")
    steps = _finite_vector(observations.get("state_steps"), label="state_steps", positive=True)
    alternatives = observations.get("alternatives")
    if not isinstance(alternatives, list) or len(alternatives) < 2:
        raise ValueError("Paired field finite-difference observations require at least two alternatives")
    reduced: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in alternatives:
        if not isinstance(item, Mapping) or set(item) != {"alternative_id", "field_evidence", "plus_arrival_time_us", "minus_arrival_time_us"}:
            raise ValueError("Paired field finite-difference alternative fields differ from the contract")
        alternative_id = item.get("alternative_id")
        if validate_file_record(item["field_evidence"], "paired field evidence")["bytes"] < 1:
            raise ValueError("paired field evidence must be nonempty")
        if not isinstance(alternative_id, str) or not alternative_id or alternative_id in seen:
            raise ValueError("Paired field finite-difference alternative IDs must be unique")
        seen.add(alternative_id)
        plus = _finite_vector(item.get("plus_arrival_time_us"), label=f"{alternative_id}.plus_arrival_time_us")
        minus = _finite_vector(item.get("minus_arrival_time_us"), label=f"{alternative_id}.minus_arrival_time_us")
        reduced.append({"alternative_id": alternative_id, "time_gradient_us_per_state": [(plus[index] - minus[index]) / (2.0 * steps[index]) for index in range(len(STATE_NAMES))]})
    observation_identity = _canonical_sha256(observations)
    return {
        "source_id": source_id,
        "pool_sha256": pool_sha,
        "state_names": list(STATE_NAMES),
        "alternatives": reduced,
        "method": "paired_central_difference_real_field_v2",
        "state_steps": steps,
        "numerics": dict(observations["numerics"]),
        "finite_difference_observations_sha256": observation_identity,
        "claim_limit": "Local real-field derivative receipt only; no source fit, control ranking, FWHM, transmission, or locked-test conclusion.",
    }
