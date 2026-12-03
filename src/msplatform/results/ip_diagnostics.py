"""Typed recorded IP diagnostic populations; historical CSV is decoded separately."""
from __future__ import annotations

from collections.abc import Mapping
from contextlib import contextmanager
import hashlib
import json
import math
from numbers import Real
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record

KIND = "ip_diagnostics"
TABLES = ("snapshots", "census")
VALUES = ("x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
SNAPSHOTS = ("snapshot", "particle_id", "t_us", "status", "reason", "electrode_id",
             "bracket_start_us", "bracket_end_us", "bracket_gap_us", *VALUES, "kinetic_energy_ev")
_STATES = ("alive", "extracted", "lost", "notborn", "unknown")
_STRINGS = {"snapshot", "status", "reason", "electrode_id", "sigma_axis", "width_weighting"}
_INTS = {"particle_id", "source_count", "lp_alive_count", "census_schema_version", "width_ddof", *_STATES, "not_admitted"}


def _id_sha(ids):
    return hashlib.sha256(json.dumps(sorted(ids), separators=(",", ":")).encode()).hexdigest().upper()


def _columns(name, context):
    if name == "snapshots":
        return SNAPSHOTS
    states = tuple("not_admitted" if state == "notborn" and context["admitted"] else state for state in _STATES)
    return ("t_us", "source_count", *states, "sigma_slow_mm", "sigma_axis", "lp_alive_count", "lp_sigma_slow_mm",
            "census_schema_version", "source_weight_sum", "width_weighting", "width_ddof",
            *(state+"_weight_sum" for state in states),
            *(("sigma_x_mm", "lp_sigma_x_mm") if context["local_axes"] else ()))


def _schema(name, context):
    fields = [pa.field(key, pa.string() if key in _STRINGS else pa.int64() if key in _INTS else pa.float64())
              for key in _columns(name, context)]
    units = {key: "mm/us" if key.endswith("mm_us") else "us" if key.endswith("_us") else
             "mm" if key.endswith("_mm") else "eV" if key.endswith("_ev") else "1" for key in _columns(name, context)}
    metadata = dict(schema_version=1, kind=KIND, table=name, units=units, context=context,
        selection={"snapshots": "all source IDs at each frozen snapshot; missing states stay null",
                   "census": "full source population at recorded diagnostic evolution times; equal-ID widths"}[name],
        missing_policy="null means unavailable; no fabricated state or empty-cohort moment",
        time_basis="instrument_absolute_us")
    return pa.schema(fields, metadata={b"msplatform": json.dumps(metadata, sort_keys=True, allow_nan=False).encode()})


def _context(context):
    if (not isinstance(context, dict) or set(context) != {"source_count", "source_ids_sha256", "snapshots", "frame", "clock", "admitted", "local_axes"}
            or type(context["source_count"]) is not int or not 0 < context["source_count"] <= 2**63-1
            or type(context["admitted"]) is not bool or type(context["local_axes"]) is not bool
            or not isinstance(context["source_ids_sha256"], str) or len(context["source_ids_sha256"]) != 64
            or any(c not in "0123456789ABCDEF" for c in context["source_ids_sha256"])
            or not isinstance(context["snapshots"], list) or not context["snapshots"]
            or not isinstance(context["frame"], dict) or not isinstance(context["clock"], dict)):
        raise ValueError("IP diagnostic population/frame/clock context differs")
    labels = set()
    for pair in context["snapshots"]:
        if (not isinstance(pair, list) or len(pair) != 2 or not isinstance(pair[0], str) or not pair[0]
                or pair[0] in labels or isinstance(pair[1], bool) or not isinstance(pair[1], Real) or not math.isfinite(pair[1])):
            raise ValueError("IP diagnostic snapshot selection differs")
        labels.add(pair[0])
    json.dumps(context, allow_nan=False)


def _validate(name, rows, context, seen, groups):
    columns = set(_columns(name, context))
    times = dict(context["snapshots"])
    for row in rows:
        if set(row) != columns:
            raise ValueError("IP diagnostic table columns differ")
        for key, value in row.items():
            if value is None:
                if key in {"particle_id", "t_us", "snapshot", "status", "reason", "electrode_id", "source_count"}:
                    raise ValueError("IP diagnostic identity must not be null")
                continue
            valid = isinstance(value, str) if key in _STRINGS else (
                type(value) is int and 0 <= value <= 2**63-1 if key in _INTS else
                isinstance(value, Real) and not isinstance(value, bool) and math.isfinite(value))
            if not valid or (key == "particle_id" and value <= 0):
                raise ValueError("IP diagnostic scalar type/range differs: " + key)
        identity = (row["snapshot"], row["particle_id"]) if name == "snapshots" else row["t_us"]
        if identity in seen:
            raise ValueError("IP diagnostic duplicate population identity")
        seen.add(identity)
        if name == "snapshots":
            if row["snapshot"] not in times or row["t_us"] != times[row["snapshot"]] or row["status"] not in {*_STATES, "not_admitted"}:
                raise ValueError("IP diagnostic snapshot time/status differs")
            groups.setdefault(row["snapshot"], set()).add(row["particle_id"])
        elif name == "census" and row["source_count"] != context["source_count"]:
            raise ValueError("IP diagnostic census population differs")
        if name == "census":
            states = tuple("not_admitted" if state == "notborn" and context["admitted"] else state for state in _STATES)
            if any(row[state] is None for state in states) or sum(row[state] for state in states) != context["source_count"]:
                raise ValueError("IP diagnostic census categories do not partition the source")


def _complete(name, context, groups):
    if name == "snapshots":
        if (set(groups) != {label for label, _ in context["snapshots"]}
                or any(len(ids) != context["source_count"] or _id_sha(ids) != context["source_ids_sha256"] for ids in groups.values())):
            raise ValueError("IP diagnostic full snapshot population differs")


def write_diagnostic_tables(output: Path, tables: Mapping, data: dict) -> tuple[dict, dict]:
    """Write snapshot states and the evolution census once, without a CSV mirror."""
    ids = sorted(data["sources"])
    context = dict(source_count=len(ids), source_ids_sha256=_id_sha(ids), snapshots=[list(pair) for pair in data["snapshots"]],
        frame=data["config"].get("coordinate_transform", {"frame_id": data["config"]["baseline"]["clock"]["frame_id"]}),
        clock=data["config"]["baseline"]["clock"], admitted="injected_source" in data["config"], local_axes="coordinate_transform" not in data["config"])
    _context(context)
    if set(tables) != set(TABLES):
        raise ValueError("both IP diagnostic populations required")
    if any((output/("diagnostic_"+name+".csv")).exists() for name in (*TABLES, "losses")):
        raise FileExistsError("current diagnostics require fresh output, not historical CSV migration in place")
    refs = {}
    for name in TABLES:
        rows = [{key: str(value) if key == "electrode_id" else value for key, value in row.items()} for row in tables[name]]
        seen, groups = set(), {}
        _validate(name, rows, context, seen, groups)
        _complete(name, context, groups)
        path = output/("diagnostic_"+name+".parquet")
        if path.exists():
            raise FileExistsError("IP diagnostics require a fresh typed population")
        pq.write_table(pa.Table.from_pylist(rows, schema=_schema(name, context)), path, compression="zstd")
        refs[name] = dict(schema_version=1, kind=KIND, table=name, row_count=len(rows),
            file=file_record(path, "required_evidence", recorded_path=path.name))
    return refs, context


@contextmanager
def open_ip_diagnostic_table(reference: Mapping, table: str, *, batch_size: int):
    """Hold summary and exact selected table while validating bounded batches."""
    if table not in TABLES or type(batch_size) is not int or batch_size <= 0:
        raise ValueError("IP diagnostic named table/positive batch size required")
    record = validate_file_record(reference, "IP diagnostics summary")
    path = Path(record["path"]).resolve(strict=True)
    with guarded_input_records([record]):
        summary = json.loads(path.read_text(encoding="utf-8"))
        if (not isinstance(summary, dict) or type(summary.get("schema_version")) is not int or summary["schema_version"] != 2
                or summary.get("role") != "ion_processor_diagnostics_summary" or summary.get("kind") != KIND
                or not isinstance(summary.get("tables"), dict) or set(summary["tables"]) != set(TABLES)):
            raise ValueError("unsupported current IP diagnostics result")
        context = summary["table_context"]
        _context(context)
        if type(summary.get("source_particle_count")) is not int or summary["source_particle_count"] != context["source_count"]:
            raise ValueError("IP diagnostic summary population differs")
        ref = summary["tables"][table]
        if (not isinstance(ref, dict) or set(ref) != {"schema_version", "kind", "table", "row_count", "file"}
                or type(ref["schema_version"]) is not int or ref["schema_version"] != 1 or ref["kind"] != KIND or ref["table"] != table
                or type(ref["row_count"]) is not int or ref["row_count"] < 0):
            raise ValueError("IP diagnostic table reference differs")
        selected = validate_file_record(ref["file"], "IP diagnostic table")
        if selected["path"] != "diagnostic_"+table+".parquet":
            raise ValueError("IP diagnostic table path differs")
        target = (path.parent/selected["path"]).resolve(strict=True)
        if target.parent != path.parent:
            raise ValueError("IP diagnostic table escapes its summary")
        selected = dict(selected, path=str(target))
        with guarded_input_records([selected]), pq.ParquetFile(target) as source:
            expected = _schema(table, context)
            if not source.schema_arrow.equals(expected, check_metadata=True) or source.metadata.num_rows != ref["row_count"]:
                raise ValueError("IP diagnostic schema/metadata/count differs")
            def validated():
                seen, groups, count = set(), {}, 0
                for batch in source.iter_batches(batch_size=batch_size):
                    _validate(table, batch.to_pylist(), context, seen, groups)
                    count += batch.num_rows
                    yield batch
                if count != ref["row_count"]:
                    raise ValueError("IP diagnostic streamed row count differs")
                _complete(table, context, groups)
            batches = validated()
            try:
                yield expected, batches
                for _ in batches:
                    pass
            finally:
                batches.close()


def read_ip_diagnostic_table(reference: Mapping, table: str) -> pa.Table:
    """Explicit small-table convenience using the same streamed contract."""
    with open_ip_diagnostic_table(reference, table, batch_size=65536) as (schema, batches):
        return pa.Table.from_batches(batches, schema=schema)
