"""Typed Parquet wire codec for paired-pulse observations."""
from contextlib import contextmanager
import json
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record

COLUMNS=("particle_id","native_particle_index","event","instrument_time_us","requested_time_us",
         "x_mm","y_mm","z_mm","vx_m_per_s","vy_m_per_s","vz_m_per_s",
         "state_present","solver_raw_status","original_birth_time_us","terminal_reason")
FORMAT="paired_pulse_observations_parquet_v1"
_FLOATS={"instrument_time_us","requested_time_us","x_mm","y_mm","z_mm","vx_m_per_s","vy_m_per_s","vz_m_per_s","original_birth_time_us"}
_METADATA={b"msplatform":json.dumps(dict(schema_version=1,role="paired_pulse_simion_observations",format=FORMAT,
 units=dict(instrument_time_us="us",requested_time_us="us",original_birth_time_us="us",x_mm="mm",y_mm="mm",z_mm="mm",vx_m_per_s="m/s",vy_m_per_s="m/s",vz_m_per_s="m/s"),
 null_policy="undeclared requested time or absent textual value",nonfinite_policy="preserve native observation"),sort_keys=True).encode()}

def observation_schema():
    return pa.schema([pa.field(name,pa.int64() if name in {"particle_id","native_particle_index"} else pa.float64() if name in _FLOATS else pa.string(),nullable=name in {"requested_time_us","terminal_reason","solver_raw_status"}) for name in COLUMNS],metadata=_METADATA)

def _validate(batch):
    if not batch.schema.equals(observation_schema(),check_metadata=True): raise ValueError("pulse observation schema differs")
    for row in batch.to_pylist():
        if row["particle_id"]<=0 or row["native_particle_index"]<=0 or row["event"] not in {"source_state","observation","terminal"} or row["state_present"] not in {"0","1"}:
            raise ValueError("pulse observation identity differs")
        if (row["event"] in {"source_state","observation"}) != (row["requested_time_us"] is not None): raise ValueError("pulse requested time differs from event")
        if row["event"]=="terminal" and row["terminal_reason"] not in {"unknown","observation_window_complete"}: raise ValueError("pulse terminal reason differs")

def write_observations(path, rows):
    values=[]
    for row in rows:
        if tuple(row)!=COLUMNS: raise ValueError("pulse observation columns differ")
        values.append({name: None if value=="" else int(value) if name in {"particle_id","native_particle_index"} else float(value) if name in _FLOATS else value for name,value in row.items()})
    table=pa.Table.from_pylist(values,schema=observation_schema())
    if not table.num_rows: raise ValueError("pulse observations cannot be empty")
    for batch in table.to_batches(max_chunksize=4096): _validate(batch)
    with Path(path).open("xb") as stream: pq.write_table(table,stream)
    return dict(file_record(Path(path).resolve(),"required_evidence"),format=FORMAT,rows=table.num_rows)

@contextmanager
def open_observation_batches(record, *, batch_size):
    if type(batch_size) is not int or batch_size<1: raise ValueError("positive batch size required")
    validate_file_record(record,"paired pulse observations")
    if record.get("format")!=FORMAT or type(record.get("rows")) is not int or record["rows"]<1: raise ValueError("pulse observation declaration differs")
    with guarded_input_records([record]), pq.ParquetFile(record["path"]) as parquet:
        if parquet.metadata.num_rows!=record["rows"] or not parquet.schema_arrow.equals(observation_schema(),check_metadata=True): raise ValueError("pulse observation table differs")
        for batch in parquet.iter_batches(batch_size=batch_size): _validate(batch)
        yield parquet.schema_arrow,parquet.iter_batches(batch_size=batch_size)

def read_observations(record):
    with open_observation_batches(record,batch_size=4096) as (schema,batches):
        return pa.Table.from_batches(list(batches),schema=schema).to_pylist()
