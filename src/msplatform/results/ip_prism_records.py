"""Decode recorded IP–prism CSV rows with exact one-read raw-line provenance.

Reading these observations neither admits them for native reuse nor establishes
published-run authority; callers retain the existing sealed-source admission.
"""
from __future__ import annotations

from collections import Counter
from contextlib import contextmanager
import copy
import csv
import hashlib
import json
import math
from pathlib import Path
from typing import Any
from numbers import Integral, Real

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, validate_file_record, guarded_input_records, owned_portable_file
from msplatform.io.strict_json import require_number

from msplatform.contracts.particle_events import PROJECT_TIMED_STATE_FIELDS


def validate_recorded_aperture_specification(spec: dict, frame_id: str) -> dict:
    """Validate a frozen world-z aperture record without constructing geometry."""
    common = {"frame_id", "shape", "center_mm", "normal", "thickness_mm", "outer_half_widths_mm", "voltage_v", "connection"}
    shape = spec.get("shape")
    opening = {"circle": {"radius_mm"}, "y_slit": {"half_widths_mm"}}
    if shape not in opening or set(spec) != common | opening[shape] or spec["frame_id"] != frame_id:
        raise ValueError("complete physical aperture fields and matching frame required")
    result = copy.deepcopy(spec)
    for key, size in (("center_mm", 3), ("normal", 3), ("outer_half_widths_mm", 2)):
        values = result[key]
        if not isinstance(values, list) or len(values) != size:
            raise ValueError(f"physical aperture {key} requires {size} coordinates")
        result[key] = [require_number(v, "recorded aperture coordinate", error_type=ValueError) for v in values]
    if result["center_mm"][0] != 0 or result["normal"] not in ([0, 0, -1], [0, 0, 1]):
        raise ValueError("physical aperture supports world-z normals and center_x=0 with x symmetry only")
    result["thickness_mm"] = require_number(result["thickness_mm"], "recorded aperture scalar", error_type=ValueError)
    result["voltage_v"] = require_number(result["voltage_v"], "recorded aperture scalar", error_type=ValueError)
    outer = result["outer_half_widths_mm"]
    if result["thickness_mm"] <= 0 or min(outer) <= 0:
        raise ValueError("finite positive plate thickness and outer half widths required")
    if shape == "circle":
        result["radius_mm"] = require_number(result["radius_mm"], "recorded aperture scalar", error_type=ValueError)
        widths = [result["radius_mm"]] * 2
    else:
        if not isinstance(result["half_widths_mm"], list) or len(result["half_widths_mm"]) != 2:
            raise ValueError("finite y slit requires explicit x/y half widths")
        widths = result["half_widths_mm"] = [require_number(v, "recorded aperture coordinate", error_type=ValueError) for v in result["half_widths_mm"]]
    if min(widths) <= 0 or any(a >= b for a, b in zip(widths, outer)):
        raise ValueError("physical aperture opening must be strictly inside the finite plate")
    if result["connection"] not in {"isolated", "prism_ground_shield"}:
        raise ValueError("explicit isolated or prism_ground_shield connection required")
    if result["connection"] == "prism_ground_shield" and result["voltage_v"] != 0:
        raise ValueError("connected prism ground shield aperture must be at zero volts")
    return result


def read_particle_rows(path: Path, *, states: bool = False) -> list[dict[str, Any]]:
    payload = path.read_bytes()
    lines = payload.splitlines(keepends=True)
    text = payload.decode("utf-8-sig").splitlines()
    reader = csv.DictReader(text)
    required = {"particle_id", *(PROJECT_TIMED_STATE_FIELDS if states else ())}
    if not required.issubset(reader.fieldnames or ()):
        raise ValueError(f"Missing columns in {path}: {sorted(required)}")
    identity = hashlib.sha256(payload).hexdigest().upper()
    raw_path = str(path.resolve())
    result = []
    for number, row in enumerate(reader, 2):
        row["particle_id"] = int(row["particle_id"])
        if states:
            for key in PROJECT_TIMED_STATE_FIELDS:
                row[key] = float(row[key])
                if not math.isfinite(row[key]):
                    raise ValueError(f"Nonfinite {key} in {path}:{number}")
        row.update(raw_path=raw_path, raw_sha256=identity, raw_line_number=number,
                   raw_line=lines[number - 1].decode("utf-8-sig").rstrip("\r\n"),
                   raw_line_sha256=hashlib.sha256(lines[number - 1]).hexdigest())
        result.append(row)
    return result


