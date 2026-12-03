"""Saved fields preserve observations and reject invalid source combinations."""

from pathlib import Path
import tempfile
import unittest

import pyarrow.parquet as pq

from msplatform.inputs.oa_saved_axis_field import OaSavedAxisFieldRequest
from msplatform.io.manifest_records import file_record
from msplatform.results.oa_saved_axis_field import SCHEMA, write_saved_axis_field


class SavedAxisFieldTests(unittest.TestCase):
    def test_application_holds_exact_formal_family_and_rejects_bad_hash(self):
        import ast
        import json
        import os
        from msplatform.applications.oa_saved_axis_field import guard_saved_simion_fields, PROJECT
        from msplatform.adapters.simion import oa_axis_sampling as adapter
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            formal = root / 'formal'
            (formal / 'simion').mkdir(parents=True)
            assets = {}
            for role in (*adapter.ROLES, adapter.GEOMETRY_ROLE):
                path = formal / 'simion' / (role + '.bin')
                path.write_bytes(role.encode())
                assets[role] = file_record(path, 'solver_native_binary' if role in adapter.ROLES else 'required_evidence',
                                           recorded_path='simion/' + path.name)
            manifest = formal / 'asset_manifest.json'
            manifest.write_text(json.dumps(dict(schema_version=1, role='formal_asset_manifest', project=PROJECT, assets=assets)))
            record = file_record(manifest)
            before = {p: p.read_bytes() for p in formal.rglob('*') if p.is_file()}
            with guard_saved_simion_fields(record) as binding:
                self.assertEqual(set(binding['source_paths']), {*adapter.ROLES, adapter.GEOMETRY_ROLE})
                self.assertTrue(Path(binding['native_path_record']['path']).is_file())
                if os.name == 'nt':
                    for p in before:
                        with self.assertRaises(PermissionError):
                            p.write_bytes(b'changed')
            self.assertEqual(before, {p: p.read_bytes() for p in formal.rglob('*') if p.is_file()})
            # Exercise the actual public application scope: Store publication exits
            # before the real formal source guard releases its OS handles.
            from contextlib import contextmanager
            from types import SimpleNamespace
            from unittest.mock import patch
            from msplatform.applications import oa_saved_axis_field as application
            stages = []
            def assert_held():
                if os.name == 'nt':
                    with self.assertRaises(PermissionError):
                        manifest.write_bytes(b'changed')
            @contextmanager
            def owner(*args, **kwargs):
                assert_held()
                yield {'parent_run_id': 'inert-publication'}
                assert_held()
                stages.append('published_while_guarded')
            def stage(*args, **kwargs):
                assert_held()
                selected = kwargs['action'].keywords['sample'].keywords
                self.assertEqual(selected['source_paths'], binding['source_paths'])
                self.assertEqual(selected['native_path_record'], binding['native_path_record'])
                return {'status': 'success', 'manifest': {'fixture': 'no native launched'}}
            with patch.object(application, 'read_stage_policy', return_value=({'limits': {'transient_run_directory_bytes': 1}, 'artifact_retention': {}}, record)), \
                 patch.object(application, 'standalone_native_store', owner), \
                 patch.object(application, 'run_managed_stage', stage):
                application.sample_saved_axis_field(OaSavedAxisFieldRequest('simion', record),
                    context=SimpleNamespace(tools={'simion': manifest}), artifact_store=object())
            self.assertEqual(stages, ['published_while_guarded'])
            self.assertEqual(before, {p: p.read_bytes() for p in formal.rglob('*') if p.is_file()})
            corrupt = dict(record, sha256='0' * 64)
            with self.assertRaises(ValueError):
                with guard_saved_simion_fields(corrupt):
                    self.fail('bad manifest must fail before sampling')
            selected = formal / 'simion' / (next(iter(adapter.ROLES)) + '.bin')
            selected.write_bytes(b'bad PA bytes')
            with self.assertRaises(ValueError):
                with guard_saved_simion_fields(record):
                    self.fail('bad PA must fail before sampling')
            tree = ast.parse(Path(adapter.__file__).read_text(encoding='utf-8'))
            self.assertFalse(any(isinstance(n, ast.ImportFrom) and (n.module or '').startswith('msplatform.execution')
                                 for n in ast.walk(tree)))

    def test_requires_exact_backend_source_roles(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            assets = root / 'asset_manifest.json'
            flight = root / 'run_manifest.json'
            for path in (assets, flight):
                path.write_text('{}', encoding='utf-8')
            formal, source = map(file_record, (assets, flight))
            request = OaSavedAxisFieldRequest('simion', formal)
            original_hash = request.formal_manifest['sha256']
            formal['sha256'] = '0' * 64
            self.assertEqual(request.formal_manifest['sha256'], original_hash)
            OaSavedAxisFieldRequest('comsol', formal, source, source)
            for options in (('simion', formal, source), ('comsol', formal, source), ('comsol', source, source, source)):
                with self.subTest(options=options), self.assertRaises(ValueError):
                    OaSavedAxisFieldRequest(*options)

    def test_native_wire_preserves_signed_field_and_absent_potential(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            csv = root / 'wire.csv'
            table = root / 'axis.parquet'
            header = 'region,sample_index,x_mm,y_mm,z_mm,Ez_V_per_m\n'
            rows = 'accelerator_source,1,1,0,-0.75,-1.25\naccelerator_full,1,1,0,-2.5,2\nreflectron,1,3,0,9,0\n'
            csv.write_text(header + rows, encoding='utf-8')
            write_saved_axis_field(csv, table, backend='simion')
            actual = pq.read_table(table)
            self.assertTrue(actual.schema.equals(SCHEMA, check_metadata=True))
            self.assertEqual(actual.column('potential_V').to_pylist(), [None, None, None])
            self.assertEqual(actual.column('Ez_V_per_m').to_pylist(), [-1.25, 2, 0])
            for bad in (rows.replace('reflectron,1', 'reflectron,2'), rows.replace('-1.25', 'inf'),
                        rows.replace('reflectron', 'accelerator_full'), rows.replace(',0,-0.75,', ',1,-0.75,')):
                csv.write_text(header + bad, encoding='utf-8')
                with self.assertRaises(ValueError):
                    write_saved_axis_field(csv, root / 'bad.parquet', backend='simion')
                self.assertFalse((root / 'bad.parquet').exists())
            self.assertEqual(actual, pq.read_table(table))

    def test_comsol_preserves_explicit_potential(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            csv, table = root / 'wire.csv', root / 'axis.parquet'
            csv.write_text('region,sample_index,x_mm,y_mm,z_mm,potential_V,Ez_V_per_m\n'
                           'accelerator_source,1,1,0,-0.75,2,-1.25\n'
                           'accelerator_full,1,1,0,-2.5,-4,2\nreflectron,1,3,0,9,0,0\n', encoding='utf-8')
            write_saved_axis_field(csv, table, backend='comsol')
            self.assertEqual(pq.read_table(table).column('potential_V').to_pylist(), [2, -4, 0])
