"""Frozen low-contrast three-zone OA–TOF oracle and eta-zero translation checks.

This joint oracle consumes independent OA and TOF physical contracts; passing it
checks the declared analytic fixture, not real fields or instrument qualification.
"""
from __future__ import annotations
import math
from dataclasses import asdict
from typing import Any, Mapping
import numpy as np
from msplatform.components.orthogonal_accelerator.three_zone_ideal_theory import (
    AffineSource, OuterGeometry, derive_three_zone_state)
from msplatform.components.single_reflection_oa_tof.three_zone_ideal_theory import (
    InnerSolution, ReflectronGeometry, compute_time_derivatives, exact_total_normalized_time)


def validate_three_zone_oracle(source: AffineSource, reflectron: ReflectronGeometry,
                               outer: OuterGeometry, inner: InnerSolution, *,
                               expected: Mapping[str, float],
                               expected_derivatives: Mapping[str, float],
                               relative_tolerance: float) -> tuple[bool, dict[str, Any]]:
    """Keep the original frozen fixture, eta-zero and focus-translation gates."""
    state = derive_three_zone_state(source, outer, inner.eta)
    derivatives = compute_time_derivatives(source, state, reflectron, inner)
    observed = {
        "focus_drift_after_exit_mm": derivatives.focus_drift_after_exit_mm,
        "field1_v_per_mm": state.field1_v_per_mm,
        "field2_v_per_mm": state.field2_v_per_mm,
        "field3_v_per_mm": state.field3_v_per_mm,
        "field_ratio_2_over_3": state.field_ratio_2_over_3,
        "accelerator_field_contrast": max(
            state.field_ratio_2_over_3, 1.0 / state.field_ratio_2_over_3
        ),
    }
    tolerance = float(relative_tolerance)
    fixture_passed = all(
        math.isclose(observed[name], expected, rel_tol=tolerance, abs_tol=tolerance)
        for name, expected in expected.items()
    )
    derivative_observed = {
        "d1": derivatives.d1,
        "d2": derivatives.d2,
        "d3": derivatives.d3,
        "d4": derivatives.d4,
    }
    derivative_fixture_passed = all(
        math.isclose(
            derivative_observed[name],
            expected,
            rel_tol=tolerance,
            abs_tol=tolerance,
        )
        for name, expected in expected_derivatives.items()
    )
    eta_zero_inner = InnerSolution(
        stage1_voltage_drop_v=inner.stage1_voltage_drop_v,
        stage2_field_v_per_mm=inner.stage2_field_v_per_mm,
        eta=0.0,
    )
    left_outer = OuterGeometry(
        outer.zone1_length_mm,
        outer.downstream_length_mm,
        0.3,
        outer.zone1_voltage_drop_v,
        outer.nominal_energy_per_charge_v,
    )
    right_outer = OuterGeometry(
        outer.zone1_length_mm,
        outer.downstream_length_mm,
        0.7,
        outer.zone1_voltage_drop_v,
        outer.nominal_energy_per_charge_v,
    )
    left_state = derive_three_zone_state(source, left_outer, 0.0)
    right_state = derive_three_zone_state(source, right_outer, 0.0)
    left_derivative = compute_time_derivatives(source, left_state, reflectron, eta_zero_inner)
    right_derivative = compute_time_derivatives(source, right_state, reflectron, eta_zero_inner)
    positions = np.linspace(source.center_extraction_position_mm - 1.1, source.center_extraction_position_mm + 1.1, 101)
    left_time = exact_total_normalized_time(
        source, left_state, reflectron, eta_zero_inner, positions,
        left_derivative.focus_drift_after_exit_mm,
    )
    right_time = exact_total_normalized_time(
        source, right_state, reflectron, eta_zero_inner, positions,
        right_derivative.focus_drift_after_exit_mm,
    )
    eta_zero_error = float(np.max(np.abs(np.asarray(left_time) - np.asarray(right_time))))
    eta_zero_passed = eta_zero_error <= tolerance
    focus_policy_passed = math.isclose(
        reflectron.upstream_drift_mm + derivatives.focus_drift_after_exit_mm,
        642.7426154615485,
        rel_tol=0.0,
        abs_tol=1.0e-10,
    )
    passed = (
        fixture_passed
        and derivative_fixture_passed
        and eta_zero_passed
        and focus_policy_passed
    )
    return passed, {
        "fixture_expected": expected,
        "fixture_observed": observed,
        "derivative_fixture_expected": expected_derivatives,
        "derivative_fixture_observed": derivative_observed,
        "analytic_derivatives": asdict(derivatives),
        "eta_zero_max_pointwise_normalized_time_error": eta_zero_error,
        "focus_to_reflectron_mm": reflectron.upstream_drift_mm,
        "exit_to_reflectron_mm": reflectron.upstream_drift_mm
        + derivatives.focus_drift_after_exit_mm,
        "fixture_passed": fixture_passed,
        "derivative_fixture_passed": derivative_fixture_passed,
        "eta_zero_passed": eta_zero_passed,
        "focus_translation_policy_passed": focus_policy_passed,
    }
