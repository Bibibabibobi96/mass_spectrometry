"""Typed OA ideal-acceptance tables and authenticated export reading."""
from contextlib import contextmanager
import math
import json
from pathlib import Path

from msplatform.io.manifest_records import guarded_input_records, validate_file_record


def _schema(name):
    import pyarrow as pa
    fields = {
        "equations": [("design_id", pa.string()), ("field1_v_per_mm", pa.float64()),
                      ("center_to_grid1_mm", pa.float64()), ("grid2_fraction", pa.float64()),
                      ("mirror1_fraction", pa.float64()), ("status", pa.string()), ("reason", pa.string())],
        "population-density": [("time_us", pa.float64()), ("density_per_us", pa.float64()),
                               ("mass_da", pa.float64()), ("density_per_da", pa.float64())],
        "particles": [("particle_id", pa.int64()), ("x_mm", pa.float64()),
                      ("velocity_m_per_s", pa.float64()), ("classification", pa.string()), ("tof_us", pa.float64())],
    }
    paired = {
        "paired-residual": ("three_zone_uncorrelated_setting", "three_zone_matched"),
        "paired-width": ("two_zone_matched", "three_zone_matched"),
        "paired-slope": ("zero_slope_design", "matching_slope_design"),
    }
    if name in paired:
        fields[name] = [("particle_id", pa.int64()), ("source_x_mm", pa.float64()),
                        ("source_velocity_m_per_s", pa.float64())]
        if name == "paired-slope": fields[name].append(("source_residual_m_per_s", pa.float64()))
        fields[name].extend((arm + "__" + field, pa.string() if field == "classification" else pa.float64())
                            for arm in paired[name] for field in ("classification", "tof_us"))
        units = ["1", "mm", "m/s"] + (["m/s"] if name == "paired-slope" else []) + ["1", "us", "1", "us"]
        return pa.schema(fields[name], metadata={b"msplatform.role": ("oa_ideal_" + name).encode(),
            b"msplatform.schema_version": b"1", b"msplatform.units": json.dumps(dict(zip(
                (field[0] for field in fields[name]), units, strict=True)), sort_keys=True).encode()})
    if name not in fields:
        raise ValueError(f"unknown OA ideal table: {name}")
    units = {"equations": ["1", "V/mm", "mm", "1", "1", "1", "1"],
             "population-density": ["us", "1/us", "Da", "1/Da"],
             "particles": ["1", "mm", "m/s", "1", "us"]}[name]
    return pa.schema(fields[name], metadata={b"msplatform.role": ("oa_ideal_" + name).encode(),
        b"msplatform.schema_version": b"1", b"msplatform.units": json.dumps(dict(zip(
            (field[0] for field in fields[name]), units, strict=True)), sort_keys=True).encode()})


def write_ideal_table(path, name, rows):
    """Publish one independently named scientific table as typed Parquet."""
    import pyarrow as pa
    import pyarrow.parquet as pq
    schema = _schema(name)
    columns = {field: [] for field in schema.names}
    with Path(path).open("xb") as stream:
        with pq.ParquetWriter(stream, schema) as writer:
            def flush():
                table = pa.Table.from_pydict(columns, schema=schema)
                _validate(table, name)
                writer.write_table(table)
                for values in columns.values():
                    values.clear()
            for row in rows:
                for field, value in zip(schema.names, row, strict=True):
                    columns[field].append(value)
                if len(columns[schema.names[0]]) == 4096:
                    flush()
            if columns[schema.names[0]]:
                flush()



def _validate(table, name):
    if not table.schema.equals(_schema(name), check_metadata=True):
        raise ValueError("OA ideal table schema differs")
    nullable = ({field for field in table.schema.names if field.endswith("__tof_us")} if name.startswith("paired-") else
                {"equations": {"mirror1_fraction"}, "population-density": set(), "particles": {"tof_us"}}[name])
    for batch in table.to_batches(max_chunksize=4096):
        for field in batch.schema:
            for value in batch.column(field.name).to_pylist():
                if value is None and field.name not in nullable:
                    raise ValueError("OA ideal table contains a missing value")
                if isinstance(value, float) and not math.isfinite(value):
                    raise ValueError("OA ideal table contains a nonfinite value")


