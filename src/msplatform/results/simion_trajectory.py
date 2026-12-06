"""Admit published SIMION collection data without resolving a native backend.

This adapter verifies the canonical collection and its single source provenance;
missing observations/classifications remain unavailable. It never opens PA data,
starts a solver, changes producer state or reconstructs a mother from survivors.
"""
from __future__ import annotations

import copy
import json
import math
from collections.abc import Mapping
from msplatform.contracts.particle_mother import ParticleMother, validate_mother
from msplatform.contracts.clock import ClockIdentity, require_same_clock
from msplatform.contracts.particle_source_provenance import execution_particle_ids
from msplatform.results.artifacts import OpenedArtifact
from msplatform.io.clock_authority import validate_clock_authority
from msplatform.io.manifest_records import validate_file_record

COLLECTION_VERSION = 2
_MOTHER_KEYS = ("mother_particle_ids", "mother_records", "mother_fates", "clock_authority_sha256", "clock_records")


def canonical_simion_collection(collection, provenance):
    """Keep provenance authoritative; check raw native facts before dropping their duplicate."""
    if collection.get("original_mother") != {key: provenance[key] for key in _MOTHER_KEYS}:
        raise ValueError("collected mother/clock differs from resolved source provenance")
    payload = {key: value for key, value in collection.items() if key != "original_mother"}
    payload.update(schema_version=COLLECTION_VERSION, role="simion_tracing_collection")
    return payload


def require_current_simion_collection(collection):
    """Require the current single-authority format; never infer or repair v1."""
    if (not isinstance(collection, dict) or type(collection.get("schema_version")) is not int
            or collection["schema_version"] != COLLECTION_VERSION
            or collection.get("role") != "simion_tracing_collection" or "original_mother" in collection):
        raise ValueError("current published tracing collection required")


RF_NATIVE_FACTS_FORMAT = "simion_rf_native_facts_parquet_v1"
RF_NATIVE_FACTS_ROLE = "rf_native_facts"
_RF_ALIASES = ("canonical_events", "native_terminals", "native_shared_states", "native_pulse_states")
_RF_INTS = ("particle_id", "ion", "instance", "charge_state", "raw_line_number")
_RF_FLOATS = ("instrument_time_us", "x_mm", "y_mm", "z_mm", "vx_mm_per_us", "vy_mm_per_us",
              "vz_mm_per_us", "mass_amu")
_RF_TEXT = ("event", "reason", "log")
_RF_EVENTS = {"source_release", "shared", "terminal", "preaction_contact", "deadline_endpoint"}


def _rf_native_facts_schema():
    import pyarrow as pa
    return pa.schema([
        pa.field(key, kind, nullable=False)
        for names, kind in ((_RF_INTS, pa.int64()), (_RF_FLOATS, pa.float64()), (_RF_TEXT, pa.string()))
        for key in names
    ], metadata={b"msplatform.table": RF_NATIVE_FACTS_FORMAT.encode("ascii")})


def _rf_fact_key(row):
    """Match native fact aliases exactly, including signed float zero."""
    if not isinstance(row, Mapping) or set(row) != set((*_RF_INTS, *_RF_FLOATS, *_RF_TEXT)):
        raise ValueError("RF native fact fields differ")
    if any(type(row[key]) is not int or not -(2**63) <= row[key] < 2**63 for key in _RF_INTS):
        raise ValueError("RF native fact identity must use int64")
    if (min(row["particle_id"], row["ion"], row["raw_line_number"]) < 1
            or row["instance"] < 0 or row["charge_state"] == 0):
        raise ValueError("RF native fact identity has an invalid value")
    if any(type(row[key]) not in (int, float) or not math.isfinite(row[key])
           or float(row[key]) != row[key] for key in _RF_FLOATS):
        raise ValueError("RF native fact values must be finite lossless binary64")
    if (any(not isinstance(row[key], str) or not row[key] for key in _RF_TEXT)
            or row["event"] not in _RF_EVENTS or row["mass_amu"] <= 0):
        raise ValueError("RF native fact type or event differs")
    return (*[row[k] for k in _RF_INTS], *[float(row[k]).hex() for k in _RF_FLOATS], *[row[k] for k in _RF_TEXT])


