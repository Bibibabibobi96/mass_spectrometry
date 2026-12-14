"""One typed table and identity binding for newly materialized release states."""
from __future__ import annotations

import hashlib
import json
import math
from pathlib import Path
from typing import Any, Mapping, Sequence

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.file_identity import file_sha256

CANONICAL_COLUMNS = (
    "particle_id", "birth_time_s", "x_mm", "y_mm", "z_mm", "vx_m_s",
    "vy_m_s", "vz_m_s", "mass_amu", "charge_state",
)
_INTEGER_COLUMNS = {"particle_id", "charge_state"}
RELEASE_STATE_TABLE_FORMAT = "release_state_parquet_v1"
_SCHEMA = pa.schema(
    [pa.field(name, pa.int64() if name in _INTEGER_COLUMNS else pa.float64(), nullable=False)
     for name in CANONICAL_COLUMNS],
    metadata={b"msplatform.table": RELEASE_STATE_TABLE_FORMAT.encode("ascii")},
)


def release_state_identity(states: Sequence[Mapping[str, Any]]) -> dict[str, str]:
    def digest(value: Any) -> str:
        data = json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False)
        return hashlib.sha256(data.encode("utf-8")).hexdigest().upper()

    return {"ordered_particle_ids_sha256": digest([int(row["particle_id"]) for row in states]),
            "canonical_states_sha256": digest(list(states))}


def _validate_rows(rows: Sequence[Mapping[str, Any]]) -> None:
    seen: set[int] = set()
    for row in rows:
        if set(row) != set(CANONICAL_COLUMNS) or any(
            type(row[name]) is not int or not -(2**63) <= row[name] < 2**63
            if name in _INTEGER_COLUMNS else type(row[name]) is not float or not math.isfinite(row[name])
            for name in CANONICAL_COLUMNS
        ):
            raise ValueError("release state-table row differs from canonical numeric types")
        pid = row["particle_id"]
        if pid <= 0 or pid in seen or row["charge_state"] == 0 or row["mass_amu"] <= 0:
            raise ValueError("release state-table row has invalid particle identity or species")
        seen.add(pid)


def _require_path(path: Path) -> None:
    if path.suffix != ".parquet":
        raise ValueError("current release state tables require a .parquet file")


def write_release_state_table(path: Path, states: Sequence[Mapping[str, Any]]) -> dict[str, Any]:
    _require_path(path)
    _validate_rows(states)
    path.parent.mkdir(parents=True, exist_ok=True)
    pq.write_table(pa.Table.from_pylist(list(states), schema=_SCHEMA), path)
    return dict(path=str(path.resolve()), bytes=path.stat().st_size, sha256=file_sha256(path),
                columns=list(CANONICAL_COLUMNS), format=RELEASE_STATE_TABLE_FORMAT)


def read_release_state_table(path: Path) -> list[dict[str, Any]]:
    _require_path(path)
    return _read_release_state_table(path)


def _read_release_state_table(source: Path | bytes) -> list[dict[str, Any]]:
    try:
        table = pq.ParquetFile(pa.BufferReader(source) if isinstance(source, bytes) else source).read()
    except (OSError, pa.ArrowInvalid) as error:
        raise ValueError("release state-table is unreadable") from error
    if not table.schema.equals(_SCHEMA, check_metadata=True):
        raise ValueError("release state-table schema differs from its canonical schema")
    rows = table.to_pylist()
    _validate_rows(rows)
    return rows


def verify_release_state_table(
    record: Any, states: Sequence[Mapping[str, Any]], *, base_dir: Path | None = None,
) -> None:
    if (not isinstance(record, dict) or record.get("format") != RELEASE_STATE_TABLE_FORMAT or
            record.get("columns") != list(CANONICAL_COLUMNS) or not isinstance(record.get("path"), str)):
        raise ValueError("release receipt state-table binding is incomplete")
    path = Path(record["path"])
    if base_dir is not None:
        path = base_dir / path
    if not path.is_file() or path.stat().st_size != record.get("bytes") or file_sha256(path) != record.get("sha256"):
        raise ValueError("release state-table identity changed")
    if release_state_identity(read_release_state_table(path)) != release_state_identity(states):
        raise ValueError("release state-table differs from deterministic specification")
