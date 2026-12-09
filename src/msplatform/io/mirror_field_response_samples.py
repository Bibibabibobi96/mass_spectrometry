"""Decode recorded regular x-z mirror response samples without selecting physics controls."""
from __future__ import annotations

import csv
import math
from pathlib import Path
from typing import Sequence

import numpy as np
import pyarrow as pa
from msplatform.io.scientific_parquet import iter_rows, publish_rows


class MirrorResponseSamplesError(ValueError):
    """The recorded mirror response samples violate their exact table contract."""


def _schema(groups: Sequence[str]) -> pa.Schema:
    columns = ["x_mm", "z_mm", "is_electrode"]
    for group in groups:
        columns.extend([f"{group}_potential_v", *(f"{group}_e{axis}_v_per_mm" for axis in "xyz")])
    return pa.schema([pa.field(name, pa.bool_() if name == "is_electrode" else pa.float64(), nullable=False)
                      for name in columns])


def read_mirror_field_response_samples(
    path: Path,
    *,
    groups: Sequence[str],
) -> dict[str, np.ndarray]:
    """Load the canonical regular-grid response CSV.

    Required columns are ``x_mm,z_mm,is_electrode`` followed by
    ``<group>_potential_v`` and ``<group>_e{x,y,z}_v_per_mm`` for every B--E
    group.  Every Cartesian grid point must occur exactly once.
    """

    required = {"x_mm", "z_mm", "is_electrode"}
    for group in groups:
        required.add(f"{group}_potential_v")
        required.update(f"{group}_e{axis}_v_per_mm" for axis in "xyz")
    try:
        if path.suffix.lower() == ".parquet":
            raw_rows = list(iter_rows(path, _schema(groups)))
        else:
            with path.open(newline="", encoding="utf-8") as stream:
                reader = csv.DictReader(stream)
                if reader.fieldnames is None or set(reader.fieldnames) != required:
                    raise MirrorResponseSamplesError("response basis CSV columns differ from the canonical schema")
                raw_rows = list(reader)
    except OSError as exc:
        raise MirrorResponseSamplesError(f"response basis CSV is unreadable: {path}") from exc
    if not raw_rows:
        raise MirrorResponseSamplesError("response basis CSV is empty")

    def finite(text: str, label: str) -> float:
        try:
            value = float(text)
        except (TypeError, ValueError) as exc:
            raise MirrorResponseSamplesError(f"{label} is not numeric") from exc
        if not math.isfinite(value):
            raise MirrorResponseSamplesError(f"{label} is non-finite")
        return value

    parsed: dict[tuple[float, float], tuple[bool, list[list[float]]]] = {}
    for row in raw_rows:
        x = finite(row["x_mm"], "x_mm")
        z = finite(row["z_mm"], "z_mm")
        key = (x, z)
        if key in parsed:
            raise MirrorResponseSamplesError(f"duplicate response grid point: {key}")
        mask_text = str(row["is_electrode"]).strip().lower()
        if mask_text not in {"0", "1", "false", "true"}:
            raise MirrorResponseSamplesError("is_electrode must be 0/1 or false/true")
        values = []
        for group in groups:
            values.append([
                finite(row[f"{group}_potential_v"], f"{group} potential"),
                *(finite(row[f"{group}_e{axis}_v_per_mm"], f"{group} E{axis}") for axis in "xyz"),
            ])
        parsed[key] = (mask_text in {"1", "true"}, values)
    x_values = np.asarray(sorted({key[0] for key in parsed}), dtype=float)
    z_values = np.asarray(sorted({key[1] for key in parsed}), dtype=float)
    if len(parsed) != len(x_values) * len(z_values):
        raise MirrorResponseSamplesError("response basis CSV does not contain a complete regular x-z grid")
    potential = np.empty((len(x_values), len(z_values), len(groups)), dtype=float)
    field = np.empty((*potential.shape, 3), dtype=float)
    mask = np.empty((len(x_values), len(z_values)), dtype=bool)
    for ix, x in enumerate(x_values):
        for iz, z in enumerate(z_values):
            electrode, values = parsed[(float(x), float(z))]
            mask[ix, iz] = electrode
            array = np.asarray(values, dtype=float)
            potential[ix, iz, :] = array[:, 0]
            field[ix, iz, :, :] = array[:, 1:]
    return dict(x_mm=x_values, z_mm=z_values, potential_v=potential, field_v_per_mm=field, electrode_mask=mask)


def write_mirror_field_response_samples(source: Path | dict[str, np.ndarray], output_parquet: Path, *, groups: Sequence[str]) -> None:
    """Use decoded canonical values or validate the transient wire grid before publishing canonical Parquet."""
    values = source if isinstance(source, dict) else read_mirror_field_response_samples(Path(source), groups=groups)
    def rows():
        for ix, x in enumerate(values["x_mm"]):
            for iz, z in enumerate(values["z_mm"]):
                row = dict(x_mm=float(x), z_mm=float(z), is_electrode=bool(values["electrode_mask"][ix, iz]))
                for j, group in enumerate(groups):
                    row[f"{group}_potential_v"] = float(values["potential_v"][ix, iz, j])
                    for k, axis in enumerate("xyz"):
                        row[f"{group}_e{axis}_v_per_mm"] = float(values["field_v_per_mm"][ix, iz, j, k])
                yield row
    publish_rows(Path(output_parquet), _schema(groups), rows())
