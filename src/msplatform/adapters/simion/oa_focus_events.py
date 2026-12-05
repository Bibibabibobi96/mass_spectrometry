"""Decode the exact native component-focus observation CSV format."""
from pathlib import Path
from msplatform.io.scientific_csv import iter_csv_rows, parse_positive_int64
from msplatform.components.orthogonal_accelerator.focus_campaign import ComponentFocusError,_finite

_CSV_FIELDS = ("kind", "ion", "code", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
_REQUIRED = {
    "source": frozenset({"ion", "t_us", "x_mm", "y_mm", "z_mm"}),
    "exit": frozenset({"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"}),
    "focus": frozenset({"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"}),
    "terminal": frozenset({"ion", "code", "t_us", "x_mm", "y_mm", "z_mm"}),
}


def _events(path: Path) -> dict[int, dict[str, dict[str, float]]]:
    return _decode(path)


def read_observation_wire(path: Path, *, expected_record: dict):
    """Decode a sealed native wire once and keep its full original row order."""
    ordered = []
    events = _decode(path, expected_record=expected_record, observations=ordered)
    return events, ordered


def _decode(path, *, expected_record=None, observations=None):
    options = {} if expected_record is None else {"expected_record": expected_record}
    try:
        return _collect_events(iter_csv_rows(path, _CSV_FIELDS, exact_header=_CSV_FIELDS, **options),
                               observations=observations)
    except (OSError, ValueError) as error:
        raise ComponentFocusError(f"component-focus event CSV is unreadable or invalid: {error}") from error


def _collect_events(rows, *, observations=None) -> dict[int, dict[str, dict[str, float]]]:
    result: dict[int, dict[str, dict[str, float]]] = {}
    for row in rows:
        if set(row) != set(_CSV_FIELDS) or any(value is None for value in row.values()):
            raise ComponentFocusError("component-focus event CSV row is invalid")
        kind = row["kind"]
        if kind not in _REQUIRED:
            raise ComponentFocusError(f"unknown component-focus event: {kind}")
        ion = parse_positive_int64(row["ion"], error_message="component-focus ion must be a positive integer")
        fields = {name: _finite(value, f"{kind} event") for name, value in row.items()
                  if name in _REQUIRED[kind] and name != "ion"}
        bucket = result.setdefault(ion, {})
        if kind in bucket:
            raise ComponentFocusError(f"duplicate component-focus {kind} event for ion {ion}")
        bucket[kind] = fields
        if observations is not None:
            observations.append(dict(event_kind=kind, particle_id=ion,
                **{name: (fields[name] if name in fields else
                          (_finite(row[name], f"{kind} event") if row[name] else None))
                   for name in _CSV_FIELDS if name not in ("kind", "ion")}))
    return result
