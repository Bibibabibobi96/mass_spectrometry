from __future__ import annotations

import csv
import math
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from msplatform.components.multi_reflection_tof import mirror_sampled_l1 as sampled
from msplatform.components.multi_reflection_tof import mirror_sampled_axis as sampled_axis
from msplatform.components.multi_reflection_tof.mirror_sampled_axis import AxisFieldResponseBasis, AxisResponseBasis
from msplatform.components.multi_reflection_tof.mirror_sampled_l1 import (
    ACCELERATION_MM_US2_PER_V_MM,
    GROUPS,
    CombinedField,
    RealFieldL1Error,
    ResponseBasis,
    l1_probe_at_energy,
)

from msplatform.io.mirror_field_response_samples import (
    MirrorResponseSamplesError, read_mirror_field_response_samples,
)


def harmonic_basis(*, unstable_x: bool = False, electrode_peak: bool = False) -> ResponseBasis:
    mass = 1.0
    charge = 1.0
    acceleration = ACCELERATION_MM_US2_PER_V_MM * charge / mass
    omega_z = 1.0
    omega_x = 0.5
    x = np.linspace(-4.0, 4.0, 33)
    z = np.linspace(-18.0, 18.0, 145)
    potential = np.zeros((len(x), len(z), 4), dtype=float)
    field = np.zeros((len(x), len(z), 4, 3), dtype=float)
    transverse_sign = -1.0 if unstable_x else 1.0
    for ix, xv in enumerate(x):
        for iz, zv in enumerate(z):
            potential[ix, iz, 0] = (
                transverse_sign * omega_x * omega_x * xv * xv + omega_z * omega_z * zv * zv
            ) / (2.0 * acceleration)
            field[ix, iz, 0, 0] = -transverse_sign * omega_x * omega_x * xv / acceleration
            field[ix, iz, 0, 2] = -omega_z * omega_z * zv / acceleration
    mask = np.zeros((len(x), len(z)), dtype=bool)
    if electrode_peak:
        mask[-1, -1] = True
        field[-1, -1, 0, :] = (1.0e6, 1.0e6, 1.0e6)
    return ResponseBasis(x, z, potential, field, mask, 1.0, 280.0)


TRACE = {
    "particle_mass_th": 1.0,
    "particle_charge_e": 1.0,
    "relative_tolerance": 1.0e-9,
    "absolute_tolerance": 1.0e-11,
    "maximum_step_us": 0.02,
    "maximum_leg_time_us": 10.0,
    "central_plane_offset_mm": 1.0e-8,
}


