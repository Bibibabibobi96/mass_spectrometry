"""RF-IP public preflight preserves the original-birth contract."""
import tempfile
import unittest
from pathlib import Path

from msplatform.inputs.tracing_author import read_trace_author
from msplatform.applications.native_tracing import _assembly, _flight_request, preflight_native
from msplatform.particle_release.realization import realize_particle_release
from tests.contracts.test_support.rf_ip_native_input import write_rf_ip_author_fixture


class PublicRfIpTests(unittest.TestCase):
    def test_original_birth_contract_and_scientific_preflight(self):
        with tempfile.TemporaryDirectory() as temporary:
            recipe = read_trace_author(write_rf_ip_author_fixture(Path(temporary))).to_dict()
            instrument = _assembly(recipe)
            particles = realize_particle_release(recipe["resolved_release"])[0]
            propagation, observations = _flight_request(recipe, instrument, particles)
            self.assertEqual(propagation["publication_contract"], "original_birth_si_v1")
            self.assertEqual(propagation["scope"], "continuous_assembly")
            self.assertEqual(observations["plane_observations"], [])
            report = preflight_native(recipe)
            self.assertTrue(report["implemented"])
            self.assertFalse(report["native_verified"])
            self.assertEqual(report["verification_scope"], "scientific_compilation_only")


    def test_retired_native_toml_and_nested_json_are_rejected(self):
        import json
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary)
            author=write_rf_ip_author_fixture(root)
            raw=json.loads(author.read_bytes())
            self.assertEqual(raw['schema_version'],4)
            self.assertNotIn('study',raw)
            old=root/'old.toml';old.write_text('schema_version = 2\n[study]\npath = "study.json"\n',encoding='utf-8')
            with self.assertRaisesRegex(ValueError,'native tracing requires direct schema 4 JSON'):
                read_trace_author(old)
            raw['study']={'document':{}}
            old=root/'nested.json';old.write_text(json.dumps(raw),encoding='utf-8')
            with self.assertRaises(ValueError):
                read_trace_author(old)
