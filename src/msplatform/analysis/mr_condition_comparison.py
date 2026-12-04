"""Cold detector-plane projections and same-contract MR condition comparison."""
from __future__ import annotations
import math
from typing import Any


def project_detector_comparison(packet: dict[str, Any] | None) -> dict[str, Any]:
    """Project one already read detector sample and its two diagnostic scopes."""
    if packet is None:
        return dict.fromkeys(("source_particle_count", "detector_hit_count", "detection_rate", "tof_median_us",
            "tof_fwhm_us", "mass_resolution_t_over_2fwhm", "initial_z_time_slope", "z0_target_return",
            "peak_method_id", "peak_analysis_contract"))
    sample, collection = packet["sample"], packet["collection"]
    focus = packet["focus_diagnostic"] or {}
    controlled = focus.get("controlled_detector_focus")
    is_controlled = isinstance(controlled, dict) and str(controlled.get("status", "")).casefold() == "observed"
    diagnostic = packet["diagnostic"] or {}
    history = diagnostic.get("central_plane_focus_history")
    history = history if isinstance(history, dict) else {}
    target = history.get("target_return_crossing")
    target = target if isinstance(target, dict) else {}
    target_observed = str(target.get("status", "")).casefold() == "observed"
    return dict(
        source_particle_count=sample["particle_count"], detector_hit_count=sample["detector_hit_count"],
        detection_rate=collection.get("detection_rate") if isinstance(collection, dict) else None,
        tof_median_us=sample["detector_tof_median_us"], tof_mean_us=sample.get("detector_tof_mean_us"),
        peak_method_id=sample.get("peak_method_id", "legacy_histogram_unversioned"),
        peak_analysis_contract=sample.get("peak_analysis_contract"), tof_fwhm_us=sample["detector_tof_fwhm_us"],
        mass_resolution_t_over_2fwhm=sample["mass_resolution_t_over_2fwhm"],
        initial_z_time_slope=dict(value_us_per_mm=sample["detector_dt_d_initial_z_us_per_mm"],
            measurement_basis="controlled_symmetric_initial_z_pair" if is_controlled else "descriptive_linear_regression_over_detector_hits",
            sample_particle_count=sample.get("focus_particle_count"),
            scope=str(controlled.get("scope") or "") if is_controlled else "detector_hits_in_focus_diagnostic"),
        z0_target_return=dict(status=target.get("status"), plane_z_mm=history.get("plane_z_mm", 0.0),
            crossing_index=target.get("crossing_index") if target_observed else None,
            direction_z=target.get("direction_z") if target_observed else None,
            source_particle_count=sample["particle_count"], reached_particle_count=sample.get("z0_reached_particle_count"),
            reached_fraction=sample.get("z0_reached_fraction"), tof_median_us=sample.get("z0_tof_median_us"),
            tof_fwhm_us=sample.get("z0_tof_fwhm_us"), mass_resolution_t_over_2fwhm=sample.get("z0_mass_resolution_t_over_2fwhm"),
            initial_z_time_slope=dict(value_us_per_mm=sample.get("z0_dt_d_initial_z_us_per_mm"),
                measurement_basis="descriptive_linear_regression_over_all_particles_reaching_target_return_z0",
                sample_particle_count=sample.get("z0_reached_particle_count"),
                scope=str(target["scope"] or "") if "scope" in target else "all_particles_reaching_target_return_z0__no_detector_hit_filter"),
            controlled_z_only_focus=target.get("controlled_z_only_focus"),
            qualification="diagnostic_only__not_a_z0_resolution_gate"))



def compare_condition_grid(rows: list[dict[str, Any]], contract_identities: list[str | None]) -> dict[str, Any]:
    """Rank qualified current-method rows under the original compound identity.

    Identity strings are the runner's original compact JSON representation, so
    key order remains significant. No recomputation or canonicalization changes
    the historical campaign comparison contract.
    """
    eligible = []
    identities = set()
    for row, identity in zip(rows, contract_identities, strict=True):
        focused = row["focused"]
        contract = focused["peak_analysis_contract"]
        if (str(row["workflow_outcome"]).casefold() == "within_tolerance"
                and focused["peak_method_id"] == "common_gaussian_kde_time_v2"
                and contract is not None and contract["method_id"] == "common_gaussian_kde_time_v2"):
            eligible.append(row)
            identities.add(identity)
    mixed = len(identities) > 1
    if mixed:
        eligible = []
    def order(row: dict[str, Any]) -> tuple[float, float, int]:
        focused = row["focused"]
        resolution, rate = focused["mass_resolution_t_over_2fwhm"], focused["detection_rate"]
        return (math.inf if resolution is None else -float(resolution),
                math.inf if rate is None else -float(rate), row["ordinal"])
    ranked = sorted(eligible, key=order)
    best = {key: ranked[0][key] for key in ("ordinal", "K", "accelerator_y_mm")} if ranked else None
    return dict(schema_version=1, role="mr_condition_grid_comparison", status="complete",
        metric_scope=dict(
            detector_plane="FWHM and resolution use detector hits; the reported slope states whether it uses a controlled z pair or a descriptive regression.",
            z0_target_return="FWHM, resolution, and descriptive slope use all source particles reaching the named z=0 crossing; no detector-hit filter is applied.",
            cross_plane_comparison="The two planes may contain different particle sets. Their FWHM values are reported independently and do not by themselves attribute downstream causal broadening.",
            z0_is_qualification_gate=False),
        selection=dict(eligibility="workflow_outcome == within_tolerance and current common KDE method with identical frozen contract",
            status="unavailable_mixed_peak_settings" if mixed else "same_frozen_peak_contract",
            ordering=["focused mass_resolution_t_over_2fwhm descending", "focused detection_rate descending", "campaign ordinal ascending"],
            qualified_condition_count=len(ranked), best_qualified_condition=best), conditions=rows)
