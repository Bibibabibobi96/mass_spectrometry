"""Canonical recorded aperture comparison tables with exact source authentication."""

from __future__ import annotations
from contextlib import contextmanager
import json
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object

FORMAT = "ip_prism_recorded_aperture_parquet_v1"
FIELDS = {
    "population_statistics": [
        ("comparison_id", "string"),
        ("mother_count", "int64"),
        ("exit_count", "int64"),
        ("virtual_thin_plane", "string"),
        ("selector_z_mm", "double"),
        ("aperture_shape", "string"),
        ("aperture_thickness_mm", "double"),
        ("aperture_center_x_mm", "double"),
        ("aperture_center_y_mm", "double"),
        ("aperture_center_z_mm", "double"),
        ("aperture_radius_mm", "double"),
        ("slit_half_x_mm", "double"),
        ("slit_half_y_mm", "double"),
        ("plane", "string"),
        ("z_mm", "double"),
        ("channel", "string"),
        ("available_ids", "ids"),
        ("missing_ids", "ids"),
        ("transmission_mother", "double"),
        ("transmission_exit", "double"),
        ("count", "int64"),
        ("mean_t_us", "double"),
        ("sigma_t_us", "double"),
        ("mean_x_mm", "double"),
        ("sigma_x_mm", "double"),
        ("mean_y_mm", "double"),
        ("sigma_y_mm", "double"),
        ("mean_z_mm", "double"),
        ("sigma_z_mm", "double"),
        ("mean_vx_mm_us", "double"),
        ("sigma_vx_mm_us", "double"),
        ("mean_vy_mm_us", "double"),
        ("sigma_vy_mm_us", "double"),
        ("mean_vz_mm_us", "double"),
        ("sigma_vz_mm_us", "double"),
        ("mean_potential_v", "double"),
        ("sigma_potential_v", "double"),
        ("mean_theta_x_deg", "double"),
        ("sigma_theta_x_deg", "double"),
        ("mean_theta_y_deg", "double"),
        ("sigma_theta_y_deg", "double"),
        ("mean_kx_ev", "double"),
        ("sigma_kx_ev", "double"),
        ("mean_ky_ev", "double"),
        ("sigma_ky_ev", "double"),
        ("mean_kz_ev", "double"),
        ("sigma_kz_ev", "double"),
        ("mean_kinetic_energy_ev", "double"),
        ("sigma_kinetic_energy_ev", "double"),
        ("time_sigma_ns", "double"),
        ("time_range_ns", "double"),
        ("emittance_x_mm_mrad", "double"),
        ("emittance_y_mm_mrad", "double"),
        ("central68_ns", "double"),
        ("central90_ns", "double"),
    ],
    "paired_statistics": [
        ("comparison_id", "string"),
        ("mother_count", "int64"),
        ("exit_count", "int64"),
        ("virtual_thin_plane", "string"),
        ("selector_z_mm", "double"),
        ("aperture_shape", "string"),
        ("aperture_thickness_mm", "double"),
        ("aperture_center_x_mm", "double"),
        ("aperture_center_y_mm", "double"),
        ("aperture_center_z_mm", "double"),
        ("aperture_radius_mm", "double"),
        ("slit_half_x_mm", "double"),
        ("slit_half_y_mm", "double"),
        ("plane", "string"),
        ("z_mm", "double"),
        ("channel", "string"),
        ("paired_downstream_ids", "ids"),
        ("available_ids", "ids"),
        ("missing_ids", "ids"),
        ("side_available_ids", "ids"),
        ("side_missing_ids", "ids"),
        ("transmission_mother", "double"),
        ("transmission_exit", "double"),
        ("count", "int64"),
        ("mean_t_us", "double"),
        ("sigma_t_us", "double"),
        ("mean_x_mm", "double"),
        ("sigma_x_mm", "double"),
        ("mean_y_mm", "double"),
        ("sigma_y_mm", "double"),
        ("mean_z_mm", "double"),
        ("sigma_z_mm", "double"),
        ("mean_vx_mm_us", "double"),
        ("sigma_vx_mm_us", "double"),
        ("mean_vy_mm_us", "double"),
        ("sigma_vy_mm_us", "double"),
        ("mean_vz_mm_us", "double"),
        ("sigma_vz_mm_us", "double"),
        ("mean_potential_v", "double"),
        ("sigma_potential_v", "double"),
        ("mean_theta_x_deg", "double"),
        ("sigma_theta_x_deg", "double"),
        ("mean_theta_y_deg", "double"),
        ("sigma_theta_y_deg", "double"),
        ("mean_kx_ev", "double"),
        ("sigma_kx_ev", "double"),
        ("mean_ky_ev", "double"),
        ("sigma_ky_ev", "double"),
        ("mean_kz_ev", "double"),
        ("sigma_kz_ev", "double"),
        ("mean_kinetic_energy_ev", "double"),
        ("sigma_kinetic_energy_ev", "double"),
        ("time_sigma_ns", "double"),
        ("time_range_ns", "double"),
        ("emittance_x_mm_mrad", "double"),
        ("emittance_y_mm_mrad", "double"),
        ("central68_ns", "double"),
        ("central90_ns", "double"),
    ],
    "paired_particle_deltas": [
        ("comparison_id", "string"),
        ("plane", "string"),
        ("particle_id", "int64"),
        ("delta_t_ns", "double"),
        ("delta_x_mm", "double"),
        ("delta_y_mm", "double"),
        ("delta_z_mm", "double"),
        ("delta_vx_mm_us", "double"),
        ("delta_vy_mm_us", "double"),
        ("delta_vz_mm_us", "double"),
        ("delta_potential_v", "double"),
        ("delta_theta_x_deg", "double"),
        ("delta_theta_y_deg", "double"),
        ("delta_kinetic_energy_ev", "double"),
        ("delta_kx_ev", "double"),
        ("delta_ky_ev", "double"),
        ("delta_kz_ev", "double"),
    ],
    "mother_decisions": [
        ("comparison_id", "string"),
        ("mother_count", "int64"),
        ("exit_count", "int64"),
        ("virtual_thin_plane", "string"),
        ("selector_z_mm", "double"),
        ("aperture_shape", "string"),
        ("aperture_thickness_mm", "double"),
        ("aperture_center_x_mm", "double"),
        ("aperture_center_y_mm", "double"),
        ("aperture_center_z_mm", "double"),
        ("aperture_radius_mm", "double"),
        ("slit_half_x_mm", "double"),
        ("slit_half_y_mm", "double"),
        ("particle_id", "int64"),
        ("virtual_selected", "bool"),
        ("paired_downstream", "bool"),
        ("baseline_census_particle_id", "int64"),
        ("baseline_census_transfer_status", "string"),
        ("baseline_census_reason", "string"),
        ("baseline_census_raw_path", "string"),
        ("baseline_census_raw_sha256", "string"),
        ("baseline_census_raw_line_number", "int64"),
        ("baseline_census_raw_line", "string"),
        ("baseline_census_raw_line_sha256", "string"),
        ("baseline_terminal_event", "string"),
        ("baseline_terminal_reason", "string"),
        ("baseline_terminal_particle_id", "int64"),
        ("baseline_terminal_t_us", "double"),
        ("baseline_terminal_x_mm", "double"),
        ("baseline_terminal_y_mm", "double"),
        ("baseline_terminal_z_mm", "double"),
        ("baseline_terminal_vx_mm_us", "double"),
        ("baseline_terminal_vy_mm_us", "double"),
        ("baseline_terminal_vz_mm_us", "double"),
        ("baseline_terminal_potential_v", "double"),
        ("baseline_terminal_raw_path", "string"),
        ("baseline_terminal_raw_sha256", "string"),
        ("baseline_terminal_raw_line_number", "int64"),
        ("baseline_terminal_raw_line", "string"),
        ("baseline_terminal_raw_line_sha256", "string"),
        ("baseline_outcome", "string"),
        ("baseline_front_reached", "bool"),
        ("baseline_center_reached", "bool"),
        ("baseline_back_reached", "bool"),
        ("baseline_downstream_reached", "bool"),
        ("physical_census_particle_id", "int64"),
        ("physical_census_transfer_status", "string"),
        ("physical_census_reason", "string"),
        ("physical_census_raw_path", "string"),
        ("physical_census_raw_sha256", "string"),
        ("physical_census_raw_line_number", "int64"),
        ("physical_census_raw_line", "string"),
        ("physical_census_raw_line_sha256", "string"),
        ("physical_terminal_event", "string"),
        ("physical_terminal_reason", "string"),
        ("physical_terminal_particle_id", "int64"),
        ("physical_terminal_t_us", "double"),
        ("physical_terminal_x_mm", "double"),
        ("physical_terminal_y_mm", "double"),
        ("physical_terminal_z_mm", "double"),
        ("physical_terminal_vx_mm_us", "double"),
        ("physical_terminal_vy_mm_us", "double"),
        ("physical_terminal_vz_mm_us", "double"),
        ("physical_terminal_potential_v", "double"),
        ("physical_terminal_raw_path", "string"),
        ("physical_terminal_raw_sha256", "string"),
        ("physical_terminal_raw_line_number", "int64"),
        ("physical_terminal_raw_line", "string"),
        ("physical_terminal_raw_line_sha256", "string"),
        ("physical_outcome", "string"),
        ("physical_front_reached", "bool"),
        ("physical_center_reached", "bool"),
        ("physical_back_reached", "bool"),
        ("physical_downstream_reached", "bool"),
        ("virtual_decision", "string"),
        ("recorded_source_attributes", "attributes"),
    ],
    "plane_particles": [
        ("event", "string"),
        ("reason", "string"),
        ("particle_id", "int64"),
        ("t_us", "double"),
        ("x_mm", "double"),
        ("y_mm", "double"),
        ("z_mm", "double"),
        ("vx_mm_us", "double"),
        ("vy_mm_us", "double"),
        ("vz_mm_us", "double"),
        ("potential_v", "double"),
        ("raw_path", "string"),
        ("raw_sha256", "string"),
        ("raw_line_number", "int64"),
        ("raw_line", "string"),
        ("raw_line_sha256", "string"),
        ("comparison_id", "string"),
        ("side", "string"),
        ("plane", "string"),
        ("virtual_selected", "bool"),
        ("paired_downstream", "bool"),
        ("recorded_source_attributes", "attributes"),
    ],
}


