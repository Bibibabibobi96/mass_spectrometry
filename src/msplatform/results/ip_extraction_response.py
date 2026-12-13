"""Typed populations for the recorded IP length/voltage response."""
from __future__ import annotations

from contextlib import contextmanager
import json
import math
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import (file_record, guarded_input_records,
                                           require_successful_store_run, validate_file_record)
from msplatform.results.ip_geometry_comparison import PARTICLES, INTERVALS, PLANES, STATISTICS, _units

KIND = "ip_extraction_response"
_BASE_STATISTICS = STATISTICS[:STATISTICS.index("sigma_y_mm")]
_STATE = "t_us x_mm y_mm z_mm vx_mm_us vy_mm_us vz_mm_us Ex_eV Ez_eV total_energy_eV theta_x_deg theta_y_deg".split()
COLUMNS = dict(
    stage_particles=PARTICLES, stage_statistics=_BASE_STATISTICS, stage_variance_budget=INTERVALS,
    factorial_effects="cohort stage metric long_low long_high short_low short_high length_main_effect lift_main_effect length_at_low length_at_high lift_at_long lift_at_short interaction".split(),
    stage_particle_velocity_changes="case particle_id from_stage to_stage own_extracted_id common_extracted_id vx_before_m_s vx_after_m_s delta_vx_m_s".split(),
    pre_exit_velocity_variance_decomposition="case cohort count variance_pre_m2_s2 variance_exit_m2_s2 variance_delta_m2_s2 twice_cov_pre_delta_m2_s2 residual_m2_s2".split(),
    pre_exit_angle_correlations="case cohort count upstream_stage upstream_field downstream_stage downstream_field pearson_r".split(),
    particle_differences=[*"case reference_case stage particle_id reference_status status common_exit_id".split(), *("delta_"+key for key in _STATE)],
    loss_comparison="case particle_id reason t_us x_mm y_mm z_mm vx_mm_us vy_mm_us vz_mm_us source_events".split(),
    spatial_plane_particles=PLANES, spatial_plane_statistics=_BASE_STATISTICS)
_STRINGS = set("case reference_case stage cohort from_stage to_stage status reference_status reason terminal_reason method metric upstream_stage upstream_field downstream_stage downstream_field source_events".split())
_BOOLS = {"own_extracted_id", "common_extracted_id", "common_exit_id"}
_INTS = set("particle_id count source_count cohort_count observed_count alive_count extracted_count lost_count notborn_count unknown_count angle_x_count angle_y_count lower_sample_line upper_sample_line".split())


def _schema(table, context):
    units = {name: _units(name.removeprefix("delta_")) for name in COLUMNS[table]}
    if table == "factorial_effects":
        units.update({name: "unit of the named metric" for name in COLUMNS[table] if name not in _STRINGS})
    metadata = dict(schema_version=1, kind=KIND, table=table, context=context,
                    units=units,
                    metric_units={name: _units(name) for name in _BASE_STATISTICS if name not in _STRINGS | _INTS},
                    missing_policy="null means unavailable; no invented state or empty-cohort moment")
    return pa.schema([pa.field(name, pa.string() if name in _STRINGS else pa.bool_() if name in _BOOLS
                              else pa.int64() if name in _INTS else pa.float64()) for name in COLUMNS[table]],
                     metadata={b"msplatform": json.dumps(metadata, sort_keys=True).encode()})


def _validate(table, rows, context):
    labels = {case["label"] for case in context["cases"]}
    for row in rows:
        if set(row) != set(COLUMNS[table]) or ("case" in row and row["case"] not in labels):
            raise ValueError("extraction response table columns or case identity differ")
        for name, value in row.items():
            if value is None:
                continue
            valid = (isinstance(value, str) if name in _STRINGS else type(value) is bool if name in _BOOLS
                     else type(value) is int and 0 <= value <= 2**63-1 if name in _INTS
                     else not isinstance(value, bool) and isinstance(value, (int, float)) and math.isfinite(value))
            if not valid:
                raise ValueError("extraction response table value differs: " + name)


def write_extraction_response_tables(run, tables, context):
    if set(tables) != set(COLUMNS):
        raise ValueError("extraction response requires every named population")
    directory = Path(run)/"results/extraction_response"
    directory.mkdir(parents=True, exist_ok=True)
    refs = {}
    for name, rows in tables.items():
        _validate(name, rows, context)
        path = directory/(name+".parquet")
        if path.exists():
            raise FileExistsError("fresh extraction response table required")
        pq.write_table(pa.Table.from_pylist(rows, schema=_schema(name, context)), path, compression="zstd")
        refs[name] = dict(schema_version=1, kind=KIND, table=name, row_count=len(rows),
                          file=file_record(path, "required_evidence", recorded_path=path.relative_to(run).as_posix()))
    return refs


@contextmanager
def open_extraction_response_table(reference, table, *, batch_size, store_run_id):
    """Read an exact table from the caller-admitted Store publication."""
    if table not in COLUMNS or type(batch_size) is not int or batch_size <= 0:
        raise ValueError("unknown extraction response table or invalid batch size")
    record = validate_file_record(reference, "extraction response summary")
    path = Path(record["path"]).resolve(strict=True)
    if path.name != "summary.json":
        raise ValueError("extraction response summary filename differs")
    publication = path.parent/"run_manifest.json"
    with guarded_input_records([record, file_record(publication)]):
        manifest = json.loads(publication.read_text(encoding="utf-8"))
        def bound(relative, selected):
            seal = manifest.get("files", {}).get(relative)
            if not isinstance(seal, dict) or seal.get("bytes") != selected["bytes"] or str(seal.get("sha256")).upper() != selected["sha256"].upper():
                raise ValueError("extraction response reference differs from published identity")
        require_successful_store_run(manifest, store_run_id, label="extraction response")
        bound("summary.json", record)
        summary = json.loads(path.read_text(encoding="utf-8"))
        if summary.get("kind") != KIND or summary.get("schema_version") != 1 or set(summary.get("tables", {})) != set(COLUMNS):
            raise ValueError("unsupported extraction response result")
        ref = summary["tables"][table]
        selected = validate_file_record(ref["file"], "extraction response table")
        relative = "results/extraction_response/"+table+".parquet"
        if selected["path"] != relative or ref.get("kind") != KIND or ref.get("table") != table:
            raise ValueError("extraction response table path or identity differs")
        bound(relative, selected)
        target = (path.parent/relative).resolve(strict=True)
        if not target.is_relative_to(path.parent):
            raise ValueError("extraction response table escapes publication")
        with guarded_input_records([dict(selected, path=str(target))]), pq.ParquetFile(target) as data:
            schema = _schema(table, summary["table_context"])
            if data.schema_arrow != schema or data.schema_arrow.metadata != schema.metadata or data.metadata.num_rows != ref["row_count"]:
                raise ValueError("extraction response typed schema or population differs")
            def validated():
                for batch in data.iter_batches(batch_size=batch_size):
                    _validate(table, batch.to_pylist(), summary["table_context"])
                    yield batch
            batches = validated()
            try:
                yield schema, batches
                for _ in batches:
                    pass
            finally:
                batches.close()
