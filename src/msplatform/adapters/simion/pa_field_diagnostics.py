"""Read-only ordinary-PA node stencils, distinct from SIMION Fly force sampling."""
from __future__ import annotations

import math
from contextlib import contextmanager
from pathlib import Path

import numpy as np

from msplatform.adapters.simion.standalone_pa_composition import HEADER, read_pa_header


def probe_pa(raw: np.ndarray, header, box_mm: list, point_mm: list) -> dict:
    """Nearest-node seven-point central stencil, including exact x reflection.

    Return explicit invalid reasons if any stencil node is outside or electrode.
    No interpolation, nearest-node potential correction or conductor crossing.
    """
    point = np.asarray(point_mm, float)
    if point.shape != (3,) or not np.isfinite(point).all():
        return dict(status="invalid", reason="nonfinite_probe_position")
    origin = np.asarray(box_mm[:3], float)
    pitch = np.array([header.dx_mm, header.dy_mm, header.dz_mm])
    dimensions = np.array([header.nx, header.ny, header.nz])
    mirrored = header.symmetry == 1 and header.raw_mirror & 7 == 1 and origin[0] == 0
    if not mirrored:
        raise ValueError("theory PA probe requires declared planar x mirror")
    if np.any(np.abs(point[:1]) > box_mm[3]) or np.any(point[1:] < origin[1:]) or np.any(point[1:] > box_mm[4:]):
        return dict(status="invalid", reason="probe_outside_pa")
    # Signed x index permits a centered stencil through the x=0 symmetry plane.
    index = np.rint((point-origin)/pitch).astype(int)
    center = origin+index*pitch
    samples = []
    for delta in ([0, 0, 0], [1, 0, 0], [-1, 0, 0], [0, 1, 0], [0, -1, 0], [0, 0, 1], [0, 0, -1]):
        node = index+delta
        node[0] = abs(node[0])
        if np.any(node < 0) or np.any(node >= dimensions):
            return dict(status="invalid", reason="stencil_outside_pa")
        value = float(raw[node[2], node[1], node[0]])
        if not math.isfinite(value):
            return dict(status="invalid", reason="nonfinite_pa_stencil")
        if value > header.max_voltage:
            return dict(status="invalid", reason="electrode_in_stencil")
        samples.append(value)
    potential = samples[0]
    result = dict(status="valid", reason=None, potential_v=potential)
    for a, axis in enumerate("xyz"):
        plus, minus = samples[1+2*a:3+2*a]
        result[f"e{axis}_v_per_mm"] = -(plus-minus)/(2*pitch[a])
        result[f"d2v_d{axis}2_v_per_mm2"] = (plus-2*potential+minus)/pitch[a]**2
        result[f"node_{axis}_mm"] = float(center[a])
        result[f"node_offset_{axis}_mm"] = float(center[a]-point[a])
    result["laplacian_v_per_mm2"] = sum(result[f"d2v_d{a}2_v_per_mm2"] for a in "xyz")
    return result


def probe_lens_axis(raw: np.ndarray, header, prepared: dict, planes: list[dict], step_mm: float) -> list[dict]:
    """Sample the declared nominal axis; nearest nodes are diagnostics, not Fly forces.

    Keep every requested position, including repeated nearest nodes and invalid
    stencils. The endpoint is included even when the interval is not step-aligned.
    """
    checks = prepared["geometry_checks"]
    start, stop = float(prepared["exit_z_mm"]), float(planes[-1]["z_mm"])
    y = float(checks["nominal_y_mm"])
    if not all(math.isfinite(v) for v in (start, stop, y, step_mm)) or step_mm <= 0 or stop >= start:
        raise ValueError("lens axis requires finite descending endpoints and positive probe_step_mm")
    count = int(math.floor((start-stop)/step_mm))
    z_values = start-np.arange(count+1)*step_mm
    if z_values[-1] > stop:
        z_values = np.append(z_values, stop)
    origin = np.asarray(checks["box_mm"][:3], float)
    pitch = np.array([header.dx_mm, header.dy_mm, header.dz_mm])
    rows = []
    for index, z in enumerate(z_values):
        point = np.array([0., y, float(z)])
        node = origin+np.rint((point-origin)/pitch)*pitch
        row = dict(sample_index=index)
        for axis, value, center in zip("xyz", point, node):
            row[f"requested_{axis}_mm"] = float(value)
            row[f"node_{axis}_mm"] = float(center)
            row[f"node_offset_{axis}_mm"] = float(center-value)
        row.update(probe_pa(raw, header, checks["box_mm"], point.tolist()))
        rows.append(row)
    return rows


@contextmanager
def open_diagnostic_pa(path: Path, prepared: dict, expected_pitch: list):
    """Read the original ordinary PA; never hash its full native payload."""
    header = read_pa_header(path)
    checks = prepared["geometry_checks"]
    if [header.nx, header.ny, header.nz] != checks["grid_dimensions"] or [header.dx_mm, header.dy_mm, header.dz_mm] != expected_pitch:
        raise ValueError("theory PA geometry/pitch mismatch")
    raw = np.memmap(path, dtype="<f8", mode="r", offset=HEADER.size, shape=(header.nz, header.ny, header.nx))
    try:
        yield header, raw
    finally:
        raw._mmap.close()
