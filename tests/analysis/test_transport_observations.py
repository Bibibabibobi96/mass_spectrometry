"""Independent scalar checks of observed transport in explicit mm/eV units."""
import math
import unittest

from msplatform.analysis.particles.transport import summarize_transport_observations


class TransportObservationTests(unittest.TestCase):
    def summarize(self, **changes):
        values = dict(accepted_radii_mm=[3., 4.], accepted_energies_eV=[1., 3.],
                      maximum_path_radii_mm=[7., 9.], entrance_radii_mm=[0., 1.5, math.nan, math.inf],
                      exit_radii_mm=[-math.inf, 1., 2.], entrance_limit_mm=1., exit_limit_mm=None)
        return summarize_transport_observations(**(values | changes))

    def test_radius_energy_sample_deviation_and_finite_crossing_counts(self):
        self.assertEqual(self.summarize(), dict(entrance_passed=1, exit_passed=2,
            exit_rms_radius_mm=math.sqrt(12.5), mean_output_energy_eV=2.,
            output_energy_standard_deviation_eV=math.sqrt(2.), maximum_trajectory_radius_mm=9.))

    def test_empty_accepted_sample_preserves_observed_cohort_and_unavailable_moments(self):
        result = self.summarize(accepted_radii_mm=[], accepted_energies_eV=[])
        self.assertIsNone(result["exit_rms_radius_mm"])
        self.assertIsNone(result["mean_output_energy_eV"])
        self.assertIsNone(result["output_energy_standard_deviation_eV"])
        self.assertEqual(result["maximum_trajectory_radius_mm"], 9.)
        self.assertEqual(self.summarize(accepted_radii_mm=[3.], accepted_energies_eV=[5.])[
            "output_energy_standard_deviation_eV"], None)

    def test_absent_or_partial_cohort_and_nonfinite_selected_values_fail(self):
        for changes in (dict(maximum_path_radii_mm=[]), dict(accepted_energies_eV=[]),
                        dict(accepted_radii_mm=[math.nan, 4.]),
                        dict(accepted_energies_eV=[1., math.inf])):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                self.summarize(**changes)

    def test_units_are_not_silently_converted_or_normalized(self):
        original = self.summarize()
        scaled = self.summarize(accepted_radii_mm=[6., 8.], accepted_energies_eV=[10., 30.],
                                maximum_path_radii_mm=[14., 18.])
        self.assertEqual(scaled["exit_rms_radius_mm"], 2 * original["exit_rms_radius_mm"])
        self.assertEqual(scaled["maximum_trajectory_radius_mm"], 18.)
        self.assertEqual(scaled["mean_output_energy_eV"], 20.)
        self.assertEqual(scaled["output_energy_standard_deviation_eV"], math.sqrt(200.))
