"""Decode the recorded native PA-local electric-field observation wire format."""
from __future__ import annotations

import re
from pathlib import Path

import numpy as np


FIELD_PATTERN = re.compile(
    r"^FIELD_(.+)_PA_LOCAL_E_V_PER_MM="
    r"([-+0-9.eE]+),([-+0-9.eE]+),([-+0-9.eE]+)$"
)


def read_field_report(path: Path) -> dict[str, np.ndarray]:
    values: dict[str, np.ndarray] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        match = FIELD_PATTERN.match(line)
        if match:
            values[match.group(1)] = np.asarray(match.groups()[1:], dtype=float)
    if not values:
        raise ValueError(f"Field report contains no samples: {path}")
    return values
