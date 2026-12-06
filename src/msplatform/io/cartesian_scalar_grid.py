"""One canonical HDF5 voltage grid, independent of solver and artifact ownership."""
from __future__ import annotations

from collections.abc import Iterable, Iterator, Mapping
import hashlib
import json
import math
from pathlib import Path
import tempfile
from typing import Any

import h5py
import numpy as np

from msplatform.io.file_identity import publish_new_file


CARTESIAN_SCALAR_GRID_FORMAT = "cartesian_scalar_voltage_grid_v1"
MAX_BLOCK_POINTS = 1_048_576
_NODE_ORDER = "x_fast"
_POTENTIAL_DTYPE = np.dtype("<f8")
_MASK_DTYPE = np.dtype("u1")
_ROLES = {"raw", "filled"}


def _header(grid: Mapping[str, Any], sample_role: str) -> dict[str, Any]:
    frame = grid.get("frame_id")
    if not isinstance(frame, str) or not frame.strip():
        raise ValueError("Cartesian scalar grid requires an explicit frame")
    if sample_role not in _ROLES:
        raise ValueError("Cartesian scalar grid requires a raw or filled role")
    result = dict(frame_id=frame, sample_role=sample_role, node_order=_NODE_ORDER,
                  coordinate_unit="mm", potential_unit="V")
    for key in ("origin_mm", "pitch_mm", "dimensions"):
        values = grid.get(key)
        if not isinstance(values, (tuple, list)) or len(values) != 3:
            raise ValueError("Cartesian scalar grid requires xyz " + key)
        if key == "dimensions":
            if any(type(n) is not int or n <= 0 for n in values):
                raise ValueError("Cartesian scalar grid dimensions must be positive integers")
            result[key] = list(values)
        else:
            if any(type(v) not in (int, float) or not math.isfinite(v) for v in values):
                raise ValueError("Cartesian scalar grid coordinates must be finite")
            if key == "pitch_mm" and any(v <= 0 for v in values):
                raise ValueError("Cartesian scalar grid pitch must be positive")
            result[key] = list(map(float, values))
    count = math.prod(result["dimensions"])
    if count > 2**63 - 1 or ("point_count" in grid
            and (type(grid["point_count"]) is not int or count != grid["point_count"])):
        raise ValueError("Cartesian scalar grid point count differs")
    result["point_count"] = count
    return result


def _text(document: Mapping[str, Any]) -> str:
    return json.dumps(document, sort_keys=True, ensure_ascii=False, allow_nan=False, separators=(",", ":"))


def _mask_digest(header: Mapping[str, Any]):
    identity = _text(dict(dimensions=header["dimensions"], node_order=_NODE_ORDER))
    return hashlib.sha256(b"cartesian_scalar_valid_mask_v1\0" + identity.encode("utf-8") + b"\0")


def _block_limit(block_points: int, count: int) -> int:
    if type(block_points) is not int or not 1 <= block_points <= MAX_BLOCK_POINTS:
        raise ValueError("Cartesian scalar grid block size is outside its supported range")
    return min(block_points, count)


def _values(voltage: np.ndarray, valid: np.ndarray, *, remaining: int, block_limit: int) -> None:
    if (not isinstance(voltage, np.ndarray) or voltage.dtype != _POTENTIAL_DTYPE or voltage.ndim != 1
            or not isinstance(valid, np.ndarray) or valid.dtype != _MASK_DTYPE
            or valid.shape != voltage.shape or not 1 <= len(voltage) <= min(remaining, block_limit)):
        raise ValueError("Cartesian scalar grid block shape or dtype differs")
    if np.any(valid > 1) or not np.isfinite(voltage).all() or np.any(voltage[valid == 0] != 0.0):
        raise ValueError("Cartesian scalar grid requires binary validity and finite voltage with zero invalid storage")