def table_schema(name: str) -> pa.Schema:
    if name not in FIELDS:
        raise ValueError("unknown recorded aperture table")
    types = dict(
        string=pa.string(),
        double=pa.float64(),
        int64=pa.int64(),
        bool=pa.bool_(),
        ids=pa.list_(pa.field("element", pa.int64())),
        attributes=pa.list_(
            pa.field("element", pa.struct([pa.field("name", pa.string()), pa.field("value", pa.string())]))
        ),
    )
    return pa.schema(
        [pa.field(key, types[kind]) for key, kind in FIELDS[name]],
        metadata={
            b"msplatform": json.dumps(
                dict(
                    format=FORMAT,
                    table_name=name,
                    units="mm, us, mm/us, eV, V, ns and population moments as named",
                    null_semantics="unavailable, never zero",
                ),
                sort_keys=True,
            ).encode()
        },
    )


def write_aperture_table(path: Path, name: str, rows: list[dict]) -> dict:
    """Publish typed values, retaining unknown original CSV text as provenance."""
    schema = table_schema(name)
    normalized = []
    for row in rows:
        extra = set(row) - set(schema.names)
        if extra and (
            "recorded_source_attributes" not in schema.names or any(not isinstance(row[key], str) for key in extra)
        ):
            raise ValueError("unknown recorded aperture columns: " + str(sorted(extra)))
        value = {key: row.get(key) for key in schema.names}
        if "recorded_source_attributes" in schema.names:
            value["recorded_source_attributes"] = [dict(name=key, value=row[key]) for key in sorted(extra)]
        normalized.append(value)
    table = pa.Table.from_pylist(normalized, schema=schema)
    with Path(path).open("xb") as stream:
        pq.write_table(table, stream)
    return dict(file_record(path), format=FORMAT, table_name=name, rows=table.num_rows)


