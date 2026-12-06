"""Pure recorded IP replay equivalence and complete-cohort/HS1 receipt checks."""
from __future__ import annotations

import math
from typing import Any

ABS_TOL = 1e-9
REL_TOL = 1e-12


def compare_replay_rows(fields, actual, expected_fields, expected, *, identity_fields: set[str] | None = None,
                        absolute_by_field: dict[str, float] | None = None) -> dict[str, Any]:
    if fields != expected_fields or not fields or len(actual) != len(expected) or not actual:
        raise ValueError("replay table columns/row count differ or contain no evidence")
    identity = {"particle_id", "event", "status", "terminal_reason", "reason"} | (identity_fields or set())
    maximum = {field: 0.0 for field in fields if field not in identity}
    if absolute_by_field is not None and (
            not isinstance(absolute_by_field, dict) or set(absolute_by_field) - set(maximum)
            or any(type(value) not in (int, float) or not math.isfinite(value) or value < 0
                   for value in absolute_by_field.values())):
        raise ValueError("invalid replay absolute tolerance override")
    absolute = {field: (absolute_by_field or {}).get(field, ABS_TOL) for field in maximum}
    passed = True
    for left, right in zip(actual, expected):
        for field in fields:
            if field in identity:
                if field in {"t_us", "x_mm", "y_mm", "z_mm", "electrode"}:
                    if not all(math.isfinite(float(value)) for value in (left[field], right[field])):
                        raise ValueError("replay contains nonfinite numerical sample identity")
                if left[field] != right[field]:
                    raise ValueError(f"replay identity/event order mismatch: {field}")
            else:
                a, b = float(left[field]), float(right[field])
                if not math.isfinite(a) or not math.isfinite(b):
                    raise ValueError("replay contains nonfinite numerical state")
                maximum[field] = max(maximum[field], abs(a-b))
                passed = passed and abs(a-b) <= absolute[field] + REL_TOL * abs(b)
    return dict(passed=passed, rows=len(actual), max_absolute_difference=maximum, column_tolerances={field: dict(absolute=absolute[field], relative=REL_TOL, source="15-significant-digit serialization comparison; absolute plus relative times baseline magnitude") for field in maximum})


def validate_gui_source_terminal_rows(events, particle_count: int) -> list[int]:
    expected_ids = list(range(1, particle_count + 1))
    for event in ("source", "terminal"):
        if sorted(int(r["particle_id"]) for r in events if r["event"] == event) != expected_ids:
            raise ValueError("GUI full source/terminal cohort does not close")
    return expected_ids


def validate_gui_seed_rows(seeds, expected_ids, n) -> None:
    if [int(r["particle_id"]) for r in seeds] != expected_ids or any(
        int(r["global_particle_id"]) != int(r["particle_id"])
        or int(r["seed"]) != n["seed"] + int(r["particle_id"]) - 1 for r in seeds
    ):
        raise ValueError("GUI RNG receipt does not cover the full master cohort")


def validate_gui_hs1_rows(audit, config) -> None:
    n = config["numerics"]
    gas = config["baseline"]["gas"]
    expected = dict(gas_mass_amu=gas["mass_amu"], temperature_k=gas["temperature_k"], pressure_pa=0,
                    sigma_m2=gas["cross_section_m2"], mean_free_path_mm=gas["mean_free_path_mm"],
                    steps_per_mfp=n["hs1_steps_per_mfp"], random_seed=n["seed"]+1, mark_collisions=0, trace_level=0)
    if len(audit) != 2 or {r["phase"] for r in audit} != {"before_init", "after_init"} or any(
        float(r[key]) != value for r in audit for key, value in expected.items()
    ):
        raise ValueError("GUI HS1 binding audit differs from frozen authority")
