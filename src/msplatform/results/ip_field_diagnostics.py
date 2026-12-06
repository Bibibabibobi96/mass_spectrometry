"""Typed local IP field observations and explicit read of projected v1 results."""

from contextlib import ExitStack, contextmanager
import json
import math
import re
from pathlib import Path
from tempfile import TemporaryDirectory
import pyarrow as pa
import pyarrow.parquet as pq
from msplatform.analysis.ip_field_diagnostics import parse_field_samples
from msplatform.io.file_identity import publish_new_file
from msplatform.io.manifest_records import file_record, validate_file_record, guarded_input_records
from msplatform.io.scientific_csv import iter_csv_rows
from msplatform.io.scientific_parquet import publish_rows
from msplatform.io.strict_json import load_json_object

KIND = "ip-field-samples"
TABLE = "project_samples"
NAME = "native_field_samples_project.parquet"
NUMERIC = ("t_us", "x_mm", "y_mm", "z_mm", "potential_v", "ex_v_per_mm", "ey_v_per_mm", "ez_v_per_mm")
STRINGS = ("stage_id", "section_id", "sample_kind")


LOCAL = "local_samples"
AUDIT = "potential_audit"
LOCAL_COLUMNS = (*STRINGS, *NUMERIC, "electrode")
AUDIT_COLUMNS = NUMERIC[:5]
OBSERVATION_NAME = "native_field_observations.json"
_OBSERVATION_ROLE = "ip_native_field_observations"
_WIRE = {LOCAL: "native_field_samples.csv", AUDIT: "native_potential_audit.csv"}
_FILES = {LOCAL: "native_field_samples.parquet", AUDIT: "native_potential_audit.parquet"}
_COLUMNS = {LOCAL: LOCAL_COLUMNS, AUDIT: AUDIT_COLUMNS}


