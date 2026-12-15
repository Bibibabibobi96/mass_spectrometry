"""Distinct recorded exit-plane and simultaneous IP packet tables."""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
import json
import math
from numbers import Real
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record

KIND = "ip_post_extraction"
TABLES = ("plane_states", "common_time_states")
VALUES = ("x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
_COLUMNS = dict(plane_states=("particle_id", "t_us", *VALUES, "Ex_eV", "Ey_eV", "Ez_eV", "Etotal_eV"),
    common_time_states=("particle_id", "t_us", *VALUES, "bracket_start_us", "bracket_end_us", "bracket_gap_us", "upper_is_acceptance"))


def _context(value):
    fields = {"source_ids", "extracted_ids", "frame", "clock", "packet_time_us", "packet_status", "time_selection", "max_bracket_us"}
    if not isinstance(value, dict) or set(value) != fields:
        raise ValueError("IP post-extraction table context differs")
    for key in ("source_ids", "extracted_ids"):
        ids = value[key]
        if (not isinstance(ids, list) or any(type(pid) is not int or not 0 < pid <= 2**63-1 for pid in ids)
                or ids != sorted(set(ids))):
            raise ValueError("IP post-extraction cohort identity differs")
    if not (extracted := set(value["extracted_ids"])).issubset(value["source_ids"]):
        raise ValueError("IP extracted cohort exceeds its actual source")
    if (any(value[key] is not None and not isinstance(value[key], dict) for key in ("frame", "clock"))
            or not isinstance(value["packet_status"], str) or not value["packet_status"]
            or not isinstance(value["time_selection"], dict)):
        raise ValueError("IP post-extraction frame/clock/selection differs")
    for key in ("packet_time_us", "max_bracket_us"):
        number = value[key]
        if (number is None and key == "max_bracket_us") or (number is not None and
                (isinstance(number, bool) or not isinstance(number, Real) or not math.isfinite(number))):
            raise ValueError("IP post-extraction observation time/bracket differs")
    if value["max_bracket_us"] <= 0 or (value["packet_status"] == "available" and value["packet_time_us"] is None):
        raise ValueError("IP post-extraction availability/bracket differs")
    if value["packet_status"] == "available":
        selection = value["time_selection"]
        if (not value["extracted_ids"] or set(selection) != {"algorithm", "first_arrival_us", "measured_record_interval_us", "common_support_start_us", "first_arrival_margin_us"}
                or selection["algorithm"] != "first_arrival_minus_half_measured_record_interval_v1"
                or any(isinstance(number, bool) or not isinstance(number, Real) or not math.isfinite(number)
                       for key, number in selection.items() if key != "algorithm")):
            raise ValueError("IP post-extraction automatic time selection differs")
    json.dumps(value, allow_nan=False)
    return extracted


def _schema(name, context):
    fields = [pa.field(key, pa.int64() if key == "particle_id" else pa.bool_() if key == "upper_is_acceptance" else pa.float64())
              for key in _COLUMNS[name]]
    metadata = dict(schema_version=1, kind=KIND, table=name, context=context,
        units={key: "mm/us" if key.endswith("mm_us") else "us" if key.endswith("_us") else
               "mm" if key.endswith("_mm") else "eV" if key.endswith("_eV") else "1" for key in _COLUMNS[name]},
        time_basis="instrument_absolute_us", missing_policy="unavailable packet is an empty typed table; no extrapolated or fabricated states",
        selection="individual recorded z=0 acceptance crossings; different arrival times" if name == "plane_states" else
                  "same extracted cohort at automatically selected pre-first-arrival time; bounded recorded brackets")
    return pa.schema(fields, metadata={b"msplatform":json.dumps(metadata, sort_keys=True, allow_nan=False).encode()})


def _validate(name, rows, context, seen, extracted):
    for row in rows:
        if set(row) != set(_COLUMNS[name]):
            raise ValueError("IP post-extraction table columns differ")
        for key, value in row.items():
            valid = (type(value) is int and 0 < value <= 2**63-1 if key == "particle_id" else
                     type(value) is bool if key == "upper_is_acceptance" else
                     isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value))
            if not valid:
                raise ValueError("IP post-extraction scalar type/range differs: " + key)
        pid = row["particle_id"]
        if pid not in extracted or pid in seen:
            raise ValueError("IP post-extraction duplicate/foreign extracted ID")
        seen.add(pid)
        if name == "plane_states":
            if abs(row["z_mm"]) >= 1e-10 or row["vz_mm_us"] >= 0 or any(row[key] < 0 for key in ("Ex_eV", "Ey_eV", "Ez_eV", "Etotal_eV")):
                raise ValueError("IP post-extraction recorded acceptance surface/energy differs")
        elif (row["t_us"] != context["packet_time_us"] or context["packet_status"] != "available"
                or not row["bracket_start_us"] < row["t_us"] <= row["bracket_end_us"]
                or not 0 < row["bracket_gap_us"] <= context["max_bracket_us"]+1e-12
                or row["bracket_gap_us"] != row["bracket_end_us"]-row["bracket_start_us"]):
            raise ValueError("IP post-extraction simultaneous time/bracket differs")


