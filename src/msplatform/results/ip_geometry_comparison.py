"""One named typed table per recorded IP geometry comparison population."""
from __future__ import annotations

import json
import math
from contextlib import contextmanager
from numbers import Real
from pathlib import Path
from collections.abc import Mapping

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record

KIND = "ip_geometry_comparison"
TABLES = ("stage_particles", "stage_statistics", "stage_variance_budget", "plane_particles",
          "plane_statistics", "mother_census", "all_losses")
PARTICLES = "case stage particle_id status reason t_us x_mm y_mm z_mm vx_mm_us vy_mm_us vz_mm_us Ex_eV Ez_eV total_energy_eV theta_x_deg theta_y_deg".split()
PLANES = "case stage plane_z_mm particle_id status reason terminal_reason t_us x_mm y_mm z_mm vx_mm_us vy_mm_us vz_mm_us bracket_start_us bracket_end_us bracket_gap_us lower_sample_line upper_sample_line interpolation_alpha method time_after_pulse_us Ex_eV Ez_eV total_energy_eV theta_x_deg theta_y_deg".split()
STATISTICS = "case cohort stage source_count cohort_count observed_count lp_length_mm lift_v alive_count extracted_count lost_count notborn_count unknown_count sigma_x_mm sigma_vx_m_s mean_Ex_eV cov_x_vx_mm_m_s mean_total_energy_eV sigma_Ez_eV rms_emittance_x_vx_mm_m_s r_x_vx angle_x_count sigma_theta_x_deg angle_y_count sigma_theta_y_deg cov_x_theta_x_mm_mrad r_x_theta_x rms_emittance_x_theta_mm_mrad sigma_y_mm sigma_t_ns sigma_total_energy_eV cov_y_theta_y_mm_mrad rms_emittance_y_theta_mm_mrad".split()
INTERVALS = "case cohort from_stage to_stage count sigma_vx_before_m_s sigma_vx_after_m_s variance_change_m2_s2 twice_cov_before_delta_m2_s2 variance_delta_m2_s2 mean_delta_vx_m_s variance_identity_residual_m2_s2".split()
CENSUS = "case particle_id extracted reason t_us x_mm y_mm z_mm vx_mm_us vy_mm_us vz_mm_us source_events source_events_sha256 source_events_bytes raw_line_number raw_line_sha256 raw_terminal_line".split()
_COLUMNS = dict(stage_particles=PARTICLES, plane_particles=PLANES, stage_statistics=STATISTICS,
                plane_statistics=STATISTICS, stage_variance_budget=INTERVALS, mother_census=CENSUS, all_losses=CENSUS)
_STRINGS = set("case stage status reason terminal_reason cohort from_stage to_stage method source_events source_events_sha256 raw_line_sha256 raw_terminal_line".split())
_INTS = set("particle_id source_count cohort_count observed_count alive_count extracted_count lost_count notborn_count unknown_count angle_x_count angle_y_count count lower_sample_line upper_sample_line source_events_bytes raw_line_number".split())
_SELECTIONS = dict(stage_particles="all mothers at declared recorded stages, including unavailable/lost states",
    plane_particles="all mothers at bounded first negative-z crossing; z=0 measured events; missing stays null",
    stage_statistics="all_available_alive/own_extracted_ids/common_extracted_ids population moments",
    plane_statistics="crossing ensembles at declared planes; same three explicit cohorts",
    stage_variance_budget="same-ID alive interval variance identity",
    mother_census="all source mothers, exact original raw terminal line evidence",
    all_losses="non-extracted source mothers, exact subset of mother_census; no asserted wall cause")


def _type(name):
    return pa.string() if name in _STRINGS else pa.int64() if name in _INTS else pa.bool_() if name == "extracted" else pa.float64()


def _units(name):
    if name.endswith("mm_m_s"):
        return "mm*m/s"
    if name.endswith("mm_mrad"):
        return "mm*mrad"
    if name.endswith("m2_s2"):
        return "m^2/s^2"
    if name.endswith("mm_us"):
        return "mm/us"
    for suffix, unit in (("_mm", "mm"), ("_m_s", "m/s"), ("_us", "us"), ("_ns", "ns"),
                         ("_eV", "eV"), ("_deg", "degree"), ("_v", "V"), ("_bytes", "byte")):
        if name.endswith(suffix):
            return unit
    return "1"


def _metadata(table, context):
    return dict(schema_version=1, kind=KIND, table=table, columns=_COLUMNS[table],
                units={name: _units(name) for name in _COLUMNS[table]}, selection=_SELECTIONS[table],
                missing_policy="null means unavailable; no fabricated state or empty-cohort moment", context=context)


