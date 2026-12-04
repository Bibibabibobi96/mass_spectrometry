"""Decode the exact native component-focus observation CSV format."""
from pathlib import Path
from msplatform.io.scientific_csv import iter_csv_rows
from msplatform.components.orthogonal_accelerator.focus_campaign import ComponentFocusError,_finite

_CSV_FIELDS = ("kind", "ion", "code", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us")
_REQUIRED = {
    "source": frozenset({"ion", "t_us", "x_mm", "y_mm", "z_mm"}),
    "exit": frozenset({"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"}),
    "focus": frozenset({"ion", "t_us", "x_mm", "y_mm", "z_mm", "vx_mm_us", "vy_mm_us", "vz_mm_us"}),
    "terminal": frozenset({"ion", "code", "t_us", "x_mm", "y_mm", "z_mm"}),
}







def _events(path: Path) -> dict[int, dict[str, dict[str, float]]]:
    try:
        rows = iter_csv_rows(path, _CSV_FIELDS, exact_header=_CSV_FIELDS)
        return _collect_events(rows)
    except (OSError, ValueError) as error:
        raise ComponentFocusError(f"component-focus event CSV is unreadable or invalid: {error}") from error

def _collect_events(rows) -> dict[int, dict[str, dict[str, float]]]:
    result: dict[int, dict[str, dict[str, float]]] = {}
    for row in rows:
        if set(row) != set(_CSV_FIELDS) or any(value is None for value in row.values()):
            raise ComponentFocusError("component-focus event CSV row is invalid")
        kind = row["kind"]
        if kind not in _REQUIRED:
            raise ComponentFocusError(f"unknown component-focus event: {kind}")
        fields = {
            name: _finite(value, f"{kind} event")
            for name, value in row.items()
            if name in _REQUIRED[kind]
        }
        if len(fields) != len(_REQUIRED[kind]):
            raise ComponentFocusError(f"component-focus {kind} event is incomplete")
        ion_value = fields.pop("ion")
        if not ion_value.is_integer() or ion_value < 1:
            raise ComponentFocusError("component-focus ion must be a positive integer")
        bucket = result.setdefault(int(ion_value), {})
        if kind in bucket:
            raise ComponentFocusError(f"duplicate component-focus {kind} event for ion {int(ion_value)}")
        bucket[kind] = fields
    return result