def _rf_fact_views(rows, execution_ids):
    expected = list(execution_ids)
    if (not expected or any(type(pid) is not int or not 1 <= pid < 2**63 for pid in expected)
            or len(set(expected)) != len(expected)):
        raise ValueError("RF native facts require unique ordered execution IDs")
    ids = set(expected)
    terminals, births, shared, seen, callbacks = {}, {}, [], set(), set()
    for row in rows:
        _rf_fact_key(row)
        pid, kind = row["particle_id"], row["event"]
        origin = (row["log"], row["raw_line_number"])
        if pid not in ids or origin in seen:
            raise ValueError("RF native facts contain foreign IDs or duplicate original rows")
        seen.add(origin)
        if kind in {"source_release", "terminal"}:
            records = births if kind == "source_release" else terminals
            if pid in records:
                raise ValueError("RF native facts repeat a birth or terminal")
            records[pid] = row
        elif kind == "shared":
            key = (pid, row["instrument_time_us"])
            if key in callbacks:
                raise ValueError("RF native facts repeat a shared observation")
            callbacks.add(key)
            shared.append(row)
    if set(births) != ids or set(terminals) != ids:
        raise ValueError("RF native facts do not close the execution cohort")
    return dict(canonical_events=rows, native_terminals=[terminals[pid] for pid in expected],
                native_shared_states=shared, native_pulse_states=[])


def write_rf_collection_facts(path, collection, execution_ids, *, recorded_path=None):
    """Publish one RF native event table and its file record after alias parity."""
    from msplatform.io.manifest_records import file_record
    from msplatform.io.scientific_parquet import publish_rows

    if RF_NATIVE_FACTS_ROLE in collection or any(type(collection.get(key)) is not list for key in _RF_ALIASES):
        raise ValueError("explicit verified RF collection row family required")
    rows = collection["canonical_events"]
    views = _rf_fact_views(rows, execution_ids)
    if collection["native_pulse_states"] or any(
            [_rf_fact_key(row) for row in collection[role]] != [_rf_fact_key(row) for row in views[role]]
            for role in ("native_terminals", "native_shared_states")):
        raise ValueError("RF native fact aliases differ from the event authority")
    publish_rows(path, _rf_native_facts_schema(), rows)
    member = file_record(path, "required_evidence", recorded_path=recorded_path)
    compact = {key: value for key, value in collection.items() if key not in _RF_ALIASES}
    compact[RF_NATIVE_FACTS_ROLE] = dict(format=RF_NATIVE_FACTS_FORMAT, bytes=member["bytes"], sha256=member["sha256"])
    return compact, member


def read_rf_collection_facts(source: OpenedArtifact, compact, execution_ids):
    """Read only the explicit manifest-bound RF facts member; no path or version fallback."""
    from msplatform.io.scientific_parquet import iter_rows

    if not isinstance(source, OpenedArtifact) or source.kind != "trajectory_result":
        raise TypeError("opened trajectory result required for RF native facts")
    binding = compact.get(RF_NATIVE_FACTS_ROLE)
    if (not isinstance(binding, dict) or set(binding) != {"format", "bytes", "sha256"}
            or binding["format"] != RF_NATIVE_FACTS_FORMAT
            or any(key in compact for key in _RF_ALIASES)):
        raise ValueError("explicit compact RF native facts binding required")
    path = source.data_path(RF_NATIVE_FACTS_ROLE)
    record = source.data_record(RF_NATIVE_FACTS_ROLE)
    if binding["bytes"] != record["bytes"] or binding["sha256"] != record["sha256"]:
        raise ValueError("compact RF native facts identity differs from product member")
    rows = list(iter_rows(path, _rf_native_facts_schema()))
    return dict(compact, **_rf_fact_views(rows, execution_ids))


def read_single_flight_collection_facts(compact, execution_ids, record):
    """Hydrate a compact single flight from its exact held, recorded member."""
    from pathlib import Path
    from msplatform.io.manifest_records import verify_record
    from msplatform.io.simion_single_flight_facts import FORMAT, ROLE, ROLES, read_single_flight_facts

    binding = compact.get(ROLE)
    if (not isinstance(binding, dict) or set(binding) != {"format", "bytes", "sha256"}
            or binding["format"] != FORMAT or any(key in compact for key in ROLES)):
        raise ValueError("explicit compact single-flight facts binding required")
    if (binding["bytes"] != record["bytes"] or binding["sha256"] != record["sha256"]
            or record.get("exists") is not True):
        raise ValueError("compact single-flight facts identity differs from product member")
    verify_record(ROLE, record)
    return dict(compact, **read_single_flight_facts(Path(record["path"]), execution_ids))


