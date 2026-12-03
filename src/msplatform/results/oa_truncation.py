"""Typed OA truncation metrics and authenticated table reads."""
from __future__ import annotations

from contextlib import contextmanager
import json
import math
from pathlib import Path

import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, validate_file_record, guarded_input_records

FORMAT = "oa_truncation_metrics_parquet_v1"
COLUMNS = ("family", "acceptance_policy", "solver", "cut", "threshold", "retained",
           "retained_fraction", "matched_sample_size", "exact_fwhm_mass_Da", "exact_resolution",
           "matched_fwhm_mass_Da_median", "matched_fwhm_mass_Da_p2p5", "matched_fwhm_mass_Da_p97p5",
           "matched_resolution_median", "tof_skewness", "tof_excess_kurtosis",
           "tail_fraction_outside_3sigma", "significant_kde_modes")
_STRINGS = set(COLUMNS[:4])
_INTEGERS = {"retained", "matched_sample_size", "significant_kde_modes"}
_METADATA = {b"msplatform": json.dumps({"schema_version": 1, "role": "oa_tof_truncation_metrics",
    "format": FORMAT, "nullability": "all_fields_required",
    "units": {name: "Da" if "fwhm_mass_Da" in name else "count" if name in _INTEGERS
              else "family_specific" if name == "threshold" else "1" for name in COLUMNS},
    "threshold_units": {"energy": "eV", "radius": "mm", "source_z": "mm"},
    "unbounded_energy_threshold": "positive_infinity_for_all_cut"}, sort_keys=True).encode()}


def metrics_schema() -> pa.Schema:
    return pa.schema([pa.field(name, pa.string() if name in _STRINGS else
        pa.int64() if name in _INTEGERS else pa.float64(), nullable=False) for name in COLUMNS],
        metadata=_METADATA)


def _validate_table(table: pa.Table | pa.RecordBatch) -> None:
    if not table.schema.equals(metrics_schema(), check_metadata=True):
        raise ValueError("OA truncation metric schema/metadata differs")
    for row in table.to_pylist():
        if any(value is None for value in row.values()):
            raise ValueError("OA truncation metrics contain null required values")
        if any(not row[name].strip() for name in _STRINGS):
            raise ValueError("OA truncation metric labels must be nonempty")
        for name in set(COLUMNS) - _STRINGS - _INTEGERS:
            value = row[name]
            unbounded = (name == "threshold" and value == math.inf
                         and row["family"] == "energy" and row["cut"] == "all")
            if not math.isfinite(value) and not unbounded:
                raise ValueError("OA truncation metrics contain undeclared nonfinite values")


def write_truncation_metrics(path: Path, frame: pd.DataFrame) -> dict:
    """Publish the single canonical table without a CSV mirror."""
    if tuple(frame.columns) != COLUMNS:
        raise ValueError("OA truncation metric columns differ")
    table = pa.Table.from_pandas(frame, schema=metrics_schema(), preserve_index=False, safe=True)
    table = table.replace_schema_metadata(_METADATA)
    if not table.num_rows:
        raise ValueError("OA truncation metrics must not be empty")
    for batch in table.to_batches(max_chunksize=4096):
        _validate_table(batch)
    with Path(path).open("xb") as stream:
        pq.write_table(table, stream)
    return dict(file_record(Path(path), "required_evidence"), rows=table.num_rows, format=FORMAT)


def read_truncation_metrics(summary_record: dict) -> pd.DataFrame:
    """Read only the exact current summary and its authenticated typed payload."""
    with open_truncation_metrics(summary_record, batch_size=4096) as (schema, batches):
        return pa.Table.from_batches(batches, schema=schema).to_pandas()


@contextmanager
def open_truncation_metrics(summary_record: dict, *, batch_size: int):
    """Yield every validated metric batch while holding its source records."""
    validate_file_record(summary_record, "truncation summary")
    with guarded_input_records([summary_record]):
        summary = json.loads(Path(summary_record["path"]).read_text(encoding="utf-8-sig"))
        if (not isinstance(summary, dict) or type(summary.get("schema_version")) is not int or summary["schema_version"] not in (3, 4)
                or summary.get("role") != "oa_tof_recorded_truncation_diagnostic" or summary.get("status") != "PASS"):
            raise ValueError("unsupported current OA truncation product identity")
        if (set(summary) != {"schema_version", "status", "role", "physical_interpretation", "python",
                            "bootstrap_resamples", "inputs", "metrics"}
                or type(summary["bootstrap_resamples"]) is not int or summary["bootstrap_resamples"] < 1
                or not isinstance(summary["python"], str) or not summary["python"]
                or not isinstance(summary["physical_interpretation"], dict)
                or summary["physical_interpretation"].get("source_geometry_changed") is not False
                or not isinstance(summary["inputs"], dict)
                or set(summary["inputs"]) != {"left", "right", "settings", "geometry"}):
            raise ValueError("OA truncation product metadata differs")
        for name, record in summary["inputs"].items():
            validate_file_record(record, "truncation source " + name)
        metrics = dict(summary["metrics"])
        validate_file_record(metrics, "truncation metrics")
        summary_dir = Path(summary_record["path"]).resolve().parent
        raw_path = Path(metrics["path"])
        if summary["schema_version"] == 4:
            if raw_path != Path("truncation_metrics.parquet"):
                raise ValueError("OA truncation metrics declaration differs")
            metrics["path"] = str(summary_dir / raw_path)
        elif not raw_path.is_absolute():
            raise ValueError("historical OA truncation metrics path must be absolute")
        if (metrics.get("format") != FORMAT or type(metrics.get("rows")) is not int or metrics["rows"] < 1
                or Path(metrics["path"]).resolve() != summary_dir / "truncation_metrics.parquet"):
            raise ValueError("OA truncation metrics declaration differs")
        with guarded_input_records([metrics]), pq.ParquetFile(metrics["path"]) as parquet:
            schema = metrics_schema()
            if not parquet.schema_arrow.equals(schema, check_metadata=True):
                raise ValueError("OA truncation metric schema/metadata differs")
            if parquet.metadata.num_rows != metrics["rows"]:
                raise ValueError("OA truncation metric row count differs")

            def validated_batches():
                for batch in parquet.iter_batches(batch_size=batch_size):
                    _validate_table(batch)
                    yield batch

            yield schema, validated_batches()
