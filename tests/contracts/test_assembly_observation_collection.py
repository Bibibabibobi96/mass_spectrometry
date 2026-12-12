"""Assembly accepted-wire admission; synthetic logs, no native solver claim."""
import copy
import unittest
from pathlib import Path
from msplatform.adapters.simion.rf_tracing_collection import (
    _collect_assembly_observations, _assembly_observation_contract, _mr_phase_origin,
)


class AssemblyCollectionTests(unittest.TestCase):
    def setUp(self):
        self.metadata = dict(native_instance_observations=dict(marker='ASSEMBLY_NATIVE_INSTANCE_TRANSITION_V1', semantics='accepted_interval_actual_native_endpoints', none_instance=0, slot_roles=['background', 'oa']), ideal_surface_observations=dict(marker='ASSEMBLY_IDEAL_SURFACE_CROSSING_V1', semantics='opposite_side_accepted_bracket_with_bounded_aperture', definitions=[dict(instance_id='oa',member_id='sheet',axis=0,world_coordinate_mm=0,minimum_mm=[0,-1,-1],maximum_mm=[0,1,1],inclusion=dict(kind='rectangle'))]))
        self.transition = dict(particle_id=7,ion=1,old_instance=1,new_instance=2,old_role='background',new_role='oa',start_time_us=0,instrument_time_us=1,start_position_mm=[-1,0,0],position_mm=[1,0,0])
        self.sheet = dict(particle_id=7,ion=1,old_instance=1,new_instance=2,instance_id='oa',member_id='sheet',direction='positive',occurrence=1,start_time_us=0,end_time_us=1,instrument_time_us=.5,position_mm=[0,0,0])

    def collect(self, rows):
        return _collect_assembly_observations([(kind,row,[7],Path('native.log'),i) for i,(kind,row) in enumerate(rows,1)],self.metadata,{7:dict(instrument_time_us=0)},{7:dict(instrument_time_us=2)})

    def test_summary_references_and_zero_events(self):
        result=self.collect([('transition',self.transition),('surface',self.sheet)])
        self.assertEqual([r['count'] for r in result['counts']],[1,1])
        self.assertEqual(result['order'][1]['raw_line_number'],2)
        self.assertNotIn('position_mm',str(result))
        self.assertEqual(self.collect([])['counts'],[])

    def test_bounded_field_witness_preserves_one_particle_and_native_brackets(self):
        self.metadata['native_instance_observations']['slot_roles'].append('tof')
        self.metadata['field_selection_pulse'] = dict(mode='timed', time_us=.5, width_us=1.)
        leaving = dict(self.transition, old_instance=2, new_instance=1, old_role='oa', new_role='background',
                       start_time_us=.5, instrument_time_us=1.)
        entering = dict(self.transition, old_instance=1, new_instance=3, old_role='background', new_role='tof',
                        start_time_us=1.1, instrument_time_us=1.4)

        def collect(second, keep_first=True):
            originals = ({7: dict(instrument_time_us=0), 8: dict(instrument_time_us=0)},
                         {7: dict(instrument_time_us=2), 8: dict(instrument_time_us=2)})
            rows = [leaving] if keep_first else []
            if second is not None:
                rows.append(second)
            wire = [('transition', row, [7, 8], Path('native.log'), i) for i, row in enumerate(rows, 1)]
            return _collect_assembly_observations(wire, self.metadata, *originals)['field_selection_witness']

        result = collect(entering)
        self.assertEqual(result, [dict(transition, old_workpoint='on', new_workpoint='on')
                                  for transition in (leaving, entering)])
        self.assertEqual(len(collect(dict(entering, ion=2, particle_id=8))), 1)
        self.assertEqual(len(collect(dict(entering, instrument_time_us=1.5))), 1)  # closing edge is OFF
        almost_open = dict(leaving, start_time_us=.499)
        self.assertEqual(collect(almost_open, keep_first=False)[0]['old_workpoint'], 'off')
        self.assertEqual(len(collect(dict(entering, start_time_us=.9))), 1)  # overlapping brackets do not combine
        self.assertEqual(collect(None, keep_first=False), [])
        with self.assertRaisesRegex(ValueError, 'native slot'):
            collect(dict(entering, new_instance=99))

    def test_missing_metadata_rejected(self):
        for name in self.metadata:
            broken=copy.deepcopy(self.metadata);del broken[name]
            with self.assertRaises(ValueError):_assembly_observation_contract(broken)

    def test_malformed_identity_roles_lifecycle_site_and_occurrence(self):
        for kind, original, changes in [('transition',self.transition,dict(old_role='wrong')),('transition',self.transition,dict(new_instance=3)),('transition',self.transition,dict(old_instance=2)),('transition',self.transition,dict(start_position_mm=[True,0,0])),('surface',self.sheet,dict(member_id='other')),('surface',self.sheet,dict(direction='outward')),('surface',self.sheet,dict(occurrence=2)),('surface',self.sheet,dict(position_mm=[.1,0,0])),('surface',self.sheet,dict(position_mm=[0,2,0])),('surface',self.sheet,dict(end_time_us=3)),('surface',self.sheet,dict(instrument_time_us=float('nan'))),('surface',self.sheet,dict(particle_id=8)),('surface',self.sheet,dict(ion=True))]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.collect([(kind,dict(original,**changes))])
        with self.assertRaisesRegex(ValueError,'occurrence'):self.collect([('surface',self.sheet),('surface',self.sheet)])

    def test_mr_turn_needs_same_particle_crossing_and_continued_native_lifetime(self):
        declaration = dict(frame_id='mr', particle_id=7, arm_observation_id='p2_exit',
                           entry_path=[dict(observation_id='p2_entry', direction='outward')],
                           arm_aperture_mm=dict(x_mm=[-1, 1], y_mm=[0, 2]),
                           mirror_regions=dict(positive=dict(z_min_mm=8, z_max_mm=12)))
        plane = dict(observation_id='p2_exit', particle_id=7, direction='outward', instrument_time_us=4.,
                     x_mm=0, y_mm=1, vy_mm_per_us=1, vz_mm_per_us=1)
        turn = dict(ion=1, particle_id=7, instrument_time_us=6., position_mm=[0, 1, 10],
                    velocity_mm_per_us=[0, 2, 0], bracket_start_us=5., bracket_end_us=7.,
                    localization='linear_bracket')

        entry = dict(plane, observation_id='p2_entry', instrument_time_us=3.)

        def admit(rows, *, frame='mr', crossing=plane, path=(entry,)):
            raw = [(row, [7, 8]) for row in rows]
            return _mr_phase_origin(raw, declaration, frame, dict(status='complete', rows=[crossing, *path]),
                                    {7: dict(instrument_time_us=1)}, {7: dict(instrument_time_us=9)})

        result = admit([turn])
        self.assertEqual((result['z_mm'], result['instrument_time_us'], result['vz_mm_per_us']), (10, 6, 0))
        self.assertIsNone(admit([]))
        self.assertEqual(admit([dict(turn, bracket_start_us=6., localization='sampled_zero')])['localization'],
                         'sampled_zero')
        self.assertEqual(admit([turn], path=(dict(plane, instrument_time_us=2.), entry)), result)
        with self.assertRaisesRegex(ValueError, 'entry sequence'):
            admit([turn], path=())
        for changed in (dict(ion=2), dict(particle_id=8), dict(position_mm=[0, 1, 13]),
                        dict(velocity_mm_per_us=[0, 2, 0.1]), dict(bracket_start_us=3),
                        dict(bracket_end_us=10), dict(localization='sampled_zero')):
            with self.subTest(changed=changed), self.assertRaises(ValueError):
                admit([dict(turn, **changed)])
        for crossing in (dict(plane, particle_id=8), dict(plane, direction='inward'), dict(plane, x_mm=2)):
            with self.subTest(crossing=crossing), self.assertRaises(ValueError):
                admit([turn], crossing=crossing)
        with self.assertRaisesRegex(ValueError, 'duplicated'):
            admit([turn, turn])
        with self.assertRaisesRegex(ValueError, 'local frame'):
            admit([turn], frame='other')
