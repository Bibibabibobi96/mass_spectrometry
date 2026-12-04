"""Public direct native input with its one real OA focus campaign author."""
import tempfile
import importlib.util
import json
import unittest
from pathlib import Path
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.particle_release.authoring import sample_release
from tests.contracts.test_support.oa_focus_native_input import make_focus_native_input

class FocusNativeAuthorTests(unittest.TestCase):
    def test_one_frozen_campaign_supplies_real_model_and_one_birth(self):
        with tempfile.TemporaryDirectory() as directory:
            author,inputs,projection=make_focus_native_input(Path(directory))
            resolved=read_trace_author(author).to_dict()
            actual=resolved['resolved_release']
            self.assertEqual(actual['role'],'canonical_birth_source_request')
            self.assertEqual(actual['release_spec'],projection['release_spec'])
            packet=sample_release(actual).to_dict()
            self.assertEqual(len(packet['rows']),100)
            self.assertEqual(packet['realization']['spec']['mother_particle_count'],1000)
            self.assertEqual(inputs['numerics']['tracing']['end_policy'],{'maximum_particle_age_us':50.})
            campaign=Path(directory)/'focus_campaign.json'
            campaign.write_text('{}',encoding='utf8')
            self.assertEqual(sample_release(actual).to_dict()['realization']['generator_rows'],
                             packet['realization']['generator_rows'])
            with self.assertRaisesRegex(ValueError,'campaign differs'):
                read_trace_author(author)


    def test_signed_focus_authors_keep_explicit_species(self):
        from tests.contracts.test_support.oa_focus_native_input import make_signed_focus_native_input
        for kind in ('negative_ion','electron'):
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as directory:
                author,_,_=make_signed_focus_native_input(Path(directory),species_kind=kind)
                if kind=='electron':
                    with self.assertRaisesRegex(ValueError,'electron tracing is not yet validated'):
                        read_trace_author(author)
                    continue
                release=read_trace_author(author).to_dict()['resolved_release']
                packet=sample_release(release).to_dict()
                self.assertEqual(len(packet['rows']),100)
                self.assertTrue(all(row['species_id']==kind and row['charge_state']==-1 for row in packet['rows']))

    def test_legacy_author_cannot_reenter_current_native_execution(self):
        self.assertIsNone(importlib.util.find_spec('tests.contracts.test_support.oa_focus_study'))
        with tempfile.TemporaryDirectory() as directory:
            author,inputs,_=make_focus_native_input(Path(directory))
            self.assertEqual(inputs['schema_version'],4)
            self.assertNotIn('study',inputs)
            self.assertNotIn('recipe_id',inputs)
            self.assertFalse((Path(directory)/'study.json').exists())
            inputs['schema_version']=2
            author.write_text(json.dumps(inputs),encoding='utf8')
            with self.assertRaisesRegex(ValueError,'unsupported native'):
                read_trace_author(author)
