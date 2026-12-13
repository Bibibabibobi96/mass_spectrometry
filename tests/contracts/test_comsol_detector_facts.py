"""Shared producer/consumer validation of COMSOL native detector facts."""
import copy
import unittest

from msplatform.adapters.comsol.detector_facts import validate_comsol_particle_facts


class ComsolDetectorFactsTests(unittest.TestCase):
    def test_same_native_validation_accepts_exact_numeric_count(self):
        plan = {"observation_times_us":[0.0,20.0], "detector_active_face":{"surface_id":"detector_active_face"}}
        facts = {"comsol_version":"6.4", "study_completed":True, "particle_count":4.0,
            "stored_times_us":[0.0,20.0], "boundary_policy":"metal_and_outer_freeze_ideal_pass",
            "detector_faces":[3,5], "detector_observation_native":True}
        self.assertEqual(validate_comsol_particle_facts(facts, plan, particle_count=4), "6.4")
        for name, value in (("particle_count", True), ("study_completed", False),
                            ("stored_times_us", [0.0,21.0]), ("detector_faces", []),
                            ("detector_faces", [3,3]), ("detector_observation_native", False)):
            with self.subTest(name=name, value=value):
                altered = copy.deepcopy(facts)
                altered[name] = value
                with self.assertRaises(ValueError):
                    validate_comsol_particle_facts(altered, plan, particle_count=4)
        with self.assertRaises(ValueError):
            validate_comsol_particle_facts(facts, {}, particle_count=4)


    def test_wall_contact_codes_are_bound_to_frozen_members_and_native_faces(self):
        member = dict(instance_id='oa', member_id='grid', representation_role='physical_solid')
        plan = dict(observation_times_us=[0., 20.], native=dict(members=[member]))
        row = dict(code=1, instance_id='oa', member_id='grid', faces=[3])
        facts = dict(comsol_version='6.4', study_completed=True, particle_count=4,
                     stored_times_us=[0., 20.], boundary_policy='metal_and_outer_freeze_ideal_pass',
                     metal_faces=[3], outer_faces=[4], ideal_sheet_faces=[5],
                     detector_contact_code=0, wall_contact_members=[row])
        self.assertEqual(validate_comsol_particle_facts(facts, plan, particle_count=4), '6.4')
        exterior = dict(facts, outer_contact_code=3)
        self.assertEqual(validate_comsol_particle_facts(exterior, plan, particle_count=4), '6.4')
        for change in (dict(outer_contact_code=1), dict(outer_contact_code=2), dict(outer_contact_code=4),
                       dict(outer_contact_code=True), dict(outer_faces=[]), dict(outer_faces=[3]),
                       dict(outer_faces=[5]), dict(wall_contact_members=None)):
            with self.subTest(change=change), self.assertRaises(ValueError):
                validate_comsol_particle_facts(dict(exterior, **change), plan, particle_count=4)
        for altered in (dict(row, code=2), dict(row, faces=[4]), dict(row, member_id='foreign')):
            with self.subTest(row=altered), self.assertRaises(ValueError):
                validate_comsol_particle_facts(dict(facts, wall_contact_members=[altered]), plan, particle_count=4)


if __name__ == "__main__":
    unittest.main()
