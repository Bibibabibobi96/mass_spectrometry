from __future__ import annotations

import math
import unittest

import numpy as np

from msplatform.components.multi_reflection_tof.mirror_sampled_axis import (
    AxisFieldResponseBasis,
    AxisResponseBasis,
    normalized_slopes,
    reduced_period_from_basis,
)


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

    def test_rejects_voltage_vector_with_wrong_dimension(self) -> None:
        z = np.linspace(-10.0, 10.0, 41)
        basis = AxisResponseBasis(z, np.zeros((len(z), 4)), 10000.0)
        with self.assertRaises(Exception):
            basis.potential((1.0, 2.0, 3.0))

    def test_exact_recorded_axis_cells_feed_the_existing_potential_and_field_models(self):
        import csv
        import tempfile
        from pathlib import Path
        from msplatform.results.mirror_axis_response_samples import read_mirror_axis_response_samples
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
        from msplatform.results.mirror_axis_response_samples import read_mirror_axis_response_samples
        from msplatform.components.multi_reflection_tof.mirror_sampled_axis import GROUPS
        columns=['z_mm',*[name for group in GROUPS for name in (group+'_potential_v',group+'_ez_v_per_mm')]]
        with tempfile.TemporaryDirectory() as directory:
            path=Path(directory)/'axis.csv'
            for text in ('z_mm\n0\n',','.join(columns)+'\n0,'+','.join(['nan']+['0']*7)+'\n',
                         ','.join(columns)+'\n'+'0,'+','.join(['0']*8)+'\n'+'0,'+','.join(['0']*8)+'\n'):
                path.write_text(text)
                with self.assertRaises(ValueError):read_mirror_axis_response_samples(path,groups=GROUPS)

    def test_retired_leaf_is_not_an_import_alias(self):
        import importlib.util
        self.assertIsNone(importlib.util.find_spec('msplatform.workflows.mr_design.mirror_real_field_voltage_family'))


if __name__ == "__main__":
    unittest.main()