def write_cartesian_scalar_grid(
    path: Path, *, grid: Mapping[str, Any], sample_role: str,
    blocks: Iterable[tuple[np.ndarray, np.ndarray]], block_points: int,
) -> str:
    """Atomically publish ordered x-fast (float64 V, uint8 valid) blocks; return mask SHA-256."""
    path = Path(path)
    header = _header(grid, sample_role)
    count = header["point_count"]
    size = _block_limit(block_points, count)
    if path.suffix != ".h5":
        raise ValueError("Cartesian scalar grid requires an explicit .h5 path")
    digest = _mask_digest(header)
    with tempfile.NamedTemporaryFile(dir=path.parent, prefix=".scalar-grid-", suffix=".h5", delete=False) as staged:
        temporary = Path(staged.name)
    try:
        with h5py.File(temporary, "w") as data:
            data.attrs["format"] = CARTESIAN_SCALAR_GRID_FORMAT
            data.attrs["grid"] = _text(header)
            voltage = data.create_dataset("potential_v", (count,), dtype=_POTENTIAL_DTYPE,
                                          chunks=(size,), compression="gzip", compression_opts=1)
            mask = data.create_dataset("valid", (count,), dtype=_MASK_DTYPE,
                                       chunks=(size,), compression="gzip", compression_opts=1)
            offset = 0
            for values, valid in blocks:
                _values(values, valid, remaining=count - offset, block_limit=size)
                stop = offset + len(values)
                voltage[offset:stop], mask[offset:stop] = values, valid
                digest.update(valid.tobytes())
                offset = stop
            if offset != count:
                raise ValueError("Cartesian scalar grid stream is incomplete")
            result = digest.hexdigest().upper()
            data.attrs["mask_sha256"] = result
        publish_new_file(temporary, path)
        return result
    finally:
        temporary.unlink(missing_ok=True)


def _local_array(data: h5py.File, name: str, *, dtype: np.dtype, count: int) -> h5py.Dataset:
    if not isinstance(data.get(name, getlink=True), h5py.HardLink):
        raise ValueError("Cartesian scalar grid dataset must be local: " + name)
    dataset = data[name]
    if (not isinstance(dataset, h5py.Dataset) or dataset.is_virtual or dataset.external
            or dataset.dtype != dtype or dataset.shape != (count,) or not dataset.chunks
            or dataset.chunks[0] > MAX_BLOCK_POINTS):
        raise ValueError("Cartesian scalar grid dataset shape or dtype differs: " + name)
    filters = dataset.id.get_create_plist()
    if [filters.get_filter(i)[0] for i in range(filters.get_nfilters())] != [h5py.h5z.FILTER_DEFLATE]:
        raise ValueError("Cartesian scalar grid dataset filters differ: " + name)
    return dataset


def iter_cartesian_scalar_grid(
    path: Path, *, grid: Mapping[str, Any], sample_role: str, block_points: int,
    expected_mask_sha256: str,
) -> Iterator[tuple[np.ndarray, np.ndarray]]:
    """Read verified ordered blocks; callers must exhaust the iterator before committing outputs.

    The owner supplies a guarded file record and the expected mask identity.
    Iteration checks the scientific bytes against that identity independently.
    """
    header = _header(grid, sample_role)
    count = header["point_count"]
    size = _block_limit(block_points, count)
    digest = _mask_digest(header)
    if Path(path).suffix != ".h5":
        raise ValueError("Cartesian scalar grid requires an explicit .h5 path")
    with h5py.File(path, "r") as data:
        if (set(data) != {"potential_v", "valid"} or set(data.attrs) != {"format", "grid", "mask_sha256"}
                or data.attrs["format"] != CARTESIAN_SCALAR_GRID_FORMAT or data.attrs["grid"] != _text(header)):
            raise ValueError("Cartesian scalar grid format or geometry differs")
        if data.attrs["mask_sha256"] != expected_mask_sha256:
            raise ValueError("Cartesian scalar grid recorded mask identity differs")
        voltage = _local_array(data, "potential_v", dtype=_POTENTIAL_DTYPE, count=count)
        mask = _local_array(data, "valid", dtype=_MASK_DTYPE, count=count)
        for offset in range(0, count, size):
            stop = min(offset + size, count)
            values, valid = voltage[offset:stop], mask[offset:stop]
            _values(values, valid, remaining=count - offset, block_limit=size)
            digest.update(valid.tobytes())
            yield values, valid
        if digest.hexdigest().upper() != expected_mask_sha256:
            raise ValueError("Cartesian scalar grid computed mask identity differs")