def read_lens_component_records(path: Path) -> dict[int, dict]:
    """Decode the recorded lens members; this does not authorize or rebuild geometry."""
    prepared = json.loads(path.read_text(encoding="utf-8-sig"))
    return {int(rod["electrode_id"]): rod for rod in prepared["geometry"]["lens_electrodes"]}


FIELD_THEORY_FORMAT = "ip_prism_field_theory_parquet_v1"
FIELD_THEORY_FIELDS = {'drift_covariances': (('field_case_id', 'string', False),
                       ('mother_count', 'int64', False),
                       ('source_count', 'int64', False),
                       ('plane_name', 'string', False),
                       ('z_mm', 'float64', False),
                       ('count', 'int64', False),
                       ('complete_source', 'bool', False),
                       ('first_quantity', 'string', False),
                       ('second_quantity', 'string', False),
                       ('covariance', 'float64', True),
                       ('correlation', 'float64', True)),
 'drift_decisions': (('field_case_id', 'string', False),
                     ('mother_count', 'int64', False),
                     ('source_count', 'int64', False),
                     ('plane_name', 'string', False),
                     ('particle_id', 'int64', False),
                     ('status', 'string', False),
                     ('reason', 'string', True),
                     ('propagation_time_us', 'float64', True),
                     ('birth_t_us', 'float64', True),
                     ('birth_z_mm', 'float64', True),
                     ('z_plane_mm', 'float64', False)),
 'drift_path_field_probes': (('field_case_id', 'string', False),
                             ('mother_count', 'int64', False),
                             ('source_count', 'int64', False),
                             ('particle_id', 'int64', False),
                             ('plane_name', 'string', False),
                             ('t_us', 'float64', True),
                             ('x_mm', 'float64', True),
                             ('y_mm', 'float64', True),
                             ('z_mm', 'float64', False),
                             ('vx_mm_us', 'float64', True),
                             ('vy_mm_us', 'float64', True),
                             ('vz_mm_us', 'float64', True),
                             ('birth_t_us', 'float64', True),
                             ('birth_z_mm', 'float64', True),
                             ('propagation_time_us', 'float64', True),
                             ('birth_kinetic_energy_ev', 'float64', True),
                             ('birth_probe_status', 'string', True),
                             ('status', 'string', False),
                             ('reason', 'string', True),
                             ('potential_v', 'float64', True),
                             ('ex_v_per_mm', 'float64', True),
                             ('d2v_dx2_v_per_mm2', 'float64', True),
                             ('node_x_mm', 'float64', True),
                             ('node_offset_x_mm', 'float64', True),
                             ('ey_v_per_mm', 'float64', True),
                             ('d2v_dy2_v_per_mm2', 'float64', True),
                             ('node_y_mm', 'float64', True),
                             ('node_offset_y_mm', 'float64', True),
                             ('ez_v_per_mm', 'float64', True),
                             ('d2v_dz2_v_per_mm2', 'float64', True),
                             ('node_z_mm', 'float64', True),
                             ('node_offset_z_mm', 'float64', True),
                             ('laplacian_v_per_mm2', 'float64', True),
                             ('delta_potential_energy_ev', 'float64', True),
                             ('abs_delta_potential_energy_over_birth_ke', 'float64', True),
                             ('local_field_hold_kick_vx_mm_us', 'float64', True),
                             ('local_field_hold_kick_vy_mm_us', 'float64', True),
                             ('local_field_hold_kick_vz_mm_us', 'float64', True),
                             ('local_field_hold_kick_over_birth_speed', 'float64', True),
                             ('drift_path_dxprime_ds_per_mm', 'float64', True),
                             ('drift_path_dyprime_ds_per_mm', 'float64', True)),
 'field_probe_statistics': (('field_case_id', 'string', False),
                            ('plane_name', 'string', False),
                            ('source_count', 'int64', False),
                            ('valid_count', 'int64', False),
                            ('invalid_ids', 'list<int64>', False),
                            ('mean_potential_v', 'float64', True),
                            ('sigma_potential_v', 'float64', True),
                            ('mean_ex_v_per_mm', 'float64', True),
                            ('sigma_ex_v_per_mm', 'float64', True),
                            ('mean_ey_v_per_mm', 'float64', True),
                            ('sigma_ey_v_per_mm', 'float64', True),
                            ('mean_ez_v_per_mm', 'float64', True),
                            ('sigma_ez_v_per_mm', 'float64', True),
                            ('mean_d2v_dx2_v_per_mm2', 'float64', True),
                            ('sigma_d2v_dx2_v_per_mm2', 'float64', True),
                            ('mean_d2v_dy2_v_per_mm2', 'float64', True),
                            ('sigma_d2v_dy2_v_per_mm2', 'float64', True),
                            ('mean_d2v_dz2_v_per_mm2', 'float64', True),
                            ('sigma_d2v_dz2_v_per_mm2', 'float64', True)),
 'lens_axis_field_response': (('field_case_id', 'string', False),
                              ('mother_count', 'int64', False),
                              ('source_count', 'int64', False),
                              ('sample_index', 'int64', False),
                              ('requested_x_mm', 'float64', False),
                              ('node_x_mm', 'float64', False),
                              ('node_offset_x_mm', 'float64', False),
                              ('requested_y_mm', 'float64', False),
                              ('node_y_mm', 'float64', False),
                              ('node_offset_y_mm', 'float64', False),
                              ('requested_z_mm', 'float64', False),
                              ('node_z_mm', 'float64', False),
                              ('node_offset_z_mm', 'float64', False),
                              ('status', 'string', False),
                              ('reason', 'string', True),
                              ('potential_v', 'float64', True),
                              ('ex_v_per_mm', 'float64', True),
                              ('d2v_dx2_v_per_mm2', 'float64', True),
                              ('ey_v_per_mm', 'float64', True),
                              ('d2v_dy2_v_per_mm2', 'float64', True),
                              ('ez_v_per_mm', 'float64', True),
                              ('d2v_dz2_v_per_mm2', 'float64', True),
                              ('laplacian_v_per_mm2', 'float64', True)),
 'linear_optics': (('field_case_id', 'string', False),
                   ('mother_count', 'int64', False),
                   ('source_count', 'int64', False),
                   ('plane_name', 'string', False),
                   ('z_mm', 'float64', False),
                   ('missing_ids', 'list<int64>', True),
                   ('complete_source', 'bool', True),
                   ('axis', 'string', False),
                   ('count', 'int64', False),
                   ('sigma_position_mm', 'float64', True),
                   ('sigma_slope', 'float64', True),
                   ('sigma_projected_angle_rad', 'float64', True),
                   ('correlation_position_projected_angle', 'float64', True),
                   ('projected_angle_regression_residual_rad', 'float64', True),
                   ('covariance_position_slope_mm', 'float64', True),
                   ('correlation_position_slope', 'float64', True),
                   ('thin_lens_best_k_per_mm', 'float64', True),
                   ('residual_slope_lower_bound', 'float64', True),
                   ('thin_lens_angle_regression_rad_per_mm', 'float64', True),
                   ('rms_emittance_mm', 'float64', True),
                   ('unconstrained_waist_distance_mm', 'float64', True),
                   ('unconstrained_waist_sigma_mm', 'float64', True),
                   ('interpretation', 'string', False),
                   ('target_z_mm', 'float64', False),
                   ('target_distance_mm', 'float64', False),
                   ('thin_lens_target_spot_best_k_per_mm', 'float64', True),
                   ('target_spot_lower_bound_mm', 'float64', True)),
 'source_drift_moments': (('field_case_id', 'string', False),
                          ('mother_count', 'int64', False),
                          ('source_count', 'int64', False),
                          ('plane_name', 'string', False),
                          ('z_mm', 'float64', False),
                          ('missing_ids', 'list<int64>', False),
                          ('complete_source', 'bool', False),
                          ('count', 'int64', False),
                          ('mean_t_us', 'float64', True),
                          ('sigma_t_us', 'float64', True),
                          ('mean_x_mm', 'float64', True),
                          ('sigma_x_mm', 'float64', True),
                          ('mean_y_mm', 'float64', True),
                          ('sigma_y_mm', 'float64', True),
                          ('mean_z_mm', 'float64', True),
                          ('sigma_z_mm', 'float64', True),
                          ('mean_vx_mm_us', 'float64', True),
                          ('sigma_vx_mm_us', 'float64', True),
                          ('mean_vy_mm_us', 'float64', True),
                          ('sigma_vy_mm_us', 'float64', True),
                          ('mean_vz_mm_us', 'float64', True),
                          ('sigma_vz_mm_us', 'float64', True),
                          ('mean_potential_v', 'float64', True),
                          ('sigma_potential_v', 'float64', True),
                          ('mean_theta_x_deg', 'float64', True),
                          ('sigma_theta_x_deg', 'float64', True),
                          ('mean_theta_y_deg', 'float64', True),
                          ('sigma_theta_y_deg', 'float64', True),
                          ('mean_kx_ev', 'float64', True),
                          ('sigma_kx_ev', 'float64', True),
                          ('mean_ky_ev', 'float64', True),
                          ('sigma_ky_ev', 'float64', True),
                          ('mean_kz_ev', 'float64', True),
                          ('sigma_kz_ev', 'float64', True),
                          ('mean_kinetic_energy_ev', 'float64', True),
                          ('sigma_kinetic_energy_ev', 'float64', True),
                          ('time_sigma_ns', 'float64', True),
                          ('time_range_ns', 'float64', True),
                          ('emittance_x_mm_mrad', 'float64', True),
                          ('emittance_y_mm_mrad', 'float64', True),
                          ('correlation_arrival_t_total_k', 'float64', True),
                          ('correlation_arrival_t_inverse_u', 'float64', True),
                          ('covariance_t_inverse_u_us2_mm', 'float64', True),
                          ('variance_inverse_u_us2_mm2', 'float64', True),
                          ('ballistic_best_length_mm', 'float64', True),
                          ('ballistic_best_sigma_t_ns', 'float64', True),
                          ('ballistic_best_mean_z_mm', 'float64', True),
                          ('interpretation', 'string', False))}


