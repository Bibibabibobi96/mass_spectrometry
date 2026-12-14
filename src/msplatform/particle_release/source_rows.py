"""Admit an original birth cohort and project parsed phase-space rows."""
from __future__ import annotations

import math
import re

from msplatform.contracts.clock import seconds_to_microseconds
from msplatform.contracts.particle_source_provenance import (
    _canonical_execution_ids, execution_particle_ids, _validate_clock_records,
)
from msplatform.contracts.particle_physics import kinetic_energy_ev
from msplatform.contracts.rigid_transform import PhaseSpaceState, RigidTransform

GLOBAL_COLUMNS = [
    "particle_id",
    "instrument_time_us",
    "mass_amu",
    "charge_state",
    "position_x_mm",
    "position_y_mm",
    "position_z_mm",
    "velocity_x_m_s",
    "velocity_y_m_s",
    "velocity_z_m_s",
    "kinetic_energy_eV",
]


def project_source_states(states, *, mother, clock, state_kind, clock_records, consumed_plane_events=()):
    """Project original births and return provenance bound to actual clock files."""
    if clock_records is None:
        raise ValueError("canonical source requires both original clock records")
    return _project_source_states(states, mother=mother, clock=clock, state_kind=state_kind,
        clock_records=clock_records, consumed_plane_events=consumed_plane_events)


def _project_source_states(states, *, mother, clock, state_kind, clock_records, consumed_plane_events=()):
    """Project existing CSV1 states, full mother and explicit clock into SIMION rows.

    Only the entire original cohort at its actual original birth times is
    projected. Historical plane/snapshot provenance remains read-only in
    execution_particle_ids; it cannot prepare a new native flight here.
    Native TOB remains0; its per-row origin is the original birth time.
    Statistical weights remain metadata and never become SIMION charge factors.
    The outer owner validates producer completion and actual referenced files.
    """
    from copy import deepcopy
    from msplatform.contracts.particle_mother import ParticleMother, validate_mother
    from msplatform.contracts.clock import ClockIdentity
    from msplatform.contracts.particle_state import validate_component_particle_state_rows
    if not isinstance(mother, ParticleMother) or not isinstance(clock, ClockIdentity):
        raise ValueError("SIMION source requires canonical mother and clock objects")
    if state_kind != "source_birth":
        raise ValueError("native source projection requires original source_birth states")
    validate_mother(mother)
    if clock_records is not None:
        _validate_clock_records(clock_records, clock.authority_sha256)
    canonical = validate_component_particle_state_rows(states).rows if states else []
    ids = [row["particle_id"] for row in canonical]
    if not mother.records or not set(ids) <= set(mother.records):
        raise ValueError("source states escape the complete original mother")
    if ids != list(mother.records):
        raise ValueError("birth source must contain the full original mother in declared order")
    if len({row["frame_id"] for row in canonical}) > 1:
        raise ValueError("one SIMION source requires one explicit spatial frame")
    for row in canonical:
        original = mother.records[row["particle_id"]]
        if row["clock_epoch_id"] != clock.clock_epoch_id:
            raise ValueError("canonical source row clock differs from authority")
        for field in ("parent_particle_id", "generation", "species_id", "mass_amu", "charge_state", "particle_weight",
                      "lineage_birth_time_us", "particle_birth_time_us"):
            if row[field] != original[field]:
                raise ValueError("source changes original mother lineage, species, weight or birth")
        if row["instrument_time_us"] != original["particle_birth_time_us"] or row["particle_age_us"] != 0:
            raise ValueError("birth source is not at each original birth with age0")
    rows = []
    for row in canonical:
        item = {"particle_id": str(row["particle_id"]), "instrument_time_us": format(row["instrument_time_us"], ".17g"),
                "mass_amu": format(row["mass_amu"], ".17g"), "charge_state": str(row["charge_state"])}
        for axis in "xyz":
            item["position_" + axis + "_mm"] = format(row["position_" + axis + "_mm"], ".17g")
            item["velocity_" + axis + "_m_s"] = format(row["velocity_" + axis + "_m_s"], ".17g")
        item["kinetic_energy_eV"] = format(row["kinetic_energy_eV"], ".17g")
        rows.append({key: item[key] for key in GLOBAL_COLUMNS})
    consumed = validate_consumed_plane_events(consumed_plane_events, state_kind=state_kind, source_rows=rows)
    cohort = dict(state_kind=state_kind, consumed_plane_events=consumed, particle_count=len(rows), execution_particle_ids=ids,
        mother_particle_ids=list(mother.records), mother_records=[{**deepcopy(record), "particle_id": pid} for pid, record in mother.records.items()],
        mother_fates=deepcopy(list(mother.fates)), clock_epoch_id=clock.clock_epoch_id,
        clock_authority_sha256=clock.authority_sha256)
    if clock_records is None:
        _canonical_execution_ids(cohort, clock=clock)
        return rows, cohort  # Private scientific facts, not execution provenance.
    provenance = dict(schema_version=2, role="single_reflection_canonical_source_provenance", **cohort,
        clock_records=deepcopy(clock_records),
        target_frame_id=canonical[0]["frame_id"] if canonical else None,
        state_time_semantics="original_birth_instrument_time")
    execution_particle_ids(provenance, len(rows))
    return rows, provenance


