"""Versioned canonical source provenance and declared native numeric-ID contract.

Both issued legacy branches remain read-only. The SIMION numeric source protocol
uses exact binary64 IDs; this bound does not redefine generic canonical int64 IDs.
"""
from __future__ import annotations
import re

from msplatform.contracts.clock import ClockIdentity, require_same_clock

MAX_EXACT_NATIVE_PARTICLE_ID = 2**53 - 1

def execution_particle_ids(provenance: dict, legacy_count: int) -> list[int]:
    """Read the declared execution IDs; only named legacy provenance uses 1..N.

    Modern provenance must carry the complete original mother and selected IDs.
    This function never reconstructs the mother from the execution survivors.
    """
    if type(provenance.get("schema_version")) is not int:
        raise ValueError("source provenance version must be an integer")
    if provenance.get("schema_version") == 2:
        if provenance.get("role") != "single_reflection_canonical_source_provenance":
            raise ValueError("unknown canonical source provenance role")
        return _canonical_execution_ids(provenance)
    if provenance.get("schema_version") != 1 or provenance.get("role") != "single_reflection_source_provenance":
        raise ValueError("unsupported source provenance version/role")
    if provenance.get("source_kind") == "recorded_pre_pulse_state":
        ids = provenance.get("continued_particle_ids")
        if not isinstance(ids, list):
            raise ValueError("legacy continuation requires explicit retained IDs")
        return ids
    if provenance.get("source_kind") not in {"recorded_birth", "release_spec"}:
        raise ValueError("unknown legacy source kind")
    return list(range(1, legacy_count + 1))

def _canonical_execution_ids(provenance, *, clock=None):
    ids = provenance.get("execution_particle_ids")
    mother = provenance.get("mother_particle_ids")
    records = provenance.get("mother_records")
    fates = provenance.get("mother_fates")
    for group in (ids, mother):
        if not isinstance(group, list) or any(type(pid) is not int or pid <= 0 for pid in group) or len(set(group)) != len(group):
            raise ValueError("canonical source IDs must be explicit positive unique lists")
    if (not mother or not set(ids) <= set(mother) or not isinstance(records, list)
            or [row["particle_id"] for row in records] != mother
            or not isinstance(fates, list) or {row["particle_id"] for row in fates} != set(mother)
            or len(fates) != len(mother)):
        raise ValueError("canonical source requires complete original mother records and fates")
    if len(ids) != provenance.get("particle_count"):
        raise ValueError("canonical source declared execution count differs")
    if provenance.get("state_kind") not in {"source_birth", "plane_crossing", "time_snapshot"}:
        raise ValueError("unsupported canonical source state kind")
    if clock is None:
        _validate_clock_records(provenance.get("clock_records"), provenance.get("clock_authority_sha256", ""))
    else:
        require_same_clock(clock, ClockIdentity(provenance["clock_epoch_id"], provenance["clock_authority_sha256"]))
    events = provenance.get("consumed_plane_events")
    if not isinstance(events, list) or (provenance["state_kind"] != "plane_crossing" and events):
        raise ValueError("canonical source consumed-event declaration differs")
    if provenance["state_kind"] == "plane_crossing" and [row["particle_id"] for row in events] != ids:
        raise ValueError("plane source must bind one consumed event per actual state")
    validate_native_particle_ids(ids)
    return list(ids)


def _validate_clock_records(clock_records, authority_sha256):
    if not isinstance(authority_sha256, str) or not re.fullmatch(r"[a-fA-F0-9]{64}", authority_sha256):
        raise ValueError("canonical source authority SHA-256 is missing")
    if not isinstance(clock_records, dict) or set(clock_records) != {"clock_authority", "instrument_epoch"}:
        raise ValueError("canonical source requires both original clock records")
    for record in clock_records.values():
        if (not isinstance(record, dict) or record.get("exists") is not True or not isinstance(record.get("path"), str)
                or not record["path"] or type(record.get("bytes")) is not int or record["bytes"] <= 0
                or not isinstance(record.get("sha256"), str) or not re.fullmatch(r"[a-fA-F0-9]{64}", record["sha256"])):
            raise ValueError("canonical source clock record lacks its frozen identity")
    if clock_records["instrument_epoch"]["sha256"].upper() != authority_sha256.upper():
        raise ValueError("canonical source instrument epoch differs from handoff authority")

def validate_native_particle_ids(ids):
    """Reject unsupported IDs before Lua binary64 transport, never round them.

    Canonical contracts may represent larger Python integers; this backend's
    numeric native row-map ABI currently supports only exact integers below2^53.
    """
    if (any(type(pid) is not int or not 0 < pid <= MAX_EXACT_NATIVE_PARTICLE_ID for pid in ids)
            or len(set(ids)) != len(ids)):
        raise ValueError("SIMION numeric particle-ID ABI requires unique integers in1..2^53-1")
    return list(ids)
