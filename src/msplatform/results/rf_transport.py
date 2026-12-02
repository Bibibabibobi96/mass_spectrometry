"""Canonical RF recorded-row CSV decoding; no solver execution or policy."""
from __future__ import annotations

import csv
from pathlib import Path


def read_rf_transport_rows(path: Path) -> list[dict[str, str]]:
    """Decode current canonical CSV rows without coercing lexical particle IDs.

    The caller selects/authenticates the record; reading does not certify native
    loss, source closure, acceptance or scientific qualification.
    """
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    if not rows:
        raise ValueError(f"CSV is empty: {path}")
    return rows