def _read(source, key):
    return json.loads(source.data_path(key).read_text(encoding="utf-8-sig"))

def _clock(source, provenance, collection):
    contract_path = source.data_path("clock_authority")
    epoch_path = source.data_path("instrument_epoch")
    receipt = validate_clock_authority(contract_path, contract_path.parent)
    contract = json.loads(contract_path.read_text(encoding="utf-8-sig"))
    if (contract_path.parent / contract["authority"]["path"]).resolve() != epoch_path.resolve():
        raise ValueError("published clock contract does not name the verified epoch member")
    for name in ("clock_authority", "instrument_epoch"):
        recorded, actual = provenance["clock_records"][name], source.data_records[name]
        if recorded["bytes"] != actual["bytes"] or recorded["sha256"].upper() != actual["sha256"].upper():
            raise ValueError("source original clock record differs from published data")
    identity = ClockIdentity(receipt["clock_epoch_id"], receipt["authority_sha256"])
    require_same_clock(identity, ClockIdentity(provenance["clock_epoch_id"], provenance["clock_authority_sha256"]))
    metadata = source.metadata["clock"]
    require_same_clock(identity, ClockIdentity(metadata["clock_epoch_id"], metadata["authority_sha256"]))
    if collection["clock_epoch_id"] != identity.clock_epoch_id:
        raise ValueError("collection clock epoch differs")
    return identity

def classify_trajectory_cohort(mother, fates, executed, collection, field):
    if executed:
        if collection.get("native_complete") is not True:
            raise ValueError("nonempty trajectory lacks completed native collection")
        taxonomy = collection["census"]["terminal_taxonomy"]
        if taxonomy.get("classification_is_mutually_exclusive_and_exhaustive") is not True:
            raise ValueError("trajectory terminal taxonomy is not complete")
        terminals = taxonomy["particle_outcomes"]
        ids = [row["particle_id"] for row in terminals]
        if any(type(pid) is not int for pid in ids) or len(ids) != len(set(ids)) or set(ids) != set(executed):
            raise ValueError("terminal taxonomy differs from actual execution cohort")
        labels = {row["particle_id"]: row["category"] for row in terminals}
    else:
        if (collection.get("native_complete") is not None or collection.get("native_calls") != 0
                or collection.get("execution_status") != "not_requested_zero_handoff"):
            raise ValueError("zero handoff must retain its no-native status")
        labels = {}
    if any(not isinstance(label, str) or not label for label in labels.values()):
        raise ValueError("actual terminal category must be an explicit string")
    origins = {pid: "collection.census.terminal_taxonomy.particle_outcomes.category" for pid in labels}
    unresolved = []
    by_id = {row["particle_id"]: row for row in fates}
    for pid in mother:
        if pid in labels:
            continue
        label = by_id[pid].get(field) if field is not None else None
        if not isinstance(label, str) or not label:
            unresolved.append(pid)
            continue
        labels[pid] = label
        origins[pid] = "original_mother.mother_fates." + field
    return labels, origins, unresolved

def select_trajectory_observations(collection, selector):
    if selector is None:
        return [], None, None
    if not isinstance(selector, dict):
        raise ValueError("observation selection must be an explicit object or null")
    if selector.get("kind") == "canonical_event" and set(selector) == {"kind", "event"}:
        if not isinstance(selector["event"], str) or not selector["event"]:
            raise ValueError("canonical event must be explicit")
        rows = [dict(particle_id=row["particle_id"], instrument_time_us=row["instrument_time_us"])
                for row in collection["canonical_events"] if row["event"] == selector["event"]]
        return rows, None, dict(kind="canonical_event", event=selector["event"])
    if selector.get("kind") == "plane_observation" and set(selector) == {"kind", "observation_id", "direction", "occurrence"}:
        plane = collection.get("plane_observations")
        if plane is None:
            return [], {key: selector[key] for key in selector if key != "kind"}, None
        neutral = [{key: row[key] for key in ("particle_id", "instrument_time_us", "observation_id", "direction", "occurrence")}
                   for row in plane["rows"]]
        return neutral, {key: selector[key] for key in selector if key != "kind"}, copy.deepcopy(plane)
    raise ValueError("unknown or ambiguous observation selection")