class ResponseBasisTests(unittest.TestCase):
    def test_loader_requires_complete_regular_grid(self) -> None:
        columns = ["x_mm", "z_mm", "is_electrode"]
        for group in GROUPS:
            columns += [f"{group}_potential_v", *(f"{group}_e{axis}_v_per_mm" for axis in "xyz")]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "basis.csv"
            with path.open("w", newline="", encoding="utf-8") as stream:
                writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
                writer.writeheader()
                for x, z in ((0, -1), (0, 1), (1, -1)):  # missing (1, 1)
                    row = {name: 0 for name in columns}
                    row.update({"x_mm": x, "z_mm": z, "is_electrode": 0})
                    writer.writerow(row)
            with self.assertRaisesRegex(MirrorResponseSamplesError, "complete regular"):
                read_mirror_field_response_samples(path, groups=GROUPS)

    def test_recorded_samples_preserve_values_masks_and_explicit_physics(self) -> None:
        columns = ["x_mm", "z_mm", "is_electrode"]
        for group in GROUPS:
            columns += [f"{group}_potential_v", *(f"{group}_e{axis}_v_per_mm" for axis in "xyz")]
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "basis.csv"
            rows = []
            for x in (1, -1):
                for z in (2, 0, -2):
                    row = {name: index + x + z for index, name in enumerate(columns)}
                    row.update(x_mm=x, z_mm=z, is_electrode=int(x == 1 and z == 2))
                    rows.append(row)
            def write() -> None:
                with path.open("w", newline="", encoding="utf-8") as stream:
                    writer = csv.DictWriter(stream, fieldnames=columns, lineterminator="\n")
                    writer.writeheader()
                    writer.writerows(rows)
            write()
            samples = read_mirror_field_response_samples(path, groups=GROUPS)
            basis = ResponseBasis(**samples, normalization_v=100.0, probe_y_mm=-280.0)
            np.testing.assert_array_equal(basis.x_mm, [-1, 1])
            np.testing.assert_array_equal(basis.z_mm, [-2, 0, 2])
            self.assertEqual(basis.potential_v[1, 2, 0], rows[0]["mirror_B_potential_v"])
            self.assertEqual(basis.field_v_per_mm[1, 2, 3, 2], rows[0]["mirror_E_ez_v_per_mm"])
            self.assertTrue(basis.electrode_mask[1, 2])
            self.assertEqual(basis.probe_y_mm, -280.0)
            with self.assertRaisesRegex(RealFieldL1Error, "normalization"):
                ResponseBasis(**samples, normalization_v=0.0, probe_y_mm=-280.0)
            for key, value, message in (
                ("is_electrode", "maybe", "is_electrode"),
                ("mirror_C_ey_v_per_mm", "nan", "non-finite"),
            ):
                original = rows[0][key]
                rows[0][key] = value
                write()
                with self.assertRaisesRegex(MirrorResponseSamplesError, message):
                    read_mirror_field_response_samples(path, groups=GROUPS)
                rows[0][key] = original
            rows.append(rows[0])
            write()
            with self.assertRaisesRegex(MirrorResponseSamplesError, "duplicate"):
                read_mirror_field_response_samples(path, groups=GROUPS)

    def test_retired_workflow_module_is_absent(self) -> None:
        import importlib.util
        self.assertIsNone(importlib.util.find_spec("msplatform.workflows"))

    def test_response_shape_is_validated(self) -> None:
        with self.assertRaisesRegex(RealFieldL1Error, "do not match"):
            ResponseBasis(
                np.array([-1.0, 1.0]), np.array([-1.0, 0.0, 1.0]),
                np.zeros((2, 3, 3)), np.zeros((2, 3, 4, 3)),
                np.zeros((2, 3), dtype=bool), 1.0, 0.0,
            )

    def test_sampled_peak_excludes_electrode_nodes(self) -> None:
        field = CombinedField(harmonic_basis(electrode_peak=True), (1.0, 0.0, 0.0, 0.0))
        peak = field.sampled_peak_field()
        self.assertEqual(peak["electrode_nodes_excluded"], 1)
        self.assertLess(peak["magnitude_v_per_mm"], 1.0e5)

    def test_electrode_rejection_reports_query_and_sampled_node(self) -> None:
        field = CombinedField(harmonic_basis(electrode_peak=True), (1.0, 0.0, 0.0, 0.0))
        with self.assertRaisesRegex(
            RealFieldL1Error,
            r"query_x_mm=4.*query_z_mm=18.*nearest_x_mm=4.*nearest_z_mm=18.*grid_index=\(32,144\)",
        ):
            field.sample(4.0, 18.0, reject_electrode=True)