def field_theory_table_schema(table_name: str) -> pa.Schema:
    """Fixed scientific fields, including unavailable and all-invalid quantities."""
    if table_name not in FIELD_THEORY_FIELDS:
        raise ValueError("unknown IP–prism field theory table")
    types = {"string": pa.string(), "int64": pa.int64(), "float64": pa.float64(),
             "bool": pa.bool_(), "list<int64>": pa.list_(pa.field("element", pa.int64(), nullable=False))}
    metadata = {b"msplatform": json.dumps({"schema_version": 1, "role": "ip_prism_field_theory_table",
        "format": FIELD_THEORY_FORMAT, "table_name": table_name,
        "units": "Unchanged engineering-unit column names; per-row covariance products and field units are recorded by the bound parent metadata",
        "null_semantics": "Unavailable population/correlation, unreachable reference, or invalid PA stencil; no dropped identities or inferred values"}, sort_keys=True).encode()}
    return pa.schema([pa.field(name, types[dtype], nullable=nullable)
        for name, dtype, nullable in FIELD_THEORY_FIELDS[table_name]], metadata=metadata)


def _diagnostic_value(value, dtype, nullable, name, *, label="field theory"):
    if value is None:
        if not nullable:
            raise ValueError("missing required " + label + " value: " + name)
        return None
    if dtype == "string":
        if not isinstance(value, str):
            raise ValueError(label + " text type differs: " + name)
        return value
    if dtype == "bool":
        if type(value) is not bool:
            raise ValueError(label + " boolean type differs: " + name)
        return value
    if dtype == "list<int64>":
        if not isinstance(value, (list, tuple)):
            raise ValueError(label + " ID collection differs: " + name)
        return [_diagnostic_value(item, "int64", False, name, label=label) for item in value]
    if isinstance(value, bool) or not isinstance(value, Real):
        raise ValueError(label + " numeric type differs: " + name)
    if dtype == "int64":
        if not isinstance(value, Integral) and (not math.isfinite(value) or value != int(value)):
            raise ValueError(label + " integer differs: " + name)
        result = int(value)
        if not -(2**63) <= result < 2**63:
            raise ValueError(label + " integer outside int64: " + name)
        return result
    # Preserve the actual numerical diagnostic, including nonfinite values if
    # emitted by original arithmetic; unavailable values are explicit None.
    return float(value)


