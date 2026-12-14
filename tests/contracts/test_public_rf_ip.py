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


    def test_self_consistent_nonzero_frozen_epoch_is_not_a_supported_native_schedule(self):
        import base64
        import copy
        import json
        from msplatform.inputs.native_trace_contract import NATIVE_AUTHOR_FIELDS, _snapshot, build_native_inputs

        with tempfile.TemporaryDirectory() as temporary:
            recipe = read_trace_author(write_rf_ip_author_fixture(Path(temporary))).to_dict()
            source = {key: copy.deepcopy(recipe[key]) for key in NATIVE_AUTHOR_FIELDS}
            snapshots = copy.deepcopy(recipe['resource_snapshots'])
            epoch, authority = 'instrument_epoch_v1.json', 'instrument_clock_authority_v1.json'
            snapshots[epoch] = _snapshot(b'{"instrument_time_us":3.25}')
            digest = snapshots[epoch]['sha256']
            contract = json.loads(base64.b64decode(snapshots[authority]['bytes_base64']))
            contract['authority']['sha256'] = digest
            snapshots[authority] = _snapshot(json.dumps(contract).encode('utf-8'))
            source['release']['clock']['authority_sha256'] = digest
            source['drive']['ip_schedule']['clock']['authority_sha256'] = digest
            frozen = build_native_inputs(source, snapshots)
            self.assertNotEqual(frozen['input_id'], recipe['input_id'])
            with self.assertRaisesRegex(ValueError, 'requires the existing zero instrument epoch'):
                preflight_native(frozen, check_host=False)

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
