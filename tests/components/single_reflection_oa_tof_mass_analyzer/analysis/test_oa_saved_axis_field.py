"""Saved fields preserve observations and reject invalid source combinations."""

from pathlib import Path
import tempfile
import unittest

import pyarrow.parquet as pq

from msplatform.inputs.oa_saved_axis_field import OaSavedAxisFieldRequest
from msplatform.io.manifest_records import file_record
from msplatform.results.oa_saved_axis_field import SCHEMA, write_saved_axis_field


class SavedAxisFieldTests(unittest.TestCase):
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