def _validate_field_theory_table(table, table_name):
    if not table.schema.equals(field_theory_table_schema(table_name), check_metadata=True):
        raise ValueError("field theory Arrow schema/metadata differs")
    for field in table.schema:
        if not field.nullable and table[field.name].null_count:
            raise ValueError("null required field theory column: " + field.name)
    for name, dtype, _ in FIELD_THEORY_FIELDS[table_name]:
        if dtype == "list<int64>" and any(item is None for values in table[name].to_pylist()
                                         if values is not None for item in values):
            raise ValueError("null field theory particle ID")


def write_field_theory_table(path: Path, table_name: str, rows: list[dict]) -> dict:
    """Write one canonical typed payload, including an explicit empty schema."""
    schema = field_theory_table_schema(table_name)
    columns = set(schema.names)
    normalized = []
    for row in rows:
        if set(row) - columns:
            raise ValueError("unknown field theory scientific columns")
        normalized.append({name: _diagnostic_value(row.get(name), dtype, nullable, name)
                           for name, dtype, nullable in FIELD_THEORY_FIELDS[table_name]})
    table = pa.Table.from_pylist(normalized, schema=schema)
    for batch in table.to_batches(max_chunksize=4096):
        _validate_field_theory_table(batch, table_name)
    with Path(path).open("xb") as stream:
        pq.write_table(table, stream)
    return dict(file_record(Path(path), "required_evidence"), format=FIELD_THEORY_FORMAT,
                table_name=table_name, rows=table.num_rows)


