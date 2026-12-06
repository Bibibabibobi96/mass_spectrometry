"""Canonical typed extraction-force tables; native audit CSV remains read-only wire."""

from contextlib import contextmanager
import json
import math
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import file_record, validate_file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object

KIND = "ip-force-budget"
AXES = "xyz"
ROLE = "ion_processor_extraction_force_budget"
EVENT_PATH = "results/particle_state.parquet"
EVENT_ORDINAL_POLICY = "one_based_row_in_declared_particle_state_parquet"
ORDINAL_COLUMNS = {
    "source_csv_line": "source_event_ordinal",
    "terminal_csv_line": "terminal_event_ordinal",
    "extraction_exit_csv_line": "extraction_exit_event_ordinal",
    "event_csv_line": "event_ordinal",
}



def _vectors(*prefixes):
    return tuple(f"{prefix}_{axis}_m_s" for prefix in prefixes for axis in AXES)


PARTICLES = (
    "particle_id",
    "availability",
    "audit_step_count",
    "terminal_reason",
    "source_csv_line",
    "terminal_csv_line",
    "terminal_t_us",
    "extraction_exit_csv_line",
    "audit_start_t_us",
    "audit_last_t_us",
    *(f"{prefix}_{axis}_mm" for prefix in ("audit_start", "audit_last") for axis in AXES),
    *_vectors(
        "initial_v",
        "actual_last_v",
        "actual_electric_delta_v",
        "collision_delta_v",
        "field_residual_delta_v",
        "telescoping_closure",
    ),
    "max_reconstruction_error_v_per_mm",
    "interpolated_exit_t_us",
    "audit_last_minus_interpolated_exit_us",
    *_vectors("interpolated_exit_v", "actual_last_minus_interpolated_exit_v"),
    *(
        f"{prefix}_{axis}_mm"
        for prefix in ("interpolated_exit", "actual_last_minus_interpolated_exit")
        for axis in AXES
    ),
)
TABLES = dict(
    particles=PARTICLES,
    electrodes=(
        "particle_id",
        "electrode_id",
        *_vectors("delta_v", "signed_5_minus_3_node_delta_v"),
        *(f"fixed_path_response_{axis}_m_s_per_v" for axis in AXES),
    ),
    spatial=("particle_id", "region", "component", *_vectors("delta_v")),
    steps=(
        "particle_id",
        "step_index",
        "start_t_us",
        "end_t_us",
        "start_z_mm",
        "end_z_mm",
        "pressure_pa",
        "crossed_surface_count",
        "max_reconstruction_error_v_per_mm",
        *_vectors(
            "actual_electric_delta_v", "collision_delta_v", "field_residual_delta_v", "signed_5_minus_3_node_delta_v"
        ),
    ),
    losses=("particle_id", "reason", "t_us", "event_csv_line", "source"),
    variance_terms=(
        "axis",
        "component_a",
        "component_b",
        "covariance_m2_s2",
        "multiplier",
        "variance_contribution_m2_s2",
        "included_in_variance_growth",
    ),
)
STRINGS = {
    "availability",
    "terminal_reason",
    "region",
    "component",
    "reason",
    "source",
    "axis",
    "component_a",
    "component_b",
}
INTS = {
    "particle_id",
    "audit_step_count",
    "source_csv_line",
    "terminal_csv_line",
    "extraction_exit_csv_line",
    "electrode_id",
    "step_index",
    "crossed_surface_count",
    "event_csv_line",
    "multiplier",
}
IDENTITIES = dict(
    particles=("particle_id",),
    electrodes=("particle_id", "electrode_id"),
    spatial=("particle_id", "region", "component"),
    steps=("particle_id", "step_index"),
    losses=("particle_id",),
    variance_terms=("axis", "component_a", "component_b"),
)


def _units(key):
    return (
        "m/s/V"
        if key.endswith("_m_s_per_v")
        else "m/s"
        if key.endswith("_m_s")
        else "m2/s2"
        if key.endswith("_m2_s2")
        else "V/mm"
        if key.endswith("_v_per_mm")
        else "mm"
        if key.endswith("_mm")
        else "us"
        if key.endswith("_us")
        else "Pa"
        if key.endswith("_pa")
        else "1"
    )