def _complete(name, context, seen, extracted):
    expected = extracted if name == "plane_states" or context["packet_status"] == "available" else set()
    if seen != expected:
        raise ValueError("IP post-extraction table omits its selected cohort")


def write_post_extraction_tables(output: Path, *, plane_states, common_time_states, config, contract, sources, extracted, statistics) -> tuple[dict, dict]:
    """Write the two scientifically distinct original row arrays once."""
    context = dict(source_ids=sorted(sources), extracted_ids=sorted(extracted), frame=config.get("coordinate_transform"),
        clock=config["baseline"].get("clock"), packet_time_us=statistics.get("packet_time_us"), packet_status=statistics["packet_status"],
        time_selection=statistics.get("time_selection", {}), max_bracket_us=contract["max_extraction_bracket_us"])
    extracted_ids = _context(context)
    if any((output/("post_extraction_"+name+suffix)).exists() for name in TABLES for suffix in (".parquet", ".csv")):
        raise FileExistsError("IP post-extraction requires fresh tables; historical evidence is read-only")
    refs = {}
    for name, rows in (("plane_states", plane_states), ("common_time_states", common_time_states)):
        seen = set()
        _validate(name, rows, context, seen, extracted_ids)
        _complete(name, context, seen, extracted_ids)
        path = output/("post_extraction_"+name+".parquet")
        pq.write_table(pa.Table.from_pylist(rows, schema=_schema(name, context)), path, compression="zstd")
        refs[name] = dict(schema_version=1, kind=KIND, table=name, row_count=len(rows),
            file=file_record(path, "required_evidence", recorded_path=path.name))
    return refs, context


@contextmanager
def open_ip_post_extraction_table(reference: Mapping, table: str, *, batch_size: int):
    """Hold the explicit statistics reference and validate bounded typed batches."""
    if table not in TABLES or type(batch_size) is not int or batch_size <= 0:
        raise ValueError("IP post-extraction named table and positive batch size required")
    record = validate_file_record(reference, "IP post-extraction statistics")
    path = Path(record["path"]).resolve(strict=True)
    with guarded_input_records([record]):
        stats = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(stats, dict) or type(stats.get("schema_version")) is not int or stats["schema_version"] != 2
                or stats.get("kind") != KIND or not isinstance(stats.get("tables"), dict) or set(stats["tables"]) != set(TABLES)):
            raise ValueError("unsupported current IP post-extraction result")
        context = stats["table_context"]
        extracted_ids = _context(context)
        if (type(stats.get("source_count")) is not int or stats["source_count"] != len(context["source_ids"])
                or type(stats.get("extracted_count")) is not int or stats["extracted_count"] != len(context["extracted_ids"])
                or isinstance(stats.get("packet_time_us"), bool)
                or stats.get("packet_status") != context["packet_status"] or stats.get("packet_time_us") != context["packet_time_us"]
                or stats.get("time_selection", {}) != context["time_selection"]):
            raise ValueError("IP post-extraction statistics selection differs")
        ref = stats["tables"][table]
        if (not isinstance(ref, dict) or set(ref) != {"schema_version", "kind", "table", "row_count", "file"}
                or type(ref["schema_version"]) is not int or ref["schema_version"] != 1 or ref["kind"] != KIND or ref["table"] != table
                or type(ref["row_count"]) is not int or ref["row_count"] < 0):
            raise ValueError("IP post-extraction table reference differs")
        selected = validate_file_record(ref["file"], "IP post-extraction table")
        if selected["path"] != "post_extraction_"+table+".parquet":
            raise ValueError("IP post-extraction table path differs")
        target = (path.parent/selected["path"]).resolve(strict=True)
        if target.parent != path.parent:
            raise ValueError("IP post-extraction table escapes its report")
        selected = dict(selected, path=str(target))
        with guarded_input_records([selected]), pq.ParquetFile(target) as source:
            schema = _schema(table, context)
            if not source.schema_arrow.equals(schema, check_metadata=True) or source.metadata.num_rows != ref["row_count"]:
                raise ValueError("IP post-extraction schema/metadata/count differs")
            def validated():
                seen = set()
                for batch in source.iter_batches(batch_size=batch_size):
                    _validate(table, batch.to_pylist(), context, seen, extracted_ids)
                    yield batch
                _complete(table, context, seen, extracted_ids)
            batches = validated()
            try:
                yield schema, batches
                for _ in batches:
                    pass
            finally:
                batches.close()


def read_ip_post_extraction_table(reference: Mapping, table: str) -> pa.Table:
    """Explicit small packet convenience through the same streaming contract."""
    with open_ip_post_extraction_table(reference, table, batch_size=65536) as (schema, batches):
        return pa.Table.from_batches(batches, schema=schema)