def _context(value):
    if not isinstance(value, dict) or set(value) != {"cases", "reference_case_id", "mother_count", "frame", "clock"}:
        raise ValueError("IP geometry table context fields differ")
    if type(value["mother_count"]) is not int or not 0 < value["mother_count"] <= 2**63-1 or not isinstance(value["cases"], list) or not value["cases"]:
        raise ValueError("IP geometry mother population differs")
    labels, ids = set(), set()
    for case in value["cases"]:
        if (not isinstance(case, dict) or set(case) != {"case_id", "label", "source_count", "source_manifest"}
                or not isinstance(case["case_id"], str) or not case["case_id"] or case["case_id"] in ids
                or not isinstance(case["label"], str) or not case["label"] or case["label"] in labels
                or type(case["source_count"]) is not int or case["source_count"] != value["mother_count"]):
            raise ValueError("IP geometry source identity/count differs")
        validate_file_record(case["source_manifest"], "IP geometry original source manifest")
        ids.add(case["case_id"]); labels.add(case["label"])
    if value["reference_case_id"] not in ids or not isinstance(value["frame"], dict) or not isinstance(value["clock"], dict):
        raise ValueError("IP geometry frame/clock/reference differs")
    json.dumps(value, allow_nan=False)
    return labels


def _validate_rows(table, rows, context, *, seen=None):
    labels = _context(context)
    if seen is None:
        seen = set()
    for row in rows:
        if set(row) != set(_COLUMNS[table]) or row["case"] not in labels:
            raise ValueError("IP geometry table columns/case differ")
        for name, value in row.items():
            if value is None:
                if name in {"case", "stage", "particle_id", "cohort", "count", "extracted", "source_count", "cohort_count", "observed_count"}:
                    raise ValueError("IP geometry table identity/population must not be null")
                continue
            if name in _STRINGS:
                valid = isinstance(value, str)
            elif name in _INTS:
                valid = type(value) is int and 0 <= value <= 2**63-1 and (name != "particle_id" or value > 0)
            elif name == "extracted":
                valid = type(value) is bool
            else:
                valid = isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value)
            if not valid:
                raise ValueError("IP geometry table value type/range differs: " + name)
        keys = ("case", "stage", "particle_id") if table.endswith("particles") else ("case", "particle_id") if table in {"mother_census", "all_losses"} else ("case", "cohort", "from_stage", "to_stage") if table == "stage_variance_budget" else ("case", "cohort", "stage")
        key = tuple(row[name] for name in keys)
        if key in seen:
            raise ValueError("IP geometry table duplicate scientific identity")
        seen.add(key)
        if "particle_id" in row and row["particle_id"] > context["mother_count"]:
            raise ValueError("IP geometry particle outside selected mother cohort")
        if table == "all_losses" and row["extracted"] is not False:
            raise ValueError("IP geometry losses must retain non-extracted mothers")


def write_geometry_tables(run: Path, tables: Mapping, context: dict) -> dict:
    """Publish the seven genuine populations, with fixed schemas even when empty."""
    if set(tables) != set(TABLES):
        raise ValueError("IP geometry requires all seven named tables")
    _context(context)
    mothers = {(row["case"], row["particle_id"]): row for row in tables["mother_census"]}
    if any(len({pid for label, pid in mothers if label == case["label"]}) != context["mother_count"]
           for case in context["cases"]):
        raise ValueError("IP geometry mother census coverage differs")
    if tables["all_losses"] != [row for row in tables["mother_census"] if not row["extracted"]]:
        raise ValueError("IP geometry loss subset differs from mother census")
    refs = {}
    for name in TABLES:
        rows = tables[name]
        if name in {"mother_census", "all_losses"}:
            # Native terminal evidence retains its exact original line separately.
            # Its engineering numeric CSV lexemes become the typed scalar values.
            rows = [{key: (None if value == "" else float(value))
                     if key not in _STRINGS | _INTS | {"extracted"} and isinstance(value, str)
                     else value for key, value in row.items()} for row in rows]
        _validate_rows(name, rows, context)
        metadata = _metadata(name, context)
        schema = pa.schema([pa.field(column, _type(column)) for column in _COLUMNS[name]],
                           metadata={b"msplatform": json.dumps(metadata, sort_keys=True).encode()})
        path = run/"results/geometry_comparison"/(name+".parquet")
        if path.exists():
            raise FileExistsError("fresh IP geometry table required")
        pq.write_table(pa.Table.from_pylist(rows, schema=schema), path, compression="zstd")
        refs[name] = dict(schema_version=1, kind=KIND, table=name, row_count=len(rows),
                          file=file_record(path, "required_evidence", recorded_path=path.relative_to(run).as_posix()))
    return refs