def _columns(table, version):
    columns = TABLES[table]
    return tuple(ORDINAL_COLUMNS.get(key, key) for key in columns) if version == 2 else columns


def current_source_records(records):
    """Validate logical manifest references without opening another run or a native wire."""
    from msplatform.io.ip_force_observations import format_id
    from msplatform.results.ip_particle_state import FORMAT

    expected = (
        ("inputs/resolved_model.json", None),
        (EVENT_PATH, FORMAT),
        ("results/extraction_steps.parquet", format_id("steps")),
        ("results/extraction_impulses.parquet", format_id("impulses")),
    )
    if not isinstance(records, list) or len(records) != len(expected):
        raise ValueError("current force source records do not name all four input authorities")
    verified = [validate_file_record(record, "current force source") for record in records]
    if [(record["path"], record.get("format")) for record in verified] != list(expected):
        raise ValueError("current force source references differ from the canonical typed roles")
    return verified


def _schema(table, frame, version):
    if table not in TABLES or not isinstance(frame, str) or not frame:
        raise ValueError("force budget table/frame differs")
    columns = _columns(table, version)
    fields = [
        pa.field(
            key,
            pa.string()
            if key in STRINGS
            else pa.int64()
            if key in INTS or key in ORDINAL_COLUMNS.values()
            else pa.bool_()
            if key == "included_in_variance_growth"
            else pa.float64(),
        )
        for key in columns
    ]
    units = {key: _units(key) for key in columns}
    metadata = dict(
        schema_version=version,
        kind=KIND,
        table=table,
        frame_id=frame,
        units=units,
        missing_policy="null means unavailable; no fabricated audit state",
        time_basis="instrument_absolute_us",
    )
    if version == 2 and table in {"particles", "losses"}:
        metadata.update(event_ordinal_policy=EVENT_ORDINAL_POLICY, event_source=EVENT_PATH)
    return pa.schema(fields, metadata={b"msplatform": json.dumps(metadata, sort_keys=True).encode()}), units


def _validate(table, rows, seen, version):
    columns = set(_columns(table, version))
    for row in rows:
        if set(row) != columns:
            raise ValueError("force budget columns differ")
        if version == 2 and table in {"particles", "losses"}:
            required = ("source_event_ordinal", "terminal_event_ordinal") if table == "particles" else ("event_ordinal",)
            if any(row[key] is None for key in required):
                raise ValueError("current force event ordinals must not be absent")
            if table == "losses" and row["source"] != EVENT_PATH:
                raise ValueError("current force loss must name the actual canonical event table")
        for key, value in row.items():
            if value is None:
                continue
            valid = (
                isinstance(value, str)
                if key in STRINGS
                else type(value) is int and 1 <= value <= 2**63 - 1
                if key in ORDINAL_COLUMNS.values()
                else type(value) is int
                if key in INTS
                else type(value) is bool
                if key == "included_in_variance_growth"
                else isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value)
            )
            if not valid:
                raise ValueError("force budget scalar differs: " + key)
        identity = tuple(row[key] for key in IDENTITIES[table])
        if any(value is None for value in identity) or identity in seen:
            raise ValueError("force budget null/duplicate identity")
        if "particle_id" in row and (row["particle_id"] <= 0 or row["particle_id"] > 2**63 - 1):
            raise ValueError("force budget particle identity differs")
        seen.add(identity)


def write_force_budget_tables(output: Path, data: dict) -> dict:
    """Write derived historical analysis using the recorded event-line contract."""
    return _write_force_budget_tables(output, data, version=1)


def write_current_force_budget_tables(output: Path, data: dict) -> dict:
    """Publish typed populations and name the declared Parquet event row ordinals."""
    current_source_records(data["source_records"])
    return _write_force_budget_tables(output, data, version=2)