@contextmanager
def open_ideal_table(record, table_name, *, batch_size=4096):
    """Validate the entire authenticated table before yielding export batches."""
    import pyarrow.parquet as pq
    validate_file_record(record, "OA ideal table")
    with guarded_input_records([record]):
        source = pq.ParquetFile(record["path"])
        if not source.schema_arrow.equals(_schema(table_name), check_metadata=True):
            raise ValueError("OA ideal table schema differs")
        for batch in source.iter_batches(batch_size=batch_size):
            import pyarrow as pa
            _validate(pa.Table.from_batches([batch], schema=source.schema_arrow), table_name)
        yield source.schema_arrow, source.iter_batches(batch_size=batch_size)


@contextmanager
def open_ideal_case_table(report_record, *, batch_size=4096):
    """Hold an exact current case report and its sole complete-cohort table."""
    import pyarrow.parquet as pq
    validate_file_record(report_record, "OA ideal case report")
    if type(batch_size) is not int or batch_size < 1:
        raise ValueError("positive batch size required")
    with guarded_input_records([report_record]):
        path = Path(report_record["path"]).resolve(strict=True)
        report = json.loads(path.read_text(encoding="utf8"))
        if "case" in report:
            stage = report["case"].get("stage")
            name = {"residual_scan":"paired-residual", "width_scan":"paired-width"}.get(stage)
            if name is None or path.name != report["case"]["case_id"] + ".json":
                raise ValueError("unsupported ideal comparison case")
        elif "source_slope_m_per_s_per_mm" in report and "seed" in report:
            name = "paired-slope"
            if path.name != f"slope_{report['source_slope_m_per_s_per_mm']:g}__seed{report['seed']}.json":
                raise ValueError("unsupported ideal slope case")
        else:
            raise ValueError("unsupported ideal source case report")
        expected_arms = {"paired-residual": {"three_zone_uncorrelated_setting", "three_zone_matched"},
                         "paired-width": {"two_zone_matched", "three_zone_matched"},
                         "paired-slope": {"zero_slope_design", "matching_slope_design"}}[name]
        if not isinstance(report.get("arms"), dict) or set(report["arms"]) != expected_arms:
            raise ValueError("ideal case arm identities differ")
        reference = report["particles"]
        if any(arm.get("mother_particle_count") != reference.get("rows") for arm in report["arms"].values()):
            raise ValueError("ideal case mother cohort differs from report")
        if (reference.get("format") != name or type(reference.get("rows")) is not int or reference["rows"] <= 0
                or reference.get("path") != path.stem + "__particles.parquet"):
            raise ValueError("ideal case table identity differs")
        table_record = dict(reference, path=str(path.parent/reference["path"]), exists=True)
        validate_file_record(table_record, "OA ideal case particles")
        with guarded_input_records([table_record]), pq.ParquetFile(table_record["path"]) as source:
            if source.metadata.num_rows != reference["rows"] or not source.schema_arrow.equals(_schema(name), check_metadata=True):
                raise ValueError("ideal case table schema/count differs")
            from collections import Counter
            expected = 1
            counts = {arm: Counter() for arm in expected_arms}
            import pyarrow as pa
            for batch in source.iter_batches(batch_size=batch_size):
                _validate(pa.Table.from_batches([batch],schema=source.schema_arrow),name)
                for row in batch.to_pylist():
                    if row["particle_id"] != expected: raise ValueError("ideal case mother IDs differ")
                    expected += 1
                    for arm in expected_arms:
                        classification = row[arm + "__classification"]
                        tof = row[arm + "__tof_us"]
                        if not classification or (classification == "detector_arrival") != (tof is not None) or (tof is not None and tof <= 0):
                            raise ValueError("ideal case arrival classification differs")
                        counts[arm][classification] += 1
            for arm, observed in counts.items():
                evidence = report["arms"][arm]
                arrivals = observed["detector_arrival"]
                if (dict(sorted(observed.items())) != evidence.get("classification_counts")
                        or arrivals != evidence.get("detector_arrival_count")
                        or evidence.get("full_cohort_reachable") is not (arrivals == reference["rows"])
                        or evidence.get("axial_model_reachability_fraction") != arrivals / reference["rows"]):
                    raise ValueError("ideal case cohort evidence differs from its table")
            yield source.schema_arrow, source.iter_batches(batch_size=batch_size)
