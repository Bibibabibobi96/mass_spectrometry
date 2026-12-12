"""Public direct native input with its one real OA focus campaign author."""
import tempfile
import importlib.util
import hashlib
import json
import unittest
from pathlib import Path
from msplatform.inputs.tracing_author import read_trace_author
from msplatform.particle_release.authoring import sample_release
from tests.contracts.test_support.oa_focus_native_input import make_focus_native_input

class FocusNativeAuthorTests(unittest.TestCase):
    def test_authored_focus_triplet_keeps_the_canonical_center_and_only_changes_z(self):
        from msplatform.particle_release.cylinder import CONTROLLED_AXIS_PAIR_STRATEGY

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            author, inputs, _ = make_focus_native_input(root)
            default = sample_release(read_trace_author(author).to_dict()['resolved_release']).to_dict()['rows']
            path = root / 'focus_campaign.json'
            campaign = json.loads(path.read_bytes())
            spec = campaign['release_spec']
            spec['particle_count'] = 3
            half_span_mm = spec['geometry']['height_mm'] / 4.
            spec['sampling'].update(strategy=CONTROLLED_AXIS_PAIR_STRATEGY, controlled_axis='z',
                                    controlled_axis_half_span_mm=half_span_mm)
            payload = json.dumps(campaign).encode('utf-8')
            path.write_bytes(payload)
            inputs['model_input_sources']['oa_focus_campaign']['sha256'] = hashlib.sha256(payload).hexdigest()
            author.write_text(json.dumps(inputs), encoding='utf-8')
            resolved = read_trace_author(author).to_dict()['resolved_release']
            rows = sample_release(resolved).to_dict()['rows']
            self.assertEqual([row['particle_id'] for row in rows], [1, 2, 3])
            self.assertEqual(rows[0], default[0])
            for row, sign in zip(rows[1:], (-1, 1), strict=True):
                self.assertAlmostEqual(row['position_z_mm'] - rows[0]['position_z_mm'], sign * half_span_mm)
                self.assertEqual({k: v for k, v in row.items() if k not in ('particle_id', 'position_z_mm')},
                                 {k: v for k, v in rows[0].items() if k not in ('particle_id', 'position_z_mm')})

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
