"""Write recorded joint diagnostics and associated figure records."""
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
_LOSS_TABLES = frozenset({"loss_acceptance", "mirror_domain_samples", "mirror_x_boundary_crossings"})
_BIRTH_TABLES = frozenset({"birth_clock_projection"})
_SNAPSHOT_TABLES = frozenset({"timed_spatial_clouds", "prism_phase_space"})
_JOINT_TABLES = _SNAPSHOT_TABLES | _LOSS_TABLES | _BIRTH_TABLES
_POPULATION_TABLES = frozenset({"particle_census"})


def _fields(names, data_type, *, nullable=True):
    return [pa.field(name, data_type, nullable=nullable) for name in names]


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
    "birth_clock_projection": [pa.field("particle_id", pa.int64(), nullable=False),
        *_fields(("raw_birth_time_us", "canonical_birth_time_us", "raw_minus_canonical_us"), pa.float64(), nullable=False),
        pa.field("birth_clock_projected", pa.bool_(), nullable=False), pa.field("semantics", pa.string(), nullable=False),
        pa.field("six_dimensional_state_exact", pa.bool_(), nullable=False), pa.field("first_subsequent_time_us", pa.float64()),
        pa.field("subsequent_sample_count", pa.int64(), nullable=False),
        pa.field("all_subsequent_times_at_or_after_canonical_birth", pa.bool_(), nullable=False)],
    "loss_acceptance": [pa.field("particle_id", pa.int64(), nullable=False),
        *_fields(("downstream_status", "group", "termination_kind"), pa.string(), nullable=False),
        pa.field("upstream_terminal_reason", pa.string()),
        *_fields(("first_missing_recorded_stage", "last_recorded_stage"), pa.string(), nullable=False),
        pa.field("component", pa.string()), pa.field("electrode_id", pa.int64()),
        pa.field("candidate_components", pa.string(), nullable=False),
        pa.field("terminal_splat", pa.int64()), pa.field("terminal_reason", pa.string()),
        pa.field("terminal_instrument_time_us", pa.float64()), pa.field("target_phase_event_count", pa.int64(), nullable=False),
        *_fields(("target_phase_y_mm", "target_phase_instrument_time_us"), pa.float64()),
        *_fields((prefix + axis for axis in _COORDINATES for prefix in ("terminal_", "target_phase_")
                  if (prefix, axis) != ("target_phase_", "y_mm")), pa.float64()),
        *_fields((f"source_{quantity}_{axis}_{unit}" for axis in "xyz"
                  for quantity, unit in (("position", "mm"), ("velocity", "m_s"))), pa.float64()),
        pa.field("source_mass_amu", pa.float64()), pa.field("source_charge_state", pa.int64()),
        *_fields(("source_instrument_time_us", "source_kinetic_energy_eV"), pa.float64()),
        *_fields((f"{prefix}_E{axis}_per_charge_eV" for axis in "xyz" for prefix in ("source", "terminal")), pa.float64()),
        *_fields(("source_K_per_charge_eV", "terminal_K_per_charge_eV"), pa.float64())],
    "mirror_domain_samples": [pa.field("particle_id", pa.int64(), nullable=False),
        *_fields(("window", "scope"), pa.string(), nullable=False),
        *_fields(("sample_count", "inside_x_sample_count", "outside_x_sample_count", "inside_active_box_sample_count"),
                 pa.int64(), nullable=False),
        pa.field("maximum_abs_x_mm", pa.float64()),
        *_fields(("x_min_mm", "x_max_mm", "z_min_mm", "z_max_mm"), pa.float64(), nullable=False)],
    "mirror_x_boundary_crossings": [pa.field("particle_id", pa.int64(), nullable=False),
        pa.field("window", pa.string(), nullable=False), pa.field("boundary_x_mm", pa.float64(), nullable=False),
        pa.field("first_negative_mirror_pass", pa.bool_(), nullable=False),
        *_fields((prefix + key for prefix in ("before_", "after_") for key in ("t_us", *_COORDINATES)), pa.float64(), nullable=False)],
    "particle_census": [pa.field("particle_id", pa.int64(), nullable=False),
        pa.field("upstream_transfer_status", pa.string(), nullable=False),
        pa.field("upstream_terminal_reason", pa.string()),
        *_fields(("upstream_terminal_instrument_time_us", "handoff_instrument_time_us"), pa.float64()),
        pa.field("downstream_status", pa.string(), nullable=False), pa.field("downstream_terminal_splat", pa.int64()),
        *_fields(("downstream_terminal_instrument_time_us", "detector_arrival_instrument_time_us",
                  "detector_time_since_handoff_us"), pa.float64()),
        *_fields((f"terminal_{quantity}_{axis}_{unit}" for axis in "xyz"
                  for quantity, unit in (("position", "mm"), ("velocity", "m_s"))), pa.float64())],
}


