"""Exact neutral records and identity rules for differential/static field samples."""
from __future__ import annotations
import math
from dataclasses import dataclass
from typing import Any, Mapping, Sequence, Iterable

FIELD_CASES = ("differential", "static")

SAMPLE_COLUMNS = (
    "sample_id",
    "region",
    "x_mm",
    "y_mm",
    "z_mm",
)

FIELD_OUTPUT_COLUMNS = (
    "sample_id",
    "region",
    "field_case",
    "x_mm",
    "y_mm",
    "z_mm",
    "potential_V",
    "Ex_V_per_m",
    "Ey_V_per_m",
    "Ez_V_per_m",
)

SAMPLE_UNITS = {
    "length": "mm",
    "potential": "V",
    "electric_field": "V/m",
}

class StationaryFieldContractError(ValueError):
    """Raised when a sampling plan or field CSV violates the public contract."""

@dataclass(frozen=True)
class StationaryFieldRecord:
    """One finite stationary-field observation in canonical multipole units."""

    sample_id: str
    region: str
    field_case: str
    x_mm: float
    y_mm: float
    z_mm: float
    potential_V: float
    Ex_V_per_m: float
    Ey_V_per_m: float
    Ez_V_per_m: float

def _require_mapping(value: Any, label: str) -> Mapping[str, Any]:
    if not isinstance(value, Mapping):
        raise StationaryFieldContractError(f"{label} must be an object")
    return value

def _require_exact_keys(
    value: Mapping[str, Any], expected: set[str], label: str
) -> None:
    actual = set(value)
    if actual != expected:
        missing = sorted(expected - actual)
        unknown = sorted(actual - expected)
        raise StationaryFieldContractError(
            f"{label} fields differ; missing={missing}, unknown={unknown}"
        )

def _finite_number(value: Any, label: str) -> float:
    if isinstance(value, bool):
        raise StationaryFieldContractError(f"{label} must be a finite number")
    try:
        number = float(value)
    except (TypeError, ValueError) as error:
        raise StationaryFieldContractError(
            f"{label} must be a finite number"
        ) from error
    if not math.isfinite(number):
        raise StationaryFieldContractError(f"{label} must be finite")
    return number

def _validate_stationary_records_authority(
    authority: Mapping[str, Any], records: tuple[StationaryFieldRecord, ...],
) -> None:
    expected = {"schema_version", "role", "source", "bvp_by_case", "potential_reference",
                "frame_id", "units", "transform", "points_sha256", "point_count", "points",
                "status_by_field_case"}
    if (not isinstance(authority, Mapping) or set(authority) != expected
            or authority.get("schema_version") != 1
            or authority.get("role") != "multipole_stationary_field_sampling_authority"):
        raise StationaryFieldContractError("stationary output authority fields differ")
    points = {str(row["sample_id"]): row for row in authority["points"]}
    if len(points) != authority["point_count"] or len(records) != 2 * len(points):
        raise StationaryFieldContractError("stationary output point coverage differs")
    for record in records:
        point = points.get(record.sample_id)
        if point is None or authority["status_by_field_case"][record.field_case].get(record.sample_id) != "valid":
            raise StationaryFieldContractError("stationary output point status differs")
        actual = (record.x_mm, record.y_mm, record.z_mm)
        wanted = tuple(float(point[key]) for key in ("x_mm", "y_mm", "z_mm"))
        if actual != wanted or record.region != point["region"]:
            raise StationaryFieldContractError("stationary output common-point identity differs")

def _record_from_row(
    row: Mapping[str, str], row_number: int
) -> StationaryFieldRecord:
    sample_id = row["sample_id"]
    region = row["region"]
    field_case = row["field_case"]
    if not sample_id or sample_id.strip() != sample_id:
        raise StationaryFieldContractError(
            f"row {row_number} sample_id must be nonempty and trimmed"
        )
    if not region or region.strip() != region:
        raise StationaryFieldContractError(
            f"row {row_number} region must be nonempty and trimmed"
        )
    if field_case not in FIELD_CASES:
        raise StationaryFieldContractError(
            f"row {row_number} field_case must be differential or static"
        )
    values = {
        name: _finite_number(row[name], f"row {row_number} {name}")
        for name in FIELD_OUTPUT_COLUMNS[3:]
    }
    return StationaryFieldRecord(
        sample_id=sample_id,
        region=region,
        field_case=field_case,
        **values,
    )

def _validate_paired_field_cases(records: Iterable[StationaryFieldRecord]) -> tuple[int, int]:
    """Validate complete paired coverage while retaining only spatial identities."""
    by_case = {case: {} for case in FIELD_CASES}
    for record in records:
        if record.sample_id in by_case[record.field_case]:
            raise StationaryFieldContractError('each field_case must contain unique sample_id values')
        by_case[record.field_case][record.sample_id] = (record.region,record.x_mm,record.y_mm,record.z_mm)
    point_sets = [set(by_case[case]) for case in FIELD_CASES]
    if not point_sets[0] or point_sets[0] != point_sets[1]:
        raise StationaryFieldContractError('differential and static cases must contain the same sample points')
    for sample_id in point_sets[0]:
        if by_case['differential'][sample_id] != by_case['static'][sample_id]:
            raise StationaryFieldContractError('field cases differ in region or coordinates for sample point ' + sample_id)
    return len(point_sets[0]),sum(len(rows) for rows in by_case.values())


def _validated_stationary_records(rows: Sequence[Mapping[str, str]]) -> tuple[StationaryFieldRecord, ...]:
    records = tuple(_record_from_row(row, number) for number, row in enumerate(rows, start=2))
    if not records:
        raise StationaryFieldContractError("field output CSV is empty")
    keys = [(record.field_case, record.sample_id) for record in records]
    if len(set(keys)) != len(keys):
        raise StationaryFieldContractError(
            "field output (field_case, sample_id) keys must be unique"
        )
    _validate_paired_field_cases(records)
    return records