def read_field_theory_table(metadata_record: dict, table_name: str) -> pa.Table:
    """Authenticate current metadata and its uniquely declared table without PA reads."""
    with open_field_theory_table(metadata_record, table_name, batch_size=4096) as (schema, batches):
        return pa.Table.from_batches(batches, schema=schema)


@contextmanager
def open_field_theory_table(metadata_record: dict, table_name: str, *, batch_size: int):
    """Yield every validated field theory batch while holding its source records."""
    schema = field_theory_table_schema(table_name)
    validate_file_record(metadata_record, "field theory metadata")
    with guarded_input_records([metadata_record]):
        document = json.loads(Path(metadata_record["path"]).read_text(encoding="utf-8-sig"))
        if (not isinstance(document, dict) or type(document.get("schema_version")) is not int
                or document["schema_version"] != 2 or document.get("role") != "ip_prism_preflight_field_theory"
                or document.get("table_format") != FIELD_THEORY_FORMAT or not isinstance(document.get("files"), list)):
            raise ValueError("unsupported current field theory product")
        validate_file_record(document.get("resolved"), "field theory resolved source")
        validate_file_record(document.get("generator"), "field theory generator")
        dependencies = document.get("source_dependencies")
        if not isinstance(dependencies, list) or not dependencies:
            raise ValueError("field theory source dependencies missing")
        for record in dependencies:
            validate_file_record(record, "field theory code source")
        fields = document.get("fields")
        if not isinstance(fields, list) or not fields:
            raise ValueError("field theory field-source records missing")
        owners = {}
        for field in fields:
            if (not isinstance(field, dict) or field.get("full_pa_hash_performed") is not False
                    or not isinstance(field.get("pa_path"), str) or not field["pa_path"]
                    or type(field.get("pa_bytes")) is not int or field["pa_bytes"] < 0
                    or not isinstance(field.get("pa_header"), dict)):
                raise ValueError("field theory native evidence scope differs")
            identity = field.get("field_case_id")
            if (not isinstance(identity, str) or not identity or identity in owners
                    or type(field.get("mother_count")) is not int or field["mother_count"] < 0
                    or type(field.get("source_count")) is not int
                    or not 0 <= field["source_count"] <= field["mother_count"]):
                raise ValueError("field theory source identity/count differs")
            owners[identity] = field
            for name in ("source", "census", "geometry"):
                validate_file_record(field.get(name), "field theory " + name)
        expected = set(FIELD_THEORY_FIELDS) - {"lens_axis_field_response"}
        if "lens_axis_sampling" in document:
            if (not isinstance(document["lens_axis_sampling"], dict)
                    or document["lens_axis_sampling"].get("file") != "lens_axis_field_response.parquet"):
                raise ValueError("field theory lens table identity differs")
            expected.add("lens_axis_field_response")
        records = {}
        names = set()
        parent = Path(metadata_record["path"]).resolve().parent
        for record in document["files"]:
            validate_file_record(record, "field theory member")
            path = Path(record["path"])
            if path.resolve() != parent/path.name or path.name in names:
                raise ValueError("field theory member namespace differs")
            names.add(path.name)
            if path.suffix == ".parquet":
                name = record.get("table_name")
                if (name not in expected or name in records or path.name != name+".parquet"
                        or record.get("format") != FIELD_THEORY_FORMAT
                        or type(record.get("rows")) is not int or record["rows"] < 0):
                    raise ValueError("field theory table declaration differs")
                records[name] = record
            elif path.name not in {"field_theory.png", "field_theory.svg"}:
                raise ValueError("undeclared field theory product member")
        if set(records) != expected or names != {name+".parquet" for name in expected} | {"field_theory.png", "field_theory.svg"}:
            raise ValueError("field theory product membership differs")
        if "lens_axis_field_response" in records and (
                type(document["lens_axis_sampling"].get("sample_count")) is not int
                or document["lens_axis_sampling"]["sample_count"] != records["lens_axis_field_response"]["rows"]):
            raise ValueError("field theory lens sample count differs")
        if table_name not in records:
            raise ValueError("optional lens table was not produced")
        record = records[table_name]
        with guarded_input_records([record]), pq.ParquetFile(record["path"]) as parquet:
            if not parquet.schema_arrow.equals(schema, check_metadata=True):
                raise ValueError("field theory Arrow schema/metadata differs")
            if parquet.metadata.num_rows != record["rows"]:
                raise ValueError("field theory row count differs")
            count_fields = [name for name in ("mother_count", "source_count") if name in schema.names]

            def validated_batches():
                for batch in parquet.iter_batches(batch_size=batch_size):
                    _validate_field_theory_table(batch, table_name)
                    for row in batch.select(["field_case_id", *count_fields]).to_pylist():
                        owner = owners.get(row["field_case_id"])
                        if owner is None or any(row[key] != owner[key] for key in count_fields):
                            raise ValueError("field theory table contains foreign source identity/count")
                    yield batch

            yield schema, validated_batches()


