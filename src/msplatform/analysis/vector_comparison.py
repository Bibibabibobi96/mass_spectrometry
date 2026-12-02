"""Pure vector sample pairing and descriptive numerical comparisons."""
from __future__ import annotations

import numpy as np
import pandas as pd

from msplatform.analysis.field_comparison import merge_complete_samples, normalized_rms_difference_pct


_TRAJECTORY_KEYS = ["particle_id", "time_us", "x_mm", "y_mm", "z_mm"]
_STATIC_KEYS = ["point_id", "x_mm", "y_mm", "z_mm"]
_FIELD_COLUMNS = {f"{component}_V_per_m" for component in ("Ex", "Ey", "Ez")}


def _sample_contract(comsol: pd.DataFrame, simion: pd.DataFrame) -> tuple[str, list[str]]:
    """Select one explicit sample contract; never mix static points and paths."""
    frames = (comsol, simion)
    static_presence = [set(_STATIC_KEYS).issubset(frame.columns) for frame in frames]
    trajectory_presence = [set(_TRAJECTORY_KEYS).issubset(frame.columns) for frame in frames]
    static = all(static_presence)
    trajectory = all(trajectory_presence)
    if static and not trajectory:
        return "static_point_id", _STATIC_KEYS
    if trajectory and not static:
        return "trajectory", _TRAJECTORY_KEYS
    if any(static_presence) or any(trajectory_presence):
        raise ValueError("COMSOL and SIMION vector samples use different contracts")
    raise ValueError("vector samples require either the static point_id or trajectory key contract")


def _require_static_samples(frame: pd.DataFrame, label: str) -> None:
    identifiers = pd.to_numeric(frame["point_id"], errors="raise")
    if (identifiers.empty or identifiers.duplicated().any()
            or any(isinstance(value, (bool, np.bool_)) for value in identifiers)
            or not np.isfinite(identifiers).all() or (identifiers < 0).any()
            or (identifiers != np.floor(identifiers)).any()):
        raise ValueError(f"{label} static point_id must be unique nonnegative integers")
    columns = ["x_mm", "y_mm", "z_mm", *sorted(_FIELD_COLUMNS)]
    values = frame[columns].apply(pd.to_numeric, errors="raise").to_numpy(dtype=float)
    if not np.isfinite(values).all():
        raise ValueError(f"{label} static coordinates and fields must be finite")


def _require_field_columns(frame: pd.DataFrame, label: str) -> None:
    missing = sorted(_FIELD_COLUMNS - set(frame.columns))
    if missing:
        raise ValueError(f"{label} misses vector field columns: {missing}")


def compare_vector_field_samples(comsol: pd.DataFrame, simion: pd.DataFrame) -> tuple[pd.DataFrame, dict]:
    """Keep exact key pairing, reductions, row order and historical status semantics."""
    _require_field_columns(comsol, "COMSOL")
    _require_field_columns(simion, "SIMION")
    sample_contract, keys = _sample_contract(comsol, simion)
    if sample_contract == "static_point_id":
        _require_static_samples(comsol, "COMSOL")
        _require_static_samples(simion, "SIMION")
    merged = merge_complete_samples(
        comsol,
        simion,
        keys=keys,
        left_label="COMSOL",
        right_label="SIMION",
        suffixes=("_COMSOL", "_SIMION"),
    )
    metrics: dict[str, object] = {
        "status": "PASS" if sample_contract == "trajectory" else "COMPARISON_COMPLETE",
        "sample_contract": sample_contract,
        "sample_points": int(len(merged)),
        "aggregate": {},
    }
    if sample_contract == "static_point_id":
        metrics["claim_limit"] = "No numerical-equivalence decision: no approved acceptance tolerance was supplied."
        metrics["display"] = {"x": "point_id", "field_unit": "V/mm", "selection": "all common points; sorted by point_id"}
    else:
        metrics["particles"] = {}
    for component in ("Ex", "Ey", "Ez"):
        cv = merged[f"{component}_V_per_m_COMSOL"].to_numpy()
        sv = merged[f"{component}_V_per_m_SIMION"].to_numpy()
        delta = sv - cv
        normalized = normalized_rms_difference_pct(cv, sv)
        metrics["aggregate"][component] = {
            "COMSOL_rms_V_per_m": normalized["reference_rms_V_per_m"],
            "SIMION_rms_V_per_m": normalized["values_rms_V_per_m"],
            "difference_rms_V_per_m": normalized["difference_rms_V_per_m"],
            "difference_relative_to_COMSOL_rms_pct": normalized["relative_to_reference_rms_pct"],
            "difference_symmetric_scale_pct": normalized["symmetric_scale_pct"],
            "difference_mean_V_per_m": float(np.mean(delta)),
            "difference_max_abs_V_per_m": float(np.max(np.abs(delta))),
        }
    if sample_contract == "trajectory":
        for identifier in sorted(merged["particle_id"].unique()):
            group = merged[merged["particle_id"] == identifier].sort_values("z_mm")
            component_metrics = {}
            for component in ("Ex", "Ey", "Ez"):
                cv = group[f"{component}_V_per_m_COMSOL"].to_numpy()
                sv = group[f"{component}_V_per_m_SIMION"].to_numpy()
                delta = sv - cv
                component_metrics[component] = {
                    "COMSOL_rms_V_per_m": float(np.sqrt(np.mean(cv**2))),
                    "SIMION_rms_V_per_m": float(np.sqrt(np.mean(sv**2))),
                    "difference_rms_V_per_m": float(np.sqrt(np.mean(delta**2))),
                    "difference_mean_V_per_m": float(np.mean(delta)),
                    "difference_max_abs_V_per_m": float(np.max(np.abs(delta))),
                }
            metrics["particles"][str(int(identifier))] = component_metrics
    return merged, metrics