def _read_recorded_v1_source_states(source: OpenedArtifact) -> list[dict]:
    """Read an explicit manifest-bound v1 JSON source solely for cold analysis."""
    from msplatform.contracts.particle_state import validate_component_particle_state_rows

    rows = _read(source, "canonical_source_states")
    if not isinstance(rows, list):
        raise ValueError("recorded v1 trajectory source is not an ordered row list")
    return validate_component_particle_state_rows(rows).rows if rows else []


def load_simion_trajectory(source: OpenedArtifact) -> dict:
    """Reuse the unique data/source/mother/clock validation for read-only consumers."""
    if not isinstance(source, OpenedArtifact) or source.kind != "trajectory_result":
        raise ValueError("analysis requires an opened trajectory_result")
    collection = _read(source, "collection")
    require_current_simion_collection(collection)
    provenance = _read(source, "source_provenance")
    from msplatform.io.component_particle_state_table import FORMAT, read_component_particle_states
    if source.metadata.get("canonical_source_states_format") == FORMAT:
        states = read_component_particle_states(source.data_path("canonical_source_states"))
    elif (source.product_schema_version == 1 and source.metadata.get("backend") == "simion"
          and "canonical_source_states_format" not in source.metadata):
        states = _read_recorded_v1_source_states(source)
    else:
        raise ValueError("current published tracing source states require the typed component table")
    bound = collection["source_provenance_record"]
    actual = source.data_records["source_provenance"]
    if bound["bytes"] != actual["bytes"] or bound["sha256"].upper() != actual["sha256"].upper():
        raise ValueError("collection source provenance content identity differs")
    if collection["model_identity_sha256"] != source.metadata["model_identity_sha256"]:
        raise ValueError("collection model identity differs from published metadata")
    if provenance.get("schema_version") != 2:
        raise ValueError("current published source provenance required")
    executed = execution_particle_ids(provenance, len(states))
    if [row["particle_id"] for row in states] != executed:
        raise ValueError("published actual source rows differ from declared execution IDs")
    original = {key: provenance[key] for key in _MOTHER_KEYS}
    records = original["mother_records"]
    mother = original["mother_particle_ids"]
    mother_contract = ParticleMother({row["particle_id"]: row for row in records}, original["mother_fates"])
    validate_mother(mother_contract)
    weights = {row["particle_id"]: row["particle_weight"] for row in records}
    clock = _clock(source, provenance, collection)
    facts_format = source.metadata.get("rf_native_facts_format")
    if ("native_dynamics" in collection or "rf_native_facts_format" in source.metadata
            or RF_NATIVE_FACTS_ROLE in collection or RF_NATIVE_FACTS_ROLE in source.data_records):
        if facts_format != RF_NATIVE_FACTS_FORMAT or source.product_schema_version != 2:
            raise ValueError("current RF native facts format marker differs")
        collection = read_rf_collection_facts(source, collection, executed)
    from msplatform.io.simion_single_flight_facts import FORMAT as SINGLE_FORMAT, ROLE as SINGLE_ROLE
    if (collection.get("census", {}).get("role") == "single_flight_canonical_census"
            or SINGLE_ROLE in collection or SINGLE_ROLE in source.data_records
            or "single_flight_facts_format" in source.metadata):
        if source.metadata.get("single_flight_facts_format") != SINGLE_FORMAT or source.product_schema_version != 2:
            raise ValueError("current single-flight facts format marker differs")
        collection = read_single_flight_collection_facts(collection, executed, source.data_record(SINGLE_ROLE))
    return dict(collection=collection, provenance=provenance, states=states, executed=executed,
                original=original, mother=mother, mother_contract=mother_contract, weights=weights, clock=clock)

def read_original_field_reference(source, loaded):
    declared = json.loads(source.data_path("field_reference").read_text(encoding="utf-8-sig"))
    if declared != loaded["collection"]["field_reference"] or set(declared) != {"manifest", "product_id"}:
        raise ValueError("collection field reference differs from its verified published data")
    record = validate_file_record(declared["manifest"], "original field manifest")
    if not isinstance(declared["product_id"], str) or not declared["product_id"]:
        raise ValueError("original field product ID is missing")
    return declared, (record["bytes"], record["sha256"].upper(), declared["product_id"])

def trajectory_source_frame(loaded):
    frames = {row["frame_id"] for row in loaded["states"]}
    declared = loaded["provenance"]["target_frame_id"]
    if len(frames) > 1 or (frames and frames != {declared}) or (not frames and declared is not None):
        raise ValueError("trajectory frame differs from its actual source states and provenance")
    return next(iter(frames)) if frames else None
