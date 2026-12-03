"""One typed per-solver RF response product and its scalar report reference."""
from __future__ import annotations

import copy
import csv
import json
import math
from numbers import Real
from pathlib import Path
from typing import Any

import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import (
    file_record, guarded_input_records, validate_file_record,
)


KIND = 'rf_mass_filter_response_samples'
COLUMNS = ('mass_Th', 'particles', 'transmitted', 'transmission_fraction')
FILENAMES = {'COMSOL': 'mass-response__comsol.parquet', 'SIMION': 'mass-response__simion.parquet',
             'L1': 'mass-response__finite-length.parquet'}
_FIELDS = pa.schema([pa.field('mass_Th', pa.float64(), nullable=False),
    pa.field('particles', pa.int64(), nullable=False), pa.field('transmitted', pa.int64(), nullable=False),
    pa.field('transmission_fraction', pa.float64(), nullable=False)])


def _metadata(solver: str) -> dict:
    if solver not in FILENAMES:
        raise ValueError('Unknown RF response product solver')
    return dict(schema_version=1, kind=KIND, solver=solver,
        units=dict(mass_Th='Th', particles='1', transmitted='1', transmission_fraction='1'),
        grid='strictly_increasing_mass_Th')


def _validate_rows(rows: list[dict[str, Any]]) -> None:
    if not rows:
        raise ValueError('RF response samples must not be empty')
    previous = 0.0
    for row in rows:
        if set(row) != set(COLUMNS):
            raise ValueError('RF response sample columns differ')
        mass, particles, transmitted, fraction = (row[name] for name in COLUMNS)
        if (isinstance(mass, bool) or not isinstance(mass, Real) or not math.isfinite(mass) or mass <= previous
                or isinstance(fraction, bool) or not isinstance(fraction, Real) or not math.isfinite(fraction)
                or not 0 <= fraction <= 1):
            raise ValueError('RF response mass/fraction values are invalid or unordered')
        if (type(particles) is not int or type(transmitted) is not int
                or not 0 < particles <= 2**63-1 or not 0 <= transmitted <= particles):
            raise ValueError('RF response counts must be valid int64 particle populations')
        # Preserve the already deployed response reader's exact count/fraction tolerance.
        if not math.isclose(fraction, transmitted/particles, rel_tol=0.0, abs_tol=1e-12):
            raise ValueError('RF response fraction differs from transmitted/particles')
        previous = mass


def write_response_samples(path: Path, rows: list[dict[str, Any]], *, solver: str) -> dict:
    """Write the sole float64/int64 row payload and return a run-local reference."""
    if path.suffix != '.parquet':
        raise ValueError('RF response product requires a .parquet output')
    _validate_rows(rows)
    metadata = {b'msplatform': json.dumps(_metadata(solver), sort_keys=True).encode()}
    schema = _FIELDS.with_metadata(metadata)
    pq.write_table(pa.Table.from_pylist(rows, schema=schema), path, compression='zstd')
    return response_reference(path, solver=solver)


def response_reference(path: Path, *, solver: str) -> dict:
    """Reference an existing typed checkpoint without writing a second table."""
    rows = read_response_samples(path, solver=solver)
    return dict(schema_version=1, kind=KIND, solver=solver,
        file=file_record(path, 'required_evidence', recorded_path=Path(path.name)),
        row_count=len(rows), columns=list(COLUMNS))


def read_response_samples(path: Path, *, solver: str) -> list[dict[str, Any]]:
    """Decode only the exact current schema, units, solver and numerical types."""
    table = pq.ParquetFile(path).read()
    if not table.schema.remove_metadata().equals(_FIELDS, check_metadata=True) or any(column.null_count for column in table.columns):
        raise ValueError('RF response Parquet columns/types/nullability differ')
    metadata = table.schema.metadata or {}
    if set(metadata) != {b'msplatform'}:
        raise ValueError('RF response Parquet metadata differs')
    value = json.loads(metadata[b'msplatform'])
    if not isinstance(value, dict) or type(value.get('schema_version')) is not int or value != _metadata(solver):
        raise ValueError('RF response Parquet schema/solver/units/grid metadata differs')
    rows = table.to_pylist()
    _validate_rows(rows)
    return rows


def read_response_reference(directory: Path, reference: dict, *, solver: str) -> list[dict[str, Any]]:
    """Verify the scalar report's exact sibling table; never try a CSV fallback."""
    if (not isinstance(reference, dict)
            or set(reference) != {'schema_version', 'kind', 'solver', 'file', 'row_count', 'columns'}
            or type(reference.get('schema_version')) is not int or reference['schema_version'] != 1
            or reference.get('kind') != KIND or reference.get('solver') != solver
            or type(reference.get('row_count')) is not int or reference['row_count'] <= 0
            or reference.get('columns') != list(COLUMNS)):
        raise ValueError('RF response product reference differs')
    record = validate_file_record(reference['file'], 'RF response samples')
    if record.get('retention_role') != 'required_evidence':
        raise ValueError('RF response samples retention role differs')
    name = record['path']
    if not name or '/' in name or '\\' in name or Path(name).suffix != '.parquet':
        raise ValueError('RF response samples must be an explicit sibling Parquet file')
    path = directory/name
    absolute = dict(record, path=str(path.resolve()))
    with guarded_input_records([absolute]):
        rows = read_response_samples(path, solver=solver)
    if len(rows) != reference['row_count']:
        raise ValueError('RF response sample row count differs from reference')
    return rows


def compact_metrics(metrics: dict, reference: dict, rows: list[dict[str, Any]]) -> dict:
    """Keep every scientific scalar while replacing only the two mirrored sample arrays."""
    analysis = metrics['sampled_response_analysis']
    if (analysis['mass_samples_Th'] != [float(row['mass_Th']) for row in rows]
            or analysis['transmission_fraction_samples'] != [float(row['transmission_fraction']) for row in rows]
            or analysis['sample_count'] != len(rows)):
        raise ValueError('Prepared response analysis differs from the canonical response product')
    document = copy.deepcopy(metrics)
    document['schema_version'] = 2
    document['response_samples'] = reference
    for name in ('mass_samples_Th', 'transmission_fraction_samples'):
        del document['sampled_response_analysis'][name]
    return document


def read_recorded_response_csv(path: Path) -> dict[float, dict[str, str]]:
    """Read one mass response and reject duplicate masses."""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        rows = list(csv.DictReader(stream))
    response = {float(row["mass_Th"]): row for row in rows}
    if not response or len(response) != len(rows):
        raise ValueError(f"mass response is empty or contains duplicates: {path}")
    for mass, row in response.items():
        transmission = float(row["transmission_fraction"])
        particles = int(row["particles"])
        transmitted = int(row["transmitted"])
        if (
            not math.isfinite(mass)
            or not math.isfinite(transmission)
            or not 0.0 <= transmission <= 1.0
            or particles <= 0
            or not 0 <= transmitted <= particles
        ):
            raise ValueError(f"mass response contains an invalid value: {path}")
        if not math.isclose(
            transmission,
            transmitted / particles,
            rel_tol=0.0,
            abs_tol=1e-12,
        ):
            raise ValueError(
                f"mass response transmission fraction is inconsistent: {path}"
            )
    return response
