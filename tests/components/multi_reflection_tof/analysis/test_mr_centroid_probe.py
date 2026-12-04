"""Recorded centroid handoff mathematics uses the original phase-space events."""
import copy
import unittest

from msplatform.components.multi_reflection_tof.centroid_probe import centroid_event_rows, centroid_probe_handoff
from msplatform.components.multi_reflection_tof.prism_handoff import ProjectPhaseSpaceState
from tests.components.multi_reflection_tof.analysis.test_two_prism_handoff import _events


class CentroidProbeTests(unittest.TestCase):
    def test_observed_and_incomplete_handoff(self):
        source = ProjectPhaseSpaceState((0.0, -55.0, 0.0), (0.0, 0.0, -1.0))
        events = _events()
        before = copy.deepcopy(events)
        kwargs = dict(target_positive_mirror_turn_y_mm=0.0,
                      target_low_field_tangent_ratio_vy_over_vz=0.5)
        result = centroid_probe_handoff(events, source, **kwargs)
        self.assertEqual(result['status'], 'observed')
        self.assertEqual(result['particle_id'], 1)
        self.assertEqual(result['positive_mirror_turn_state']['position_mm'], (0.0, 0.0, 280.0))
        self.assertEqual(result['p2_low_field_reference_state']['velocity_mm_per_us'], (0.0, 1.0, 2.0))
        self.assertEqual(events, before)
        incomplete = centroid_probe_handoff(events[:3], source, **kwargs)
        self.assertEqual(incomplete['status'], 'incomplete')
        self.assertTrue(incomplete['reason'])

    def test_event_energy_and_signed_angle_keep_original_definition(self):
        rows = centroid_event_rows(_events(), mass_amu=100)
        self.assertEqual(len(rows), 5)
        self.assertAlmostEqual(rows[0]['signed_angle_yz_degrees'], 153.434948822922)
        self.assertAlmostEqual(rows[0]['K_eV'], rows[0]['Ex_eV'] + rows[0]['Ey_eV'] + rows[0]['Ez_eV'])


if __name__ == '__main__':
    unittest.main()