@contextmanager
def open_geometry_comparison_table(reference: Mapping, table: str, *, batch_size: int):
    """Hold one published table and stream validated batches, retaining compact IDs."""
    if type(batch_size) is not int or batch_size <= 0:
        raise ValueError("IP geometry batch size must be a positive integer")
    if table not in TABLES:
        raise ValueError("unknown IP geometry named table")
    record = validate_file_record(reference, "IP geometry summary reference")
    path = Path(record["path"]).resolve(strict=True)
    if path.name != "summary.json":
        raise ValueError("IP geometry summary filename differs")
    publication = path.parent/"run_manifest.json"
    publication_record = file_record(publication, "required_evidence")
    with guarded_input_records([record, publication_record]):
        manifest = json.loads(publication.read_text(encoding="utf-8"))
        if (type(manifest.get("schema_version")) is not int or manifest["schema_version"] != 1
                or manifest.get("run_id") != path.parent.name or not isinstance(manifest.get("files"), dict)):
            raise ValueError("IP geometry table requires its published Store run")
        def bound(relative, value):
            seal = manifest["files"].get(relative)
            if (not isinstance(seal, dict) or seal.get("bytes") != value["bytes"]
                    or str(seal.get("sha256")).upper() != value["sha256"].upper()):
                raise ValueError("IP geometry reference differs from published file identity")
        bound("summary.json", record)
        summary = json.loads(path.read_text(encoding="utf-8"))
        if (type(summary.get("schema_version")) is not int or summary["schema_version"] != 3
                or summary.get("role") != "ion_processor_geometry_comparison" or summary.get("kind") != KIND
                or set(summary.get("tables", {})) != set(TABLES)):
            raise ValueError("unsupported IP geometry current result")
        context = summary["table_context"]
        _context(context)
        counts = {case["label"]: case["source_count"] for case in context["cases"]}
        if (type(summary.get("mother_count")) is not int or summary["mother_count"] != context["mother_count"]
                or not isinstance(summary.get("source_counts"), dict)
                or any(type(value) is not int for value in summary["source_counts"].values())
                or summary["source_counts"] != counts):
            raise ValueError("IP geometry summary population differs from table context")
        ref = summary["tables"][table]
        if (not isinstance(ref, dict) or set(ref) != {"schema_version", "kind", "table", "row_count", "file"}
                or type(ref["schema_version"]) is not int or ref["schema_version"] != 1
                or ref["kind"] != KIND or ref["table"] != table
                or type(ref["row_count"]) is not int or ref["row_count"] < 0):
            raise ValueError("IP geometry table reference differs")
        selected = validate_file_record(ref["file"], "IP geometry table")
        relative = Path("results/geometry_comparison")/(table+".parquet")
        if Path(selected["path"]) != relative:
            raise ValueError("IP geometry table path differs")
        bound(relative.as_posix(), selected)
        target = (path.parent/relative).resolve(strict=True)
        if not target.is_relative_to(path.parent):
            raise ValueError("IP geometry table escapes published run")
        selected = dict(selected, path=str(target))
        with guarded_input_records([selected]), pq.ParquetFile(selected["path"]) as data:
            metadata = _metadata(table, context)
            schema = data.schema_arrow
            if schema.metadata != {b"msplatform": json.dumps(metadata, sort_keys=True).encode()}:
                raise ValueError("IP geometry typed metadata differs")
            expected = pa.schema([pa.field(name, _type(name)) for name in _COLUMNS[table]])
            if schema.remove_metadata() != expected or data.metadata.num_rows != ref["row_count"]:
                raise ValueError("IP geometry table schema/row count differs")
            def validated_batches():
                seen = set()
                count = 0
                for batch in data.iter_batches(batch_size=batch_size):
                    _validate_rows(table, batch.to_pylist(), context, seen=seen)
                    count += batch.num_rows
                    yield batch
                if count != ref["row_count"]:
                    raise ValueError("IP geometry streamed row count differs")
                if table == "mother_census" and count != context["mother_count"]*len(context["cases"]):
                    raise ValueError("IP geometry mother census coverage differs")
            batches = validated_batches()
            try:
                yield schema, batches
                # Exiting early must still validate the complete selected population.
                for _ in batches:
                    pass
            finally:
                batches.close()


def read_geometry_comparison_table(reference: Mapping, table: str) -> pa.Table:
    """Convenience read for explicit small populations; use open_* for large tables."""
    with open_geometry_comparison_table(reference, table, batch_size=65536) as (schema, batches):
        return pa.Table.from_batches(batches, schema=schema)
