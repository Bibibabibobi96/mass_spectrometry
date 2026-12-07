"""Canonical recorded aperture comparison tables with exact source authentication."""

from __future__ import annotations
from contextlib import contextmanager, nullcontext
import json
from pathlib import Path, PurePosixPath
import stat
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import file_record, guarded_input_records, record_path, validate_file_record
from msplatform.io.strict_json import load_json_object
from msplatform.results.ip_prism_recorded_focus import _publish_recorded_prism_table

_ARCHIVED_FORMAT = "ip_prism_recorded_aperture_parquet_v1"
FORMAT = "ip_prism_recorded_aperture_parquet_v2"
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


def table_schema(name: str, *, table_format: str = FORMAT) -> pa.Schema:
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
                    format=table_format,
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
    return _publish_recorded_prism_table(path, name, rows, schema=table_schema(name), format_name=FORMAT,
                                         label="recorded aperture")


def _unlinked_entry(path: Path, *, directory: bool = False) -> None:
    info = path.lstat()
    correct_kind = stat.S_ISDIR(info.st_mode) if directory else stat.S_ISREG(info.st_mode) and info.st_nlink == 1
    if not correct_kind or getattr(info, "st_file_attributes", 0) & getattr(stat, "FILE_ATTRIBUTE_REPARSE_POINT", 0):
        raise ValueError("recorded aperture member is linked or not an ordinary entry")


def _bound_members(root: Path, manifest: dict, records, *, checked_dirs: set[Path]) -> list[dict]:
    selected = {}
    for value in records:
        record = validate_file_record(value, "recorded aperture publication member")
        name = record["path"]
        relative = PurePosixPath(name)
        if (relative.is_absolute() or "\\" in name or ":" in name or ".." in relative.parts
                or name != relative.as_posix()):
            raise ValueError("recorded aperture path must be canonical run-relative")
        path = root.joinpath(*relative.parts)
        if record_path(record, base_dir=root) != path:
            raise ValueError("recorded aperture member path escapes or aliases its publication")
        for entry in path.relative_to(root).parents:
            directory = root / entry
            if directory in checked_dirs:
                continue
            _unlinked_entry(directory, directory=True)
            checked_dirs.add(directory)
        _unlinked_entry(path)
        bound = manifest.get(name)
        if (not isinstance(bound, dict) or type(bound.get("bytes")) is not int
                or bound["bytes"] != record["bytes"]
                or str(bound.get("sha256", "")).upper() != str(record["sha256"]).upper()):
            raise ValueError("recorded aperture member differs from its Store manifest")
        selected[name] = dict(record, path=str(path))
    return list(selected.values())


@contextmanager
def _portable_members(metadata_record: dict, document: dict, table: dict, table_name: str):
    metadata = Path(metadata_record["path"]).absolute()
    root = metadata.parents[2]
    metadata_key = "results/aperture_comparison/metadata.json"
    if metadata != root / metadata_key or root.resolve() != root:
        raise ValueError("recorded aperture metadata is outside its canonical publication")
    manifest_path = root / "run_manifest.json"
    _unlinked_entry(manifest_path)
    manifest_record = file_record(manifest_path)
    checked_dirs = set()
    with guarded_input_records([manifest_record]):
        manifest = load_json_object(manifest_path)
        files = manifest.get("files")
        if (type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1
                or manifest.get("run_id") != root.name or manifest.get("execution_status") != "succeeded"
                or not isinstance(files, dict)):
            raise ValueError("recorded aperture requires its exact successful Store manifest")
        case_files = {name for name in files if name.startswith("inputs/sources/")}
        expected = case_files | {"inputs/experiment_contract.json", "inputs/resolved_aperture.json", "run_config.json"}
        sources = document["source_records"]
        if (not case_files or any(not isinstance(item, dict) or not isinstance(item.get("path"), str) for item in sources)
                or {item["path"] for item in sources} != expected):
            raise ValueError("recorded aperture source closure differs from its Store manifest")
        if table.get("path") != table_name + ".parquet":
            raise ValueError("recorded aperture table path differs from its canonical name")
        # The outer guard already holds the metadata. Bind it to the Store
        # manifest, but don't acquire/hash it a second time.
        _bound_members(root, files, [dict(metadata_record, path=metadata_key)], checked_dirs=checked_dirs)
        table_key = "results/aperture_comparison/" + table["path"]
        members = _bound_members(root, files, [*sources, dict(table, path=table_key)], checked_dirs=checked_dirs)
        yield members, metadata.parent / table["path"]


@contextmanager
def open_aperture_table(metadata_record: dict, table_name: str, *, batch_size: int):
    """Cold-read an authenticated complete scientific table without solver execution."""
    with guarded_input_records([metadata_record]):
        metadata = Path(metadata_record["path"]).resolve()
        document = load_json_object(metadata)
        table_format = document.get("format")
        if (document.get("role") != "ip_prism_recorded_aperture_comparison_summary"
                or table_format not in (FORMAT, _ARCHIVED_FORMAT)):
            raise ValueError("unsupported recorded aperture result")
        schema = table_schema(table_name, table_format=table_format)
        sources = document.get("source_records")
        if not isinstance(sources, list) or not sources:
            raise ValueError("recorded aperture source evidence missing")
        tables = document.get("tables")
        if not isinstance(tables, dict) or set(tables) != set(FIELDS):
            raise ValueError("incomplete recorded aperture tables")
        record = dict(tables[table_name])
        if record.get("format") != table_format or record.get("table_name") != table_name:
            raise ValueError("recorded aperture table identity differs")
        if table_format == _ARCHIVED_FORMAT:
            config = validate_file_record(document.get("run_config"), "archived aperture run configuration")
            if (metadata.parent != record_path(config).parent / "results/aperture_comparison"
                    or any(not Path(validate_file_record(source, "archived aperture source")["path"]).is_absolute()
                           for source in sources)):
                raise ValueError("archived aperture requires its original publication location")
            path = record_path(record, base_dir=metadata.parent)
            if path != metadata.parent / (table_name + ".parquet"):
                raise ValueError("recorded aperture table identity differs")
            source_scope = nullcontext(([*sources, dict(record, path=str(path))], path))
        else:
            source_scope = _portable_members(metadata_record, document, record, table_name)
        with source_scope as (selected, path), guarded_input_records(selected):
            parquet = pq.ParquetFile(path)
            if (
                not parquet.schema_arrow.equals(schema, check_metadata=True)
                or parquet.metadata.num_rows != record["rows"]
            ):
                raise ValueError("recorded aperture table schema or row count differs")
            yield schema, parquet.iter_batches(batch_size=batch_size)


def read_aperture_table(metadata_record: dict, table_name: str) -> pa.Table:
    with open_aperture_table(metadata_record, table_name, batch_size=4096) as (schema, batches):
        return pa.Table.from_batches(batches, schema=schema)
