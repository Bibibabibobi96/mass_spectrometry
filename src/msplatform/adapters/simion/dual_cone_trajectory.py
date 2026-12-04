"""Read recorded SIMION trajectory and terminal CSV without changing source bytes."""
from __future__ import annotations
import csv
import math
from collections import defaultdict
from pathlib import Path
from typing import Iterator


def trajectory_tracks(path: Path, placement) -> dict[int, tuple[list[float], list[float]]]:
    """Read raw workbench positions using the explicitly frozen device pose."""
    from msplatform.contracts.rigid_transform import FramedPosition

    inverse = placement.inverse()
    tracks: dict[int, tuple[list[float], list[float]]] = defaultdict(lambda: ([], []))
    with path.open(encoding="utf-8", newline="") as stream:
        for row in csv.DictReader(stream):
            point = FramedPosition(inverse.from_frame_id, tuple(float(row[axis+"_mm"]) for axis in "xyz"))
            x, y, z = inverse.transform_position(point).coordinates_mm
            tracks[int(row["ion_number"])][0].append(z)
            tracks[int(row["ion_number"])][1].append(math.hypot(x, y))
    return tracks



def read_terminal_rows(path: Path) -> Iterator[dict[str, str]]:
    with path.open(encoding="utf-8", newline="") as stream:
        yield from csv.DictReader(stream)
