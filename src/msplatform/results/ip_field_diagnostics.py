"""Typed projected IP native-field observations; the native CSV stays read-only wire."""

from contextlib import contextmanager
import json
import math
from pathlib import Path
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.io.manifest_records import file_record, validate_file_record, guarded_input_records
from msplatform.io.strict_json import load_json_object

KIND = "ip-field-samples"
TABLE = "project_samples"
NAME = "native_field_samples_project.parquet"
NUMERIC = ("t_us", "x_mm", "y_mm", "z_mm", "potential_v", "ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm")
STRINGS = ("stage_id", "section_id", "sample_kind")


def _schema(columns, frame):
    if (
        not isinstance(columns, list)
        or len(columns) != 12
        or any(not isinstance(key, str) for key in columns)
        or set(columns) != {*STRINGS, "electrode", *NUMERIC}
        or not isinstance(frame, str)
        or not frame
    ):
        raise ValueError("project field columns/frame differ")
    units = {
        key: (
            "us"
            if key == "t_us"
            else "mm"
            if key in ("x_mm", "y_mm", "z_mm")
            else "V"
            if key == "potential_v"
            else "V/mm"
            if key.endswith("v_per_mm")
            else "1"
        )
        for key in columns
    }
    metadata = dict(
        schema_version=1,
        kind=KIND,
        table=TABLE,
        frame_id=frame,
        units=units,
        missing_policy="all native recorded sample values are required and finite",
    )
    return pa.schema(
        [
            pa.field(
                key,
                pa.string() if key in STRINGS else pa.int64() if key == "electrode" else pa.float64(),
                nullable=False,
            )
            for key in columns
        ],
        metadata={b"msplatform": json.dumps(metadata, sort_keys=True).encode()},
    ), units


def _validate(rows, seen):
    for row in rows:
        if (
            any(not isinstance(row[key], str) or not row[key] for key in STRINGS)
            or type(row["electrode"]) is not int
            or row["electrode"] not in (0, 1)
            or any(
                isinstance(row[key], bool) or not isinstance(row[key], (int, float)) or not math.isfinite(row[key])
                for key in NUMERIC
            )
        ):
            raise ValueError("project field sample value differs")
        identity = tuple(row[key] for key in ("stage_id", "section_id", "sample_kind", "x_mm", "y_mm", "z_mm"))
        if identity in seen:
            raise ValueError("duplicate project field sample")
        seen.add(identity)


def write_project_field_samples(output: Path, rows: list[dict], frame: str) -> dict:
    """Publish the projected table once, retaining source column order and binary64 values."""
    if not rows:
        raise ValueError("empty native field samples")
    path = output / NAME
    if path.exists():
        raise FileExistsError(path)
    columns = list(rows[0])
    schema, units = _schema(columns, frame)
    _validate(rows, set())
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), path, compression="zstd")
    return dict(
        schema_version=1,
        kind=KIND,
        table=TABLE,
        row_count=len(rows),
        columns=columns,
        frame_id=frame,
        units=units,
        file=file_record(path, "required_evidence", recorded_path=NAME),
    )


@contextmanager
def open_project_field_samples(reference, table=TABLE, *, batch_size):
    """Hold summary/table identities and validate every projected observation in batches."""
    if table != TABLE or type(batch_size) is not int or batch_size <= 0:
        raise ValueError("named project field table and positive batch size required")
    summary_record = validate_file_record(reference, "IP field diagnostics summary")
    summary = Path(summary_record["path"]).resolve(strict=True)
    with guarded_input_records([summary_record]):
        document = load_json_object(summary)
        if document.get("role") != "native_field_diagnostics":
            raise ValueError("IP field diagnostics role differs")
        ref = document.get("project_samples", {})
        if (
            not isinstance(ref, dict)
            or set(ref) != {"schema_version", "kind", "table", "row_count", "columns", "frame_id", "units", "file"}
            or type(ref.get("schema_version")) is not int
            or ref.get("schema_version") != 1
            or ref.get("kind") != KIND
            or ref.get("table") != TABLE
            or type(ref.get("row_count")) is not int
            or ref["row_count"] <= 0
            or type(document.get("sample_count")) is not int
            or ref["row_count"] != document["sample_count"]
            or ref.get("frame_id") != document.get("plot_frame_id")
        ):
            raise ValueError("IP field table reference differs")
        schema, units = _schema(ref.get("columns", []), ref.get("frame_id"))
        if ref.get("units") != units:
            raise ValueError("IP field table units differ")
        record = validate_file_record(ref.get("file"), "IP field projected samples")
        if record["path"] != NAME:
            raise ValueError("IP field table path differs")
        path = (summary.parent / NAME).resolve(strict=True)
        if path.parent != summary.parent:
            raise ValueError("IP field table escapes summary")
        with guarded_input_records([dict(record, path=str(path))]), pq.ParquetFile(path) as source:
            if (
                not source.schema_arrow.equals(schema, check_metadata=True)
                or source.metadata.num_rows != ref["row_count"]
            ):
                raise ValueError("IP field table schema/count differs")

            def validated():
                seen, count = set(), 0
                for batch in source.iter_batches(batch_size=batch_size):
                    _validate(batch.to_pylist(), seen)
                    count += batch.num_rows
                    yield batch
                if count != ref["row_count"]:
                    raise ValueError("IP field table population differs")

            batches = validated()
            try:
                yield schema, batches
                for _ in batches:
                    pass
            finally:
                batches.close()