def _write_force_budget_tables(output, data, *, version):
    refs = {}
    for name in TABLES:
        columns = _columns(name, version)
        path = output / (name + ".parquet")
        if path.exists() or (output / (name + ".csv")).exists():
            raise FileExistsError("force budget requires fresh typed evidence")
        if any(set(row) - set(columns) for row in data[name]):
            raise ValueError("unknown force budget scientific column")
        rows = [{key: row.get(key) for key in columns} for row in data[name]]
        _validate(name, rows, set(), version)
        schema, units = _schema(name, data["frame_id"], version)
        if version == 2:
            from msplatform.io.scientific_parquet import publish_rows
            publish_rows(path, schema, rows)
        else:
            pq.write_table(pa.Table.from_pylist(rows, schema=schema), path, compression="zstd")
        refs[name] = dict(
            schema_version=version,
            kind=KIND,
            table=name,
            row_count=len(rows),
            frame_id=data["frame_id"],
            units=units,
            file=file_record(path, "required_evidence", recorded_path=path.name),
        )
    return refs


def open_force_budget_table(reference, table, *, batch_size):
    """Open an explicitly selected recorded v2 summary; no current-format fallback."""
    return _open_force_budget_table(reference, table, batch_size=batch_size, version=1)


def open_current_force_budget_table(reference, table, *, batch_size):
    """Open an explicitly selected current v3 summary; no historical fallback."""
    return _open_force_budget_table(reference, table, batch_size=batch_size, version=2)


@contextmanager
def _open_force_budget_table(reference, table, *, batch_size, version):
    if table not in TABLES or type(batch_size) is not int or batch_size <= 0:
        raise ValueError("named force budget table and positive batch size required")
    record = validate_file_record(reference, "force budget summary")
    summary_path = Path(record["path"]).resolve(strict=True)
    with guarded_input_records([record]):
        summary = load_json_object(summary_path)
        if (
            type(summary.get("schema_version")) is not int
            or summary.get("schema_version") != version + 1
            or summary.get("role") != ROLE
            or set(summary.get("tables", {})) != set(TABLES)
        ):
            raise ValueError("force budget summary version or role differs")
        if version == 2:
            current_source_records(summary.get("source_records"))
            if summary.get("event_ordinal_policy") != EVENT_ORDINAL_POLICY or "source_run" in summary:
                raise ValueError("current force event provenance differs")
        ref = summary["tables"][table]
        if (
            not isinstance(ref, dict)
            or set(ref) != {"schema_version", "kind", "table", "row_count", "frame_id", "units", "file"}
            or type(ref.get("schema_version")) is not int
            or ref["schema_version"] != version
            or ref.get("kind") != KIND
            or ref.get("table") != table
            or ref.get("frame_id") != summary.get("frame_id")
            or type(ref.get("row_count")) is not int
            or ref["row_count"] < 0
        ):
            raise ValueError("force budget table reference differs")
        if table == "particles" and (
            type(summary.get("source_particle_count")) is not int
            or ref["row_count"] != summary["source_particle_count"]
        ):
            raise ValueError("force budget full particle census differs")
        schema, units = _schema(table, ref["frame_id"], version)
        if ref["units"] != units:
            raise ValueError("force budget table units differ")
        selected = validate_file_record(ref["file"], "force budget scientific table")
        if selected["path"] != table + ".parquet":
            raise ValueError("force budget table path differs")
        path = (summary_path.parent / selected["path"]).resolve(strict=True)
        if path.parent != summary_path.parent:
            raise ValueError("force budget table escapes summary")
        with guarded_input_records([dict(selected, path=str(path))]), pq.ParquetFile(path) as source:
            if (
                not source.schema_arrow.equals(schema, check_metadata=True)
                or source.metadata.num_rows != ref["row_count"]
            ):
                raise ValueError("force budget schema/count differs")

            def validated():
                seen, count = set(), 0
                for batch in source.iter_batches(batch_size=batch_size):
                    _validate(table, batch.to_pylist(), seen, version)
                    count += batch.num_rows
                    yield batch
                if count != ref["row_count"]:
                    raise ValueError("force budget row count differs")

            batches = validated()
            try:
                yield schema, batches
                for _ in batches:
                    pass
            finally:
                batches.close()
