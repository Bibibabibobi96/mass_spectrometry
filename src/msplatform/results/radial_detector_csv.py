"""Read the exact completed radial detector CSV protocol without interpreting loss."""
from __future__ import annotations

import csv
from pathlib import Path


def read_hit_tof_us(particle_csv: Path) -> list[float]:
    """Select only recorded Hit text equal to true, retaining source row order."""
    tof = []
    with particle_csv.open("r", encoding="utf-8-sig", newline="") as stream:
        for row in csv.DictReader(stream):
            if str(row["Hit"]).lower() == "true":
                tof.append(float(row["TofUs"]))
    return tof
