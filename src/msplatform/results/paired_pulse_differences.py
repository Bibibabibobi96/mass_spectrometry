"""Canonical paired pulse comparison rows, with guarded batch reads."""
from contextlib import contextmanager
import json
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record
from msplatform.io.strict_json import load_json_object

FORMAT = "paired_pulse_differences_parquet_v1"
COLUMNS = ("particle_id", "requested_time_us", "field", "unit", "comsol_availability",
    "comsol_instrument_time_us", "comsol_state_present", "comsol_solver_raw_status",
    "comsol_native_particle_index", "comsol_value", "simion_availability",
    "simion_instrument_time_us", "simion_state_present", "simion_solver_raw_status",
    "simion_native_particle_index", "simion_value", "comsol_solver_stop_time_us",
    "simion_terminal_reason", "simion_minus_comsol")
_FLOATS = {"requested_time_us", "comsol_instrument_time_us", "comsol_value",
           "simion_instrument_time_us", "simion_value", "comsol_solver_stop_time_us", "simion_minus_comsol"}
_METADATA = {b"msplatform": json.dumps({"role":"paired_pulse_differences", "schema_version":1,
    "format":FORMAT, "units":{"requested_time_us":"us", "comsol_instrument_time_us":"us",
    "simion_instrument_time_us":"us", "comsol_solver_stop_time_us":"us",
    "comsol_value":"unit", "simion_value":"unit", "simion_minus_comsol":"unit"},
    "null_policy":"missing record or unavailable delta", "nonfinite_policy":"retained as observed"}, sort_keys=True).encode()}

def differences_schema():
    return pa.schema([pa.field(name, pa.int64() if name == "particle_id" else pa.float64() if name in _FLOATS else pa.string(),
        nullable=name not in {"particle_id", "requested_time_us", "field", "unit", "comsol_availability", "simion_availability", "simion_terminal_reason"}) for name in COLUMNS], metadata=_METADATA)

def _validate(batch):
    if not batch.schema.equals(differences_schema(), check_metadata=True):
        raise ValueError("paired pulse difference schema differs")
    for row in batch.to_pylist():
        if row["particle_id"] <= 0 or row["field"] not in ("x_mm","y_mm","z_mm","vx_m_per_s","vy_m_per_s","vz_m_per_s"):
            raise ValueError("paired pulse row identity differs")
        if row["unit"] != ("mm" if row["field"].endswith("_mm") else "m/s"):
            raise ValueError("paired pulse field unit differs")
        if any(row[key] not in ("available","missing_record","missing_state","nonfinite_state","missed_time") for key in ("comsol_availability","simion_availability")):
            raise ValueError("paired pulse availability differs")

def write_differences(path, rows):
    normalized=[]
    for row in rows:
        if tuple(row) != COLUMNS: raise ValueError("paired pulse difference columns differ")
        normalized.append({name: (None if value == "" else float(value) if name in _FLOATS else value)
                           for name,value in row.items()})
    table=pa.Table.from_pylist(normalized,schema=differences_schema())
    if not table.num_rows: raise ValueError("paired pulse differences cannot be empty")
    for batch in table.to_batches(max_chunksize=4096): _validate(batch)
    with Path(path).open("xb") as stream: pq.write_table(table,stream)
    record=file_record(Path(path).resolve(),"required_evidence")
    record.update(path=Path(path).name, rows=table.num_rows, format=FORMAT)
    return record

@contextmanager
def open_paired_pulse_differences(report_record, *, batch_size):
    if type(batch_size) is not int or batch_size < 1: raise ValueError("positive batch size required")
    validate_file_record(report_record,"paired pulse report")
    with guarded_input_records([report_record]):
        path=Path(report_record["path"]).resolve(strict=True)
        report=load_json_object(path)
        if report.get("schema_version") != 2 or report.get("role") != "paired_accelerator_pulse_comparison" or report.get("status") != "comparison_complete":
            raise ValueError("current paired pulse comparison required")
        declared=report["differences_table"]
        if declared.get("format") != FORMAT or type(declared.get("rows")) is not int or declared["rows"] <= 0 or declared.get("path") != "paired_pulse_differences.parquet":
            raise ValueError("paired pulse difference declaration differs")
        record=dict(declared,path=str(path.parent/declared["path"]))
        validate_file_record(record,"paired pulse differences")
        with guarded_input_records([record]), pq.ParquetFile(record["path"]) as parquet:
            if parquet.metadata.num_rows != declared["rows"] or not parquet.schema_arrow.equals(differences_schema(),check_metadata=True):
                raise ValueError("paired pulse table identity differs")
            for batch in parquet.iter_batches(batch_size=batch_size): _validate(batch)
            yield parquet.schema_arrow, parquet.iter_batches(batch_size=batch_size)
