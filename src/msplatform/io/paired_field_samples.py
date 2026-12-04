"""Typed common-point evidence for paired static field sampling."""

import json
from pathlib import Path

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

POINTS = ("point_id", "x_mm", "y_mm", "z_mm")
SAMPLE_COLUMNS = POINTS + ("Ex_V_per_m", "Ey_V_per_m", "Ez_V_per_m")


def _schema(sampler: str | None, coordinate_frame: str) -> pa.Schema:
    if sampler not in {None, "simion", "comsol"} or not isinstance(coordinate_frame, str) or not coordinate_frame:
        raise ValueError("paired field sampler/frame differs")
    columns = POINTS if sampler is None else SAMPLE_COLUMNS
    metadata = dict(schema_version=1, kind="paired_static_field_points" if sampler is None else "paired_static_field_samples",
                    sampler=sampler, coordinate_frame=coordinate_frame,
                    units={name: "1" if name == "point_id" else "mm" if name in POINTS else "V/m" for name in columns})
    return pa.schema([pa.field(name, pa.int64() if name == "point_id" else pa.float64(), nullable=False)
                      for name in columns], metadata={b"msplatform": json.dumps(metadata, sort_keys=True).encode()})


def read_paired_native_wire(path: Path, *, samples: bool) -> pd.DataFrame:
    """Decode the vendor's transient CSV with round-trip binary64 and exact int64 IDs."""
    expected = SAMPLE_COLUMNS if samples else POINTS
    frame = pd.read_csv(path, float_precision="round_trip",
                        dtype={"point_id": str, **{name: np.float64 for name in expected[1:]}}, keep_default_na=False)
    if tuple(frame.columns) != expected:
        raise ValueError("paired native wire columns differ")
    ids = frame["point_id"]
    if not ids.str.fullmatch(r"[0-9]+").all() or any(int(value) > 2**63 - 1 for value in ids):
        raise ValueError("paired native wire point IDs must fit int64")
    frame["point_id"] = ids.astype("int64")
    return frame


def _write(path: Path, frame: pd.DataFrame, sampler: str | None, coordinate_frame: str) -> None:
    schema = _schema(sampler, coordinate_frame)
    if path.exists() or path.is_symlink():
        raise FileExistsError(path)
    if tuple(frame.columns) != tuple(schema.names) or frame["point_id"].dtype != np.dtype("int64"):
        raise ValueError("paired field columns/int64 IDs differ")
    ids = frame["point_id"]
    if ids.empty or ids.duplicated().any() or (ids < 0).any():
        raise ValueError("paired field needs unique nonnegative IDs")
    numeric = frame[schema.names[1:]].to_numpy(dtype=np.float64)
    if not np.isfinite(numeric).all():
        raise ValueError("paired field values must be finite")
    arrays = [pa.array(ids, type=pa.int64()), *[pa.array(column, type=pa.float64()) for column in numeric.T]]
    pq.write_table(pa.Table.from_arrays(arrays, schema=schema), path, compression="zstd")


def write_paired_field_samples(path: Path, frame: pd.DataFrame, *, sampler: str, coordinate_frame: str) -> None:
    if sampler not in {"comsol", "simion"}:
        raise ValueError("explicit paired field sampler required")
    _write(path, frame, sampler, coordinate_frame)


def write_paired_field_points(path: Path, frame: pd.DataFrame, *, coordinate_frame: str) -> None:
    _write(path, frame, None, coordinate_frame)


def _read(path: Path, sampler: str | None, coordinate_frame: str | None) -> pd.DataFrame:
    with path.open("rb") as stream:
        parquet = pq.ParquetFile(stream)
        actual = parquet.schema_arrow
        metadata = json.loads((actual.metadata or {}).get(b"msplatform", b"null"))
        if not isinstance(metadata, dict):
            raise ValueError("paired field metadata is absent")
        frame = metadata.get("coordinate_frame")
        if ((coordinate_frame is not None and frame != coordinate_frame)
                or not actual.equals(_schema(sampler, frame), check_metadata=True)):
            raise ValueError("paired field typed schema/sampler/frame differs")
        table = parquet.read()
    if not table.num_rows or any(column.null_count for column in table.columns):
        raise ValueError("paired field observations must be complete")
    data = table.to_pandas()
    ids = data["point_id"]
    if ids.duplicated().any() or (ids < 0).any() or not np.isfinite(data[actual.names[1:]].to_numpy()).all():
        raise ValueError("paired field identifiers/values differ")
    return data


def read_paired_field_samples(path: Path, *, sampler: str, coordinate_frame: str | None = None) -> pd.DataFrame:
    if sampler not in {"comsol", "simion"}:
        raise ValueError("explicit paired field sampler required")
    return _read(path, sampler, coordinate_frame)


def read_paired_field_points(path: Path, *, coordinate_frame: str | None = None) -> pd.DataFrame:
    return _read(path, None, coordinate_frame)


def read_planned_field_points(plan: dict, path: Path) -> pd.DataFrame:
    """Read the explicitly named common-point representation (older plans are CSV)."""
    points = plan["sample_points"]
    if points.get("format") == "parquet":
        data = read_paired_field_points(path, coordinate_frame=plan["coordinate_frame"])
    elif "format" not in points:
        data = read_paired_native_wire(path, samples=False)
    else:
        raise ValueError("paired planned point format differs")
    if "count" in points and len(data) != points["count"]:
        raise ValueError("paired planned point count differs")
    return data


def project_paired_points_wire(path: Path, points: pd.DataFrame) -> None:
    """Write scratch wire only; the vendor's binary64 cannot preserve larger IDs."""
    if (tuple(points.columns) != POINTS or (points["point_id"] > 2**53).any()
            or not np.isfinite(points[list(POINTS[1:])].to_numpy()).all()):
        raise ValueError("paired native wire requires finite coordinates and binary64-safe point IDs")
    with path.open("x", encoding="utf-8", newline="") as stream:
        points.to_csv(stream, index=False, float_format="%.17g", lineterminator="\n")
