"""Admit bounded MR reference/recorded-analysis changes without changing flight physics."""
from __future__ import annotations
from copy import deepcopy
from pathlib import Path
from typing import Any
from msplatform.adapters.simion.refine_numerics import resolve_native_refine_numerics
from msplatform.components.multi_reflection_tof.physical_model import resolve_trajectory_profile
from msplatform.results.historical_joint_source import validate_measured_peak_analysis_contract


def validate_posthoc_analysis_contract(reference: dict[str, Any], contract: dict[str, Any], *, contract_base: Path) -> dict:
    """Allow only the original declared peak-analysis change over frozen native inputs."""
    if ({key: value for key, value in contract.items() if key != "peak_analysis"}
            != {key: value for key, value in reference.items() if key != "peak_analysis"}):
        raise ValueError("Post-hoc analysis contract may change only peak_analysis")
    if "native_static_field" in reference["simion"].get("numerical_profiles", {}):
        # JSON numbers can compare equal to booleans; check both authorities.
        resolve_native_refine_numerics(reference)
        resolve_native_refine_numerics(contract)
    analysis_change = None
    peak = contract.get("peak_analysis")
    previous_peak = reference.get("peak_analysis")
    if peak and peak.get("time_basis") == "instrument_arrival_minus_common_extraction_pulse_us":
        validate_measured_peak_analysis_contract(peak, contract_base)
        if peak != previous_peak:
            names = ("resolution_definition", "settings")
            old_method = previous_peak.get("method_id") if previous_peak else None
            method_ok = old_method == peak["method_id"] or (
                old_method == "common_gaussian_kde_time_v1" and peak["method_id"] == "common_gaussian_kde_time_v2"
                and previous_peak.get("time_basis") in (
                    "instrument_arrival_us_from_common_zero_birth",
                    "instrument_arrival_minus_common_extraction_pulse_us",
                )
            )
            if previous_peak is None or not method_ok or any(peak[name] != previous_peak.get(name) for name in names):
                raise ValueError("Measured peak reference change must retain the declared method, time basis and settings")
            analysis_change = dict(change_kind=("measured_detector_peak_method_upgrade" if old_method != peak["method_id"]
                                                else "measured_detector_common_pulse_reference"),
                                   previous=previous_peak, current=peak)
    previous = resolve_trajectory_profile(reference)
    current = resolve_trajectory_profile(contract)
    selected = contract["simion"]["trajectory_profiles"][current["profile_id"]]["maximum_step_us"]
    if isinstance(selected, bool) or not isinstance(selected, (int, float)):
        raise ValueError("Selected maximum_step_us must be a numeric integration bound")
    if analysis_change is None and (peak != previous_peak or ("peak_analysis" in contract) != ("peak_analysis" in reference)):
        raise ValueError("Finalization contract changes more than the selected trajectory step")
    return dict(reference_profile=previous, selected_profile=current, numerical_change=None,
                execution_budget_change=None, analysis_change=deepcopy(analysis_change), native_refine_change=None)