class TrajectoryTests(unittest.TestCase):
    def test_observed_returns_use_the_same_transverse_reduction(self) -> None:
        def result(x, alpha, extra):
            return sampled.TraceResult(1., 2. + extra, x, alpha, 0., 0.)
        dx, da = .01, .001
        returns = (result(0., 0., 0.), result(0., -.5*dx, 3*dx*dx),
                   result(0., .5*dx, 3*dx*dx), result(2*da, 0., 12*da*da),
                   result(-2*da, 0., 12*da*da))
        report = sampled.l1_map_from_returns(returns, energy_per_charge_v=100.,
            launch_direction=1, position_probe_mm=dx, angle_probe_rad=da)
        self.assertAlmostEqual(report['gamma_degrees'], 90.)
        self.assertAlmostEqual(report['determinant'], 1.)
        self.assertAlmostEqual(report['Tbar_xx_us_per_mm2'], 3., places=8)
        for bad in (returns[:-1], (sampled.TraceResult(2., 1., 0., 0., 0., 0.), *returns[1:])):
            with self.assertRaises(RealFieldL1Error):
                sampled.l1_map_from_returns(bad, energy_per_charge_v=100.,
                    launch_direction=1, position_probe_mm=dx, angle_probe_rad=da)

    def test_l1_probe_reports_failed_probe_identity(self) -> None:
        field = CombinedField(harmonic_basis(), (1.0, 0.0, 0.0, 0.0))
        with patch(
            "msplatform.components.multi_reflection_tof."
            "mirror_sampled_l1.trace_two_mirror_cycle",
            side_effect=RealFieldL1Error("fixture collision"),
        ), self.assertRaisesRegex(
            RealFieldL1Error,
            r"probe=center, energy_per_charge_v=1, launch_direction_z=-1; fixture collision",
        ):
            l1_probe_at_energy(
                field, energy_per_charge_v=1.0, launch_direction=-1,
                position_probe_mm=0.01, angle_probe_rad=0.001, trace_controls=TRACE,
            )

    def test_harmonic_field_has_ninety_degree_stable_map(self) -> None:
        field = CombinedField(harmonic_basis(), (1.0, 0.0, 0.0, 0.0))
        result = l1_probe_at_energy(
            field, energy_per_charge_v=1.0, launch_direction=1,
            position_probe_mm=0.01, angle_probe_rad=0.001, trace_controls=TRACE,
        )
        self.assertTrue(result["stable"])
        self.assertAlmostEqual(result["gamma_degrees"], 90.0, delta=0.03)
        self.assertAlmostEqual(result["determinant"], 1.0, delta=2.0e-3)
        self.assertAlmostEqual(result["reversibility_difference"], 0.0, delta=2.0e-3)
        self.assertAlmostEqual(result["full_two_mirror_period_us"], 2.0 * math.pi, delta=2.0e-4)
        self.assertAlmostEqual(result["Tbar_xx_us_per_mm2"], 0.0, delta=2.0e-5)

    def test_positive_and_negative_launches_are_symmetric(self) -> None:
        field = CombinedField(harmonic_basis(), (1.0, 0.0, 0.0, 0.0))
        positive = l1_probe_at_energy(
            field, energy_per_charge_v=1.0, launch_direction=1,
            position_probe_mm=0.01, angle_probe_rad=0.001, trace_controls=TRACE,
        )
        negative = l1_probe_at_energy(
            field, energy_per_charge_v=1.0, launch_direction=-1,
            position_probe_mm=0.01, angle_probe_rad=0.001, trace_controls=TRACE,
        )
        np.testing.assert_allclose(positive["matrix"], negative["matrix"], rtol=0, atol=2.0e-7)
        self.assertAlmostEqual(
            positive["full_two_mirror_period_us"], negative["full_two_mirror_period_us"], delta=1.0e-8,
        )

    def test_inverted_transverse_field_is_unstable(self) -> None:
        field = CombinedField(harmonic_basis(unstable_x=True), (1.0, 0.0, 0.0, 0.0))
        result = l1_probe_at_energy(
            field, energy_per_charge_v=1.0, launch_direction=1,
            position_probe_mm=0.01, angle_probe_rad=0.001, trace_controls=TRACE,
        )
        self.assertFalse(result["stable"])
        self.assertIsNone(result["gamma_degrees"])
        self.assertIsNone(result["Tbar_xx_us_per_mm2"])


