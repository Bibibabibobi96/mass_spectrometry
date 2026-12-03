"""Assess complete declared source-comparison observations without execution."""
from __future__ import annotations

from itertools import product
from typing import Any


def assess_source_comparison(stage: str, records: list[dict[str, Any]], config: dict[str, Any]) -> dict[str, Any]:
    """Separate executable success from support for the predeclared hypothesis.

Replicate ranges are not confidence intervals. Acceptance is the contiguous
tested width range from the smallest width, not a global or interpolated limit.
"""
    if not records:
        raise ValueError("cannot conclude a stage with no cases")
    if stage not in {"residual_scan", "width_scan"}:
        raise ValueError(f"unknown experiment stage: {stage}")
    widths = [config[stage]["full_width_mm"]] if stage == "residual_scan" else config[stage]["full_widths_mm"]
    expected = set(product(config[stage]["residual_sigma_m_per_s"], widths, range(config["sampling"]["replicate_count"])))
    actual = [(r["case"]["residual_sigma_m_per_s"], r["case"]["full_width_mm"], r["case"]["replicate"]) for r in records]
    if set(actual) != expected or len(actual) != len(expected) or any(r["case"]["stage"] != stage for r in records):
        raise ValueError("incomplete or duplicate stage cases; no scientific conclusion")
    if stage == "residual_scan":
        sigmas = config[stage]["residual_sigma_m_per_s"]
        groups = []
        for sigma in sigmas:
            subset = [r for r in records if r["case"]["residual_sigma_m_per_s"] == sigma]
            gains = [r["resolution_gain_percent"] for r in subset]
            eligible = all(r["comparison_eligible"] for r in subset)
            valid = [g for g in gains if g is not None]
            groups.append({"residual_sigma_m_per_s": sigma, "eligible": eligible,
                           "gain_percent_min": min(valid) if valid else None,
                           "gain_percent_max": max(valid) if valid else None})
        endpoints = (groups[0], groups[-1])
        eligible = all(g["eligible"] for g in endpoints)
        low_passed = eligible and endpoints[0]["gain_percent_min"] >= config[stage]["minimum_low_residual_gain_percent"]
        high_passed = eligible and endpoints[1]["gain_percent_max"] <= config[stage]["maximum_high_residual_gain_percent"]
        supported = low_passed and high_passed
        decision = "SUPPORTED" if supported else "NOT_SUPPORTED" if eligible else "INCONCLUSIVE"
        reasons = []
        if not eligible:
            reasons.append("ENDPOINT_INCOMPLETE_COHORT_OR_UNDEFINED_PEAK")
        elif not low_passed:
            reasons.append("LOW_RESIDUAL_GAIN_BELOW_DECLARED_TARGET")
        if eligible and not high_passed:
            reasons.append("GAIN_REMAINS_ABOVE_THRESHOLD_AT_MAXIMUM_TESTED_RESIDUAL")
        return {"stage": stage, "execution_status": "success", "scientific_status": decision,
                "reason": "; ".join(reasons) if reasons else "Both declared endpoint gain thresholds passed across every seed.",
                "low_residual_gain_supported": bool(low_passed),
                "high_residual_limited_gain_supported": bool(high_passed),
                "endpoint_gain_attenuation_supported": bool(eligible and endpoints[0]["gain_percent_min"] > endpoints[1]["gain_percent_max"]),
                "groups": groups, "uncertainty": "range across source seeds, not a confidence interval"}
    acceptance = []
    for sigma in config[stage]["residual_sigma_m_per_s"]:
        for arm in ("two_zone_matched", "three_zone_matched"):
            widths = []
            prefix_open = True
            last_pass = None
            first_fail = None
            first_unknown = None
            for width in config[stage]["full_widths_mm"]:
                subset = [r["arms"][arm] for r in records if r["case"]["residual_sigma_m_per_s"] == sigma and r["case"]["full_width_mm"] == width]
                unknown = any(r["resolution"] is None or r.get("classification_counts", {}).get("reflectron_stage1_turn_model_unsupported", 0) > 0 for r in subset)
                passed = not unknown and all(r["resolution"] >= config[stage]["minimum_resolution"] and r["model_arrival_fraction"] >= config[stage]["minimum_model_arrival_fraction"] for r in subset)
                widths.append({"full_width_mm": width, "accepted_all_seeds": passed,
                               "status": "INCONCLUSIVE" if unknown else "PASS" if passed else "FAIL",
                               "reason": "undefined peak or unsupported event topology" if unknown else "resolution and model reachability thresholds"})
                if prefix_open and passed:
                    last_pass = width
                elif prefix_open:
                    if unknown:
                        first_unknown = width
                    else:
                        first_fail = width
                    prefix_open = False
            acceptance.append({"residual_sigma_m_per_s": sigma, "arm": arm,
                               "contiguous_tested_accepted_width_mm": last_pass,
                               "first_failing_width_mm": first_fail,
                               "first_inconclusive_width_mm": first_unknown,
                               "upper_limit_bracketed": last_pass is not None and first_fail is not None,
                               "widths": widths})
    uncertain = any(any(w["status"] == "INCONCLUSIVE" for w in row["widths"]) for row in acceptance)
    return {"stage": stage, "execution_status": "success", "scientific_status": "INCONCLUSIVE" if uncertain else "CHARACTERIZED",
            "reason": "Acceptance reported separately for each residual; pass requires R and full-mother model arrival fraction in every seed. No global optimum or physical aperture acceptance claim.",
            "acceptance": acceptance, "uncertainty": "all declared seeds; no interpolated boundary"}