def _diagnostic_schema(table_name: str, *, frame_id: str, clock_epoch_id: str) -> pa.Schema:
    if (table_name not in _TABLES or not isinstance(frame_id, str) or not frame_id
            or not isinstance(clock_epoch_id, str) or not clock_epoch_id):
        raise ValueError("MR recorded joint table identity differs")
    metadata = dict(format=_FORMAT, table=table_name, schema_version=1, frame_id=frame_id,
                    clock_epoch_id=clock_epoch_id, units=dict(position="mm", velocity="mm/us", angle="deg",
                    energy="eV/abs(q)", time="absolute instrument us"))
    if table_name == "loss_acceptance":
        metadata["units"].update(source_velocity="m/s", source_mass="amu", source_charge_state="e",
                                 source_kinetic_energy="eV")
        metadata["candidate_components_encoding"] = "JSON array of component/electrode_id objects"
    if table_name == "birth_clock_projection":
        metadata["units"]["raw_minus_canonical_us"] = "us"
    if table_name == "particle_census":
        metadata["units"] = dict(position="mm", velocity="m/s", time="absolute instrument us",
                                 detector_time_since_handoff_us="us")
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
            elif pa.types.is_boolean(field.type) and type(value) is not bool:
                raise ValueError(f"MR recorded joint flag is not Boolean: {field.name}")
            values[field.name] = value
        normalized.append(values)
    table = pa.Table.from_pylist(normalized, schema=schema)
    path = output / f"{table_name}.parquet"
    with path.open("xb") as stream:
        pq.write_table(table, stream)
    return dict(format=_FORMAT, rows=table.num_rows,
                file=file_record(path, "required_evidence", recorded_path=path.name))


@contextmanager
def guard_joint_publication(reference: Path):
    """Protect the whole joint publication when a sidecar is one of its recorded outputs."""
    directory = reference.parent
    parent_receipt = directory.parent / "diagnostics_receipt.json"
    if not parent_receipt.is_file():
        yield directory
        return
    owner = file_record(parent_receipt)
    with guarded_input_records((owner,)):
        document = load_json_object(parent_receipt)
        if (document.get("role") == "mrtof_recorded_joint_diagnostics"
                and type(document.get("schema_version")) is int and document["schema_version"] in (2, 3)
                and document.get("status") == "complete_recorded_diagnostics"):
            records = document.get("outputs")
            if not isinstance(records, list):
                raise ValueError("MR recorded joint output inventory is not a list")
            claims = [entry for entry in records if isinstance(entry, dict)
                      and entry.get("path") == str(reference)]
            if len(claims) > 1:
                raise ValueError("MR recorded joint output identity is ambiguous")
            if claims:
                with guarded_input_records(claims):
                    yield parent_receipt.parent
                return
        yield directory


@contextmanager
def open_joint_diagnostic_table(report_record, table_name: str, *, batch_size: int = 4096):
    """Read one guarded typed table from the diagnostic receipt or its owning sidecar."""
    if type(batch_size) is not int or batch_size <= 0:
        raise ValueError("Positive MR recorded joint batch size required")
    validate_file_record(report_record, "MR recorded joint diagnostic receipt")
    with guarded_input_records((report_record,)):
        receipt = Path(report_record["path"]).resolve(strict=True)
        document = load_json_object(receipt)
        version = document.get("schema_version")
        role = document.get("role")
        if (type(version) is int and version in (2, 3) and role == "mrtof_recorded_joint_diagnostics"
                and document.get("status") == "complete_recorded_diagnostics"):
            names = _JOINT_TABLES if version == 3 else _SNAPSHOT_TABLES
        elif type(version) is int and version == 2 and role == "mrtof_initialize_birth_clock_projection":
            names = _BIRTH_TABLES
        elif type(version) is int and version == 2 and role == "mrtof_recorded_loss_acceptance_diagnostics":
            names = _LOSS_TABLES
        elif (type(version) is int and version == 2 and role == "mrtof_measured_component_analysis"
                and document.get("status") == "population_closed"):
            names = _POPULATION_TABLES
        else:
            raise ValueError("Current MR recorded joint diagnostic receipt required")
        if table_name not in names:
            raise ValueError("MR recorded joint table not declared for this receipt")
        schema = _diagnostic_schema(table_name, frame_id=document.get("frame_id"), clock_epoch_id=document.get("clock_epoch_id"))
        tables = document.get("tables")
        if not isinstance(tables, dict) or set(tables) != set(names):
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

def record_birth_clock_projection(output: Path, lifetimes: dict, authority: dict, *, frame_id: str, clock_epoch_id: str) -> dict:
    rows = [dict(particle_id=particle, raw_birth_time_us=value["raw_birth_time_us"],
                 canonical_birth_time_us=value["birth"], raw_minus_canonical_us=value["raw_birth_time_us"]-value["birth"],
                 birth_clock_projected=value["birth_clock_projected"], semantics=value["birth_clock_semantics"],
                 six_dimensional_state_exact=value["six_dimensional_state_exact"],
                 first_subsequent_time_us=value["first_subsequent_time_us"],
                 subsequent_sample_count=value["subsequent_sample_count"], all_subsequent_times_at_or_after_canonical_birth=True)
            for particle, value in sorted(lifetimes.items())]
    table = write_joint_diagnostic_table(output, "birth_clock_projection", rows, frame_id=frame_id, clock_epoch_id=clock_epoch_id)
    result = dict(schema_version=2, role="mrtof_initialize_birth_clock_projection", authority=authority,
                  frame_id=frame_id, clock_epoch_id=clock_epoch_id, tables={"birth_clock_projection": table},
                  particle_count=len(rows), projected_particle_ids=[r["particle_id"] for r in rows if r["birth_clock_projected"]],
                  maximum_absolute_raw_clock_difference_us=max(abs(r["raw_minus_canonical_us"]) for r in rows),
                  raw_trajectory_csv_modified=False, six_dimensional_state_changed=False,
                  interpretation="Initialize callback may report engine elapsed zero before SIMION applies per-ion TOB. Canonical handoff birth is used only in derived lifetime/snapshot views; all subsequent recorded times and raw rows remain unchanged.",
                  numerical_tolerance_added=False)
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
