"""Typed OA ideal-acceptance tables and authenticated export reading."""
from contextlib import contextmanager
import math
import json
from pathlib import Path

from msplatform.io.manifest_records import guarded_input_records, validate_file_record


def _schema(name):
    import pyarrow as pa
    fields = {
        "equations": [("design_id", pa.string()), ("field1_v_per_mm", pa.float64()),
                      ("center_to_grid1_mm", pa.float64()), ("grid2_fraction", pa.float64()),
                      ("mirror1_fraction", pa.float64()), ("status", pa.string()), ("reason", pa.string())],
        "population-density": [("time_us", pa.float64()), ("density_per_us", pa.float64()),
                               ("mass_da", pa.float64()), ("density_per_da", pa.float64())],
        "particles": [("particle_id", pa.int64()), ("x_mm", pa.float64()),
                      ("velocity_m_per_s", pa.float64()), ("classification", pa.string()), ("tof_us", pa.float64())],
    }
    if name not in fields:
        raise ValueError(f"unknown OA ideal table: {name}")
    units = {"equations": ["1", "V/mm", "mm", "1", "1", "1", "1"],
             "population-density": ["us", "1/us", "Da", "1/Da"],
             "particles": ["1", "mm", "m/s", "1", "us"]}[name]
    return pa.schema(fields[name], metadata={b"msplatform.role": ("oa_ideal_" + name).encode(),
        b"msplatform.schema_version": b"1", b"msplatform.units": json.dumps(dict(zip(
            (field[0] for field in fields[name]), units, strict=True)), sort_keys=True).encode()})


def write_ideal_table(path, name, rows):
    """Publish one independently named scientific table as typed Parquet."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    schema = _schema(name)
    columns = {field: [] for field in schema.names}
    with Path(path).open("xb") as stream:
        with pq.ParquetWriter(stream, schema) as writer:
            def flush():
                table = pa.Table.from_pydict(columns, schema=schema)
                _validate(table, name)
                writer.write_table(table)
                for values in columns.values():
                    values.clear()
            for row in rows:
                for field, value in zip(schema.names, row, strict=True):
                    columns[field].append(value)
                if len(columns[schema.names[0]]) == 4096:
                    flush()
            if columns[schema.names[0]]:
                flush()



def _validate(table, name):
    if not table.schema.equals(_schema(name), check_metadata=True):
        raise ValueError("OA ideal table schema differs")
    nullable = {"equations": {"mirror1_fraction"}, "population-density": set(),
                "particles": {"tof_us"}}[name]
    for batch in table.to_batches(max_chunksize=4096):
        for field in batch.schema:
            for value in batch.column(field.name).to_pylist():
                if value is None and field.name not in nullable:
                    raise ValueError("OA ideal table contains a missing value")
                if isinstance(value, float) and not math.isfinite(value):
                    raise ValueError("OA ideal table contains a nonfinite value")


@contextmanager
def open_ideal_table(record, table_name, *, batch_size=4096):
    """Validate the entire authenticated table before yielding export batches."""
    import pyarrow.parquet as pq
    validate_file_record(record, "OA ideal table")
    with guarded_input_records([record]):
        source = pq.ParquetFile(record["path"])
        if not source.schema_arrow.equals(_schema(table_name), check_metadata=True):
            raise ValueError("OA ideal table schema differs")
        for batch in source.iter_batches(batch_size=batch_size):
            import pyarrow as pa
            _validate(pa.Table.from_batches([batch], schema=source.schema_arrow), table_name)
        yield source.schema_arrow, source.iter_batches(batch_size=batch_size)