class ContinuousSampledGammaTests(unittest.TestCase):
    def test_root_bracket_cannot_cross_a_rejected_original_slice(self):
        inputs = self.inputs()
        inputs['family']['members'].append(dict(l0_feasible=False, mirror_voltages_v=[0., 1., 2., 3., 5.]))
        def gamma(_basis, voltages, **_kwargs):
            return dict(objective_mean_trace_half=-1. if voltages[-1] == 0 else 1.,
                        directional_gamma_degrees=[90., 90.])
        with (patch.object(sampled, '_gamma_sample', side_effect=gamma),
              patch.object(sampled, '_refine_sampled_gamma_bracket') as refine,
              self.assertRaisesRegex(RealFieldL1Error, 'no stable gamma root bracket')):
            sampled.refine_sampled_gamma_family(**inputs)
        refine.assert_not_called()

    def inputs(self):
        basis = harmonic_basis()
        centre = int(np.flatnonzero(basis.x_mm == 0)[0])
        axis = AxisFieldResponseBasis(basis.z_mm, basis.field_v_per_mm[centre, :, :, 2], 1.0)
        potential = AxisResponseBasis(basis.z_mm, basis.potential_v[centre], 1.0)
        l1 = dict(probe_convergence_scale_factors=(1., 2., 3.), target_gamma_degrees=90.,
                  maximum_gamma_target_residual_degrees=.01, e_voltage_root_tolerance_v=.001,
                  maximum_root_iterations=60, position_probe_mm=.01, angle_probe_rad=.001,
                  maximum_adjacent_gamma_change_degrees=.001, maximum_adjacent_relative_Tbar_change=.01)
        real = dict(axis_period_authority_source=
                    "mirror.theory_requirements.real_3d_l0_voltage_family_profile.axis_period_authority",
                    maximum_axis_potential_node_mismatch_v=1e-8,
                    maximum_axis_field_node_mismatch_v_per_mm=1e-8,
                    minimum_stability_margin=0.,
                    tbar_relative_change_absolute_floor_us_per_mm2=1e-6,
                    ranking_metric_tolerances=dict(absolute_Tbar_xx_us_per_mm2=1e-6,
                        minimum_stability_margin=1e-6, sampled_peak_field_v_per_mm=.02,
                        maximum_absolute_mirror_voltage_v=.5))
        family = dict(axis_period_authority="integrated_piecewise_linear_sampled_Ez", axis_basis_schema_version=2,
                      energy_centers_ev=(.8, 1., 1.2), period_slope_derivative_step_ev=.01,
                      maximum_abs_normalized_period_slope_per_v=5e-8,
                      voltage_bounds_v={key: (-20., 20.) for key in GROUPS},
                      numerics=dict(voltage_jacobian_relative_step=.0001,
                                    least_squares_relative_tolerance=1e-12,
                                    maximum_function_evaluations_per_e_slice=120),
                      members=[dict(l0_feasible=False, mirror_voltages_v=[0., 1., 2., 3., 0.])] +
                              [dict(l0_feasible=True, mirror_voltages_v=[0., 1., 2., 3., e])
                               for e in (10., 0.)],
                      feasible_member_count=2)
        return dict(sampled_potential_axis=potential, axis_basis=axis, response_basis=basis,
                    family=family, l1=l1, real=real, trace_controls=TRACE, workers=4)

    def test_bounded_solve_keeps_bracket_ordinals_and_physical_rejections(self):
        inputs = self.inputs()
        expected_first_e = 10. / 101.
        probes = []
        def selector(_basis, voltages, **kwargs):
            self.assertEqual(kwargs["largest_scale"], 3.)
            e = voltages[-1]
            probes.append(e)
            value = -.01 if e == 0 else (1. if e == 10 else 0.)
            return dict(objective_mean_trace_half=value, directional_gamma_degrees=[90., 90.])

        for failure in ("gamma_probe_not_converged:direction=1:energy=1", "l0_period_slope_failed"):
            with self.subTest(failure=failure):
                probes.clear()
                with (
                    patch.object(sampled, "_gamma_sample", side_effect=selector),
                    patch.object(sampled_axis, "normalized_slopes", side_effect=lambda _, v, *_a:
                                 [(v[i] - target) * 1e-6 for i, target in enumerate((2., 3., 4.))]),
                    patch.object(sampled_axis, "reduced_period_from_basis", return_value=(7., (-1., 1.))),
                    patch.object(sampled, "evaluate_member", return_value=dict(
                        status="screen_fail_diagnostic_only", hard_gate_failures=[failure],
                        selection_metrics=dict(maximum_absolute_Tbar_xx_us_per_mm2=.1,
                            minimum_transverse_stability_margin=.9, sampled_peak_field_v_per_mm=2.,
                            maximum_absolute_mirror_voltage_v=10.))) as screen,
                ):
                    result = sampled.refine_sampled_gamma_family(**inputs)
                root = result["roots"][0]
                self.assertEqual(root["source_bracket_member_indices"], [2, 1])
                self.assertAlmostEqual(probes[2], expected_first_e)
                np.testing.assert_allclose(root["mirror_voltages_v"], [0., 2., 3., 4., expected_first_e])
                self.assertEqual(screen.call_args.kwargs["energy_points_v"], (.8, 1., 1.2))
                self.assertEqual(screen.call_args.kwargs["probe_scale_factors"], (1., 2., 3.))
                self.assertEqual(result["fixed_0p25mm_validation_candidates"]["selected_root_indices"],
                                 [] if failure == "l0_period_slope_failed" else [0])
                self.assertIn("not_native_simion", result["qualification"])

    def test_no_bracket_or_unknown_optimizer_error_cannot_be_ranked(self):
        inputs = self.inputs()
        with patch.object(sampled, "_gamma_sample", return_value={"objective_mean_trace_half": 1.}):
            with self.assertRaisesRegex(RealFieldL1Error, "no stable gamma root bracket"):
                sampled.refine_sampled_gamma_family(**inputs)
        with (
            patch.object(sampled, "_gamma_sample", side_effect=[
                {"objective_mean_trace_half": 1.}, {"objective_mean_trace_half": -1.},
            ]),
            patch.object(sampled_axis, "least_squares", side_effect=RuntimeError("unexpected optimizer defect")),
        ):
            with self.assertRaisesRegex(RuntimeError, "unexpected optimizer defect"):
                sampled.refine_sampled_gamma_family(**inputs)

    def test_rejected_l0_trial_is_retained_without_discarding_an_independent_root(self):
        inputs = self.inputs()
        inputs['family']['members'].append(dict(l0_feasible=True, mirror_voltages_v=[0., 1., 2., 3., 5.]))
        inputs['family']['feasible_member_count'] = 3

        def gamma(_basis, voltages, **_kwargs):
            e = voltages[-1]
            objective = -1. if e in (0., 10.) else (1. if e == 5. else 0.)
            return dict(objective_mean_trace_half=objective, directional_gamma_degrees=[90., 90.])

        def member(_basis, *, e_voltage_v, **_kwargs):
            passed = e_voltage_v > 5.
            return dict(l0_feasible=passed, mirror_voltages_v=[0., 2., 3., 4., e_voltage_v],
                        normalized_period_slopes_per_v=[1e-9 if passed else 1e-6]*3,
                        reduced_periods_mm_per_sqrt_v=[2.]*3, turning_points_mm=[[-1., 1.]]*3,
                        optimizer_success=passed, function_evaluations=3 if passed else 120)

        with (patch.object(sampled, '_gamma_sample', side_effect=gamma),
              patch.object(sampled, 'solve_fixed_e_l0_member', side_effect=member),
              patch.object(sampled, 'evaluate_member', return_value=dict(
                  status='screen_pass_diagnostic_only', hard_gate_failures=[],
                  selection_metrics=dict(maximum_absolute_Tbar_xx_us_per_mm2=.1,
                      minimum_transverse_stability_margin=.9, sampled_peak_field_v_per_mm=2.,
                      maximum_absolute_mirror_voltage_v=10.))) as evaluate):
            result = sampled.refine_sampled_gamma_family(**inputs)
        rejected, accepted = result['roots']
        self.assertFalse(rejected['l0_feasible'])
        self.assertEqual(rejected['failure_reason'], 'gamma continuation trial left the L0 family')
        self.assertEqual(rejected['source_bracket_member_indices'], [2, 3])
        self.assertEqual(rejected['normalized_period_slopes_per_v'], [1e-6]*3)
        self.assertEqual(rejected['function_evaluations'], 120)
        self.assertTrue(accepted['l0_feasible'])
        evaluate.assert_called_once()
        self.assertEqual(result['fixed_0p25mm_validation_candidates']['selected_root_indices'], [1])

    def test_gamma_endpoints_keep_observation_and_failure_against_linear_family_identity(self):
        import tempfile
        from pathlib import Path
        from msplatform.results.mr_mirror_family import publish_sampled_gamma_endpoints, read_sampled_gamma_endpoints

        members = [
            dict(e_slice_index=index, mirror_voltages_v=[0., 1., 2., 3., float(index)], l0_feasible=index != 1)
            for index in range(3)
        ]
        measured = dict(members[0], source_index=0,
                        field_consistent_endpoint_status="stable_gamma_preflight_complete", gamma_objective=0.0,
                        gamma_preflight=dict(objective_mean_trace_half=0.0, directional_trace_half=[0.1, -0.1],
                                             directional_gamma_degrees=[84., 96.], directional_stability_margin=[.9, .9]))
        no_observation = dict(members[2], source_index=2, field_consistent_endpoint_status="gamma_preflight_failed",
                              gamma_preflight_error="no stable field domain")
        screen = dict(field_consistent_endpoints=[measured, no_observation], bracket_count=0)
        with tempfile.TemporaryDirectory() as directory:
            table_path = Path(directory) / "sampled_gamma_endpoints.parquet"
            receipt = publish_sampled_gamma_endpoints(screen, {"members": members}, table_path)
            self.assertNotIn("field_consistent_endpoints", receipt)
            reopened = read_sampled_gamma_endpoints(receipt, {"members": members}, table_path)
            self.assertEqual(reopened, screen["field_consistent_endpoints"])
            self.assertNotIn("gamma_objective", reopened[1])
            replaced_family = dict(members=[dict(members[0], mirror_voltages_v=[0., 2., 2., 3., 0.]), *members[1:]])
            with self.assertRaisesRegex(ValueError, "different voltage family"):
                read_sampled_gamma_endpoints(receipt, replaced_family, table_path)
            with self.assertRaisesRegex(ValueError, "exact voltage-family"):
                publish_sampled_gamma_endpoints(dict(screen, field_consistent_endpoints=[no_observation, measured]),
                                                {"members": members}, table_path.with_name("wrong.parquet"))

    def test_source_axis_mismatch_refuses_before_integrating(self):
        inputs = self.inputs()
        axis = inputs["axis_basis"]
        inputs["axis_basis"] = AxisFieldResponseBasis(axis.z_mm, axis.ez_response_v_per_mm + 1., 1.)
        with patch.object(sampled, "_gamma_sample") as gamma:
            with self.assertRaisesRegex(RealFieldL1Error, "axis and transverse node responses differ"):
                sampled.refine_sampled_gamma_family(**inputs)
        gamma.assert_not_called()

    def test_actual_sampled_screen_resolves_nominal_two_direction_and_off_energy_scope(self):
        inputs = self.inputs()
        report = sampled.evaluate_member(
            inputs["response_basis"], [0., 1., 0., 0., 0.],
            energy_points_v=(.8, 1., 1.2), period_slope_derivative_step_v=.01,
            probe_scale_factors=(1., 2., 3.), position_probe_mm=.01, angle_probe_rad=.001,
            trace_controls=TRACE, target_gamma_degrees=90., maximum_gamma_target_residual_degrees=.01,
            maximum_adjacent_gamma_change_degrees=.001, maximum_adjacent_relative_tbar_change=.01,
            tbar_relative_change_absolute_floor_us_per_mm2=1e-6, minimum_stability_margin=.5,
            maximum_abs_normalized_period_slope_per_v=5e-8, gamma_target_is_acceptance_gate=True,
        )
        self.assertEqual(set(report["directions"]), {"-1", "1"})
        for energies in report["directions"].values():
            self.assertEqual([len(data["scales"]) for data in energies.values()], [1, 3, 1])
            nominal = energies["1"]["scales"][-1]
            self.assertTrue(nominal["stable"])
            self.assertAlmostEqual(nominal["gamma_degrees"], 90., places=5)
        np.testing.assert_allclose(report["normalized_period_slopes_per_v"], np.zeros(3), atol=5e-8)


if __name__ == "__main__":
    unittest.main()
