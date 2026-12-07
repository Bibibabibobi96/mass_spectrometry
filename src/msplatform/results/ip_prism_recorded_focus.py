"""Canonical typed recorded-focus tables; CSV is not a production payload."""

from __future__ import annotations
from contextlib import contextmanager
import json
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object
from msplatform.io.scientific_parquet import publish_rows

_ARCHIVED_FORMAT = "ip_prism_recorded_focus_parquet_v1"
FORMAT = "ip_prism_recorded_focus_parquet_v2"


# Fields preserve engineering units in names; SD and intervals retain original population semantics.
def _fields(names: str, dtype: str) -> list[tuple[str, str]]:
    return [(name, dtype) for name in names.split()]


_STATISTICS = _fields("count ", "int64") + _fields(
    "mean_t_us sigma_t_us mean_x_mm sigma_x_mm mean_y_mm sigma_y_mm mean_z_mm sigma_z_mm "
    "mean_vx_mm_us sigma_vx_mm_us mean_vy_mm_us sigma_vy_mm_us mean_vz_mm_us "
    "sigma_vz_mm_us mean_potential_v sigma_potential_v mean_theta_x_deg sigma_theta_x_deg "
    "mean_theta_y_deg sigma_theta_y_deg mean_kx_ev sigma_kx_ev mean_ky_ev sigma_ky_ev "
    "mean_kz_ev sigma_kz_ev mean_kinetic_energy_ev sigma_kinetic_energy_ev time_sigma_ns "
    "time_range_ns emittance_x_mm_mrad emittance_y_mm_mrad central68_ns central90_ns "
    "sigma_local_x_mm sigma_local_theta_x_deg sigma_local_y_mm sigma_local_theta_y_deg ",
    "double",
)
_MINIMA = (
    _fields("case_id frame cohort metric metric_unit ", "string")
    + _fields("declared_count ", "int64")
    + [
        (
            "complete_intervals",
            [
                "list",
                [
                    "struct",
                    [
                        ["first_plane", "string"],
                        ["last_plane", "string"],
                        ["first_z_mm", "double"],
                        ["last_z_mm", "double"],
                        ["plane_count", "int64"],
                    ],
                ],
            ],
        )
    ]
    + [("incomplete_or_insufficient_planes", ["list", "string"])]
    + _fields("complete_cohort_covers_full_scan ", "bool")
    + [("scan_plane_spacings_mm", ["list", "double"])]
    + _fields("position_limit minimum_kind ", "string")
    + _fields("available ", "bool")
    + _fields("plane ", "string")
    + _fields("z_mm minimum_value sigma_t_ns central68_ns central90_ns ", "double")
    + _fields("count ", "int64")
    + [("missing_ids", ["list", "int64"])]
    + _fields("at_scan_boundary at_complete_interval_boundary at_boundary ", "bool")
    + [("neighboring_plane_spacings_mm", ["list", "double"])]
    + _fields("eligible_complete_cohort ", "bool")
    + _fields("interpretation ", "string")
    + _fields("primary_complete_minimum ", "bool")
    + _fields("interval_first_plane interval_last_plane ", "string")
)
_MOTHER_CENSUS = (
    _fields("particle_id ", "int64")
    + _fields("transfer_status raw_path raw_sha256 ", "string")
    + _fields("raw_line_number ", "int64")
    + _fields("raw_line raw_line_sha256 case_id outcome terminal_event ", "string")
    + _fields("terminal_particle_id ", "int64")
    + _fields("terminal_reason ", "string")
    + _fields(
        "terminal_t_us terminal_x_mm terminal_y_mm terminal_z_mm terminal_vx_mm_us "
        "terminal_vy_mm_us terminal_vz_mm_us terminal_potential_v ",
        "double",
    )
    + _fields("terminal_raw_path terminal_raw_sha256 ", "string")
    + _fields("terminal_raw_line_number ", "int64")
    + _fields("terminal_raw_line terminal_raw_line_sha256 ", "string")
    + [("recorded_source_attributes", ["map", "string"])]
)
_SOURCE_STATE = (
    _fields("event ", "string")
    + _fields("particle_id ", "int64")
    + _fields("reason ", "string")
    + _fields("t_us x_mm y_mm z_mm vx_mm_us vy_mm_us vz_mm_us potential_v ", "double")
    + _fields("raw_path raw_sha256 ", "string")
    + _fields("raw_line_number ", "int64")
    + _fields("raw_line raw_line_sha256 ", "string")
)
FIELDS = {
    "plane_statistics": (
        _fields("case_id label frame cohort plane ", "string")
        + _fields("z_mm ", "double")
        + _fields("declared_count ", "int64")
        + [("available_ids", ["list", "int64"]), ("missing_ids", ["list", "int64"])]
        + _STATISTICS
    ),
    "plane_particles": (
        _SOURCE_STATE
        + _fields("case_id frame plane ", "string")
        + _fields("common_extracted_id own_extracted_id ", "bool")
        + _fields("interpolation_fraction bracket_gap_us ", "double")
        + _fields("lower_raw_line upper_raw_line ", "int64")
        + _fields("lower_raw_path upper_raw_path lower_raw_sha256 upper_raw_sha256 ", "string")
        + [("recorded_source_attributes", ["map", "string"])]
    ),
    "time_interval_variance": (
        _fields("case_id frame cohort plane_a plane_b ", "string")
        + _fields("matched_count ", "int64")
        + [("available_ids", ["list", "int64"]), ("missing_ids", ["list", "int64"])]
        + _fields(
            "variance_a_ns2 variance_increment_ns2 twice_covariance_ns2 variance_b_ns2 closure_residual_ns2 ", "double"
        )
    ),
    "mother_census": (_MOTHER_CENSUS),
    "all_losses": (_MOTHER_CENSUS),
    "virtual_aperture_summary": (
        _fields("case_id plane ", "string")
        + _fields(
            "z_mm center_x_mm center_y_mm selector_center_x_mm selector_center_y_mm selector_center_z_mm ", "double"
        )
        + _fields("frame shape ", "string")
        + _fields("half_width_mm ", "double")
        + _fields("mother_count exit_count arrival_count local_p1_exit_count accepted_count ", "int64")
        + _fields("transmission_mother transmission_exit slit_x_half_width_mm ", "double")
        + _STATISTICS
    ),
    "virtual_aperture_particles": (
        _fields("case_id plane frame shape ", "string")
        + _fields("half_width_mm ", "double")
        + _fields("particle_id ", "int64")
        + _fields("xi_mm eta_mm ", "double")
        + _fields("status ", "string")
    ),
    "numerical_comparisons": (
        _fields("case_a case_b plane ", "string")
        + _fields("particle_id ", "int64")
        + [("pitch_a_mm", ["list", "double"]), ("pitch_b_mm", ["list", "double"])]
        + _fields(
            "maximum_step_a_us maximum_step_b_us delta_t_ns delta_x_mm delta_y_mm delta_z_mm "
            "delta_vx_mm_us delta_vy_mm_us delta_vz_mm_us delta_potential_v ",
            "double",
        )
    ),
    "reference_planes": (
        _fields("plane ", "string")
        + _fields("global_z_mm ", "double")
        + [
            ("origin_mm", ["list", "double"]),
            ("normal", ["list", "double"]),
            ("e_x", ["list", "double"]),
            ("e_y", ["list", "double"]),
        ]
        + _fields("reference_case_id ", "string")
        + _fields("reference_count ", "int64")
    ),
    "sampled_minima": (_MINIMA),
    "sampled_spatial_minima": (_MINIMA),
    "simultaneous_positions": (
        _fields("case_id ", "string")
        + _fields("snapshot_index particle_id ", "int64")
        + _fields("t_us x_mm y_mm z_mm vx_mm_us vy_mm_us vz_mm_us potential_v ", "double")
    ),
    "hamiltonian_drift": (
        _fields("case_id ", "string")
        + _fields("particle_id ", "int64")
        + _fields("observation_scope ", "string")
        + _fields("sample_count ", "int64")
        + _fields(
            "birth_hamiltonian_ev terminal_minus_birth_ev last_observation_minus_birth_ev "
            "max_absolute_drift_ev drift_sigma_ev drift_range_ev ",
            "double",
        )
        + _fields("qualification ", "string")
    ),
    "normal_global_paired_statistics": (
        _fields("case_id plane ", "string")
        + _fields("z_mm ", "double")
        + _fields("frame cohort ", "string")
        + [("available_ids", ["list", "int64"]), ("missing_ids", ["list", "int64"])]
        + _STATISTICS
    ),
    "observation_overshoot": (
        _SOURCE_STATE
        + _fields("case_id ", "string")
        + _fields("interpolation_fraction bracket_gap_us ", "double")
        + _fields("lower_raw_line upper_raw_line ", "int64")
        + _fields("lower_raw_path upper_raw_path lower_raw_sha256 upper_raw_sha256 ", "string")
        + _fields("terminal_t_us delta_after_terminal_us maximum_step_us serialization_bound_us ", "double")
        + _fields("bounded_interpolation_halo ", "bool")
        + _fields("qualification ", "string")
        + [("recorded_source_attributes", ["map", "string"])]
    ),
    "zero_field_plane_statistics": (
        _fields("case_id label frame plane ", "string")
        + _fields("z_mm ", "double")
        + _fields("mother_count ", "int64")
        + _fields("cohort propagation_model ", "string")
        + _fields("declared_count ", "int64")
        + [("available_ids", ["list", "int64"]), ("missing_ids", ["list", "int64"])]
        + _fields("count ", "int64")
        + _fields(
            "mean_t_us sigma_t_us mean_x_mm sigma_x_mm mean_y_mm sigma_y_mm mean_z_mm sigma_z_mm "
            "mean_vx_mm_us sigma_vx_mm_us mean_vy_mm_us sigma_vy_mm_us mean_vz_mm_us "
            "sigma_vz_mm_us mean_potential_v sigma_potential_v mean_theta_x_deg sigma_theta_x_deg "
            "mean_theta_y_deg sigma_theta_y_deg mean_kx_ev sigma_kx_ev mean_ky_ev sigma_ky_ev "
            "mean_kz_ev sigma_kz_ev mean_kinetic_energy_ev sigma_kinetic_energy_ev time_sigma_ns "
            "time_range_ns emittance_x_mm_mrad emittance_y_mm_mrad central68_ns central90_ns ",
            "double",
        )
    ),
    "zero_field_plane_particles": (
        _SOURCE_STATE
        + _fields("birth_potential_v birth_t_us birth_z_mm propagation_time_us ", "double")
        + _fields("qualification case_id label frame plane ", "string")
        + _fields("mother_count ", "int64")
        + _fields("propagation_model ", "string")
        + _fields("own_extracted_id common_extracted_id ", "bool")
        + [("recorded_source_attributes", ["map", "string"])]
    ),
    "zero_field_plane_decisions": (
        _fields("case_id label frame plane ", "string")
        + _fields("z_mm ", "double")
        + _fields("mother_count particle_id ", "int64")
        + _fields("status reason ", "string")
        + _fields("propagation_time_us birth_t_us birth_z_mm z_plane_mm ", "double")
        + _fields("propagation_model ", "string")
        + _fields("own_extracted_id common_extracted_id ", "bool")
    ),
    "zero_field_minima": (
        _fields("case_id frame cohort metric metric_unit ", "string")
        + _fields("declared_count ", "int64")
        + [
            (
                "complete_intervals",
                [
                    "list",
                    [
                        "struct",
                        [
                            ["first_plane", "string"],
                            ["last_plane", "string"],
                            ["first_z_mm", "double"],
                            ["last_z_mm", "double"],
                            ["plane_count", "int64"],
                        ],
                    ],
                ],
            )
        ]
        + [("incomplete_or_insufficient_planes", ["list", "string"])]
        + _fields("complete_cohort_covers_full_scan ", "bool")
        + [("scan_plane_spacings_mm", ["list", "double"])]
        + _fields("position_limit minimum_kind ", "string")
        + _fields("available ", "bool")
        + _fields("plane ", "string")
        + _fields("z_mm minimum_value sigma_t_ns central68_ns central90_ns ", "double")
        + _fields("count ", "int64")
        + [("missing_ids", ["list", "int64"])]
        + _fields("at_scan_boundary at_complete_interval_boundary at_boundary ", "bool")
        + [("neighboring_plane_spacings_mm", ["list", "double"])]
        + _fields("eligible_complete_cohort ", "bool")
        + _fields("interpretation propagation_model scope ", "string")
        + _fields("primary_complete_minimum ", "bool")
        + _fields("interval_first_plane interval_last_plane ", "string")
    ),
    "actual_zero_field_paired_statistics": (
        _fields("case_id label frame plane ", "string")
        + _fields("z_mm ", "double")
        + _fields("mother_count ", "int64")
        + _fields("cohort ", "string")
        + _fields("declared_count ", "int64")
        + [("available_ids", ["list", "int64"]), ("missing_ids", ["list", "int64"])]
        + _fields("actual_available_count reference_available_count ", "int64")
        + [("actual_missing_ids", ["list", "int64"]), ("reference_missing_ids", ["list", "int64"])]
        + _fields("paired_count ", "int64")
        + _fields("propagation_model ", "string")
        + _fields("count ", "int64")
        + _fields(
            "mean_t_us sigma_t_us mean_x_mm sigma_x_mm mean_y_mm sigma_y_mm mean_z_mm sigma_z_mm "
            "mean_vx_mm_us sigma_vx_mm_us mean_vy_mm_us sigma_vy_mm_us mean_vz_mm_us "
            "sigma_vz_mm_us mean_potential_v sigma_potential_v mean_theta_x_deg sigma_theta_x_deg "
            "mean_theta_y_deg sigma_theta_y_deg mean_kx_ev sigma_kx_ev mean_ky_ev sigma_ky_ev "
            "mean_kz_ev sigma_kz_ev mean_kinetic_energy_ev sigma_kinetic_energy_ev time_sigma_ns "
            "time_range_ns emittance_x_mm_mrad emittance_y_mm_mrad central68_ns central90_ns ",
            "double",
        )
    ),
    "actual_zero_field_paired_particles": (
        _fields("case_id label frame plane ", "string")
        + _fields("z_mm ", "double")
        + _fields("mother_count particle_id ", "int64")
        + _fields("own_extracted_id common_extracted_id ", "bool")
        + _fields(
            "delta_t_ns delta_x_mm delta_y_mm delta_z_mm actual_t_us actual_x_mm actual_y_mm "
            "actual_z_mm actual_vx_mm_us actual_vy_mm_us actual_vz_mm_us zero_field_t_us "
            "zero_field_x_mm zero_field_y_mm zero_field_z_mm zero_field_vx_mm_us "
            "zero_field_vy_mm_us zero_field_vz_mm_us ",
            "double",
        )
    ),
}