def _schema(columns, frame, table=TABLE):
    expected = (*STRINGS, *NUMERIC, "electrode") if table == TABLE else _COLUMNS[table]
    if (
        not isinstance(columns, list)
        or len(columns) != len(expected)
        or any(not isinstance(key, str) for key in columns)
        or set(columns) != set(expected)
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
        schema_version=1 if table == TABLE else 2,
        kind=KIND,
        table=table,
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


def _identity(record):
    return {"bytes": record["bytes"], "sha256": record["sha256"].upper()}


def _exact_record(value, label):
    record = dict(validate_file_record(value, label))
    path = Path(record["path"])
    if not path.is_absolute() or path != path.resolve(strict=True):
        raise ValueError(f"{label} must use its exact absolute path")
    return record


def _audit_schedule(model):
    """The probe's three frozen clocks and seven requested coordinates."""
    geom, diag = model["baseline"]["geometry"], model["field_diagnostics"]
    timing, projection = model["native_timing"], model["native_projection"]
    clocks = (timing["primary_quench_us"] - diag["epsilon_us"], timing["primary_quench_us"],
              timing["pulse_start_us"] + diag["epsilon_us"])
    requested_y = (0, 2, 3.6, 6, 8, geom["extraction_end_y_mm"], projection["maximum_mm"][1])
    return [tuple(float(format(x, ".15g")) for x in (t, geom["lp_center_mm"], y, 0))
            for t in clocks for y in requested_y]


def _validate_audit(rows, expected):
    if len(rows) != len(expected) or any(
        not all(type(row[key]) is float and math.isfinite(row[key]) for key in AUDIT_COLUMNS)
        or tuple(row[key] for key in AUDIT_COLUMNS[:-1]) != point
        for row, point in zip(rows, expected)
    ):
        raise ValueError("IP potential audit clock, ordered sample positions or measured values differ")


def _schema_for(table, frame):
    return _schema(list(_COLUMNS[table]), frame, table)


def publish_native_field_observations(output: Path, *, field_wire, audit_wire, resolved_model) -> dict:
    """Convert both stopped private probe wires and seal local Parquet tables.

    Writer completion, Store custody and private wire cleanup belong to the
    caller. No scientific rows from either wire enter the receipt JSON.
    """
    wires = {name: _exact_record(value, "IP native probe wire")
             for name, value in ((LOCAL, field_wire), (AUDIT, audit_wire))}
    paths = {name: Path(record["path"]) for name, record in wires.items()}
    if (paths[LOCAL].parent != paths[AUDIT].parent
            or any(path.name != _WIRE[name] for name, path in paths.items())):
        raise ValueError("IP native observations require the original probe's paired wires")
    config = _exact_record(resolved_model, "IP resolved field model")
    output = Path(output).resolve(strict=True)
    source = paths[LOCAL].parent
    if output.is_relative_to(source) or source.is_relative_to(output):
        raise ValueError("IP native observation output overlaps its probe wires")
    targets = [output / name for name in (*_FILES.values(), OBSERVATION_NAME)]
    if any(path.exists() or path.is_symlink() for path in targets):
        raise FileExistsError("IP native observations require a new publication")

    with guarded_input_records([config, *wires.values()], output_paths=targets):
        model = load_json_object(Path(config["path"]))
        frame = model["baseline"]["clock"]["frame_id"]
        raw = {name: iter_csv_rows(path, _COLUMNS[name], exact_header=_COLUMNS[name], expected_record=wires[name])
               for name, path in paths.items()}
        local = parse_field_samples(list(raw[LOCAL]), model["field_diagnostics"])
        audit = [{key: float(row[key]) for key in AUDIT_COLUMNS} for row in raw[AUDIT]]
        _validate_audit(audit, _audit_schedule(model))
        tables = {}
        with TemporaryDirectory(prefix=".ip-field-observations-", dir=output) as directory:
            stage = Path(directory)
            for name, rows in ((LOCAL, local), (AUDIT, audit)):
                schema, units = _schema_for(name, frame)
                path = stage / _FILES[name]
                publish_rows(path, schema, rows)
                tables[name] = dict(row_count=len(rows), units=units,
                                    file=file_record(path, "required_evidence", recorded_path=path.name))
            receipt = dict(schema_version=1, role=_OBSERVATION_ROLE, frame_id=frame,
                           resolved_model=_identity(config),
                           wire_identities={name: _identity(record) for name, record in wires.items()}, tables=tables)
            (stage / OBSERVATION_NAME).write_text(
                json.dumps(receipt, sort_keys=True, indent=2, allow_nan=False) + "\n", encoding="utf-8")
            # Publishing the receipt last makes a partial interrupted pair inadmissible.
            for target in targets:
                publish_new_file(stage / target.name, target)
    return file_record(output / OBSERVATION_NAME, "required_evidence")


@contextmanager
def open_published_native_field_observations(owner_manifest, *, observation_receipt=None, resolved_model=None,
                                             batch_size=32768):
    """Admit one explicit terminal IP owner and its manifest-bound model and pair."""
    from msplatform.io.manifest_records import require_completed_terminal_publication
    from msplatform.results.ip_continuation import require_bound_input

    manifest = _exact_record(owner_manifest, "IP field observation owner manifest")
    manifest_path = Path(manifest["path"])
    owner = manifest_path.parent
    if (manifest_path.name != "run_manifest.json" or any(
            (root / ".msplatform-store").is_file() and owner.is_relative_to(root / "work")
            for root in owner.parents)):
        raise ValueError("IP field observation owner must be a non-temporary published run")
    with guarded_input_records([manifest]):
        require_completed_terminal_publication(manifest_path)
        document = load_json_object(manifest_path)
        if (document.get("project") != "ion_processor" or document.get("run_id") != owner.name
                or document.get("status") not in {"success", "failed"}):
            raise ValueError("IP field observation owner manifest identity or completion differs")
        records = dict(enumerate([*document.get("inputs", {}).values(), *document.get("outputs", [])]))

        def bound(path, supplied=None):
            admitted = require_bound_input(records, owner, path)
            if supplied is not None and (Path(supplied["path"]) != path
                                        or _identity(supplied) != _identity(admitted)):
                raise ValueError("IP field observation evidence differs from its manifest-bound owner")
            return dict(admitted, path=str(path))

        receipt = bound(owner / "results" / OBSERVATION_NAME, observation_receipt)
        model = bound(owner / "inputs/resolved_model.json", resolved_model)
        with open_native_field_observations(receipt, resolved_model=model, table=LOCAL, batch_size=batch_size) as (
                schema, batches):
            observed = load_json_object(Path(receipt["path"]))
            for name, filename in _FILES.items():
                target = owner / "results" / filename
                bound(target, dict(observed["tables"][name]["file"], path=str(target)))
            yield {"owner_manifest": manifest, "receipt": receipt, "resolved_model": model}, records, schema, batches


@contextmanager
def open_native_field_observations(reference, *, resolved_model, table, batch_size):
    """Read one typed local view; never discover legacy wire or projection files."""
    if table not in _FILES or type(batch_size) is not int or batch_size <= 0:
        raise ValueError("named IP native observation table and positive batch size required")
    ref = _exact_record(reference, "IP native observation receipt")
    receipt = Path(ref["path"])
    if receipt.name != OBSERVATION_NAME:
        raise ValueError("IP native observation receipt path differs")
    config = _exact_record(resolved_model, "IP resolved field model")
    with ExitStack() as held:
        held.enter_context(guarded_input_records([ref, config]))
        doc = load_json_object(receipt)
        model = load_json_object(Path(config["path"]))
        frame = model["baseline"]["clock"]["frame_id"]
        if (set(doc) != {"schema_version", "role", "frame_id", "resolved_model", "wire_identities", "tables"}
                or type(doc["schema_version"]) is not int or doc["schema_version"] != 1
                or doc["role"] != _OBSERVATION_ROLE or doc["frame_id"] != frame
                or doc["resolved_model"] != _identity(config)
                or not isinstance(doc["tables"], dict) or set(doc["tables"]) != set(_FILES)
                or not isinstance(doc["wire_identities"], dict) or set(doc["wire_identities"]) != set(_FILES)):
            raise ValueError("IP native observation receipt or resolved model differs")
        records, tables = {}, {}
        audit_schedule = _audit_schedule(model)
        for name, filename in _FILES.items():
            wire = doc["wire_identities"][name]
            if (not isinstance(wire, dict) or set(wire) != {"bytes", "sha256"}
                    or type(wire["bytes"]) is not int or wire["bytes"] <= 0
                    or not isinstance(wire["sha256"], str) or re.fullmatch(r"[0-9A-F]{64}", wire["sha256"]) is None):
                raise ValueError("IP native observation wire provenance differs")
            entry = doc["tables"][name]
            schema, units = _schema_for(name, frame)
            if (not isinstance(entry, dict) or set(entry) != {"row_count", "units", "file"}
                    or entry["units"] != units or type(entry["row_count"]) is not int
                    or (name == LOCAL and not 1 <= entry["row_count"] <= model["field_diagnostics"]["maximum_samples"])
                    or (name == AUDIT and entry["row_count"] != len(audit_schedule))):
                raise ValueError("IP native observation population or units differ")
            record = validate_file_record(entry["file"], "IP native observation table")
            path = receipt.parent / filename
            if record["path"] != filename or path.resolve(strict=True) != path:
                raise ValueError("IP native observation table path differs")
            records[name] = dict(record, path=str(path))
            tables[name] = schema, entry["row_count"], path
        held.enter_context(guarded_input_records(records.values()))
        readers = {}
        for name, (schema, count, path) in tables.items():
            reader = held.enter_context(pq.ParquetFile(path))
            if not reader.schema_arrow.equals(schema, check_metadata=True) or reader.metadata.num_rows != count:
                raise ValueError("IP native observation Parquet schema or count differs")
            readers[name] = reader
        _validate_audit(readers[AUDIT].read().to_pylist(), audit_schedule)

        def validated():
            seen = set()
            for batch in readers[table].iter_batches(batch_size=batch_size):
                if table == LOCAL:
                    rows = batch.to_pylist()
                    _validate(rows, seen)
                    parse_field_samples([{**row, "electrode": str(row["electrode"])} for row in rows],
                                        model["field_diagnostics"])
                yield batch

        batches = validated()
        try:
            yield tables[table][0], batches
            for _ in batches:
                pass
        finally:
            batches.close()
