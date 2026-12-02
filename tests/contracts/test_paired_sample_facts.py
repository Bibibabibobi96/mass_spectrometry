"""Current-only sampling completions and exact read-only legacy wire forms."""
import json
from pathlib import Path
import tempfile
import unittest

from msplatform.adapters.comsol.paired_static_sample_facts import read_sample_facts as comsol
from msplatform.adapters.simion.paired_static_sample_facts import read_sample_facts as simion


class PairedSampleFactsTests(unittest.TestCase):
    def test_current_and_legacy_are_distinct_for_both_encodings(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'facts'
            for reader, source, legacy in ((comsol, 'comsol', 'COMSOL'), (simion, 'simion', 'SIMION')):
                def write(data):
                    path.write_text(json.dumps(data) if reader is comsol else
                                    ''.join(f'{key}={value}\n' for key, value in data.items()), encoding='utf8')
                current = dict(schema_version=2, role='paired_accelerator_field_sample_facts', field_sampler=source)
                write(current)
                self.assertEqual(reader(path)['field_sampler'], source)
                historical = dict(backend=legacy)
                write(historical)
                with self.assertRaises(ValueError):
                    reader(path)
                self.assertEqual(reader(path, allow_legacy=True)['backend'], legacy)
                invalid = [dict(current, backend=legacy), dict(historical, field_sampler=source),
                           dict(current, schema_version=1), dict(current, schema_version=True),
                           dict(current, schema_version=None), dict(current, field_sampler='other'),
                           dict(current, role='other'), dict(historical, schema_version=2)]
                for data in invalid:
                    with self.subTest(source=source, data=data):
                        write(data)
                        with self.assertRaises(ValueError):
                            reader(path, allow_legacy=True)

    def test_ambiguous_headers_and_json_are_rejected_without_rewriting(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'facts'
            for reader, raw in ((comsol, '{"backend":"COMSOL","backend":"COMSOL"}'),
                                (simion, 'backend=SIMION\nbackend=SIMION\n')):
                path.write_text(raw, encoding='utf8')
                before = path.read_bytes()
                with self.assertRaises(ValueError):
                    reader(path, allow_legacy=True)
                self.assertEqual(path.read_bytes(), before)
