"""Full original-mother identity and read-only observed-state selection.

This module does not publish or prepare cross-component particle restarts.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
import math
from typing import Any, Mapping, Sequence

from msplatform.contracts.clock import ClockIdentity
from msplatform.contracts.particle_state import validate_component_particle_state_rows

@dataclass(frozen=True)
class HandoffMother:
    """Full original metadata and opaque fate records, independent of survivors.

    Records are keyed by particle ID and retain species_id, mass_amu,
    charge_state, particle_weight and particle_birth_time_us. Extra original
    source metadata is retained. Fate categories, including unknown, are never
    interpreted or inferred by this boundary.
    """

    records: Mapping[int, Mapping[str, Any]]
    fates: Sequence[Mapping[str, Any]]


def select_state_rows(rows: Sequence[Mapping[str, Any]], *, particle_ids: Sequence[int],
                      mother_particle_ids: Sequence[int]) -> list[dict[str, Any]]:
    """Select already-observed rows by explicit IDs/order, without future-outcome filtering.

    This helper validates identity. Observation readers verify event occurrence,
    native completion and their recorded columns before selecting rows.
    """
    selected, mother = tuple(particle_ids), tuple(mother_particle_ids)
    for ids in (selected, mother):
        if any(type(pid) is not int or pid <= 0 for pid in ids) or len(set(ids)) != len(ids):
            raise ValueError("handoff particle IDs must be positive and unique")
    if not mother or not set(selected) <= set(mother):
        raise ValueError("handoff selection is outside the original mother cohort")
    by_id = {}
    for row in rows:
        pid = row["particle_id"]
        if type(pid) is not int or pid <= 0:
            raise ValueError("handoff state particle ID is invalid")
        if pid not in selected:
            continue
        if pid in by_id:
            raise ValueError("handoff repeats a selected particle state")
        by_id[pid] = row
    if set(by_id) != set(selected):
        raise ValueError("handoff lacks a selected particle state")
    return [copy.deepcopy(dict(by_id[pid])) for pid in selected]


def _validate_mother(mother: HandoffMother) -> None:
    if not mother.records:
        raise ValueError("handoff requires the full original mother cohort")
    for pid, record in mother.records.items():
        if type(pid) is not int or pid <= 0:
            raise ValueError("mother particle ID must be positive")
        for field in ("mass_amu", "particle_weight", "particle_birth_time_us"):
            value = record[field]
            if type(value) not in (float, int) or not math.isfinite(value):
                raise ValueError("mother metadata must be finite")
        if record["mass_amu"] <= 0 or record["particle_weight"] <= 0:
            raise ValueError("mother mass and statistical weight must be positive")
        if type(record["charge_state"]) is not int or record["charge_state"] == 0:
            raise ValueError("mother charge state must be a nonzero integer")
        if not isinstance(record["species_id"], str) or not record["species_id"].strip():
            raise ValueError("mother species identity is missing")
    fate_ids = [row["particle_id"] for row in mother.fates]
    if (any(type(pid) is not int for pid in fate_ids) or len(set(fate_ids)) != len(fate_ids)
            or set(fate_ids) != set(mother.records)):
        raise ValueError("mother fate records must cover the full original cohort once")

def _mother_records(records):
    """Decode only canonical JSON decimal keys; never generate replacement IDs."""
    result = {}
    for key, row in records.items():
        if isinstance(key, str) and key.isascii() and key.isdecimal() and str(int(key)) == key:
            key = int(key)
        if type(key) is not int or key <= 0 or key in result or row['particle_id'] != key:
            raise ValueError('source mother has an invalid or duplicate canonical ID')
        result[key] = copy.deepcopy(row)
    return result


def validate_birth_source(packet: Mapping) -> tuple[list, HandoffMother, ClockIdentity]:
    """Validate the complete canonical birth cohort independently of geometry."""
    if isinstance(packet, Mapping) and packet.get('role') == 'canonical_recorded_birth_realization':
        from msplatform.particle_release.authoring import load_recorded_release
        source = packet['recorded_source']
        rebuilt = load_recorded_release(source['record'], clock=ClockIdentity(**packet['clock']),
            frame_id=source['frame_id'], source_component_id=source['source_component_id'],
            species_id=source['species_id'], species_kind=source['species_kind'], relative_weights=source['relative_weights'],
            instrument_origin_us=source['instrument_origin_us'], expected_particle_ids=source['expected_particle_ids'])
        if (set(packet) != set(rebuilt) or packet['schema_version'] != rebuilt['schema_version']
                or packet['state_kind'] != rebuilt['state_kind'] or packet['rows'] != rebuilt['rows']
                or packet['clock'] != rebuilt['clock'] or packet['recorded_source'] != rebuilt['recorded_source']
                or set(packet['mother']) != {'records', 'fates'}
                or _mother_records(packet['mother']['records']) != _mother_records(rebuilt['mother']['records'])
                or packet['mother']['fates'] != rebuilt['mother']['fates']):
            raise ValueError('recorded birth realization differs from its bound source and interpretation')
        count = len(source['expected_particle_ids'])
    else:
        count = None
    if (not isinstance(packet, Mapping) or type(packet.get('schema_version')) is not int
            or packet['schema_version'] != 1 or packet.get('role') not in {'canonical_release_realization', 'canonical_recorded_birth_realization'}
            or packet.get('state_kind') != 'source_birth'):
        raise ValueError('tracing birth source requires the actual canonical release realization')
    rows = validate_component_particle_state_rows(packet['rows']).rows
    records = _mother_records(packet['mother']['records'])
    ids = [row['particle_id'] for row in rows]
    if set(ids) != set(records) or len(rows) != (count if count is not None else packet['realization']['spec']['particle_count']):
        raise ValueError('birth source must contain the complete actually released mother')
    mother = HandoffMother({pid:records[pid] for pid in ids}, copy.deepcopy(packet['mother']['fates']))
    return rows, mother, ClockIdentity(**packet['clock'])
