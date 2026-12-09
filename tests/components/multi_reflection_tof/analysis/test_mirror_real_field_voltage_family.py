from __future__ import annotations

import math
import unittest
from unittest.mock import patch

import numpy as np

from msplatform.components.multi_reflection_tof.mirror_sampled_axis import (
    AxisFieldResponseBasis,
    AxisResponseBasis,
    GROUPS,
    normalized_slopes,
    reduced_period_from_basis,
    solve_sampled_l0_family,
)
from msplatform.contracts.machine_contracts import ModelContractError


class MirrorRealFieldVoltageFamilyTest(unittest.TestCase):

    def test_harmonic_response_has_energy_independent_period(self) -> None:
        z = np.linspace(-10.0, 10.0, 401)
        responses = np.zeros((len(z), 4))
        responses[:, 0] = 10000.0 * z * z
        basis = AxisResponseBasis(z, responses, 10000.0)

        period, turns = reduced_period_from_basis(basis, 25.0, (1.0, 0.0, 0.0, 0.0))

        self.assertAlmostEqual(period, math.pi, places=5)
        self.assertAlmostEqual(turns[0], -5.0, places=9)
        self.assertAlmostEqual(turns[1], 5.0, places=9)
        slopes = normalized_slopes(basis, (1.0, 0.0, 0.0, 0.0), (20.0, 25.0, 30.0), 0.1)
        self.assertLess(max(abs(value) for value in slopes), 1e-8)

    def test_linearly_interpolated_axis_field_integrates_to_piecewise_quadratic_potential(self) -> None:
        z = np.linspace(-10.0, 10.0, 41)
        ez_responses = np.zeros((len(z), 4))
        ez_responses[:, 0] = -20000.0 * z
        basis = AxisFieldResponseBasis(z, ez_responses, 10000.0)

        potential = basis.potential((1.0, 0.0, 0.0, 0.0))

        np.testing.assert_allclose(potential(z), z * z, rtol=0.0, atol=1.0e-12)
        np.testing.assert_allclose(potential.derivative()(z), 2.0 * z, rtol=0.0, atol=1.0e-12)
        period, turns = reduced_period_from_basis(
            basis, 25.0, (1.0, 0.0, 0.0, 0.0),
        )
        self.assertAlmostEqual(period, math.pi, places=5)
        self.assertEqual(turns, (-5.0, 5.0))

    def test_native_cell_interfaces_keep_period_within_force_bounds(self) -> None:
        z = np.arange(-329.0, 330.0)
        response = np.zeros((len(z), 4))
        response[:, 0] = -1000.0 * z * (1.0 + 0.01 * np.cos(z))
        basis = AxisFieldResponseBasis(z, response, 10000.0)
        period, turns = reduced_period_from_basis(basis, 4000.0, (1.0, 0.0, 0.0, 0.0))
        # The restoring force stays between the two harmonic force bounds.
        self.assertGreater(period, math.pi / math.sqrt(0.0505))
        self.assertLess(period, math.pi / math.sqrt(0.0495))
        self.assertAlmostEqual(turns[0], -turns[1], places=9)

    def test_rejects_voltage_vector_with_wrong_dimension(self) -> None:
        z = np.linspace(-10.0, 10.0, 41)
        basis = AxisResponseBasis(z, np.zeros((len(z), 4)), 10000.0)
        with self.assertRaises(Exception):
            basis.potential((1.0, 2.0, 3.0))

    def test_unconverged_cell_integrals_do_not_become_a_period(self) -> None:
        from types import SimpleNamespace
        from msplatform.components.multi_reflection_tof import mirror_sampled_axis as axis
        z = np.linspace(-10.0, 10.0, 41)
        response = np.zeros((len(z), 4))
        response[:, 0] = -20000.0 * z
        basis = AxisFieldResponseBasis(z, response, 10000.0)
        with patch.object(axis, "quad_vec", return_value=(np.ones(10), 1.0, SimpleNamespace(success=False))):
            with self.assertRaisesRegex(ModelContractError, "quadrature did not converge"):
                reduced_period_from_basis(basis, 25.0, (1.0, 0.0, 0.0, 0.0))

    def test_internal_negative_kinetic_path_is_still_rejected(self) -> None:
        from scipy.interpolate import PPoly
        z = np.arange(-3.0, 4.0)
        potential = PPoly(np.array([[-1., 0., 0., 0., 0., 1.],
                                   [1.5, 2., 0., 0., 2., 0.5]]), z)
        basis = AxisResponseBasis(z, np.zeros((len(z), 4)), 10000.0)
        with patch.object(AxisResponseBasis, "potential", return_value=potential):
            with self.assertRaisesRegex(ModelContractError, "materially negative kinetic energy"):
                reduced_period_from_basis(basis, 1.0, (1.0, 0.0, 0.0, 0.0))

    def test_exact_recorded_axis_cells_feed_the_existing_potential_and_field_models(self):
        import csv
        import tempfile
        from pathlib import Path
        from msplatform.io.mirror_axis_response_samples import read_mirror_axis_response_samples
        from msplatform.components.multi_reflection_tof.mirror_sampled_axis import GROUPS
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'axis.csv'
            columns=['z_mm',*[name for group in GROUPS for name in (group+'_potential_v',group+'_ez_v_per_mm')]]
            with path.open('w',newline='') as handle:
                writer=csv.DictWriter(handle,fieldnames=columns);writer.writeheader()
                for z in np.linspace(-10.,10.,41):
                    row={'z_mm':z}
                    for group in GROUPS:
                        row[group+'_potential_v']=10000*z*z if group==GROUPS[0] else 0.
                        row[group+'_ez_v_per_mm']=-20000*z if group==GROUPS[0] else 0.
                    writer.writerow(row)
            before=path.read_bytes()
            samples=read_mirror_axis_response_samples(path,groups=GROUPS)
            self.assertEqual(samples['z_mm'].tolist(),np.linspace(-10.,10.,41).tolist())
            potential=AxisResponseBasis(samples['z_mm'],samples['response_v'],10000.)
            field=AxisFieldResponseBasis(samples['z_mm'],samples['ez_response_v_per_mm'],10000.)
            for basis in (potential,field):
                period,turns=reduced_period_from_basis(basis,25.,(1.,0.,0.,0.))
                self.assertAlmostEqual(period,math.pi,places=5);self.assertEqual(turns,(-5.,5.))
            self.assertEqual(path.read_bytes(),before)

    def test_csv_refuses_missing_columns_nonfinite_and_nonincreasing_cells(self):
        import tempfile
        from pathlib import Path
        from msplatform.io.mirror_axis_response_samples import read_mirror_axis_response_samples
        from msplatform.components.multi_reflection_tof.mirror_sampled_axis import GROUPS
        columns=['z_mm',*[name for group in GROUPS for name in (group+'_potential_v',group+'_ez_v_per_mm')]]
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'axis.csv'
            for text in ('z_mm\n0\n',','.join(columns)+'\n0,'+','.join(['nan']+['0']*7)+'\n',
                         ','.join(columns)+'\n'+'0,'+','.join(['0']*8)+'\n'+'0,'+','.join(['0']*8)+'\n'):
                path.write_text(text)
                with self.assertRaises(ValueError):read_mirror_axis_response_samples(path,groups=GROUPS)

    def test_l0_fixed_e_sweeps_insert_seed_and_close_bcd_against_independent_oracle(self):
        from threading import Barrier, get_ident
        from msplatform.components.multi_reflection_tof import mirror_sampled_axis as axis

        def expected(e):
            return np.array([1 + e / 3, 1 - e / 4, e / 2])

        def slopes(_basis, voltages, _energies, _derivative_step):
            return tuple((np.asarray(voltages[:3]) - expected(voltages[3])) * 1e-5)

        z = np.array([-1., 0., 1.])
        basis = AxisFieldResponseBasis(z, np.zeros((3, 4)), 1.)
        numerical = {
            "axis_basis_schema_version": 2,
            "axis_period_authority": "integrated_piecewise_linear_sampled_Ez",
            "e_voltage_slice_count": 5,
            "voltage_jacobian_scheme": "three_point_central",
            "voltage_jacobian_relative_step": 1e-4,
            "least_squares_relative_tolerance": 1e-12,
            "maximum_function_evaluations_per_e_slice": 50,
            "continuation_predictor": "implicit_tangent_from_three_slope_jacobian",
        }
        bounds = {**dict.fromkeys(GROUPS[:3], (-4., 4.)), GROUPS[-1]: (-2., 2.)}
        rendezvous = Barrier(2, timeout=5)
        identities = [None, None]
        solve_member = axis.solve_fixed_e_l0_member

        def concurrent_member(*args, **kwargs):
            e = kwargs['e_voltage_v']
            if e in (0., 1.):
                identities[int(e)] = get_ident()
                rendezvous.wait()
            return solve_member(*args, **kwargs)

        with (patch.object(axis, "normalized_slopes", side_effect=slopes),
              patch.object(axis, "solve_fixed_e_l0_member", side_effect=concurrent_member),
              patch.object(axis, "reduced_period_from_basis", return_value=(2., (-0.5, 0.5)))):
            report = solve_sampled_l0_family(basis, (20., 25., 30.), .1, (0., 0., 0., .3),
                                             bounds, 1e-10, numerical, workers=4)
        self.assertNotEqual(identities[0], identities[1])
        self.assertEqual(report["e_voltage_slices_v"], [-2., -1., 0., .3, 1., 2.])
        self.assertEqual(report["feasible_member_count"], 6)
        self.assertTrue(report["continuation_seed_point"]["used_as_seed_only"])
        self.assertEqual(report["members"][2]["seed_e_voltage_v"], .3)
        self.assertEqual(report["members"][4]["seed_e_voltage_v"], .3)
        for index, member in enumerate(report["members"]):
            self.assertEqual(member["e_slice_index"], index)
            self.assertEqual(member["mirror_voltages_v"][0], 0.)
            np.testing.assert_allclose(member["mirror_voltages_v"][1:4], expected(member["e_voltage_v"]),
                                       rtol=0., atol=1e-8)
        with self.assertRaisesRegex(ModelContractError, "outside its bounds"):
            solve_sampled_l0_family(basis, (20., 25., 30.), .1, (0., 0., 0., 3.),
                                    bounds, 1e-10, numerical)

    def test_sampled_voltage_family_publishes_member_rows_once_and_reopens_exactly(self):
        import tempfile
        from pathlib import Path
        from msplatform.results.mr_mirror_family import publish_sampled_voltage_family, read_sampled_voltage_family

        successful = dict(e_slice_index=0, e_voltage_v=50., mirror_voltages_v=[0., 1., 2., 3., 50.],
            normalized_period_slopes_per_v=[1.e-9, 2.e-9, 3.e-9], reduced_periods_mm_per_sqrt_v=[2., 2., 2.],
            turning_points_mm=[[-1., 1.]] * 3, optimizer_success=True, optimizer_message='ok',
            function_evaluations=7, l0_feasible=True, continuation_branch='inserted_seed_slice',
            continuation_order=0, seed_e_voltage_v=50., predictor_condition_number=None,
            predictor_status='not_applicable_seed_slice')
        rejected = dict(successful, e_slice_index=1, e_voltage_v=51., mirror_voltages_v=[0., 1., 2., 3., 51.],
            normalized_period_slopes_per_v=[None, None, None], reduced_periods_mm_per_sqrt_v=[],
            turning_points_mm=[], l0_feasible=False, continuation_branch='upper_E', continuation_order=1,
            predictor_condition_number=3.1, predictor_status='implicit_tangent')
        report = dict(member_count=2, feasible_member_count=1, actual_e_slice_count=2,
                      e_voltage_slices_v=[50., 51.], members=[successful, rejected])
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'mirror_voltage_family.parquet'
            compact = publish_sampled_voltage_family(report, path)
            self.assertNotIn('members', compact)
            self.assertNotIn('e_voltage_slices_v', compact)
            self.assertEqual(read_sampled_voltage_family(compact, path), report)
            self.assertEqual(list(path.parent.iterdir()), [path])
            with self.assertRaisesRegex(ModelContractError, 'counts differ'):
                read_sampled_voltage_family(dict(compact, feasible_member_count=2), path)
            raw = path.read_bytes()
            path.write_bytes(bytes([raw[0] ^ 1]) + raw[1:])
            with self.assertRaisesRegex((ValueError, AssertionError), 'sha256|hash|SHA'):
                read_sampled_voltage_family(compact, path)

    def test_retired_leaf_is_not_an_import_alias(self):
        import importlib.util
        self.assertIsNone(importlib.util.find_spec('msplatform.workflows'))


if __name__ == "__main__":
    unittest.main()
