"""Typed radial detector observations; historical CSV remains read-only."""
from __future__ import annotations

from contextlib import contextmanager
import json
import math
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.analysis.detector_census import PARTICLE_COLUMNS
from msplatform.io.manifest_records import file_record, guarded_input_records, validate_file_record
from msplatform.io.strict_json import load_json_object

FORMAT = "oa_radial_particles_parquet_v1"
_OBSERVATIONS = {"TofUs", "InstrumentTimeUs", "XMm", "YMm", "RadiusMm", "ZmaxMm"}


def particles_schema():
    names = [*PARTICLE_COLUMNS, "ObservationStatus"]
    units = {name: "mm" if name.endswith("Mm") else "us" if name.endswith("Us")
             else "eV" if name == "EnergyEv" else "u" if name == "MassAmu" else "1" for name in names}
    return pa.schema([pa.field(name, pa.string() if name in {"Mode", "Distribution", "ObservationStatus"}
        else pa.bool_() if name == "Hit" else pa.int64() if name == "Ion" else pa.float64(),
        nullable=name in _OBSERVATIONS) for name in names], metadata={b"msplatform": json.dumps(dict(
        schema_version=1, role="oa_radial_detector_observations", units=units,
        time_reference="particle_birth", instrument_time_reference="source_instrument_clock",
        sample_unit="original_source_particle_id", null_policy="unobserved_crossing_is_null"), sort_keys=True).encode()})


def _validate(batch, previous):
    if not batch.schema.equals(particles_schema(), check_metadata=True):
        raise ValueError("radial detector schema differs")
    for row in batch.to_pylist():
        if row["Ion"] <= previous:
            raise ValueError("radial source IDs must be positive, unique and ordered")
        previous = row["Ion"]
        observed = row["ObservationStatus"] == "recorded_crossing"
        if row["ObservationStatus"] not in {"recorded_crossing", "not_observed"}:
            raise ValueError("radial observation status differs")
        if any(value is None for name, value in row.items() if name not in _OBSERVATIONS):
            raise ValueError("radial required source value is null")
        if any((row[name] is None) == observed for name in _OBSERVATIONS):
            raise ValueError("radial observation nulls differ from status")
        if not observed and row["Hit"]:
            raise ValueError("unobserved radial particle cannot be a hit")
        if any(not math.isfinite(value) for value in row.values() if isinstance(value, float)):
            raise ValueError("radial observation contains nonfinite values")
    return previous


def write_particles(path, frame):
    schema = particles_schema()
    if list(frame.columns) != schema.names:
        raise ValueError("radial particle columns differ")
    table = pa.Table.from_pandas(frame, schema=schema, preserve_index=False, safe=True).replace_schema_metadata(schema.metadata)
    previous = 0
    for batch in table.to_batches(max_chunksize=4096):
        previous = _validate(batch, previous)
    with Path(path).open("xb") as stream:
        pq.write_table(table, stream)
    return dict(file_record(Path(path).resolve(), "required_evidence"), format=FORMAT, rows=table.num_rows)


@contextmanager
def open_particles(summary_record, *, batch_size=4096):
    validate_file_record(summary_record, "radial summary")
    with guarded_input_records([summary_record]):
        summary = load_json_object(Path(summary_record["path"]))
        if (summary.get("schema_version") != 2 or summary.get("role") != "oatof_radial_compaction_case_result"
                or summary.get("status") != "success"):
            raise ValueError("unsupported current radial summary")
        record = summary["particle_table"]
        records = [record, *summary["sources"].values()]
        for item in records:
            validate_file_record(item, "radial observation evidence")
        summary_path = Path(summary_record["path"]).resolve()
        expected = summary_path.parent / f'{summary["mode"]}_particles.parquet'
        if summary_path.name == "radial_reused_result.json":
            expected = summary_path.parent.parent / "cases" / summary["case_id"] / "results" / f'{summary["mode"]}_particles.parquet'
        if (record.get("format") != FORMAT or type(record.get("rows")) is not int
                or Path(record["path"]).resolve() != expected.resolve()):
            raise ValueError("radial table declaration differs")
        with guarded_input_records(records), pq.ParquetFile(record["path"]) as parquet:
            if parquet.metadata.num_rows != record["rows"]:
                raise ValueError("radial table row count differs")
            previous = 0
            ids, hits, observed = [], [], []
            for batch in parquet.iter_batches(batch_size=batch_size):
                previous = _validate(batch, previous)
                for row in batch.to_pylist():
                    if row["Mode"] != summary["mode"] or row["Distribution"] != summary["diagnostics"]["Distribution"]:
                        raise ValueError("radial table mode differs")
                    if row["ObservationStatus"] == "recorded_crossing":
                        observed.append(row["Ion"])
                        if row["Hit"] != (row["RadiusMm"] <= 40):
                            raise ValueError("radial detector selection differs")
                    ids.append(row["Ion"])
                    if row["Hit"]:
                        hits.append(row["Ion"])
            if any(summary["diagnostics"].get(name) != values for name, values in (
                    ("SourceParticleIds", ids), ("HitParticleIds", hits), ("CrossingParticleIds", observed))):
                raise ValueError("radial table census differs from diagnostics")
            if not parquet.schema_arrow.equals(particles_schema(), check_metadata=True):
                raise ValueError("radial detector schema differs")
            yield parquet.schema_arrow, parquet.iter_batches(batch_size=batch_size)