def _type(spec):
    if isinstance(spec, str):
        return {"string": pa.string(), "double": pa.float64(), "int64": pa.int64(), "bool": pa.bool_()}[spec]
    if spec[0] == "list":
        return pa.list_(pa.field("element", _type(spec[1])))
    if spec[0] == "map":
        return pa.list_(
            pa.field("element", pa.struct([pa.field("name", pa.string()), pa.field("value", _type(spec[1]))]))
        )
    return pa.struct([pa.field(name, _type(value)) for name, value in spec[1]])


def table_schema(name: str) -> pa.Schema:
    """Return the complete current schema even when no observations qualify."""
    return _table_schema(name, FORMAT)


def _table_schema(name: str, table_format: str) -> pa.Schema:
    if name not in FIELDS:
        raise ValueError("unknown recorded focus table")
    # Keep the exact duplicate field in the archived reader, never in new writes.
    fields = FIELDS[name]
    if table_format == _ARCHIVED_FORMAT and name in {"mother_census", "all_losses"}:
        fields = [*fields, fields[-1]]
    return pa.schema(
        [pa.field(key, _type(value)) for key, value in fields],
        metadata={
            b"msplatform": json.dumps(
                dict(
                    format=table_format,
                    table_name=name,
                    units="mm, us, mm/us, eV, V, ns and population moments as named",
                    null_semantics="unavailable, never zero",
                ),
                sort_keys=True,
            ).encode()
        },
    )


