"""Frozen Assembly workpoints admit small manifests, never native payloads."""
import copy
import hashlib
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

from msplatform.inputs.native_trace_assets import (freeze_field_source,
    validate_assembly_workpoints, assembly_workpoints_identity)


def manifests(root):
    result = {}
    for role in ('background', 'oa', 'tof'):
        technical = 'background' if role == 'background' else 'local'
        result[role] = {}
        for member in ('geometry', 'fields'):
            if member == 'geometry':
                keys = ['compiled_' + technical, technical + '_field.pa#',
                        technical + '_projected_nodes.parquet', technical + '_surface.parquet', technical + '_surface_state.json']
                metadata = dict(backend='simion', geometry_materialized=True,
                    raw_purpose='field_constraints_not_collision' if role == 'background' else 'exact_local_field_geometry')
            else:
                keys = ['workpoints', 'off', 'on']
                metadata = dict(backend='simion', scope='assembly_' + technical,
                    field_status='refined_without_cold_audit', collision_installation='forbidden', field_identity_sha256='A'*64)
            records = {key: dict(path='unread/' + key, exists=True, bytes=1, sha256='B'*64) for key in keys}
            product = dict(schema_version=1, kind='geometry_artifact' if member == 'geometry' else 'field_bundle',
                           status='complete', metadata=metadata, data=records)
            doc = dict(schema_version=2, role='simulation_run_manifest', status='success', lifecycle_state='terminal',
                       inputs={}, outputs=list(records.values()), products={member: product})
            path = root / (role + '-' + member + '.json')
            payload = json.dumps(doc).encode(); path.write_bytes(payload)
            result[role][member] = dict(path=path.name, sha256=hashlib.sha256(payload).hexdigest(), product_id=member)
    return result


class AssemblyWorkpointSnapshots(unittest.TestCase):
    def test_roundtrip_reads_only_six_manifests_and_path_free_identity(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder); refs = manifests(root)
            original = Path.read_bytes; seen = []
            def read(path):
                seen.append(path)
                return original(path)
            with patch.object(Path, 'read_bytes', read):
                frozen = freeze_field_source(dict(kind='simion_native', assembly_workpoints=refs), root/'author.json')['assembly_workpoints']
                self.assertEqual(len(seen), 6)
                validate_assembly_workpoints(frozen)
                self.assertEqual(len(seen), 6)
            changed = copy.deepcopy(frozen)
            for row in changed.values():
                for reference in row.values():
                    reference['reference']['manifest']['path'] = str(root/'relocated.json')
            self.assertEqual(assembly_workpoints_identity(frozen), assembly_workpoints_identity(changed))
            changed['oa']['fields']['snapshot']['sha256'] = 'C'*64
            with self.assertRaises(ValueError):
                validate_assembly_workpoints(changed)

    def test_rejects_bad_hash_scope_purpose_missing_unbound_and_failed(self):
        mutations = [lambda d: d.update(status='failed'), lambda d: d.update(lifecycle_state='provisional'),
                     lambda d: d['products']['fields']['metadata'].update(scope='assembly_background'),
                     lambda d: d['products']['fields']['data'].pop('on'), lambda d: d.update(outputs=[])]
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            for mutate in mutations:
                refs = manifests(root); path = root/refs['oa']['fields']['path']
                doc = json.loads(path.read_bytes()); mutate(doc); payload = json.dumps(doc).encode(); path.write_bytes(payload)
                refs['oa']['fields']['sha256'] = hashlib.sha256(payload).hexdigest()
                with self.assertRaises(ValueError):
                    freeze_field_source(dict(kind='simion_native', assembly_workpoints=refs), root/'author.json')
            refs = manifests(root); refs['background']['geometry']['sha256'] = '0'*64
            with self.assertRaisesRegex(ValueError, 'mismatch'):
                freeze_field_source(dict(kind='simion_native', assembly_workpoints=refs), root/'author.json')
            refs = manifests(root); refs['oa']['geometry'] = refs['background']['geometry']
            with self.assertRaisesRegex(ValueError, 'purpose'):
                freeze_field_source(dict(kind='simion_native', assembly_workpoints=refs), root/'author.json')

    def test_retired_csv_product_keys_do_not_supply_typed_geometry(self):
        for key in ('background_projected_nodes', 'background_surface'):
            with self.subTest(key=key), tempfile.TemporaryDirectory() as folder:
                root = Path(folder)
                refs = manifests(root)
                path = root / refs['background']['geometry']['path']
                doc = json.loads(path.read_bytes())
                records = doc['products']['geometry']['data']
                record = records.pop(key + '.parquet')
                record['path'] = 'unread/' + key + '.csv'
                records[key + '.csv'] = record
                payload = json.dumps(doc).encode()
                path.write_bytes(payload)
                refs['background']['geometry']['sha256'] = hashlib.sha256(payload).hexdigest()
                with self.assertRaisesRegex(ValueError, 'missing required product entries'):
                    freeze_field_source(dict(kind='simion_native', assembly_workpoints=refs), root/'author.json')

    def test_generated_source_unchanged(self):
        self.assertEqual(freeze_field_source({'kind': 'simion_native'}, Path('author.json')), {'kind': 'simion_native'})

    def test_contract_rejects_incompatible_technical_choices(self):
        from msplatform.inputs.native_trace_contract import _options
        from msplatform.inputs.tracing_author import read_trace_author
        example = Path(__file__).resolve().parents[2]/'src/msplatform/examples/oa_split_tof_native_small_v1.json'
        raw = read_trace_author(example).to_dict()
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            frozen = freeze_field_source(dict(kind='simion_native', assembly_workpoints=manifests(root)), root/'author.json')
            raw.update(field_source=frozen, physical_input={'placeholder': 'only options admission is tested'})
            raw['numerics']['geometry']['representation'] = 'assembly_background'
            _options(raw, resolved=True)
            for key, value in [('particle_tracer', 'comsol'), ('field_assembly_strategy', 'sampled_joint_field'),
                               ('gas_environment', {'status': 'sds', 'path': 'gas.json', 'sha256': 'A'*64})]:
                changed = copy.deepcopy(raw); changed[key] = value
                with self.assertRaises(ValueError):
                    _options(changed, resolved=True)
            changed = copy.deepcopy(raw); changed.pop('physical_input')
            with self.assertRaises(ValueError):
                _options(changed, resolved=True)
