"""Pure aperture selectors and bounded recorded-crossing statistics."""

from __future__ import annotations
from msplatform.analysis import ip_prism_phase_space as phase_space


def _crossings(case: dict, planes: dict) -> dict:
    result = {}
    known = {p["z_mm"]: p["name"] for p in case["declared_planes"]}
    maximum_gap = case["case"]["sample_interval_us"] + case["case"]["maximum_step_us"]
    for name, z in planes.items():
        if z in known:
            result[name] = case["planes"][known[z]]
        else:
            plane = dict(origin_mm=[0, 0, z], normal=[0, 0, -1])
            result[name] = {
                pid: row
                for pid, track in case["tracks"].items()
                if (row := phase_space.normal_crossing(track, plane, maximum_gap)) is not None
            }
    return result


def _stats(rows: list, mass: float) -> dict:
    values = phase_space.compute_crossing_statistics(rows, mass)
    if len(rows) < 2:
        # Means and observed count remain defined, packet widths do not.
        values = {
            k: None
            if k.startswith(("sigma_", "emittance_", "central")) or k in {"time_sigma_ns", "time_range_ns"}
            else v
            for k, v in values.items()
        }
    return values


def _selected_ids(rows: dict, aperture: dict) -> set[int]:
    cx, cy = aperture["center_mm"][:2]
    shape = aperture["shape"]
    width = aperture["radius_mm"] if shape == "circle" else aperture["half_widths_mm"][1]
    half_x = None if shape == "circle" else aperture["half_widths_mm"][0]
    return {
        pid
        for pid, row in rows.items()
        if phase_space.aperture_accepts(row["x_mm"] - cx, row["y_mm"] - cy, width, shape, half_x)
    }
