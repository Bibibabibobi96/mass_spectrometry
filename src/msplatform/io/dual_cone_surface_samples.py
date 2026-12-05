"""Canonical typed SIMION fractional-surface sample table, in grid units."""

import math

import pyarrow as pa

from msplatform.io.scientific_parquet import iter_rows, publish_rows

COLUMNS = ("x_gu", "y_gu", "z_gu", "offset_x_gu", "offset_y_gu", "offset_z_gu")
SCHEMA = pa.schema(
    [pa.field(name, pa.int64(), nullable=False) for name in COLUMNS[:3]]
    + [pa.field(name, pa.float64()) for name in COLUMNS[3:]],
    metadata={b"msplatform": b"dual_cone_fractional_surface_samples_v1;units=gu;null=no_offset"},
)


def _require_samples(rows):
    observed = False
    for row in rows:
        observed = True
        if len(row) != 6 or any(type(value) is not int or not 0 <= value < 2**63 for value in row[:3]):
            raise ValueError("invalid fractional-surface grid index")
        if any(value is not None and (type(value) is not float or not math.isfinite(value)) for value in row[3:]):
            raise ValueError("invalid fractional-surface offset")
        yield row
    if not observed:
        raise ValueError("dual-cone fractional surface requires observed samples")


def write_surface_samples(path, rows):
    publish_rows(path, SCHEMA, (dict(zip(COLUMNS, row, strict=True)) for row in _require_samples(rows)))


def read_surface_samples(path):
    return list(_require_samples(tuple(row[column] for column in COLUMNS) for row in iter_rows(path, SCHEMA)))