TRANSPORT_SNAPSHOT_FORMAT = "ip_prism_transport_snapshots_parquet_v1"
TRANSPORT_SNAPSHOT_FIELDS = {'display_zoom_centers': (('case_id', 'string', False),
                          ('snapshot_index', 'int64', False),
                          ('t_us', 'float64', False),
                          ('active_count', 'int64', False),
                          ('active_ids', 'list<int64>', False),
                          ('mean_x_mm', 'float64', True),
                          ('mean_y_mm', 'float64', True),
                          ('mean_z_mm', 'float64', True)),
 'transport_time_census': (('case_id', 'string', False),
                           ('snapshot_index', 'int64', False),
                           ('particle_id', 'int64', False),
                           ('t_us', 'float64', False),
                           ('mother_count', 'int64', False),
                           ('input_count', 'int64', False),
                           ('birth_t_us', 'float64', True),
                           ('terminal_t_us', 'float64', True),
                           ('terminal_reason', 'string', True),
                           ('x_mm', 'float64', True),
                           ('y_mm', 'float64', True),
                           ('z_mm', 'float64', True),
                           ('vx_mm_us', 'float64', True),
                           ('vy_mm_us', 'float64', True),
                           ('vz_mm_us', 'float64', True),
                           ('potential_v', 'float64', True),
                           ('support_reason', 'string', True),
                           ('lower_t_us', 'float64', True),
                           ('upper_t_us', 'float64', True),
                           ('bracket_gap_us', 'float64', True),
                           ('status', 'string', False),
                           ('maximum_gap_us', 'float64', True),
                           ('serialization_bound_us', 'float64', True),
                           ('interpolation_fraction', 'float64', True)),
 'transport_time_counts': (('case_id', 'string', False),
                           ('snapshot_index', 'int64', False),
                           ('t_us', 'float64', False),
                           ('mother_count', 'int64', False),
                           ('input_count', 'int64', False),
                           ('upstream_not_transferred', 'int64', False),
                           ('not_born', 'int64', False),
                           ('active', 'int64', False),
                           ('reached_exit', 'int64', False),
                           ('lost', 'int64', False),
                           ('numerical_unsupported', 'int64', False))}


def transport_snapshot_table_schema(table_name: str) -> pa.Schema:
    if table_name not in TRANSPORT_SNAPSHOT_FIELDS:
        raise ValueError("unknown transport snapshot table")
    types = {"string": pa.string(), "int64": pa.int64(), "float64": pa.float64(),
             "list<int64>": pa.list_(pa.field("element", pa.int64(), nullable=False))}
    metadata = {b"msplatform": json.dumps({"schema_version": 1, "role": "ip_prism_transport_snapshot_table",
        "format": TRANSPORT_SNAPSHOT_FORMAT, "table_name": table_name,
        "units": "Instrument times us, positions mm, velocities mm/us, potential V; display means do not alter absolute states",
        "null_semantics": "No state for inactive/unsupported IDs; no mean for empty active groups; support evidence only when observed"}, sort_keys=True).encode()}
    return pa.schema([pa.field(name, types[dtype], nullable=nullable)
        for name, dtype, nullable in TRANSPORT_SNAPSHOT_FIELDS[table_name]], metadata=metadata)


