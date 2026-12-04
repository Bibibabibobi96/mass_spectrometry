"""Lossless ordered Cartesian birth-state evidence shared by paired-pulse solvers."""

from __future__ import annotations

from collections.abc import Iterable, Mapping
import json
import math
from pathlib import Path

from msplatform.io.file_identity import canonical_json_sha256
from msplatform.io.manifest_records import file_record, guarded_input_records, record_path

_COLUMNS = (
    "particle_id", "mass_amu", "charge_state", "x_mm", "y_mm", "z_mm",
    "vx_m_per_s", "vy_m_per_s", "vz_m_per_s", "kinetic_energy_eV",
)
_INTEGER = {"particle_id", "charge_state"}
_UNITS = dict(zip(_COLUMNS, ("1", "Da", "e", "mm", "mm", "mm", "m/s", "m/s", "m/s", "eV"), strict=True))


def _scope(frame_id: str, clock_epoch_id: str, source_time_us: float) -> dict:
    if (not isinstance(frame_id, str) or not frame_id
            or not isinstance(clock_epoch_id, str) or not clock_epoch_id
            or type(source_time_us) not in (float, int) or not math.isfinite(source_time_us)):
        raise ValueError("paired-pulse birth frame, clock and source time must be explicit")
    return dict(schema_version=1, role="paired_pulse_cartesian_births",
                frame_id=frame_id, clock_epoch_id=clock_epoch_id, source_time_us=float(source_time_us),
                units=_UNITS)


def _schema(scope: dict):
    import pyarrow as pa

    metadata = json.dumps(scope, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return pa.schema([pa.field(key, pa.int64() if key in _INTEGER else pa.float64(), nullable=False)
                      for key in _COLUMNS], metadata={b"msplatform": metadata})


def _ordered_rows(rows: Iterable[Mapping]) -> list[dict]:
    ordered, seen = [], set()
    for row in rows:
        if set(row) != set(_COLUMNS):
            raise ValueError("paired-pulse birth columns differ")
        value = {}
        for name in _COLUMNS:
            item = row[name]
            if name in _INTEGER:
                if type(item) is not int or not -(2**63) <= item < 2**63:
                    raise ValueError("paired-pulse birth IDs and charge require exact int64 values")
            else:
                if type(item) not in (float, int) or not math.isfinite(item):
                    raise ValueError("paired-pulse birth values must be finite")
                item = float(item)
            value[name] = item
        pid = value["particle_id"]
        if (pid <= 0 or pid in seen or value["charge_state"] == 0
                or value["mass_amu"] <= 0 or value["kinetic_energy_eV"] < 0):
            raise ValueError("paired-pulse birth identity or species differs")
        seen.add(pid)
        ordered.append(value)
    if not ordered:
        raise ValueError("paired-pulse birth table cannot be empty")
    return ordered


def _content_identity(scope: dict, ordered: list[dict]) -> str:
    # Hex floats preserve binary64 values, signed zero and order independent of Parquet encoding.
    rows = [[row[key] if key in _INTEGER else row[key].hex() for key in _COLUMNS] for row in ordered]
    return canonical_json_sha256(dict(scope=scope, columns=_COLUMNS, rows=rows))


def write_source_table(path: Path, rows: Iterable[Mapping], *, frame_id: str, clock_epoch_id: str,
                       source_time_us: float) -> dict:
    """Publish one file record and a separate, format-independent logical identity."""
    import pyarrow as pa
    import pyarrow.parquet as pq

    scope = _scope(frame_id, clock_epoch_id, source_time_us)
    ordered = _ordered_rows(rows)
    with path.open("xb") as stream:
        pq.write_table(pa.Table.from_pylist(ordered, schema=_schema(scope)), stream, compression="zstd")
    return dict(file_record(path, "required_evidence"), rows=len(ordered),
                content_sha256=_content_identity(scope, ordered))


def read_source_table(record: dict, *, frame_id: str, clock_epoch_id: str, source_time_us: float,
                      expected_particle_ids: list[int], base_dir: Path | None = None) -> list[dict]:
    """Verify stored bytes and reconstruct the exact original order with no format fallback."""
    import pyarrow.parquet as pq

    scope = _scope(frame_id, clock_epoch_id, source_time_us)
    path = record_path(record, base_dir=base_dir)
    with guarded_input_records((dict(record, path=str(path)),)), path.open("rb") as stream:
        parquet = pq.ParquetFile(stream)
        if not parquet.schema_arrow.equals(_schema(scope), check_metadata=True):
            raise ValueError("paired-pulse birth table schema, frame or clock differs")
        table = parquet.read()
    if any(col.null_count for col in table.columns):
        raise ValueError("paired-pulse birth rows cannot contain nulls")
    rows = _ordered_rows(table.to_pylist())
    if (type(record.get("rows")) is not int or record["rows"] != len(rows)
            or record.get("content_sha256") != _content_identity(scope, rows)
            or [row["particle_id"] for row in rows] != expected_particle_ids):
        raise ValueError("paired-pulse birth content, row count or original cohort order differs")
    return rows
