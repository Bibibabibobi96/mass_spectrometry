"""Decode selected SIMION TRACE observations without native execution."""
from __future__ import annotations
from pathlib import Path
import re
import numpy as np
import pandas as pd


TRACE_PATTERN = re.compile(
    r"^TRACE: (?P<particle_id>\d+),(?P<time_us>[-+0-9.eE]+),"
    r"(?P<x_mm>[-+0-9.eE]+),(?P<y_mm>[-+0-9.eE]+),"
    r"(?P<z_mm>[-+0-9.eE]+),(?P<vx_mm_us>[-+0-9.eE]+),"
    r"(?P<vy_mm_us>[-+0-9.eE]+),(?P<vz_mm_us>[-+0-9.eE]+),"
    r"(?P<instance>\d+),(?P<event>\w+)$"
)
CROSSING_PATTERN = re.compile(
    r"^TRACE: detector_crossing ion=(?P<particle_id>\d+) "
    r"t=(?P<time_us>[-+0-9.eE]+) x=(?P<x_mm>[-+0-9.eE]+) "
    r"y=(?P<y_mm>[-+0-9.eE]+) z=(?P<z_mm>[-+0-9.eE]+) "
    r"r=(?P<radius_mm>[-+0-9.eE]+) zmax=(?P<zmax_mm>[-+0-9.eE]+)$"
)


def parse_simion_log(path: Path, particle_ids: set[int]) -> pd.DataFrame:
    rows: list[dict[str, float | int | str]] = []
    crossings: list[dict[str, float | int | str]] = []
    for line in path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = TRACE_PATTERN.match(line)
        if match and int(match["particle_id"]) in particle_ids:
            row: dict[str, float | int | str] = {
                key: float(value)
                for key, value in match.groupdict().items()
                if key not in {"particle_id", "instance", "event"}
            }
            row.update(
                particle_id=int(match["particle_id"]),
                instance=int(match["instance"]),
                event=match["event"],
            )
            rows.append(row)
            continue
        match = CROSSING_PATTERN.match(line)
        if match and int(match["particle_id"]) in particle_ids:
            crossings.append(
                {
                    "particle_id": int(match["particle_id"]),
                    "time_us": float(match["time_us"]),
                    "x_mm": float(match["x_mm"]),
                    "y_mm": float(match["y_mm"]),
                    "z_mm": float(match["z_mm"]),
                    "vx_mm_us": np.nan,
                    "vy_mm_us": np.nan,
                    "vz_mm_us": np.nan,
                    "instance": 4,
                    "event": "detector_crossing",
                    "zmax_mm": float(match["zmax_mm"]),
                }
            )
    if not rows or not crossings:
        raise ValueError(f"Missing selected TRACE rows or detector crossings in {path}")
    frame = pd.concat([pd.DataFrame(rows), pd.DataFrame(crossings)], ignore_index=True)
    return frame.sort_values(["particle_id", "time_us"]).reset_index(drop=True)