def _validate_transport_snapshot_table(table, table_name):
    if not table.schema.equals(transport_snapshot_table_schema(table_name), check_metadata=True):
        raise ValueError("transport snapshot schema/metadata differs")
    for field in table.schema:
        if not field.nullable and table[field.name].null_count:
            raise ValueError("null required transport snapshot value")
    if table_name == "display_zoom_centers" and any(
            item is None
            for batch in table.to_batches(max_chunksize=4096)
            for group in batch["active_ids"].to_pylist()
            for item in group):
        raise ValueError("null active particle identity")


def write_transport_snapshot_table(path: Path, table_name: str, rows: list[dict]) -> dict:
    schema = transport_snapshot_table_schema(table_name)
    normalized = []
    for row in rows:
        if set(row) - set(schema.names):
            raise ValueError("unknown transport snapshot columns")
        normalized.append({name: _diagnostic_value(row.get(name), dtype, nullable, name, label="transport snapshot")
            for name, dtype, nullable in TRANSPORT_SNAPSHOT_FIELDS[table_name]})
    table = pa.Table.from_pylist(normalized, schema=schema)
    _validate_transport_snapshot_table(table, table_name)
    with Path(path).open("xb") as stream:
        pq.write_table(table, stream)
    return dict(file_record(Path(path), "required_evidence"), format=TRANSPORT_SNAPSHOT_FORMAT,
                table_name=table_name, rows=table.num_rows)


