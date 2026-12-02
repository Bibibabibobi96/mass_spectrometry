"""Read SIMION detector crossings and adapt them to neutral census analysis."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd

from msplatform.analysis.detector_census import analyze_detector_census
from msplatform.adapters.simion import ion_table as simion_ion_table


DETECTOR_PATTERN = re.compile(
    r"TRACE: detector_crossing ion=(\d+) "
    r"t=([-+0-9.eE]+) x=([-+0-9.eE]+) y=([-+0-9.eE]+) "
    r"z=([-+0-9.eE]+) r=([-+0-9.eE]+) zmax=([-+0-9.eE]+)"
)
CROSSING_COLUMNS = [
    "Ion", "MassAmu", "ChargeState", "X0Mm", "Y0Mm", "Z0Mm", "EnergyEv",
    "TofUs", "InstrumentTimeUs", "XMm", "YMm", "RadiusMm", "ZmaxMm",
]


def read_detector_census(
    log_path: Path,
    ion_path: Path,
    *,
    allow_incomplete_census: bool,
) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Read one ION cohort and its unique raw detector-crossing records.

    Times are converted from SIMION instrument time to birth-relative TOF in
    microseconds; positions remain in millimetres. No hit, loss or peak claim is
    inferred. Empty or partial censuses fail unless explicitly allowed.
    """
    initial = simion_ion_table.read_ion_table(ion_path).set_index("Ion", drop=False)
    if not np.all(np.isfinite(initial.to_numpy(dtype=float))):
        raise ValueError("ION source contains non-finite values")
    rows: list[dict[str, Any]] = []
    observed_ids: set[int] = set()
    for line in log_path.read_text(encoding="utf-8", errors="replace").splitlines():
        match = DETECTOR_PATTERN.search(line)
        if not match:
            if "TRACE: detector_crossing" in line:
                raise ValueError(f"Malformed detector crossing in {log_path}: {line}")
            continue
        ion = int(match.group(1))
        if ion not in initial.index:
            raise ValueError(f"Detector crossing references absent ion {ion}")
        if ion in observed_ids:
            raise ValueError(f"Duplicate detector crossing for ion {ion}")
        observed_ids.add(ion)
        source = initial.loc[ion]
        event = np.asarray([float(match.group(index)) for index in range(2, 8)])
        if not np.all(np.isfinite(event)):
            raise ValueError(f"Detector crossing contains non-finite values for ion {ion}")
        radius = float(match.group(6))
        if radius < 0 or float(match.group(2)) <= float(source["TobUs"]):
            raise ValueError(f"Invalid detector radius or birth-relative TOF for ion {ion}")
        rows.append(
            {
                "Ion": ion,
                "MassAmu": float(source["MassAmu"]),
                "ChargeState": int(source["ChargeState"]),
                "X0Mm": float(source["X0Mm"]),
                "Y0Mm": float(source["Y0Mm"]),
                "Z0Mm": float(source["Z0Mm"]),
                "EnergyEv": float(source["EnergyEv"]),
                "TofUs": float(match.group(2)) - float(source["TobUs"]),
                "InstrumentTimeUs": float(match.group(2)),
                "XMm": float(match.group(3)),
                "YMm": float(match.group(4)),
                "RadiusMm": radius,
                "ZmaxMm": float(match.group(7)),
            }
        )
    crossings = pd.DataFrame(rows, columns=CROSSING_COLUMNS)
    if crossings.empty and not allow_incomplete_census:
        raise ValueError(f"No detector_crossing records found in {log_path}")
    if (
        len(crossings) != len(initial)
        or (not crossings.empty and crossings["Ion"].nunique() != len(initial))
    ) and not allow_incomplete_census:
        raise ValueError(
            "Incomplete detector-plane census: "
            f"emitted={len(initial)}, crossings={len(crossings)}, "
            f"unique_ions={crossings['Ion'].nunique() if not crossings.empty else 0}"
        )
    return initial, crossings


def analyze_simion_log(
    log_path: Path,
    ion_path: Path,
    *,
    mode: str,
    distribution: str,
    detector_radius_mm: float,
    allow_incomplete_census: bool,
) -> tuple[pd.DataFrame, dict[str, Any]]:
    """Adapt SIMION files to the canonical detector-census result.

    The caller owns detector selection. Missing events remain unobserved source
    members, and birth-relative Gaussian proxies are not resolution claims.
    """
    initial, crossings = read_detector_census(
        log_path, ion_path, allow_incomplete_census=allow_incomplete_census
    )
    return analyze_detector_census(
        initial,
        crossings,
        log_path=log_path,
        ion_path=ion_path,
        mode=mode,
        distribution=distribution,
        detector_radius_mm=detector_radius_mm,
        allow_incomplete_census=allow_incomplete_census,
    )
