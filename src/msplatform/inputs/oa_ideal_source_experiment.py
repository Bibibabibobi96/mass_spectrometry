"""Strict author admission for the declared ideal OA-TOF source comparison."""
from __future__ import annotations

from typing import Any
import numpy as np

from msplatform.contracts.particle_count import validate_positive_particle_count
from msplatform.contracts.particle_count_policy import load_particle_count_policy
from msplatform.assembly.models.oa_tof.ideal_source_comparison import NumericalSourceSpec
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import OuterGeometry
from msplatform.assembly.models.oa_tof.ideal_time_of_flight import ReflectronGeometry


def _keys(value: dict[str, Any], expected: str, label: str) -> None:
    if not isinstance(value, dict) or set(value) != set(expected.split()):
        raise ValueError(f"{label}: missing or unknown fields; expected {expected}")


def _numbers(values: list[Any], label: str, *, positive: bool = False) -> None:
    if not values or any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in values):
        raise ValueError(f"{label}: requires numeric values")
    if not np.all(np.isfinite(values)) or min(values) < 0 or (positive and min(values) == 0):
        raise ValueError(f"{label}: requires finite {'positive' if positive else 'nonnegative'} values")


def validate_experiment(config: dict[str, Any]) -> None:
    """Reject missing/unknown fields and invalid domains before any calculation."""
    _keys(config, "schema_version role source outer reflectron focus_drift_mm three_zone_eta sampling residual_scan width_scan analysis_contract scope", "experiment")
    if config["schema_version"] != 1 or config["role"] != "ideal_source_comparison":
        raise ValueError("unsupported ideal-source experiment schema or role")
    for key, cls in (("source", NumericalSourceSpec), ("outer", OuterGeometry), ("reflectron", ReflectronGeometry)):
        _keys(config[key], " ".join(cls.__dataclass_fields__), key)
        if any(isinstance(v, bool) or not isinstance(v, (int, float)) for v in config[key].values()):
            raise ValueError(f"{key}: physical parameters must be numbers, not booleans or strings")
        cls(**config[key])
    _numbers([config["focus_drift_mm"]], "focus_drift_mm")
    eta = config["three_zone_eta"]
    if isinstance(eta, bool) or not isinstance(eta, (float, int)) or not np.isfinite(eta) or eta == 0:
        raise ValueError("three_zone_eta must be finite and nonzero; zero is the two-zone control")
    _keys(config["sampling"], "particle_count replicate_count", "sampling")
    load_particle_count_policy()
    validate_positive_particle_count(config["sampling"]["particle_count"])
    validate_positive_particle_count(config["sampling"]["replicate_count"])
    if config["sampling"]["particle_count"] < 3:
        raise ValueError("direct peak metrics require at least three particles")
    _keys(config["residual_scan"], "full_width_mm residual_sigma_m_per_s minimum_low_residual_gain_percent maximum_high_residual_gain_percent", "residual_scan")
    _keys(config["width_scan"], "full_widths_mm residual_sigma_m_per_s minimum_resolution minimum_model_arrival_fraction", "width_scan")
    for section in ("residual_scan", "width_scan"):
        values = config[section]["residual_sigma_m_per_s"]
        _numbers(values, section)
        if values != sorted(set(values)):
            raise ValueError(f"{section}: residual sigmas must be strictly increasing")
    if len(config["residual_scan"]["residual_sigma_m_per_s"]) < 2:
        raise ValueError("residual scan needs distinct low and high residuals")
    widths = config["width_scan"]["full_widths_mm"]
    _numbers(widths + [config["residual_scan"]["full_width_mm"]], "width", positive=True)
    if widths != sorted(set(widths)):
        raise ValueError("source widths must be strictly increasing")
    _numbers([config["width_scan"]["minimum_resolution"]], "minimum_resolution", positive=True)
    _numbers([config["residual_scan"][k] for k in ("minimum_low_residual_gain_percent", "maximum_high_residual_gain_percent")], "gain thresholds")
    fraction = config["width_scan"]["minimum_model_arrival_fraction"]
    _numbers([fraction], "minimum_model_arrival_fraction", positive=True)
    if fraction > 1:
        raise ValueError("minimum_model_arrival_fraction cannot exceed one")
    if not isinstance(config["analysis_contract"], str) or not config["analysis_contract"].strip():
        raise ValueError("analysis_contract must declare an explicit input path")
    if not isinstance(config["scope"], str) or not config["scope"].strip():
        raise ValueError("scope must describe the experiment boundary")
