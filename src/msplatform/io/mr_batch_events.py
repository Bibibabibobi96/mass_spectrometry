"""Typed, identity-bound completed MR batch event tables."""
from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.file_identity import publish_new_file
from msplatform.io.manifest_records import file_record, guarded_input_records, verify_record

FORMAT = "mr_batch_events_parquet_v1"
ID_SPACE = "local_and_original_offset_v1"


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