@contextmanager
def open_aperture_table(metadata_record: dict, table_name: str, *, batch_size: int):
    """Cold-read an authenticated complete scientific table without solver execution."""
    schema = table_schema(table_name)
    with guarded_input_records([metadata_record]):
        metadata = Path(metadata_record["path"]).resolve()
        document = load_json_object(metadata)
        if document.get("role") != "ip_prism_recorded_aperture_comparison_summary" or document.get("format") != FORMAT:
            raise ValueError("unsupported recorded aperture result")
        sources = document.get("source_records")
        if not isinstance(sources, list) or not sources:
            raise ValueError("recorded aperture source evidence missing")
        tables = document.get("tables")
        if not isinstance(tables, dict) or set(tables) != set(FIELDS):
            raise ValueError("incomplete recorded aperture tables")
        record = dict(tables[table_name])
        if not Path(record["path"]).is_absolute():
            record["path"] = str(metadata.parent / record["path"])
        if (
            record.get("format") != FORMAT
            or record.get("table_name") != table_name
            or Path(record["path"]).resolve() != metadata.parent / (table_name + ".parquet")
        ):
            raise ValueError("recorded aperture table identity differs")
        with guarded_input_records([*sources, record]):
            parquet = pq.ParquetFile(record["path"])
            if (
                not parquet.schema_arrow.equals(schema, check_metadata=True)
                or parquet.metadata.num_rows != record["rows"]
            ):
                raise ValueError("recorded aperture table schema or row count differs")
            yield schema, parquet.iter_batches(batch_size=batch_size)


def read_aperture_table(metadata_record: dict, table_name: str) -> pa.Table:
    with open_aperture_table(metadata_record, table_name, batch_size=4096) as (schema, batches):
        return pa.Table.from_batches(batches, schema=schema)