def read_transport_snapshot_table(metadata_record: dict, table_name: str) -> pa.Table:
    """Read the selected nested current product; never reopen historical CSV inputs."""
    transport_snapshot_table_schema(table_name)
    validate_file_record(metadata_record, "transport snapshot metadata")
    with guarded_input_records([metadata_record]):
        document = json.loads(Path(metadata_record["path"]).read_text(encoding="utf-8-sig"))
        if (not isinstance(document, dict) or type(document.get("schema_version")) is not int
                or document["schema_version"] != 2 or document.get("role") != "actual_local_field_focus_diagnostics"):
            raise ValueError("unsupported current transport snapshot parent")
        product = document.get("full_transport_snapshots")
        if (not isinstance(product, dict) or type(product.get("schema_version")) is not int
                or product["schema_version"] not in (1, 2) or product.get("role") != "ip_prism_transport_snapshots"
                or product.get("format") != TRANSPORT_SNAPSHOT_FORMAT
                or not isinstance(product.get("tables"), dict) or set(product["tables"]) != set(TRANSPORT_SNAPSHOT_FIELDS)):
            raise ValueError("transport snapshot declaration differs")
        if product.get("display_zoom_centers_table") != "display_zoom_centers.parquet":
            raise ValueError("transport zoom table identity differs")
        status_fields = [name for name,_,_ in TRANSPORT_SNAPSHOT_FIELDS["transport_time_counts"]
                         if name not in {"case_id","snapshot_index","t_us","mother_count","input_count"}]
        if (not isinstance(product.get("status_definitions"), dict)
                or set(product["status_definitions"]) != set(status_fields)
                or any(not isinstance(value,str) or not value for value in product["status_definitions"].values())):
            raise ValueError("transport lifecycle vocabulary differs")
        parent = Path(metadata_record["path"]).resolve().parent
        portable = product["schema_version"] == 2
        for name, record in product["tables"].items():
            validate_file_record(record, "transport snapshot table")
            member = name + ".parquet"
            if portable:
                correct_path = record["path"] == member
            else:
                original = Path(record["path"])
                correct_path = original.is_absolute() and original.resolve() == parent / member
            if (not correct_path or record.get("table_name") != name
                    or record.get("format") != TRANSPORT_SNAPSHOT_FORMAT
                    or type(record.get("rows")) is not int or record["rows"] < 0):
                raise ValueError("transport snapshot member differs")
        sources = product.get("source_code")
        if not isinstance(sources, list) or not sources:
            raise ValueError("transport snapshot source records missing")
        for source in sources:
            validate_file_record(source, "transport snapshot code")
        times = product.get("times_us")
        if (not isinstance(times, list) or not times or any(isinstance(t, bool) or not isinstance(t, Real) or not math.isfinite(t) for t in times)
                or any(a >= b for a,b in zip(times,times[1:]))):
            raise ValueError("transport snapshot clocks differ")
        if document.get("transport_snapshot_times_us") != times:
            raise ValueError("transport parent/snapshot clocks differ")
        anchors=product.get("exit_anchor_times_us")
        if not isinstance(anchors,list) or any(t not in times for t in anchors):
            raise ValueError("transport exit anchor clocks differ")
        counts = document.get("case_counts")
        if not isinstance(counts, list) or not counts:
            raise ValueError("transport snapshot case counts missing")
        cases = {}
        for case in counts:
            if (not isinstance(case, dict) or not isinstance(case.get("case_id"), str) or not case["case_id"]
                    or case["case_id"] in cases or type(case.get("mother_count")) is not int or case["mother_count"] < 0
                    or type(case.get("source_count")) is not int or not 0 <= case["source_count"] <= case["mother_count"]):
                raise ValueError("transport snapshot case identity/count differs")
            cases[case["case_id"]] = case
        record = product["tables"][table_name]
        if portable:
            path = owned_portable_file(parent, record["path"], label="transport snapshot member")
            record = dict(record, path=str(path))
        with guarded_input_records([record]):
            table = pq.read_table(record["path"])
            _validate_transport_snapshot_table(table, table_name)
            if table.num_rows != record["rows"]:
                raise ValueError("transport snapshot row count differs")
            seen = set()
            ids = {}
            status_fields = [name for name,_,_ in TRANSPORT_SNAPSHOT_FIELDS["transport_time_counts"]
                             if name not in {"case_id","snapshot_index","t_us","mother_count","input_count"}]
            for row in (row for batch in table.to_batches(max_chunksize=4096) for row in batch.to_pylist()):
                case = cases.get(row["case_id"]);index=row["snapshot_index"]
                if case is None or not 0 <= index < len(times) or row["t_us"] != times[index]:
                    raise ValueError("transport snapshot foreign case/clock")
                key=(row["case_id"],index,row["particle_id"]) if table_name=="transport_time_census" else (row["case_id"],index)
                if key in seen:raise ValueError("duplicate transport snapshot identity")
                seen.add(key)
                if table_name in {"transport_time_census","transport_time_counts"} and (
                        row["mother_count"] != case["mother_count"] or row["input_count"] != case["source_count"]):
                    raise ValueError("transport snapshot source count differs")
                if table_name=="transport_time_census":
                    ids.setdefault((row["case_id"],index),set()).add(row["particle_id"])
                    quantities=[row[name] for name in PROJECT_TIMED_STATE_FIELDS[1:]]
                    if (row["status"] not in status_fields or
                            (row["status"]=="active" and any(value is None for value in quantities)) or
                            (row["status"]!="active" and any(value is not None for value in quantities))):
                        raise ValueError("transport snapshot status/state support differs")
                elif table_name=="transport_time_counts":
                    if any(row[name]<0 for name in status_fields) or sum(row[name] for name in status_fields)!=row["mother_count"]:
                        raise ValueError("transport snapshot lifecycle counts differ")
                else:
                    if (not 0<=row["active_count"]<=case["source_count"] or len(row["active_ids"])!=row["active_count"]
                            or len(set(row["active_ids"]))!=len(row["active_ids"]) or
                            any((row["active_count"]==0)!=(row["mean_"+a+"_mm"] is None) for a in "xyz")):
                        raise ValueError("transport display group/mean differs")
            if table_name=="transport_time_census":
                for identity,case in cases.items():
                    groups=[ids.get((identity,index),set()) for index in range(len(times))]
                    if any(len(group)!=case["mother_count"] or group!=groups[0] for group in groups):
                        raise ValueError("transport snapshot mother census incomplete")
            elif len(seen)!=len(cases)*len(times):
                raise ValueError("transport snapshot case/time grid incomplete")
            if table_name != "transport_time_census":
                census=read_transport_snapshot_table(metadata_record,"transport_time_census")
                counts_by_snapshot = {}
                active_ids_by_snapshot = {}
                for batch in census.select(["case_id", "snapshot_index", "particle_id", "status"]).to_batches(max_chunksize=4096):
                    for state in batch.to_pylist():
                        key = (state["case_id"], state["snapshot_index"])
                        if table_name == "transport_time_counts":
                            counts_by_snapshot.setdefault(key, Counter())[state["status"]] += 1
                        elif state["status"] == "active":
                            active_ids_by_snapshot.setdefault(key, []).append(state["particle_id"])
                for row in (row for batch in table.to_batches(max_chunksize=4096) for row in batch.to_pylist()):
                    key = (row["case_id"], row["snapshot_index"])
                    if table_name=="transport_time_counts":
                        status_counts = counts_by_snapshot.get(key, {})
                        if any(row[name] != status_counts.get(name, 0) for name in status_fields):
                            raise ValueError("transport counts disagree with canonical census")
                    elif row["active_ids"] != active_ids_by_snapshot.get(key, []):
                        raise ValueError("display group differs from supported canonical IDs")
            return table