def validate_consumed_plane_events(events, *, state_kind, source_rows):
    """Bind explicit already-consumed event identities to exact restart rows.

    This validates provenance and source equality, never estimates plane
    membership, shifts position/time or selects a later successful trajectory.
    """
    from copy import deepcopy
    if not isinstance(events, (list, tuple)):
        raise ValueError("consumed plane events must be an explicit sequence")
    if state_kind != "plane_crossing":
        if events:
            raise ValueError("birth/snapshot sources cannot consume a plane event")
        return []
    if len(events) != len(source_rows):
        raise ValueError("plane source requires one consumed event per state")
    keys = {"particle_id", "observation_id", "direction", "occurrence", "instrument_time_us", "position_mm"}
    for event, row in zip(events, source_rows, strict=True):
        if (not isinstance(event, dict) or set(event) != keys
                or type(event["particle_id"]) is not int or event["particle_id"] != int(row["particle_id"])
                or not isinstance(event["observation_id"], str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.:-]*", event["observation_id"])
                or event["direction"] not in {"outward", "inward"}
                or type(event["occurrence"]) is not int or event["occurrence"] < 1
                or type(event["instrument_time_us"]) not in (int, float)
                or not math.isfinite(event["instrument_time_us"])
                or event["instrument_time_us"] != float(row["instrument_time_us"])
                or not isinstance(event["position_mm"], list) or len(event["position_mm"]) != 3
                or any(type(value) not in (int, float) or not math.isfinite(value) for value in event["position_mm"])
                or event["position_mm"] != [float(row["position_"+a+"_mm"]) for a in "xyz"]):
            raise ValueError("consumed event identity/start time/position differs from actual source")
    return deepcopy(list(events))


def transform_source_rows(
    source_rows: list[dict[str, str]],
    transform: RigidTransform,
) -> list[dict[str, str]]:
    """Map parsed source rows once, retaining IDs, species and birth times.

    Positions use Rr+t in mm, velocities use Rv in m/s, and seconds become us.
    Invalid frames, non-finite states or duplicate IDs raise ValueError.
    This pure function performs no I/O, propagation, selection or ION encoding.
    """
    if not source_rows:
        raise ValueError("mother sample is empty")
    global_rows: list[dict[str, str]] = []
    actual_ids = [int(row["particle_id"]) for row in source_rows]
    if any(particle_id < 1 for particle_id in actual_ids) or len(set(actual_ids)) != len(actual_ids):
        raise ValueError("mother-sample particle IDs must be positive and unique")
    for row in source_rows:
        particle_id = int(row["particle_id"])
        state = transform.transform_state(PhaseSpaceState(
            transform.from_frame_id,
            tuple(float(row[f"{axis}_mm"]) for axis in "xyz"),
            tuple(float(row[f"v{axis}_m_s"]) for axis in "xyz"),
            seconds_to_microseconds(float(row["birth_time_s"])),
        ))
        x, y, z = state.position_mm
        vx, vy, vz = state.velocity_m_s
        mass = float(row["mass_amu"])
        charge = int(row["charge_state"])
        time_us = state.instrument_time_us
        energy = kinetic_energy_ev(mass, vx, vy, vz)
        global_rows.append(
            {
                "particle_id": str(particle_id),
                "instrument_time_us": format(time_us, ".17g"),
                "mass_amu": format(mass, ".17g"),
                "charge_state": str(charge),
                "position_x_mm": format(x, ".17g"),
                "position_y_mm": format(y, ".17g"),
                "position_z_mm": format(z, ".17g"),
                "velocity_x_m_s": format(vx, ".17g"),
                "velocity_y_m_s": format(vy, ".17g"),
                "velocity_z_m_s": format(vz, ".17g"),
                "kinetic_energy_eV": format(energy, ".17g"),
            }
        )
    return global_rows
