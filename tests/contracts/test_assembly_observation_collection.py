"""Assembly accepted-wire admission; synthetic logs, no native solver claim."""
import copy
import unittest
from pathlib import Path
from msplatform.adapters.simion.rf_tracing_collection import _collect_assembly_observations, _assembly_observation_contract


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

    def test_missing_metadata_rejected(self):
        for name in self.metadata:
            broken=copy.deepcopy(self.metadata);del broken[name]
            with self.assertRaises(ValueError):_assembly_observation_contract(broken)

    def test_malformed_identity_roles_lifecycle_site_and_occurrence(self):
        for kind, original, changes in [('transition',self.transition,dict(old_role='wrong')),('transition',self.transition,dict(new_instance=3)),('transition',self.transition,dict(old_instance=2)),('transition',self.transition,dict(start_position_mm=[True,0,0])),('surface',self.sheet,dict(member_id='other')),('surface',self.sheet,dict(direction='outward')),('surface',self.sheet,dict(occurrence=2)),('surface',self.sheet,dict(position_mm=[.1,0,0])),('surface',self.sheet,dict(position_mm=[0,2,0])),('surface',self.sheet,dict(end_time_us=3)),('surface',self.sheet,dict(instrument_time_us=float('nan'))),('surface',self.sheet,dict(particle_id=8)),('surface',self.sheet,dict(ion=True))]:
            with self.subTest(changes=changes),self.assertRaises(ValueError):self.collect([(kind,dict(original,**changes))])
        with self.assertRaisesRegex(ValueError,'occurrence'):self.collect([('surface',self.sheet),('surface',self.sheet)])
