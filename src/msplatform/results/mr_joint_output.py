"""Write recorded joint diagnostics and associated figure records."""
import csv
from contextlib import contextmanager
import json
from pathlib import Path
from typing import Any
from matplotlib import pyplot as plt
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.figure_export import export_figures
from msplatform.io.file_identity import file_sha256
from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record
from msplatform.io.strict_json import load_json_object


_FORMAT = "mr_recorded_joint_diagnostic_parquet_v1"
_COORDINATES = ("x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
_FLAGS = {"first_recorded_crossing", "inside_aperture", "direction_ok"}
_TABLES = {
    "timed_spatial_clouds": [pa.field("snapshot_index", pa.int64(), nullable=False),
        pa.field("snapshot_label", pa.string(), nullable=False), pa.field("instrument_time_us", pa.float64(), nullable=False),
        pa.field("particle_id", pa.int64(), nullable=False), pa.field("state", pa.string(), nullable=False),
        *[pa.field(name, pa.float64()) for name in _COORDINATES]],
    "prism_phase_space": [pa.field("stage", pa.string(), nullable=False), pa.field("particle_id", pa.int64(), nullable=False),
        pa.field("event_index", pa.int64(), nullable=False), pa.field("first_recorded_crossing", pa.int8(), nullable=False),
        pa.field("instrument_time_us", pa.float64(), nullable=False),
        *[pa.field(name, pa.float64(), nullable=False) for name in _COORDINATES],
        pa.field("signed_yz_angle_deg", pa.float64()), pa.field("transverse_tilt_deg", pa.float64()),
        pa.field("inside_aperture", pa.int8()), pa.field("direction_ok", pa.int8()),
        *[pa.field(name, pa.float64(), nullable=False) for name in ("Ex_per_charge_eV", "Ey_per_charge_eV", "Ez_per_charge_eV", "K_per_charge_eV")],
        pa.field("raw_signed_angle_difference_to_reference_deg", pa.float64()),
        pa.field("positive_turn_y_difference_to_reference_mm", pa.float64())],
}


def _diagnostic_schema(table_name: str, *, frame_id: str, clock_epoch_id: str) -> pa.Schema:
    if (table_name not in _TABLES or not isinstance(frame_id, str) or not frame_id
            or not isinstance(clock_epoch_id, str) or not clock_epoch_id):
        raise ValueError("MR recorded joint table identity differs")
    metadata = dict(format=_FORMAT, table=table_name, schema_version=1, frame_id=frame_id,
                    clock_epoch_id=clock_epoch_id, units=dict(position="mm", velocity="mm/us", angle="deg",
                    energy="eV/abs(q)", time="absolute instrument us"))
    return pa.schema(_TABLES[table_name], metadata={b"msplatform": json.dumps(metadata, sort_keys=True).encode()})


def write_joint_diagnostic_table(output: Path, table_name: str, rows, *, frame_id: str, clock_epoch_id: str) -> dict:
    """Publish one typed derived view; leave original event and trajectory evidence alone."""
    schema = _diagnostic_schema(table_name, frame_id=frame_id, clock_epoch_id=clock_epoch_id)
    names = set(schema.names)
    normalized = []
    for row in rows:
        if set(row) != names:
            raise ValueError("MR recorded joint table columns differ")
        values = {}
        for field in schema:
            value = row[field.name]
            if value == "" or value is None:
                if not field.nullable:
                    raise ValueError(f"MR recorded joint field is required: {field.name}")
                value = None
            elif field.name in _FLAGS:
                if value not in (0, 1):
                    raise ValueError(f"MR recorded joint flag is not binary: {field.name}")
                value = int(value)
            values[field.name] = value
        normalized.append(values)
    table = pa.Table.from_pylist(normalized, schema=schema)
    path = output / f"{table_name}.parquet"
    with path.open("xb") as stream:
        pq.write_table(table, stream)
    return dict(format=_FORMAT, rows=table.num_rows,
                file=file_record(path, "required_evidence", recorded_path=path.name))


@contextmanager
def open_joint_diagnostic_table(report_record, table_name: str, *, batch_size: int = 4096):
    """Read a hash-bound v2 timed-cloud or prism table from its diagnostic receipt."""
    if type(batch_size) is not int or batch_size <= 0:
        raise ValueError("Positive MR recorded joint batch size required")
    validate_file_record(report_record, "MR recorded joint diagnostic receipt")
    with guarded_input_records((report_record,)):
        receipt = Path(report_record["path"]).resolve(strict=True)
        document = load_json_object(receipt)
        if (type(document.get("schema_version")) is not int or document["schema_version"] != 2
                or document.get("role") != "mrtof_recorded_joint_diagnostics"
                or document.get("status") != "complete_recorded_diagnostics"):
            raise ValueError("Current MR recorded joint diagnostic receipt required")
        schema = _diagnostic_schema(table_name, frame_id=document.get("frame_id"), clock_epoch_id=document.get("clock_epoch_id"))
        tables = document.get("tables")
        if not isinstance(tables, dict) or set(tables) != set(_TABLES):
            raise ValueError("MR recorded joint table inventory differs")
        entry = tables[table_name]
        if (not isinstance(entry, dict) or set(entry) != {"format", "rows", "file"} or entry["format"] != _FORMAT
                or type(entry["rows"]) is not int or entry["rows"] < 0):
            raise ValueError("MR recorded joint table declaration differs")
        file = validate_file_record(entry["file"], "MR recorded joint table")
        if file["path"] != f"{table_name}.parquet":
            raise ValueError("MR recorded joint table path differs")
        target = receipt.parent / file["path"]
        if target.resolve(strict=True) != target:
            raise ValueError("MR recorded joint table path aliases a different file")
        with guarded_input_records((dict(file, path=str(target)),)), pq.ParquetFile(target) as parquet:
            if not parquet.schema_arrow.equals(schema, check_metadata=True) or parquet.metadata.num_rows != entry["rows"]:
                raise ValueError("MR recorded joint table schema or row count differs")
            yield schema, parquet.iter_batches(batch_size=batch_size)

def _write(path: Path, data: Any) -> None:
    path.write_text(json.dumps(data, indent=2, allow_nan=False) + "\n", encoding="utf-8", newline="\n")

def _write_rows(path: Path, rows: list[dict[str, Any]], columns: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=columns, lineterminator="\n")
        writer.writeheader()
        writer.writerows(rows)

def record_birth_clock_projection(output: Path, lifetimes: dict, authority: dict, *, record_file) -> dict:
    rows = [dict(particle_id=particle, raw_birth_time_us=value["raw_birth_time_us"],
                 canonical_birth_time_us=value["birth"], raw_minus_canonical_us=value["raw_birth_time_us"]-value["birth"],
                 birth_clock_projected=value["birth_clock_projected"], semantics=value["birth_clock_semantics"],
                 six_dimensional_state_exact=value["six_dimensional_state_exact"],
                 first_subsequent_time_us=value["first_subsequent_time_us"],
                 subsequent_sample_count=value["subsequent_sample_count"], all_subsequent_times_at_or_after_canonical_birth=True)
            for particle, value in sorted(lifetimes.items())]
    _write_rows(output / "birth_clock_projection.csv", rows, list(rows[0]))
    result = dict(schema_version=1, role="mrtof_initialize_birth_clock_projection", authority=authority,
                  particle_count=len(rows), projected_particle_ids=[r["particle_id"] for r in rows if r["birth_clock_projected"]],
                  maximum_absolute_raw_clock_difference_us=max(abs(r["raw_minus_canonical_us"]) for r in rows),
                  raw_trajectory_csv_modified=False, six_dimensional_state_changed=False,
                  interpretation="Initialize callback may report engine elapsed zero before SIMION applies per-ion TOB. Canonical handoff birth is used only in derived lifetime/snapshot views; all subsequent recorded times and raw rows remain unchanged.",
                  numerical_tolerance_added=False, rows_record=record_file(output / "birth_clock_projection.csv"))
    _write(output / "birth_clock_projection.json", result)
    return result


def save_figure(figure, path: Path, metadata: dict, *, record_file) -> None:
    try:
        records = export_figures({path.with_suffix(""): figure}, formats=("png", "svg"), dpi=180, facecolor="white")
        outputs = {record["format"]: record_file(Path(record["path"])) for record in records}
        _write(path.with_suffix(".metadata.json"), dict(metadata, figure_role=path.name,
               figure_size_inches=list(figure.get_size_inches()), dpi=180, outputs=outputs))
    finally:
        plt.close(figure)


def record_analysis_file(path: Path) -> dict[str, Any]:
    return {"path": str(path.resolve()), "bytes": path.stat().st_size, "sha256": file_sha256(path)}
