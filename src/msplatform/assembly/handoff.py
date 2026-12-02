"""Full original-mother identity and read-only observed-state selection.

This module does not publish or prepare cross-component particle restarts.
"""
from __future__ import annotations

import copy
from dataclasses import dataclass
import math
from typing import Any, Mapping, Sequence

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
