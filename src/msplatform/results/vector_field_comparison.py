"""Typed paired vector samples; native sample CSV inputs remain separate evidence."""
from __future__ import annotations

from decimal import Decimal
import json
from pathlib import Path
from typing import Any, Mapping, Sequence

import numpy as np
import pandas as pd
import pyarrow as pa
import pyarrow.parquet as pq

from msplatform.io.manifest_records import file_record, validate_file_record, verify_record

KIND = "vector_field_sample_comparison"
FILENAME = "accelerator_vector_field_comparison.parquet"
_KEYS = {"static_point_id": ["point_id", "x_mm", "y_mm", "z_mm"],
         "trajectory": ["particle_id", "time_us", "x_mm", "y_mm", "z_mm"]}


def _schema(columns: Sequence[str], sample_contract: str) -> pa.Schema:
    if not isinstance(sample_contract, str) or sample_contract not in _KEYS:
        raise ValueError("unsupported vector comparison sample contract")
    expected = _KEYS[sample_contract] + [f"{axis}_V_per_m_{side}"
        for side in ("COMSOL", "SIMION") for axis in ("Ex", "Ey", "Ez")]
    if len(columns) != len(expected) or set(columns) != set(expected):
        raise ValueError("vector comparison product fields differ from the selected sample contract")
    identifier = _KEYS[sample_contract][0]
    return pa.schema([pa.field(name, pa.int64() if name == identifier else pa.float64(), nullable=False)
                      for name in columns])


def _units(columns):
    return {name: "1" if name in {"point_id", "particle_id"} else "us" if name == "time_us"
            else "mm" if name in {"x_mm", "y_mm", "z_mm"} else "V/m" for name in columns}


def _time(sample_contract):
    return (None if sample_contract == "static_point_id" else
            {"kind": "recorded_sample_time", "unit": "us", "clock_qualification": "unspecified"})


def write_vector_field_comparison(directory: Path, frame: pd.DataFrame, *, sample_contract: str,
                                   source_records: Mapping[str, Any]) -> dict[str, Any]:
    """Store the one existing merged table with lossless binary64 quantities/int64 keys."""
    schema = _schema(list(frame.columns), sample_contract)
    if not isinstance(source_records, Mapping) or set(source_records) != {"COMSOL", "SIMION"}:
        raise ValueError("vector comparison requires the two selected source identities")
    for label, record in source_records.items():
        validate_file_record(record, label + " vector source")
    identifier = _KEYS[sample_contract][0]
    ids = []
    for value in frame[identifier]:
        if (isinstance(value, (bool, np.bool_)) or isinstance(value, (float, np.floating)) and abs(value) >= 2**53):
            raise ValueError("vector sample identifier has no exact integer encoding")
        number = Decimal(str(value))
        if not number.is_finite() or number != number.to_integral_value() or not -(2**63) <= number <= 2**63 - 1:
            raise ValueError("vector sample identifier must fit int64 exactly")
        ids.append(int(number))
    arrays = []
    for field in schema:
        values = ids if field.name == identifier else frame[field.name].to_numpy(dtype=np.float64)
        if field.name != identifier and not np.isfinite(values).all():
            raise ValueError("vector comparison observations must be finite")
        arrays.append(pa.array(values, type=field.type, safe=True))
    metadata = {"schema_version": 1, "kind": KIND, "sample_contract": sample_contract,
                "keys": _KEYS[sample_contract], "units": _units(schema.names),
                "source_records": dict(source_records), "time_reference": _time(sample_contract),
                "coordinate_reference": "identical_recorded_coordinates_unspecified_frame_qualification",
                "claim_scope": "descriptive_sample_comparison_no_new_qualification"}
    schema = schema.with_metadata({b"msplatform": json.dumps(metadata, allow_nan=False, sort_keys=True).encode()})
    table = pa.Table.from_arrays(arrays, schema=schema)
    path = directory / FILENAME
    pq.write_table(table, path)
    return dict(file_record(path, recorded_path=Path(FILENAME)), schema_version=1, kind=KIND,
                status="complete", rows=table.num_rows, sample_contract=sample_contract)


def read_vector_field_comparison(directory: Path, reference: Mapping[str, Any], *,
                                  columns: Sequence[str] | None = None) -> pa.Table:
    """Verify a current table reference and project columns, without CSV fallback."""
    if (not isinstance(reference, Mapping) or type(reference.get("schema_version")) is not int
            or reference["schema_version"] != 1 or reference.get("kind") != KIND
            or reference.get("path") != FILENAME or reference.get("status") != "complete"
            or type(reference.get("rows")) is not int or reference["rows"] < 0):
        raise ValueError("invalid vector comparison product reference")
    validate_file_record(reference, "vector comparison")
    path = directory / FILENAME
    verify_record("vector comparison", dict(reference, path=str(path)))
    actual = pq.read_schema(path)
    metadata = json.loads((actual.metadata or {}).get(b"msplatform", b"{}"))
    sample_contract = reference.get("sample_contract")
    expected = _schema(actual.names, sample_contract)
    if (not isinstance(metadata, Mapping) or not actual.equals(expected, check_metadata=False) or type(metadata.get("schema_version")) is not int
            or metadata["schema_version"] != 1 or metadata.get("kind") != KIND
            or metadata.get("sample_contract") != sample_contract or metadata.get("keys") != _KEYS[sample_contract]
            or metadata.get("units") != _units(actual.names) or metadata.get("time_reference") != _time(sample_contract)
            or metadata.get("coordinate_reference") != "identical_recorded_coordinates_unspecified_frame_qualification"
            or metadata.get("claim_scope") != "descriptive_sample_comparison_no_new_qualification"):
        raise ValueError("invalid vector comparison schema, units or sample semantics")
    sources = metadata.get("source_records")
    if not isinstance(sources, Mapping) or set(sources) != {"COMSOL", "SIMION"}:
        raise ValueError("invalid vector comparison source identities")
    for label, record in sources.items():
        validate_file_record(record, label + " vector source")
    table = pq.read_table(path, columns=columns)
    if table.num_rows != reference["rows"]:
        raise ValueError("vector comparison row count differs")
    return table
