"""Typed tables for recorded distance observations, retaining original source text."""
from __future__ import annotations
from contextlib import contextmanager
import json
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.results.ip_prism_recorded_focus import FIELDS as FOCUS_FIELDS, _type
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object

FORMAT = "ip_prism_distance_observations_parquet_v1"


def _fields(names, kind="double"):
    return [(name, kind) for name in names.split()]


FIELDS = {name: list(FOCUS_FIELDS[name]) for name in (
    "mother_census", "all_losses", "plane_particles", "simultaneous_positions",
    "hamiltonian_drift", "observation_overshoot")}
FIELDS["plane_statistics"] = [
    field for field in FOCUS_FIELDS["plane_statistics"]
    if field[0] not in {"label", "frame", "z_mm", "declared_count", "available_ids", "missing_ids"}
] + _fields("distance_mm elapsed_from_birth_sigma_ns")
FIELDS["plane_particles"] += _fields("elapsed_from_birth_ns") + _fields("common_cohort", "bool")
FIELDS["observation_overshoot"] += _fields("terminal_z_mm delta_after_exit_z_mm")
FIELDS["longitudinal_chirp"] = (_fields("case_id", "string") + _fields("snapshot_index count", "int64")
    + _fields("t_us ballistic_waist_time_us mean_z_mm mean_u_mm_us variance_s_mm2 variance_u_mm2_us2 "
              "covariance_s_u_mm2_us correlation_s_u regression_u_on_s_per_us regression_u_residual_sigma_mm_us "
              "ballistic_tau_star_us ballistic_waist_mean_z_mm ballistic_minimum_sigma_s_mm")
    + _fields("interpretation", "string"))
FIELDS["arrival_time_energy_correlations"] = (_fields("case_id plane cohort", "string")
    + _fields("count", "int64") + _fields("correlation_arrival_t_total_k correlation_arrival_t_inverse_u "
        "covariance_t_inverse_u_us2_mm variance_inverse_u_us2_mm2 ballistic_best_length_mm "
        "ballistic_best_sigma_t_ns ballistic_best_mean_z_mm") + _fields("interpretation", "string"))


def table_schema(name: str) -> pa.Schema:
    if name not in FIELDS:
        raise ValueError("unknown distance observation table")
    # Shared recorded-source definitions may repeat a map declaration; a table has one field per name.
    fields = dict(FIELDS[name])
    return pa.schema([pa.field(key, _type(kind)) for key, kind in fields.items()], metadata={
        b"msplatform": json.dumps(dict(format=FORMAT, table_name=name,
            units="mm, us, mm/us, V, eV, ns and population moments as named",
            null_semantics="unavailable, never zero"), sort_keys=True).encode()})


def write_distance_table(path: Path, name: str, rows: list[dict]) -> dict:
    schema = table_schema(name)
    normalized = []
    for row in rows:
        extra = set(row) - set(schema.names)
        if extra and "recorded_source_attributes" not in schema.names:
            raise ValueError("unknown distance observation columns: " + str(sorted(extra)))
        value = {key: row.get(key) for key in schema.names}
        if "recorded_source_attributes" in schema.names:
            if any(not isinstance(row[key], str) for key in extra):
                raise ValueError("undeclared recorded source values must be original CSV text")
            value["recorded_source_attributes"] = [dict(name=key, value=row[key]) for key in sorted(extra)]
        normalized.append(value)
    table = pa.Table.from_pylist(normalized, schema=schema)
    with Path(path).open("xb") as stream:
        pq.write_table(table, stream)
    return dict(file_record(path), format=FORMAT, table_name=name, rows=table.num_rows)


@contextmanager
def open_distance_table(metadata_record: dict, table_name: str, *, batch_size: int):
    schema = table_schema(table_name)
    with guarded_input_records([metadata_record]):
        document = load_json_object(Path(metadata_record["path"]))
        if document.get("role") != "recorded_ip_prism_distance_observations" or document.get("format") != FORMAT:
            raise ValueError("unsupported distance observation result")
        if set(document.get("tables", {})) != set(FIELDS) or not document.get("source_records"):
            raise ValueError("incomplete distance observation evidence")
        parent = Path(metadata_record["path"]).resolve().parent
        record = dict(document["tables"][table_name])
        path = (parent / record["path"]).resolve()
        if path != parent / (table_name + ".parquet"):
            raise ValueError("distance observation table escapes owner")
        record["path"] = str(path)
        if record.get("format") != FORMAT or record.get("table_name") != table_name:
            raise ValueError("distance observation table identity differs")
        with guarded_input_records([*document["source_records"], record]):
            parquet = pq.ParquetFile(path)
            if not parquet.schema_arrow.equals(schema, check_metadata=True) or parquet.metadata.num_rows != record["rows"]:
                raise ValueError("distance observation schema or count differs")
            yield schema, parquet.iter_batches(batch_size=batch_size)


def read_distance_table(metadata_record: dict, table_name: str) -> pa.Table:
    with open_distance_table(metadata_record, table_name, batch_size=4096) as (schema, batches):
        return pa.Table.from_batches(batches, schema=schema)
