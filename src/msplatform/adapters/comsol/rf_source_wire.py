"""Materialize MATLAB's private RF source transport from an admitted particle table."""

from __future__ import annotations

import csv
from pathlib import Path
import re
from tempfile import NamedTemporaryFile

from msplatform.io.file_identity import file_sha256
from msplatform.particle_release.state_table import CANONICAL_COLUMNS, read_release_state_table


def materialize_rf_source_wire(
    canonical_source: Path, expected_source_sha256: str, destination: Path,
) -> Path:
    """Write a transient solver wire file, never a second scientific source.

    Caller owns the private run directory and holds the authoritative source
    guard through preflight and this conversion.
    """
    if re.fullmatch(r"[0-9A-Fa-f]{64}", expected_source_sha256) is None:
        raise ValueError("COMSOL RF source requires its preflight SHA-256")
    source = canonical_source.resolve(strict=True)
    target = destination.parent.resolve(strict=True) / destination.name
    if source.suffix != ".parquet" or target.suffix.lower() != ".csv":
        raise ValueError("COMSOL RF wire requires Parquet source and private CSV destination")
    if target.exists() or target.is_symlink():
        raise FileExistsError(target)
    expected = expected_source_sha256.upper()
    if file_sha256(source) != expected:
        raise ValueError("COMSOL RF source differs from preflight SHA-256")
    rows = read_release_state_table(source)
    scratch = None
    try:
        with NamedTemporaryFile(
            mode="w", encoding="ascii", newline="", dir=target.parent,
            prefix=f".{target.name}.", suffix=".tmp", delete=False,
        ) as stream:
            scratch = Path(stream.name)
            writer = csv.DictWriter(stream, fieldnames=CANONICAL_COLUMNS, lineterminator="\n")
            writer.writeheader()
            writer.writerows(rows)
        if file_sha256(source) != expected:
            raise ValueError("COMSOL RF source changed while materializing its wire")
        scratch.replace(target)
    finally:
        if scratch is not None:
            scratch.unlink(missing_ok=True)
    return target
