"""Synthetic IP–MR scalar validity and report must describe the same bytes."""
import struct
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch
from tests.contracts.test_support import ip_mr_sampled_field_fixture as fixture

class SampledFixtureMaskTests(unittest.TestCase):
    def test_current_synthetic_geometry_is_new_and_keeps_frozen_v1_rejected(self):
        import json
        from msplatform.components.catalog import resolve_component
        old_path=fixture.mf.ROOT/'tests/contracts/test_support/ip_mr_current_requests.json'
        original=old_path.read_bytes()
        old=json.loads(original)
        with self.assertRaises(ValueError):
            resolve_component(old['component_requests']['mrtof'])
        assembly,compiled,model=fixture._fixture_geometry()
        self.assertEqual(assembly.composition_plan['schema_version'],9)
        self.assertEqual(assembly.composition_plan['composition']['schema_version'],5)
        current=assembly.components_source['mrtof']['contract']
        self.assertEqual(current['schema_version'],2)
        self.assertNotEqual(current,old['component_requests']['mrtof']['design']['contract'])
        self.assertEqual(model.document['source_status'],'not_requested')
        self.assertEqual(model.document['field_status'],'not_solved')
        self.assertEqual(old_path.read_bytes(),original)

    def test_mask_matches_report_and_potential_is_unchanged(self):
        class Case:
            projection={'assembly_frame_id':'world'}
            sample_grid=dict(origin_mm=[-400.]*3,pitch_mm=[500.]*3,dimensions=[3]*3)
            geometry={'fixture':'geometry','manifest':{'inert':True}}
            def publish(self,name,kind,data,metadata,**kwargs):
                if kind=='scalar_field_samples': self.samples=data
                return {'fixture':name,'manifest':{'inert':True}}
        case=Case()
        with patch.object(fixture,'open_artifact',return_value=SimpleNamespace(data_path=lambda _:Path('inert.mph'),data_records={'model':{'inert':True}})):
            fixture.sample(case,'carrier',{})
        data=case.samples; potential=data['field_v']; validity=data['field_valid']; report=data['report']
        self.assertEqual(potential[:56],validity[:56])
        self.assertEqual(potential[56:],bytes(27*8))
        values=struct.unpack('<27d',validity[56:])
        self.assertEqual(values,(1.,)*27)
        self.assertEqual(sum(v==1. for v in values),report['fem_valid'])
        self.assertEqual(sum(v==0. for v in values),report['invalid_count'])

if __name__=='__main__': unittest.main()
