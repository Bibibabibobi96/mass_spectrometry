"""Split detector budget equals the existing SIMION PA-set forecast."""
import hashlib
import json
import math
from pathlib import Path
import tempfile
import unittest

from msplatform.inputs.tracing_author import read_trace_author
from msplatform.applications.native_tracing import preflight_native


EXAMPLES = Path(__file__).resolve().parents[2]/'src/msplatform/examples'


class SplitDetectorBudgetTests(unittest.TestCase):
    def test_only_engineering_limit_and_author_envelope_changed(self):
        # Derived independently from c8479985da7d682cf406509fdd3c3428d6f51ea4.
        # Its original 64 MiB author byte witnesses are respectively
        # 71ec596ce5f1535dcccf9eac6f8577ba17ccfe9b7674c3ab842f5d3ea5c5e348 and
        # b060fb4454fc5cccffc463e8d8a014e4839b7950c7a6b1199b5394d3154626fb.
        frozen_science = {
            'oa_split_tof_native_small_v1': '3064125a155cc46359206ff309156a3817c9de515b8eec2bafa32bec2b727cb0',
            'rf_split_oatof_native_small_v1': 'd101801b2995722911b271a2ce1bf957e553c941a560a45873cf8f8256cd0137',
        }
        keys = ('component_requests', 'drive', 'model_input_sources', 'numerics', 'physics', 'release', 'composition')
        for stem, expected_digest in frozen_science.items():
            with self.subTest(stem=stem):
                path = EXAMPLES / (stem + '.json')
                actual = path.read_bytes()
                author = read_trace_author(path)
                self.assertEqual(author.source_bytes, actual)
                document = json.loads(actual)
                detector = document['numerics']['geometry']['geometry_build']['detector']
                self.assertEqual(detector['max_mib'], 128.0)
                detector['max_mib'] = 64.0
                release = document['release']['release_spec']
                self.assertEqual(release['schema_version'], 2)
                self.assertEqual(release['role'], 'repository_particle_release')
                self.assertEqual(release['species'].pop('species_kind'), 'ion')
                release.update(schema_version=1, role='repository_ion_release')
                # The historical author used recipe v2; its numerical/physical
                # composition was projected with the canonical component IDs.
                composition = document['composition']
                self.assertEqual(composition.pop('schema_version'), 5)
                self.assertEqual(composition.pop('role'), 'assembly_composition')
                projection = {key: document[key] for key in keys}
                encoded = json.dumps(projection, ensure_ascii=False, sort_keys=True,
                                     separators=(',', ':'), allow_nan=False).encode('utf-8')
                self.assertEqual(hashlib.sha256(encoded).hexdigest(), expected_digest)

    def test_real_author_preflight_enforces_existing_lua_forecast(self):
        stem='oa_split_tof_native_small_v1'
        original=json.loads((EXAMPLES/(stem+'.json')).read_text(encoding='utf8'))
        estimate=165*165*126*8*3.25/1024**2
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            for limit, accepted in ((64.,False),(math.nextafter(estimate,-math.inf),False),(estimate,True),(128.,True)):
                with self.subTest(limit=limit):
                    document=json.loads(json.dumps(original))
                    document['numerics']['geometry']['geometry_build']['detector']['max_mib']=limit
                    author = root / (stem + '.json')
                    author.write_text(json.dumps(document, ensure_ascii=False), encoding='utf8')
                    if accepted:
                        self.assertTrue(preflight_native(read_trace_author(author).to_dict())['implemented'])
                    else:
                        with self.assertRaisesRegex(ValueError,'estimated detector PA set'):
                            preflight_native(read_trace_author(author).to_dict())


if __name__ == '__main__': unittest.main()