def _publish_recorded_prism_table(path, name, rows, *, schema, format_name, label,
                                  retain_text_error=False):
    """Use the declared schema; normalize only the per-row provenance."""
    names = schema.names
    columns = set(names)
    accepts_attributes = "recorded_source_attributes" in columns

    def normalized():
        for row in rows:
            extra = sorted(set(row) - columns)
            if extra and not accepts_attributes:
                raise ValueError(f"unknown {label} columns: {extra}")
            value = {key: row.get(key) for key in names}
            if accepts_attributes:
                if any(not isinstance(row[key], str) for key in extra):
                    if retain_text_error:
                        raise ValueError("undeclared recorded source values must be original CSV text")
                    raise ValueError(f"unknown {label} columns: {extra}")
                value["recorded_source_attributes"] = [dict(name=key, value=row[key]) for key in extra]
            yield value

    publish_rows(path, schema, normalized())
    return dict(file_record(path), format=format_name, table_name=name, rows=len(rows))


def write_focus_table(path: Path, name: str, rows: list[dict]) -> dict:
    """Write one canonical table, rejecting undeclared derived columns."""
    return _publish_recorded_prism_table(path, name, rows, schema=table_schema(name), format_name=FORMAT,
                                         label="recorded focus", retain_text_error=True)


@contextmanager
def open_focus_table(metadata_record: dict, table_name: str, *, batch_size: int):
    """Authenticate the metadata, original sources and all selected table batches."""
    if table_name not in FIELDS:
        raise ValueError("unknown recorded focus table")
    with guarded_input_records([metadata_record]):
        document = load_json_object(Path(metadata_record["path"]))
        table_format = document.get("format")
        if document.get("role") != "actual_local_field_focus_diagnostics" or table_format not in (FORMAT, _ARCHIVED_FORMAT):
            raise ValueError("unsupported recorded focus result")
        schema = _table_schema(table_name, table_format)
        sources = document.get("source_records")
        if not isinstance(sources, list) or not sources:
            raise ValueError("recorded focus source evidence missing")
        records = document.get("tables")
        if not isinstance(records, dict) or set(records) != set(FIELDS):
            raise ValueError("incomplete recorded focus tables")
        record = dict(records[table_name])
        if not Path(record["path"]).is_absolute():
            record["path"] = str(Path(metadata_record["path"]).resolve().parent / record["path"])
        if record.get("format") != table_format or record.get("table_name") != table_name:
            raise ValueError("recorded focus table identity differs")
        parent = Path(metadata_record["path"]).resolve().parent
        if Path(record["path"]).resolve() != parent / (table_name + ".parquet"):
            raise ValueError("recorded focus table escapes result owner")
        with guarded_input_records([*sources, record]):
            parquet = pq.ParquetFile(record["path"])
            if (
                not parquet.schema_arrow.equals(schema, check_metadata=True)
                or parquet.metadata.num_rows != record["rows"]
            ):
                raise ValueError("recorded focus table schema or row count differs")
            yield schema, parquet.iter_batches(batch_size=batch_size)


def read_focus_table(metadata_record: dict, table_name: str) -> pa.Table:
    """Read an explicitly selected authenticated canonical table."""
    with open_focus_table(metadata_record, table_name, batch_size=4096) as (schema, batches):
        return pa.Table.from_batches(batches, schema=schema)
