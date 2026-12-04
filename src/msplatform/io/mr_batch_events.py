"""Typed, identity-bound completed MR batch event tables."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.file_identity import publish_new_file
from msplatform.io.mr_batch_trajectory import FORMAT as TRAJECTORY_FORMAT, declared_trajectory
from msplatform.io.strict_json import load_json_object
from msplatform.io.manifest_records import file_record, guarded_input_records, verify_record

FORMAT = "mr_batch_events_parquet_v1"
ID_SPACE = "local_and_original_offset_v1"
SINGLE_FLIGHT_ROLE = "mrtof_single_flight_scientific_outputs"


def read_single_flight_science(receipt, *, log_path: Path, trial_path: Path):
    """Verify the declared N1, without searching for native sidecars."""
    if (receipt.get("schema_version") != 1 or receipt.get("role") != SINGLE_FLIGHT_ROLE
            or receipt.get("status") != "success"):
        raise ValueError("single-flight scientific receipt is invalid")
    for label, path in (("native_log", log_path), ("trial_materialization", trial_path)):
        record = receipt.get(label)
        if not isinstance(record, dict) or Path(record["path"]).resolve() != path.resolve():
            raise ValueError("single-flight receipt differs from its " + label)
        verify_record("single-flight " + label, record)
    trial = load_json_object(trial_path)
    require_single_flight_trial(trial)
    science = receipt["scientific_event_output"]
    record = science.get("events_record") or {}
    if (science.get("format") != FORMAT or science.get("id_space") != ID_SPACE
            or record.get("offset") != 0 or record.get("count") != 1):
        raise ValueError("single-flight event identity differs")
    if trial.get("trajectory_recording"):
        if declared_trajectory(science).get("format") != TRAJECTORY_FORMAT:
            raise ValueError("single-flight trajectory format differs")
    elif "trajectory_path" in science or "trajectory_record" in science:
        raise ValueError("single-flight receipt has unrequested trajectory")
    return science


def require_single_flight_trial(trial):
    if (trial.get("schema_version") != 1 or trial.get("role") != "mrtof_finite_3d_two_prism_voltage_trial"
            or trial.get("status") != "materialized" or type(trial.get("source_particle_count")) is not int
            or trial["source_particle_count"] != 1 or trial.get("source_cohort") is not None
            or trial.get("source_expected_particle_ids") != [1]
            or type(trial["source_expected_particle_ids"][0]) is not int):
        raise ValueError("single-flight receipt requires the frozen original particle ID 1")
    locator = trial.get("scientific_event_output")
    if not isinstance(locator, dict) or locator.get("environment_required") is not True:
        raise ValueError("single-flight publication requires private native wire transport")


def write_batch_events(path: Path, events: list[dict], *, offset: int, count: int) -> dict:
    if type(offset) is not int or offset < 0 or type(count) is not int or count < 1:
        raise ValueError("invalid frozen batch interval")
    if not events:
        raise ValueError("batch events are empty")
    if any("original_particle_id" in row for row in events):
        raise ValueError("event uses reserved original particle ID field")
    keys = sorted(set().union(*(row.keys() for row in events)) - {"kind", "ion"})
    fields = [pa.field("kind", pa.string(), nullable=False), pa.field("ion", pa.int64(), nullable=False),
              pa.field("original_particle_id", pa.int64(), nullable=False)]
    for key in keys:
        values = [row[key] for row in events if key in row]
        if all(isinstance(value, (int, float)) and not isinstance(value, bool) for value in values):
            kind = pa.float64()
        elif all(isinstance(value, str) for value in values):
            kind = pa.string()
        else:
            raise ValueError(f"mixed event field types: {key}")
        fields.append(pa.field(key, kind))
    meta = {"format": FORMAT, "id_space": ID_SPACE, "offset": offset, "count": count}
    schema = pa.schema(fields, metadata={b"msplatform": json.dumps(meta, sort_keys=True).encode()})
    values = []
    for event in events:
        local = event.get("ion")
        if type(local) is not int or not 1 <= local <= count:
            raise ValueError("event identity outside frozen batch")
        values.append(dict(event, original_particle_id=local + offset))
    table = pa.Table.from_pylist(values, schema=schema)
    path = Path(path)
    if path.exists():
        existing = dict(file_record(path.resolve(), "required_evidence"), format=FORMAT, id_space=ID_SPACE, offset=offset, count=count, rows=table.num_rows)
        with guarded_input_records([existing]):
            verify_record("batch events", existing)
            if not pq.read_schema(path).equals(schema, check_metadata=True):
                raise ValueError("existing batch event schema differs")
        if read_batch_events(existing) != [{"ion": row["ion"], **{key: value for key, value in row.items() if key != "ion"}} for row in events]:
            raise ValueError("existing batch events differ")
        return existing
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=".mr-events-", suffix=".partial", dir=path.parent)
    os.close(fd)
    try:
        pq.write_table(table, temporary)
        publish_new_file(temporary, path)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return dict(file_record(path.resolve(), "required_evidence"), format=FORMAT,
                id_space=ID_SPACE, offset=offset, count=count, rows=table.num_rows)


def read_batch_events(record: dict) -> list[dict]:
    if record.get("format") != FORMAT or record.get("id_space") != ID_SPACE:
        raise ValueError("batch event format or ID space differs")
    offset, count, rows = record.get("offset"), record.get("count"), record.get("rows")
    if type(offset) is not int or offset < 0 or type(count) is not int or count < 1 or type(rows) is not int or rows < 1:
        raise ValueError("batch event declaration differs")
    with guarded_input_records([record]):
        verify_record("batch events", record)
        table = pq.read_table(record["path"])
        metadata = table.schema.metadata or {}
        expected = {"format": FORMAT, "id_space": ID_SPACE, "offset": offset, "count": count}
        if json.loads(metadata.get(b"msplatform", b"null")) != expected or table.num_rows != rows:
            raise ValueError("batch event schema identity differs")
        names = table.schema.names
        if len(set(names)) != len(names) or not {"kind", "ion", "original_particle_id"} <= set(names):
            raise ValueError("batch event schema fields differ")
        if table.schema.field("kind").type != pa.string() or any(
            field.type not in (pa.string(), pa.float64(), pa.int64()) for field in table.schema
        ):
            raise ValueError("batch event schema types differ")
        if table.schema.field("ion").type != pa.int64() or table.schema.field("original_particle_id").type != pa.int64():
            raise ValueError("batch event identity type differs")
        result = []
        for row in table.to_pylist():
            local, original = row.pop("ion"), row.pop("original_particle_id")
            if type(local) is not int or not 1 <= local <= count or original != local + offset:
                raise ValueError("batch event particle identity differs")
            result.append({"ion": local, **{key: value for key, value in row.items() if value is not None}})
        return result
